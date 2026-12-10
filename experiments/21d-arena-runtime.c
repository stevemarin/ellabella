/* 21d: the arena runtime of roadmap §8, in C, replaying traces from msp.

   The runtime part is what a native ellabella would contain:
     - one reserved range, bump-allocated: address order is age;
     - a region per call, from the call's mark to the top;
     - at a return, or a tail call, a region bigger than T objects and at
       least twice what its callees copied into it keeps only what the roots
       reach: a Cheney copy that stops at addresses below the mark, into a
       scratch range, with final addresses computed in advance, then moved
       down to the mark in one memmove.
   No write barrier, no remembered set, no stack maps.

   The replay part is not: it reads the trace, and keeps a table from trace
   object number to current address so it can find each event's objects.
   Keeping that table right after a collection needs a walk over the whole
   region (to find what moved and what was dropped). A real runtime has no
   such table, so that walk is timed separately and left out.

   Object layout: one header word (number of fields << 2; after copying,
   the new address | 1), one word holding the trace number (replay only),
   then the fields. A field is a pointer (even) or an immediate (odd).

   usage: 21d-arena-runtime TRACE T REPEATS
          21d-arena-runtime calls
   The second form measures what a region costs a compiled call that
   allocates nothing: saving the mark, and comparing on return. */

#define _DEFAULT_SOURCE /* MAP_ANONYMOUS, MAP_NORESERVE */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>

typedef uintptr_t W;

/* ---------------------------------------------------------------- trace */
enum { ALLOC, ENTER, RET };
typedef struct {
  int kind, a, b, c, off; /* ALLOC: id, fields, pointers; ENTER: tail, roots */
} Ev;                     /* RET: a = object or -1. off: start in `ints` */
static Ev *ev;
static int *ints;
static long nev, nobj, ncalls;

static void load(const char *path) {
  FILE *f = fopen(path, "r");
  if (!f) { perror(path); exit(1); }
  long nlines;
  if (fscanf(f, "trace %ld %ld", &nobj, &nlines) != 2) exit(1);
  ev = malloc(sizeof(Ev) * nlines);
  long cap = 1 << 20, n = 0;
  ints = malloc(sizeof(int) * cap);
  char k;
  while (fscanf(f, " %c", &k) == 1) {
    Ev *e = &ev[nev++];
    int cnt = 0;
    if (k == 'a') {
      e->kind = ALLOC;
      if (fscanf(f, "%d %d %d", &e->a, &e->b, &e->c) != 3) exit(1);
      cnt = e->c;
    } else if (k == 'e') {
      e->kind = ENTER;
      ncalls++;
      if (fscanf(f, "%d %d", &e->a, &e->b) != 2) exit(1);
      cnt = e->b;
    } else {
      e->kind = RET;
      if (fscanf(f, "%d", &e->a) != 1) exit(1);
    }
    e->off = (int)n;
    for (int i = 0; i < cnt; i++) {
      if (n == cap) ints = realloc(ints, sizeof(int) * (cap *= 2));
      if (fscanf(f, "%d", &ints[n++]) != 1) exit(1);
    }
  }
  fclose(f);
}

/* -------------------------------------------------------------- runtime */
#define RESERVE ((size_t)1 << 32) /* address space only: MAP_NORESERVE */
static W *base, *top, *scratch;
static long count; /* objects in the arena */
typedef struct { W *mark; long count_mark, survivors; } Frame;
static Frame *fr;
static int depth;
static long threshold;

static W *copy_free, *copy_mark, *copy_end;
static long kept;

static inline W *copy(W *p) {
  if (p < copy_mark || p >= copy_end) return p; /* older: stays */
  if (p[0] & 1) return (W *)(p[0] & ~(W)1);     /* already copied */
  long size = 2 + (long)(p[0] >> 2);
  memcpy(copy_free, p, size * sizeof(W));
  W *final = copy_mark + (copy_free - scratch);
  p[0] = (W)final | 1;
  copy_free += size;
  kept++;
  return final;
}

/* ------------------------------------------------- replay bookkeeping */
static W **addr; /* trace number -> current address, NULL once dropped */
static long uaf;
static double t_copy, t_book;
static long copied, collections, tail_collections, peak_words;

static double now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1e9 + t.tv_nsec;
}

static double clock_cost; /* one now(), measured at startup */

static W *lookup(int id) {
  W *p = addr[id];
  if (!p) uaf++;
  return p;
}

/* Collect frame f's region with the given roots; -1 if not worth it. */
static long collect(Frame *f, int *roots, int nroots) {
  long nobjs = count - f->count_mark;
  if (nobjs <= threshold || nobjs < 2 * f->survivors) return -1;
  double t0 = now();
  copy_mark = f->mark, copy_end = top, copy_free = scratch, kept = 0;
  for (int i = 0; i < nroots; i++) {
    W *r = lookup(roots[i]);
    if (r) copy(r);
  }
  for (W *scan = scratch; scan < copy_free;) {
    long n = (long)(scan[0] >> 2);
    for (long i = 0; i < n; i++) {
      W w = scan[2 + i];
      if (!(w & 1)) scan[2 + i] = (W)copy((W *)w);
    }
    scan += 2 + n;
  }
  double t1 = now();
  /* replay only: find each object's new address, or that it was dropped */
  for (W *p = copy_mark; p < copy_end;) {
    W h = p[0];
    long id = (long)p[1];
    if (h & 1) {
      W *final = (W *)(h & ~(W)1);
      addr[id] = final;
      h = scratch[final - copy_mark];
    } else {
      addr[id] = NULL;
    }
    p += 2 + (long)(h >> 2);
  }
  double t2 = now();
  memmove(copy_mark, scratch, (copy_free - scratch) * sizeof(W));
  top = copy_mark + (copy_free - scratch);
  count = f->count_mark + kept;
  t_copy += (t1 - t0) + (now() - t2) - 2 * clock_cost, t_book += t2 - t1;
  copied += kept;
  return kept;
}

enum { MALLOC, NEVER, RETURNS, TAILS };

static void replay(int mode) {
  void **mallocs = mode == MALLOC ? malloc(sizeof(void *) * nobj) : NULL;
  top = base, count = 0, depth = 1, uaf = 0, copied = 0, collections = 0;
  tail_collections = 0, peak_words = 0, t_copy = t_book = 0;
  fr[0] = (Frame){base, 0, 0};
  for (long i = 0; i < nev; i++) {
    Ev *e = &ev[i];
    int *xs = &ints[e->off];
    if (e->kind == ALLOC) {
      long size = 2 + e->b;
      W *o;
      if (mode == MALLOC) {
        o = mallocs[e->a] = malloc(size * sizeof(W));
        peak_words += size;
      } else {
        o = top;
        top += size;
        count++;
        if (top - base > peak_words) peak_words = top - base;
      }
      o[0] = (W)e->b << 2;
      o[1] = (W)e->a;
      for (int j = 0; j < e->b; j++) {
        W *c = j < e->c ? lookup(xs[j]) : NULL;
        o[2 + j] = c ? (W)c : 1;
      }
      addr[e->a] = o;
    } else if (mode < RETURNS) {
      continue;
    } else if (e->kind == ENTER) {
      Frame *f = &fr[depth - 1];
      if (mode == TAILS && e->a && depth > 1) {
        long k = collect(f, xs, e->b);
        if (k >= 0) tail_collections++;
        Frame child = {f->mark, f->count_mark, k >= 0 ? k : f->survivors};
        f->survivors = 0;
        fr[depth++] = child;
      } else {
        fr[depth++] = (Frame){top, count, 0};
      }
    } else {
      Frame f = fr[--depth];
      long k = collect(&f, &e->a, e->a >= 0);
      if (k >= 0) collections++;
      fr[depth - 1].survivors += k >= 0 ? k : f.survivors;
    }
  }
  if (mallocs) {
    for (long i = 0; i < nobj; i++) free(mallocs[i]);
    free(mallocs);
  }
}

/* ------------------------------------------- the cost of a region per call */
__attribute__((noinline)) static void collect_stub(W *mark) { top = mark; }
__attribute__((noinline)) static long fib(long n) {
  return n < 2 ? n : fib(n - 1) + fib(n - 2);
}
__attribute__((noinline)) static long fib_regions(long n) {
  W *mark = top; /* what every call does: remember the mark */
  long r = n < 2 ? n : fib_regions(n - 1) + fib_regions(n - 2);
  if (top - mark > threshold) collect_stub(mark); /* ...and check it */
  return r;
}

static int call_cost(void) {
  static W arena[64];
  top = arena, threshold = 256;
  const long calls = 2692537; /* calls made by fib(30) */
  double plain = 1e30, regions = 1e30;
  long sink = 0;
  for (int r = 0; r < 20; r++) {
    double t0 = now();
    sink += fib(30);
    double t1 = now();
    sink += fib_regions(30);
    double t2 = now();
    if (t1 - t0 < plain) plain = t1 - t0;
    if (t2 - t1 < regions) regions = t2 - t1;
  }
  printf("    fib 30, compiled: %.2f ns per call, %.2f ns with a region per call:"
         " %.2f ns more%s\n",
         plain / calls, regions / calls, (regions - plain) / calls,
         sink == 20 * 2 * 832040 ? "" : " (wrong result)");
  return 0;
}

int main(int argc, char **argv) {
  if (argc == 2 && strcmp(argv[1], "calls") == 0) return call_cost();
  if (argc != 4) { fprintf(stderr, "usage: %s TRACE T REPEATS\n", argv[0]); return 1; }
  load(argv[1]);
  threshold = atol(argv[2]);
  int repeats = atoi(argv[3]);
  int flags = MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE;
  base = mmap(NULL, RESERVE, PROT_READ | PROT_WRITE, flags, -1, 0);
  scratch = mmap(NULL, RESERVE, PROT_READ | PROT_WRITE, flags, -1, 0);
  if (base == MAP_FAILED || scratch == MAP_FAILED) { perror("mmap"); return 1; }
  addr = calloc(nobj, sizeof(W *));
  double c0 = now();
  for (int i = 0; i < 1000000; i++) (void)now();
  clock_cost = (now() - c0) / 1e6;
  fr = malloc(sizeof(Frame) * (nev + 1));
  static const char *names[] = {"malloc, never free  ", "arena, never collect",
                                "arena, returns      ", "arena, tail calls   "};
  double never = 0;
  for (int mode = MALLOC; mode <= TAILS; mode++) {
    double best = 1e30, best_copy = 0, best_book = 0;
    for (int r = 0; r < repeats; r++) {
      double t0 = now();
      replay(mode);
      double t = now() - t0;
      if (t - t_book < best) best = t - t_book, best_copy = t_copy, best_book = t_book;
    }
    if (mode == NEVER) never = best;
    printf("    %s %6.0f us  %4.1f ns/object  peak %5ld KiB", names[mode],
           best / 1e3, best / nobj, peak_words * (long)sizeof(W) / 1024);
    if (mode >= RETURNS)
      printf("  per call %4.1f ns  copied %5ld at %4.1f ns  collections %3ld + %3ld"
             "  use-after-free %ld",
             (best - best_copy - never) / ncalls, copied,
             copied ? best_copy / copied : 0.0, collections, tail_collections, uaf);
    printf("\n");
    (void)best_book;
  }
  return 0;
}
