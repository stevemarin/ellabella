/* eb.c: the hosted tier's runtime (roadmap Plan 5, S1; experiment 50).

   What generated code runs on when it has a heap: tagged values, the arena
   of roadmap §8, and the primitives. A unit (lib/hosted.eb's C) is compiled
   with this file in front of it.

   Values are words:
     ...xx1   a fixnum: 63 bits; an i64 outside that range is a box, and
              an integer outside i64 a bignum (99)
     ...010   nil 0x02, #f 0x0a, #t 0x12
     ...110   a symbol: its number << 3
     ...000   a pointer to an object in the arena (never 0); a float (80)
              is one, a box holding its bits
     ...100   a list inside a run (126): the run's address, the element's
              offset in the top 16 bits

   An object is a header word, then its raw words (never scanned), then its
   fields (values). Header: fields << 36 | raw words << 8 | kind << 1, 28
   bits each (62: a string's bytes are raw words, and a megabyte of C is
   more than 16 bits of them); copying replaces it with the new address | 1.

   Memory (§8, measured in 21d): one reserved range, bump-allocated, so
   address order is age. Every function call records the top as its mark;
   when it returns, its region (mark .. top) keeps only what its result
   reaches: a Cheney copy that stops at anything below the mark, into a
   scratch range, with final addresses computed ahead, then moved down to
   the mark. Nothing older can point into the region, since nothing is ever
   written after it is made, except a builder (57), so the roots are the
   result and the registry of live builders: no stack maps, no barrier. A
   region is collected only when it is bigger than EB_T words and at least
   twice what its callees already copied into it (21d), so a list returned
   up a deep recursion isn't copied at every level; or when nothing in it
   can survive, which costs nothing (57). */

#pragma GCC diagnostic ignored "-Wunused-function"
#ifdef __clang__ /* eb_unit_init and eb_unit_main: the unit after this file defines them */
#pragma clang diagnostic ignored "-Wundefined-internal"
#endif
#pragma GCC diagnostic ignored "-Wunused-label"
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <dirent.h>
#include <errno.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <ucontext.h>
#include <unwind.h>
#include <unistd.h>

typedef uintptr_t V;

/* ------------------------------------------------------------- shared state */
/* What the runtime keeps between calls, in one struct (68): a unit the
   native program's compiler builds (EB_SHARED_UNIT) is this file compiled
   again, with its own copy of every function but the program's state, so
   it allocates in the program's arena, interns in its symbol table and
   traps to its handlers: values cross with no copying, closures included.
   Caches and scratch buffers aren't shared; they are only faster. */
typedef struct eb_frame {
  V *mark;
  long kept; /* words its callees copied into its region */
  struct eb_frame *up;
  long every; /* 1: @region (123d), collect at each return and tail call, however small the region; in the
                 evaluator's frames the form it is at (148b), a V, or 2: one that a collection moved */
  V first, tail; /* where every is a V or 2: the form it began with, and the last it called in tail position, or 0 */
} eb_frame;
typedef struct {
  jmp_buf *trap_to;
  char trap_msg[4096];
  V *base, *top, *end, *scratch;
  eb_frame root, *fp;
  long allocated, collections, copied, peak;
  struct eb_bld **blds;
  long nblds, capblds;
  char **sym_names;
  long nsyms, sym_cap, *sym_table, sym_slots;
  int argc;
  char **argv;
  long ticks;
  V state;
  V *trace_floor;
  long temps, map_words;
  V *fork_top;
  V **pins; /* shared units' constants: each one's (low, high), 2 a unit */
  long npins, cappins, fork_pins;
  const char *pos; /* compiled code's position: what it does now, "at file:line" (82), or 0 */
  V key_inst; /* the key instance of the map an operation is in now (94d), or 0: its keys' own */
  V pend_f, pend_insts; /* apply-with-instances's: the function and the instances it is given, until it takes them */
  long inst_lookups; /* instances looked up for a value as the program runs (94e's (instance-lookups)) */
  long stop_at; /* --stop-at's step (114): the evaluator traps once its count reaches it; 0: never */
  long guard_fails; /* compiled code's kind guards that failed (120e): (c-patch-count #t #f) */
  struct eb_large *larges; /* frozen vectors outside the arena (127) */
  long nlarge, caplarge, large_epoch;
  struct eb_tasks *tasks; /* while a scope of tasks is open (140) */
  long growing, growing_peak, growing_all; /* builders past EB_LARGE now, at most at once, in all (127) */
  V *unboxed; /* the tags of @unboxed records (123e) */
  long nunboxed;
  volatile int over;    /* the program holds more than its limit (146) */
  void (*calm)(void);   /* what a try that caught that does: the memory given back */
  void (*full)(void);   /* the error it is */
  long memory;          /* the limit, in bytes; 0: none */
  volatile int due;     /* the task running has run a while, and another waits for something outside (140b) */
  void (*interrupt)(void); /* what the program does then: a turn for that one, if it has come */
  struct eb_sock { int fd; } *socks; /* sockets, by number (140b) */
  long nsocks, capsocks;
  struct eb_under *under; /* the calls under way at the last error, none of a try's (148b) */
  long nunder, capunder, tries;
  void (*trapped)(int fresh); /* once a unit is loaded: those in compiled code */
} eb_shared;
#ifdef EB_SHARED_UNIT
static eb_shared *eb_shp; /* the program's: eb_shared_run sets it */
#define EB_SH (*eb_shp)
#else
static eb_shared eb_sh_own = {.fp = &eb_sh_own.root};
#define EB_SH eb_sh_own
#endif
#define eb_trap_to (EB_SH.trap_to)
#define eb_trap_msg (EB_SH.trap_msg)
#define eb_base (EB_SH.base)
#define eb_top (EB_SH.top)
#define eb_end (EB_SH.end)
#define eb_scratch (EB_SH.scratch)
#define eb_root (EB_SH.root)
#define eb_fp (EB_SH.fp)
#define eb_allocated (EB_SH.allocated)
#define eb_collections (EB_SH.collections)
#define eb_copied (EB_SH.copied)
#define eb_peak (EB_SH.peak)
#define eb_blds (EB_SH.blds)
#define eb_nblds (EB_SH.nblds)
#define eb_capblds (EB_SH.capblds)
#define eb_sym_names (EB_SH.sym_names)
#define eb_nsyms (EB_SH.nsyms)
#define eb_sym_cap (EB_SH.sym_cap)
#define eb_sym_table (EB_SH.sym_table)
#define eb_sym_slots (EB_SH.sym_slots)
#define eb_argc (EB_SH.argc)
#define eb_argv (EB_SH.argv)
#define eb_ticks (EB_SH.ticks)
#define eb_state (EB_SH.state)
#define eb_trace_floor (EB_SH.trace_floor)
#define eb_temps (EB_SH.temps)
#define eb_map_words (EB_SH.map_words)
#define eb_fork_top (EB_SH.fork_top)
#define eb_larges (EB_SH.larges)
#define eb_nlarge (EB_SH.nlarge)
/* Source positions in compiled code (82). The compiler's code sets eb_pos
   to the position of each call it makes, after its arguments, as the
   evaluator locates an error at the innermost application that has one
   (core.eb's core-located); a function puts back on return what it found
   (EB_POS_ENTER, EB_POS_LEAVE), so the evaluator, which never sets it, sees
   0 once compiled code it called has returned, and the hooks into the
   evaluator clear it while interpreted code runs. try appends it to a
   message that has no position yet, and puts back what it found. */
#define eb_pos (EB_SH.pos)
#define EB_POS_ENTER const char *eb_pos0 = eb_pos
#define EB_POS_LEAVE (eb_pos = eb_pos0)

#define EB_NIL ((V)0x02)
#define EB_FALSE ((V)0x0a)
#define EB_TRUE ((V)0x12)
#define EB_FIX(n) ((V)(((uintptr_t)(intptr_t)(n) << 1) | 1))
#define EB_ISFIX(v) ((v) & 1)
#define EB_UNFIX(v) ((intptr_t)(v) >> 1)
#define EB_ISPTR(v) (((v) & 7) == 0)
#define EB_ISSYM(v) (((v) & 7) == 6)
#define EB_BOOL(c) ((c) ? EB_TRUE : EB_FALSE)
#define EB_TRUTHY(v) ((v) != EB_FALSE && (v) != EB_NIL)

enum { K_PAIR = 1, K_BOX, K_STR, K_CLO, K_VEC, K_REC, K_BLD, K_MAP, K_HNODE, K_FLT, K_BIG, K_RUN }; /* K_HNODE: a map's trie node (67); K_FLT: a float (80); K_BIG: a bignum (99); K_RUN: a packed list (126) */
/* Packed lists (126): a run is one object, K_RUN, whose fields are a
   list's elements, then its tail. A list value inside it is a word tagged
   ...100: the run's address, the element's offset in its top 16 bits.
   car and cdr read the run (the cdr of its last element is the tail), so a
   run of n elements is n + 2 words where n pairs are 3n, and the k-th cdr
   is a jump. The copy at a return packs a chain of pairs it copies into
   one run, each pair forwarded to its place in it, so what shared a pair
   shares the run (eq? sees only atoms anyway); vector->list makes runs.
   A range (145), (range a b), is a run that holds no elements: its raw
   words are the first and how many, its field its tail, nil. One past the
   offset a word has room for is a new object, so walking it allocates 4
   words in 65,536 steps, and only EB_RUN_N, eb_pcar and eb_run_drop tell
   the two apart. */
#define EB_RUN_TAG ((V)4)
#define EB_RUN_MAX 65535L
#define EB_ISRUN(v) (((v) & 7) == EB_RUN_TAG)
#define EB_RUN_OBJ(v) ((V *)((v) & (((V)1 << 48) - 8)))
#define EB_RUN_OFF(v) ((long)((v) >> 48))
#define EB_RUN_RANGE(r) (EB_RAW(r) != 0) /* a range (145) */
#define EB_RUN_N(r) (EB_RUN_RANGE(r) ? (long)(r)[2] : EB_NFIELDS(r) - 1) /* its elements */
#define EB_RUN_TAIL(r) ((r)[EB_RAW(r) + EB_NFIELDS(r)])
#define EB_REFOBJ(v) (EB_ISRUN(v) ? EB_RUN_OBJ(v) : EB_OBJ(v)) /* an object, or a run's: v is one */
#define EB_ISREF(v) (EB_ISPTR(v) || EB_ISRUN(v))
static inline V eb_run_ref(V *r, long off) { return (V)r | ((V)off << 48) | EB_RUN_TAG; }

/* ------------------------------------------------------------- traps */
/* A trap: stage 0 raises an error. Loaded (hosted-load), a guard around
   the call returns what trapped; a program prints it and exits. */
static _Thread_local jmp_buf *eb_achunk; /* in a chunk of an array's loop, on any thread (139b): where its trap goes, eb_awhat what it says */
static _Thread_local char eb_awhat[128];
static void eb_trap(const char *what) {
  if (eb_achunk) snprintf(eb_awhat, sizeof eb_awhat, "%s", what), longjmp(*eb_achunk, 1);
  snprintf(eb_trap_msg, sizeof eb_trap_msg, "%s", what);
  if (!EB_SH.tries && (EB_SH.trapped || EB_SH.nunder) && !strstr(eb_trap_msg, "\n  at ")) {
    EB_SH.nunder = 0; /* a new error: one that has its position is on its way out */
    if (EB_SH.trapped) EB_SH.trapped(1);
  }
  if (eb_trap_to) longjmp(*eb_trap_to, 1);
  fflush(stdout);
  fprintf(stderr, "trap: %s\n", what);
  exit(70);
}

/* ------------------------------------------------------------- arena */
#define EB_RESERVE ((size_t)1 << 34) /* address space only */

#ifndef EB_T
#define EB_T 4096
#endif
/* what a unit's heap did: words allocated, collections, words copied,
   the most words the arena held */

static void eb_growables_report(void) { /* EB_GROWABLES=1 (127): how many vector builders grew past EB_LARGE */
  fprintf(stderr, "growables: %ld in all, at most %ld at once\n", EB_SH.growing_all, EB_SH.growing_peak);
}
static void eb_init_arena(void) {
  if (eb_base) return;
  if (getenv("EB_GROWABLES")) atexit(eb_growables_report);
  int prot = PROT_READ | PROT_WRITE, fl = MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE;
  eb_base = mmap(0, EB_RESERVE, prot, fl, -1, 0);
  eb_scratch = mmap(0, EB_RESERVE, prot, fl, -1, 0);
  if (eb_base == MAP_FAILED || eb_scratch == MAP_FAILED) {
    perror("eb: mmap");
    exit(71);
  }
#ifdef MADV_HUGEPAGE /* a program that uses much takes 2 MB at a time, past the first (144b): 4 KB at a time took a third of a short one's time */
  madvise((char *)eb_base + (1 << 21), EB_RESERVE - (1 << 21), MADV_HUGEPAGE);
  madvise((char *)eb_scratch + (1 << 21), EB_RESERVE - (1 << 21), MADV_HUGEPAGE);
#endif
  eb_top = eb_base;
  eb_end = (V *)((char *)eb_base + EB_RESERVE);
  eb_root.mark = eb_base;
}

#define EB_HDR_MAX 0xfffffffL
static void eb_no_room(void) { /* past the arena's end: the program's limit (146), or the arena's own */
  if (EB_SH.over && EB_SH.full) EB_SH.full();
  eb_trap("out of memory");
}
static inline V *eb_alloc(long kind, long raw, long fields) {
  long n = 1 + raw + fields;
  V *p = eb_top;
  if (p + n > eb_end || raw > EB_HDR_MAX || fields > EB_HDR_MAX) eb_no_room();
  eb_top = p + n;
  eb_allocated += n;
  p[0] = ((V)fields << 36) | ((V)raw << 8) | ((V)kind << 1);
  return p;
}
#define EB_KIND(p) ((long)((p)[0] >> 1) & 0x3f)
/* A traced object (66, the memory meters) has header bit 7 set and one
   more field than it shows, last: its number in the trace, a fixnum. */
#define EB_TRACED_BIT ((V)1 << 7)
#define EB_TRACED(p) (((p)[0] & EB_TRACED_BIT) != 0)
#define EB_NSHOWN(p) (EB_NFIELDS(p) - EB_TRACED(p)) /* the fields it shows */
#define EB_RAW(p) ((long)((p)[0] >> 8) & EB_HDR_MAX)
#define EB_NFIELDS(p) ((long)((p)[0] >> 36))
#define EB_OBJ(v) ((V *)(v))
#define EB_FIELD(v, i) (EB_OBJ(v)[1 + EB_RAW(EB_OBJ(v)) + (i)])

/* a record's words (123e, eb_make_record_raw) */
#define EB_REC_RAW(p) (EB_RAW(p) != 0)
#define EB_REC_MASK(p) ((unsigned)((p)[1] >> 48))
#define EB_REC_NFLT(p) (EB_RAW(p) ? EB_RAW(p) - 1 : 0)
static inline V eb_rec_tag(V r) { return EB_OBJ(r)[1] & (((V)1 << 48) - 1); }
static inline long eb_rec_n(V r) { /* its tag and fields */
  V *p = EB_OBJ(r);
  return EB_REC_RAW(p) ? 1 + EB_REC_NFLT(p) + EB_NSHOWN(p) : EB_NSHOWN(p);
}

static V *eb_copy_mark, *eb_copy_end, *eb_copy_free;

static void eb_room_for(long bytes) { /* a builder's storage, outside the arena, may be so big (146) */
  if (EB_SH.full && (EB_SH.over || bytes > EB_SH.memory)) EB_SH.full();
}
/* Large objects (127, §8): a vector builder past EB_LARGE elements keeps
   its storage, malloc'd with a word in front, when freeze! makes it a
   vector: the header goes in that word, and the vector is the block, out
   of the arena, where it never moves; an empty vector, a word, made in the
   arena then marks where it was born. Its elements are older than it
   (nothing is written after it is made), so only a collection of the
   region it was frozen in (born .. ) can reach anything it points to: the
   copy traces the ones of that region it reaches, frees the rest, and
   hands the survivors to the region below (born = mark). */
#define EB_LARGE 8192
typedef struct eb_large { V *obj, *born; long epoch; } eb_large;
static eb_large *eb_large_of(V *p) { /* p's entry, if p is a large object */
  for (long i = eb_nlarge - 1; i >= 0; i--)
    if (eb_larges[i].obj == p) return &eb_larges[i];
  return 0;
}
static void eb_large_add(V *p) {
  if (eb_nlarge == EB_SH.caplarge) {
    EB_SH.caplarge = EB_SH.caplarge ? 2 * EB_SH.caplarge : 16;
    eb_larges = realloc(eb_larges, (size_t)EB_SH.caplarge * sizeof *eb_larges);
    if (!eb_larges) { fputs("eb: out of memory\n", stderr); exit(71); }
  }
  /* born: a word of the arena's, so that a frame entered after it has a
     mark above it, and one it was frozen in a mark at or below it */
  eb_larges[eb_nlarge++] = (eb_large){p, eb_alloc(K_VEC, 0, 0), 0};
}
static V eb_ref_at(V x) { /* where x's object is, for a builder's hi: a large object is where it was born */
  V *p = EB_REFOBJ(x);
  if (eb_nlarge && EB_ISPTR(x) && (p < eb_base || p >= eb_end)) {
    eb_large *l = eb_large_of(p);
    if (l) return (V)l->born;
  }
  return (V)p;
}
static V **eb_large_todo;
static long eb_nlarge_todo, eb_caplarge_todo;
static V eb_pack(V *p);
static V eb_copy(V v) {
  if (EB_ISRUN(v)) { /* in a run: the run copied whole, the offset kept */
    V *r = EB_RUN_OBJ(v);
    if (r < eb_copy_mark || r >= eb_copy_end) return v;
    return eb_run_ref(EB_OBJ(eb_copy((V)r)), EB_RUN_OFF(v));
  }
  if (!EB_ISPTR(v)) return v;
  V *p = EB_OBJ(v);
  if (eb_nlarge && (p < eb_base || p >= eb_end)) { /* a large object, if the region's and not yet reached: traced */
    eb_large *l = eb_large_of(p);
    if (l && l->born >= eb_copy_mark && l->epoch != EB_SH.large_epoch) {
      l->epoch = EB_SH.large_epoch;
      if (eb_nlarge_todo == eb_caplarge_todo) {
        eb_caplarge_todo = eb_caplarge_todo ? 2 * eb_caplarge_todo : 16;
        eb_large_todo = realloc(eb_large_todo, (size_t)eb_caplarge_todo * sizeof *eb_large_todo);
        if (!eb_large_todo) { fputs("eb: out of memory\n", stderr); exit(71); }
      }
      eb_large_todo[eb_nlarge_todo++] = p;
    }
    return v;
  }
  if (p < eb_copy_mark || p >= eb_copy_end) return v; /* older: stays */
  if (p[0] & 1) return p[0] & ~(V)1;                   /* already copied: an address, or a place in a run */
  if (EB_KIND(p) == K_PAIR && !EB_TRACED(p)) {
    V r = eb_pack(p);
    if (r) return r;
  }
  long n = 1 + EB_RAW(p) + EB_NFIELDS(p);
  memcpy(eb_copy_free, p, n * sizeof(V));
  V final = (V)(eb_copy_mark + (eb_copy_free - eb_scratch));
  p[0] = final | 1;
  eb_copy_free += n;
  return final;
}

/* A chain of 2 or more pairs being copied (in the region, not yet copied,
   not traced: 66's meters number each pair) as one run (126), each pair
   forwarded to its place; 0 if the chain is one pair. Its elements and
   tail are copied when the scan reaches the run, as any object's fields. */
static V eb_pack(V *p) {
  long k = 0;
  for (V *q = p;;) {
    k++;
    V d = q[2];
    if (k == EB_RUN_MAX || !EB_ISPTR(d)) break;
    V *n = EB_OBJ(d);
    if (n < eb_copy_mark || n >= eb_copy_end || (n[0] & 1) || EB_KIND(n) != K_PAIR || EB_TRACED(n)) break;
    q = n;
  }
  if (k < 2) return 0;
  V *r = eb_copy_free;
  V *final = eb_copy_mark + (eb_copy_free - eb_scratch);
  r[0] = ((V)(k + 1) << 36) | ((V)K_RUN << 1);
  eb_copy_free += k + 2;
  V *q = p;
  for (long j = 0; j < k; j++) {
    V d = q[2];
    r[1 + j] = q[1];
    q[0] = eb_run_ref(final, j) | 1;
    if (j == k - 1) r[1 + k] = d;
    else q = EB_OBJ(d);
  }
  return eb_run_ref(final, 0);
}

/* Builders (57): the one write stage 0 has (49). A builder is a header
   in the arena (K_BLD) whose raw words are its kind and its storage, which is
   malloc'd and doesn't move. A builder may be written by any function its
   arena's code calls, so an older builder's slots can point into a younger
   region: the registry of live builders makes them roots. A collection
   copies what the slots of an older builder reach into the region (when
   the newest pointer it was given, hi, is in it); a builder made in the
   region is scanned when the copy reaches its header, and freed when it
   doesn't. freeze! copies the storage into a vector, map or string. */
typedef struct eb_bld {
  long kind; /* 0 a vector, 1 a map, 2 a string */
  long n, cap; /* a vector: n slots; a map: n keys in a table of cap pairs; a string: n bytes */
  V *slots;
  char *bytes;
  V *hdr; /* its header, in the arena */
  V hi;   /* the newest pointer stored in it since it was last scanned */
  long idx; /* its place in the registry */
  long arena; /* the object program's arena it was made in (49, natively 66); 0: any */
  long seq; /* a map: the next entry's number (94b) */
  long growths; /* how often its storage grew (123d's builder-growths) */
  V *card;      /* past 1024 slots: hi for each EB_CARD of them (146b), or 0 */
  long ncard;
} eb_bld;
enum { B_VEC, B_MAP, B_STR };
#define EB_UNSET ((V)0x1a) /* an empty slot of a map's table: no value is it */

static void eb_bld_free(eb_bld *b) {
  eb_blds[b->idx] = 0;
  while (eb_nblds && !eb_blds[eb_nblds - 1]) eb_nblds--;
  if (b->kind == B_VEC && b->slots) free(b->slots - 1); /* its block has a word in front (127) */
  else free(b->slots);
  if (b->kind == B_VEC && b->n >= EB_LARGE) EB_SH.growing--;
  free(b->bytes), free(b->card), free(b);
}
static long eb_bld_nslots(eb_bld *b) {
  return b->kind == B_VEC ? b->n : b->kind == B_MAP ? 3 * b->cap : 0;
}
/* A large builder is read again only where it was written since (146b): its
   slots are in runs of EB_CARD, and card[k] is the newest pointer that may
   be in run k, as hi is of all. A collection from mark on passes over the
   runs with none that new, so n pushes don't read n slots each time. */
#define EB_CARD 512
static long eb_card_next(const eb_bld *b, long i, long n, V lo) { /* the first slot from i on, a run's start, in a run that may hold a pointer from lo on; or n */
  if (b->card)
    while (i < n && b->card[i / EB_CARD] < lo) i += EB_CARD;
  return i < n ? i : n;
}
static void eb_bld_cards(eb_bld *b) { /* its storage has grown */
  long size = b->kind == B_VEC ? b->cap : 3 * b->cap, n = size / EB_CARD + 1;
  if (size <= 2 * EB_CARD || n <= b->ncard) return;
  V *c = realloc(b->card, (size_t)n * sizeof(V));
  if (!c) eb_trap("out of memory");
  for (long k = b->ncard; k < n; k++) c[k] = b->card ? 0 : b->hi;
  b->card = c, b->ncard = n;
}
static void eb_bld_scan(eb_bld *b) { /* copy what its slots reach */
  V hi = 0, *s = b->slots;
  long n = eb_bld_nslots(b);
  for (long i = 0; (i = eb_card_next(b, i, n, (V)eb_copy_mark)) < n;) {
    V h = 0;
    long k = i / EB_CARD, to = b->card && (k + 1) * EB_CARD < n ? (k + 1) * EB_CARD : n;
    for (; i < to; i++) {
      s[i] = eb_copy(s[i]);
      if (EB_ISREF(s[i]) && eb_ref_at(s[i]) > h) h = eb_ref_at(s[i]);
    }
    if (b->card) b->card[k] = h;
    else hi = h;
  }
  for (long k = 0; b->card && k * EB_CARD < n; k++)
    if (b->card[k] > hi) hi = b->card[k];
  b->hi = hi;
}

/* Collect the region mark .. top, keeping what roots and builders reach. */
static long eb_collect(V *mark, long n, V *roots) {
  eb_copy_mark = mark, eb_copy_end = eb_top, eb_copy_free = eb_scratch;
  EB_SH.large_epoch++;
  for (long i = 0; i < n; i++) roots[i] = eb_copy(roots[i]);
  for (long i = 0; i < eb_nblds; i++) {
    eb_bld *b = eb_blds[i];
    if (b && b->hdr < mark && b->hi >= (V)mark) eb_bld_scan(b);
  }
  for (V *scan = eb_scratch;;) {
    while (scan < eb_copy_free) {
      long raw = EB_RAW(scan), nf = EB_NFIELDS(scan);
      for (long i = 0; i < nf; i++) scan[1 + raw + i] = eb_copy(scan[1 + raw + i]);
      if (EB_KIND(scan) == K_BLD && scan[1] && ((eb_bld *)scan[1])->hdr >= mark) eb_bld_scan((eb_bld *)scan[1]); /* a task's, shared since (140): scanned above */
      scan += 1 + raw + nf;
    }
    if (!eb_nlarge_todo) break;
    V *l = eb_large_todo[--eb_nlarge_todo]; /* a large object reached: its elements */
    for (long i = 0, nf = EB_NFIELDS(l); i < nf; i++) l[1 + i] = eb_copy(l[1 + i]);
  }
  for (long i = 0; i < eb_nlarge; i++) { /* the region's large objects: kept by the region below, or freed */
    eb_large *l = &eb_larges[i];
    if (l->born < mark) continue;
    if (l->epoch == EB_SH.large_epoch) l->born = mark;
    else free(l->obj), eb_larges[i--] = eb_larges[--eb_nlarge];
  }
  for (long i = 0; i < eb_nblds; i++) { /* the region's builders: moved, or dead */
    eb_bld *b = eb_blds[i];
    if (!b || b->hdr < mark) continue;
    if (b->hdr[0] & 1) b->hdr = (V *)(b->hdr[0] & ~(V)1);
    else eb_bld_free(b);
  }
  long kept = eb_copy_free - eb_scratch;
  memmove(mark, eb_scratch, kept * sizeof(V));
  eb_top = mark + kept;
  eb_collections++;
  eb_copied += kept;
  return kept;
}

/* Where a task that computes may be interrupted (140b): each time round a
   loop and at the start of a function with no region, in the units the
   program's compiler builds, and each of the evaluator's steps (eb_tick). */
#define EB_POLL do { if (__builtin_expect(EB_SH.due, 0)) EB_SH.interrupt(); } while (0)
static inline int eb_in(V v, V *mark) {
  if (!EB_ISREF(v)) return 0;
  V *p = EB_REFOBJ(v);
  if (eb_nlarge && EB_ISPTR(v) && (p < eb_base || p >= eb_end)) { /* a large object: the region's if it was born there (127) */
    eb_large *l = eb_large_of(p);
    return l && l->born >= mark;
  }
  return p >= mark;
}
static int eb_builders_in(V *mark) { /* does an older builder point into mark .. top? */
  for (long i = 0; i < eb_nblds; i++)
    if (eb_blds[i] && eb_blds[i]->hdr < mark && eb_blds[i]->hi >= (V)mark) return 1;
  return 0;
}

/* A call returns r: collect its region if that is worth it. When nothing
   can survive (r isn't in the region, and no older builder points into
   it), the 2x rule, which bets that what callees kept is still live,
   doesn't apply: the collection copies nothing (57). */
static V eb_leave(eb_frame *f, V r) {
  eb_fp = f->up;
  long region = eb_top - f->mark;
  if (eb_top - eb_base > eb_peak) eb_peak = eb_top - eb_base;
  if (f->every == 1 ? region == 0 : region <= EB_T || (region < 2 * f->kept && (eb_in(r, f->mark) || eb_builders_in(f->mark)))) {
    eb_fp->kept += f->kept; /* its callees' survivors are now the caller's */
    return r;
  }
  eb_fp->kept += eb_collect(f->mark, 1, &r);
  return r;
}
#define EB_ENTERS(k) eb_frame eb_f; eb_f.mark = eb_top, eb_f.kept = 0, eb_f.up = eb_fp, eb_f.every = (k), eb_fp = &eb_f
#define EB_ENTER EB_ENTERS(0)
#define EB_ENTER_REGION EB_ENTERS(1) /* @region (123d) */

/* A call to itself in tail position (51) is a jump: the parameters take the
   new values, and the region, which only builders older than it point
   into, keeps only what they reach (21c's collection at tail calls). The
   2x rule is as at a return, against what the last collection kept. */
static void eb_tail(eb_frame *f, long n, V **ps, const V *vals) {
  V nv[n > 0 ? n : 1];
  for (long i = 0; i < n; i++) nv[i] = vals[i];
  long region = eb_top - f->mark;
  if (eb_top - eb_base > eb_peak) eb_peak = eb_top - eb_base;
  int in = 0;
  for (long i = 0; i < n; i++) in |= eb_in(nv[i], f->mark);
  if (f->every == 1 ? region > 0 : region > EB_T && (region >= 2 * f->kept || !(in || eb_builders_in(f->mark)))) {
    if (f->every > 2) { /* the evaluator's: its forms may be about to move (148b) */
      if (eb_in(f->first, f->mark)) f->first = 0;
      if (eb_in(f->tail, f->mark)) f->tail = 0;
      if (eb_in((V)f->every, f->mark)) f->every = 2;
    }
    f->kept = eb_collect(f->mark, n, nv);
  }
  for (long i = 0; i < n; i++) *ps[i] = nv[i];
}
#define EB_LEAVE(r) eb_leave(&eb_f, (r))

/* ------------------------------------------------------------- integers */
static V eb_int(long n) {
  if (n >= -(1L << 62) && n < (1L << 62)) return EB_FIX(n);
  V *p = eb_alloc(K_BOX, 1, 0);
  p[1] = (V)n;
  return (V)p;
}
/* A bignum (99): an integer outside i64, K_BIG with fields (sign, limbs),
   the sign EB_FIX(1) or EB_FIX(-1), the limbs a vector of fixnums base
   10^9, least significant first, the last not 0. An integer that fits in
   an i64 is never one, so equal integers are alike. lib/bigint.eb, eb,
   computes with them: the runtime asks it (op a b) through program state
   slot EB_BIGNUM_SLOT (native.eb's), a and b as (sign . limbs). With no
   such slot (a hosted program on its own heap) i64 overflow traps, as in
   a kernel. */
#define EB_BIG_BASE 1000000000L
#define EB_BIGNUM_SLOT 48
static inline int eb_isbig(V v) { return EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == K_BIG; }
static inline int eb_isint(V v) {
  return EB_ISFIX(v) || (EB_ISPTR(v) && (EB_KIND(EB_OBJ(v)) == K_BOX || EB_KIND(EB_OBJ(v)) == K_BIG));
}
static inline long eb_big_sign(V v) { return EB_UNFIX(EB_OBJ(v)[1]); }
static inline V *eb_big_limbs(V v, long *n) { /* its limbs, n of them */
  V *m = EB_OBJ(EB_OBJ(v)[2]);
  *n = EB_NSHOWN(m);
  return m + 1;
}
/* a bignum's decimal text, malloc'd */
static char *eb_big_text(V v) {
  long n;
  V *l = eb_big_limbs(v, &n);
  char *t = malloc((size_t)n * 9 + 3), *q = t;
  if (!t) eb_trap("out of memory");
  if (eb_big_sign(v) < 0) *q++ = '-';
  q += sprintf(q, "%ld", (long)EB_UNFIX(l[n - 1]));
  for (long i = n - 2; i >= 0; i--) q += sprintf(q, "%09ld", (long)EB_UNFIX(l[i]));
  return t;
}
/* sign and limbs (of n, base 10^9, least first) as an integer: a fixnum or
   a box when it fits in an i64 */
static V eb_big_make(long sign, const long *l, long n) {
  while (n > 0 && l[n - 1] == 0) n--;
  if (n == 0) return EB_FIX(0);
  if (n <= 3) {
    __int128 x = 0;
    for (long i = n - 1; i >= 0; i--) x = x * EB_BIG_BASE + l[i];
    if (sign < 0) x = -x;
    if (x >= LONG_MIN && x <= LONG_MAX) return eb_int((long)x);
  }
  V *m = eb_alloc(K_VEC, 0, n);
  for (long i = 0; i < n; i++) m[1 + i] = EB_FIX(l[i]);
  V *p = eb_alloc(K_BIG, 0, 2);
  p[1] = EB_FIX(sign < 0 ? -1 : 1), p[2] = (V)m;
  return (V)p;
}
/* decimal text, [+-]digits, as an integer */
static V eb_big_of_text(const char *s, long len) {
  long sign = 1, i = 0;
  if (i < len && (s[i] == '-' || s[i] == '+')) sign = s[i++] == '-' ? -1 : 1;
  long nd = len - i, n = (nd + 8) / 9;
  long *l = calloc((size_t)(n ? n : 1), sizeof(long));
  if (!l) eb_trap("out of memory");
  for (long k = 0; k < n; k++) { /* limb k: the 9 digits ending 9k from the end */
    long end = len - 9 * k, start = end - 9 < i ? i : end - 9, x = 0;
    for (long j = start; j < end; j++) x = x * 10 + (s[j] - '0');
    l[k] = x;
  }
  V r = eb_big_make(sign, l, n);
  free(l);
  return r;
}
static V eb_big_lit(const char *s) { return eb_big_of_text(s, (long)strlen(s)); } /* a literal in hosted C */
static long eb_big_cmp(V a, V b) { /* integers, one a bignum: -1, 0 or 1 */
  long sa = eb_isbig(a) ? eb_big_sign(a) : 0, sb = eb_isbig(b) ? eb_big_sign(b) : 0;
  if (!eb_isbig(b)) return sa; /* a bignum is past every i64, on its sign's side */
  if (!eb_isbig(a)) return -sb;
  if (sa != sb) return sa < sb ? -1 : 1;
  long na, nb, c = 0;
  V *la = eb_big_limbs(a, &na), *lb = eb_big_limbs(b, &nb);
  if (na != nb) c = na < nb ? -1 : 1;
  for (long i = na - 1; !c && i >= 0; i--)
    if (la[i] != lb[i]) c = (long)la[i] < (long)lb[i] ? -1 : 1;
  return sa * c;
}
static void eb_trap_got(const char *what, V v);
static long eb_ival(V v, const char *who) {
  if (EB_ISFIX(v)) return EB_UNFIX(v);
  if (EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == K_BOX) return (long)EB_OBJ(v)[1];
  char m[96];
  if (eb_isbig(v)) {
    char *t = eb_big_text(v), mt[200];
    snprintf(mt, sizeof mt, "%s: %.40s%s doesn't fit in 64 bits", who, t, strlen(t) > 40 ? "..." : "");
    free(t);
    eb_trap(mt);
  }
  snprintf(m, sizeof m, "%s expects integers", who);
  eb_trap_got(m, v); /* what it was given (148) */
  return 0;
}
/* +, - and * on two fixnums stay fixnums unless 63 bits overflow; then
   they are computed as i64, which traps on overflow as stage 0 does, with
   the result that doesn't fit. */
static void eb_overflow(const char *op, __int128 r) {
  char d[48], m[96];
  int i = sizeof d - 1, neg = r < 0;
  unsigned __int128 u = neg ? -(unsigned __int128)r : (unsigned __int128)r;
  d[i] = 0;
  do d[--i] = (char)('0' + (int)(u % 10)), u /= 10; while (u);
  if (neg) d[--i] = '-';
  snprintf(m, sizeof m, "integer overflow in %s: %s doesn't fit in 64 bits", op, d + i);
  eb_trap(m);
}
/* Floats (80): IEEE doubles, boxed, never mixed with integers; an
   operation on two floats is C's, with no traps. eb_flt_pair says whether
   a and b are both floats, and traps if one is an integer and one a
   float; anything else is left to the integer path's checks. */
static V eb_flt(double x) {
  V *p = eb_alloc(K_FLT, 1, 0);
  memcpy(&p[1], &x, sizeof x);
  return (V)p;
}
static inline int eb_isflt(V v) { return EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == K_FLT; }
static inline double eb_fval_of(V v) {
  double x;
  memcpy(&x, &EB_OBJ(v)[1], sizeof x);
  return x;
}
static int eb_float_text(double x, char *out);
static int eb_num_text(V v, char *out) { /* an integer or a float, as show prints it; out has 40 bytes */
  if (eb_isflt(v)) return eb_float_text(eb_fval_of(v), out);
  if (eb_isbig(v)) {
    char *t = eb_big_text(v);
    int n = strlen(t) > 39 ? sprintf(out, "%.36s...", t) : sprintf(out, "%s", t);
    free(t);
    return n;
  }
  return sprintf(out, "%ld", eb_ival(v, "show"));
}
static int eb_flt_pair(V a, V b, const char *op) {
  int fa = eb_isflt(a), fb = eb_isflt(b);
  if (!(fa || fb)) return 0;
  if (fa && fb) return 1;
  if (eb_isint(a) || eb_isint(b)) {
    char x[40], y[40], m[200];
    eb_num_text(a, x), eb_num_text(b, y);
    snprintf(m, sizeof m, "%s mixes an integer and a float: %s and %s (convert one with int->float or float->int)", op, x, y);
    eb_trap(m);
  }
  return 0;
}
static V eb_number_op(const char *method, V a, V b);
static V eb_big_op(const char *op, const char *sym, V a, V b);
static V eb_add(V a, V b) {
  long r;
  if (EB_ISFIX(a) && EB_ISFIX(b) && !__builtin_add_overflow((long)a, (long)b - 1, &r))
    return (V)r;
  if (eb_flt_pair(a, b, "+")) return eb_flt(eb_fval_of(a) + eb_fval_of(b));
  if ((EB_ISPTR(a) && EB_KIND(EB_OBJ(a)) == K_REC) || (EB_ISPTR(b) && EB_KIND(EB_OBJ(b)) == K_REC)) return eb_number_op("add", a, b);
  if (eb_isbig(a) || eb_isbig(b)) return eb_big_op("add", "+", a, b);
  long x = eb_ival(a, "+"), y = eb_ival(b, "+");
  if (__builtin_add_overflow(x, y, &r)) return eb_big_op("add", "+", a, b);
  return eb_int(r);
}
static V eb_sub(V a, V b) {
  long r;
  if (EB_ISFIX(a) && EB_ISFIX(b) && !__builtin_sub_overflow((long)a, (long)b - 1, &r))
    return (V)r;
  if (eb_flt_pair(a, b, "-")) return eb_flt(eb_fval_of(a) - eb_fval_of(b));
  if ((EB_ISPTR(a) && EB_KIND(EB_OBJ(a)) == K_REC) || (EB_ISPTR(b) && EB_KIND(EB_OBJ(b)) == K_REC)) return eb_number_op("sub", a, b);
  if (eb_isbig(a) || eb_isbig(b)) return eb_big_op("sub", "-", a, b);
  long x = eb_ival(a, "-"), y = eb_ival(b, "-");
  if (__builtin_sub_overflow(x, y, &r)) return eb_big_op("sub", "-", a, b);
  return eb_int(r);
}
static V eb_neg(V a) { /* (- a): a float's sign flipped, so (- 0.0) is -0.0 */
  if (eb_isflt(a)) return eb_flt(-eb_fval_of(a));
  if (EB_ISPTR(a) && EB_KIND(EB_OBJ(a)) == K_REC) return eb_number_op("neg", a, EB_UNSET);
  return eb_sub(EB_FIX(0), a);
}
static V eb_mul(V a, V b) {
  if (eb_flt_pair(a, b, "*")) return eb_flt(eb_fval_of(a) * eb_fval_of(b));
  if ((EB_ISPTR(a) && EB_KIND(EB_OBJ(a)) == K_REC) || (EB_ISPTR(b) && EB_KIND(EB_OBJ(b)) == K_REC)) return eb_number_op("mul", a, b);
  if (eb_isbig(a) || eb_isbig(b)) return eb_big_op("mul", "*", a, b);
  long r, x = eb_ival(a, "*"), y = eb_ival(b, "*");
  if (__builtin_mul_overflow(x, y, &r)) return eb_big_op("mul", "*", a, b);
  return eb_int(r);
}
/* +% -% *% (36): the i64 result modulo 2^64, as C's unsigned arithmetic gives it */
static V eb_add_wrap(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "+%") + (uint64_t)eb_ival(b, "+%"))); }
static V eb_sub_wrap(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "-%") - (uint64_t)eb_ival(b, "-%"))); }
static V eb_mul_wrap(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "*%") * (uint64_t)eb_ival(b, "*%"))); }
/* an i64 as 64 bits (133a): shifts are by 0 to 63 */
static inline long eb_shift(V n, const char *who) {
  long k = eb_ival(n, who);
  if (k < 0 || k > 63) eb_trap("a shift is by 0 to 63 bits");
  return k;
}
static inline uint64_t eb_divisor(V b, const char *who) {
  long y = eb_ival(b, who);
  if (y == 0) eb_trap("ZeroDivisionError: division by zero");
  return (uint64_t)y;
}
static V eb_bit_and(V a, V b) { return eb_int(eb_ival(a, "bit-and") & eb_ival(b, "bit-and")); }
static V eb_bit_or(V a, V b) { return eb_int(eb_ival(a, "bit-or") | eb_ival(b, "bit-or")); }
static V eb_bit_xor(V a, V b) { return eb_int(eb_ival(a, "bit-xor") ^ eb_ival(b, "bit-xor")); }
static V eb_bit_not(V a) { return eb_int(~eb_ival(a, "bit-not")); }
static V eb_bit_count(V a) { return EB_FIX(__builtin_popcountll((uint64_t)eb_ival(a, "bit-count"))); }
static V eb_leading_zeros(V a) { long x = eb_ival(a, "leading-zeros"); return EB_FIX(x ? __builtin_clzll((uint64_t)x) : 64); }
static V eb_trailing_zeros(V a) { long x = eb_ival(a, "trailing-zeros"); return EB_FIX(x ? __builtin_ctzll((uint64_t)x) : 64); }
static V eb_bit_shl(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "bit-shl") << eb_shift(b, "bit-shl"))); }
static V eb_bit_shr(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "bit-shr") >> eb_shift(b, "bit-shr"))); }
static V eb_bit_sar(V a, V b) { return eb_int(eb_ival(a, "bit-sar") >> eb_shift(b, "bit-sar")); }
static V eb_udiv(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "unsigned-div") / eb_divisor(b, "unsigned-div"))); }
static V eb_umod(V a, V b) { return eb_int((long)((uint64_t)eb_ival(a, "unsigned-mod") % eb_divisor(b, "unsigned-mod"))); }
static V eb_uless(V a, V b) { return EB_BOOL((uint64_t)eb_ival(a, "unsigned-less") < (uint64_t)eb_ival(b, "unsigned-less")); }
static V eb_div(V a, V b) { /* rounds towards minus infinity, as msp's /; a float's is IEEE's */
  if (eb_flt_pair(a, b, "/")) return eb_flt(eb_fval_of(a) / eb_fval_of(b));
  if (b == EB_FIX(0) && eb_isint(a)) eb_trap("ZeroDivisionError: division by zero");
  if (eb_isbig(a) || eb_isbig(b)) return eb_big_op("div", "/", a, b);
  long x = eb_ival(a, "/"), y = eb_ival(b, "/");
  if (y == 0) eb_trap("ZeroDivisionError: division by zero");
  if (x == LONG_MIN && y == -1) return eb_big_op("div", "/", a, b);
  long q = x / y;
  return eb_int((x % y != 0 && (x < 0) != (y < 0)) ? q - 1 : q);
}
/* .ella's / and // (147). x / y of integers, as the nearest double: exact
   division up to 2^53; past it, 64 bits or more of the quotient and
   whether anything is left, rounded once. */
static double eb_ratio(long x, long y) {
  if ((unsigned long)x + (1UL << 53) <= 1UL << 54 && (unsigned long)y + (1UL << 53) <= 1UL << 54) return (double)x / (double)y;
  unsigned __int128 n = x < 0 ? -(unsigned long)x : (unsigned long)x, d = y < 0 ? -(unsigned long)y : (unsigned long)y;
  if (!n) return 0.0;
  int s = 63 + __builtin_clzl((unsigned long)n);
  n <<= s;
  double q = ldexp((double)(n / d | (n % d != 0)), -s);
  return (x < 0) != (y < 0) ? -q : q;
}
static V eb_int_to_float(V n);
static V eb_float_to_int(V v);
static double eb_big_ratio(V a, V b);
static double eb_num_val(V v, const char *op) {
  if (eb_isflt(v)) return eb_fval_of(v);
  if (eb_isint(v)) return eb_fval_of(eb_int_to_float(v));
  char m[64];
  snprintf(m, sizeof m, "%s expects numbers", op);
  eb_trap_got(m, v);
  return 0;
}
static V eb_float_div(V a, V b) {
  if (eb_isint(a) && eb_isint(b)) {
    if (b == EB_FIX(0)) eb_trap("ZeroDivisionError: division by zero");
    return eb_flt(eb_isbig(a) || eb_isbig(b) ? eb_big_ratio(a, b) : eb_ratio(eb_ival(a, "/"), eb_ival(b, "/")));
  }
  double x = eb_num_val(a, "/"), y = eb_num_val(b, "/");
  return eb_flt(x / y);
}
static double eb_floor_ratio(double x, double y) { /* the floor of the exact quotient, as Python's */
  double m = fmod(x, y), q = (x - m) / y;
  if (m != 0 && (m < 0) != (y < 0)) q -= 1;
  double f = floor(q);
  return q - f > 0.5 ? f + 1 : f;
}
static V eb_floor_div(V a, V b) {
  if (eb_isint(a) && eb_isint(b)) return eb_div(a, b);
  double x = eb_num_val(a, "//"), y = eb_num_val(b, "//");
  if (y == 0) eb_trap("ZeroDivisionError: division by zero");
  return eb_float_to_int(eb_flt(eb_floor_ratio(x, y)));
}
static V eb_mod(V a, V b) {
  if (b == EB_FIX(0) && eb_isint(a)) eb_trap("ZeroDivisionError: division by zero");
  if (eb_isbig(a) || eb_isbig(b)) return eb_big_op("mod", "mod", a, b);
  long x = eb_ival(a, "mod"), y = eb_ival(b, "mod");
  if (y == 0) eb_trap("ZeroDivisionError: division by zero");
  if (y == -1) return EB_FIX(0);
  long r = x % y;
  return eb_int((r != 0 && (r < 0) != (y < 0)) ? r + y : r);
}
static long eb_order(V a, V b, const char *who);
static inline long eb_cmp(V a, V b, const char *who) {
  if (EB_ISFIX(a) && EB_ISFIX(b)) return (long)a < (long)b ? -1 : a != b;
  return eb_order(a, b, who);
}
/* a float's comparisons are IEEE's: any with NaN is false */
#define EB_CMP(a, b, op, name) \
  (EB_ISFIX(a) && EB_ISFIX(b) ? EB_BOOL((long)(a) op (long)(b)) \
   : eb_flt_pair((a), (b), name) ? EB_BOOL(eb_fval_of(a) op eb_fval_of(b)) \
   : EB_BOOL(eb_cmp((a), (b), name) op 0))
static V eb_lt(V a, V b) { return EB_CMP(a, b, <, "<"); }
static V eb_gt(V a, V b) { return EB_CMP(a, b, >, ">"); }
static V eb_le(V a, V b) { return EB_CMP(a, b, <=, "<="); }
static V eb_ge(V a, V b) { return EB_CMP(a, b, >=, ">="); }
static int eb_eqv(V a, V b);
/* =: integers by value, floats as IEEE (0.0 = -0.0, never NaN), anything
   else as eq? does, as the native evaluator's = (Python's ==, 63) */
static inline V eb_num_eq(V a, V b) {
  if (EB_ISFIX(a) && EB_ISFIX(b)) return EB_BOOL(a == b);
  if (eb_flt_pair(a, b, "=")) return EB_BOOL(eb_fval_of(a) == eb_fval_of(b));
  return EB_BOOL(eb_eqv(a, b));
}

/* ------------------------------------------------------------- floats (80) */
/* A float's text: the shortest that reads back to it, laid out as Python's
   repr lays it out (positional from 1e-4 to below 1e16, else d.ddde+XX),
   the infinities and NaN as +inf.0, -inf.0 and +nan.0. The digits are the
   nearest of the fewest that read back, or, for a power of two (whose
   lower gap is half its upper), the next decimal up, as Gay's shortest
   (Python's) has them. */
static int eb_float_text(double x, char *out) {
  if (x != x) return sprintf(out, "+nan.0");
  if (isinf(x)) return sprintf(out, x > 0 ? "+inf.0" : "-inf.0");
  char e[40], d[24], t[48];
  int nd = 0, ex = 0, neg = signbit(x) != 0;
  for (int p = 1; p <= 17; p++) {
    snprintf(e, sizeof e, "%.*e", p - 1, x);
    char *q = e + neg;
    nd = 0;
    for (; *q && *q != 'e'; q++)
      if (*q != '.') d[nd++] = *q;
    ex = atoi(q + 1);
    if (strtod(e, NULL) == x) break;
    int i = nd - 1; /* the next decimal up, in magnitude */
    char u[24];
    memcpy(u, d, (size_t)nd);
    while (i >= 0 && u[i] == '9') u[i--] = '0';
    int ux = ex;
    if (i < 0) u[0] = '1', ux++;
    else u[i]++;
    snprintf(t, sizeof t, "%s%c.%.*se%d", neg ? "-" : "", u[0], nd - 1, u + 1, ux);
    if (strtod(t, NULL) == x) {
      memcpy(d, u, (size_t)nd), ex = ux;
      break;
    }
  }
  while (nd > 1 && d[nd - 1] == '0') nd--;
  int decpt = ex + 1, n = 0;
  if (neg) out[n++] = '-';
  if (decpt > -4 && decpt <= 16) {
    if (decpt <= 0) {
      out[n++] = '0', out[n++] = '.';
      for (int i = 0; i < -decpt; i++) out[n++] = '0';
      for (int i = 0; i < nd; i++) out[n++] = d[i];
    } else if (decpt >= nd) {
      for (int i = 0; i < nd; i++) out[n++] = d[i];
      for (int i = nd; i < decpt; i++) out[n++] = '0';
      out[n++] = '.', out[n++] = '0';
    } else {
      for (int i = 0; i < nd; i++) {
        if (i == decpt) out[n++] = '.';
        out[n++] = d[i];
      }
    }
    out[n] = 0;
    return n;
  }
  out[n++] = d[0];
  if (nd > 1) {
    out[n++] = '.';
    for (int i = 1; i < nd; i++) out[n++] = d[i];
  }
  return n + sprintf(out + n, "e%c%02d", ex < 0 ? '-' : '+', ex < 0 ? -ex : ex);
}
/* t is a float's text: [+-]digits[.digits][e[+-]digits], with a . or an
   e, or one of +inf.0 -inf.0 +nan.0 */
static int eb_float_syntax(const char *t, long n) {
  if ((n == 6 && (!memcmp(t, "+inf.0", 6) || !memcmp(t, "-inf.0", 6) || !memcmp(t, "+nan.0", 6)))) return 1;
  long i = 0, dot = 0, exp = 0;
  if (i < n && (t[i] == '+' || t[i] == '-')) i++;
  long s = i;
  while (i < n && t[i] >= '0' && t[i] <= '9') i++;
  if (i == s) return 0;
  if (i < n && t[i] == '.') {
    s = ++i, dot = 1;
    while (i < n && t[i] >= '0' && t[i] <= '9') i++;
    if (i == s) return 0;
  }
  if (i < n && t[i] == 'e') {
    i++, exp = 1;
    if (i < n && (t[i] == '+' || t[i] == '-')) i++;
    s = i;
    while (i < n && t[i] >= '0' && t[i] <= '9') i++;
    if (i == s) return 0;
  }
  return i == n && (dot || exp);
}
static V eb_float_p(V x) { return EB_BOOL(eb_isflt(x)); }
static V eb_num_p(V x) { return EB_BOOL(eb_isint(x) || eb_isflt(x)); }
static void eb_said(FILE *o, V v);
static void eb_trap_got(const char *what, V v) { /* "what, got v" */
  static char buf[512];
  FILE *o = fmemopen(buf, sizeof buf - 1, "w");
  fprintf(o, "%s, got ", what);
  eb_said(o, v);
  fclose(o);
  eb_trap(buf);
}
static double eb_fval(V v, const char *who) {
  if (eb_isflt(v)) return eb_fval_of(v);
  char m[96];
  snprintf(m, sizeof m, "%s expects a float", who);
  eb_trap_got(m, v);
  return 0;
}
static V eb_as_f32(V x) { return eb_flt((double)(float)eb_fval(x, "as-f32")); } /* the nearest float of 32 bits (136a) */
static V eb_int_to_float(V n) {
  if (!eb_isint(n)) eb_trap_got("int->float expects an integer", n);
  if (eb_isbig(n)) { /* its text, read as C reads a double: rounded correctly (99) */
    char *t = eb_big_text(n);
    double x = strtod(t, NULL);
    free(t);
    return eb_flt(x);
  }
  return eb_flt((double)eb_ival(n, "int->float"));
}
static V eb_float_to_int(V v) {
  double x = eb_fval(v, "float->int");
  if (isfinite(x) && !(x >= -9223372036854775808.0 && x < 9223372036854775808.0)) { /* a bignum (99): x is whole */
    char t[400];
    int n = snprintf(t, sizeof t, "%.0f", x);
    return eb_big_of_text(t, n);
  }
  if (!(x >= -9223372036854775808.0 && x < 9223372036854775808.0)) { /* NaN fails both */
    char t[40], m[120];
    eb_float_text(x, t);
    snprintf(m, sizeof m, "float->int: %s is out of the integer range", t);
    eb_trap(m);
  }
  return eb_int((long)x);
}
static V eb_float_string(V v);
static V eb_string_float(V s);
#define EB_LIBM1(name, f, who) \
  static V name(V x) { return eb_flt(f(eb_fval(x, who))); }
EB_LIBM1(eb_sqrt, sqrt, "sqrt") EB_LIBM1(eb_exp, exp, "exp") EB_LIBM1(eb_log, log, "log")
EB_LIBM1(eb_sin, sin, "sin") EB_LIBM1(eb_cos, cos, "cos") EB_LIBM1(eb_tan, tan, "tan")
EB_LIBM1(eb_atan, atan, "atan") EB_LIBM1(eb_floor, floor, "floor") EB_LIBM1(eb_ceiling, ceil, "ceiling")
EB_LIBM1(eb_truncate, trunc, "truncate") EB_LIBM1(eb_round, nearbyint, "round")
static V eb_atan2(V y, V x) { return eb_flt(atan2(eb_fval(y, "atan2"), eb_fval(x, "atan2"))); }
static V eb_pow(V x, V y) { return eb_flt(pow(eb_fval(x, "pow"), eb_fval(y, "pow"))); }

/* ------------------------------------------------------------- symbols */
static unsigned long eb_hash(const char *s) {
  unsigned long h = 14695981039346656037UL; /* FNV-1a */
  for (; *s; s++) h = (h ^ (unsigned char)*s) * 1099511628211UL;
  return h;
}
static V eb_intern(const char *name) {
  if (2 * (eb_nsyms + 1) > eb_sym_slots) { /* keep the table at most half full */
    long n = eb_sym_slots ? 2 * eb_sym_slots : 256;
    long *t = calloc(n, sizeof(long));
    for (long i = 0; i < eb_nsyms; i++) {
      unsigned long h = eb_hash(eb_sym_names[i]) & (n - 1);
      while (t[h]) h = (h + 1) & (n - 1);
      t[h] = i + 1;
    }
    free(eb_sym_table);
    eb_sym_table = t, eb_sym_slots = n;
  }
  unsigned long h = eb_hash(name) & (eb_sym_slots - 1);
  for (; eb_sym_table[h]; h = (h + 1) & (eb_sym_slots - 1))
    if (strcmp(eb_sym_names[eb_sym_table[h] - 1], name) == 0)
      return ((V)(eb_sym_table[h] - 1) << 3) | 6;
  if (eb_nsyms == eb_sym_cap) {
    eb_sym_cap = eb_sym_cap ? 2 * eb_sym_cap : 64;
    eb_sym_names = realloc(eb_sym_names, eb_sym_cap * sizeof(char *));
  }
  eb_sym_names[eb_nsyms] = strdup(name);
  eb_sym_table[h] = eb_nsyms + 1;
  return ((V)eb_nsyms++ << 3) | 6;
}
static const char *eb_sym_name(V s) { return eb_sym_names[s >> 3]; }

/* ------------------------------------------------------------- objects */
static inline int eb_kind_is(V v, long k) { return EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == k; }
static inline int eb_is_pair(V v) { return EB_ISRUN(v) || eb_kind_is(v, K_PAIR); }
static inline V eb_pcar(V v) { /* v a pair, or in a run */
  if (!EB_ISRUN(v)) return EB_OBJ(v)[1];
  V *r = EB_RUN_OBJ(v);
  long off = EB_RUN_OFF(v);
  return EB_RUN_RANGE(r) ? EB_FIX((long)r[1] + off) : r[1 + off];
}
static V eb_range_of(long from, long n) { /* from, from + 1, ...: n of them, fixnums */
  if (n <= 0) return EB_NIL;
  V *r = eb_alloc(K_RUN, 2, 1);
  r[1] = (V)from, r[2] = (V)n, r[3] = EB_NIL;
  return eb_run_ref(r, 0);
}
static inline V eb_run_drop(V *r, long off) { /* r's elements from off on, off < its length */
  return off <= EB_RUN_MAX ? eb_run_ref(r, off) : eb_range_of((long)r[1] + off, (long)r[2] - off);
}
static inline V eb_pcdr(V v) {
  if (!EB_ISRUN(v)) return EB_OBJ(v)[2];
  V *r = EB_RUN_OBJ(v);
  long off = EB_RUN_OFF(v) + 1, n = EB_RUN_N(r);
  return off < n ? eb_run_drop(r, off) : EB_RUN_TAIL(r);
}
static inline V eb_cons(V a, V d) {
  V *p = eb_alloc(K_PAIR, 0, 2);
  p[1] = a, p[2] = d;
  return (V)p;
}
/* A trap that names the value, in stage 0's words ("car of 10", 63) */
static void eb_show(FILE *o, V v, int top);
static void eb_said(FILE *o, V v);
static void eb_trap_of(const char *what, V v, const char *after) {
  char m[512];
  FILE *o = fmemopen(m, sizeof m - 1, "w");
  if (!o) eb_trap(what);
  fputs(what, o), eb_said(o, v), fputs(after, o);
  fclose(o);
  eb_trap(m);
}
/* A condition (90b): true or false, else an error naming the form and the value */
static void eb_cond_fail(V v, const char *form) {
  char w[64];
  snprintf(w, sizeof w, "%s: the condition is ", form);
  eb_trap_of(w, v, ", not a bool");
}
static inline int eb_cond(V v, const char *form) {
  if (v == EB_TRUE) return 1;
  if (v != EB_FALSE) eb_cond_fail(v, form);
  return 0;
}
static inline int eb_is_code(V x);
static V eb_cond_last(V v, const char *form) { /* and/or's last operand: a bool, or code (R2) */
  if (v != EB_TRUE && v != EB_FALSE && !eb_is_code(v)) eb_cond_fail(v, form);
  return v;
}
static inline V eb_car(V p) {
  if (!eb_is_pair(p)) eb_trap_of("car of ", p, "");
  return eb_pcar(p);
}
static inline V eb_cdr(V p) {
  if (!eb_is_pair(p)) eb_trap_of("cdr of ", p, "");
  return eb_pcdr(p);
}
/* (list-drop xs k): xs after k cdrs, jumping inside runs; (list-length xs)
   (126: base.eb's nth and length) */
static V eb_list_drop(V xs, V k) {
  long n = eb_ival(k, "list-drop");
  while (n > 0) {
    if (EB_ISRUN(xs)) {
      V *r = EB_RUN_OBJ(xs);
      long off = EB_RUN_OFF(xs), left = EB_RUN_N(r) - off;
      if (n < left) return eb_run_drop(r, off + n);
      n -= left, xs = EB_RUN_TAIL(r);
    } else xs = eb_cdr(xs), n--;
  }
  return xs;
}
static V eb_count_of(V x);
static V eb_list_length(V xs) {
  long n = 0;
  if (xs != EB_NIL && !EB_ISRUN(xs) && !eb_kind_is(xs, K_PAIR)) return eb_count_of(xs);
  while (xs != EB_NIL) {
    if (EB_ISRUN(xs)) {
      V *r = EB_RUN_OBJ(xs);
      n += EB_RUN_N(r) - EB_RUN_OFF(xs), xs = EB_RUN_TAIL(r);
    } else xs = eb_cdr(xs), n++;
  }
  return EB_FIX(n);
}
static V eb_string(const char *s, long n) {
  V *p = eb_alloc(K_STR, 1 + (n + 8) / 8, 0);
  p[1] = (V)n;
  memcpy(p + 2, s, n);
  ((char *)(p + 2))[n] = 0;
  return (V)p;
}
#define EB_STR_LEN(v) ((long)EB_OBJ(v)[1])
#define EB_STR_BYTES(v) ((const char *)(EB_OBJ(v) + 2))
static V eb_float_string(V v) {
  char t[40];
  return eb_string(t, eb_float_text(eb_fval(v, "float->string"), t));
}
static V eb_string_float(V s) { /* #f, if s isn't a float's text */
  if (!eb_kind_is(s, K_STR)) eb_trap_got("string->float expects a string", s);
  const char *t = EB_STR_BYTES(s);
  long n = EB_STR_LEN(s);
  if (!eb_float_syntax(t, n)) return EB_FALSE;
  if (t[1] == 'i') return eb_flt(t[0] == '-' ? -INFINITY : INFINITY);
  if (t[1] == 'n') return eb_flt(NAN);
  return eb_flt(strtod(t, NULL));
}
static V eb_vector(long n, const V *xs) {
  V *p = eb_alloc(K_VEC, 0, n);
  if (n) memcpy(p + 1, xs, n * sizeof(V));
  return (V)p;
}
/* a vector, or what a vector builder holds so far (49) */
static const V *eb_vec_view(V v, long *n, const char *who) {
  if (eb_kind_is(v, K_VEC)) {
    *n = EB_NFIELDS(EB_OBJ(v));
    return EB_OBJ(v) + 1;
  }
  if (eb_kind_is(v, K_BLD) && EB_OBJ(v)[1] && ((eb_bld *)EB_OBJ(v)[1])->kind == B_VEC) {
    *n = ((eb_bld *)EB_OBJ(v)[1])->n;
    return ((eb_bld *)EB_OBJ(v)[1])->slots;
  }
  char m[96];
  snprintf(m, sizeof m, "%s: not a vector", who);
  eb_trap(m);
  return 0;
}
static void eb_index_trap(const char *who, long k, long n) {
  char m[160];
  snprintf(m, sizeof m, "%s: index %ld out of range for length %ld", who, k, n);
  eb_trap(m);
}
static long eb_index(V i, const char *who, long n) { /* i, when it is in [0, n): past 64 bits it is only out of range (154) */
  if (EB_ISFIX(i) && EB_UNFIX(i) >= 0 && EB_UNFIX(i) < n) return EB_UNFIX(i);
  if (eb_isbig(i)) {
    char *t = eb_big_text(i);
    size_t z = strlen(t) + strlen(who) + 80;
    char *m = malloc(z); /* leaked: eb_trap doesn't return */
    snprintf(m, z, "%s: index %s out of range for length %ld", who, t, n);
    free(t);
    eb_trap(m);
  }
  eb_index_trap(who, eb_ival(i, who), n);
  return 0;
}
static V eb_vector_ref(V v, V i) {
  long n;
  const V *xs = eb_vec_view(v, &n, "vector-ref");
  return xs[eb_index(i, "vector-ref", n)];
}
/* x[i] in compiled code (119): a vector's or a string's element at a fixnum
   in range, read in place; 0 for anything else, which the call to index
   (the native program's, through the evaluator) then decides, its errors
   included */
static inline int eb_index_fast(V x, V i, V *out) {
  if (!EB_ISFIX(i) || !EB_ISPTR(x)) return 0;
  unsigned long k = (unsigned long)EB_UNFIX(i);
  V *p = EB_OBJ(x);
  long kind = EB_KIND(p);
  if (kind == K_VEC && k < (unsigned long)EB_NSHOWN(p)) return *out = p[1 + k], 1;
  if (kind == K_STR && k < (unsigned long)EB_STR_LEN(x)) return *out = EB_FIX((unsigned char)EB_STR_BYTES(x)[k]), 1;
  return 0;
}
/* x[i] where x is known to be a vector, or a string (120: a site's profile,
   and a guard on x's kind): i a fixnum in range, or 0 */
static inline int eb_vec_at(V x, V i, V *out) {
  if (!EB_ISFIX(i) || (unsigned long)EB_UNFIX(i) >= (unsigned long)EB_NSHOWN(EB_OBJ(x))) return 0;
  return *out = EB_OBJ(x)[1 + EB_UNFIX(i)], 1;
}
/* x[i] as one expression (121c): g, x's kind guard; slow, index's call */
/* g, the site's kind guard: when it fails, counted (120e), so the tiers can
   compile the function again for what it now sees */
#define EB_VEC_AT(g, x, i, slow) \
  (!(g) ? (EB_SH.guard_fails++, (slow)) \
   : EB_ISFIX(i) && (unsigned long)EB_UNFIX(i) < (unsigned long)EB_NSHOWN(EB_OBJ(x)) ? EB_OBJ(x)[1 + EB_UNFIX(i)] : (slow))
#define EB_STR_AT(g, x, i, slow) \
  (!(g) ? (EB_SH.guard_fails++, (slow)) \
   : EB_ISFIX(i) && (unsigned long)EB_UNFIX(i) < (unsigned long)EB_STR_LEN(x) \
       ? EB_FIX((unsigned char)EB_STR_BYTES(x)[EB_UNFIX(i)]) : (slow))
static inline int eb_str_at(V x, V i, V *out) {
  if (!EB_ISFIX(i) || (unsigned long)EB_UNFIX(i) >= (unsigned long)EB_STR_LEN(x)) return 0;
  return *out = EB_FIX((unsigned char)EB_STR_BYTES(x)[EB_UNFIX(i)]), 1;
}
/* unchecked-ref (73): an index a proof says is in bounds, which only the
   standard library emits (28, 40). The vector's kind is still checked, since
   a proof is about its index alone; the index isn't, but in a debug build
   (MSP_CHECK_PROOFS, as a kernel's msp_proof), where a false proof traps. */
static V eb_vector_ref_proved(V v, V i) {
  long n;
  const V *xs = eb_vec_view(v, &n, "vector-ref");
#ifdef MSP_CHECK_PROOFS
  long k = EB_ISFIX(i) ? EB_UNFIX(i) : -1;
  if (k < 0 || k >= n) eb_trap("false proof: index out of range");
  return xs[k];
#else
  (void)n;
  return xs[EB_UNFIX(i)];
#endif
}
static V eb_vector_length(V v) {
  long n;
  eb_vec_view(v, &n, "vector-length");
  return EB_FIX(n);
}

static V eb_string_length(V s) {
  if (!eb_kind_is(s, K_STR)) eb_trap("string-length: not a string");
  return EB_FIX(EB_STR_LEN(s));
}
static V eb_string_ref(V s, V i) {
  if (!eb_kind_is(s, K_STR)) eb_trap("string-ref: not a string");
  return EB_FIX((unsigned char)EB_STR_BYTES(s)[eb_index(i, "string-ref", EB_STR_LEN(s))]);
}
static V eb_string_append(long n, const V *xs) {
  long len = 0;
  for (long i = 0; i < n; i++) {
    if (!eb_kind_is(xs[i], K_STR)) eb_trap("string-append: not a string");
    len += EB_STR_LEN(xs[i]);
  }
  V *p = eb_alloc(K_STR, 1 + (len + 8) / 8, 0);
  p[1] = (V)len;
  char *d = (char *)(p + 2);
  for (long i = 0; i < n; i++) {
    memcpy(d, EB_STR_BYTES(xs[i]), EB_STR_LEN(xs[i]));
    d += EB_STR_LEN(xs[i]);
  }
  *d = 0;
  return (V)p;
}
static V eb_substring(V s, V a, V z) {
  if (!eb_kind_is(s, K_STR)) eb_trap("substring: not a string");
  long i = eb_ival(a, "substring"), j = eb_ival(z, "substring"), n = EB_STR_LEN(s);
  const unsigned char *b = (const unsigned char *)EB_STR_BYTES(s);
  char m[128];
  if (i < 0 || i > j || j > n) {
    snprintf(m, sizeof m, "substring: %ld..%ld out of range for length %ld", i, j, n);
    eb_trap(m);
  }
  if ((i < n && (b[i] & 0xc0) == 0x80) || (j < n && (b[j] & 0xc0) == 0x80)) { /* as stage 0 refuses */
    snprintf(m, sizeof m, "substring: %ld..%ld splits a UTF-8 character", i, j);
    eb_trap(m);
  }
  return eb_string(EB_STR_BYTES(s) + i, j - i);
}
static V eb_string_find(V s, V t, V i) { /* (string-find s t i) (100): the first j >= i with t at j in s, or -1 */
  if (!eb_kind_is(s, K_STR) || !eb_kind_is(t, K_STR)) eb_trap("string-find: not a string");
  long k = eb_ival(i, "string-find"), n = EB_STR_LEN(s), m = EB_STR_LEN(t);
  if (k < 0 || k > n) {
    char msg[96];
    snprintf(msg, sizeof msg, "string-find: index %ld out of range for length %ld", k, n);
    eb_trap(msg);
  }
  const char *b = EB_STR_BYTES(s), *p = EB_STR_BYTES(t);
  if (m == 0) return EB_FIX(k);
  for (long j = k; j + m <= n; j++) {
    const char *q = memchr(b + j, p[0], (size_t)(n - m - j + 1));
    if (!q) break;
    j = q - b;
    if (memcmp(q, p, (size_t)m) == 0) return EB_FIX(j);
  }
  return EB_FIX(-1);
}
static V eb_string_concat(V xs) { /* the strings of list xs, joined */
  long len = 0;
  for (V p = xs; p != EB_NIL; p = eb_cdr(p)) {
    if (!eb_kind_is(eb_pcar(p), K_STR)) eb_trap("string-concat: not a string");
    len += EB_STR_LEN(eb_pcar(p));
  }
  V *r = eb_alloc(K_STR, 1 + (len + 8) / 8, 0);
  r[1] = (V)len;
  char *d = (char *)(r + 2);
  for (V p = xs; p != EB_NIL; p = eb_pcdr(p)) {
    memcpy(d, EB_STR_BYTES(eb_pcar(p)), EB_STR_LEN(eb_pcar(p)));
    d += EB_STR_LEN(eb_pcar(p));
  }
  *d = 0;
  return (V)r;
}
static V eb_list_to_vector(V xs) {
  long n = 0;
  for (V p = xs; p != EB_NIL; p = eb_cdr(p)) n++;
  V *v = eb_alloc(K_VEC, 0, n);
  long i = 1;
  for (V p = xs; p != EB_NIL; p = eb_pcdr(p)) v[i++] = eb_pcar(p);
  return (V)v;
}
static V eb_list_of(long n, const V *xs) {
  V r = EB_NIL;
  while (n >= 2) { /* runs of at most EB_RUN_MAX, the last first (126); allocating never collects */
    long k = n > EB_RUN_MAX ? EB_RUN_MAX : n;
    V *run = eb_alloc(K_RUN, 0, k + 1);
    memcpy(run + 1, xs + (n - k), (size_t)k * sizeof(V));
    run[1 + k] = r;
    r = eb_run_ref(run, 0);
    n -= k;
  }
  if (n == 1) r = eb_cons(xs[0], r);
  return r;
}
/* (int-range a b): the integers from a up to b, b not one of them (145) */
static V eb_int_range(V a, V b) {
  if (EB_ISFIX(a) && EB_ISFIX(b)) return eb_range_of(EB_UNFIX(a), EB_UNFIX(b) - EB_UNFIX(a));
  long n = 0;
  for (V x = a; EB_TRUTHY(eb_lt(x, b)); x = eb_add(x, EB_FIX(1))) n++; /* some past a fixnum: a list */
  V r = EB_NIL;
  while (n-- > 0) r = eb_cons(eb_add(a, EB_FIX(n)), r);
  return r;
}
static V eb_vector_to_list(V v) {
  long n;
  const V *xs = eb_vec_view(v, &n, "vector->list");
  return eb_list_of(n, xs);
}
/* While a test runs (110), program state slot EB_READS_SLOT is a builder
   that read-file pushes each path it reads to (expand.eb's run-test): the
   test's entry in the cache holds each file's digest. */
#define EB_READS_SLOT 55
static void eb_note_read(V path);
static void eb_note_dep(const char *path) { /* the test harnesses' memo (tests/memo.py): what a run read */
  const char *deps = getenv("EB_DEPS_FILE");
  if (!deps) return;
  char *full = realpath(path, NULL);
  FILE *d = full ? fopen(deps, "a") : NULL;
  if (d) {
    fprintf(d, "%s\n", full);
    fclose(d);
  }
  free(full);
}
static V eb_read_file(V path) { /* a file's bytes, as a string */
  if (!eb_kind_is(path, K_STR)) eb_trap("read-file: not a string");
  FILE *f = fopen(EB_STR_BYTES(path), "rb");
  if (!f) { /* its name, and why (158) */
    char why[400];
    snprintf(why, sizeof why, "read-file: can't open %.300s: %s", EB_STR_BYTES(path), strerror(errno));
    eb_trap(why);
  }
  eb_note_read(path);
  eb_note_dep(EB_STR_BYTES(path));
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  if (n <= 0) { /* empty, or one with no size: /proc's, a pipe (139) */
    char *t = 0;
    long cap = 0;
    size_t k;
    n = 0;
    do {
      if (n == cap && !(t = realloc(t, (size_t)(cap = cap ? 2 * cap : 4096)))) eb_trap("out of memory");
      k = fread(t + n, 1, (size_t)(cap - n), f), n += (long)k;
    } while (k > 0);
    fclose(f);
    V s = eb_string(t, n);
    free(t);
    return s;
  }
  V *p = eb_alloc(K_STR, 1 + (n + 8) / 8, 0);
  p[1] = (V)n;
  if (fread(p + 2, 1, n, f) != (size_t)n) eb_trap("read-file: short read");
  ((char *)(p + 2))[n] = 0;
  fclose(f);
  return (V)p;
}
/* A program's stack (62b): the native evaluator recurses as the program
   does, so main raises the stack's limit to the hard limit, as native.py's
   big_stack does, and starts the program again under it. */
/* A program's memory (146). A thread looks at what the program holds, more
   often the nearer it is to the limit: half the machine's memory, or
   --memory=SIZE (K, M or G). Past it neither the stack nor the arena may
   grow: the stack's limit and the arena's end are put where they are, so
   the call that needs more is an error at its own place, and compiled code
   tests nothing. A stack that can't grow is a fault, taken on a stack of its
   own. A try that catches the error gives the memory back. */
#ifndef EB_SHARED_UNIT
#define EB_MEM_SLACK (1L << 20) /* words the arena may still take: the program runs on while its end is set */
static struct { long limit, now; int on, given, stopped; V *end; struct rlimit stack; long page; } eb_mem;
static long eb_mem_held(void) { /* bytes, -1 if /proc can't say */
  char b[128] = {0};
  long size = 0, held = -1;
  int f = open("/proc/self/statm", O_RDONLY);
  if (f < 0) return -1;
  if (read(f, b, sizeof b - 1) > 0) sscanf(b, "%ld %ld", &size, &held);
  close(f);
  return held < 0 ? -1 : held * eb_mem.page;
}
static void eb_mem_trap(void) {
  char m[200];
  long held = eb_mem_held();
  if (held < eb_mem.now) held = eb_mem.now;
  snprintf(m, sizeof m, "out of memory: the program holds %.1f GB, and %s %.1f (--memory=SIZE changes it)", (double)held / (1L << 30),
           eb_mem.given ? "--memory allows" : "half of this machine's is", (double)eb_mem.limit / (1L << 30));
  eb_trap(m);
}
/* The limit is set by the watching thread and undone by the program's: one
   at a time, and what is held measured again, or a limit just undone would
   come back with nobody to undo it. */
static pthread_mutex_t eb_mem_turn = PTHREAD_MUTEX_INITIALIZER;
static void eb_mem_stop(void) {
  struct rlimit s = eb_mem.stack;
  EB_SH.over = 1; /* first: the fault that follows asks */
  if (!eb_mem.stopped) eb_mem.end = eb_end, eb_mem.stopped = 1;
  s.rlim_cur = 1 << 16; /* less than it has: no more */
  setrlimit(RLIMIT_STACK, &s);
  if (eb_top + EB_MEM_SLACK < eb_end) eb_end = eb_top + EB_MEM_SLACK;
}
static void eb_mem_calmed(void) { /* what is past the arena's top and the stack's is nobody's */
  char here, *top = (char *)(((uintptr_t)(eb_top + 1) + (uintptr_t)eb_mem.page) & ~((uintptr_t)eb_mem.page - 1));
  setrlimit(RLIMIT_STACK, &eb_mem.stack);
  EB_SH.over = 0;
  if (!eb_mem.stopped) return;
  eb_mem.stopped = 0;
  eb_end = eb_mem.end;
  madvise(top, (size_t)((char *)(eb_base + EB_RESERVE / sizeof(V)) - top), MADV_DONTNEED);
  madvise(eb_scratch, EB_RESERVE, MADV_DONTNEED);
  FILE *f = fopen("/proc/self/maps", "r"); /* the stack's lowest page */
  char line[512];
  unsigned long lo, hi;
  while (f && fgets(line, sizeof line, f))
    if (sscanf(line, "%lx-%lx", &lo, &hi) == 2 && (uintptr_t)&here >= lo && (uintptr_t)&here < hi) {
      uintptr_t to = ((uintptr_t)&here - (1 << 16)) & ~((uintptr_t)eb_mem.page - 1);
      if (to > lo) madvise((void *)lo, to - lo, MADV_DONTNEED);
      break;
    }
  if (f) fclose(f);
}
__attribute__((noinline)) static void eb_mem_reach(void) { /* the stack grown by what calming takes: a fault with the lock held would keep it */
  volatile char room[1 << 15];
  for (long i = (long)sizeof room - 1; i >= 0; i -= 1024) room[i] = 0;
}
static void eb_mem_calm(void) {
  setrlimit(RLIMIT_STACK, &eb_mem.stack);
  eb_mem_reach();
  pthread_mutex_lock(&eb_mem_turn);
  eb_mem_calmed();
  pthread_mutex_unlock(&eb_mem_turn);
}
static void *eb_mem_watch(void *arg) {
  (void)arg;
  for (;;) {
    long held = eb_mem_held();
    if (held < 0) return 0;
    if (held > eb_mem.limit) {
      pthread_mutex_lock(&eb_mem_turn);
      if ((held = eb_mem_held()) > eb_mem.limit) eb_mem.now = held, eb_mem_stop();
      pthread_mutex_unlock(&eb_mem_turn);
    }
    long us = held > eb_mem.limit ? 2000 : (eb_mem.limit - held) / 20000; /* it takes at most some 10 GB a second */
    struct timespec t = {0, 1000 * (us < 1000 ? 1000 : us > 500000 ? 500000 : us)};
    nanosleep(&t, 0);
  }
}
static void eb_mem_fault(int sig, siginfo_t *i, void *ctx) {
  (void)i, (void)ctx;
  sigset_t s;
  int grows = EB_SH.over;
#ifdef __x86_64__
  uintptr_t sp = (uintptr_t)((ucontext_t *)ctx)->uc_mcontext.gregs[15 /* REG_RSP */], at = (uintptr_t)i->si_addr;
  grows = at < sp + 65536 && at + 65536 > sp; /* a push, a call or a frame's first use */
#endif
  if (!grows || !eb_trap_to) { /* a fault as any other */
    signal(sig, SIG_DFL);
    return;
  }
  sigemptyset(&s), sigaddset(&s, sig), sigprocmask(SIG_UNBLOCK, &s, 0);
  if (EB_SH.over) eb_mem_trap();
  eb_trap("out of stack: the calls are deeper than the stack's limit (ulimit -s)");
}
static void eb_mem_thread(void);
static void eb_mem_start(char **argv) {
  static char own[1 << 16];
  eb_mem.page = sysconf(_SC_PAGESIZE);
  eb_mem.limit = sysconf(_SC_PHYS_PAGES) / 2 * eb_mem.page;
  for (char **a = argv + 1; *a && strncmp(*a, "--", 2) == 0; a++)
    if (strncmp(*a, "--memory=", 9) == 0) {
      char *e;
      double n = strtod(*a + 9, &e);
      long unit = *e == 'K' ? 1L << 10 : *e == 'M' ? 1L << 20 : *e == 'G' ? 1L << 30 : 0;
      if (!(n > 0) || !unit || e[1]) fprintf(stderr, "!! --memory=SIZE: a number and K, M or G, as --memory=4G\n"), exit(2);
      eb_mem.limit = (long)(n * (double)unit), eb_mem.given = 1;
    }
  getrlimit(RLIMIT_STACK, &eb_mem.stack);
  eb_mem.on = 1;
  EB_SH.calm = eb_mem_calm, EB_SH.full = eb_mem_trap, EB_SH.memory = eb_mem.limit;
  stack_t alt = {.ss_sp = own, .ss_size = sizeof own};
  struct sigaction sa = {0};
  sa.sa_sigaction = eb_mem_fault, sa.sa_flags = SA_SIGINFO | SA_ONSTACK;
  if (sigaltstack(&alt, 0) == 0) sigaction(SIGSEGV, &sa, 0);
  eb_mem_thread();
}
static void eb_mem_thread(void) { /* a fork's child needs one of its own */
  pthread_t t;
  sigset_t all, was;
  if (!eb_mem.on) return;
  eb_mem_turn = (pthread_mutex_t)PTHREAD_MUTEX_INITIALIZER; /* at a fork the parent's thread may have had it */
  sigfillset(&all), pthread_sigmask(SIG_BLOCK, &all, &was); /* a signal is the program's to take */
  if (pthread_create(&t, 0, eb_mem_watch, 0) == 0) pthread_detach(t);
  pthread_sigmask(SIG_SETMASK, &was, 0);
}
#endif
static void eb_big_stack(char **argv) {
  struct rlimit r;
  /* Under the debugger (--debug, 115) stdin is read a byte at a time, so
     what this process hasn't used is there for the one exec-self starts. */
  for (char **a = argv + 1; *a && strncmp(*a, "--", 2) == 0; a++)
    if (strcmp(*a, "--debug") == 0) setvbuf(stdin, 0, _IONBF, 0);
  if (getrlimit(RLIMIT_STACK, &r) == 0 && r.rlim_cur != r.rlim_max) {
    r.rlim_cur = r.rlim_max;
    if (setrlimit(RLIMIT_STACK, &r) == 0) execv("/proc/self/exe", argv);
  }
#ifndef EB_SHARED_UNIT
  eb_mem_start(argv);
#endif
}
/* The program's arguments (58): main sets them. */
static V eb_command_line(void) {
  V r = EB_NIL;
  for (int i = eb_argc - 1; i >= 1; i--) r = eb_cons(eb_string(eb_argv[i], (long)strlen(eb_argv[i])), r);
  return r;
}
/* A counter (58): the native evaluator's steps. Past (stop-at! n)'s step
   every step traps (114), so a program's own try can't run on. */
static V eb_tick(void) {
  EB_POLL;
  if (++eb_ticks >= EB_SH.stop_at && EB_SH.stop_at) {
    char m[64];
    snprintf(m, sizeof m, "stopped at step %ld", EB_SH.stop_at);
    eb_trap(m);
  }
  return EB_NIL;
}
static V eb_stop_at(V n) {
  EB_SH.stop_at = eb_ival(n, "stop-at!");
  return EB_NIL;
}
static V eb_tick_count(void) { return EB_FIX(eb_ticks); }
/* (exec-self args): this program again, args its arguments (strings), in
   this process, so its stdin and stdout are this one's (115: the debugger
   steps back by running to an earlier step). stdin goes on from where this
   process has read it to, where it can seek. */
static V eb_exec_self(V args) {
  long n = 0;
  for (V p = args; eb_is_pair(p); p = eb_cdr(p)) n++;
  char **argv = calloc((size_t)n + 2, sizeof *argv);
  argv[0] = eb_argv[0];
  long i = 1;
  for (V p = args; eb_is_pair(p); p = eb_cdr(p)) {
    if (!eb_kind_is(eb_car(p), K_STR)) eb_trap("exec-self: expected a list of strings");
    argv[i++] = strdup(EB_STR_BYTES(eb_car(p)));
  }
  fflush(stdout);
  fflush(stderr);
  long pos = ftell(stdin);
  if (pos >= 0) lseek(0, pos, SEEK_SET);
  execv("/proc/self/exe", argv);
  eb_trap("exec-self: the program didn't start again");
  return EB_NIL;
}
/* (clock-ns) (63): a monotonic clock, in nanoseconds: time-per-call's */
static V eb_clock_ns(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return eb_int((long)t.tv_sec * 1000000000L + t.tv_nsec);
}
/* The program's own state (59): a vector builder a program's main makes
   (eb_state_init) before anything else, at the arena's base, so no
   collection frees it. The native evaluator keeps there what the
   prototype keeps in Interp. A unit hosted-load loads has none. */
static V eb_program_state(void) {
  if (!eb_state) eb_trap("program-state: only a program (hosted-exe) has state");
  return eb_state;
}

/* The memory meters (66): what the object program allocates, traced.
   native.eb gives each object it traces (a pair, a closure, a code value,
   a map) a number, kept in the object (trace-mark), and records which
   traced objects each new object and each call reaches (trace-reach). The
   walk looks through what isn't traced (environments, vectors, builders)
   and stops at what is, and at anything older than the trace (trace-floor!:
   nothing written since then but a builder can point into it), and at the
   global environment. A walk allocates nothing until it is done, so
   addresses stay put while it runs. */
static V eb_trace_floor_set(void) {
  eb_trace_floor = eb_top;
  return EB_NIL;
}
static V eb_trace_mark(V x, V n) { /* a copy of x, numbered n */
  if (EB_ISRUN(x)) x = eb_cons(eb_pcar(x), eb_pcdr(x)); /* a pair in a run: a pair of its own, to number */
  if (!EB_ISPTR(x)) return x;
  V *p = EB_OBJ(x);
  long raw = EB_RAW(p), nf = EB_NSHOWN(p);
  V *q = eb_alloc(EB_KIND(p), raw, nf + 1);
  memcpy(q + 1, p + 1, (size_t)(raw + nf) * sizeof(V));
  q[1 + raw + nf] = n;
  q[0] |= EB_TRACED_BIT;
  return (V)q;
}
static V eb_trace_id(V x) {
  if (!EB_ISPTR(x) || !EB_TRACED(EB_OBJ(x))) return EB_FALSE;
  V *p = EB_OBJ(x);
  return p[EB_RAW(p) + EB_NFIELDS(p)];
}
typedef struct { V *keys; long cap, n; V *todo; long ntodo, captodo; } eb_walk;
static int eb_walk_seen(eb_walk *w, V v) { /* v seen before? (and now it is) */
  if (2 * (w->n + 1) > w->cap) {
    long cap = w->cap ? 2 * w->cap : 1024;
    V *k = calloc((size_t)cap, sizeof(V));
    if (!k) eb_trap("out of memory");
    for (long i = 0; i < w->cap; i++)
      if (w->keys[i]) {
        long j = (long)((w->keys[i] >> 3) * 0x9e3779b97f4a7c15UL >> 20) & (cap - 1);
        while (k[j]) j = (j + 1) & (cap - 1);
        k[j] = w->keys[i];
      }
    free(w->keys);
    w->keys = k, w->cap = cap;
  }
  long j = (long)((v >> 3) * 0x9e3779b97f4a7c15UL >> 20) & (w->cap - 1);
  while (w->keys[j]) {
    if (w->keys[j] == v) return 1;
    j = (j + 1) & (w->cap - 1);
  }
  w->keys[j] = v, w->n++;
  return 0;
}
static void eb_walk_push(eb_walk *w, V v) {
  if (!EB_ISREF(v)) return;
  if (w->ntodo == w->captodo) {
    w->captodo = w->captodo ? 2 * w->captodo : 256;
    w->todo = realloc(w->todo, (size_t)w->captodo * sizeof(V));
    if (!w->todo) eb_trap("out of memory");
  }
  w->todo[w->ntodo++] = v;
}
static void eb_walk_fields(eb_walk *w, V v) {
  if (EB_ISRUN(v)) { /* a pair in a run, walked as a pair */
    eb_walk_push(w, eb_pcar(v)), eb_walk_push(w, eb_pcdr(v));
    return;
  }
  V *p = EB_OBJ(v);
  long kind = EB_KIND(p);
  if (kind == K_STR || kind == K_BOX || kind == K_FLT) return;
  if (kind == K_BLD) {
    eb_bld *b = (eb_bld *)p[1];
    if (b)
      for (long i = 0, n = eb_bld_nslots(b); i < n; i++) eb_walk_push(w, b->slots[i]);
    return;
  }
  long raw = EB_RAW(p), nf = EB_NSHOWN(p);
  for (long i = 0; i < nf; i++) eb_walk_push(w, p[1 + raw + i]);
}
static void eb_walk_free(eb_walk *w) { free(w->keys), free(w->todo); }
/* (trace-reach x fields?) -> the numbers of the traced objects x reaches
   (with fields?, x's fields do: what a new object points to) */
static V eb_trace_reach(V x, V fields) {
  eb_walk w = {0};
  V genv = eb_intern("genv");
  long *ids = 0, nids = 0, capids = 0;
  if (EB_TRUTHY(fields)) {
    if (EB_ISREF(x)) eb_walk_fields(&w, x);
  } else
    eb_walk_push(&w, x);
  while (w.ntodo) {
    V v = w.todo[--w.ntodo];
    if (eb_walk_seen(&w, v)) continue;
    if (EB_ISRUN(v)) { /* untraced, as a pair is: the copy packs only those */
      if (EB_RUN_OBJ(v) >= eb_trace_floor) eb_walk_fields(&w, v);
      continue;
    }
    V *p = EB_OBJ(v);
    if (EB_TRACED(p)) {
      if (nids == capids) {
        capids = capids ? 2 * capids : 16;
        ids = realloc(ids, (size_t)capids * sizeof(long));
        if (!ids) eb_trap("out of memory");
      }
      ids[nids++] = EB_UNFIX(eb_trace_id(v));
      continue;
    }
    if (p < eb_trace_floor && EB_KIND(p) != K_BLD) continue;
    if (EB_KIND(p) == K_REC && p[1] == genv) continue;
    eb_walk_fields(&w, v);
  }
  eb_walk_free(&w);
  V r = EB_NIL;
  for (long i = nids - 1; i >= 0; i--) r = eb_cons(EB_FIX(ids[i]), r);
  free(ids);
  return r;
}
/* (heap-reach v) -> how many pairs, maps, closures and code values v
   reaches (34's heap-objects): what copying v out would copy. A code value
   is one object, its syntax not looked into; nor is the global environment. */
static V eb_heap_reach(V x) {
  eb_walk w = {0};
  V genv = eb_intern("genv"), clo = eb_intern("closure"), code = eb_intern("code");
  long n = 0;
  eb_walk_push(&w, x);
  while (w.ntodo) {
    V v = w.todo[--w.ntodo];
    if (eb_walk_seen(&w, v)) continue;
    if (EB_ISRUN(v)) { /* a pair in a run counts as a pair */
      n++, eb_walk_fields(&w, v);
      continue;
    }
    V *p = EB_OBJ(v);
    long kind = EB_KIND(p);
    if (kind == K_REC && p[1] == genv) continue;
    if (kind == K_PAIR || kind == K_MAP || (kind == K_REC && (p[1] == clo || p[1] == code))) n++;
    if (kind == K_REC && p[1] == code) continue;
    eb_walk_fields(&w, v);
  }
  eb_walk_free(&w);
  return EB_FIX(n);
}
/* (object-words x) -> the words of x's slots: a vector's items, a map's
   table (49's words, natively; as the prototype, no header) */
static V eb_object_words(V x) {
  if (EB_ISRUN(x)) return EB_FIX(2); /* as a pair's */
  if (!EB_ISPTR(x)) return EB_FIX(0);
  return EB_FIX(eb_kind_is(x, K_REC) ? eb_rec_n(x) : EB_NSHOWN(EB_OBJ(x)));
}
/* (kept-words x) -> the words of every object x reaches, headers and all,
   each counted once (123e); not a builder's storage */
static V eb_kept_words(V x) {
  eb_walk w = {0};
  long n = 0;
  eb_walk_push(&w, x);
  while (w.ntodo) {
    V v = w.todo[--w.ntodo];
    if (eb_walk_seen(&w, v)) continue;
    n += EB_ISRUN(v) ? 1 : 1 + EB_RAW(EB_OBJ(v)) + EB_NFIELDS(EB_OBJ(v)); /* a run's element is a word */
    eb_walk_fields(&w, v);
  }
  eb_walk_free(&w);
  return EB_FIX(n);
}
/* (c-temp-path suffix) -> a new file's path in the C cache's directory */
/* (c-exit status): the program ends, its output flushed, with status: the
   native program's run that failed (the prototype's exit 1) */
static V eb_c_exit(V status) {
  int n = (int)eb_ival(status, "c-exit");
  fflush(stdout), fflush(stderr);
  exit(n);
}
static V eb_c_temp_path(V suffix) {
  if (!eb_kind_is(suffix, K_STR)) eb_trap("c-temp-path: expected a string");
  const char *tmp = getenv("TMPDIR");
  char dir[512], path[700];
  snprintf(dir, sizeof dir, "%s/eb-c-%ld", tmp && *tmp ? tmp : "/tmp", (long)getuid());
  mkdir(dir, 0700);
  snprintf(path, sizeof path, "%s/%ld-%ld%s", dir, (long)getpid(), eb_temps++, EB_STR_BYTES(suffix));
  return eb_string(path, (long)strlen(path));
}
static V eb_symbol_string(V x) {
  if (!EB_ISSYM(x)) eb_trap("symbol->string: not a symbol");
  return eb_string(eb_sym_name(x), (long)strlen(eb_sym_name(x)));
}
static V eb_string_symbol(V s) {
  if (!eb_kind_is(s, K_STR)) eb_trap("string->symbol: not a string");
  return eb_intern(EB_STR_BYTES(s));
}

/* A closure: raw words, the C function and its arity; then the values it
   captured. The C function takes the closure first, then the arguments. */
static V eb_closure(void *code, long arity, long n, const V *fv) {
  V *p = eb_alloc(K_CLO, 2, n);
  p[1] = (V)code, p[2] = (V)arity;
  if (n) memcpy(p + 3, fv, n * sizeof(V));
  return (V)p;
}
static void *eb_code_other(V f, long arity); /* below: a function of the native program's evaluator */
/* a call with the wrong number of arguments: the call's error, at its
   position, worded as the evaluator's (121h) */
static void eb_arity_trap(long wants, long got) {
  char m[96];
  snprintf(m, sizeof m, "arity: #<fn> wants %ld got %ld", wants, got);
  eb_trap(m);
}
static inline void *eb_code(V f, long arity) {
  if (!eb_kind_is(f, K_CLO)) return eb_code_other(f, arity);
  if ((long)EB_OBJ(f)[2] != arity) eb_arity_trap((long)EB_OBJ(f)[2], arity);
  return (void *)EB_OBJ(f)[1];
}
#define EB_CALL0(f) ((V(*)(V))eb_code((f), 0))(f)
#define EB_CALL1(f, a) ((V(*)(V, V))eb_code((f), 1))(f, a)
#define EB_CALL2(f, a, b) ((V(*)(V, V, V))eb_code((f), 2))(f, a, b)
#define EB_CALL3(f, a, b, c) ((V(*)(V, V, V, V))eb_code((f), 3))(f, a, b, c)
#define EB_CALL4(f, a, b, c, d) ((V(*)(V, V, V, V, V))eb_code((f), 4))(f, a, b, c, d)
/* A function of more than 4 parameters (121g) takes them as an array: its
   code is V (*)(V self, long n, const V *args) */
#define EB_CALLV(f, n, ...) ((V(*)(V, long, const V *))eb_code((f), (n)))(f, n, __VA_ARGS__) /* ...: the array, a compound literal */
static V eb_call(V f, long n, const V *a) {
  switch (n) {
  case 0: return EB_CALL0(f);
  case 1: return EB_CALL1(f, a[0]);
  case 2: return EB_CALL2(f, a[0], a[1]);
  case 3: return EB_CALL3(f, a[0], a[1], a[2]);
  case 4: return EB_CALL4(f, a[0], a[1], a[2], a[3]);
  }
  return EB_CALLV(f, n, a);
}

/* A record (51): its tag, a symbol, then its fields. */
/* A record of a type marked @unboxed (123e) keeps its floats as raw words:
   its raw words are its tag, with a bit for each of the first 16 fields
   that is a float in the top 16 bits, then those floats, and its fields the
   others, in order. So each record says how it is kept, and one that isn't
   unboxed is of the same type and equal to one that is. */
static V eb_rec_raw_at(V *p, long i) { /* field i of a record with raw floats */
  unsigned m = EB_REC_MASK(p);
  long before = __builtin_popcount(m & ((1u << (i < 16 ? i : 16)) - 1));
  if (i < 16 && (m >> i & 1)) {
    double x;
    memcpy(&x, &p[2 + before], sizeof x);
    return eb_flt(x);
  }
  return p[1 + EB_RAW(p) + i - before];
}
static inline V eb_rec_at(V r, long i) { /* 0: the tag, then the fields */
  V *p = EB_OBJ(r);
  return !EB_REC_RAW(p) ? p[1 + i] : i ? eb_rec_raw_at(p, i - 1) : eb_rec_tag(r);
}
/* *o = r's field i, if r is a tag and the field a float: no box is made of
   one kept raw (123g). i is not negative. */
static inline int eb_field_d(V r, V tag, long i, double *o) {
  if (!eb_kind_is(r, K_REC)) return 0;
  V *p = EB_OBJ(r), x;
  if (EB_REC_RAW(p)) {
    if (eb_rec_tag(r) != tag) return 0;
    unsigned m = EB_REC_MASK(p);
    if (i < 16 && (m >> i & 1)) return memcpy(o, &p[2 + __builtin_popcount(m & ((1u << i) - 1))], sizeof *o), 1;
  } else if (p[1] != tag) return 0;
  if (i >= eb_rec_n(r) - 1) return 0;
  x = eb_rec_at(r, 1 + i);
  if (!eb_isflt(x)) return 0;
  *o = eb_fval_of(x);
  return 1;
}
static V eb_record_unbox(V tag) { /* (record-unbox! tag): records made with it from now on keep their floats raw */
  if (!EB_ISSYM(tag)) eb_trap("record-unbox!: expected a record's tag");
  for (long i = 0; i < EB_SH.nunboxed; i++)
    if (EB_SH.unboxed[i] == tag) return EB_NIL;
  EB_SH.unboxed = realloc(EB_SH.unboxed, (size_t)(EB_SH.nunboxed + 1) * sizeof(V));
  if (!EB_SH.unboxed) { fputs("eb: out of memory\n", stderr); exit(71); }
  EB_SH.unboxed[EB_SH.nunboxed++] = tag;
  return EB_NIL;
}
static V eb_make_record_raw(long n, const V *xs) { /* 0: its type isn't marked, or it has no float */
  long k = 0;
  while (k < EB_SH.nunboxed && EB_SH.unboxed[k] != xs[0]) k++;
  if (k == EB_SH.nunboxed) return 0;
  unsigned m = 0;
  for (long i = 0; i < n - 1 && i < 16; i++) m |= (unsigned)eb_isflt(xs[1 + i]) << i;
  if (!m) return 0;
  long nf = __builtin_popcount(m), f = 0, o = 0;
  V *p = eb_alloc(K_REC, 1 + nf, n - 1 - nf);
  p[1] = xs[0] | (V)m << 48;
  for (long i = 0; i < n - 1; i++)
    if (i < 16 && (m >> i & 1)) p[2 + f++] = EB_OBJ(xs[1 + i])[1];
    else p[2 + nf + o++] = xs[1 + i];
  return (V)p;
}
static V eb_make_record(long n, const V *xs) {
  if (n < 1 || !EB_ISSYM(xs[0])) eb_trap("make-record: the tag must be a symbol");
  if (EB_SH.nunboxed) {
    V r = eb_make_record_raw(n, xs);
    if (r) return r;
  }
  V *p = eb_alloc(K_REC, 0, n);
  memcpy(p + 1, xs, n * sizeof(V));
  return (V)p;
}
static int eb_record_of(V v, V tag) { return eb_kind_is(v, K_REC) && (EB_OBJ(v)[1] == tag || (EB_REC_RAW(EB_OBJ(v)) && eb_rec_tag(v) == tag)); }
static V eb_record_get(V r, V tag, V i) {
  if (!eb_record_of(r, tag)) {
    char m[160];
    snprintf(m, sizeof m, "expected a %s, got ", EB_ISSYM(tag) ? eb_sym_name(tag) : "record");
    eb_trap_of(m, r, "");
  }
  long k = eb_ival(i, "record-get");
  if (k < 0 || k >= eb_rec_n(r) - 1) eb_trap("record-get: no such field");
  return eb_rec_at(r, 1 + k);
}
static int eb_record_in(V v, V tags) {
  if (!eb_kind_is(v, K_REC)) return 0;
  V tag = eb_rec_tag(v);
  for (; eb_is_pair(tags); tags = eb_pcdr(tags))
    if (eb_pcar(tags) == tag) return 1;
  return 0;
}
static V eb_record_fields(V r) { /* (58) */
  if (!eb_kind_is(r, K_REC)) eb_trap("record-fields: not a record");
  V out = EB_NIL;
  for (long k = eb_rec_n(r) - 1; k >= 1; k--) out = eb_cons(eb_rec_at(r, k), out);
  return out;
}
static V eb_record_tag(V r) {
  if (!eb_kind_is(r, K_REC)) eb_trap("record-tag: not a record");
  return eb_rec_tag(r);
}
static V eb_apply_list(V f, V xs) {
  long n = 0;
  for (V p = xs; eb_is_pair(p); p = eb_pcdr(p)) n++;
  V a[n > 0 ? n : 1];
  n = 0;
  for (; eb_is_pair(xs); xs = eb_pcdr(xs)) a[n++] = eb_pcar(xs);
  return eb_call(f, n, a);
}

/* ------------------------------------------------------------- maps */
/* A map (57): its keys are any data (94b): atoms, floats, pairs and lists,
   vectors, records and maps, compared by equal?; not a function or a
   builder. An immutable map (67) is K_MAP: two raw words, the count and
   the next entry's number, and a field, its trie's root. A node (K_HNODE)
   is a raw word, a 32-bit bitmap of the slots in use, then three fields a
   slot: an entry (key, value, its number, a fixnum), or (EB_UNSET, a node
   one level down, 0). A key's hash (eb_hash) is structural, 64 bits, of
   which the trie uses 50, five a level; at the tenth level a node lists
   the entries whose hashes are equal. So map-set copies a path. A map's
   keys come out in the order they were added (94b): an entry's number is
   the map's next one when its key is added, kept when its value changes,
   and map-keys sorts by it. A map builder is a hash table, malloc'd: open
   addressing with linear probing, at most half full, three words a slot
   (key, value, number), an empty slot's key EB_UNSET; freeze! builds the
   trie from it. */
static int eb_equal(V a, V b);
static V eb_instance_of(V method, V x);
static V eb_call_fn(V f, long n, const V *a);
static void eb_no_instance(const char *trait, V x);
static V eb_sym_of(const char *name, V *cache) { return *cache ? *cache : (*cache = eb_intern(name)); }
typedef struct { uint64_t h; V k, v; long seq; } eb_ent;
typedef struct { eb_ent *e; long n, cap; } eb_ents;
static eb_ents eb_map_entries(V m, const char *who);
static inline uint64_t eb_mum(uint64_t a, uint64_t b) {
  __uint128_t r = (__uint128_t)a * b;
  return (uint64_t)r ^ (uint64_t)(r >> 64);
}
#define EB_H1 0xa0761d6478bd642fULL
#define EB_H2 0xe7037ed1a0b428dbULL
#define EB_H3 0x8ebc6af09c88c6e3ULL
static uint64_t eb_bytes_hash(const unsigned char *s, long n, uint64_t seed) { /* wyhash's mixing, 8 bytes a step */
  uint64_t h = seed ^ EB_H1, w;
  long i = 0;
  for (; i + 8 <= n; i += 8) memcpy(&w, s + i, 8), h = eb_mum(h ^ w, EB_H2);
  w = 0;
  memcpy(&w, s + i, (size_t)(n - i));
  return eb_mum(h ^ w ^ (uint64_t)n, EB_H3);
}
static inline uint64_t eb_hash_join(uint64_t h, uint64_t x) { return eb_mum(h ^ x, EB_H2); }
/* a symbol's hash, of its name, kept: the same on every run */
static uint64_t *eb_sym_hashes;
static long eb_sym_nhashes;
static uint64_t eb_sym_hash(V k) {
  long i = (long)(k >> 3);
  if (i >= eb_sym_nhashes) {
    long n = eb_sym_nhashes ? eb_sym_nhashes : 256;
    while (n <= i) n *= 2;
    eb_sym_hashes = realloc(eb_sym_hashes, (size_t)n * sizeof(uint64_t));
    if (!eb_sym_hashes) eb_trap("out of memory");
    memset(eb_sym_hashes + eb_sym_nhashes, 0, (size_t)(n - eb_sym_nhashes) * sizeof(uint64_t));
    eb_sym_nhashes = n;
  }
  if (!eb_sym_hashes[i]) {
    const char *name = eb_sym_name(k);
    eb_sym_hashes[i] = eb_bytes_hash((const unsigned char *)name, (long)strlen(name), 1) | 1;
  }
  return eb_sym_hashes[i];
}
/* a key's hash (94b): of its value, so equal? keys hash alike. An integer
   by its value, a float by its bits (every NaN one, as equal? has it), a
   string by its bytes, a symbol by its name; a pair, vector or record by
   its parts in order, a map by its entries in any order. */
static uint64_t eb_key_hash(V k, const char *who) {
  if (eb_isbig(k)) { /* by its sign and limbs (99) */
    long n;
    V *l = eb_big_limbs(k, &n);
    uint64_t h = eb_mum((uint64_t)eb_big_sign(k) ^ EB_H3, EB_H1);
    for (long i = 0; i < n; i++) h = eb_hash_join(h, eb_mum((uint64_t)l[i] ^ EB_H1, EB_H2));
    return h;
  }
  if (eb_isint(k)) return eb_mum((uint64_t)eb_ival(k, who) ^ EB_H1, EB_H2);
  if (EB_ISSYM(k)) return eb_sym_hash(k);
  if (k == EB_NIL || k == EB_TRUE || k == EB_FALSE) return eb_mum((uint64_t)k ^ EB_H3, EB_H1);
  if (eb_isflt(k)) {
    double x = eb_fval_of(k);
    uint64_t bits = 0x7ff8000000000000ULL;
    if (x == x) memcpy(&bits, &x, 8);
    return eb_mum(bits ^ EB_H3, EB_H2);
  }
  if (eb_kind_is(k, K_STR)) return eb_bytes_hash((const unsigned char *)EB_STR_BYTES(k), EB_STR_LEN(k), 0);
  if (eb_is_pair(k)) {
    uint64_t h = 3;
    for (; eb_is_pair(k); k = eb_pcdr(k)) h = eb_hash_join(h, eb_key_hash(eb_pcar(k), who));
    return eb_hash_join(h ^ EB_H3, eb_key_hash(k, who));
  }
  static V fn_tags[2];
  if (!fn_tags[0]) fn_tags[0] = eb_intern("closure"), fn_tags[1] = eb_intern("prim");
  int fn = eb_kind_is(k, K_CLO) || (eb_kind_is(k, K_REC) && (EB_OBJ(k)[1] == fn_tags[0] || EB_OBJ(k)[1] == fn_tags[1]));
  if (!fn && eb_kind_is(k, K_REC)) { /* a declared type's own hash (94c) */
    static V hash_sym;
    V f = eb_instance_of(eb_sym_of("hash", &hash_sym), k);
    if (f == EB_FALSE) eb_no_instance("hash", k);
    if (f != EB_TRUE) return eb_mum((uint64_t)eb_ival(eb_call_fn(f, 1, &k), "hash") ^ EB_H2, EB_H3);
  }
  if (!fn && (eb_kind_is(k, K_VEC) || eb_kind_is(k, K_REC))) {
    int rec = eb_kind_is(k, K_REC);
    long n = rec ? eb_rec_n(k) : EB_NFIELDS(EB_OBJ(k));
    uint64_t h = rec ? 7 : 5;
    for (long i = 0; i < n; i++) h = eb_hash_join(h, eb_key_hash(rec ? eb_rec_at(k, i) : EB_OBJ(k)[1 + i], who));
    return eb_hash_join(h, (uint64_t)n);
  }
  if (eb_kind_is(k, K_MAP)) {
    eb_ents es = eb_map_entries(k, who);
    uint64_t h = 0;
    for (long i = 0; i < es.n; i++) h += eb_mum(eb_key_hash(es.e[i].k, who) ^ EB_H1, eb_key_hash(es.e[i].v, who) ^ EB_H2);
    free(es.e);
    return eb_hash_join(h ^ 11, (uint64_t)es.n);
  }
  char m[96];
  snprintf(m, sizeof m, "%s: a key must be data, not %s", who, fn ? "a function" : eb_kind_is(k, K_BLD) ? "a builder" : "this");
  eb_trap(m);
  return 0;
}
/* k's slot in tab, or the empty one where it would go */
#define EB_TS 3 /* a builder table's words a slot: key, value, number */
static long eb_probe(const V *tab, long cap, V k, const char *who) {
  long i = (long)(eb_key_hash(k, who) & (uint64_t)(cap - 1));
  while (tab[EB_TS * i] != EB_UNSET && !eb_equal(tab[EB_TS * i], k)) i = (i + 1) & (cap - 1);
  return i;
}
static long eb_find(const V *tab, long cap, V k, const char *who) { /* -1: absent */
  if (!cap) {
    eb_key_hash(k, who);
    return -1;
  }
  long i = eb_probe(tab, cap, k, who);
  return tab[EB_TS * i] == EB_UNSET ? -1 : i;
}
static void eb_tab_clear(V *tab, long cap) {
  for (long i = 0; i < cap; i++) tab[EB_TS * i] = EB_UNSET, tab[EB_TS * i + 1] = EB_NIL, tab[EB_TS * i + 2] = EB_FIX(0);
}
static void eb_tab_put(V *tab, long cap, V k, V v, V seq) { /* k is absent, and there is room */
  long i = eb_probe(tab, cap, k, "map");
  tab[EB_TS * i] = k, tab[EB_TS * i + 1] = v, tab[EB_TS * i + 2] = seq;
}
static void eb_tab_remove(V *tab, long cap, long i) { /* backward shift */
  long j = i;
  for (;;) {
    j = (j + 1) & (cap - 1);
    if (tab[EB_TS * j] == EB_UNSET) break;
    long h = (long)(eb_key_hash(tab[EB_TS * j], "map") & (uint64_t)(cap - 1));
    if ((j > i && (h <= i || h > j)) || (j < i && h <= i && h > j)) {
      memcpy(tab + EB_TS * i, tab + EB_TS * j, EB_TS * sizeof(V));
      i = j;
    }
  }
  tab[EB_TS * i] = EB_UNSET, tab[EB_TS * i + 1] = EB_NIL, tab[EB_TS * i + 2] = EB_FIX(0);
}
static long eb_cap_for(long n) { /* a table's capacity for n keys */
  long cap = 0;
  if (n) for (cap = 4; cap < 2 * n; cap *= 2) {}
  return cap;
}

/* the trie */
#define EB_MAP_LEVELS 10
#define EB_MAP_N(m) ((long)EB_OBJ(m)[1])
#define EB_MAP_NEXT(m) ((long)EB_OBJ(m)[2])     /* the next entry's number */
#define EB_MAP_ROOT(m) (EB_OBJ(m)[3])
#define EB_MAP_INST(m) (EB_NSHOWN(EB_OBJ(m)) > 1 ? EB_OBJ(m)[4] : EB_NIL) /* a keyed map's instance (94d) */
#define EB_HN_NS(p) (EB_NFIELDS(p) / 3)        /* a node's slots */
#define EB_HN_SLOT(p, i) ((p) + 2 + 3 * (i))   /* its slot i: key (or EB_UNSET), value (or node), number */
/* the trie's 50 bits of a key's hash: eb_trie_build sorts entries by it,
   which must be the trie's order, top five bits first */
static uint64_t eb_mkey_hash(V k, const char *who);
static int eb_mkey_eq(V a, V b);
static inline uint64_t eb_trie_hash(V k, const char *who) { return eb_mkey_hash(k, who) >> 14; }
static void *eb_grow(void *p, long *cap, long need, long size);
/* the words of the trie nodes made so far, as values.py's (words thunk)
   counted them: a word a slot and one for the bitmap (49; natively 67) */
static V *eb_hnode(V bits, long ns) {
  V *p = eb_alloc(K_HNODE, 1, 3 * ns);
  p[1] = bits;
  eb_map_words += ns + 1;
  return p;
}
static V eb_map_make_in(long n, long next, V root, V inst) { /* inst: EB_NIL, or a keyed map's (94d) */
  V *p = eb_alloc(K_MAP, 2, inst == EB_NIL ? 1 : 2);
  p[1] = (V)n, p[2] = (V)next, p[3] = root;
  if (inst != EB_NIL) p[4] = inst;
  return (V)p;
}
static V eb_map_make(long n, long next, V root) { return eb_map_make_in(n, next, root, EB_NIL); }
static V eb_empty_map(void) {
  V *root = eb_alloc(K_HNODE, 1, 0); /* not counted: values.py's is a constant */
  root[1] = 0;
  return eb_map_make(0, 0, (V)root);
}
static inline long eb_trie_at(uint64_t h, int lvl) {
  return (long)((h >> (5 * (EB_MAP_LEVELS - 1 - lvl))) & 31);
}
static V *eb_trie_find(V root, uint64_t h, V k) { /* k's value's place, or 0 */
  V *p = EB_OBJ(root);
  for (int lvl = 0;; lvl++) {
    if (lvl == EB_MAP_LEVELS) {
      for (long i = 0, ns = EB_HN_NS(p); i < ns; i++)
        if (eb_mkey_eq(EB_HN_SLOT(p, i)[0], k)) return EB_HN_SLOT(p, i) + 1;
      return 0;
    }
    V bit = (V)1 << eb_trie_at(h, lvl);
    if (!(p[1] & bit)) return 0;
    V *s = EB_HN_SLOT(p, __builtin_popcountl(p[1] & (bit - 1)));
    if (s[0] != EB_UNSET) return eb_mkey_eq(s[0], k) ? s + 1 : 0;
    p = EB_OBJ(s[1]);
  }
}
/* node p, copied with ns slots: slot pos (from) dropped if drop, a new one
   (k, v, seq) at pos if add, else slot pos set to (k, v, seq) */
static V *eb_hn_copy(V *p, V bits, long pos, int mode, V k, V v, V seq) { /* mode: 0 set, 1 add, -1 drop */
  long ns = EB_HN_NS(p), m = ns + (mode > 0) - (mode < 0);
  V *q = eb_hnode(bits, m);
  V *from = EB_HN_SLOT(p, 0), *to = EB_HN_SLOT(q, 0);
  memcpy(to, from, (size_t)(3 * pos) * sizeof(V));
  if (mode >= 0) to[3 * pos] = k, to[3 * pos + 1] = v, to[3 * pos + 2] = seq;
  long rest = ns - pos - (mode <= 0);
  memcpy(to + 3 * (pos + (mode >= 0)), from + 3 * (pos + (mode <= 0)), (size_t)(3 * rest) * sizeof(V));
  return q;
}
/* node with k set to v: an entry k has keeps its number and its key; a new one is seq */
static V eb_trie_set(V node, int lvl, uint64_t h, V k, V v, V seq, int *added) {
  V *p = EB_OBJ(node);
  if (lvl == EB_MAP_LEVELS) {
    long ns = EB_HN_NS(p);
    for (long i = 0; i < ns; i++)
      if (eb_mkey_eq(EB_HN_SLOT(p, i)[0], k)) /* the key it has stays (94e), as a builder's does */
        return *added = 0, (V)eb_hn_copy(p, 0, i, 0, EB_HN_SLOT(p, i)[0], v, EB_HN_SLOT(p, i)[2]);
    return *added = 1, (V)eb_hn_copy(p, 0, ns, 1, k, v, seq);
  }
  V bit = (V)1 << eb_trie_at(h, lvl);
  long pos = __builtin_popcountl(p[1] & (bit - 1));
  if (!(p[1] & bit)) return *added = 1, (V)eb_hn_copy(p, p[1] | bit, pos, 1, k, v, seq);
  V *s = EB_HN_SLOT(p, pos), child;
  if (s[0] == EB_UNSET) child = eb_trie_set(s[1], lvl + 1, h, k, v, seq, added);
  else if (eb_mkey_eq(s[0], k)) return *added = 0, (V)eb_hn_copy(p, p[1], pos, 0, s[0], v, s[2]);
  else { /* two keys share this slot: a node one level down holds both */
    int one;
    child = eb_trie_set((V)eb_hnode(0, 0), lvl + 1, eb_trie_hash(s[0], "map"), s[0], s[1], s[2], &one);
    child = eb_trie_set(child, lvl + 1, h, k, v, seq, added);
  }
  return (V)eb_hn_copy(p, p[1], pos, 0, EB_UNSET, child, EB_FIX(0));
}
static V eb_trie_remove(V node, int lvl, uint64_t h, V k) { /* node without k, which it holds */
  V *p = EB_OBJ(node);
  if (lvl == EB_MAP_LEVELS) {
    for (long i = 0, ns = EB_HN_NS(p); i < ns; i++)
      if (eb_mkey_eq(EB_HN_SLOT(p, i)[0], k)) return (V)eb_hn_copy(p, 0, i, -1, 0, 0, 0);
    return node;
  }
  V bit = (V)1 << eb_trie_at(h, lvl);
  long pos = __builtin_popcountl(p[1] & (bit - 1));
  V *s = EB_HN_SLOT(p, pos);
  if (s[0] == EB_UNSET) {
    V child = eb_trie_remove(s[1], lvl + 1, h, k);
    if (EB_HN_NS(EB_OBJ(child))) return (V)eb_hn_copy(p, p[1], pos, 0, EB_UNSET, child, EB_FIX(0));
  }
  return (V)eb_hn_copy(p, p[1] & ~bit, pos, -1, 0, 0, 0);
}
/* entries: collected, then sorted, by number (the order they were added)
   or by hash (to build a trie) */
static void eb_ents_put(eb_ents *es, uint64_t h, V k, V v, long seq) {
  es->e = eb_grow(es->e, &es->cap, es->n + 1, sizeof(eb_ent));
  es->e[es->n].h = h, es->e[es->n].k = k, es->e[es->n].v = v, es->e[es->n].seq = seq, es->n++;
}
static void eb_ents_add(eb_ents *es, V k, V v) { eb_ents_put(es, 0, k, v, es->n); } /* the next, in order */
static void eb_trie_each(V node, int lvl, eb_ents *es) {
  V *p = EB_OBJ(node);
  for (long i = 0, ns = EB_HN_NS(p); i < ns; i++) {
    V *s = EB_HN_SLOT(p, i);
    if (s[0] == EB_UNSET) eb_trie_each(s[1], lvl + 1, es);
    else eb_ents_put(es, 0, s[0], s[1], eb_ival(s[2], "map"));
  }
}
static int eb_ent_cmp(const void *a, const void *b) {
  uint64_t x = ((const eb_ent *)a)->h, y = ((const eb_ent *)b)->h;
  return x < y ? -1 : x > y;
}
static int eb_ent_seq_cmp(const void *a, const void *b) {
  long x = ((const eb_ent *)a)->seq, y = ((const eb_ent *)b)->seq;
  return x < y ? -1 : x > y;
}
static V eb_trie_build(const eb_ent *e, long n, int lvl) { /* e sorted by hash */
  if (lvl == EB_MAP_LEVELS) {
    V *q = eb_hnode(0, n);
    for (long i = 0; i < n; i++)
      EB_HN_SLOT(q, i)[0] = e[i].k, EB_HN_SLOT(q, i)[1] = e[i].v, EB_HN_SLOT(q, i)[2] = EB_FIX(e[i].seq);
    return (V)q;
  }
  V bits = 0;
  long ns = 0;
  for (long i = 0; i < n; i++)
    if (!(bits & ((V)1 << eb_trie_at(e[i].h, lvl)))) bits |= (V)1 << eb_trie_at(e[i].h, lvl), ns++;
  V *q = eb_hnode(bits, ns);
  for (long i = 0, j = 0, s = 0; i < n; i = j, s++) {
    long at = eb_trie_at(e[i].h, lvl);
    for (j = i + 1; j < n && eb_trie_at(e[j].h, lvl) == at; j++) {}
    V *slot = EB_HN_SLOT(q, s);
    if (j - i == 1) slot[0] = e[i].k, slot[1] = e[i].v, slot[2] = EB_FIX(e[i].seq);
    else slot[0] = EB_UNSET, slot[1] = eb_trie_build(e + i, j - i, lvl + 1), slot[2] = EB_FIX(0);
  }
  return (V)q;
}
static V eb_map_of(eb_ents *es) { /* a map of es's entries, whose keys differ, numbered; frees es */
  V outer = EB_SH.key_inst;
  EB_SH.key_inst = 0;
  long next = 0;
  for (long i = 0; i < es->n; i++) {
    es->e[i].h = eb_trie_hash(es->e[i].k, "map");
    if (es->e[i].seq >= next) next = es->e[i].seq + 1;
  }
  qsort(es->e, (size_t)es->n, sizeof(eb_ent), eb_ent_cmp);
  V m = es->n ? eb_map_make(es->n, next, eb_trie_build(es->e, es->n, 0)) : eb_empty_map();
  free(es->e);
  EB_SH.key_inst = outer;
  return m;
}

static eb_bld *eb_bld_of(V b) { /* b's storage, or 0 */
  return eb_kind_is(b, K_BLD) ? (eb_bld *)EB_OBJ(b)[1] : 0;
}
static void eb_not_a_map(const char *who) {
  char msg[96];
  snprintf(msg, sizeof msg, "%s: not a map", who);
  eb_trap(msg);
}
/* a map builder's table */
static eb_bld *eb_map_bld(V m, const char *who) {
  eb_bld *b = eb_bld_of(m);
  if (!b || b->kind != B_MAP) eb_not_a_map(who);
  return b;
}
/* k's value's place in a map or a map builder, or 0 */
/* an operation on map m's keys runs with its key instance (94d): saved,
   set, and put back, so a key's own hash or eq may use maps */
#define EB_KEYS_OF(m) V outer_inst = EB_SH.key_inst; EB_SH.key_inst = EB_MAP_INST(m) == EB_NIL ? 0 : EB_MAP_INST(m)
#define EB_KEYS_BACK() (EB_SH.key_inst = outer_inst)
static V *eb_map_place(V m, V k, const char *who) {
  if (eb_kind_is(m, K_MAP)) {
    EB_KEYS_OF(m);
    V *at = eb_trie_find(EB_MAP_ROOT(m), eb_trie_hash(k, who), k);
    EB_KEYS_BACK();
    return at;
  }
  eb_bld *b = eb_map_bld(m, who);
  long i = eb_find(b->slots, b->cap, k, who);
  return i < 0 ? 0 : &b->slots[EB_TS * i + 1];
}
static long eb_map_count(V m, const char *who) {
  return eb_kind_is(m, K_MAP) ? EB_MAP_N(m) : eb_map_bld(m, who)->n;
}
/* a map's or a map builder's entries, in the order their keys were added (94b) */
static eb_ents eb_map_entries(V m, const char *who) {
  eb_ents es = {0, 0, 0};
  if (eb_kind_is(m, K_MAP)) eb_trie_each(EB_MAP_ROOT(m), 0, &es);
  else {
    eb_bld *b = eb_map_bld(m, who);
    for (long i = 0; i < b->cap; i++)
      if (b->slots[EB_TS * i] != EB_UNSET)
        eb_ents_put(&es, 0, b->slots[EB_TS * i], b->slots[EB_TS * i + 1], eb_ival(b->slots[EB_TS * i + 2], who));
  }
  qsort(es.e, (size_t)es.n, sizeof(eb_ent), eb_ent_seq_cmp);
  return es;
}
static V eb_map_get(long n, const V *xs) { /* (map-get m k [default]) */
  if (n < 2 || n > 3) eb_trap("map-get takes 2 or 3 arguments");
  V *at = eb_map_place(xs[0], xs[1], "map-get");
  return at ? *at : n == 3 ? xs[2] : EB_NIL;
}
static V eb_map_has(V m, V k) { return EB_BOOL(eb_map_place(m, k, "map-has?") != 0); }
/* length of what isn't a list (159): a string's bytes, a vector's elements,
   a map's keys, a builder's of any of them so far, an array's first axis
   (lib/ndarray.ella's record, whose second field is its shape) */
static int eb_array_tag(const char *t) { return !strncmp(t, "ndarray", 7) && (!t[7] || (unsigned char)t[7] >= 128); } /* ndarray, or a module's ndarray·qN */
static V eb_count_of(V x) {
  if (eb_kind_is(x, K_STR)) return EB_FIX(EB_STR_LEN(x));
  if (eb_kind_is(x, K_VEC)) return eb_vector_length(x);
  if (eb_kind_is(x, K_MAP)) return EB_FIX(eb_map_count(x, "length"));
  if (eb_kind_is(x, K_BLD) && EB_OBJ(x)[1]) {
    int kind = ((eb_bld *)EB_OBJ(x)[1])->kind;
    return kind == B_VEC ? eb_vector_length(x) : kind == B_STR ? EB_FIX(((eb_bld *)EB_OBJ(x)[1])->n) : EB_FIX(eb_map_count(x, "length"));
  }
  if (eb_kind_is(x, K_REC) && eb_array_tag(eb_sym_name(eb_rec_tag(x)))) {
    V shape = eb_rec_at(x, 2);
    if (shape == EB_NIL) eb_trap("length: an array with no axes has no first one");
    return eb_car(shape);
  }
  eb_trap_got("length wants a list, vector, string, map, array or builder", x);
  return 0;
}
static V eb_map_size(V m) { return EB_FIX(eb_map_count(m, "map-size")); }
static V eb_map_set(V m, V k, V v) {
  if (!eb_kind_is(m, K_MAP)) eb_trap("map-set: not a map");
  int added;
  EB_KEYS_OF(m);
  uint64_t h = eb_trie_hash(k, "map-set");
  V root = eb_trie_set(EB_MAP_ROOT(m), 0, h, k, v, EB_FIX(EB_MAP_NEXT(m)), &added);
  EB_KEYS_BACK();
  return eb_map_make_in(EB_MAP_N(m) + added, EB_MAP_NEXT(m) + added, root, EB_MAP_INST(m));
}
static V eb_map_remove(V m, V k) {
  if (!eb_kind_is(m, K_MAP)) eb_trap("map-remove: not a map");
  EB_KEYS_OF(m);
  uint64_t h = eb_trie_hash(k, "map-remove");
  V r = m;
  if (eb_trie_find(EB_MAP_ROOT(m), h, k))
    r = eb_map_make_in(EB_MAP_N(m) - 1, EB_MAP_NEXT(m), eb_trie_remove(EB_MAP_ROOT(m), 0, h, k), EB_MAP_INST(m));
  EB_KEYS_BACK();
  return r;
}
static V eb_map_words_now(void) { return EB_FIX(eb_map_words); } /* (map-words) */

/* A value compiled code calls that isn't a C closure (68): an interpreted
   closure or a primitive record, called through the evaluator's hook, the
   function (f args) in program state slot EB_APPLY_SLOT (native.eb's). */
#define EB_APPLY_SLOT 36
static V eb_apply_hook(V f, long n, const V *xs);
static V eb_tramp0(V f) { return eb_apply_hook(f, 0, 0); }
static V eb_tramp1(V f, V a) { return eb_apply_hook(f, 1, (V[]){a}); }
static V eb_tramp2(V f, V a, V b) { return eb_apply_hook(f, 2, (V[]){a, b}); }
static V eb_tramp3(V f, V a, V b, V c) { return eb_apply_hook(f, 3, (V[]){a, b, c}); }
static V eb_tramp4(V f, V a, V b, V c, V d) { return eb_apply_hook(f, 4, (V[]){a, b, c, d}); }
static V eb_trampv(V f, long n, const V *a) { return eb_apply_hook(f, n, a); }
static void *eb_code_other(V f, long arity) {
  if (!eb_kind_is(f, K_REC)) eb_trap("not a function");
  void *t[5] = {(void *)eb_tramp0, (void *)eb_tramp1, (void *)eb_tramp2, (void *)eb_tramp3, (void *)eb_tramp4};
  return arity <= 4 ? t[arity] : (void *)eb_trampv;
}
/* (host-fn? x): is x a C closure (compiled code's function)? */
static V eb_host_fn_p(V x) { return EB_BOOL(eb_kind_is(x, K_CLO)); }
/* record?: in a unit the compiler builds, not the evaluator's own records,
   as the native program's record? */
static int eb_record_p(V x) {
  if (!eb_kind_is(x, K_REC)) return 0;
#ifdef EB_SHARED_UNIT
  static V hidden[6];
  if (!hidden[0]) {
    const char *names[] = {"closure", "prim", "code", "locus", "syntax", "globalref"};
    for (int i = 0; i < 6; i++) hidden[i] = eb_intern(names[i]);
  }
  for (int i = 0; i < 6; i++)
    if (EB_OBJ(x)[1] == hidden[i]) return 0;
#endif
  return 1;
}

/* ------------------------------------------------------------- builders */
static V eb_bld_new(long kind) {
  eb_bld *b = calloc(1, sizeof *b);
  if (!b) eb_trap("out of memory");
  b->kind = kind;
  V *h = eb_alloc(K_BLD, 2, 0);
  h[1] = (V)b, h[2] = (V)kind; /* its storage (0 once frozen), its kind */
  b->hdr = h;
  if (eb_nblds == eb_capblds) {
    eb_capblds = eb_capblds ? 2 * eb_capblds : 64;
    eb_blds = realloc(eb_blds, eb_capblds * sizeof *eb_blds);
    if (!eb_blds) eb_trap("out of memory");
  }
  b->idx = eb_nblds;
  eb_blds[eb_nblds++] = b;
  return (V)h;
}
static void eb_bld_note(eb_bld *b, long i, V x) { /* x was stored in b's slot i */
  if (!EB_ISREF(x)) return;
  V at = eb_ref_at(x);
  if (at > b->hi) b->hi = at;
  if (b->card && at > b->card[i / EB_CARD]) b->card[i / EB_CARD] = at;
}
static void eb_vslots(eb_bld *b, long need) { /* a vector builder's slots: a block with a word in front (127) */
  if (need <= b->cap) return;
  long c = b->cap ? b->cap : 8;
  while (c < need) c *= 2;
  eb_room_for((c + 1) * (long)sizeof(V));
  V *blk = realloc(b->slots ? b->slots - 1 : 0, (size_t)(c + 1) * sizeof(V));
  if (!blk) eb_trap("out of memory");
  b->slots = blk + 1, b->cap = c, b->growths++;
  eb_bld_cards(b);
}
static void *eb_grow(void *p, long *cap, long need, long size) {
  if (need <= *cap) return p;
  long c = *cap ? *cap : 8;
  while (c < need) c *= 2;
  eb_room_for((long)(c * size));
  p = realloc(p, c * size);
  if (!p) eb_trap("out of memory");
  *cap = c;
  return p;
}
/* map-keys (61): the keys in the prototype's order, that of their content
   digests: blake2b, 6 bytes, of the text of Python's repr of (type name,
   atom), so ('Sym', 'x'), ('str', 'x'), ('int', 5), ('bool', True),
   ('NoneType', None). The same on every run. BLAKE2b is RFC 7693's. */
static const uint64_t eb_b2_iv[8] = {
  0x6a09e667f3bcc908ULL, 0xbb67ae8584caa73bULL, 0x3c6ef372fe94f82bULL, 0xa54ff53a5f1d36f1ULL,
  0x510e527fade682d1ULL, 0x9b05688c2b3e6c1fULL, 0x1f83d9abfb41bd6bULL, 0x5be0cd19137e2179ULL};
static const unsigned char eb_b2_sigma[12][16] = {
  {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}, {14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3},
  {11, 8, 12, 0, 5, 2, 15, 13, 10, 14, 3, 6, 7, 1, 9, 4}, {7, 9, 3, 1, 13, 12, 11, 14, 2, 6, 5, 10, 4, 0, 15, 8},
  {9, 0, 5, 7, 2, 4, 10, 15, 14, 1, 11, 12, 6, 8, 3, 13}, {2, 12, 6, 10, 0, 11, 8, 3, 4, 13, 7, 5, 15, 14, 1, 9},
  {12, 5, 1, 15, 14, 13, 4, 10, 0, 7, 6, 3, 9, 2, 8, 11}, {13, 11, 7, 14, 12, 1, 3, 9, 5, 0, 15, 4, 8, 6, 2, 10},
  {6, 15, 14, 9, 11, 3, 0, 8, 12, 2, 13, 7, 1, 4, 10, 5}, {10, 2, 8, 4, 7, 6, 1, 5, 15, 11, 9, 14, 3, 12, 13, 0},
  {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}, {14, 10, 4, 8, 9, 15, 13, 6, 1, 12, 0, 2, 11, 7, 5, 3}};
#define EB_ROTR64(x, n) (((x) >> (n)) | ((x) << (64 - (n))))
#define EB_B2G(a, b, c, d, x, y)                                         \
  (v[a] += v[b] + (x), v[d] = EB_ROTR64(v[d] ^ v[a], 32), v[c] += v[d], \
   v[b] = EB_ROTR64(v[b] ^ v[c], 24), v[a] += v[b] + (y),               \
   v[d] = EB_ROTR64(v[d] ^ v[a], 16), v[c] += v[d], v[b] = EB_ROTR64(v[b] ^ v[c], 63))
static void eb_b2_compress(uint64_t h[8], const unsigned char *blk, uint64_t t, int last) {
  uint64_t v[16], m[16];
  for (int i = 0; i < 16; i++) {
    m[i] = 0;
    for (int j = 7; j >= 0; j--) m[i] = (m[i] << 8) | blk[8 * i + j];
  }
  for (int i = 0; i < 8; i++) v[i] = h[i], v[i + 8] = eb_b2_iv[i];
  v[12] ^= t;
  if (last) v[14] = ~v[14];
  for (int r = 0; r < 12; r++) {
    const unsigned char *s = eb_b2_sigma[r];
    EB_B2G(0, 4, 8, 12, m[s[0]], m[s[1]]), EB_B2G(1, 5, 9, 13, m[s[2]], m[s[3]]);
    EB_B2G(2, 6, 10, 14, m[s[4]], m[s[5]]), EB_B2G(3, 7, 11, 15, m[s[6]], m[s[7]]);
    EB_B2G(0, 5, 10, 15, m[s[8]], m[s[9]]), EB_B2G(1, 6, 11, 12, m[s[10]], m[s[11]]);
    EB_B2G(2, 7, 8, 13, m[s[12]], m[s[13]]), EB_B2G(3, 4, 9, 14, m[s[14]], m[s[15]]);
  }
  for (int i = 0; i < 8; i++) h[i] ^= v[i] ^ v[i + 8];
}
static uint64_t eb_digest48(const unsigned char *p, long n) { /* blake2b, 6 bytes, big-endian */
  uint64_t h[8];
  unsigned char blk[128];
  for (int i = 0; i < 8; i++) h[i] = eb_b2_iv[i];
  h[0] ^= 0x01010000ULL ^ 6;
  long t = 0;
  while (n - t > 128) {
    t += 128;
    eb_b2_compress(h, p + t - 128, (uint64_t)t, 0);
  }
  memset(blk, 0, sizeof blk);
  memcpy(blk, p + t, (size_t)(n - t));
  eb_b2_compress(h, blk, (uint64_t)n, 1);
  uint64_t d = 0;
  for (int i = 0; i < 6; i++) d = (d << 8) | ((h[0] >> (8 * i)) & 0xff);
  return d;
}
typedef struct { char *s; long n, cap; } eb_text;
static void eb_text_put(eb_text *t, const char *s, long n) {
  t->s = eb_grow(t->s, &t->cap, t->n + n + 1, 1);
  memcpy(t->s + t->n, s, (size_t)n);
  t->n += n;
}
static V eb_map_keys(V m) {
  eb_ents es = eb_map_entries(m, "map-keys");
  V r = EB_NIL;
  for (long i = es.n - 1; i >= 0; i--) r = eb_cons(es.e[i].k, r);
  free(es.e);
  return r;
}

static V eb_transient(V v) { /* a builder starting from vector, map or string v */
  if (eb_kind_is(v, K_VEC)) {
    V h = eb_bld_new(B_VEC);
    eb_bld *b = eb_bld_of(h);
    long n = EB_NFIELDS(EB_OBJ(v));
    eb_vslots(b, n);
    memcpy(b->slots, EB_OBJ(v) + 1, n * sizeof(V));
    b->n = n;
    if (n >= EB_LARGE && ++EB_SH.growing > EB_SH.growing_peak) EB_SH.growing_peak = EB_SH.growing;
    if (n >= EB_LARGE) EB_SH.growing_all++;
    for (long i = 0; i < n; i++) eb_bld_note(b, i, b->slots[i]);
    return h;
  }
  if (eb_kind_is(v, K_MAP)) {
    if (EB_MAP_INST(v) != EB_NIL) eb_trap("transient: a map with its own key instance has no builder (94d): use map-set");
    V h = eb_bld_new(B_MAP);
    eb_bld *b = eb_bld_of(h);
    long cap = eb_cap_for(EB_MAP_N(v));
    b->cap = cap, b->n = EB_MAP_N(v), b->seq = EB_MAP_N(v);
    if (cap) {
      b->slots = malloc(3 * cap * sizeof(V));
      if (!b->slots) eb_trap("out of memory");
      eb_tab_clear(b->slots, cap);
      eb_ents es = eb_map_entries(v, "transient");
      for (long i = 0; i < es.n; i++) eb_tab_put(b->slots, cap, es.e[i].k, es.e[i].v, EB_FIX(i));
      free(es.e);
      eb_bld_cards(b);
      for (long i = 0; i < 3 * cap; i++) eb_bld_note(b, i, b->slots[i]);
    }
    return h;
  }
  if (eb_kind_is(v, K_STR)) {
    V h = eb_bld_new(B_STR);
    eb_bld *b = eb_bld_of(h);
    long n = EB_STR_LEN(v);
    b->bytes = eb_grow(0, &b->cap, n + 1, 1);
    memcpy(b->bytes, EB_STR_BYTES(v), n);
    b->n = n;
    return h;
  }
  eb_trap("transient: expected a vector, map or string");
  return EB_NIL;
}
static eb_bld *eb_writable(V v, long kind, const char *who) {
  char m[96];
  if (!eb_kind_is(v, K_BLD) || (EB_OBJ(v)[1] && eb_bld_of(v)->kind != kind)) {
    snprintf(m, sizeof m, "%s: not a %s builder", who, kind == B_VEC ? "vector" : kind == B_MAP ? "map" : "string");
    eb_trap(m);
  }
  if (!EB_OBJ(v)[1]) {
    snprintf(m, sizeof m, "%s: the builder was frozen", who);
    eb_trap(m);
  }
  return eb_bld_of(v);
}
static V eb_push(V h, V x) { /* (push! b x) -> b, with x at its end */
  eb_bld *b = eb_bld_of(h);
  if (b && b->kind == B_STR) {
    if (EB_ISFIX(x) && EB_UNFIX(x) >= 0 && EB_UNFIX(x) < 256) {
      b->bytes = eb_grow(b->bytes, &b->cap, b->n + 2, 1);
      b->bytes[b->n++] = (char)EB_UNFIX(x);
    } else if (eb_kind_is(x, K_STR)) {
      b->bytes = eb_grow(b->bytes, &b->cap, b->n + EB_STR_LEN(x) + 1, 1);
      memcpy(b->bytes + b->n, EB_STR_BYTES(x), EB_STR_LEN(x));
      b->n += EB_STR_LEN(x);
    } else eb_trap("push!: a string builder takes a byte or a string");
    return h;
  }
  b = eb_writable(h, B_VEC, "push!");
  eb_vslots(b, b->n + 1);
  b->slots[b->n++] = x;
  if (b->n == EB_LARGE && ++EB_SH.growing > EB_SH.growing_peak) EB_SH.growing_peak = EB_SH.growing;
  if (b->n == EB_LARGE) EB_SH.growing_all++;
  eb_bld_note(b, b->n - 1, x);
  return h;
}
static V eb_vector_set_x(V h, V i, V x) {
  if (!eb_kind_is(h, K_BLD))
    eb_trap("vector-set! writes in place, which only a kernel may do, to an (inout (slice t)) parameter, "
            "or stage 0 to a builder (transient v): stage 0 is immutable (use vector-set)");
  eb_bld *b = eb_writable(h, B_VEC, "vector-set!");
  long k = EB_ISFIX(i) ? EB_UNFIX(i) : -1;
  if (k < 0 || k >= b->n) {
    char m[64];
    snprintf(m, sizeof m, " out of range for length %ld", b->n);
    eb_trap_of("vector-set!: index ", i, m);
  }
  b->slots[k] = x;
  eb_bld_note(b, k, x);
  return x;
}
static V eb_vector_set_proved(V h, V i, V x) {   /* unchecked-set! (73): as eb_vector_ref_proved */
  if (!eb_kind_is(h, K_BLD))
    eb_trap("vector-set! writes in place, which only a kernel may do, to an (inout (slice t)) parameter, "
            "or stage 0 to a builder (transient v): stage 0 is immutable (use vector-set)");
  eb_bld *b = eb_writable(h, B_VEC, "vector-set!");
#ifdef MSP_CHECK_PROOFS
  long k = EB_ISFIX(i) ? EB_UNFIX(i) : -1;
  if (k < 0 || k >= b->n) eb_trap("false proof: index out of range");
#else
  long k = EB_UNFIX(i);
#endif
  b->slots[k] = x;
  eb_bld_note(b, k, x);
  return x;
}
static void eb_map_regrow(eb_bld *b, long n) { /* a map builder's table, rehashed, with room for n */
  long cap = eb_cap_for(n);
  V *tab = malloc(3 * cap * sizeof(V));
  if (!tab) eb_trap("out of memory");
  eb_tab_clear(tab, cap);
  for (long j = 0; j < b->cap; j++)
    if (b->slots[EB_TS * j] != EB_UNSET)
      eb_tab_put(tab, cap, b->slots[EB_TS * j], b->slots[EB_TS * j + 1], b->slots[EB_TS * j + 2]);
  free(b->slots);
  b->slots = tab, b->cap = cap, b->growths++;
  free(b->card), b->card = 0, b->ncard = 0;
  eb_bld_cards(b);
  if (!b->card) return;
  memset(b->card, 0, (size_t)b->ncard * sizeof(V));
  for (long i = 0; i < 3 * cap; i++) eb_bld_note(b, i, tab[i]);
}
/* (reserve! b n) -> b, with room for n elements, so that growing to n
   moves and rehashes nothing (123d): a hint, which changes no value */
static V eb_reserve_x(V h, V nv) {
  if (!eb_kind_is(h, K_BLD)) eb_trap("reserve!: not a builder");
  eb_bld *b = eb_writable(h, eb_bld_of(h) ? eb_bld_of(h)->kind : B_VEC, "reserve!");
  long n = eb_ival(nv, "reserve!");
  if (n <= 0) return h;
  if (b->kind == B_VEC && n > b->cap) {
    V *blk = realloc(b->slots ? b->slots - 1 : 0, (size_t)(n + 1) * sizeof(V));
    if (!blk) eb_trap("out of memory");
    b->slots = blk + 1, b->cap = n, b->growths++;
    eb_bld_cards(b);
  } else if (b->kind == B_STR) b->bytes = eb_grow(b->bytes, &b->cap, n + 1, 1);
  else if (b->kind == B_MAP && 2 * (n + 1) > b->cap) eb_map_regrow(b, n + 1);
  return h;
}
/* (builder-growths b) -> how often a vector or map builder's storage has
   grown (reallocated, or a map's table rehashed), reserve!'s own included:
   the cost reserve! changes (123d) */
static V eb_builder_growths(V h) {
  eb_bld *b = eb_kind_is(h, K_BLD) ? eb_bld_of(h) : 0;
  if (!b) eb_trap("builder-growths: not a live builder");
  return EB_FIX(b->growths);
}
static V eb_map_set_x(V h, V k, V v) {
  eb_bld *b = eb_writable(h, B_MAP, "map-set!");
  long i = eb_find(b->slots, b->cap, k, "map-set!");
  if (i < 0) {
    if (2 * (b->n + 1) > b->cap) eb_map_regrow(b, b->n + 1); /* grow, and rehash */
    i = eb_probe(b->slots, b->cap, k, "map-set!");
    b->slots[EB_TS * i] = k, b->slots[EB_TS * i + 2] = EB_FIX(b->seq++);
    b->n++;
    eb_bld_note(b, EB_TS * i, k);
  }
  b->slots[EB_TS * i + 1] = v;
  eb_bld_note(b, EB_TS * i + 1, v);
  return h;
}
static V eb_map_remove_x(V h, V k) {
  eb_bld *b = eb_writable(h, B_MAP, "map-remove!");
  long i = eb_find(b->slots, b->cap, k, "map-remove!");
  if (i >= 0 && b->card) { /* entries after it may move back: each run they are in has what any of them had */
    V hi = 0;
    long j, m = b->cap - 1;
    for (j = i; b->slots[EB_TS * j] != EB_UNSET; j = (j + 1) & m)
      for (long k = EB_TS * j; k < EB_TS * (j + 1); k++)
        if (b->card[k / EB_CARD] > hi) hi = b->card[k / EB_CARD];
    for (j = i; b->slots[EB_TS * j] != EB_UNSET; j = (j + 1) & m) b->card[EB_TS * j / EB_CARD] = b->card[(EB_TS * j + 2) / EB_CARD] = hi;
  }
  if (i >= 0) eb_tab_remove(b->slots, b->cap, i), b->n--;
  return h;
}
/* (builder-info b) -> (kind . count) of a live builder, (kind) of a frozen
   one: what printing one shows (61) */
static V eb_builder_info(V h) {
  if (!eb_kind_is(h, K_BLD)) eb_trap("builder-info: not a builder");
  long kind = (long)EB_OBJ(h)[2];
  eb_bld *b = eb_bld_of(h);
  V k = eb_intern(kind == B_VEC ? "vector" : kind == B_MAP ? "map" : "string");
  return eb_cons(k, b ? EB_FIX(b->n) : EB_NIL);
}
/* (builder-arena b) -> the arena a live builder was made in (native.eb's
   numbers), #f once frozen; (builder-arena! b n) -> b, made in arena n */
static V eb_builder_arena(V h) {
  if (!eb_kind_is(h, K_BLD)) eb_trap("builder-arena: not a builder");
  eb_bld *b = eb_bld_of(h);
  return b ? EB_FIX(b->arena) : EB_FALSE;
}
static V eb_builder_arena_set(V h, V n) {
  eb_bld *b = eb_bld_of(h);
  if (b) b->arena = eb_ival(n, "builder-arena!");
  return h;
}
/* 121d: the arena the program runs in (program state 33), 0 without one */
static long eb_cur_arena(void) {
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  return s && s->n > 33 && EB_ISFIX(s->slots[33]) ? EB_UNFIX(s->slots[33]) : 0;
}
/* may compiled code write h? Not a builder made in another arena (49) */
static inline int eb_arena_ok(V h) {
  eb_bld *b = eb_kind_is(h, K_BLD) ? eb_bld_of(h) : 0;
  return !b || b->arena <= 0 || b->arena == eb_cur_arena();
}
static V eb_transient_here(V h) { /* transient's builder, made in this arena as the evaluator's is */
  eb_bld *b = eb_kind_is(h, K_BLD) ? eb_bld_of(h) : 0;
  if (b) b->arena = eb_cur_arena();
  return h;
}
static void eb_state_init(void) { eb_state = eb_bld_new(B_VEC); }
static void eb_note_read(V path) { /* before read-file allocates: path doesn't move */
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (s && s->n > EB_READS_SLOT && eb_kind_is(s->slots[EB_READS_SLOT], K_BLD)) eb_push(s->slots[EB_READS_SLOT], path);
}
/* A closure the evaluator made, whose body is lifted and compiled (143):
   its compiled function called at once with its free variables' values,
   then xs (144). Program state slot EB_DIRECT_SLOT is lift.eb's
   (lift-direct!): a vector (closure values function patched?, twice), the
   last two called so, or #f. A patched function (122) that is hot isn't
   called: its tier has cc compile it. Not while anything watches or
   changes calls: a meter, the debugger, steps(f), generating. A kind guard
   that fails drops both, so the next call is the tier's, which counts it
   (120e). */
#define EB_DIRECT_SLOT 71
static int eb_generating(void);
static int eb_direct(eb_bld *b, V f, long n, const V *xs, V *out) {
  if (b->n <= EB_DIRECT_SLOT || !eb_kind_is(b->slots[EB_DIRECT_SLOT], K_VEC)) return 0;
  V *d = EB_OBJ(b->slots[EB_DIRECT_SLOT]) + 1;
  if (d[0] != f && (d += 4)[0] != f) return 0;
  if (eb_generating() || b->slots[31] != EB_FALSE || b->slots[59] != EB_FALSE || b->slots[65] != EB_FALSE) return 0;
  V g = d[2];
  if (d[3] == EB_TRUE) {
    const long *c = (const long *)EB_UNFIX(EB_FIELD(g, 4)); /* eb_jit_counts: count, limit */
    if (c[0] >= c[1]) return 0;
  }
  long k = EB_NFIELDS(EB_OBJ(d[1]));
  V a[k + n + 1];
  memcpy(a, EB_OBJ(d[1]) + 1, (size_t)k * sizeof(V));
  memcpy(a + k, xs, (size_t)n * sizeof(V));
  long fails = EB_SH.guard_fails;
  *out = eb_call(g, k + n, a);
  if (EB_SH.guard_fails != fails) b->slots[EB_DIRECT_SLOT] = EB_FALSE;
  return 1;
}
/* A module-level function, the record native.eb's compiled-def makes (prim
   name call arity (compiled closure tier get-fast)): patched code calls one
   for each function it calls. Its patched or compiled function called at
   once (144), when the record's call would do no more: xs as many as the
   closure takes, nothing watching, and neither hot nor about to be dropped
   for its failed guards, which are counted here too (tier's 9, 120e). */
static V eb_patched_call(V g, long n, const V *xs) { /* the calls beyond patched code, if an error comes out of it (148b) */
  if (!EB_SH.trapped || EB_SH.tries) return eb_call(g, n, xs);
  jmp_buf jb, *saved = eb_trap_to;
  eb_frame *fp = eb_fp;
  eb_trap_to = &jb;
  if (setjmp(jb)) {
    eb_trap_to = saved, eb_fp = fp;
    EB_SH.trapped(0);
    if (saved) longjmp(*saved, 1);
    static char msg[sizeof eb_trap_msg];
    memcpy(msg, eb_trap_msg, sizeof msg);
    eb_trap(msg);
  }
  V r = eb_call(g, n, xs);
  eb_trap_to = saved;
  return r;
}
static int eb_direct_tiered(eb_bld *b, V f, long n, const V *xs, V *out) {
  static V prim, compiled, closure, core;
  if (!prim) prim = eb_intern("prim"), compiled = eb_intern("compiled"), closure = eb_intern("closure"), core = eb_intern("core");
  if (!eb_record_of(f, prim) || EB_NSHOWN(EB_OBJ(f)) != 5 || !eb_record_of(EB_OBJ(f)[5], compiled)) return 0;
  if (EB_OBJ(f)[2] == compiled) return 0; /* what run made: its code may be its shape's, constants its first parameters (122) */
  V *c = EB_OBJ(EB_OBJ(f)[5]);
  if (!eb_kind_is(c[3], K_BLD) || !eb_record_of(c[2], closure) || !eb_record_of(EB_OBJ(c[2])[2], core)) return 0;
  eb_bld *t = eb_bld_of(c[3]);
  V g = t->slots[1] == EB_FIX(2) ? t->slots[2] : t->slots[1] == EB_FIX(1) ? t->slots[5] : EB_FALSE;
  if (!eb_kind_is(g, K_CLO) || EB_UNFIX(eb_vector_length(EB_OBJ(EB_OBJ(c[2])[2])[2])) != n) return 0;
  if (eb_generating() || b->slots[31] != EB_FALSE || b->slots[59] != EB_FALSE || b->slots[65] != EB_FALSE) return 0;
  if (t->slots[1] == EB_FIX(1)) {
    const long *k = (const long *)EB_UNFIX(EB_FIELD(g, 4)); /* eb_jit_counts: count, limit */
    if (k[0] >= k[1]) return 0;
  } else if (EB_UNFIX(t->slots[9]) >= 999)
    return 0;
  long fails = EB_SH.guard_fails;
  *out = t->slots[1] == EB_FIX(1) ? eb_patched_call(g, n, xs) : eb_call(g, n, xs);
  if (EB_SH.guard_fails != fails && t->slots[1] == EB_FIX(2)) {
    long d = EB_UNFIX(t->slots[9]) + EB_SH.guard_fails - fails;
    t->slots[9] = EB_FIX(d < 999 ? d : 999);
  }
  return 1;
}
static V eb_apply_hook(V f, long n, const V *xs) {
  static V show;
  if (n == 1 && EB_ISFIX(xs[0]) && eb_kind_is(f, K_REC) && eb_rec_n(f) == 4 && eb_rec_at(f, 1) == eb_sym_of("show", &show) &&
      strcmp(eb_sym_name(eb_rec_tag(f)), "prim") == 0) { /* the primitive show of an integer (144b); a C function has a field more */
    char t[24];
    return eb_string(t, sprintf(t, "%ld", EB_UNFIX(xs[0])));
  }
  eb_bld *b = eb_state ? eb_bld_of(eb_state) : 0;
  if (!b || b->n <= EB_APPLY_SLOT || !eb_kind_is(b->slots[EB_APPLY_SLOT], K_CLO)) eb_trap("not a function");
  /* a primitive's error is the call's, at its position; an interpreted
     function's errors are located by the evaluator (82) */
  const char *pos = eb_pos;
  if (!(eb_kind_is(f, K_REC) && strcmp(eb_sym_name(eb_rec_tag(f)), "prim") == 0)) eb_pos = 0;
  /* but an interpreted closure (core.eb's, params a core of names) given the
     wrong number is the call's error, as the evaluator locates it (121h) */
  if (eb_record_of(f, eb_intern("closure")) && EB_NSHOWN(EB_OBJ(f)) > 2 && eb_record_of(EB_OBJ(f)[2], eb_intern("core"))) {
    long k = EB_UNFIX(eb_vector_length(EB_OBJ(EB_OBJ(f)[2])[2]));
    if (k != n) eb_pos = pos, eb_arity_trap(k, n);
    V r;
    if (eb_direct(b, f, n, xs, &r)) {
      eb_pos = pos;
      return r;
    }
  }
  V r;
  if (b->n > 65 && eb_direct_tiered(b, f, n, xs, &r)) {
    eb_pos = pos;
    return r;
  }
  V args = EB_NIL;
  for (long i = n - 1; i >= 0; i--) args = eb_cons(xs[i], args);
  r = EB_CALL2(b->slots[EB_APPLY_SLOT], f, args);
  eb_pos = pos;
  return r;
}
/* What a unit on the program's heap asks its evaluator (69): the function
   (op a b c) in program state slot EB_SERVICE_SLOT (native.eb's): 'global
   a, a module-level name's value; 'island a b c, form b of unit a's run by
   the evaluator with c, the values of the unit's variables it names. */
#define EB_SERVICE_SLOT 37
static V eb_service(const char *op, V a, V b, V c) {
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!s || s->n <= EB_SERVICE_SLOT || !eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) eb_trap("hosted: no evaluator to ask");
  V f = s->slots[EB_SERVICE_SLOT];
  const char *pos = eb_pos; /* what the evaluator runs it locates itself (82); a name looked up is the call's */
  if (strcmp(op, "global")) eb_pos = 0;
  V r = EB_CALL4(f, eb_intern(op), a, b, c);
  eb_pos = pos;
  return r;
}
static V eb_global_ref(V name) { return eb_service("global", name, EB_NIL, EB_NIL); }

/* ------------------------------------------------------------- instances (94c) */
/* A record of a type a program declares (.ella's record and variant) has
   equality, a hash, an order, its printing and arithmetic only through an
   instance of eq, hash, ord, show or number, which the evaluator knows
   (expand.eb's instance table, state 45). Asked (instance method x), it
   answers the method's function; #t when x's type is the implementation's
   own, compared and hashed field by field; #f when x's type needs an
   instance and has none. A #t is remembered by (method, tag), here only:
   it is the same answer every time, and a function is a value the next
   collection may move. */
static V *eb_plain_tab;
static long eb_plain_cap, eb_plain_n;
static long eb_plain_slot(V m, V t) {
  long i = (long)(eb_mum((uint64_t)m ^ EB_H1, (uint64_t)t ^ EB_H2) & (uint64_t)(eb_plain_cap - 1));
  while (eb_plain_tab[2 * i] && !(eb_plain_tab[2 * i] == m && eb_plain_tab[2 * i + 1] == t)) i = (i + 1) & (eb_plain_cap - 1);
  return i;
}
static void eb_plain_add(V m, V t) {
  if (2 * (eb_plain_n + 1) > eb_plain_cap) {
    V *old = eb_plain_tab;
    long oc = eb_plain_cap;
    eb_plain_cap = oc ? 2 * oc : 64;
    eb_plain_tab = calloc((size_t)eb_plain_cap * 2, sizeof(V));
    if (!eb_plain_tab) eb_trap("out of memory");
    for (long i = 0; i < oc; i++)
      if (old[2 * i]) {
        long j = eb_plain_slot(old[2 * i], old[2 * i + 1]);
        eb_plain_tab[2 * j] = old[2 * i], eb_plain_tab[2 * j + 1] = old[2 * i + 1];
      }
    free(old);
  }
  long i = eb_plain_slot(m, t);
  if (!eb_plain_tab[2 * i]) eb_plain_tab[2 * i] = m, eb_plain_tab[2 * i + 1] = t, eb_plain_n++;
}
static V eb_instance_of(V method, V x) {
  if (!eb_kind_is(x, K_REC)) return EB_TRUE;
  V tag = eb_rec_tag(x);
  if (eb_plain_cap && eb_plain_tab[2 * eb_plain_slot(method, tag)]) return EB_TRUE;
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!s || s->n <= EB_SERVICE_SLOT || !eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) return EB_TRUE;
  EB_SH.inst_lookups++;
  V r = eb_service("instance", method, x, EB_NIL);
  if (r == EB_TRUE) eb_plain_add(method, tag);
  return r;
}
static V eb_call_fn(V f, long n, const V *a) { return eb_kind_is(f, K_CLO) ? eb_call(f, n, a) : eb_apply_hook(f, n, a); }
/* A symbol's source name: a module's name·qN (a record's tag, 118c) or a
   generated name·gN is name, as code.eb's symbol-name prints it. */
static int eb_source_len(const char *s) {
  const char *d = strstr(s, "\xc2\xb7");
  return d ? (int)(d - s) : (int)strlen(s);
}
static void eb_no_instance(const char *trait, V x) {
  const char *t = eb_sym_name(eb_rec_tag(x));
  int n = eb_source_len(t);
  char m[400];
  snprintf(m, sizeof m, "%.*s has no %s instance: derive it (@derive(%s)) or write one (instance %s[%.*s])", n, t, trait,
           strcmp(trait, "hash") == 0 ? "eq, hash" : trait, trait, n, t);
  eb_trap(m);
}
/* (instance-method m x): the function an instance gives method m for x's
   type, or #f; a trait's method calls it (prelude.eb's trait) */
static V eb_instance_method(V m, V x) {
  if (!EB_ISSYM(m)) eb_trap("instance-method: the method must be a symbol");
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!s || s->n <= EB_SERVICE_SLOT || !eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) return EB_FALSE;
  EB_SH.inst_lookups++;
  return eb_service("instance-method", m, x, EB_NIL);
}
/* (function-tree f n) (139a): f, a def of n numbers, as a tree of operations
   (native.eb), or #f; a program without its evaluator can't say */
static V eb_function_tree(V f, V n) {
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!s || s->n <= EB_SERVICE_SLOT || !eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) return EB_FALSE;
  return eb_service("function-tree", f, n, EB_NIL);
}
static V eb_instance_lookups(void) { return EB_FIX(EB_SH.inst_lookups); } /* (instance-lookups) (94e) */
static V eb_number_op(const char *method, V a, V b) {
  static V syms[4];
  int k = method[0] == 'a' ? 0 : method[0] == 's' ? 1 : method[0] == 'm' ? 2 : 3;
  V r = eb_kind_is(a, K_REC) ? a : b; /* 2 * v: v's (139a) */
  V f = eb_instance_of(eb_sym_of(method, &syms[k]), r);
  if (f == EB_TRUE || f == EB_FALSE) {
    const char *t = eb_sym_name(eb_rec_tag(r));
    int n = eb_source_len(t);
    char m[300];
    snprintf(m, sizeof m, "%.*s has no number instance, so no %s: write one (instance number[%.*s])", n, t, method, n, t);
    eb_trap(m);
  }
  return b == EB_UNSET ? eb_call_fn(f, 1, &a) : eb_call_fn(f, 2, (V[]){a, b});
}
/* a op b for integers past i64 (99): lib/bigint.eb's, asked through
   EB_BIGNUM_SLOT, with each operand as (sign . limbs); a result that fits
   in an i64 comes back as one. sym is the operation as the program names
   it, for its errors. */
static V eb_big_parts(V x) {
  if (eb_isbig(x)) return eb_cons(EB_OBJ(x)[1], EB_OBJ(x)[2]);
  long n = eb_ival(x, "bignum"), k = 0;
  unsigned long u = n < 0 ? -(unsigned long)n : (unsigned long)n;
  V l[3];
  for (; u; u /= EB_BIG_BASE) l[k++] = EB_FIX((long)(u % EB_BIG_BASE));
  return eb_cons(EB_FIX(n < 0 ? -1 : n > 0), eb_vector(k, l));
}
static V eb_big_op(const char *op, const char *sym, V a, V b) {
  if (!eb_isint(a)) eb_ival(a, sym);
  if (!eb_isint(b)) eb_ival(b, sym);
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!s || s->n <= EB_BIGNUM_SLOT || !eb_kind_is(s->slots[EB_BIGNUM_SLOT], K_CLO)) {
    if (eb_isbig(a) || eb_isbig(b)) eb_trap("integer overflow: a bignum here has no lib/bigint.eb to compute with");
    __int128 x = eb_ival(a, sym), y = eb_ival(b, sym);
    eb_overflow(sym, op[0] == 'a' ? x + y : op[0] == 's' ? x - y : op[0] == 'm' && op[1] == 'u' ? x * y : -x);
  }
  V f = s->slots[EB_BIGNUM_SLOT];
  V pa = eb_big_parts(a);
  V pb = eb_big_parts(b);
  V r = EB_CALL3(f, eb_intern(op), pa, pb);
  if (!eb_is_pair(r) || !EB_ISFIX(eb_pcar(r)) || !eb_kind_is(eb_pcdr(r), K_VEC))
    eb_trap("bignum: lib/bigint.eb's result isn't (sign . limbs)");
  long sign = EB_UNFIX(eb_pcar(r));
  V mv = eb_pcdr(r);
  long n = EB_NSHOWN(EB_OBJ(mv));
  if (sign == 0 || n == 0) return EB_FIX(0);
  if (n <= 3) {
    long l[3];
    for (long i = 0; i < n; i++) l[i] = EB_UNFIX(EB_OBJ(mv)[1 + i]);
    return eb_big_make(sign, l, n);
  }
  V *p = eb_alloc(K_BIG, 0, 2);
  p[1] = EB_FIX(sign < 0 ? -1 : 1), p[2] = mv;
  return (V)p;
}
/* a / b where either is a bignum (147): a quotient of 64 bits or more, scaled by a power of 2, and whether anything is left */
static double eb_big_ratio(V a, V b) {
  char fa[24], fb[24], *ta = fa, *tb = fb;
  if (eb_isbig(a)) ta = eb_big_text(a); else snprintf(fa, sizeof fa, "%ld", eb_ival(a, "/"));
  if (eb_isbig(b)) tb = eb_big_text(b); else snprintf(fb, sizeof fb, "%ld", eb_ival(b, "/"));
  long la = (long)strlen(ta) - (ta[0] == '-'), lb = (long)strlen(tb) - (tb[0] == '-');
  int neg = (ta[0] == '-') != (tb[0] == '-');
  if (ta != fa) free(ta);
  if (tb != fb) free(tb);
  if (a == EB_FIX(0)) return 0.0;
  long s = 70 - (long)((double)(la - 1 - lb) * 3.321928094887362);
  V p = EB_FIX(1);
  for (long k = s < 0 ? -s : s; k > 0; k -= 60) p = eb_mul(p, eb_int(1L << (k < 60 ? k : 60)));
  if (s > 0) a = eb_mul(a, p); else b = eb_mul(b, p);
  V q = eb_div(a, b);                                   /* rounded down: its size rounded up is 1 more */
  int left = eb_mod(a, b) != EB_FIX(0);
  if (neg) q = eb_neg(q), q = left ? eb_sub(q, EB_FIX(1)) : q;
  double x = eb_fval_of(eb_int_to_float(eb_add(eb_mul(q, EB_FIX(2)), EB_FIX(left))));
  x = ldexp(x, (int)(s < -100000 ? 100000 : s > 100000 ? -100000 : -s - 1));
  if (isinf(x)) eb_trap("/: the quotient is past what a float holds (// gives the integer)");
  return neg ? -x : x;
}
/* compare's order (89), and <'s: numbers, strings by their bytes, symbols
   by their names, #f before #t, nil before a pair, lists and vectors
   element by element, a declared type's records by its ord instance */
static long eb_order(V a, V b, const char *who) {
  if (eb_flt_pair(a, b, who)) {
    double x = eb_fval_of(a), y = eb_fval_of(b);
    return x < y ? -1 : x > y;
  }
  if (eb_isint(a) && eb_isint(b)) {
    if (eb_isbig(a) || eb_isbig(b)) return eb_big_cmp(a, b);
    long x = eb_ival(a, who), y = eb_ival(b, who);
    return x < y ? -1 : x != y;
  }
  if (eb_kind_is(a, K_STR) && eb_kind_is(b, K_STR)) {
    long n = EB_STR_LEN(a) < EB_STR_LEN(b) ? EB_STR_LEN(a) : EB_STR_LEN(b);
    int c = memcmp(EB_STR_BYTES(a), EB_STR_BYTES(b), (size_t)n);
    return c ? (c < 0 ? -1 : 1) : EB_STR_LEN(a) < EB_STR_LEN(b) ? -1 : EB_STR_LEN(a) > EB_STR_LEN(b);
  }
  if (EB_ISSYM(a) && EB_ISSYM(b)) {
    int c = strcmp(eb_sym_name(a), eb_sym_name(b));
    return c < 0 ? -1 : c > 0;
  }
  if ((a == EB_TRUE || a == EB_FALSE) && (b == EB_TRUE || b == EB_FALSE)) return a == b ? 0 : a == EB_FALSE ? -1 : 1;
  if ((a == EB_NIL || eb_is_pair(a)) && (b == EB_NIL || eb_is_pair(b))) {
    while (eb_is_pair(a) && eb_is_pair(b)) {
      long c = eb_order(eb_pcar(a), eb_pcar(b), who);
      if (c) return c;
      a = eb_pcdr(a), b = eb_pcdr(b);
    }
    if (a == EB_NIL || b == EB_NIL) return a == b ? 0 : a == EB_NIL ? -1 : 1;
    return eb_order(a, b, who);
  }
  if (eb_kind_is(a, K_VEC) && eb_kind_is(b, K_VEC)) {
    long n = EB_NFIELDS(EB_OBJ(a)), m = EB_NFIELDS(EB_OBJ(b));
    for (long i = 0; i < n && i < m; i++) {
      long c = eb_order(EB_OBJ(a)[1 + i], EB_OBJ(b)[1 + i], who);
      if (c) return c;
    }
    return n < m ? -1 : n > m;
  }
  if (eb_kind_is(a, K_REC) && eb_kind_is(b, K_REC)) {
    static V compare_sym;
    V f = eb_instance_of(eb_sym_of("compare", &compare_sym), a);
    if (f == EB_FALSE) eb_no_instance("ord", a);
    if (f != EB_TRUE) {
      long c = eb_ival(eb_call_fn(f, 2, (V[]){a, b}), who);
      return c < 0 ? -1 : c > 0;
    }
  }
  char m[120];
  snprintf(m, sizeof m, "%s: no order between ", who);
  eb_trap_of(m, eb_cons(a, eb_cons(b, EB_NIL)), "");
  return 0;
}
static V eb_compare(V a, V b) { return EB_FIX(eb_order(a, b, "compare")); }
/* (hash x): x's key hash (94b's, or its type's instance), as an int */
static V eb_hash_value(V x) { return EB_FIX((long)(eb_key_hash(x, "hash") >> 3)); }
/* Instances as values (94d): prelude.eb's (%instance trait tags methods
   name), methods ((method . function) ...). A map made by (map-keyed i)
   hashes and compares its keys by i's hash and eq; one made by map-set
   or map-remove from it keeps i. */
static int eb_is_instance(V i) {
  static V tag;
  return eb_kind_is(i, K_REC) && EB_OBJ(i)[1] == eb_sym_of("%instance", &tag) && EB_NFIELDS(EB_OBJ(i)) >= 5;
}
static V eb_inst_fn(V i, const char *method, V *cache) { /* i's function for method, or 0 */
  V m = eb_sym_of(method, cache);
  for (V ms = EB_OBJ(i)[4]; eb_is_pair(ms); ms = eb_pcdr(ms)) {
    V e = eb_pcar(ms);
    if (eb_is_pair(e) && eb_pcar(e) == m) return eb_pcdr(e);
  }
  return 0;
}
static uint64_t eb_mkey_hash(V k, const char *who) {
  if (!EB_SH.key_inst) return eb_key_hash(k, who);
  static V hash_sym;
  V f = eb_inst_fn(EB_SH.key_inst, "hash", &hash_sym);
  if (!f) eb_trap("map: its key instance has no hash");
  return eb_mum((uint64_t)eb_ival(eb_call_fn(f, 1, &k), "hash") ^ EB_H2, EB_H3);
}
static int eb_mkey_eq(V a, V b) {
  if (!EB_SH.key_inst) return eb_equal(a, b);
  static V eq_sym;
  V f = eb_inst_fn(EB_SH.key_inst, "eq", &eq_sym);
  if (!f) eb_trap("map: its key instance has no eq");
  return EB_TRUTHY(eb_call_fn(f, 2, (V[]){a, b}));
}
static V eb_map_keyed(V i) { /* (map-keyed i): an empty map keyed by instance i */
  static V key_sym;
  if (!eb_is_instance(i) || EB_OBJ(i)[2] != eb_sym_of("key", &key_sym))
    eb_trap("map-keyed: expected an instance of key, its hash and eq (instance name: key[t])");
  V e = eb_empty_map();
  return eb_map_make_in(0, 0, EB_MAP_ROOT(e), i);
}
static V eb_map_key_instance(V m) { /* (map-key-instance m): m's key instance, or #f */
  if (!eb_kind_is(m, K_MAP)) eb_trap("map-key-instance: not a map");
  return EB_MAP_INST(m) == EB_NIL ? EB_FALSE : EB_MAP_INST(m);
}
/* (apply-with-instances f instances args): f called with args, given
   instances, which a function with bounds takes as it starts
   (take-instances f, prelude.eb's with-bounds); no other function does */
static V eb_apply_with_instances(V f, V insts, V args) {
  long n = 0;
  for (V a = args; eb_is_pair(a); a = eb_pcdr(a)) n++;
  V xs[16];
  if (n > 16) eb_trap("apply-with-instances: at most 16 arguments");
  n = 0;
  for (V a = args; eb_is_pair(a); a = eb_pcdr(a)) xs[n++] = eb_pcar(a);
  EB_SH.pend_f = f, EB_SH.pend_insts = insts;
  V r = eb_call_fn(f, n, xs);
  EB_SH.pend_f = 0, EB_SH.pend_insts = 0;
  return r;
}
static V eb_take_instances(V f) { /* (take-instances f): the instances f was just given, or () */
  V r = EB_SH.pend_f && EB_SH.pend_f == f ? EB_SH.pend_insts : EB_NIL;
  EB_SH.pend_f = 0, EB_SH.pend_insts = 0;
  return r;
}
static V eb_island(long n, const V *xs) { /* (%island unit-key index value ...) */
  V vs = EB_NIL;
  for (long i = n - 1; i >= 2; i--) vs = eb_cons(xs[i], vs);
  return eb_service("island", xs[0], xs[1], vs);
}
static inline int eb_is_code(V x) {
  static V code;
  if (!code) code = eb_intern("code");
  return eb_kind_is(x, K_REC) && EB_OBJ(x)[1] == code;
}
/* 121e: two fixnums' + - < > <= >= = in place, slow the call for the rest;
   EB_AT(pos, e) stores pos while e runs and puts eb_pos back after */
#define EB_FX_ADD(a, b, slow) \
  ({ long _r; (EB_ISFIX(a) & EB_ISFIX(b)) && !__builtin_add_overflow((long)(a), (long)(b) - 1, &_r) ? (V)_r : (slow); })
#define EB_FX_SUB(a, b, slow) \
  ({ long _r; (EB_ISFIX(a) & EB_ISFIX(b)) && !__builtin_sub_overflow((long)(a), (long)(b) - 1, &_r) ? (V)_r : (slow); })
#define EB_FX_CMP(a, b, op, slow) ((EB_ISFIX(a) & EB_ISFIX(b)) ? EB_BOOL((long)(a) op (long)(b)) : (slow))
#define EB_FX_LT(a, b, slow) EB_FX_CMP(a, b, <, slow)
#define EB_FX_GT(a, b, slow) EB_FX_CMP(a, b, >, slow)
#define EB_FX_LE(a, b, slow) EB_FX_CMP(a, b, <=, slow)
#define EB_FX_GE(a, b, slow) EB_FX_CMP(a, b, >=, slow)
#define EB_FX_EQ(a, b, slow) EB_FX_CMP(a, b, ==, slow)
#define EB_AT(pos, e) ({ const char *_s = eb_pos; eb_pos = (pos); V _v = (e); eb_pos = _s; _v; })
/* R1's guard in place (121a): a fixnum is never code, answered by its tag */
#define EB_CODE_MAYBE(x) (!EB_ISFIX(x) && eb_is_code(x))
static int eb_any_code(long n, const V *xs) {
  for (long i = 0; i < n; i++)
    if (eb_is_code(xs[i])) return 1;
  return 0;
}
/* (%deopt?): is a meter running (program state 31)? Then compiled code
   hands its call to the evaluator, which counts what it makes. */
static int eb_deopt(void) {
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  return s && s->n > 31 && EB_TRUTHY(s->slots[31]);
}
/* (%generating?): is the program generating (program state 4, 70)? Then a
   function runs its body for generating: names bound to code are bound by
   the evaluator's rules (R3), and a do's code is statements (R6). */
static int eb_generating(void) {
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  return s && s->n > 4 && EB_ISFIX(s->slots[4]) && EB_UNFIX(s->slots[4]) > 0;
}
/* (%gen-bind unit-key index k value ...): the names of binding index of
   unit key bound to the values as the evaluator binds them while
   generating (later-bind), then k called with what each name is bound to */
static V eb_gen_bind(long n, const V *xs) {
  V vs = EB_NIL;
  for (long i = n - 1; i >= 2; i--) vs = eb_cons(xs[i], vs);
  return eb_service("bind", xs[0], xs[1], vs);
}
/* (%gen-do value ...): a do's values while generating: the code before the
   last made statements (later-do-values) */
static V eb_gen_do(long n, const V *xs) {
  V vs = EB_NIL;
  for (long i = 0; i < n; i++) vs = eb_cons(xs[i], vs);
  return eb_service("do", vs, EB_NIL, EB_NIL);
}
static V eb_r1(const char *name, long n, const V *xs) { /* R1: the evaluator's primitive builds the code */
  return eb_apply_hook(eb_global_ref(eb_intern(name)), n, xs);
}
static V eb_freeze(V h) { /* the value built; the builder is dead after it */
  if (!eb_kind_is(h, K_BLD)) eb_trap("freeze!: not a builder");
  eb_bld *b = eb_writable(h, eb_bld_of(h) ? eb_bld_of(h)->kind : B_VEC, "freeze!");
  V r;
  if (b->kind == B_VEC && b->n >= EB_LARGE && b->n <= EB_HDR_MAX) { /* its block becomes the vector: no copy (127) */
    V *blk = realloc(b->slots - 1, (size_t)(b->n + 1) * sizeof(V)); /* the capacity it didn't use, given back */
    if (!blk) eb_trap("out of memory");
    blk[0] = ((V)b->n << 36) | ((V)K_VEC << 1);
    eb_large_add(blk);
    b->slots = 0;
    r = (V)blk;
  } else if (b->kind == B_VEC) r = eb_vector(b->n, b->slots);
  else if (b->kind == B_MAP) {
    eb_ents es = {0, 0, 0};
    for (long i = 0; i < b->cap; i++)
      if (b->slots[EB_TS * i] != EB_UNSET)
        eb_ents_put(&es, 0, b->slots[EB_TS * i], b->slots[EB_TS * i + 1], eb_ival(b->slots[EB_TS * i + 2], "freeze!"));
    r = eb_map_of(&es);
  }
  else r = eb_string(b->bytes ? b->bytes : "", b->n);
  EB_OBJ(h)[1] = 0;
  eb_bld_free(b);
  return r;
}

/* ------------------------------------------------------------- C programs */
/* (c-compile src [shared]) -> the path of the program (or with shared, the
   library) cc -O2 builds from C text src (62), in a directory of its own,
   named by src's content: built once. (c-compile src 'probe) -> the library's
   path if it is built already, else #f, building nothing (65).
   (c-exec exe [args]) -> what it prints, its last newline dropped; it fails
   with what it wrote to stderr. The native program builds and runs hosted
   programs with them (hosted-exe, 51), as stage 0 does with c_build. */
static void eb_text_puts(eb_text *t, const char *s) { eb_text_put(t, s, (long)strlen(s)); }
static void eb_text_file(eb_text *t, const char *path) { /* t: path's bytes, or empty */
  t->n = 0;
  FILE *f = fopen(path, "rb");
  if (!f) return;
  char buf[4096];
  size_t k;
  while ((k = fread(buf, 1, sizeof buf, f)) > 0) eb_text_put(t, buf, (long)k);
  fclose(f);
}
static void eb_text_quote(eb_text *t, const char *s) { /* s for sh, in '' */
  eb_text_put(t, "'", 1);
  for (; *s; s++)
    if (*s == '\'') eb_text_put(t, "'\\''", 4);
    else eb_text_put(t, s, 1);
  eb_text_put(t, "'", 1);
}
/* The local headers C text includes (129c): each `#include "h"` line's file,
   as cc finds it (the including header's directory, then -I ., the working
   directory), its bytes appended to t and its own local includes after it,
   to depth 8. Their bytes are in the digest that names what c-compile
   builds, so a header edited between runs is built again, not reused. */
static void eb_c_includes(eb_text *t, const char *s, long n, const char *from, int depth) {
  if (depth > 8) return;
  for (long i = 0; i < n; i++) {
    if (!(i == 0 || s[i - 1] == '\n')) continue;
    long j = i;
    while (j < n && (s[j] == ' ' || s[j] == '\t')) j++;
    if (j >= n || s[j] != '#') continue;
    j++;
    while (j < n && (s[j] == ' ' || s[j] == '\t')) j++;
    if (n - j < 7 || memcmp(s + j, "include", 7) != 0) continue;
    j += 7;
    while (j < n && (s[j] == ' ' || s[j] == '\t')) j++;
    if (j >= n || s[j] != '"') continue;
    long k = j + 1;
    while (k < n && s[k] != '"' && s[k] != '\n') k++;
    if (k >= n || s[k] != '"' || k - j - 1 >= 400) continue;
    char h[420], path[900];
    memcpy(h, s + j + 1, (size_t)(k - j - 1)), h[k - j - 1] = 0;
    eb_text f = {0, 0, 0};
    path[0] = 0;
    if (h[0] != '/' && from) {             /* beside the header that includes it */
      const char *slash = strrchr(from, '/');
      if (slash) snprintf(path, sizeof path, "%.*s/%s", (int)(slash - from), from, h);
    }
    if (path[0]) eb_text_file(&f, path);
    if (!f.n) snprintf(path, sizeof path, "%s", h), eb_text_file(&f, path);
    if (f.n) {
      eb_note_dep(path);
      eb_text_puts(t, h), eb_text_put(t, "\n", 1), eb_text_put(t, f.s, f.n);
      eb_c_includes(t, f.s, f.n, path, depth + 1);
    }
    free(f.s);
  }
}
/* C with the line "msp: native", as a comment, is built for this machine (135):
   -O3 and -march=native, whose vectors c-emit's C, built elsewhere, can't
   assume. The rest changes no result: no multiply and add fused into one
   rounding, no errno or trap flags kept, and nothing reassociated. */
#define EB_NATIVE_MARK "/* msp: native */\n"
#define EB_NATIVE_FLAGS "-O3 -march=native -fopenmp-simd -ffp-contract=off -fno-math-errno -fno-trapping-math "
static int eb_c_native(const char *s, long n) {
  long k = (long)strlen(EB_NATIVE_MARK);
  for (long i = 0; i + k <= n; i++)
    if ((i == 0 || s[i - 1] == '\n') && memcmp(s + i, EB_NATIVE_MARK, (size_t)k) == 0) return 1;
  return 0;
}
static void eb_c_machine(eb_text *t) { /* the flags, and what -march=native depends on: the first processor's name and features */
  eb_text_puts(t, EB_NATIVE_FLAGS);
  eb_text f = {0, 0, 0};
  eb_text_file(&f, "/proc/cpuinfo");
  for (long i = 0; i < f.n && f.s[i] != '\n';) {
    long j = i;
    while (j < f.n && f.s[j] != '\n') j++;
    if (j - i > 10 && (memcmp(f.s + i, "model name", 10) == 0 || memcmp(f.s + i, "flags", 5) == 0)) eb_text_put(t, f.s + i, j - i);
    i = j + 1;
  }
  free(f.s);
}
/* The cache of what cc built, TMPDIR/eb-c-UID, kept within bounds (146): a
   file not used for 7 days goes (one that is used is touched), and past 2 GB
   in all the ones unused the longest, down to 1.5 GB; but none used in the
   last minute, which another run may be about to load. Unlinking one that is
   loaded does it no harm. Looked at after each build, and once a day.
   EB_CACHE_MB in the environment is another limit than 2 GB. */
static long eb_cache_most(void) {
  const char *mb = getenv("EB_CACHE_MB");
  long n = mb ? atol(mb) : 0;
  return n > 0 ? n << 20 : 2L << 30;
}
#define EB_CACHE_DAYS 7
typedef struct { long used, size; char *path; } eb_cached;
static int eb_cached_older(const void *a, const void *b) {
  long x = ((const eb_cached *)a)->used, y = ((const eb_cached *)b)->used;
  return (x > y) - (x < y);
}
static void eb_cache_prune(const char *dir, int built) {
  char path[1024], stamp[600];
  struct stat st;
  long now = (long)time(0), all = 0, n = 0, cap = 0, most = eb_cache_most();
  snprintf(stamp, sizeof stamp, "%s/pruned", dir);
  if (!built && stat(stamp, &st) == 0 && now - (long)st.st_mtime < 86400) return;
  int f = open(stamp, O_WRONLY | O_CREAT, 0600);
  if (f >= 0) futimens(f, 0), close(f);
  DIR *d = opendir(dir);
  eb_cached *c = 0;
  for (struct dirent *e; d && (e = readdir(d));) {
    if (e->d_name[0] == '.' || strcmp(e->d_name, "pruned") == 0) continue;
    snprintf(path, sizeof path, "%s/%s", dir, e->d_name);
    if (lstat(path, &st) != 0) continue;
    if (S_ISDIR(st.st_mode)) { /* a process's own: empty, unless it was killed */
      if (now - (long)st.st_mtime > 86400) rmdir(path);
      continue;
    }
    if (!S_ISREG(st.st_mode)) continue;
    if (n == cap) {
      eb_cached *g = realloc(c, (size_t)(cap = cap ? 2 * cap : 1024) * sizeof *c);
      if (!g) break;
      c = g;
    }
    long size = (long)st.st_blocks * 512;
    c[n++] = (eb_cached){(long)st.st_mtime, size, strdup(path)}, all += size;
  }
  if (d) closedir(d);
  if (n) qsort(c, (size_t)n, sizeof *c, eb_cached_older);
  int over = all > most;
  for (long i = 0; i < n; i++) {
    long age = now - c[i].used;
    if (age > 60 && c[i].path && (age > EB_CACHE_DAYS * 86400L || (over && all > most / 4 * 3))) unlink(c[i].path), all -= c[i].size;
    free(c[i].path);
  }
  free(c);
}
static V eb_c_compile(long nargs, const V *xs) { /* (c-compile src [shared]) */
  if (nargs < 1 || nargs > 2 || !eb_kind_is(xs[0], K_STR)) eb_trap("c-compile: expected C source, as a string");
  V src = xs[0];
  int shared = nargs == 2 && xs[1] != EB_FALSE && xs[1] != EB_NIL;
  int probe = nargs == 2 && EB_ISSYM(xs[1]) && strcmp(eb_sym_name(xs[1]), "probe") == 0;
  int native = eb_c_native(EB_STR_BYTES(src), EB_STR_LEN(src));
  const char *tmp = getenv("TMPDIR");
  char dir[512], own[540], name[64], out[600], path[640], err[640], part[640], cpath[620];
  snprintf(dir, sizeof dir, "%s/eb-c-%ld", tmp && *tmp ? tmp : "/tmp", (long)getuid());
  mkdir(dir, 0700);
  uint64_t d = eb_digest48((const unsigned char *)EB_STR_BYTES(src), EB_STR_LEN(src));
  {
    eb_text inc = {0, 0, 0};
    eb_c_includes(&inc, EB_STR_BYTES(src), EB_STR_LEN(src), 0, 0);
    if (native) eb_c_machine(&inc);
    if (inc.n) { /* the text, then its headers: C with none keeps its name */
      eb_text all = {0, 0, 0};
      eb_text_put(&all, EB_STR_BYTES(src), EB_STR_LEN(src)), eb_text_put(&all, inc.s, inc.n);
      d = eb_digest48((const unsigned char *)all.s, all.n);
      free(all.s);
    }
    free(inc.s);
  }
  snprintf(name, sizeof name, "%012llx-%ld%s", (unsigned long long)d, EB_STR_LEN(src), shared ? ".so" : "");
  snprintf(out, sizeof out, "%s/%s", dir, name);
  if (probe) return access(out, R_OK) == 0 ? eb_string(out, (long)strlen(out)) : EB_FALSE;
  /* built in a directory of this process's, then renamed: another process
     building the same C at once (63) never sees half a file. The same
     names inside it, since the program records its source's name. */
  static int pruned;
  if (!pruned) pruned = 1, eb_cache_prune(dir, 0);
  snprintf(own, sizeof own, "%s/%ld", dir, (long)getpid());
  snprintf(part, sizeof part, "%s/%s", own, name);
  snprintf(path, sizeof path, "%s.c", part);
  snprintf(err, sizeof err, "%s.err", part);
  snprintf(cpath, sizeof cpath, "%s.c", out);
  if (utimensat(AT_FDCWD, out, 0, 0) != 0) { /* used now, if it is there */
    mkdir(own, 0700);
    FILE *f = fopen(path, "wb");
    if (!f || fwrite(EB_STR_BYTES(src), 1, (size_t)EB_STR_LEN(src), f) != (size_t)EB_STR_LEN(src))
      eb_trap("c-compile: can't write the C");
    fclose(f);
    eb_text cmd = {0, 0, 0};
    eb_text_puts(&cmd, "cc -O2 -std=c11 -D_POSIX_C_SOURCE=199309L -Wall ");
    if (native) eb_text_puts(&cmd, EB_NATIVE_FLAGS); /* a later -O is the one used */
    if (shared) eb_text_puts(&cmd, "-shared -fPIC -Wl,-Bsymbolic "); /* a call inside the unit stays in it */
    if (EB_STR_LEN(src) > 22 && !memcmp(EB_STR_BYTES(src), "#define EB_SHARED_UNIT", 22)) eb_text_puts(&cmd, "-g1 "); /* its lines (148b) */
    eb_text_puts(&cmd, "-I . -o ");
    eb_text_quote(&cmd, part), eb_text_puts(&cmd, " "), eb_text_quote(&cmd, path);
    eb_text_puts(&cmd, " -lm 2> "), eb_text_quote(&cmd, err), eb_text_put(&cmd, "", 1);
    int rc = system(cmd.s);
    free(cmd.s);
    if (rc != 0) {
      eb_text e = {0, 0, 0};
      eb_text_puts(&e, "C compiler failed:\n");
      eb_text_file(&e, err);
      while (e.n && (e.s[e.n - 1] == '\n' || e.s[e.n - 1] == ' ')) e.n--;
      eb_text_put(&e, "", 1);
      remove(path), remove(err), rmdir(own);
      eb_trap(e.s);
    }
    remove(err);
    if (rename(path, cpath) != 0 || rename(part, out) != 0) eb_trap("c-compile: can't rename what it built");
    rmdir(own);
    eb_cache_prune(dir, 1);
  } else
    utimensat(AT_FDCWD, cpath, 0, 0);
  return eb_string(out, (long)strlen(out));
}
static V eb_c_exec(long n, const V *xs) { /* (c-exec exe [args]) */
  if (n < 1 || n > 2 || !eb_kind_is(xs[0], K_STR)) eb_trap("c-exec: expected a program's path, and a list of arguments");
  const char *tmp = getenv("TMPDIR");
  char err[600];
  snprintf(err, sizeof err, "%s/eb-c-exec-%ld-%ld.err", tmp && *tmp ? tmp : "/tmp", (long)getuid(), (long)getpid());
  eb_text cmd = {0, 0, 0}, o = {0, 0, 0};
  eb_text_quote(&cmd, EB_STR_BYTES(xs[0]));
  for (V p = n == 2 ? xs[1] : EB_NIL; p != EB_NIL; p = eb_cdr(p)) {
    if (!eb_kind_is(eb_car(p), K_STR)) eb_trap("c-exec: an argument must be a string");
    eb_text_puts(&cmd, " "), eb_text_quote(&cmd, EB_STR_BYTES(eb_car(p)));
  }
  eb_text_puts(&cmd, " 2> "), eb_text_quote(&cmd, err), eb_text_put(&cmd, "", 1);
  fflush(stdout);
  FILE *f = popen(cmd.s, "r");
  free(cmd.s);
  if (!f) eb_trap("c-exec: can't run the program");
  char buf[4096];
  size_t k;
  while ((k = fread(buf, 1, sizeof buf, f)) > 0) eb_text_put(&o, buf, (long)k);
  int rc = pclose(f);
  if (rc != 0) {
    eb_text e = {0, 0, 0};
    char m[64];
    eb_text_put(&e, m, snprintf(m, sizeof m, "the program failed (%d):\n", WIFEXITED(rc) ? WEXITSTATUS(rc) : -1));
    eb_text s = {0, 0, 0};
    eb_text_file(&s, err);
    long a = 0, z = s.n;   /* stripped, as Python's strip() */
    while (a < z && (s.s[a] == '\n' || s.s[a] == ' ' || s.s[a] == '\t')) a++;
    while (z > a && (s.s[z - 1] == '\n' || s.s[z - 1] == ' ' || s.s[z - 1] == '\t')) z--;
    eb_text_put(&e, s.s ? s.s + a : "", z - a), eb_text_put(&e, "", 1);
    remove(err);
    eb_trap(e.s);
  }
  remove(err);
  while (o.n && o.s[o.n - 1] == '\n') o.n--;
  V r = eb_string(o.s ? o.s : "", o.n);
  free(o.s);
  return r;
}

/* ------------------------------------------------------------- a program's effects */
/* (101) What a program's main is given besides print, read-file and
   command-line: stdin, writing a file, a directory's names, the
   environment, running a process, its exit status. The native program is
   handed them (build-source's io), as a library has no effects. What may be
   missing is an option, some(v) or none() (92). Reading stdin flushes stdout
   first, so a prompt shows. */
static V eb_option(V v, int some) {
  static V tags[2];
  if (!tags[0]) tags[0] = eb_intern("none"), tags[1] = eb_intern("some");
  V xs[2] = {tags[some], v};
  return eb_make_record(some ? 2 : 1, xs);
}
static V eb_read_line(void) { /* (read-line) -> some(the next line, its newline dropped), or none() at the end */
  fflush(stdout);
  eb_text t = {0, 0, 0};
  int c, any = 0;
  while ((c = getchar()) != EOF) {
    any = 1;
    if (c == '\n') break;
    char ch = (char)c;
    eb_text_put(&t, &ch, 1);
  }
  if (!any) return eb_option(EB_NIL, 0);
  V r = eb_string(t.s ? t.s : "", t.n);
  free(t.s);
  return eb_option(r, 1);
}
static V eb_read_stdin(void) { /* (read-stdin) -> the rest of stdin */
  fflush(stdout);
  eb_text t = {0, 0, 0};
  char buf[4096];
  size_t k;
  while ((k = fread(buf, 1, sizeof buf, stdin)) > 0) eb_text_put(&t, buf, (long)k);
  V r = eb_string(t.s ? t.s : "", t.n);
  free(t.s);
  return r;
}
static V eb_write_file(V path, V text) { /* (write-file path text): text is path's bytes */
  if (!eb_kind_is(path, K_STR) || !eb_kind_is(text, K_STR)) eb_trap("write-file: expected a path and a string");
  FILE *f = fopen(EB_STR_BYTES(path), "wb");
  int ok = f && fwrite(EB_STR_BYTES(text), 1, (size_t)EB_STR_LEN(text), f) == (size_t)EB_STR_LEN(text);
  if (f && fclose(f) != 0) ok = 0;
  if (!ok) {
    char m[1200];
    snprintf(m, sizeof m, "write-file: can't write %s", EB_STR_BYTES(path));
    eb_trap(m);
  }
  return EB_NIL;
}
static int eb_name_cmp(const void *a, const void *b) { return strcmp(*(char *const *)a, *(char *const *)b); }
static V eb_list_dir(V path) { /* (list-dir path) -> the names in the directory, sorted, but . and .. */
  if (!eb_kind_is(path, K_STR)) eb_trap("list-dir: expected a path");
  DIR *d = opendir(EB_STR_BYTES(path));
  if (!d) {
    char m[1200];
    snprintf(m, sizeof m, "list-dir: can't read the directory %s", EB_STR_BYTES(path));
    eb_trap(m);
  }
  char **names = NULL;
  long n = 0, cap = 0;
  for (struct dirent *e; (e = readdir(d));) {
    if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
    if (n == cap) names = realloc(names, (size_t)(cap = cap ? 2 * cap : 16) * sizeof *names);
    names[n++] = strdup(e->d_name);
  }
  closedir(d);
  if (n) qsort(names, (size_t)n, sizeof *names, eb_name_cmp);
  V r = EB_NIL;
  for (long i = n - 1; i >= 0; i--) r = eb_cons(eb_string(names[i], (long)strlen(names[i])), r), free(names[i]);
  free(names);
  return r;
}
static V eb_env_var(V name) { /* (env-var name) -> some(its value), or none() */
  if (!eb_kind_is(name, K_STR)) eb_trap("env-var: expected a name");
  const char *v = getenv(EB_STR_BYTES(name));
  return v ? eb_option(eb_string(v, (long)strlen(v)), 1) : eb_option(EB_NIL, 0);
}
/* (run-process (program arg ...) input) -> (status . output): the program
   run (found on PATH) with input as its stdin, what it wrote to stdout, and
   its exit status (128 + the signal that ended it; 127: it didn't start).
   Its stderr is the program's. */
static char *eb_process_line(V cmd, V input, char **inp) { /* the shell's line, and the file its input is in */
  if (!eb_is_pair(cmd) || !eb_kind_is(input, K_STR))
    eb_trap("run-process: expected a program and its arguments, as a list of strings, and its input");
  const char *tmp = getenv("TMPDIR");
  char *in = *inp = malloc(600);
  if (!in) eb_trap("out of memory");
  snprintf(in, 600, "%s/eb-run-%ld-%ld-%ld.in", tmp && *tmp ? tmp : "/tmp", (long)getuid(), (long)getpid(),
           eb_temps++);
  FILE *f = fopen(in, "wb");
  if (!f || fwrite(EB_STR_BYTES(input), 1, (size_t)EB_STR_LEN(input), f) != (size_t)EB_STR_LEN(input) || fclose(f) != 0)
    eb_trap("run-process: can't write its input");
  eb_text c = {0, 0, 0};
  for (V p = cmd; p != EB_NIL; p = eb_cdr(p)) {
    if (!eb_kind_is(eb_car(p), K_STR)) remove(in), eb_trap("run-process: an argument must be a string");
    if (p != cmd) eb_text_puts(&c, " ");
    eb_text_quote(&c, EB_STR_BYTES(eb_car(p)));
  }
  eb_text_puts(&c, " < "), eb_text_quote(&c, in), eb_text_put(&c, "", 1);
  return c.s;
}
static V eb_process_start(V cmd, V input); /* a task's (140) */
static V eb_run_process(V cmd, V input) {
  V started = eb_process_start(cmd, input);
  if (started) return started;
  char *in, *line = eb_process_line(cmd, input, &in);
  eb_text o = {0, 0, 0};
  fflush(stdout), fflush(stderr);
  FILE *pf = popen(line, "r");
  free(line);
  if (!pf) remove(in), free(in), eb_trap("run-process: can't run the program");
  char buf[4096];
  size_t k;
  while ((k = fread(buf, 1, sizeof buf, pf)) > 0) eb_text_put(&o, buf, (long)k);
  int rc = pclose(pf);
  remove(in), free(in);
  long status = WIFEXITED(rc) ? WEXITSTATUS(rc) : WIFSIGNALED(rc) ? 128 + WTERMSIG(rc) : 127;
  V r = eb_string(o.s ? o.s : "", o.n);
  free(o.s);
  return eb_cons(EB_FIX(status), r);
}

/* ------------------------------------------------------------- hosted units */
/* hosted-load, natively (62): a unit built as a shared library, loaded with
   dlopen, with a heap of its own. What it returns is copied onto this heap
   through its eb_host_* functions, as prims.py's Hosted does with ctypes; a
   function in it comes back as (hosted-fn unit v), which native.eb makes a
   primitive. What one call made is dropped once its result is read back,
   unless the result holds a function. */
typedef struct {
  long (*tag)(V);
  long (*int_)(V);
  V (*mkint)(long);
  double (*flt)(V);
  V (*mkflt)(double);
  V (*cons)(V, V);
  V (*car)(V);
  V (*cdr)(V);
  V (*intern)(const char *);
  const char *(*sym_name)(V);
  V (*string)(const char *, long);
  long (*str_len)(V);
  const char *(*str_bytes)(V);
  V (*vector)(long, const V *);
  long (*vec_len)(V);
  V (*vec_ref)(V, long);
  V (*record)(long, const V *);
  V (*empty_map)(void);
  V (*map_set)(V, V, V);
  long (*map_size)(V);
  void (*map_fill)(V, V *);
  V *(*top)(void);
  void (*reset)(V *);
  void (*stats)(long *);
  const char *(*run)(V *);
  const char *(*call)(V, long, const V *, V *);
  void *handle;
} eb_unit_lib;
static eb_unit_lib *eb_units;
static long eb_nunits, eb_capunits;
static void eb_hosted_fail(const char *msg) {
  char m[1024];
  snprintf(m, sizeof m, "hosted: %s", msg);
  eb_trap(m);
}
static eb_unit_lib *eb_unit_of(V u) {
  long i = EB_ISFIX(u) ? EB_UNFIX(u) : -1;
  if (i < 0 || i >= eb_nunits) eb_trap("hosted: not a loaded unit");
  return &eb_units[i];
}
static V eb_from_unit(eb_unit_lib *L, long u, V v, int *made) {
  long tag = L->tag(v);
  switch (tag) {
  case 0: return EB_NIL;
  case 1: return v == EB_TRUE ? EB_TRUE : EB_FALSE;
  case 2: return eb_int(L->int_(v));
  case 3: return eb_intern(L->sym_name(v));
  case 3 + K_FLT: return eb_flt(L->flt(v));
  case 4: {
    long n = 0;
    for (V p = v; L->tag(p) == 4; p = L->cdr(p)) n++;
    V *xs = malloc((size_t)(n ? n : 1) * sizeof(V)), p = v;
    if (!xs) eb_trap("out of memory");
    for (long i = 0; i < n; i++, p = L->cdr(p)) xs[i] = eb_from_unit(L, u, L->car(p), made);
    V r = eb_from_unit(L, u, p, made);
    for (long i = n - 1; i >= 0; i--) r = eb_cons(xs[i], r);
    free(xs);
    return r;
  }
  case 6: return eb_string(L->str_bytes(v), L->str_len(v));
  case 7: {
    *made = 1;
    V f[3] = {eb_intern("hosted-fn"), EB_FIX(u), eb_int((long)v)};
    return eb_make_record(3, f);
  }
  case 8: case 9: {
    long n = L->vec_len(v);
    V *xs = malloc((size_t)(n ? n : 1) * sizeof(V));
    if (!xs) eb_trap("out of memory");
    for (long i = 0; i < n; i++) xs[i] = eb_from_unit(L, u, L->vec_ref(v, i), made);
    V r = tag == 8 ? eb_vector(n, xs) : eb_make_record(n, xs);
    free(xs);
    return r;
  }
  case 10: eb_trap("hosted: a builder can't leave hosted code: freeze! it");
  case 11: {
    long n = L->map_size(v);
    V *kv = malloc((size_t)(2 * n + 1) * sizeof(V));
    if (!kv) eb_trap("out of memory");
    L->map_fill(v, kv);
    eb_ents es = {0, 0, 0};
    for (long i = 0; i < n; i++) eb_ents_add(&es, eb_from_unit(L, u, kv[2 * i], made), eb_from_unit(L, u, kv[2 * i + 1], made));
    free(kv);
    return eb_map_of(&es);
  }
  default: {
    char m[64];
    snprintf(m, sizeof m, "hosted: a value of unknown kind %ld", tag);
    eb_trap(m);
    return EB_NIL;
  }
  }
}
static V eb_to_unit(eb_unit_lib *L, long u, V x) {
  if (x == EB_NIL || x == EB_TRUE || x == EB_FALSE) return x;
  if (eb_isint(x)) return L->mkint(eb_ival(x, "hosted"));
  if (eb_isflt(x)) return L->mkflt(eb_fval_of(x));
  if (EB_ISSYM(x)) return L->intern(eb_sym_name(x));
  if (eb_kind_is(x, K_STR)) return L->string(EB_STR_BYTES(x), EB_STR_LEN(x));
  if (eb_is_pair(x)) {
    long n = 0;
    V p = x;
    for (; eb_is_pair(p); p = eb_pcdr(p)) n++;
    V *xs = malloc((size_t)(n ? n : 1) * sizeof(V));
    if (!xs) eb_trap("out of memory");
    p = x;
    for (long i = 0; i < n; i++, p = eb_pcdr(p)) xs[i] = eb_to_unit(L, u, eb_pcar(p));
    V r = eb_to_unit(L, u, p);
    for (long i = n - 1; i >= 0; i--) r = L->cons(xs[i], r);
    free(xs);
    return r;
  }
  if (eb_kind_is(x, K_VEC) || eb_kind_is(x, K_REC)) {
    int rec = eb_kind_is(x, K_REC);
    long n = rec ? eb_rec_n(x) : EB_NSHOWN(EB_OBJ(x));
    if (eb_kind_is(x, K_REC) && EB_OBJ(x)[1] == eb_intern("hosted-fn")) {
      if (EB_OBJ(x)[2] != EB_FIX(u)) eb_trap("hosted: can't pass a function of another unit to hosted code");
      return (V)eb_ival(EB_OBJ(x)[3], "hosted");
    }
    V *xs = malloc((size_t)(n ? n : 1) * sizeof(V));
    if (!xs) eb_trap("out of memory");
    for (long i = 0; i < n; i++) xs[i] = eb_to_unit(L, u, rec ? eb_rec_at(x, i) : EB_OBJ(x)[1 + i]);
    V r = eb_kind_is(x, K_VEC) ? L->vector(n, xs) : L->record(n, xs);
    free(xs);
    return r;
  }
  if (eb_kind_is(x, K_MAP)) {
    V m = L->empty_map();
    for (V ks = eb_map_keys(x); ks != EB_NIL; ks = eb_pcdr(ks)) {
      V k = eb_pcar(ks);
      V kv[2] = {x, k};
      m = L->map_set(m, eb_to_unit(L, u, k), eb_to_unit(L, u, eb_map_get(2, kv)));
    }
    return m;
  }
  eb_trap("hosted: can't pass that to hosted code");
  return EB_NIL;
}
/* ------------------------------------------------------------- the calls under way (148b) */
/* An error that ends the program tells which calls were under way, though
   nothing keeps them while it runs. Where it is raised the stacks are read:
   the evaluator's frames have the forms they are at (form-note!), and a
   return address in a unit is a call compiled code made. On its way out
   patched code's calls note the position of each it passes. All have a stack
   address, by which they are put in order. A unit's C says "eb_pos = POSITION;" on the line before each
   call, and has line tables, so addr2line, which comes with cc, gives a
   return address's line and those of what is inlined there. The stack stops
   at patched code, which has no tables: eb_patched_call goes on from there. */
typedef struct eb_under {
  uintptr_t sp, pc; /* pc: in a unit; or 0 */
  char pos[160];
} eb_under;
static void eb_under_add(uintptr_t sp, uintptr_t pc, const char *pos) {
  if (EB_SH.nunder == EB_SH.capunder) {
    long cap = EB_SH.capunder ? 2 * EB_SH.capunder : 64;
    eb_under *g = realloc(EB_SH.under, (size_t)cap * sizeof *g);
    if (!g) return;
    EB_SH.under = g, EB_SH.capunder = cap;
  }
  eb_under *u = &EB_SH.under[EB_SH.nunder++];
  u->sp = sp, u->pc = pc;
  snprintf(u->pos, sizeof u->pos, "%s", pos);
}
#ifndef EB_SHARED_UNIT
#define EB_UNDER_MOST 512 /* frames read, calls noted: a deep recursion's innermost */
extern char __executable_start[], etext[];
/* (form-note! e): the evaluator is at the form e, noted in its frame: a word
   or two stored, read only when an error is raised */
static inline V eb_form_note(V e) {
  eb_frame *f = eb_fp;
  if (f->every == 1) return EB_NIL;
  if (!f->every) f->first = e, f->tail = 0;
  f->every = (long)e;
  return EB_NIL;
}
/* (form-tail!): what is evaluated next is the body of the function that form called */
static inline V eb_form_tail(void) {
  eb_frame *f = eb_fp;
  if (f->every > 1) f->tail = f->every > 2 ? (V)f->every : 0;
  return EB_NIL;
}
static int eb_units_loaded;
static V eb_under_forms[4]; /* the last added: a recursion's are the same */
static void eb_under_form(V e, uintptr_t sp) {
  if (!e || !eb_kind_is(e, K_REC) || EB_NSHOWN(EB_OBJ(e)) < 3 || !eb_kind_is(EB_OBJ(e)[3], K_STR)) return;
  for (int i = 0; i < 4; i++)
    if (eb_under_forms[i] == e) return;
  memmove(eb_under_forms + 1, eb_under_forms, 3 * sizeof(V));
  eb_under_forms[0] = e;
  if (EB_STR_LEN(EB_OBJ(e)[3]) > 3 && EB_SH.nunder < EB_UNDER_MOST) eb_under_add(sp, 0, EB_STR_BYTES(EB_OBJ(e)[3]));
}
typedef struct { uintptr_t past; long n; } eb_under_walk;
static _Unwind_Reason_Code eb_under_frame(struct _Unwind_Context *c, void *w0) {
  eb_under_walk *w = w0;
  uintptr_t pc = _Unwind_GetIP(c) - 1, sp = _Unwind_GetCFA(c);
  if (++w->n > EB_UNDER_MOST) return _URC_END_OF_STACK;
  if (sp > w->past && !(pc >= (uintptr_t)__executable_start && pc < (uintptr_t)etext)) eb_under_add(sp, pc, "");
  return _URC_NO_REASON;
}
static void eb_under_read(int fresh) { /* fresh: an error raised here; else on its way out of patched code */
  eb_under_walk w = {0, 0};
  if (!fresh)
    for (long i = 0; i < EB_SH.nunder; i++)
      if (EB_SH.under[i].pc && EB_SH.under[i].sp > w.past) w.past = EB_SH.under[i].sp;
  if (fresh) {
    memset(eb_under_forms, 0, sizeof eb_under_forms);
    for (eb_frame *f = eb_fp; f; f = f->up)
      if (f->every > 1) {
        if (f->every > 2) eb_under_form((V)f->every, (uintptr_t)f);
        eb_under_form(f->tail, (uintptr_t)f + 1);
        eb_under_form(f->first, (uintptr_t)f + 2);
      }
  }
  if (eb_units_loaded && EB_SH.nunder < EB_UNDER_MOST) _Unwind_Backtrace(eb_under_frame, &w);
}
static int eb_under_cmp(const void *a, const void *b) {
  const eb_under *x = a, *y = b;
  return x->sp < y->sp ? -1 : x->sp > y->sp;
}
/* the positions of the calls at offset at of the unit path, innermost first, consed onto acc's front in reverse */
static V eb_under_unit(const char *path, uintptr_t at, V acc) {
  char cmd[1200], line[600], src[700];
  if (strchr(path, '\'')) return acc;
  snprintf(src, sizeof src, "%s.c", path);
  FILE *f = fopen(src, "r");
  if (!f) return acc;
  eb_text t = {0, 0, 0};
  for (size_t n; (n = fread(line, 1, sizeof line, f)) > 0;) eb_text_put(&t, line, (long)n);
  fclose(f);
  snprintf(cmd, sizeof cmd, "addr2line -i -e '%s' 0x%lx 2>/dev/null", path, (unsigned long)at);
  FILE *p = popen(cmd, "r");
  while (p && fgets(line, sizeof line, p)) {
    char *c = strrchr(line, ':');
    long k = c ? atol(c + 1) : 0, i = 0;
    for (long l = 1; l < k && i < t.n; i++) l += t.s[i] == '\n';
    while (k > 0 && i > 0 && i <= t.n) { /* back from line k to the position stored last, within its function */
      long b = i;
      while (b > 0 && t.s[b - 1] != '\n') b--;
      long j = b;
      while (j < t.n && t.s[j] == ' ') j++;
      if (t.n - j > 10 && !memcmp(t.s + j, "eb_pos = \"", 10)) {
        long e = j + 10;
        while (e < t.n && t.s[e] != '"' && t.s[e] != '\n') e++;
        acc = eb_cons(eb_string(t.s + j + 10, e - j - 10), acc);
        break;
      }
      if (j == b && b < t.n && (t.s[b] == '}' || !memcmp(t.s + b, "static", 6))) break;
      i = b - 1;
    }
  }
  if (p) pclose(p);
  free(t.s);
  return acc;
}
static V eb_under_list(void) { /* the outermost first */
  V acc = EB_NIL;
  if (EB_SH.nunder) qsort(EB_SH.under, (size_t)EB_SH.nunder, sizeof *EB_SH.under, eb_under_cmp);
  long n = EB_SH.nunder;
  EB_SH.nunder = 0;
  for (long i = 0, units = 0; i < n; i++) {
    eb_under *u = &EB_SH.under[i];
    if (!u->pc) {
      acc = eb_cons(eb_string(u->pos, (long)strlen(u->pos)), acc);
      continue;
    }
    if (++units > 24) continue; /* a program run for each */
    char line[1000], path[600] = "";
    unsigned long a, b, at = 0;
    FILE *m = fopen("/proc/self/maps", "r");
    while (m && fgets(line, sizeof line, m)) {
      char *s = strchr(line, '/');
      if (!s || sscanf(line, "%lx-%lx", &a, &b) != 2) continue;
      s[strcspn(s, "\n")] = 0;
      if (strcmp(s, path)) snprintf(path, sizeof path, "%s", s), at = a; /* its first part: where it begins */
      if (u->pc >= a && u->pc < b) {
        size_t k = strlen(path);
        if (strstr(path, "/eb-c-") && k > 3 && !strcmp(path + k - 3, ".so")) acc = eb_under_unit(path, u->pc - at, acc);
        break;
      }
    }
    if (m) fclose(m);
  }
  return acc;
}
/* (call-note x): x a string, the position of a call an error passes on its
   way out; 1 or -1, a try of the program's begun or ended (0, the program: from now on they are noted); #f, -> the
   positions noted, the outermost call's first, and none are kept */
static V eb_call_note(V x) {
  if (EB_ISFIX(x)) return EB_SH.trapped = eb_under_read, EB_SH.tries += EB_UNFIX(x), EB_NIL;
  if (x == EB_FALSE) return eb_under_list();
  if (eb_kind_is(x, K_STR) && !EB_SH.tries && EB_SH.nunder < EB_UNDER_MOST) eb_under_add((uintptr_t)__builtin_frame_address(0), 0, EB_STR_BYTES(x));
  return EB_NIL;
}
#endif
/* (c-hosted-run path) -> (unit made? . value): load the unit, run it */
static V eb_c_hosted_run(V path) {
  if (!eb_kind_is(path, K_STR)) eb_trap("c-hosted-run: expected a shared library's path");
  void *h = dlopen(EB_STR_BYTES(path), RTLD_NOW | RTLD_LOCAL);
  if (!h) eb_hosted_fail(dlerror());
  void *shared = dlsym(h, "eb_shared_run");
  if (shared) { /* a unit on this program's heap (68): its value as it is */
#ifndef EB_SHARED_UNIT
    EB_SH.trapped = eb_under_read, eb_units_loaded = 1;
#endif
    V v = ((V(*)(eb_shared *))shared)(&EB_SH);
    return eb_cons(EB_FALSE, eb_cons(eb_intern("shared"), v));
  }
  long u = -1;
  for (long i = 0; i < eb_nunits; i++)
    if (eb_units[i].handle == h) u = i;
  if (u < 0) {
    if (eb_nunits == eb_capunits) {
      eb_capunits = eb_capunits ? 2 * eb_capunits : 8;
      eb_units = realloc(eb_units, (size_t)eb_capunits * sizeof *eb_units);
      if (!eb_units) eb_trap("out of memory");
    }
    eb_unit_lib *L = &eb_units[eb_nunits];
    L->handle = h;
#define EB_SYM(f, name) if (!(*(void **)&L->f = dlsym(h, name))) eb_hosted_fail("a unit without " name)
    EB_SYM(tag, "eb_tag"); EB_SYM(int_, "eb_host_int"); EB_SYM(mkint, "eb_host_mkint");
    EB_SYM(flt, "eb_host_flt"); EB_SYM(mkflt, "eb_host_mkflt");
    EB_SYM(cons, "eb_host_cons"); EB_SYM(car, "eb_host_car"); EB_SYM(cdr, "eb_host_cdr");
    EB_SYM(intern, "eb_host_intern"); EB_SYM(sym_name, "eb_host_sym_name"); EB_SYM(string, "eb_host_string");
    EB_SYM(str_len, "eb_host_str_len"); EB_SYM(str_bytes, "eb_host_str_bytes"); EB_SYM(vector, "eb_host_vector");
    EB_SYM(vec_len, "eb_host_vec_len"); EB_SYM(vec_ref, "eb_host_vec_ref"); EB_SYM(record, "eb_host_record");
    EB_SYM(empty_map, "eb_host_empty_map"); EB_SYM(map_set, "eb_host_map_set"); EB_SYM(map_size, "eb_host_map_size");
    EB_SYM(map_fill, "eb_host_map_fill"); EB_SYM(top, "eb_host_top"); EB_SYM(reset, "eb_host_reset");
    EB_SYM(stats, "eb_host_stats"); EB_SYM(run, "eb_host_run"); EB_SYM(call, "eb_host_call");
#undef EB_SYM
    u = eb_nunits++;
  }
  eb_unit_lib *L = &eb_units[u];
  V out = 0;
  fflush(stdout);
  const char *what = L->run(&out);
  if (what) eb_hosted_fail(what);
  int made = 0;
  V r = eb_from_unit(L, u, out, &made);
  return eb_cons(EB_FIX(u), eb_cons(EB_BOOL(made), r));
}
/* (c-hosted-call unit v args) -> (made? . value): hosted function v of unit, called */
static V eb_c_hosted_call(V unit, V fv, V args) {
  eb_unit_lib *L = eb_unit_of(unit);
  long u = EB_UNFIX(unit), n = 0;
  V *mark = L->top();
  for (V p = args; p != EB_NIL; p = eb_cdr(p)) n++;
  V *xs = malloc((size_t)(n ? n : 1) * sizeof(V)), p = args;
  if (!xs) eb_trap("out of memory");
  for (long i = 0; i < n; i++, p = eb_pcdr(p)) xs[i] = eb_to_unit(L, u, eb_pcar(p));
  V out = 0;
  fflush(stdout);
  const char *what = L->call((V)eb_ival(fv, "hosted"), n, xs, &out);
  free(xs);
  if (what) {
    char m[1024];
    snprintf(m, sizeof m, "%s", what);
    L->reset(mark);
    eb_hosted_fail(m);
  }
  int made = 0;
  V r = eb_from_unit(L, u, out, &made);
  if (!made) L->reset(mark);
  return eb_cons(EB_BOOL(made), r);
}
/* (c-write path text) -> path: text written to path, whole or not at all
   (another process may be compiling the last one), its directories made as
   needed: what c-emit writes (64) */
static V eb_c_write(V path, V text) {
  if (!eb_kind_is(path, K_STR) || !eb_kind_is(text, K_STR)) eb_trap("c-write: expected a path and a string");
  char dir[1024], tmp[1100];
  snprintf(dir, sizeof dir, "%s", EB_STR_BYTES(path));
  for (char *p = dir + 1; *p; p++)
    if (*p == '/') *p = 0, mkdir(dir, 0777), *p = '/';
  snprintf(tmp, sizeof tmp, "%s.%ld.tmp", EB_STR_BYTES(path), (long)getpid());
  FILE *f = fopen(tmp, "wb");
  if (!f || fwrite(EB_STR_BYTES(text), 1, (size_t)EB_STR_LEN(text), f) != (size_t)EB_STR_LEN(text)) {
    char m[1200];
    snprintf(m, sizeof m, "c-write: can't write %s", EB_STR_BYTES(path));
    eb_trap(m);
  }
  fclose(f);
  if (rename(tmp, EB_STR_BYTES(path)) != 0) eb_trap("c-write: can't rename into place");
  return path;
}
/* (c-call path name args) -> an integer: name, a glue function of the
   shared library at path, int64_t name(const int64_t *a), called on args
   (64): an integer is one word, a boolean 0 or 1, a string two, its bytes'
   address and its length. The glue (native.eb's c-load) calls the C.
   (c-call path name #(arg ...)) calls a kernel's glue: -> its value. */
static struct { char *path; void *h; } *eb_c_libs;
static long eb_n_c_libs;
/* A kernel's glue (64, cgen.eb's kernel-glue) converts values to its C
   types and back through this table: const char *glue(const eb_kh *h,
   const V *xs, V *out) returns what failed, or 0 and the result in *out.
   Allocating never collects, so what the glue holds stays where it is. */
typedef const char *(*eb_chunk)(void *, int64_t, int64_t);
typedef struct {
  long (*kind)(V);                          /* 1 bool, 2 integer, 6 string, 8 vector, 9 record, 13 float, 0 else */
  int64_t (*ival)(V);
  V (*mkint)(int64_t);
  V (*boolean)(int);
  const char *(*sbytes)(V);
  int64_t (*slen)(V);
  V (*string)(const char *, int64_t);
  int64_t (*vlen)(V);
  V (*vref)(V, int64_t);
  V (*vector)(int64_t, const V *);
  const char *(*rtag)(V);
  int64_t (*rlen)(V);
  V (*rfield)(V, int64_t);
  V (*record)(const char *, int64_t, const V *);
  V (*cons)(V, V);
  const char *(*show)(V);
  V (*nil)(void);
  double (*fval)(V);                        /* a float's (81) */
  V (*mkflt)(double);
  V (*sym)(const char *);                   /* 132: a symbol, a record given its tag as one, a map of n keys and values */
  V (*tagged)(V, int64_t, const V *);
  V (*map)(int64_t, const V *);
  V (*list)(int64_t, const V *);            /* a list, packed (126) */
  const char *(*par)(eb_chunk, void *, int64_t, int64_t);   /* 138: chunk over 0 .. n, grain at a time, by threads */
} eb_kh;
static long eb_kh_kind(V v) {
  if (v == EB_TRUE || v == EB_FALSE) return 1;
  if (eb_isint(v)) return 2;
  if (eb_kind_is(v, K_STR)) return 6;
  if (eb_kind_is(v, K_VEC) || (eb_kind_is(v, K_BLD) && EB_OBJ(v)[1] && ((eb_bld *)EB_OBJ(v)[1])->kind == B_VEC)) return 8;
  if (eb_kind_is(v, K_REC)) return 9;
  if (eb_isflt(v)) return 13;
  return 0;
}
static int64_t eb_kh_ival(V v) { return eb_ival(v, "kernel"); }
static V eb_kh_mkint(int64_t n) { return eb_int(n); }
static V eb_kh_boolean(int b) { return EB_BOOL(b); }
/* EB_FOREIGN_CHECK=1 (129): C is handed a string's bytes as a copy in pages
   of its own, unmapped when the call returns, so C that keeps the pointer
   past the call faults when it uses it, at once, instead of reading what a
   collection moved there. */
static void **eb_fc_maps;
static long eb_fc_n, eb_fc_cap, eb_fc_on = -1;
static int eb_foreign_check(void) {
  if (eb_fc_on < 0) eb_fc_on = getenv("EB_FOREIGN_CHECK") != 0;
  return (int)eb_fc_on;
}
static const char *eb_fc_copy(V v) {
  long n = EB_STR_LEN(v), size = (n + 1 + 4095) & ~4095L;
  char *p = mmap(0, (size_t)size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (p == MAP_FAILED) eb_trap("out of memory");
  memcpy(p, EB_STR_BYTES(v), (size_t)n + 1);
  if (eb_fc_n + 2 > eb_fc_cap) {
    eb_fc_cap = eb_fc_cap ? 2 * eb_fc_cap : 16;
    if (!(eb_fc_maps = realloc(eb_fc_maps, (size_t)eb_fc_cap * sizeof *eb_fc_maps))) eb_trap("out of memory");
  }
  eb_fc_maps[eb_fc_n++] = p, eb_fc_maps[eb_fc_n++] = (void *)size;
  return p;
}
static void eb_fc_release(long from) { /* the copies made since from: unmapped */
  while (eb_fc_n > from) eb_fc_n -= 2, munmap(eb_fc_maps[eb_fc_n], (size_t)eb_fc_maps[eb_fc_n + 1]);
}
static const char *eb_kh_sbytes(V v) { return eb_foreign_check() ? eb_fc_copy(v) : EB_STR_BYTES(v); }
static int64_t eb_kh_slen(V v) { return EB_STR_LEN(v); }
static V eb_kh_string(const char *s, int64_t n) { return eb_string(s, n); }
static int64_t eb_kh_vlen(V v) { long n; eb_vec_view(v, &n, "kernel"); return n; }
static V eb_kh_vref(V v, int64_t i) { long n; return eb_vec_view(v, &n, "kernel")[i]; }
static V eb_kh_vector(int64_t n, const V *xs) { return eb_vector(n, xs); }
static const char *eb_kh_rtag(V v) { return eb_sym_name(eb_rec_tag(v)); }
static int64_t eb_kh_rlen(V v) { return eb_rec_n(v) - 1; }
static V eb_kh_rfield(V v, int64_t i) { return eb_rec_at(v, 1 + i); }
static V eb_kh_record(const char *tag, int64_t n, const V *fs) {
  V *xs = malloc((size_t)(n + 1) * sizeof(V));
  if (!xs) eb_trap("out of memory");
  xs[0] = eb_intern(tag);
  memcpy(xs + 1, fs, (size_t)n * sizeof(V));
  V r = eb_make_record(n + 1, xs);
  free(xs);
  return r;
}
static V eb_kh_cons(V a, V d) { return eb_cons(a, d); }
static const char *eb_kh_show(V v) {
  static char m[512];
  FILE *o = fmemopen(m, sizeof m - 1, "w");
  if (!o) return "?";
  eb_show(o, v, 0);
  fclose(o);
  return m;
}
static V eb_kh_nil(void) { return EB_NIL; }
static double eb_kh_fval(V v) { return eb_fval(v, "kernel"); }
static V eb_kh_mkflt(double x) { return eb_flt(x); }
static V eb_kh_sym(const char *s) { return eb_intern(s); }
static V eb_kh_tagged(V tag, int64_t n, const V *fs) {
  V *p = eb_alloc(K_REC, 0, n + 1);
  p[1] = tag;
  for (int64_t i = 0; i < n; i++) p[2 + i] = fs[i];
  return (V)p;
}
static V eb_kh_list(int64_t n, const V *xs) { return eb_list_of(n, xs); }
static V eb_kh_map(int64_t n, const V *kvs) {
  V m = eb_transient(eb_empty_map());
  for (int64_t i = 0; i < n; i++) eb_map_set_x(m, kvs[2 * i], kvs[2 * i + 1]);
  return eb_freeze(m);
}
/* (138, 138a) A parallel loop's threads: chunk(ctx, lo, hi) for runs of the
   iterations 0 .. n, by as many threads as there are processors (or
   EB_THREADS), this one among them, each taking the next run when it is
   done with one. A thread's first run is of grain iterations, and each
   other of as many as would have taken it EB_RUN_NS at its last one's
   speed (138b), so where iterations cost more, or the processor is slower,
   runs are shorter; but of no more than the threads' even share of half of
   what is left, so none is long at the end. A chunk answers its trap, or 0. The trap told
   is the first run's that has one, as the loop in order would tell: runs
   are taken in order, so each run before it was taken, and is finished.
   A chunk touches nothing of this file's.
   The other threads are kept from one loop to the next: one that has
   nothing to do looks for a loop for about 100 microseconds, then sleeps
   until there is one. A loop doesn't wait for those still waking: it is
   over when its runs are done and the threads that joined it have left. A
   fork's child has none of them (eb_pool.pid is another's), and makes its
   own.
     A loop in a chunk of another is open to them as well (138c): the open
   loops are a list, oldest first, and a thread joins the first that has
   iterations left, so what it takes is the most work there is. One waiting
   for threads to leave its loop runs iterations of loops they opened inside
   it, and of no others, which could keep it longer than it has to wait. */
typedef struct eb_par {
  eb_chunk chunk;
  void *ctx;
  int64_t n, grain, threads, next, bad;
  const char *what;
  struct eb_par *up, *before, *after; /* the loop whose chunk this one is in, and its neighbours among those open */
  long in;                            /* the threads in it, but its own */
  int lock;
} eb_par;
static struct {
  pthread_mutex_t lock; /* sleeping's */
  pthread_cond_t wake;
  int list;             /* first, last and a loop's neighbours': held for a few instructions */
  eb_par *first, *last;
  uint64_t opened;      /* the loops so far */
  long threads, idle, sleeping, pid;
} eb_pool = {.lock = PTHREAD_MUTEX_INITIALIZER, .wake = PTHREAD_COND_INITIALIZER};
static _Thread_local eb_par *eb_par_in; /* the loop whose chunk this thread is running */
static inline void eb_pause(void) {
#if defined(__x86_64__)
  __builtin_ia32_pause();
#endif
}
static void eb_hold(int *lock) {
  for (long k = 1; __atomic_exchange_n(lock, 1, __ATOMIC_ACQUIRE);)
    for (; __atomic_load_n(lock, __ATOMIC_RELAXED); k++)
      if (k % 1024) eb_pause(); else sched_yield();
}
static void eb_release(int *lock) { __atomic_store_n(lock, 0, __ATOMIC_RELEASE); }
static long eb_pool_ns(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000000L + t.tv_nsec;
}
#define EB_RUN_NS 25000
static void eb_par_work(eb_par *p) {
  int64_t size = p->grain;
  eb_par *was = eb_par_in;
  long from = eb_pool_ns();
  eb_par_in = p;
  for (;;) {
    int64_t left = p->n - __atomic_load_n(&p->next, __ATOMIC_RELAXED), share = left / (2 * p->threads), least = size < p->grain ? size : p->grain;
    if (left <= 0) break;
    int64_t take = size < share ? size : share;
    if (take < least) take = least;
    int64_t lo = __atomic_fetch_add(&p->next, take, __ATOMIC_RELAXED); /* others may have taken some since: then the share was a little large */
    if (lo >= p->n || lo > __atomic_load_n(&p->bad, __ATOMIC_RELAXED)) break;
    if (take > p->n - lo) take = p->n - lo;
    const char *what = p->chunk(p->ctx, lo, lo + take);
    if (what) {
      eb_hold(&p->lock);
      if (lo < p->bad) __atomic_store_n(&p->bad, lo, __ATOMIC_RELAXED), p->what = what;
      eb_release(&p->lock);
    }
    long now = eb_pool_ns(), took = now - from;
    double fits = (double)take * EB_RUN_NS / (took > 0 ? took : 1), most = 4.0 * take;
    size = fits < 1 ? 1 : (int64_t)(fits < most ? fits : most), from = now;
  }
  eb_par_in = was;
}
/* a loop with iterations left, the first opened, joined; or 0. within: only
   one inside that loop */
static eb_par *eb_pool_join(const eb_par *within) {
  eb_hold(&eb_pool.list);
  eb_par *p = eb_pool.first;
  for (; p; p = p->after) {
    if (__atomic_load_n(&p->next, __ATOMIC_RELAXED) >= p->n || __atomic_load_n(&p->in, __ATOMIC_RELAXED) >= p->threads - 1) continue;
    const eb_par *up = p->up;
    while (within && up && up != within) up = up->up;
    if (within && !up) continue;
    __atomic_fetch_add(&p->in, 1, __ATOMIC_RELAXED);
    break;
  }
  eb_release(&eb_pool.list);
  return p;
}
static void eb_pool_help(eb_par *p) {
  eb_par_work(p);
  __atomic_fetch_sub(&p->in, 1, __ATOMIC_RELEASE); /* p may be gone from here on */
}
static void *eb_pool_thread(void *arg) {
  (void)arg;
  for (;;) {
    eb_par *p;
    uint64_t seen = __atomic_load_n(&eb_pool.opened, __ATOMIC_ACQUIRE);
    long since = eb_pool_ns();
    for (long k = 1; !(p = eb_pool_join(0)); seen = __atomic_load_n(&eb_pool.opened, __ATOMIC_ACQUIRE)) {
      while (__atomic_load_n(&eb_pool.opened, __ATOMIC_ACQUIRE) == seen && (k++ % 64 || eb_pool_ns() - since < 100000)) eb_pause();
      if (__atomic_load_n(&eb_pool.opened, __ATOMIC_ACQUIRE) != seen) continue;
      pthread_mutex_lock(&eb_pool.lock);
      __atomic_fetch_add(&eb_pool.sleeping, 1, __ATOMIC_SEQ_CST);
      while (!(p = eb_pool_join(0))) pthread_cond_wait(&eb_pool.wake, &eb_pool.lock);
      __atomic_fetch_sub(&eb_pool.sleeping, 1, __ATOMIC_RELAXED);
      pthread_mutex_unlock(&eb_pool.lock);
      break;
    }
    __atomic_fetch_sub(&eb_pool.idle, 1, __ATOMIC_RELAXED);
    eb_pool_help(p);
    __atomic_fetch_add(&eb_pool.idle, 1, __ATOMIC_RELAXED);
  }
  return 0;
}
static const char *eb_kh_par(eb_chunk chunk, void *ctx, int64_t n, int64_t grain) {
  if (n < 1) return 0;
  static long processors;
  if (!processors) processors = sysconf(_SC_NPROCESSORS_ONLN);
  const char *e = getenv("EB_THREADS");
  long most = e && *e ? atol(e) : processors;
  if (most > 256) most = 256;
  long want = most > (n - 1) / grain + 1 ? (long)((n - 1) / grain + 1) : most;
  if (!eb_par_in && eb_pool.pid != (long)getpid()) { /* the first loop, or a fork's child */
    pthread_mutex_init(&eb_pool.lock, 0), pthread_cond_init(&eb_pool.wake, 0);
    eb_pool.first = eb_pool.last = 0, eb_pool.list = 0;
    eb_pool.threads = eb_pool.idle = eb_pool.sleeping = 0;
    eb_pool.pid = (long)getpid();
  }
  if (want < 2) return chunk(ctx, 0, n);
  eb_par p = {.chunk = chunk, .ctx = ctx, .n = n, .grain = grain, .threads = want, .bad = INT64_MAX, .up = eb_par_in};
  eb_hold(&eb_pool.list);
  while (eb_pool.threads < most - 1 && __atomic_load_n(&eb_pool.idle, __ATOMIC_RELAXED) < want - 1) { /* fewer than wanted: slower, no more */
    pthread_t t;
    if (pthread_create(&t, 0, eb_pool_thread, 0)) break;
    pthread_detach(t), eb_pool.threads++;
    __atomic_fetch_add(&eb_pool.idle, 1, __ATOMIC_RELAXED);
  }
  p.before = eb_pool.last;
  if (p.before) p.before->after = &p; else eb_pool.first = &p;
  eb_pool.last = &p;
  __atomic_fetch_add(&eb_pool.opened, 1, __ATOMIC_RELEASE);
  eb_release(&eb_pool.list);
  __atomic_thread_fence(__ATOMIC_SEQ_CST); /* one about to sleep sees the loop, or is seen here */
  if (__atomic_load_n(&eb_pool.sleeping, __ATOMIC_SEQ_CST)) {
    pthread_mutex_lock(&eb_pool.lock);
    if (want > 8) pthread_cond_broadcast(&eb_pool.wake);
    else for (long i = 1; i < want; i++) pthread_cond_signal(&eb_pool.wake);
    pthread_mutex_unlock(&eb_pool.lock);
  }
  eb_par_work(&p);
  eb_hold(&eb_pool.list);
  if (p.before) p.before->after = p.after; else eb_pool.first = p.after;
  if (p.after) p.after->before = p.before; else eb_pool.last = p.before;
  eb_release(&eb_pool.list);
  uint64_t seen = 0; /* those still in it may have opened loops, whose iterations are what this one waits for */
  for (long k = 1; __atomic_load_n(&p.in, __ATOMIC_ACQUIRE); k++) {
    uint64_t now = __atomic_load_n(&eb_pool.opened, __ATOMIC_ACQUIRE);
    eb_par *q = now != seen ? eb_pool_join(&p) : 0;
    if (q) eb_pool_help(q);
    else if (seen = now, k % 1024) eb_pause();
    else sched_yield();
  }
  return p.what;
}
static const eb_kh eb_kh_table = {
  eb_kh_kind, eb_kh_ival, eb_kh_mkint, eb_kh_boolean, eb_kh_sbytes, eb_kh_slen, eb_kh_string,
  eb_kh_vlen, eb_kh_vref, eb_kh_vector, eb_kh_rtag, eb_kh_rlen, eb_kh_rfield, eb_kh_record,
  eb_kh_cons, eb_kh_show, eb_kh_nil, eb_kh_fval, eb_kh_mkflt, eb_kh_sym, eb_kh_tagged, eb_kh_map, eb_kh_list, eb_kh_par};
static V eb_c_call(V path, V name, V args) {
  if (!eb_kind_is(path, K_STR) || !eb_kind_is(name, K_STR)) eb_trap("c-call: expected a library's path and a function's name");
  void *h = 0;
  for (long i = 0; i < eb_n_c_libs; i++)
    if (strcmp(eb_c_libs[i].path, EB_STR_BYTES(path)) == 0) h = eb_c_libs[i].h;
  if (!h) {
    if (!(h = dlopen(EB_STR_BYTES(path), RTLD_NOW | RTLD_LOCAL))) eb_trap(dlerror());
    eb_c_libs = realloc(eb_c_libs, (size_t)(eb_n_c_libs + 1) * sizeof *eb_c_libs);
    if (!eb_c_libs) eb_trap("out of memory");
    eb_c_libs[eb_n_c_libs].path = strdup(EB_STR_BYTES(path));
    eb_c_libs[eb_n_c_libs++].h = h;
  }
  void *sym = dlsym(h, EB_STR_BYTES(name));
  if (!sym) eb_trap(dlerror());
  if (eb_kind_is(args, K_VEC)) { /* a kernel's glue: its arguments as values */
    V *from = eb_top;
    const char *(*g)(const eb_kh *, const V *, V *);
    *(void **)&g = sym;
    V out = EB_NIL;
    fflush(stdout);
    long fc = eb_fc_n;
    const char *what = g(&eb_kh_table, EB_OBJ(args) + 1, &out);
    eb_fc_release(fc);
    fflush(0);
    if (what) eb_trap(what);
    if (EB_ISREF(out)) eb_fp->kept += eb_top - from; /* all it made is taken to be live (132a), as a callee's survivors are: a
      return copies a large result out only once as much again is allocated past it */
    return out;
  }
  int64_t (*f)(const int64_t *);
  *(void **)&f = sym;
  long n = 0;
  for (V p = args; p != EB_NIL; p = eb_cdr(p)) n += eb_kind_is(eb_car(p), K_STR) ? 2 : 1;
  int64_t *a = malloc((size_t)(n ? n : 1) * sizeof *a);
  if (!a) eb_trap("out of memory");
  long k = 0, fc = eb_fc_n;
  for (V p = args; p != EB_NIL; p = eb_cdr(p)) {
    V x = eb_car(p);
    if (x == EB_TRUE || x == EB_FALSE) a[k++] = x == EB_TRUE;
    else if (eb_kind_is(x, K_STR))
      a[k++] = (int64_t)(intptr_t)(eb_foreign_check() ? eb_fc_copy(x) : EB_STR_BYTES(x)), a[k++] = EB_STR_LEN(x);
    else a[k++] = eb_ival(x, "c-call");
  }
  fflush(stdout);
  int64_t r = f(a);
  eb_fc_release(fc);
  free(a);
  return eb_int(r);
}
/* (c-hosted-stats unit) -> (allocated collections copied peak builders), since the last ask.
   (c-hosted-stats #f), this program's heap (78): the counts so far, the most
   words in use since the last ask, the builders live, and the words in use
   now, from which the most counts again: a call's peak is its second ask's
   fourth less its first's sixth */
static V eb_c_hosted_stats(V unit) {
  long s[6], n = 5;
  if (unit == EB_FALSE) {
    long live = 0, now = eb_top - eb_base;
    for (long i = 0; i < eb_nblds; i++) live += eb_blds[i] != 0;
    s[0] = eb_allocated, s[1] = eb_collections, s[2] = eb_copied, s[3] = eb_peak > now ? eb_peak : now, s[4] = live;
    s[5] = eb_peak = now, n = 6;
  } else
    eb_unit_of(unit)->stats(s);
  V r = EB_NIL;
  for (long i = n - 1; i >= 0; i--) r = eb_cons(eb_int(s[i]), r);
  return r;
}

/* ------------------------------------------------------------- try */
/* (try thunk) -> (#t . its value), or (#f . the error's message) (57). A
   trap unwinds to here: the frames it skips leave their regions to the
   caller's, which collects them when it returns, so a builder written
   before the trap keeps what was written. */
#ifdef EB_SHARED_UNIT
#define EB_TRIES(k) (EB_SH.tries += (k)) /* the program's own try, compiled: what it catches isn't told (148b) */
#else
#define EB_TRIES(k) ((void)0) /* the evaluator's */
#endif
static V eb_try(V thunk) {
  jmp_buf jb, *saved = eb_trap_to;
  eb_frame *fp = eb_fp;
  const char *pos = eb_pos;
  eb_trap_to = &jb;
  EB_TRIES(1);
  if (setjmp(jb)) {
    EB_TRIES(-1);
    eb_trap_to = saved;
    eb_fp = fp;
    if (EB_SH.over) EB_SH.calm();
    /* compiled code's position (82), unless the message has one or is a
       StageError, which core-located leaves as it is too */
    if (eb_pos && !strstr(eb_trap_msg, "\n  ") && strncmp(eb_trap_msg, "StageError: ", 12)) {
      size_t m = strlen(eb_trap_msg);
      snprintf(eb_trap_msg + m, sizeof eb_trap_msg - m, "\n  %s", eb_pos);
    }
    eb_pos = pos;
    /* a message that names its class (59: "StageError: ...", 64:
       "OffshoreError: ...", 66: "NotImageable: ...") keeps it */
    long n = (long)strlen(eb_trap_msg),
         k = strncmp(eb_trap_msg, "StageError: ", 12) && strncmp(eb_trap_msg, "OffshoreError: ", 15) &&
                     strncmp(eb_trap_msg, "NotImageable: ", 14)
                 ? 11
                 : 0;
    V *p = eb_alloc(K_STR, 1 + (n + k + 8) / 8, 0);
    p[1] = (V)(n + k);
    memcpy((char *)(p + 2), "LangError: ", k);
    memcpy((char *)(p + 2) + k, eb_trap_msg, n + 1);
    return eb_cons(EB_FALSE, (V)p);
  }
  V r = EB_CALL0(thunk);
  EB_TRIES(-1);
  eb_trap_to = saved;
  eb_pos = pos;
  return eb_cons(EB_TRUE, r);
}

/* ------------------------------------------------------------- tasks (140) */
/* Tasks: many threads of control on one processor, each running until it
   waits, taken in the order they became ready, so a program's order is the
   same each time. They all run on one stack, not the program's, and in one
   range of the arena, above a gap: a task that waits has its part of both
   copied out, and put back at the same addresses when it goes on, so it
   costs what it uses and nothing in it needs to know. What is older than
   the tasks is theirs to read, as ever. What goes from one to another (a
   task's function, a message, a result) is copied out of the range into a
   block, and from there to the top of the receiver's.
     The gap is for what the evaluator keeps for itself: where a builder
   older than the tasks (a cache) was given something of the running one's,
   that is copied below the range when the task stops, and stays until all
   are done. State slots a call sets and puts back are each task's own.
     A task waits in the eb_task_park of some primitive. The scheduler,
   eb_task_run, is on the program's own stack. Tasks belong to groups (lib/
   tasks.ella's scopes): the first to fail stops the others, which means
   that where one waits, or waits next, an error is raised in it. */
#include <poll.h>
#include <signal.h>
#include <semaphore.h>
#include <ucontext.h>
#define EB_TASK_STACK ((size_t)1 << 33) /* address space only */
#define EB_TASK_GAP ((size_t)1 << 29)   /* words */
#define EB_TASK_POLL 64                 /* turns between looks at what is outside, when tasks are ready */
static const short eb_task_slots[] = {3, 4, 5, 7, 9, 12, 14, 15, 26, 27, 33, 40, 46, 47, 49, 52, 55, 57, 63, 65, 67, 68, 75};
#define EB_TASK_NSLOTS ((long)(sizeof eb_task_slots / sizeof *eb_task_slots))
typedef struct { V v, *w; long n; V *from; } eb_blob; /* v and the n words it reaches, whose addresses are as if at from */
typedef struct {
  jmp_buf *trap_to;
  eb_frame *fp;
  const char *pos;
  V key_inst, pend_f, pend_insts, slots[EB_TASK_NSLOTS];
} eb_task_state;
enum { ET_NEW, ET_READY, ET_SEND, ET_RECEIVE, ET_VALUE, ET_JOIN, ET_OUTSIDE, ET_POLLER, ET_DONE };
typedef struct eb_task {
  long id, group, state, on; /* on: the channel, task, group or process it waits for */
  int stop, ok;              /* stop: raise an error where it waits */
  int64_t due;               /* when, for a timer, or 0 */
  int fd;                    /* or what to read from, or -1 */
  int writes;                /* or to write to (140b) */
  int64_t cost;              /* what its last interruption took to copy it out */
  eb_blob msg;               /* its function, then what it waits to send or was sent, then its value or error */
  char *stack;
  size_t nstack;
  V *mem;
  long nmem, nblds, nlarge;
  eb_bld **blds;
  eb_large *larges;
  ucontext_t *ctx; /* on its stack */
  eb_task_state st;
  struct eb_task *next, *wait; /* in the ready queue; in the line of those waiting for one thing */
  struct eb_task *waiters, *mates; /* the line for its value; the next of its group */
  long place;                  /* among those that wait for something outside */
} eb_task;
typedef struct { long live, owner, stopped, failed; char *error; eb_task *first; } eb_group;
typedef struct { eb_task *senders, *senders_end, *receivers, *receivers_end; eb_blob *buf; long cap, n, at; int closed; } eb_chan;
typedef struct { pid_t pid; int fd; char *in; } eb_proc;
struct eb_tasks {
  char *stack;
  V *low, *lowend, *base; /* the part all share: its top and end; the tasks' range */
  long nblds, nlarge;     /* how many builders and large objects are the shared part's */
  eb_task *now, *ready, *ready_end, *poller, **task;
  eb_group *group;
  eb_chan *chan;
  eb_proc *proc;
  eb_task **out; /* those that wait for something outside */
  long outside, capout;
  long ntask, captask, ngroup, capgroup, nchan, capchan, nproc, capproc, turns, starting;
  ucontext_t main;
  /* the watcher (140b), a thread that sets EB_SH.due */
  pthread_t watcher;
  volatile long turn, quiet; /* turns begun; is there nothing to interrupt for? */
  volatile int watched, asleep, over;
  sem_t wake;
  eb_task *held;     /* the task interrupted, until the poller has run */
  int64_t calm_till; /* no interruption before: one is at most a twentieth of the time */
  eb_task_state st; /* the program's, as each task starts */
};
#define ET (EB_SH.tasks)

static void *eb_task_room(void *p, long n, long *cap, size_t size) {
  if (n < *cap) return p;
  *cap = *cap ? 2 * *cap : 16;
  p = realloc(p, (size_t)*cap * size);
  if (!p) eb_trap("out of memory");
  return p;
}
static eb_bld *eb_bld_clone(const eb_bld *b) {
  eb_bld *c = malloc(sizeof *c);
  if (!c) { fputs("eb: out of memory\n", stderr); exit(71); }
  *c = *b, c->card = 0, c->ncard = 0; /* read whole, until it grows */
  size_t n = b->kind == B_VEC ? (size_t)b->cap + 1 : b->kind == B_MAP ? 3 * (size_t)b->cap : 0; /* a vector's has a word in front (127) */
  if (b->slots && n) {
    c->slots = malloc(n * sizeof(V));
    if (!c->slots) { fputs("eb: out of memory\n", stderr); exit(71); }
    memcpy(c->slots, b->kind == B_VEC ? b->slots - 1 : b->slots, n * sizeof(V));
    if (b->kind == B_VEC) c->slots++;
  }
  if (b->bytes) {
    c->bytes = malloc((size_t)b->cap + 1);
    if (!c->bytes) { fputs("eb: out of memory\n", stderr); exit(71); }
    memcpy(c->bytes, b->bytes, (size_t)b->n);
  }
  if (b->kind == B_VEC && b->n >= EB_LARGE) EB_SH.growing++;
  return c;
}
/* Copying out of lo .. hi, into the collector's other half. The headers
   overwritten with where each object went are kept, and put back. */
typedef struct { V *p, h; } eb_was;
static eb_was *eb_was_v;
static long eb_nwas, eb_capwas;
static V *eb_out_lo, *eb_out_hi, *eb_out_free;
static int eb_out_builders; /* may builders go too? */
static V eb_out(V v) {
  if (!EB_ISREF(v)) return v;
  V *p = EB_REFOBJ(v);
  if (p < eb_out_lo || p >= eb_out_hi) { /* older, or a large object, which may be the range's */
    eb_large *l = eb_nlarge && EB_ISPTR(v) ? eb_large_of(p) : 0;
    if (!l || l->born < eb_out_lo || l->born >= eb_out_hi) return v;
  }
  V to;
  if (p[0] & 1) to = p[0] & ~(V)1;
  else {
    if (EB_KIND(p) == K_BLD && !eb_out_builders && p[1] && ((eb_bld *)p[1])->arena > 0) return EB_UNSET;
    long n = 1 + EB_RAW(p) + EB_NFIELDS(p);
    if (eb_nwas == eb_capwas) {
      eb_capwas = eb_capwas ? 2 * eb_capwas : 256;
      eb_was_v = realloc(eb_was_v, (size_t)eb_capwas * sizeof *eb_was_v);
      if (!eb_was_v) { fputs("eb: out of memory\n", stderr); exit(71); }
    }
    memcpy(eb_out_free, p, (size_t)n * sizeof(V));
    if (EB_KIND(p) == K_BLD && !eb_out_builders && p[1]) eb_out_free[1] = (V)eb_bld_clone((eb_bld *)p[1]); /* the evaluator's: a frame */
    eb_was_v[eb_nwas++] = (eb_was){p, p[0]};
    to = (V)eb_out_free;
    p[0] = to | 1;
    eb_out_free += n;
  }
  return EB_ISRUN(v) ? eb_run_ref((V *)to, EB_RUN_OFF(v)) : to;
}
static int eb_out_scan(V *scan) { /* what the copies reach; 0: a builder was met */
  int ok = 1;
  while (scan < eb_out_free) {
    long raw = EB_RAW(scan), nf = EB_NFIELDS(scan);
    for (long i = 0; i < nf; i++)
      if ((scan[1 + raw + i] = eb_out(scan[1 + raw + i])) == EB_UNSET) ok = 0;
    if (EB_KIND(scan) == K_BLD && !eb_out_builders && scan[1]) {
      eb_bld *b = (eb_bld *)scan[1];
      for (long i = 0, n = eb_bld_nslots(b); i < n; i++)
        if (b->slots[i] != EB_UNSET && (b->slots[i] = eb_out(b->slots[i])) == EB_UNSET) ok = 0;
    }
    scan += 1 + raw + nf;
  }
  return ok;
}
static void eb_out_undo(void) {
  for (long i = 0; i < eb_nwas; i++) eb_was_v[i].p[0] = eb_was_v[i].h;
  eb_nwas = 0;
}
static V eb_moved(V v, const V *from, long n, V *to) { /* v, where from .. from + n is now to */
  if (!EB_ISREF(v)) return v;
  V *p = EB_REFOBJ(v);
  if (p < from || p >= from + n) return v;
  p = to + (p - from);
  return EB_ISRUN(v) ? eb_run_ref(p, EB_RUN_OFF(v)) : (V)p;
}
static void eb_moved_all(V *w, long n, const V *from) {
  for (V *p = w; p < w + n;) {
    long raw = EB_RAW(p), nf = EB_NFIELDS(p);
    for (long i = 0; i < nf; i++) p[1 + raw + i] = eb_moved(p[1 + raw + i], from, n, w);
    p += 1 + raw + nf;
  }
}
static void eb_blds_free(V *p, V *end) { /* the builders copied into p .. end */
  for (; p < end; p += 1 + EB_RAW(p) + EB_NFIELDS(p))
    if (EB_KIND(p) == K_BLD && p[1]) {
      eb_bld *c = (eb_bld *)p[1];
      if (c->kind == B_VEC && c->slots) free(c->slots - 1);
      else free(c->slots);
      if (c->kind == B_VEC && c->n >= EB_LARGE) EB_SH.growing--;
      free(c->bytes), free(c->card), free(c);
    }
}
static void eb_blob_drop(eb_blob *b) { /* and its builders */
  eb_blds_free(b->w, b->w + b->n);
  free(b->w), *b = (eb_blob){EB_NIL, 0, 0, 0};
}
static eb_blob eb_blob_of(V v) { /* a copy of v, whatever the running task then does */
  eb_out_lo = ET->base, eb_out_hi = eb_top, eb_out_free = eb_scratch, eb_out_builders = 0;
  eb_blob b = {eb_out(v), 0, 0, eb_scratch};
  int ok = b.v != EB_UNSET && eb_out_scan(eb_scratch);
  eb_out_undo();
  if (!ok) eb_blds_free(eb_scratch, eb_out_free), eb_trap("tasks: a builder is the task's that made it: freeze! it, or make it in the task");
  b.n = eb_out_free - eb_scratch;
  if (b.n) {
    b.w = malloc((size_t)b.n * sizeof(V));
    if (!b.w) eb_trap("out of memory");
    memcpy(b.w, eb_scratch, (size_t)b.n * sizeof(V));
  }
  return b;
}
static V eb_blob_put(eb_blob *b, int keep) { /* at the running task's top */
  V *to = eb_top;
  if (b->n > eb_end - to) eb_trap("out of memory");
  if (b->n) memcpy(to, b->w, (size_t)b->n * sizeof(V));
  eb_top += b->n, eb_allocated += b->n;
  eb_moved_all(to, b->n, b->from);
  for (V *p = to; p < eb_top; p += 1 + EB_RAW(p) + EB_NFIELDS(p))
    if (EB_KIND(p) == K_BLD && p[1]) {
      eb_bld *c = keep ? eb_bld_clone((eb_bld *)p[1]) : (eb_bld *)p[1];
      if (eb_nblds == eb_capblds) {
        eb_capblds = eb_capblds ? 2 * eb_capblds : 64, eb_blds = realloc(eb_blds, (size_t)eb_capblds * sizeof *eb_blds);
        if (!eb_blds) { fputs("eb: out of memory\n", stderr); exit(71); }
      }
      p[1] = (V)c, c->hdr = p, c->hi = 0, c->idx = eb_nblds, eb_blds[eb_nblds++] = c;
      for (long i = 0, n = eb_bld_nslots(c); i < n; i++) c->slots[i] = eb_moved(c->slots[i], b->from, b->n, to), eb_bld_note(c, i, c->slots[i]);
    }
  V v = eb_moved(b->v, b->from, b->n, to);
  if (!keep) free(b->w), *b = (eb_blob){EB_NIL, 0, 0, 0}; /* its builders are the task's now */
  return v;
}
/* What the shared part's builders were given of the range's goes below it. */
static void eb_task_share(void) {
  int any = 0;
  for (long i = 0; i < ET->nblds && !any; i++) any = eb_blds[i] && eb_blds[i]->hi >= (V)ET->base;
  if (!any) return;
  eb_out_lo = ET->base, eb_out_hi = eb_top, eb_out_free = eb_scratch, eb_out_builders = 1;
  V *scan = eb_scratch;
  for (long i = 0; i < ET->nblds; i++) {
    eb_bld *b = eb_blds[i];
    if (!b || b->hi < (V)ET->base) continue;
    for (long k = 0, n = eb_bld_nslots(b); (k = eb_card_next(b, k, n, (V)ET->base)) < n;)
      for (long to = b->card && (k / EB_CARD + 1) * EB_CARD < n ? (k / EB_CARD + 1) * EB_CARD : n; k < to; k++) b->slots[k] = eb_out(b->slots[k]);
  }
  for (;;) { /* a builder reached is the shared part's from now on, and what it holds too */
    V *end = eb_out_free;
    eb_out_scan(scan);
    for (V *p = scan; p < end; p += 1 + EB_RAW(p) + EB_NFIELDS(p))
      if (EB_KIND(p) == K_BLD && p[1]) {
        eb_bld *b = (eb_bld *)p[1];
        if (b->idx >= ET->nblds) {
          eb_bld *o = eb_blds[ET->nblds];
          eb_blds[b->idx] = o;
          if (o) o->idx = b->idx;
          b->idx = ET->nblds, eb_blds[ET->nblds++] = b;
        }
        b->hdr = p;
        for (long k = 0; k < b->ncard; k++) b->card[k] = (V)ET->base;
        for (long k = 0, n = eb_bld_nslots(b); k < n; k++) b->slots[k] = eb_out(b->slots[k]);
      }
    scan = end;
    if (scan == eb_out_free) break;
  }
  eb_out_undo();
  long n = eb_out_free - eb_scratch;
  V *to = ET->low;
  if (n > ET->lowend - to) { fputs("eb: out of memory\n", stderr); exit(71); }
  memcpy(to, eb_scratch, (size_t)n * sizeof(V));
  ET->low += n;
  eb_moved_all(to, n, eb_scratch);
  for (long i = 0; i < ET->nblds; i++) {
    eb_bld *b = eb_blds[i];
    if (!b) continue;
    if (b->hdr >= eb_scratch && b->hdr < eb_scratch + n) b->hdr = to + (b->hdr - eb_scratch), b->hi = (V)ET->base;
    if (b->hi < (V)ET->base) continue;
    b->hi = 0;
    for (long k = 0, m = eb_bld_nslots(b); (k = eb_card_next(b, k, m, (V)ET->base)) < m;) {
      long end = b->card && (k / EB_CARD + 1) * EB_CARD < m ? (k / EB_CARD + 1) * EB_CARD : m;
      if (b->card) b->card[k / EB_CARD] = 0;
      for (; k < end; k++) b->slots[k] = eb_moved(b->slots[k], eb_scratch, n, to), eb_bld_note(b, k, b->slots[k]);
    }
    for (long k = 0; k < b->ncard; k++)
      if (b->card[k] > b->hi) b->hi = b->card[k];
  }
}
static void eb_task_get(eb_task_state *s) { /* the shared state that is a task's own */
  s->trap_to = eb_trap_to, s->fp = eb_fp, s->pos = eb_pos, s->key_inst = EB_SH.key_inst;
  s->pend_f = EB_SH.pend_f, s->pend_insts = EB_SH.pend_insts;
  eb_bld *b = eb_state ? eb_bld_of(eb_state) : 0;
  for (long i = 0; i < EB_TASK_NSLOTS; i++) s->slots[i] = b && eb_task_slots[i] < b->n ? b->slots[eb_task_slots[i]] : EB_NIL;
}
static void eb_task_set(const eb_task_state *s) {
  eb_trap_to = s->trap_to, eb_fp = s->fp, eb_pos = s->pos, EB_SH.key_inst = s->key_inst;
  EB_SH.pend_f = s->pend_f, EB_SH.pend_insts = s->pend_insts;
  eb_bld *b = eb_state ? eb_bld_of(eb_state) : 0;
  for (long i = 0; b && i < EB_TASK_NSLOTS; i++)
    if (eb_task_slots[i] < b->n) b->slots[eb_task_slots[i]] = s->slots[i], eb_bld_note(b, eb_task_slots[i], s->slots[i]);
}
static void eb_task_ready(eb_task *t) {
  t->state = ET_READY, t->next = 0;
  if (ET->ready) ET->ready_end->next = t;
  else ET->ready = t;
  ET->ready_end = t;
}
static eb_task *eb_task_at(V id, const char *what) {
  long i = eb_ival(id, what);
  if (!ET || i < 0 || i >= ET->ntask || !ET->task[i]) eb_trap("tasks: no such task: it is of a scope that is over");
  return ET->task[i];
}
static eb_task *eb_task_new(long group, V f) {
  eb_task *t = calloc(1, sizeof *t);
  if (!t) eb_trap("out of memory");
  t->group = group, t->fd = -1;
  t->msg = eb_blob_of(f);
  ET->task = eb_task_room(ET->task, ET->ntask, &ET->captask, sizeof *ET->task);
  t->id = ET->ntask, ET->task[ET->ntask++] = t;
  if (group >= 0) ET->group[group].live++, t->mates = ET->group[group].first, ET->group[group].first = t;
  eb_task_ready(t);
  return t;
}
static int64_t eb_task_now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}
/* A task that computes gives way to one whose time, line or bytes have
   come (140b). Nothing else interrupts it: tasks that wait for each other
   alone take the same turns each time. A thread, the watcher, looks every
   millisecond whether a turn has gone on since it last looked while a task
   waits for something outside, and sets EB_SH.due; the task's code finds
   that at EB_POLL, looks whether something has come, and only then parks,
   as in yield_now, since that copies its stack and arena out. It is in no
   queue (held) until the poller has made ready what has come, which runs
   first. While nothing waits outside, or nothing runs, the watcher sleeps.
   With --record, --replay and --debug, whose steps must come again as they
   were, no task is interrupted. */
#define EB_TASK_TICK 1000000
static void *eb_watch_run(void *p) {
  struct eb_tasks *s = p;
  long seen = -1, still = 0;
  while (!s->over) {
    still = s->quiet || s->outside == 0 ? still + 1 : 0;
    if (still > 8) {
      s->asleep = 1;
      __atomic_thread_fence(__ATOMIC_SEQ_CST);
      if ((s->quiet || s->outside == 0) && !s->over) sem_wait(&s->wake);
      else if (!__atomic_exchange_n(&s->asleep, 0, __ATOMIC_SEQ_CST)) sem_wait(&s->wake); /* it is being woken */
      still = 0, seen = -1;
      continue;
    }
    if (still) seen = -1;
    else if (s->turn == seen) EB_SH.due = 1;
    else seen = s->turn;
    nanosleep(&(struct timespec){0, EB_TASK_TICK}, 0);
  }
  return 0;
}
static void eb_watch_wake(void) {
  __atomic_thread_fence(__ATOMIC_SEQ_CST);
  if (ET->asleep && __atomic_exchange_n(&ET->asleep, 0, __ATOMIC_SEQ_CST)) sem_post(&ET->wake);
}
static void eb_watch(void) { /* a task is about to wait for something outside */
  if (ET->watched) {
    eb_watch_wake();
    return;
  }
  ET->watched = -1;
  for (int i = 1; i < eb_argc && strncmp(eb_argv[i], "--", 2) == 0; i++)
    if (strncmp(eb_argv[i], "--record", 8) == 0 || strncmp(eb_argv[i], "--replay", 8) == 0 || strcmp(eb_argv[i], "--debug") == 0) return;
  sigset_t all, was;
  sem_init(&ET->wake, 0, 0);
  sigfillset(&all), pthread_sigmask(SIG_BLOCK, &all, &was); /* a signal is the program's to take */
  if (pthread_create(&ET->watcher, 0, eb_watch_run, ET) == 0) ET->watched = 1;
  pthread_sigmask(SIG_SETMASK, &was, 0);
}
static void eb_watch_end(struct eb_tasks *s) {
  if (s->watched == 1) {
    s->over = 1;
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    if (__atomic_exchange_n(&s->asleep, 0, __ATOMIC_SEQ_CST)) sem_post(&s->wake);
    pthread_join(s->watcher, 0), sem_destroy(&s->wake);
  }
  EB_SH.due = 0;
}
/* The running task waits, in a state that says for what; back when made ready. */
static void eb_task_park(int state, long on) {
  eb_task *t = ET->now;
  ucontext_t ctx;
  t->state = state, t->on = on, t->ctx = &ctx;
  if (state == ET_OUTSIDE) {
    eb_watch();
    ET->out = eb_task_room(ET->out, ET->outside, &ET->capout, sizeof *ET->out);
    t->place = ET->outside, ET->out[ET->outside++] = t;
  }
  swapcontext(&ctx, &ET->main);
}
static struct pollfd *eb_task_fds(long *n, int64_t *due) { /* what is waited for outside: its files, and the first time */
  struct pollfd *p = malloc((size_t)(ET->outside + 1) * sizeof *p);
  if (!p) eb_trap("out of memory");
  *n = 0, *due = INT64_MAX;
  for (long i = 0; i < ET->outside; i++) {
    const eb_task *t = ET->out[i];
    if (t->fd == 0 && stdin->_IO_read_ptr < stdin->_IO_read_end) *due = 0; /* read already, by stdio */
    if (t->fd >= 0) p[(*n)++] = (struct pollfd){t->fd, t->writes ? POLLOUT : POLLIN, 0};
    else if (t->due < *due) *due = t->due;
  }
  return p;
}
static void eb_task_stopped(void);
static void eb_task_interrupt(void) { /* EB_SH.due was set */
  EB_SH.due = 0;
  if (!ET || !ET->now || ET->now == ET->poller || !ET->poller || ET->poller->state != ET_POLLER || !ET->outside || EB_SH.key_inst) return;
  int64_t due, from = eb_task_now();
  if (from < ET->calm_till) return;
  long n;
  struct pollfd *p = eb_task_fds(&n, &due);
  int come = due <= from || poll(p, (nfds_t)n, 0) > 0;
  free(p);
  if (come) {
    ET->held = ET->now;
    eb_task_park(ET_READY, 0), eb_task_stopped();
  }
  int64_t now = eb_task_now();
  ET->calm_till = now + 20 * (come ? 2 * ET->now->cost : now - from);
}
static void eb_task_stopped(void) { /* where a task may be stopped */
  if (ET->now->stop) eb_trap("tasks: stopped, since another task of its scope failed or the scope is over");
}
static void eb_task_wait(int state, long on) { eb_task_stopped(), eb_task_park(state, on), eb_task_stopped(); }
static void eb_task_need(void) {
  if (!ET || !ET->now) eb_trap("tasks: only in a scope of tasks, tasks(f)");
}
static void eb_line_out(eb_task **line, eb_task **end, const eb_task *t) {
  for (eb_task **q = line, *last = 0; *q; last = *q, q = &(*q)->wait)
    if (*q == t) {
      *q = t->wait;
      if (end && *end == t) *end = last;
      return;
    }
}
static void eb_task_inside(eb_task *t) { /* what t waited for outside has come, or it is stopped */
  eb_task *last = ET->out[--ET->outside];
  ET->out[t->place] = last, last->place = t->place;
  t->due = 0, t->fd = -1, t->writes = 0;
  eb_task_ready(t);
}
static void eb_task_stop(eb_task *t) {
  if (t->state == ET_DONE || t->stop) return;
  t->stop = 1;
  if (t->state == ET_SEND || t->state == ET_RECEIVE) {
    eb_chan *c = &ET->chan[t->on];
    if (t->state == ET_SEND) eb_line_out(&c->senders, &c->senders_end, t), eb_blob_drop(&t->msg);
    else eb_line_out(&c->receivers, &c->receivers_end, t);
  }
  if (t->state == ET_VALUE) eb_line_out(&ET->task[t->on]->waiters, 0, t);
  if (t->state == ET_OUTSIDE) eb_task_inside(t);
  else if (t->state == ET_SEND || t->state == ET_RECEIVE || t->state == ET_VALUE) eb_task_ready(t);
}
static void eb_group_stop(long g) {
  if (ET->group[g].stopped) return;
  ET->group[g].stopped = 1;
  /* in the order they were started, the last first in the list */
  eb_task *l = 0;
  for (eb_task *t = ET->group[g].first, *n; t; t = n) n = t->mates, t->mates = l, l = t;
  ET->group[g].first = 0;
  for (eb_task *t = l, *n; t; t = n) n = t->mates, t->mates = ET->group[g].first, ET->group[g].first = t, eb_task_stop(t);
}
static void eb_task_first(void) { /* where a task starts, on the tasks' stack */
  eb_task *t = ET->now;
  eb_frame f = {ET->base, 0, &eb_root, 0};
  eb_fp = &f;
  jmp_buf jb;
  eb_trap_to = &jb;
  V r = EB_NIL;
  if (setjmp(jb)) {
    t = ET->now, eb_fp = &f;
    if (eb_pos && !strstr(eb_trap_msg, "\n  ")) {
      size_t m = strlen(eb_trap_msg);
      snprintf(eb_trap_msg + m, sizeof eb_trap_msg - m, "\n  %s", eb_pos);
    }
    r = eb_string(eb_trap_msg, (long)strlen(eb_trap_msg)), t->ok = 0;
    t->msg = eb_blob_of(r);
  } else {
    if (t->stop) eb_blob_drop(&t->msg), eb_task_stopped();
    V go = eb_blob_put(&t->msg, 0);
    r = EB_CALL0(go);
    eb_blob b = eb_blob_of(r); /* traps here if it holds a builder */
    t->msg = b, t->ok = 1;
  }
  t->state = ET_DONE;
  setcontext(&ET->main);
}
static void eb_task_end(eb_task *t) { /* t is done: who waited for it, and its group */
  for (eb_task *w = t->waiters, *n; w; w = n) n = w->wait, w->wait = 0, eb_task_ready(w);
  t->waiters = 0;
  if (t->group < 0) return;
  eb_group *g = &ET->group[t->group];
  g->live--;
  if (!t->ok && !g->stopped) {
    g->failed = 1;
    V s = t->msg.v; /* its message: a string, in the block */
    const char *p = (const char *)(t->msg.w + (EB_OBJ(s) - t->msg.from) + 2);
    g->error = strdup(p);
    eb_group_stop(t->group);
    eb_task_stop(ET->task[g->owner]);
  }
  eb_task *o = ET->task[g->owner];
  if (g->live == 0 && o->state == ET_JOIN && o->on == t->group) eb_task_ready(o);
}
static void eb_task_turn(eb_task *t) { /* t runs until it waits */
  ET->now = t, ET->turn++, EB_SH.due = 0;
  eb_top = ET->base, eb_end = eb_base + EB_RESERVE / sizeof(V);
  eb_nblds = ET->nblds, eb_nlarge = ET->nlarge;
  if (t->ctx) {
    memcpy(ET->base, t->mem, (size_t)t->nmem * sizeof(V)), eb_top += t->nmem;
    for (long i = 0; i < t->nblds; i++) {
      if (eb_nblds == eb_capblds) {
        eb_capblds *= 2, eb_blds = realloc(eb_blds, (size_t)eb_capblds * sizeof *eb_blds);
        if (!eb_blds) { fputs("eb: out of memory\n", stderr); exit(71); }
      }
      t->blds[i]->idx = eb_nblds, eb_blds[eb_nblds++] = t->blds[i];
    }
    for (long i = 0; i < t->nlarge; i++) {
      eb_larges = eb_task_room(eb_larges, eb_nlarge, &EB_SH.caplarge, sizeof *eb_larges);
      eb_larges[eb_nlarge++] = t->larges[i];
    }
    memcpy(ET->stack + EB_TASK_STACK - t->nstack, t->stack, t->nstack);
    free(t->mem), free(t->stack), free(t->blds), free(t->larges);
    t->mem = 0, t->stack = 0, t->blds = 0, t->larges = 0;
    eb_task_set(&t->st);
    swapcontext(&ET->main, t->ctx);
  } else {
    ucontext_t c;
    getcontext(&c);
    c.uc_stack.ss_sp = ET->stack, c.uc_stack.ss_size = EB_TASK_STACK, c.uc_link = 0;
    makecontext(&c, eb_task_first, 0);
    eb_task_set(&ET->st);
    swapcontext(&ET->main, &c);
  }
  /* stopped: its part of the state, stack, arena and registries out */
  int64_t from = ET->held == t ? eb_task_now() : 0;
  if (t->state != ET_DONE) eb_task_get(&t->st);
  eb_task_set(&ET->st);
  eb_task_share();
  if (t->state == ET_DONE) {
    for (long i = ET->nblds; i < eb_nblds; i++)
      if (eb_blds[i]) eb_bld_free(eb_blds[i]);
    for (long i = ET->nlarge; i < eb_nlarge; i++) free(eb_larges[i].obj);
  } else {
    char *sp = (char *)t->ctx->uc_mcontext.gregs[15 /* REG_RSP */] - 128;
    t->nstack = (size_t)(ET->stack + EB_TASK_STACK - sp);
    t->nmem = eb_top - ET->base, t->nblds = 0, t->nlarge = eb_nlarge - ET->nlarge;
    t->stack = malloc(t->nstack), t->mem = malloc((size_t)(t->nmem + 1) * sizeof(V));
    t->larges = t->nlarge ? malloc((size_t)t->nlarge * sizeof *t->larges) : 0;
    long nb = eb_nblds - ET->nblds;
    t->blds = nb > 0 ? malloc((size_t)nb * sizeof *t->blds) : 0;
    if (!t->stack || !t->mem || (t->nlarge && !t->larges) || (nb > 0 && !t->blds)) { fputs("eb: out of memory\n", stderr); exit(71); }
    memcpy(t->stack, sp, t->nstack), memcpy(t->mem, ET->base, (size_t)t->nmem * sizeof(V));
    if (t->nlarge) memcpy(t->larges, eb_larges + ET->nlarge, (size_t)t->nlarge * sizeof *t->larges);
    for (long i = ET->nblds; i < eb_nblds; i++)
      if (eb_blds[i]) t->blds[t->nblds++] = eb_blds[i];
  }
  eb_nblds = ET->nblds, eb_nlarge = ET->nlarge;
  if (from) t->cost = eb_task_now() - from;
  ET->now = 0;
  if (t->state == ET_DONE) eb_task_end(t);
}
static void eb_task_loop(void) { /* until the first task is done, which waits for the others */
  eb_task *first = ET->task[0];
  while (first->state != ET_DONE) {
    eb_task *p = ET->poller, *t = ET->ready, *held = ET->held;
    ET->held = 0;
    if (held) t = p, p->state = ET_READY, p->on = 0;
    else if (p && p->state == ET_POLLER && ET->outside && (!t || ++ET->turns % EB_TASK_POLL == 0)) t = p, p->state = ET_READY, p->on = !ET->ready;
    else if (t) ET->ready = t->next;
    else { /* no one can go on: told where the first that waits does */
      for (long i = 0; i < ET->ntask && !t; i++)
        if (ET->task[i] && (ET->task[i]->state == ET_SEND || ET->task[i]->state == ET_RECEIVE || ET->task[i]->state == ET_VALUE)) t = ET->task[i];
      if (!t) { fputs("eb: tasks: none is left to run\n", stderr); exit(70); }
      t->due = -1; /* eb_task_stuck reads it */
      if (t->state == ET_SEND) eb_line_out(&ET->chan[t->on].senders, &ET->chan[t->on].senders_end, t);
      if (t->state == ET_RECEIVE) eb_line_out(&ET->chan[t->on].receivers, &ET->chan[t->on].receivers_end, t);
      if (t->state == ET_VALUE) eb_line_out(&ET->task[t->on]->waiters, 0, t);
      t->state = ET_READY;
    }
    eb_task_turn(t);
    if (held) eb_task_ready(held); /* after what has come */
  }
}
static void eb_task_stuck(void) {
  if (ET->now->due == -1) ET->now->due = 0, eb_trap("tasks: every task waits for another: nothing will be sent or received");
}
static void eb_tasks_free(struct eb_tasks *s) {
  eb_watch_end(s);
  for (long i = 0; i < s->ntask; i++)
    if (s->task[i]) eb_blob_drop(&s->task[i]->msg), free(s->task[i]->mem), free(s->task[i]->stack), free(s->task[i]->blds), free(s->task[i]->larges), free(s->task[i]);
  for (long i = 0; i < s->nchan; i++) {
    for (long k = 0; k < s->chan[i].n; k++) eb_blob_drop(&s->chan[i].buf[(s->chan[i].at + k) % s->chan[i].cap]);
    free(s->chan[i].buf);
  }
  for (long i = 0; i < s->ngroup; i++) free(s->group[i].error);
  for (long i = 0; i < s->nproc; i++) free(s->proc[i].in);
  munmap(s->stack, EB_TASK_STACK);
  free(s->out), free(s->task), free(s->chan), free(s->group), free(s->proc), free(s);
}
/* (task-run f) -> (ok . f's value or error): f is the first task, and may start more */
static V eb_task_run(V f) {
  if (ET) eb_trap("task-run: tasks are running");
  struct eb_tasks *s = calloc(1, sizeof *s);
  if (!s) eb_trap("out of memory");
  s->stack = mmap(0, EB_TASK_STACK, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
  if (s->stack == MAP_FAILED) free(s), eb_trap("out of memory");
  mprotect(s->stack, 4096, PROT_NONE);
  if ((size_t)(eb_end - eb_top) < 2 * EB_TASK_GAP) munmap(s->stack, EB_TASK_STACK), free(s), eb_trap("out of memory");
  V *end = eb_end;
  s->low = eb_top, s->base = s->lowend = eb_top + EB_TASK_GAP;
  s->nblds = eb_nblds, s->nlarge = eb_nlarge;
  ET = s, EB_SH.interrupt = eb_task_interrupt;
  eb_task_state mine;
  eb_task_get(&mine), s->st = mine;
  eb_top = s->base; /* f is older: nothing is copied */
  eb_task *t = eb_task_new(-1, f);
  eb_task_loop();
  eb_top = s->low, eb_end = end, eb_nblds = s->nblds, eb_nlarge = s->nlarge;
  eb_task_set(&mine);
  V r = eb_blob_put(&t->msg, 0);
  int ok = t->ok;
  ET = 0;
  eb_tasks_free(s);
  return eb_cons(EB_BOOL(ok), r);
}
static V eb_task_running(void) { return EB_BOOL(ET && ET->now); }
static V eb_task_group(void) {
  eb_task_need();
  ET->group = eb_task_room(ET->group, ET->ngroup, &ET->capgroup, sizeof *ET->group);
  ET->group[ET->ngroup] = (eb_group){0, ET->now->id, 0, 0, 0, 0};
  return EB_FIX(ET->ngroup++);
}
static long eb_group_at(V g, const char *what) {
  eb_task_need();
  long i = eb_ival(g, what);
  if (i < 0 || i >= ET->ngroup) eb_trap("tasks: no such scope");
  return i;
}
static V eb_task_spawn(V gv, V f) {
  long g = eb_group_at(gv, "spawn");
  if (ET->group[g].owner < 0) eb_trap("spawn: its scope is over");
  eb_task_stopped();
  if (ET->group[g].stopped) eb_trap("spawn: its scope is stopped");
  return EB_FIX(eb_task_new(g, f)->id);
}
static V eb_task_poller(V f) { /* f is run when what is outside is to be looked at */
  eb_task_need();
  return eb_task_new(-1, f), EB_NIL;
}
static V eb_task_cancel(V gv) {
  eb_group_stop(eb_group_at(gv, "tasks"));
  return EB_NIL;
}
/* (task-join g) -> once its tasks are done, the first's error, a string, or #f; the scope is over */
static V eb_task_join(V gv) {
  long g = eb_group_at(gv, "tasks");
  while (ET->group[g].live > 0) eb_task_park(ET_JOIN, g);
  eb_group *p = &ET->group[g];
  V r = p->failed ? eb_string(p->error, (long)strlen(p->error)) : EB_FALSE;
  if (p->failed) ET->now->stop = ET->now->group >= 0 && ET->group[ET->now->group].stopped; /* it was stopped to come here */
  p->owner = -1;
  for (eb_task *t = p->first, *n; t; t = n) n = t->mates, ET->task[t->id] = 0, eb_blob_drop(&t->msg), free(t);
  p->first = 0;
  return r;
}
static V eb_task_value(V id) {
  eb_task_need();
  eb_task *t = eb_task_at(id, "wait");
  if (t == ET->now) eb_trap("wait: a task can't wait for itself");
  if (t->state != ET_DONE) {
    eb_task *me = ET->now, **q = &t->waiters;
    while (*q) q = &(*q)->wait;
    me->wait = 0, *q = me;
    long i = t->id;
    eb_task_wait(ET_VALUE, i), eb_task_stuck();
  }
  if (!t->ok) eb_trap("wait: the task failed");
  return eb_blob_put(&t->msg, 1);
}
static V eb_task_yield(void) {
  eb_task_need(), eb_task_stopped();
  eb_task_ready(ET->now);
  eb_task_park(ET_READY, 0), eb_task_stopped();
  return EB_NIL;
}
static V eb_task_channel(V cap) {
  eb_task_need();
  long n = eb_ival(cap, "channel");
  if (n < 1 || n > (1L << 30)) eb_trap("channel: how many messages it holds is 1 or more");
  ET->chan = eb_task_room(ET->chan, ET->nchan, &ET->capchan, sizeof *ET->chan);
  ET->chan[ET->nchan] = (eb_chan){.cap = 0, .at = n}; /* the buffer is made at the first message */
  return EB_FIX(ET->nchan++);
}
static eb_chan *eb_chan_at(V c, const char *what) {
  eb_task_need();
  long i = eb_ival(c, what);
  if (i < 0 || i >= ET->nchan) eb_trap("tasks: no such channel: it is of a scope that is over");
  return &ET->chan[i];
}
static void eb_chan_put(eb_chan *c, eb_blob b) {
  if (!c->buf) {
    long n = c->at;
    c->buf = malloc((size_t)n * sizeof *c->buf);
    if (!c->buf) eb_trap("out of memory");
    c->cap = n, c->at = 0;
  }
  c->buf[(c->at + c->n++) % c->cap] = b;
}
static V eb_task_send(V cv, V x) {
  eb_chan *c = eb_chan_at(cv, "send");
  eb_task_stopped();
  if (c->closed) eb_trap("send: the channel is closed");
  eb_blob b = eb_blob_of(x);
  eb_task *r = c->receivers, *me = ET->now;
  if (r) { /* to the first that waits */
    c->receivers = r->wait, r->wait = 0;
    r->msg = b, r->ok = 1, eb_task_ready(r);
  } else if (!c->buf || c->n < c->cap) eb_chan_put(c, b);
  else {
    me->msg = b, me->wait = 0;
    if (c->senders) c->senders_end->wait = me;
    else c->senders = me;
    c->senders_end = me;
    eb_task_wait(ET_SEND, EB_UNFIX(cv)), eb_task_stuck();
    if (me->msg.v == EB_UNSET) me->msg.v = EB_NIL, eb_trap("send: the channel is closed");
  }
  return EB_NIL;
}
/* (task-receive c) -> (#t . a message), or #f once it is closed and empty */
static V eb_task_receive(V cv) {
  eb_chan *c = eb_chan_at(cv, "receive");
  eb_task_stopped();
  eb_task *me = ET->now;
  if (c->buf && c->n) {
    eb_blob b = c->buf[c->at];
    c->at = (c->at + 1) % c->cap, c->n--;
    eb_task *s = c->senders;
    if (s) c->senders = s->wait, s->wait = 0, eb_chan_put(c, s->msg), s->msg = (eb_blob){EB_NIL, 0, 0, 0}, eb_task_ready(s);
    return eb_cons(EB_TRUE, eb_blob_put(&b, 0));
  }
  if (c->closed) return EB_FALSE;
  me->wait = 0, me->ok = 0;
  if (c->receivers) c->receivers_end->wait = me;
  else c->receivers = me;
  c->receivers_end = me;
  eb_task_wait(ET_RECEIVE, EB_UNFIX(cv)), eb_task_stuck();
  if (!me->ok) return EB_FALSE; /* closed meanwhile */
  me->ok = 0;
  return eb_cons(EB_TRUE, eb_blob_put(&me->msg, 0));
}
static V eb_task_close(V cv) {
  eb_chan *c = eb_chan_at(cv, "close");
  c->closed = 1;
  for (eb_task *r = c->receivers, *n; r; r = n) n = r->wait, r->wait = 0, r->ok = 0, eb_task_ready(r);
  for (eb_task *r = c->senders, *n; r; r = n) n = r->wait, r->wait = 0, eb_blob_drop(&r->msg), r->msg = (eb_blob){EB_UNSET, 0, 0, 0}, eb_task_ready(r);
  c->receivers = c->senders = 0;
  return EB_NIL;
}
/* What is outside: a time, stdin, a process, a socket. The poller, a task of lib/
   tasks.ella's, asks (task-poll) which of those waited for have come, an
   effect that --record keeps, and tells (task-wake!); it runs when nothing
   else can, and after every EB_TASK_POLL turns. */
static V eb_task_poll(void) { /* -> the ids of the tasks that can go on */
  eb_task_need();
  int block = (int)ET->now->on;
  long n;
  int64_t due;
  struct pollfd *p = eb_task_fds(&n, &due);
  V r = EB_NIL;
  while (r == EB_NIL) {
    int64_t left = due == INT64_MAX ? -1 : due - eb_task_now();
    fflush(stdout);
    int wait = !block ? 0 : left < 0 ? (due == INT64_MAX ? -1 : 0) : left > 2000000000000000 ? 2000000000 : (int)((left + 999999) / 1000000);
    if (wait) ET->quiet = 1;
    int bad = poll(p, (nfds_t)n, wait) < 0 && errno != EINTR;
    if (wait) ET->quiet = 0, eb_watch_wake();
    if (bad) free(p), eb_trap("tasks: can't wait");
    int64_t now = eb_task_now();
    for (long i = ET->outside - 1, k = n; i >= 0; i--) {
      const eb_task *t = ET->out[i];
      int come = t->fd < 0 ? t->due <= now : p[--k].revents != 0 || (t->fd == 0 && stdin->_IO_read_ptr < stdin->_IO_read_end);
      if (come) r = eb_cons(EB_FIX(t->id), r);
    }
    if (!block) break;
  }
  free(p);
  return r;
}
static V eb_task_wake(V ids) { /* and the poller waits until it is needed again */
  eb_task_need();
  for (; eb_is_pair(ids); ids = eb_cdr(ids)) {
    long i = eb_ival(eb_car(ids), "task-wake!");
    if (i >= 0 && i < ET->ntask && ET->task[i] && ET->task[i]->state == ET_OUTSIDE) eb_task_inside(ET->task[i]);
  }
  ET->poller = ET->now;
  eb_task_park(ET_POLLER, 0), eb_task_stopped();
  return EB_NIL;
}
static V eb_task_sleep(V ns) {
  eb_task_need();
  int64_t n = eb_ival(ns, "sleep");
  ET->now->due = eb_task_now() + (n > 0 ? n : 0);
  eb_task_wait(ET_OUTSIDE, 0);
  return EB_NIL;
}
static V eb_task_input(void) { /* until stdin has something, or has ended */
  eb_task_need();
  ET->now->fd = 0;
  eb_task_wait(ET_OUTSIDE, 0);
  return EB_NIL;
}
/* (task-process run (program arg ...) input) -> its number: a program started
     by run, which must be run-process: called from here, that starts it and
     gives (number . ""), so the power is the caller's, and in the log;
   (task-process-wait n), until it has written something or ended;
   (task-process-read n) -> what it wrote, or its status once it ended */
static V eb_process_start(V cmd, V input) { /* 0: run-process was called by a program, and waits */
  if (!ET || !ET->now || !ET->starting) return 0;
  ET->starting = 0;
  char *in, *line = eb_process_line(cmd, input, &in);
  int fds[2];
  fflush(stdout), fflush(stderr);
  if (pipe(fds) != 0) free(line), eb_trap("run: can't make a pipe");
  pid_t pid = fork();
  if (pid < 0) free(line), eb_trap("run: can't run the program");
  if (pid == 0) {
    char *own = malloc(strlen(line) + 6); /* exec: the program in place of the shell, for eb_task_process_end's signal */
    if (!own) _exit(127);
    strcpy(own, "exec "), strcat(own, line);
    dup2(fds[1], 1);
    for (int i = 3; i < 1024; i++) close(i);
    execl("/bin/sh", "sh", "-c", own, (char *)0);
    _exit(127);
  }
  free(line), close(fds[1]);
  ET->proc = eb_task_room(ET->proc, ET->nproc, &ET->capproc, sizeof *ET->proc);
  ET->proc[ET->nproc] = (eb_proc){pid, fds[0], in};
  return eb_cons(EB_FIX(ET->nproc++), eb_string("", 0));
}
static V eb_task_process(V run, V cmd, V input) {
  eb_task_need();
  ET->starting = 1;
  V r = EB_CALL2(run, cmd, input);
  ET->starting = 0;
  if (!eb_is_pair(r) || !EB_ISFIX(eb_car(r))) eb_trap("run: its first argument is run_process, the program's effect");
  return eb_car(r);
}
static V eb_task_process_wait(V n) { /* under --replay no process was started: the poller's log says when */
  eb_task_need();
  long i = eb_ival(n, "run");
  ET->now->fd = i >= 0 && i < ET->nproc ? ET->proc[i].fd : 0;
  eb_task_wait(ET_OUTSIDE, 0);
  return EB_NIL;
}
static V eb_task_process_read(V n) {
  eb_task_need();
  long i = eb_ival(n, "run");
  if (i < 0 || i >= ET->nproc || ET->proc[i].fd < 0) eb_trap("run: no such process");
  eb_proc *p = &ET->proc[i];
  char buf[65536];
  ssize_t k = read(p->fd, buf, sizeof buf);
  if (k > 0) return eb_string(buf, (long)k);
  int rc = 0;
  close(p->fd), p->fd = -1;
  waitpid(p->pid, &rc, 0);
  if (p->in) remove(p->in), free(p->in), p->in = 0;
  return EB_FIX(WIFEXITED(rc) ? WEXITSTATUS(rc) : WIFSIGNALED(rc) ? 128 + WTERMSIG(rc) : 127);
}
/* (task-process-end n): stopped, if it hasn't ended */
static V eb_task_process_end(V n) {
  long i = eb_ival(n, "run");
  if (!ET || i < 0 || i >= ET->nproc || ET->proc[i].fd < 0) return EB_NIL;
  kill(ET->proc[i].pid, SIGTERM);
  close(ET->proc[i].fd), ET->proc[i].fd = -1;
  waitpid(ET->proc[i].pid, 0, 0);
  if (ET->proc[i].in) remove(ET->proc[i].in), free(ET->proc[i].in), ET->proc[i].in = 0;
  return EB_NIL;
}

/* Sockets (140b): TCP, none of which waits: lib/tasks.ella's tasks do, in
   (tcp-wait s write?). A socket is a number, given by an effect,
     (tcp-listen host port), port 0 for any that is free, and
     (tcp-connect host port), which has only begun;
   (tcp-accept s) -> a socket, or #f if none has come;
   (tcp-read s) -> what has come, "" once the other side has ended, or #f;
   (tcp-write s text from) -> how many of its bytes from from on went, 0 if
     there is no room, or -1 once the other side is gone;
   (tcp-port s) -> its port here; (tcp-close s). */
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
static V eb_sock_new(int fd) {
  for (long i = 0; i < EB_SH.nsocks; i++)
    if (EB_SH.socks[i].fd < 0) return EB_SH.socks[i].fd = fd, EB_FIX(i);
  EB_SH.socks = eb_task_room(EB_SH.socks, EB_SH.nsocks, &EB_SH.capsocks, sizeof *EB_SH.socks);
  EB_SH.socks[EB_SH.nsocks].fd = fd;
  return EB_FIX(EB_SH.nsocks++);
}
static int eb_sock_fd(V s, const char *what) {
  long i = eb_ival(s, what);
  if (i < 0 || i >= EB_SH.nsocks || EB_SH.socks[i].fd < 0) {
    char m[80];
    snprintf(m, sizeof m, "%s: the connection is closed", what), eb_trap(m);
  }
  return EB_SH.socks[i].fd;
}
static V eb_sock_open(V host, V port, int listens) {
  const char *who = listens ? "tcp-listen" : "tcp-connect";
  char m[300], num[16];
  if (!eb_kind_is(host, K_STR) || !EB_ISFIX(port) || EB_UNFIX(port) < 0 || EB_UNFIX(port) > 65535)
    snprintf(m, sizeof m, "%s: expected a host, a string, and a port, 0 to 65535", who), eb_trap(m);
  struct rlimit r; /* a socket is a file, of which a program may often have 1024 unless it asks */
  if (getrlimit(RLIMIT_NOFILE, &r) == 0 && r.rlim_cur < r.rlim_max) r.rlim_cur = r.rlim_max, setrlimit(RLIMIT_NOFILE, &r);
  struct addrinfo want = {.ai_family = AF_UNSPEC, .ai_socktype = SOCK_STREAM, .ai_flags = listens ? AI_PASSIVE : 0}, *all = 0;
  snprintf(num, sizeof num, "%ld", (long)EB_UNFIX(port));
  int bad = getaddrinfo(EB_STR_LEN(host) ? EB_STR_BYTES(host) : 0, num, &want, &all), fd = -1, one = 1, why = 0;
  for (struct addrinfo *a = bad ? 0 : all; a && fd < 0; a = a->ai_next) {
    fd = socket(a->ai_family, a->ai_socktype | SOCK_NONBLOCK | SOCK_CLOEXEC, a->ai_protocol);
    if (fd < 0) { why = errno; continue; }
    if (listens) setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    else setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    int ok = listens ? bind(fd, a->ai_addr, a->ai_addrlen) == 0 && listen(fd, 4096) == 0 : connect(fd, a->ai_addr, a->ai_addrlen) == 0 || errno == EINPROGRESS;
    if (!ok) why = errno, close(fd), fd = -1;
  }
  if (all) freeaddrinfo(all);
  if (fd < 0) snprintf(m, sizeof m, "%s: %.180s:%s: %s", who, EB_STR_BYTES(host), num, bad ? gai_strerror(bad) : strerror(why)), eb_trap(m);
  return eb_sock_new(fd);
}
static V eb_tcp_listen(V host, V port) { return eb_sock_open(host, port, 1); }
static V eb_tcp_connect(V host, V port) { return eb_sock_open(host, port, 0); }
static V eb_tcp_wait(V s, V writes) { /* until there is something to accept or read, or room to write */
  eb_task_need();
  long i = eb_ival(s, "tcp-wait"); /* under --replay there is no socket: the poller's log says when */
  ET->now->fd = i >= 0 && i < EB_SH.nsocks && EB_SH.socks[i].fd >= 0 ? EB_SH.socks[i].fd : 0;
  ET->now->writes = EB_TRUTHY(writes) && ET->now->fd > 0;
  eb_task_wait(ET_OUTSIDE, 0);
  return EB_NIL;
}
static int eb_sock_later(void) { return errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR || errno == ECONNABORTED; }
static void eb_sock_error(const char *what, int why) {
  char m[200];
  snprintf(m, sizeof m, "%s: %s", what, strerror(why)), eb_trap(m);
}
static V eb_tcp_accept(V s) {
  int one = 1, fd = accept(eb_sock_fd(s, "tcp-accept"), 0, 0);
  if (fd < 0 && eb_sock_later()) return EB_FALSE;
  if (fd < 0) eb_sock_error("tcp-accept", errno);
  fcntl(fd, F_SETFL, O_NONBLOCK), fcntl(fd, F_SETFD, FD_CLOEXEC);
  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
  return eb_sock_new(fd);
}
static V eb_tcp_read(V s) {
  char buf[65536];
  ssize_t k = recv(eb_sock_fd(s, "tcp-read"), buf, sizeof buf, 0);
  if (k < 0 && eb_sock_later()) return EB_FALSE;
  if (k < 0) eb_sock_error("tcp-read", errno);
  return eb_string(buf, (long)k);
}
static V eb_tcp_write(V s, V text, V from) {
  if (!eb_kind_is(text, K_STR)) eb_trap("tcp-write: expected a string");
  long at = eb_ival(from, "tcp-write"), n = EB_STR_LEN(text);
  if (at < 0 || at > n) eb_trap("tcp-write: out of range");
  int fd = eb_sock_fd(s, "tcp-write"), why = 0;
  socklen_t l = sizeof why;
  if (at == 0 && getsockopt(fd, SOL_SOCKET, SO_ERROR, &why, &l) == 0 && why) eb_sock_error("tcp-connect", why);
  ssize_t k = send(fd, EB_STR_BYTES(text) + at, (size_t)(n - at), MSG_NOSIGNAL);
  if (k < 0 && (eb_sock_later() || errno == ENOTCONN)) return EB_FIX(0);
  if (k < 0 && (errno == EPIPE || errno == ECONNRESET)) return EB_FIX(-1);
  if (k < 0) eb_sock_error("tcp-write", errno);
  return EB_FIX(k);
}
static V eb_tcp_port(V s) {
  struct sockaddr_storage a;
  socklen_t n = sizeof a;
  if (getsockname(eb_sock_fd(s, "tcp-port"), (struct sockaddr *)&a, &n) != 0) eb_sock_error("tcp-port", errno);
  return EB_FIX(ntohs(a.ss_family == AF_INET6 ? ((struct sockaddr_in6 *)&a)->sin6_port : ((struct sockaddr_in *)&a)->sin_port));
}
static V eb_tcp_close(V s) {
  long i = eb_ival(s, "tcp-close");
  if (i >= 0 && i < EB_SH.nsocks && EB_SH.socks[i].fd >= 0) close(EB_SH.socks[i].fd), EB_SH.socks[i].fd = -1;
  return EB_NIL;
}

/* ------------------------------------------------------------- images */
/* An image (32, natively 66): a value written out as text, every object it
   reaches numbered, so sharing and cycles (a letrec's environment, a
   builder that holds its closures) survive. "ebimage1 N\n", the root, then
   N objects: P a d (a pair), V n x.. (a vector), R n x.. (a record, its
   tag first), M n k v.. (a map), BV n x.. and BM n k v.. (builders). An
   item: i<n>, n, t, f, s<len>:<name> (a symbol), "<len>:<bytes> (a string),
   @k (object k), p<len>:<name> (a primitive of prims, by name), G (the
   global environment), and with fork?, o<address in 16 hex digits>: an object older than
   the fork (par-map, 33), alive in the parent, which waits for the child.
   A host function (K_CLO, or a primitive prims doesn't have), or a builder
   the program made but with fork? (a par-map task's), is a resource:
   (c-image-dump v prims fork?) -> (#f . it); else (#t . #(text objects
   symbols module-names primitives generated-names)). */
static int eb_before_fork(V *p) { /* in the arena below the fork's top, or a unit's constants loaded before it */
  if (p >= eb_base && p < eb_fork_top) return 1;
  for (long i = 0; i < EB_SH.fork_pins; i += 2)
    if (p >= EB_SH.pins[i] && p < EB_SH.pins[i + 1]) return 1;
  return 0;
}
typedef struct { V *keys; long *vals; long cap, n; } eb_idmap;
static long *eb_idmap_slot(eb_idmap *m, V k) { /* k's value's place; 0 if absent and full */
  if (2 * (m->n + 1) > m->cap) {
    long cap = m->cap ? 2 * m->cap : 256;
    V *ks = calloc((size_t)cap, sizeof(V));
    long *vs = calloc((size_t)cap, sizeof(long));
    if (!ks || !vs) eb_trap("out of memory");
    for (long i = 0; i < m->cap; i++)
      if (m->keys[i]) {
        long j = (long)((m->keys[i] >> 3) * 0x9e3779b97f4a7c15UL >> 20) & (cap - 1);
        while (ks[j]) j = (j + 1) & (cap - 1);
        ks[j] = m->keys[i], vs[j] = m->vals[i];
      }
    free(m->keys), free(m->vals);
    m->keys = ks, m->vals = vs, m->cap = cap;
  }
  long j = (long)((k >> 3) * 0x9e3779b97f4a7c15UL >> 20) & (m->cap - 1);
  while (m->keys[j] && m->keys[j] != k) j = (j + 1) & (m->cap - 1);
  if (!m->keys[j]) m->keys[j] = k, m->vals[j] = -1, m->n++;
  return &m->vals[j];
}
typedef struct {
  eb_text t;
  eb_idmap ids, syms;
  V *objs;
  long nobjs, capobjs, nsyms, nnames, nprims, ngens;
  V prims, bad, genv, prim;
  int fork;
} eb_imager;
static void eb_img_bytes(eb_text *t, const char *tag, const char *s, long n) {
  char num[32];
  eb_text_puts(t, tag);
  eb_text_put(t, num, snprintf(num, sizeof num, "%ld:", n));
  eb_text_put(t, s, n);
}
static int eb_sym_has(const char *s, const char *part, int digits) { /* s has part, then (digits?) only digits */
  const char *p = strstr(s, part);
  if (!p) return 0;
  if (!digits) return 1;
  p += strlen(part);
  if (!*p) return 0;
  for (; *p; p++)
    if (*p < '0' || *p > '9') return 0;
  return 1;
}
static void eb_img_item(eb_imager *w, V v) {
  char num[40];
  eb_text *t = &w->t;
  if (w->bad) return;
  if (v == EB_NIL) eb_text_puts(t, " n");
  else if (v == EB_TRUE) eb_text_puts(t, " t");
  else if (v == EB_FALSE) eb_text_puts(t, " f");
  else if (eb_isbig(v)) { /* a bignum (99): I, then its digits */
    char *d = eb_big_text(v);
    eb_text_puts(t, " I");
    eb_text_puts(t, d);
    free(d);
  } else if (eb_isint(v)) eb_text_put(t, num, snprintf(num, sizeof num, " i%ld", eb_ival(v, "image")));
  else if (eb_isflt(v)) eb_text_put(t, num, snprintf(num, sizeof num, " d%016lx", (unsigned long)EB_OBJ(v)[1])); /* its bits (80) */
  else if (EB_ISSYM(v)) {
    const char *s = eb_sym_name(v);
    long *seen = eb_idmap_slot(&w->syms, v);
    if (*seen < 0) {
      *seen = 1;
      if (eb_sym_has(s, "\xc2\xb7q", 0)) w->nnames++;
      else if (eb_sym_has(s, "\xc2\xb7g", 1)) w->ngens++;
      else w->nsyms++;
    }
    eb_img_bytes(t, " s", s, (long)strlen(s));
  } else if (w->fork && EB_ISREF(v) && eb_before_fork(EB_REFOBJ(v)))
    eb_text_put(t, num, snprintf(num, sizeof num, " o%016lx", (unsigned long)v)); /* fixed width: sizes don't follow ASLR */
  else if (eb_kind_is(v, K_STR)) eb_img_bytes(t, " \"", EB_STR_BYTES(v), EB_STR_LEN(v));
  else if (eb_kind_is(v, K_CLO)) w->bad = v;
  else if (eb_kind_is(v, K_REC) && EB_OBJ(v)[1] == w->genv) eb_text_puts(t, " G");
  else if (eb_kind_is(v, K_REC) && EB_OBJ(v)[1] == w->prim && (EB_NSHOWN(EB_OBJ(v)) < 2 || eb_kind_is(EB_OBJ(v)[3], K_CLO))) { /* but one a library
      made of a function of its own (parallel.eb's) is an object as any other (149b) */
    V name = EB_NSHOWN(EB_OBJ(v)) > 1 ? EB_OBJ(v)[2] : EB_NIL;
    V *at = EB_ISSYM(name) ? eb_map_place(w->prims, name, "image") : 0;
    if (!at || *at != v) {
      if (EB_NSHOWN(EB_OBJ(v)) == 5 && eb_kind_is(EB_OBJ(v)[5], K_STR) && eb_service("package-reader", EB_OBJ(v)[5], EB_NIL, EB_NIL) != EB_FALSE)
        eb_img_bytes(t, " R", EB_STR_BYTES(EB_OBJ(v)[5]), EB_STR_LEN(EB_OBJ(v)[5])); /* a library's read-file, by its directory (149b) */
      else w->bad = v;
      return;
    }
    long *seen = eb_idmap_slot(&w->syms, v);
    if (*seen < 0) *seen = 1, w->nprims++;
    eb_img_bytes(t, " p", eb_sym_name(name), (long)strlen(eb_sym_name(name)));
  } else if (eb_kind_is(v, K_BLD) && (!eb_bld_of(v) || (!w->fork && eb_bld_of(v)->arena != 0)))
    w->bad = v; /* the program's builder is a resource, as stage 0's (but a par-map task's, 33; the evaluator's
                   own, arena 0, as a letrec's environment, go across); a frozen one has nothing */
  else {
    long *k = eb_idmap_slot(&w->ids, v);
    if (*k < 0) {
      if (w->nobjs == w->capobjs) {
        w->capobjs = w->capobjs ? 2 * w->capobjs : 256;
        w->objs = realloc(w->objs, (size_t)w->capobjs * sizeof(V));
        if (!w->objs) eb_trap("out of memory");
      }
      *k = w->nobjs;
      w->objs[w->nobjs++] = v;
    }
    eb_text_put(t, num, snprintf(num, sizeof num, " @%ld", *k));
  }
}
static void eb_img_table(eb_imager *w, V m, const char *tag) { /* a map's entries, in its keys' order */
  char num[40];
  eb_ents es = eb_map_entries(m, "image");
  eb_text_put(&w->t, num, snprintf(num, sizeof num, "%s %ld", tag, es.n));
  for (long i = 0; i < es.n; i++) eb_img_item(w, es.e[i].k), eb_img_item(w, es.e[i].v);
  free(es.e);
}
static V eb_image_dump(V v, V prims, V fork) {
  eb_imager w = {0};
  w.prims = prims, w.fork = EB_TRUTHY(fork);
  w.genv = eb_intern("genv"), w.prim = eb_intern("prim");
  eb_text body = {0};
  eb_img_item(&w, v); /* the root */
  for (long k = 0; k < w.nobjs && !w.bad; k++) {
    eb_text_puts(&w.t, "\n");
    V x = w.objs[k];
    char num[40];
    if (EB_ISRUN(x)) { /* a pair in a run: a pair in the image, as it was before 126 */
      eb_text_puts(&w.t, "P"), eb_img_item(&w, eb_pcar(x)), eb_img_item(&w, eb_pcdr(x));
      continue;
    }
    V *p = EB_OBJ(x);
    long kind = EB_KIND(p);
    if (kind == K_PAIR) eb_text_puts(&w.t, "P"), eb_img_item(&w, p[1]), eb_img_item(&w, p[2]);
    else if (kind == K_VEC || kind == K_REC) {
      long n = kind == K_REC ? eb_rec_n(x) : EB_NSHOWN(p);
      eb_text_put(&w.t, num, snprintf(num, sizeof num, "%c %ld", kind == K_VEC ? 'V' : 'R', n));
      for (long i = 0; i < n; i++) eb_img_item(&w, kind == K_REC ? eb_rec_at(x, i) : p[1 + i]);
    } else if (kind == K_MAP) {
      if (EB_MAP_INST(x) != EB_NIL) eb_trap("an image can't hold a map with its own key instance (94d)");
      eb_img_table(&w, x, "M");
    }
    else if (kind == K_BLD) {
      eb_bld *b = eb_bld_of(x);
      if (b->kind == B_VEC) {
        eb_text_put(&w.t, num, snprintf(num, sizeof num, "BV %ld", b->n));
        for (long i = 0; i < b->n; i++) eb_img_item(&w, b->slots[i]);
      } else if (b->kind == B_MAP) eb_img_table(&w, x, "BM");
      else {
        eb_text_puts(&w.t, "BS");
        eb_img_bytes(&w.t, " \"", b->bytes, b->n);
      }
    } else w.bad = x;
  }
  free(w.ids.keys), free(w.ids.vals), free(w.syms.keys), free(w.syms.vals), free(w.objs);
  if (w.bad) {
    free(w.t.s);
    return eb_cons(EB_FALSE, w.bad);
  }
  char head[64];
  eb_text_put(&body, head, snprintf(head, sizeof head, "ebimage1 %ld\n", w.nobjs));
  eb_text_put(&body, w.t.s, w.t.n);
  eb_text_puts(&body, "\n");
  free(w.t.s);
  V s = eb_string(body.s, body.n);
  free(body.s);
  V counts[6] = {s, EB_FIX(w.nobjs), EB_FIX(w.nsyms), EB_FIX(w.nnames), EB_FIX(w.nprims), EB_FIX(w.ngens)};
  return eb_cons(EB_TRUE, eb_vector(6, counts));
}
/* (c-image-load text prims genv fork? offset renames) -> (value . the
   largest name number ·gN it renamed): an image read back, its objects
   made anew, its generated names x·gN renamed x·g(N + offset), so it can't
   capture a name of this process, and a symbol renames maps given its name
   there (#f: none) */
typedef struct { const char *s; long i, n; V prims, genv; V *objs; long offset, top; V renames; } eb_unimager;
static void eb_unimg_bad(void) { eb_trap("image-load: not an image, or an image of another format"); }
static long eb_unimg_num(eb_unimager *r) {
  long sign = 1, n = 0;
  if (r->i < r->n && r->s[r->i] == '-') sign = -1, r->i++;
  if (r->i >= r->n || r->s[r->i] < '0' || r->s[r->i] > '9') eb_unimg_bad();
  while (r->i < r->n && r->s[r->i] >= '0' && r->s[r->i] <= '9') n = 10 * n + (r->s[r->i++] - '0');
  return sign * n;
}
static const char *eb_unimg_bytes(eb_unimager *r, long *len) {
  *len = eb_unimg_num(r);
  if (r->i >= r->n || r->s[r->i] != ':' || r->i + 1 + *len > r->n) eb_unimg_bad();
  const char *p = r->s + r->i + 1;
  r->i += 1 + *len;
  return p;
}
/* to the end of the line, stepping over each length-prefixed item (a
   string, a symbol, a primitive's name), whose bytes may hold a newline */
static void eb_unimg_skip_line(eb_unimager *r) {
  while (r->i < r->n && r->s[r->i] != '\n') {
    if (r->s[r->i] == ' ' && r->i + 1 < r->n && (r->s[r->i + 1] == '"' || r->s[r->i + 1] == 'p' || r->s[r->i + 1] == 's')) {
      long len;
      r->i += 2;
      eb_unimg_bytes(r, &len);
    } else
      r->i++;
  }
}
static V eb_unimg_item(eb_unimager *r) {
  if (r->i >= r->n || r->s[r->i] != ' ') eb_unimg_bad();
  char c = r->s[++r->i];
  r->i++;
  long len;
  const char *p;
  switch (c) {
  case 'n': return EB_NIL;
  case 't': return EB_TRUE;
  case 'f': return EB_FALSE;
  case 'G': return r->genv;
  case 'i': return eb_int(eb_unimg_num(r));
  case 'I': { /* a bignum (99) */
    long s = r->i;
    if (r->i < r->n && r->s[r->i] == '-') r->i++;
    while (r->i < r->n && r->s[r->i] >= '0' && r->s[r->i] <= '9') r->i++;
    if (r->i == s) eb_unimg_bad();
    return eb_big_of_text(r->s + s, r->i - s);
  }
  case 'd': { /* a float's bits (80) */
    if (r->i + 16 > r->n) eb_unimg_bad();
    char hex[17];
    memcpy(hex, r->s + r->i, 16), hex[16] = 0;
    r->i += 16;
    unsigned long bits = strtoul(hex, NULL, 16);
    double x;
    memcpy(&x, &bits, sizeof x);
    return eb_flt(x);
  }
  case 'o': {
    if (r->i + 16 > r->n) eb_unimg_bad();
    char hex[17];
    memcpy(hex, r->s + r->i, 16), hex[16] = 0;
    r->i += 16;
    return (V)strtoul(hex, 0, 16);
  }
  case '@': {
    long k = eb_unimg_num(r);
    if (!r->objs || k < 0) eb_unimg_bad();
    return r->objs[k];
  }
  case '"': p = eb_unimg_bytes(r, &len); return eb_string(p, len);
  case 'p': {
    p = eb_unimg_bytes(r, &len);
    char name[512];
    snprintf(name, sizeof name, "%.*s", (int)len, p);
    V *at = eb_map_place(r->prims, eb_intern(name), "image-load");
    if (!at) eb_trap("image-load: the image names a primitive this program doesn't have");
    return *at;
  }
  case 'R': { /* a library's read-file (149b) */
    p = eb_unimg_bytes(r, &len);
    V f = eb_service("package-reader", eb_string(p, len), EB_NIL, EB_NIL);
    if (f == EB_FALSE) eb_trap("image-load: the image reads files of a package");
    return f;
  }
  case 's': {
    p = eb_unimg_bytes(r, &len);
    char *name = malloc((size_t)len + 40);
    if (!name) eb_trap("out of memory");
    memcpy(name, p, (size_t)len), name[len] = 0;
    if (eb_sym_has(name, "\xc2\xb7g", 1)) { /* renamed: base·g(N + offset) */
      char *d = strstr(name, "\xc2\xb7g") + 3;
      long k = strtol(d, 0, 10);
      if (k > r->top) r->top = k;
      snprintf(d, 32, "%ld", k + r->offset);
    }
    V s = eb_intern(name);
    free(name);
    if (r->renames != EB_FALSE) { /* a name the parent has under another (par-map's content names) */
      V *at = eb_map_place(r->renames, s, "image-load");
      if (at) s = *at;
    }
    return s;
  }
  default: eb_unimg_bad();
  }
  return EB_NIL;
}
/* A map's entries are read with every other object's, but its trie is
   built after (94b): a key is hashed by its value, which must be whole,
   maps in it built first. pending[k] holds object k's entries until then. */
typedef struct { eb_ents *pending; char *state; V *objs; long n; V *by_addr; long *by_k; long nmaps; } eb_unmaps;
static void eb_unimg_build(eb_unmaps *u, long k);
static long eb_unimg_map_index(eb_unmaps *u, V v) { /* v's object number, if it is a map still to build; else -1 */
  long lo = 0, hi = u->nmaps - 1;
  while (lo <= hi) {
    long mid = (lo + hi) / 2;
    if (u->by_addr[mid] == v) return u->by_k[mid];
    if (u->by_addr[mid] < v) lo = mid + 1; else hi = mid - 1;
  }
  return -1;
}
static void eb_unimg_ready(eb_unmaps *u, V v) { /* build the maps v holds */
  while (eb_is_pair(v)) eb_unimg_ready(u, eb_pcar(v)), v = eb_pcdr(v);
  if (eb_kind_is(v, K_VEC) || eb_kind_is(v, K_REC))
    for (long i = 0, n = EB_NSHOWN(EB_OBJ(v)); i < n; i++) eb_unimg_ready(u, EB_OBJ(v)[1 + i]);
  else if (eb_kind_is(v, K_MAP) || eb_kind_is(v, K_BLD)) {
    long k = eb_unimg_map_index(u, v);
    if (k >= 0) eb_unimg_build(u, k);
  }
}
static void eb_unimg_build(eb_unmaps *u, long k) {
  if (u->state[k] != 1) return; /* 0: not a map, 2: built (or being built) */
  u->state[k] = 2;
  eb_ents *es = &u->pending[k];
  for (long i = 0; i < es->n; i++) eb_unimg_ready(u, es->e[i].k), eb_unimg_ready(u, es->e[i].v);
  V o = u->objs[k];
  if (eb_kind_is(o, K_MAP)) {
    V made = eb_map_of(es);
    EB_OBJ(o)[1] = EB_OBJ(made)[1], EB_OBJ(o)[2] = EB_OBJ(made)[2], EB_OBJ(o)[3] = EB_OBJ(made)[3];
  } else {
    for (long i = 0; i < es->n; i++) eb_map_set_x(o, es->e[i].k, es->e[i].v);
    free(es->e);
  }
  es->e = 0, es->n = 0;
}
static int eb_addr_cmp(const void *a, const void *b) {
  V x = ((const V *)a)[0], y = ((const V *)b)[0];
  return x < y ? -1 : x > y;
}
static V eb_image_load(long nargs, const V *xs) {
  if (nargs != 6 || !eb_kind_is(xs[0], K_STR))
    eb_trap("c-image-load: expected (c-image-load text prims genv fork? offset renames)");
  eb_unimager r = {EB_STR_BYTES(xs[0]), 0, EB_STR_LEN(xs[0]), xs[1], xs[2], 0, eb_ival(xs[4], "c-image-load"), 0, xs[5]};
  if (r.n < 9 || memcmp(r.s, "ebimage1 ", 9) != 0) eb_unimg_bad();
  r.i = 9;
  long n = eb_unimg_num(&r);
  if (n < 0 || r.i >= r.n || r.s[r.i] != '\n') eb_unimg_bad();
  long root = ++r.i;
  eb_unimg_skip_line(&r); /* the root's line, read last */
  long *at = malloc((size_t)(n ? n : 1) * sizeof(long));
  r.objs = calloc((size_t)(n ? n : 1), sizeof(V));
  if (!at || !r.objs) eb_trap("out of memory");
  /* first: every object made, its items not yet read (a later object may be named first) */
  for (long k = 0; k < n; k++) {
    if (r.i >= r.n || r.s[r.i] != '\n') eb_unimg_bad();
    r.i++;
    at[k] = r.i;
    char c0 = r.s[r.i], c1 = r.i + 1 < r.n ? r.s[r.i + 1] : 0;
    if (c0 == 'P') r.objs[k] = eb_cons(EB_NIL, EB_NIL);
    else if (c0 == 'B' && c1 == 'S') r.objs[k] = eb_bld_new(B_STR);
    else {
      r.i += c0 == 'B' ? 2 : 1;
      if (r.i >= r.n || r.s[r.i] != ' ') eb_unimg_bad();
      r.i++;
      long m = eb_unimg_num(&r);
      if (m < 0) eb_unimg_bad();
      if (c0 == 'V' || c0 == 'R') {
        V *p = eb_alloc(c0 == 'V' ? K_VEC : K_REC, 0, m);
        for (long i = 0; i < m; i++) p[1 + i] = EB_NIL;
        r.objs[k] = (V)p;
      } else if (c0 == 'M') r.objs[k] = eb_empty_map(); /* its trie made once its entries are read */
      else if (c0 == 'B' && c1 == 'V') r.objs[k] = eb_bld_new(B_VEC);
      else if (c0 == 'B' && c1 == 'M') r.objs[k] = eb_bld_new(B_MAP);
      else eb_unimg_bad();
    }
    eb_unimg_skip_line(&r);
  }
  /* then their items */
  eb_unmaps um = {calloc((size_t)n + 1, sizeof(eb_ents)), calloc((size_t)n + 1, 1), r.objs, n, 0, 0, 0};
  if (!um.pending || !um.state) eb_trap("out of memory");
  for (long k = 0; k < n; k++) {
    r.i = at[k];
    char c0 = r.s[r.i], c1 = r.s[r.i + 1];
    V o = r.objs[k];
    if (c0 == 'P') {
      r.i++;
      EB_OBJ(o)[1] = eb_unimg_item(&r);
      EB_OBJ(o)[2] = eb_unimg_item(&r);
      continue;
    }
    if (c0 == 'B' && c1 == 'S') {
      r.i += 2;
      if (r.i + 1 >= r.n || r.s[r.i] != ' ' || r.s[r.i + 1] != '"') eb_unimg_bad();
      r.i += 2;
      long len;
      const char *p = eb_unimg_bytes(&r, &len);
      eb_push(o, eb_string(p, len));
      continue;
    }
    r.i += c0 == 'B' ? 3 : 2;
    long m = eb_unimg_num(&r);
    for (long i = 0; i < m; i++) {
      if (c0 == 'V' || c0 == 'R') EB_OBJ(o)[1 + i] = eb_unimg_item(&r);
      else if (c0 == 'B' && c1 == 'V') eb_push(o, eb_unimg_item(&r));
      else {
        V key = eb_unimg_item(&r), val = eb_unimg_item(&r);
        eb_ents_add(&um.pending[k], key, val);
      }
    }
    if (c0 == 'M' || (c0 == 'B' && c1 == 'M')) um.state[k] = 1, um.nmaps++;
  }
  /* then the maps, each once what it holds is whole */
  um.by_addr = malloc((size_t)(2 * um.nmaps + 1) * sizeof(V));
  um.by_k = malloc((size_t)(um.nmaps + 1) * sizeof(long));
  if (!um.by_addr || !um.by_k) eb_trap("out of memory");
  for (long k = 0, j = 0; k < n; k++)
    if (um.state[k] == 1) um.by_addr[2 * j] = r.objs[k], um.by_addr[2 * j + 1] = (V)k, j++;
  qsort(um.by_addr, (size_t)um.nmaps, 2 * sizeof(V), eb_addr_cmp);
  for (long j = 0; j < um.nmaps; j++) um.by_k[j] = (long)um.by_addr[2 * j + 1], um.by_addr[j] = um.by_addr[2 * j];
  for (long k = 0; k < n; k++) eb_unimg_build(&um, k);
  free(um.pending), free(um.state), free(um.by_addr), free(um.by_k);
  r.i = root; /* the root: one item, on its own line */
  V v = eb_unimg_item(&r);
  free(at), free(r.objs);
  return eb_cons(v, EB_FIX(r.top));
}
/* (c-snapshot key text) (149): the text kept under key by this very program
   (its file: another build has others), in the cache's directory: with text
   #f, the one kept, or #f; else text is kept, whole or not at all, -> was it?
   What reads it isn't noted (eb_note_dep): it says what it was made from. */
static V eb_c_snapshot(V key, V text) {
  if (!eb_kind_is(key, K_STR) || !(text == EB_FALSE || eb_kind_is(text, K_STR))) eb_trap("c-snapshot: expected a key and a string or #f");
  const char *tmp = getenv("TMPDIR");
  struct stat st;
  char dir[512], path[600], part[640], id[200];
  if (stat("/proc/self/exe", &st) != 0) return EB_FALSE;
  long m = snprintf(id, sizeof id, "%ld %ld %ld %ld.%09ld\n", (long)st.st_dev, (long)st.st_ino, (long)st.st_size, (long)st.st_mtim.tv_sec, (long)st.st_mtim.tv_nsec);
  eb_text k = {0, 0, 0};
  eb_text_put(&k, id, m), eb_text_put(&k, EB_STR_BYTES(key), EB_STR_LEN(key));
  uint64_t d = eb_digest48((const unsigned char *)k.s, k.n);
  free(k.s);
  snprintf(dir, sizeof dir, "%s/eb-c-%ld", tmp && *tmp ? tmp : "/tmp", (long)getuid());
  snprintf(path, sizeof path, "%s/%012lx.snap", dir, (unsigned long)d);
  if (text == EB_FALSE) {
    int f = open(path, O_RDONLY);
    if (f < 0) return EB_FALSE;
    char *b = fstat(f, &st) == 0 && st.st_uid == getuid() ? malloc((size_t)st.st_size + 1) : 0;
    long n = 0;
    for (ssize_t r; b && n < st.st_size && (r = read(f, b + n, (size_t)(st.st_size - n))) > 0;) n += r;
    futimens(f, 0); /* used: the last to be pruned */
    close(f);
    V s = b && n == st.st_size ? eb_string(b, n) : EB_FALSE;
    free(b);
    return s;
  }
  mkdir(dir, 0700);
  snprintf(part, sizeof part, "%s.%ld.tmp", path, (long)getpid());
  int f = open(part, O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (f < 0) return EB_FALSE;
  long n = 0, all = EB_STR_LEN(text);
  for (ssize_t r; n < all && (r = write(f, EB_STR_BYTES(text) + n, (size_t)(all - n))) > 0;) n += r;
  if (close(f) != 0 || n != all || rename(part, path) != 0) {
    unlink(part);
    return EB_FALSE;
  }
  return EB_TRUE;
}
/* A unit's large constant (119): its image (hosted.eb's datum-init), read
   back at load. It holds no primitive and no generator's environment. */
static V eb_datum_image(const char *s, long n) {
  V xs[6] = {eb_string(s, n), EB_NIL, EB_NIL, EB_FALSE, EB_FIX(0), EB_FALSE};
  return eb_car(eb_image_load(6, xs));
}
/* (content-digest s) -> 12 hex digits, s's blake2b digest (content-hash's) */
static V eb_content_digest(V s) {
  if (!eb_kind_is(s, K_STR)) eb_trap("content-digest: expected a string");
  char hex[16];
  snprintf(hex, sizeof hex, "%012llx", (unsigned long long)eb_digest48((const unsigned char *)EB_STR_BYTES(s), EB_STR_LEN(s)));
  return eb_string(hex, 12);
}
static void eb_fork_child(void) { /* it has one thread and no tasks */
#ifndef EB_SHARED_UNIT
  eb_mem_thread();
#endif
  EB_SH.due = 0, ET = 0;
}
static void eb_fork_answer(int fd, V s) { /* and that is all it does */
  long len = eb_kind_is(s, K_STR) ? EB_STR_LEN(s) : 0;
  const char *b = len ? EB_STR_BYTES(s) : "";
  for (long k = 0; k < len;) {
    ssize_t w = write(fd, b + k, (size_t)(len - k));
    if (w <= 0) break;
    k += w;
  }
  _exit(0);
}
/* (task-fork f) -> the number of a process, as run's, that writes what
   (f), a string, is: its own heap is the copy fork gives it, so f sees what
   there is now (140b) */
static V eb_task_fork(V f) {
  eb_task_need(), eb_task_stopped();
  int p[2];
  fflush(stdout), fflush(stderr);
  if (pipe(p) != 0) eb_trap("apart: can't make a pipe");
  fcntl(p[0], F_SETFD, FD_CLOEXEC), fcntl(p[1], F_SETFD, FD_CLOEXEC);
  pid_t pid = fork();
  if (pid < 0) close(p[0]), close(p[1]), eb_trap("apart: can't fork");
  if (pid == 0) {
    eb_fork_child();
    close(p[0]);
    eb_fork_answer(p[1], EB_CALL0(f));
  }
  close(p[1]);
  ET->proc = eb_task_room(ET->proc, ET->nproc, &ET->capproc, sizeof *ET->proc);
  ET->proc[ET->nproc] = (eb_proc){pid, p[0], 0};
  return EB_FIX(ET->nproc++);
}
/* (c-fork-join n task) -> (what task 0 returned ... what task n-1 did): each
   (task i), a string, computed in a child process forked from this one
   (par-map, 33); a child's own heap is the copy fork gives it, so what it
   returns is an image (fork? above) */
static V eb_fork_join(V nv, V task) {
  long n = eb_ival(nv, "c-fork-join");
  if (n < 1 || n > 1024) eb_trap("c-fork-join: between 1 and 1024 workers");
  fflush(stdout), fflush(stderr);
  eb_fork_top = eb_top, EB_SH.fork_pins = EB_SH.npins;
  int *fds = malloc((size_t)n * sizeof(int));
  pid_t *pids = malloc((size_t)n * sizeof(pid_t));
  if (!fds || !pids) eb_trap("out of memory");
  for (long i = 0; i < n; i++) {
    int p[2];
    if (pipe(p) != 0) eb_trap("c-fork-join: can't make a pipe");
    pid_t pid = fork();
    if (pid < 0) eb_trap("c-fork-join: can't fork");
    if (pid == 0) { /* the worker: whatever happens, it ends here */
      eb_fork_child();
      close(p[0]);
      for (long j = 0; j < i; j++) close(fds[j]);
      eb_fork_answer(p[1], EB_CALL1(task, EB_FIX(i)));
    }
    close(p[1]);
    fds[i] = p[0], pids[i] = pid;
  }
  V *outs = malloc((size_t)n * sizeof(V));
  if (!outs) eb_trap("out of memory");
  eb_text t = {0};
  for (long i = 0; i < n; i++) {
    char buf[65536];
    ssize_t k;
    t.n = 0;
    while ((k = read(fds[i], buf, sizeof buf)) > 0) eb_text_put(&t, buf, k);
    close(fds[i]);
    waitpid(pids[i], 0, 0);
    outs[i] = eb_string(t.s ? t.s : "", t.n);
  }
  free(t.s);
  V r = EB_NIL;
  for (long i = n - 1; i >= 0; i--) r = eb_cons(outs[i], r);
  free(outs), free(fds), free(pids);
  return r;
}

/* ------------------------------------------------------------- arrays (139)
   lib/array.eb's elements are unboxed, in a string's bytes: kind 0 int64_t,
   1 double, 2 bool (a byte). An input is (data kind offset stride ...), the
   strides in elements, one for each axis of the shape it is read with, 0
   where it is stretched. A fused expression is a program for a stack of
   blocks of EB_AB elements: a number >= 100 pushes input n - 100, a smaller
   one is an operation. Whatever its operations, it is one pass over its
   inputs, and allocates its result alone. */
#define EB_AB 1024
#define EB_AMAX 32 /* inputs, axes, and blocks on the stack */
typedef struct {
  const char *p;
  int kind;
  int64_t at, step[EB_AMAX]; /* where it is, and by axis */
} eb_ain;
typedef struct {
  int rank, nin, nprog, prog[256];
  int64_t shape[EB_AMAX], n;
  eb_ain in[EB_AMAX];
} eb_afuse;
typedef union {
  int64_t i;
  double f;
} eb_cell;
#if defined __GNUC__ && !defined __clang__ && defined __x86_64__
#define EB_AFAST __attribute__((optimize("O3", "no-math-errno", "no-trapping-math"), target_clones("default", "avx2")))
#else
#define EB_AFAST
#endif
/* an element's bytes, by kind: i64, f64, bool, and (139a) u8, i32 and f32,
   which are storage: read, they are cells of 64 bits */
enum { AK_BOOL = 2, AK_U8, AK_I32, AK_F32 };
static long eb_asize(int kind) { return kind < AK_BOOL ? 8 : kind < AK_I32 ? 1 : 4; }
static long eb_list_ints(V xs, int64_t *out, long max, const char *who) {
  long n = 0;
  for (; xs != EB_NIL; xs = eb_cdr(xs)) {
    if (n == max) eb_trap("array: more than 32 axes or inputs, or 256 operations");
    out[n++] = eb_ival(eb_car(xs), who);
  }
  return n;
}
static void eb_afuse_read(eb_afuse *a, V prog, V inputs, V shape) {
  int64_t t[256];
  a->rank = (int)eb_list_ints(shape, a->shape, EB_AMAX, "array");
  a->n = 1;
  for (int d = 0; d < a->rank; d++) a->n *= a->shape[d];
  a->nprog = (int)eb_list_ints(prog, t, 256, "array");
  for (int k = 0; k < a->nprog; k++) a->prog[k] = (int)t[k];
  a->nin = 0;
  for (; inputs != EB_NIL; inputs = eb_cdr(inputs)) {
    if (a->nin == EB_AMAX) eb_trap("array: more than 32 inputs in one expression");
    eb_ain *x = &a->in[a->nin++];
    V v = eb_car(inputs), data = eb_car(v);
    v = eb_cdr(v);
    if (!eb_kind_is(data, K_STR)) eb_trap("array: its elements are a string's bytes");
    x->p = EB_STR_BYTES(data), x->kind = (int)eb_ival(eb_car(v), "array"), v = eb_cdr(v);
    x->at = eb_ival(eb_car(v), "array");
    if (eb_list_ints(eb_cdr(v), x->step, EB_AMAX, "array") != a->rank) eb_trap("array: a stride for each axis");
    int64_t lo = x->at, hi = x->at; /* every element it will read is in the string */
    for (int d = 0; d < a->rank; d++)
      if (a->shape[d] > 0) *(x->step[d] < 0 ? &lo : &hi) += x->step[d] * (a->shape[d] - 1);
    if (a->n > 0 && (lo < 0 || hi >= EB_STR_LEN(data) / eb_asize(x->kind))) eb_trap("array: an element outside its buffer");
  }
  if (a->rank == 0) a->rank = 1, a->shape[0] = 1; /* one element: an axis of 1 */
  for (int k = 0; k < a->nin && a->shape[0] == 1 && a->rank == 1; k++) a->in[k].step[0] = 0;
  /* axes that every input steps through as one are one */
  for (int d = a->rank - 2; d >= 0; d--) {
    int one = 1;
    for (int k = 0; k < a->nin; k++) one &= a->in[k].step[d] == a->in[k].step[d + 1] * a->shape[d + 1];
    if (!one) continue;
    a->shape[d] *= a->shape[d + 1], a->rank--;
    for (int k = 0; k < a->nin; k++) {
      a->in[k].step[d] = a->in[k].step[d + 1];
      for (int e = d + 1; e < a->rank; e++) a->in[k].step[e] = a->in[k].step[e + 1];
    }
    for (int e = d + 1; e < a->rank; e++) a->shape[e] = a->shape[e + 1];
  }
}
EB_AFAST static void eb_awiden(int kind, const char *restrict p, int64_t step, int64_t n, eb_cell *restrict t) {
  int64_t i;
  if (kind == AK_U8) {
    const uint8_t *q = (const uint8_t *)p;
    if (step == 1) for (i = 0; i < n; i++) t[i].i = q[i];
    else for (i = 0; i < n; i++) t[i].i = q[i * step];
  } else if (kind == AK_I32) {
    const int32_t *q = (const int32_t *)(const void *)p;
    if (step == 1) for (i = 0; i < n; i++) t[i].i = q[i];
    else for (i = 0; i < n; i++) t[i].i = q[i * step];
  } else {
    const float *q = (const float *)(const void *)p;
    if (step == 1) for (i = 0; i < n; i++) t[i].f = q[i];
    else for (i = 0; i < n; i++) t[i].f = q[i * step];
  }
}
static const eb_cell *eb_ablock_in(const eb_ain *x, int64_t at, int64_t step, int64_t n, eb_cell *t) {
  if (x->kind > AK_BOOL) return eb_awiden(x->kind, x->p + at * eb_asize(x->kind), step, n, t), t;
  if (x->kind == 2) {
    const char *p = x->p + at;
    for (int64_t i = 0; i < n; i++) t[i].i = p[i * step];
    return t;
  }
  const eb_cell *p = (const eb_cell *)x->p + at;
  if (step == 1) return p;
  if (step == 0) for (int64_t i = 0; i < n; i++) t[i] = p[0];
  else for (int64_t i = 0; i < n; i++) t[i] = p[i * step];
  return t;
}
enum { A_ADD, A_SUB, A_MUL, A_FADD, A_FSUB, A_FMUL, A_FDIV, A_IDIV, A_MOD, A_LT, A_LE, A_EQ, A_FLT, A_FLE, A_FEQ, A_NOT, A_AND,
       A_OR, A_NEG, A_FNEG, A_SQRT, A_EXP, A_LOG, A_SIN, A_COS, A_TAN, A_ATAN, A_FLOOR, A_CEIL, A_TRUNC, A_ROUND, A_ATAN2, A_POW,
       A_FLOAT, A_INT, A_SAME, A_FSAME, A_IF, A_LET, A_RATIO, A_FFLOOR, A_XOR, A_SHL, A_SAR, A_BNOT, A_IPOW, A_COPY = 50 }; /* A_COPY + k: the block k from the stack's bottom, again (139a) */
static void eb_aover(void) { eb_trap("array: integer overflow: an element is 64 bits"); }
/* the result may be an operand's own block, element on element: ivdep */
#define EB_AEACH(e) do { _Pragma("GCC ivdep") for (int64_t i = 0; i < n; i++) e; } while (0)
EB_AFAST static void eb_aop(int op, eb_cell *r, const eb_cell *a, const eb_cell *b, const eb_cell *c, int64_t n) {
  uint64_t bad = 0;
  switch (op) {
  case A_ADD: EB_AEACH(({ uint64_t s = (uint64_t)a[i].i + (uint64_t)b[i].i; bad |= (s ^ (uint64_t)a[i].i) & (s ^ (uint64_t)b[i].i); r[i].i = (int64_t)s; })); break;
  case A_SUB: EB_AEACH(({ uint64_t s = (uint64_t)a[i].i - (uint64_t)b[i].i; bad |= ((uint64_t)a[i].i ^ (uint64_t)b[i].i) & (s ^ (uint64_t)a[i].i); r[i].i = (int64_t)s; })); break;
  case A_MUL: EB_AEACH(if (__builtin_mul_overflow(a[i].i, b[i].i, &r[i].i)) bad = (uint64_t)1 << 63); break;
  case A_NEG: EB_AEACH(({ bad |= a[i].i == INT64_MIN ? (uint64_t)1 << 63 : 0; r[i].i = (int64_t)(0 - (uint64_t)a[i].i); })); break;
  case A_IDIV:
  case A_MOD:
    for (int64_t i = 0; i < n; i++) { /* floors, as / and % do */
      int64_t x = a[i].i, y = b[i].i;
      if (y == 0) eb_trap("array: division by zero");
      if (y == -1) {
        if (op == A_IDIV && x == INT64_MIN) eb_aover();
        r[i].i = op == A_IDIV ? -x : 0;
        continue;
      }
      int64_t q = x / y, m = x % y;
      if (m != 0 && (m < 0) != (y < 0)) q--, m += y;
      r[i].i = op == A_IDIV ? q : m;
    }
    break;
  case A_FADD: EB_AEACH(r[i].f = a[i].f + b[i].f); break;
  case A_FSUB: EB_AEACH(r[i].f = a[i].f - b[i].f); break;
  case A_FMUL: EB_AEACH(r[i].f = a[i].f * b[i].f); break;
  case A_FDIV: EB_AEACH(r[i].f = a[i].f / b[i].f); break;
  case A_RATIO: /* .ella's / of integers, and // of floats (147) */
    for (int64_t i = 0; i < n; i++) {
      if (b[i].i == 0) eb_trap("array: division by zero");
      r[i].f = eb_ratio(a[i].i, b[i].i);
    }
    break;
  case A_FFLOOR:
    for (int64_t i = 0; i < n; i++) {
      if (b[i].f == 0) eb_trap("array: division by zero");
      double q = eb_floor_ratio(a[i].f, b[i].f);
      if (!(q >= -9223372036854775808.0 && q < 9223372036854775808.0)) eb_trap("array: //: out of the range of an element");
      r[i].i = (int64_t)q;
    }
    break;
  case A_FNEG: EB_AEACH(r[i].f = -a[i].f); break;
  case A_LT: EB_AEACH(r[i].i = a[i].i < b[i].i); break;
  case A_LE: EB_AEACH(r[i].i = a[i].i <= b[i].i); break;
  case A_EQ: EB_AEACH(r[i].i = a[i].i == b[i].i); break;
  case A_FLT: EB_AEACH(r[i].i = a[i].f < b[i].f); break;
  case A_FLE: EB_AEACH(r[i].i = a[i].f <= b[i].f); break;
  case A_FEQ: EB_AEACH(r[i].i = a[i].f == b[i].f); break;
  case A_SAME: EB_AEACH(r[i].i = a[i].i == b[i].i); break;
  case A_FSAME: EB_AEACH(r[i].i = (a[i].i == b[i].i) | ((a[i].f != a[i].f) & (b[i].f != b[i].f))); break;
  case A_NOT: EB_AEACH(r[i].i = !a[i].i); break;
  case A_AND: EB_AEACH(r[i].i = a[i].i & b[i].i); break;
  case A_OR: EB_AEACH(r[i].i = a[i].i | b[i].i); break;
  case A_XOR: EB_AEACH(r[i].i = a[i].i ^ b[i].i); break; /* bits (133c): & and | are A_AND's and A_OR's */
  case A_BNOT: EB_AEACH(r[i].i = ~a[i].i); break;
  case A_SHL:
  case A_SAR:
    for (int64_t i = 0; i < n; i++) bad |= (uint64_t)b[i].i & ~(uint64_t)63;
    if (bad) eb_trap("array: a shift is by 0 to 63 bits");
    if (op == A_SHL) EB_AEACH(r[i].i = (int64_t)((uint64_t)a[i].i << b[i].i));
    else EB_AEACH(r[i].i = a[i].i >> b[i].i);
    break;
  case A_IPOW: /* ** of integers (151b) */
    for (int64_t i = 0; i < n; i++) {
      int64_t x = a[i].i, y = b[i].i, z = 1;
      if (y < 0) eb_trap("array: ** of integers takes a power of 0 or more: a float's may be less");
      for (;;) {
        if ((y & 1) && __builtin_mul_overflow(z, x, &z)) eb_aover();
        if (!(y >>= 1)) break;
        if (__builtin_mul_overflow(x, x, &x)) eb_aover();
      }
      r[i].i = z;
    }
    break;
  case A_SQRT: EB_AEACH(r[i].f = sqrt(a[i].f)); break;
  case A_EXP: EB_AEACH(r[i].f = exp(a[i].f)); break;
  case A_LOG: EB_AEACH(r[i].f = log(a[i].f)); break;
  case A_SIN: EB_AEACH(r[i].f = sin(a[i].f)); break;
  case A_COS: EB_AEACH(r[i].f = cos(a[i].f)); break;
  case A_TAN: EB_AEACH(r[i].f = tan(a[i].f)); break;
  case A_ATAN: EB_AEACH(r[i].f = atan(a[i].f)); break;
  case A_FLOOR: EB_AEACH(r[i].f = floor(a[i].f)); break;
  case A_CEIL: EB_AEACH(r[i].f = ceil(a[i].f)); break;
  case A_TRUNC: EB_AEACH(r[i].f = trunc(a[i].f)); break;
  case A_ROUND: EB_AEACH(r[i].f = rint(a[i].f)); break;
  case A_ATAN2: EB_AEACH(r[i].f = atan2(a[i].f, b[i].f)); break;
  case A_POW: EB_AEACH(r[i].f = pow(a[i].f, b[i].f)); break;
  case A_FLOAT: EB_AEACH(r[i].f = (double)a[i].i); break;
  case A_INT:
    for (int64_t i = 0; i < n; i++) {
      if (!(a[i].f >= -9223372036854775808.0 && a[i].f < 9223372036854775808.0)) eb_trap("array: float->int: out of the range of an element");
      r[i].i = (int64_t)a[i].f;
    }
    break;
  case A_LET: memcpy(r, b, (size_t)n * sizeof *r); break; /* what was computed with a, without it */
  case A_IF: EB_AEACH(r[i] = a[i].i ? b[i] : c[i]); break;
  default: eb_trap("array: no such operation");
  }
  if (bad >> 63) eb_aover();
}
static int eb_aarity(int op) {
  return op == A_IF ? 3 : (op == A_NOT || (op >= A_NEG && op <= A_ROUND) || op == A_BNOT || op == A_FLOAT || op == A_INT) ? 1 : 2;
}
/* n elements of the program from at (the inputs' places) along the last
   axis; the result is where it says, out if it can be */
/* n cells as elements of a kind that isn't 64 bits: an integer must fit, a
   float is rounded to the f32 nearest */
EB_AFAST static int eb_anarrow(int kind, char *restrict o, const eb_cell *restrict r, int64_t n) {
  int64_t i;
  uint64_t bad = 0;
  if (kind == AK_BOOL) for (i = 0; i < n; i++) o[i] = (char)r[i].i;
  else if (kind == AK_U8) for (i = 0; i < n; i++) bad |= (uint64_t)r[i].i & ~(uint64_t)255, o[i] = (char)(uint8_t)r[i].i;
  else if (kind == AK_I32) {
    int32_t *q = (int32_t *)(void *)o;
    for (i = 0; i < n; i++) bad |= (uint64_t)(r[i].i ^ (int64_t)(int32_t)r[i].i), q[i] = (int32_t)r[i].i;
  } else {
    float *q = (float *)(void *)o;
    for (i = 0; i < n; i++) q[i] = (float)r[i].f;
  }
  return bad != 0;
}
static void eb_aput(int kind, char *o, const eb_cell *r, int64_t n) {
  if (!eb_anarrow(kind, o, r, n)) return;
  for (int64_t i = 0;; i++) {
    int64_t x = r[i].i;
    if (kind == AK_U8 ? x >= 0 && x <= 255 : x == (int32_t)x) continue;
    char m[80];
    snprintf(m, sizeof m, "array: %ld is out of %s range", (long)x, kind == AK_U8 ? "u8" : "i32");
    eb_trap(m);
  }
}
static const eb_cell *eb_ablock(const eb_afuse *a, const int64_t *at, int64_t from, int64_t n, eb_cell (*t)[EB_AB], eb_cell *out) {
  const eb_cell *s[EB_AMAX + 4];
  int top = 0, d = a->rank - 1;
  for (int k = 0; k < a->nprog; k++) {
    int op = a->prog[k];
    if (op >= 100) {
      if (top == EB_AMAX) eb_trap("array: an expression too deep");
      const eb_ain *x = &a->in[op - 100];
      s[top] = eb_ablock_in(x, at[op - 100] + from * x->step[d], x->step[d], n, t[top]), top++;
      continue;
    }
    if (op >= A_COPY) {
      if (op - A_COPY >= top || top == EB_AMAX) eb_trap("array: an expression too deep");
      s[top] = s[op - A_COPY], top++;
      continue;
    }
    int m = eb_aarity(op);
    top -= m;
    eb_cell *r = k == a->nprog - 1 && out ? out : t[top];
    eb_aop(op, r, s[top], m > 1 ? s[top + 1] : 0, m > 2 ? s[top + 2] : 0, n);
    s[top++] = r;
  }
  return s[0];
}
static V eb_abuf(int64_t n, int kind) { /* a string of n elements, not yet written */
  if (n > INT64_MAX / 16) eb_trap("array: too large");
  long z = n * eb_asize(kind);
  V *p = eb_alloc(K_STR, 1 + (z + 8) / 8, 0);
  p[1] = (V)z, ((char *)(p + 2))[z] = 0;
  return (V)p;
}
/* f(run of the last axis) for each: the places of the inputs, stepped */
#define EB_AROWS(a, at, row) \
  int64_t at[EB_AMAX], eb_ix[EB_AMAX] = {0}; \
  for (int k = 0; k < (a)->nin; k++) at[k] = (a)->in[k].at; \
  for (int64_t row = 0, eb_rows = (a)->n ? (a)->n / (a)->shape[(a)->rank - 1] : 0; row < eb_rows; row++, eb_anext(a, at, eb_ix))
static void eb_anext(const eb_afuse *a, int64_t *at, int64_t *ix) {
  for (int d = a->rank - 2; d >= 0; d--) {
    for (int k = 0; k < a->nin; k++) at[k] += a->in[k].step[d];
    if (++ix[d] < a->shape[d]) return;
    for (int k = 0; k < a->nin; k++) at[k] -= a->in[k].step[d] * a->shape[d];
    ix[d] = 0;
  }
}
static eb_cell eb_afirst(int op, int flt);
static void eb_afold(int op, int flt, eb_cell *r, const eb_cell *p, int64_t n);
/* The blocks lo .. hi of an expression's loop, each row's one after another:
   a large one's go to the threads of 138 (139b), each run from the places
   its first row has. */
typedef struct {
  const eb_afuse *a;
  char *o;
  int kind, op, flt; /* a reduction's, whose blocks each have a result in o */
} eb_afused;
static int64_t eb_aper(const eb_afuse *a) { return (a->shape[a->rank - 1] + EB_AB - 1) / EB_AB; }
static void eb_afuse_run(const eb_afused *f, int64_t lo, int64_t hi) {
  const eb_afuse *a = f->a;
  eb_cell t[EB_AMAX + 1][EB_AB];
  int64_t at[EB_AMAX], ix[EB_AMAX] = {0}, m = a->shape[a->rank - 1], per = eb_aper(a), row = lo / per, i = lo % per * EB_AB;
  char *o = f->op < 0 ? f->o + (row * m + i) * eb_asize(f->kind) : f->o + lo * (int64_t)sizeof(eb_cell);
  for (int k = 0; k < a->nin; k++) at[k] = a->in[k].at;
  for (int d = a->rank - 2; d >= 0; d--) {
    ix[d] = row % a->shape[d], row /= a->shape[d];
    for (int k = 0; k < a->nin; k++) at[k] += ix[d] * a->in[k].step[d];
  }
  for (int64_t b = lo; b < hi; b++) {
    int64_t n = m - i < EB_AB ? m - i : EB_AB;
    if (f->op >= 0) {
      eb_cell r = eb_afirst(f->op, f->flt);
      eb_afold(f->op, f->flt, &r, eb_ablock(a, at, i, n, t, 0), n);
      memcpy(o, &r, sizeof r), o += sizeof r;
    } else {
      const eb_cell *r = eb_ablock(a, at, i, n, t, f->kind >= 2 ? 0 : (eb_cell *)(void *)o);
      if (f->kind >= 2) eb_aput(f->kind, o, r, n);
      else if ((const char *)r != o) memcpy(o, r, (size_t)n * sizeof *r);
      o += n * eb_asize(f->kind);
    }
    if ((i += n) >= m) i = 0, eb_anext(a, at, ix);
  }
}
static const char *eb_afuse_chunk(void *ctx, int64_t lo, int64_t hi) {
  jmp_buf jb;
  const char *volatile what = 0;
  eb_achunk = &jb;
  if (setjmp(jb)) what = eb_awhat;
  else eb_afuse_run(ctx, lo, hi);
  eb_achunk = 0;
  return what;
}
static void eb_afuse_all(const eb_afused *f) {
  const eb_afuse *a = f->a;
  int64_t m = a->shape[a->rank - 1], blocks = a->n ? a->n / m * eb_aper(a) : 0;
  double work = (double)a->n * a->nprog;
  if (work < 400000) { if (blocks) eb_afuse_run(f, 0, blocks); return; }
  int64_t grain = 65536 / ((m < EB_AB ? m : EB_AB) * a->nprog) + 1;
  const char *what = eb_kh_par(eb_afuse_chunk, (void *)(uintptr_t)f, blocks, grain);
  if (what) eb_trap(what);
}
/* (array-fuse prog inputs shape kind) -> the elements, row by row, a string */
static V eb_array_fuse(V prog, V inputs, V shape, V kindv) {
  eb_afuse a;
  int kind = (int)eb_ival(kindv, "array");
  eb_afuse_read(&a, prog, inputs, shape);
  V out = eb_abuf(a.n, kind); /* allocating never collects: the inputs stay where they are */
  eb_afuse_all(&(eb_afused){&a, (char *)EB_STR_BYTES(out), kind, -1, 0});
  return out;
}
/* Reductions: op 0 sum, 1 product, 2 least, 3 greatest, 4 all, 5 any. A
   float's sum has an order that is its meaning (81): along the last axis (or
   of every element, row by row) in blocks of EB_AB, each by 8 lanes, element
   k in lane k mod 8, the lanes added in pairs; then the blocks in order. */
EB_AFAST static double eb_asum_block(const eb_cell *p, int64_t n) {
  double s[8] = {0};
  int64_t i = 0;
  for (; i + 8 <= n; i += 8)
    for (int k = 0; k < 8; k++) s[k] += p[i + k].f;
  for (; i < n; i++) s[i & 7] += p[i].f;
  return ((s[0] + s[1]) + (s[2] + s[3])) + ((s[4] + s[5]) + (s[6] + s[7]));
}
static eb_cell eb_afirst(int op, int flt) {
  eb_cell z;
  if (flt) z.f = op == 0 ? 0.0 : op == 1 ? 1.0 : op == 2 ? INFINITY : -INFINITY;
  else z.i = op == 0 || op == 5 || op > 6 ? 0 : op == 6 ? -1 : op == 1 || op == 4 ? 1 : op == 2 ? INT64_MAX : INT64_MIN;
  return z;
}
/* r[i] = r[i] op p[i] */
EB_AFAST static void eb_ajoin(int op, int flt, eb_cell *restrict r, const eb_cell *restrict p, int64_t n) {
  int64_t i;
  if (op < 2) { eb_aop(flt ? (op ? A_FMUL : A_FADD) : (op ? A_MUL : A_ADD), r, r, p, 0, n); return; }
  if (op == 4 || op == 6) for (i = 0; i < n; i++) r[i].i &= p[i].i; /* 6, 7 and 8: of bits (133c) */
  else if (op == 8) for (i = 0; i < n; i++) r[i].i ^= p[i].i;
  else if (op == 5 || op == 7) for (i = 0; i < n; i++) r[i].i |= p[i].i;
  else if (flt && op == 2) for (i = 0; i < n; i++) r[i].f = (p[i].f < r[i].f) | (p[i].f != p[i].f) ? p[i].f : r[i].f;
  else if (flt) for (i = 0; i < n; i++) r[i].f = (p[i].f > r[i].f) | (p[i].f != p[i].f) ? p[i].f : r[i].f;
  else if (op == 2) for (i = 0; i < n; i++) r[i].i = p[i].i < r[i].i ? p[i].i : r[i].i;
  else for (i = 0; i < n; i++) r[i].i = p[i].i > r[i].i ? p[i].i : r[i].i;
}
/* the greatest of sign * p[i], n a multiple of 16 and not 0, or a NaN if one is */
typedef double eb_av4 __attribute__((vector_size(32), aligned(8), may_alias));
typedef int64_t eb_aw4 __attribute__((vector_size(32)));
EB_AFAST static double eb_amost(const eb_cell *p, int64_t n, double sign) {
  eb_av4 m[4], s = {sign, sign, sign, sign};
  eb_aw4 odd = {0};
  for (int k = 0; k < 4; k++) m[k] = s * *(const eb_av4 *)(p + 4 * k);
  for (int64_t i = 0; i < n; i += 16)
    for (int k = 0; k < 4; k++) {
      eb_av4 x = s * *(const eb_av4 *)(p + i + 4 * k);
      eb_aw4 c = x > m[k];
      m[k] = (eb_av4)(((eb_aw4)x & c) | ((eb_aw4)m[k] & ~c));
      odd |= x != x;
    }
  double r = m[0][0];
  for (int k = 1; k < 16; k++)
    if (m[k / 4][k % 4] > r) r = m[k / 4][k % 4];
  return odd[0] | odd[1] | odd[2] | odd[3] ? NAN : r;
}
static void eb_afold(int op, int flt, eb_cell *r, const eb_cell *p, int64_t n) {
  if (op == 0 && flt) { r->f += eb_asum_block(p, n); return; }
  if (op == 0) { /* its partial sums may pass 64 bits, if it doesn't */
    __int128 s = r->i;
    for (int64_t i = 0; i < n; i++) s += p[i].i;
    if (s > INT64_MAX || s < INT64_MIN) eb_aover();
    r->i = (int64_t)s;
    return;
  }
  int64_t i = 0;
  if (flt && (op == 2 || op == 3) && n >= 16) {
    double sign = op == 2 ? -1.0 : 1.0;
    eb_cell m;
    m.f = sign * eb_amost(p, n & ~(int64_t)15, sign);
    eb_ajoin(op, flt, r, &m, 1);
    i = n & ~(int64_t)15;
  } else if (op > 1 && n >= 512) { /* in any order the least, the greatest, all and any are the same */
    eb_cell w[256];
    memcpy(w, p, sizeof w);
    for (i = 256; i + 256 <= n; i += 256) eb_ajoin(op, flt, w, p + i, 256);
    for (int k = 0; k < 256; k++) eb_ajoin(op, flt, r, w + k, 1);
  }
  for (; i < n; i++) eb_ajoin(op, flt, r, p + i, 1);
}
/* (array-reduce op flt prog inputs shape inner kind) -> the elements: the
   shape's last axis reduced if inner is 1, its first if 0, all of it if 2 */
static V eb_array_reduce(long nargs, const V *xs) {
  if (nargs != 7) eb_trap("array-reduce: 7 arguments");
  eb_afuse a;
  eb_cell t[EB_AMAX + 1][EB_AB];
  int op = (int)eb_ival(xs[0], "array"), flt = EB_TRUTHY(xs[1]), inner = (int)eb_ival(xs[5], "array"), kind = (int)eb_ival(xs[6], "array");
  int64_t shape[EB_AMAX], first = 1, rest = 1;
  long rank = eb_list_ints(xs[4], shape, EB_AMAX, "array");
  for (long d = 0; d < rank; d++)
    if (inner == 2 || d == (inner ? rank - 1 : 0)) first *= shape[d];
    else rest *= shape[d];
  eb_cell line[EB_AB]; /* a block of a line, which rows of the inputs may give in parts */
  eb_afuse_read(&a, xs[2], xs[3], xs[4]);
  eb_cell *r = malloc((size_t)(rest ? rest : 1) * sizeof *r);
  if (!r) eb_trap("out of memory");
  for (int64_t i = 0; i < rest; i++) r[i] = eb_afirst(op, flt);
  int64_t m = a.shape[a.rank - 1], done = 0; /* elements so far: which result, and how far along it */
  /* of everything, by whole blocks: over threads, the blocks' results then joined in order (139b); an i64's sum may pass 64 bits on the way, and is in order */
  if (inner == 2 && (a.rank == 1 || m % EB_AB == 0) && (op > 1 || (op == 0 && flt)) && (double)a.n * a.nprog >= 400000) {
    int64_t blocks = a.n / m * eb_aper(&a);
    eb_cell *part = malloc((size_t)blocks * sizeof *part);
    if (!part) eb_trap("out of memory");
    eb_afuse_all(&(eb_afused){&a, (char *)part, 0, op, flt});
    for (int64_t b = 0; b < blocks; b++)
      if (op == 0) r[0].f += part[b].f;
      else eb_ajoin(op, flt, r, part + b, 1);
    free(part);
    a.n = 0;
  }
  EB_AROWS(&a, at, row) {
    for (int64_t i = 0; i < m;) {
      int64_t n = m - i < EB_AB ? m - i : EB_AB, in = done % (inner ? first : rest);
      int64_t left = (inner ? first : rest) - in; /* a block ends where a line does, and at EB_AB along it */
      if (n > left) n = left;
      if (inner && n > EB_AB - in % EB_AB) n = EB_AB - in % EB_AB;
      const eb_cell *p = eb_ablock(&a, at, i, n, t, 0);
      if (inner) {
        int64_t k = in % EB_AB;
        if (n < EB_AB) memcpy(line + k, p, (size_t)n * sizeof *p);
        if (k + n == EB_AB || in + n == first) eb_afold(op, flt, &r[done / first], n < EB_AB ? line : p, k + n);
      } else eb_ajoin(op, flt, r + in, p, n);
      i += n, done += n;
    }
  }
  V out = eb_abuf(rest, kind);
  char *o = (char *)EB_STR_BYTES(out);
  if (kind >= 2) eb_aput(kind, o, r, rest);
  else memcpy(o, r, (size_t)rest * sizeof *r);
  free(r);
  return out;
}
/* (array-matmul (n m k) flt a b) -> the n by k elements of a, n by m, times
   b, m by k, both row by row: each the sum over m, in order from 0 */
EB_AFAST static void eb_axpy(double *restrict r, double x, const double *restrict p, int64_t n) {
  for (int64_t j = 0; j < n; j++) r[j] += x * p[j];
}
/* A product of floats, blocked as BLIS does: EB_MDEEP rows of b at a time,
   packed 12 columns side by side, and 4 rows of a against 12 columns of r in
   registers. Each element is still its sum over m in order: a block goes on
   from what the ones before it left in r. No fused multiply-add, whose
   rounding is another's. Rows go to the threads of 138. */
enum { EB_MCOLS = 12, EB_MROWS = 4, EB_MDEEP = 256 };
typedef struct {
  const double *a, *b, *packed;
  double *r;
  int64_t n, m, k, from, deep;
} eb_amul;
EB_AFAST static void eb_amul_4(const double *restrict a, int64_t m, const double *restrict q, int64_t deep, double *restrict r, int64_t k) {
  eb_av4 s[4][3];
  for (int i = 0; i < 4; i++)
    for (int c = 0; c < 3; c++) s[i][c] = *(const eb_av4 *)(r + i * k + 4 * c);
  for (int64_t l = 0; l < deep; l++, q += 12) {
    eb_av4 q0 = *(const eb_av4 *)q, q1 = *(const eb_av4 *)(q + 4), q2 = *(const eb_av4 *)(q + 8);
#pragma GCC unroll 4
    for (int i = 0; i < 4; i++) {
      double x = a[i * m + l];
      eb_av4 v = {x, x, x, x};
      s[i][0] += v * q0, s[i][1] += v * q1, s[i][2] += v * q2;
    }
  }
  for (int i = 0; i < 4; i++)
    for (int c = 0; c < 3; c++) *(eb_av4 *)(r + i * k + 4 * c) = s[i][c];
}
static const char *eb_amul_rows(void *ctx, int64_t lo, int64_t hi) {
  const eb_amul *p = ctx;
  for (int64_t j = 0; j < p->k; j += EB_MCOLS) {
    const double *q = p->packed + j * p->deep;
    int64_t w = p->k - j < EB_MCOLS ? p->k - j : EB_MCOLS;
    for (int64_t i = lo; i < hi; i += EB_MROWS) {
      const double *a = p->a + i * p->m + p->from;
      double *r = p->r + i * p->k + j;
      if (w == EB_MCOLS && i + EB_MROWS <= hi) { eb_amul_4(a, p->m, q, p->deep, r, p->k); continue; }
      int64_t h = hi - i < EB_MROWS ? hi - i : EB_MROWS; /* an edge: whole in room of its own */
      double part[EB_MROWS * EB_MCOLS] = {0}, rows[EB_MROWS * EB_MDEEP] = {0};
      for (int64_t x = 0; x < h; x++) memcpy(part + x * EB_MCOLS, r + x * p->k, (size_t)w * 8), memcpy(rows + x * EB_MDEEP, a + x * p->m, (size_t)p->deep * 8);
      eb_amul_4(rows, EB_MDEEP, q, p->deep, part, EB_MCOLS);
      for (int64_t x = 0; x < h; x++) memcpy(r + x * p->k, part + x * EB_MCOLS, (size_t)w * 8);
    }
  }
  return 0;
}
static V eb_array_matmul(V dims, V flt, V av, V bv) {
  int64_t d[3];
  if (eb_list_ints(dims, d, 3, "array") != 3) eb_trap("array-matmul: three sizes");
  int64_t n = d[0], m = d[1], k = d[2];
  if (!eb_kind_is(av, K_STR) || !eb_kind_is(bv, K_STR) || EB_STR_LEN(av) != n * m * 8 || EB_STR_LEN(bv) != m * k * 8)
    eb_trap("array-matmul: elements of the wrong size");
  V out = eb_abuf(n * k, 0);
  if (EB_TRUTHY(flt)) {
    eb_amul p = {(const double *)EB_STR_BYTES(av), (const double *)EB_STR_BYTES(bv), 0, (double *)EB_STR_BYTES(out), n, m, k, 0, 0};
    memset(p.r, 0, (size_t)(n * k) * 8);
    if (n < 4 || k < EB_MCOLS || m < 4) {
      for (int64_t j0 = 0; j0 < m; j0 += 64) /* 64 rows of b at a time stay in the cache; the order over m is the same */
        for (int64_t i = 0; i < n; i++)
          for (int64_t j = j0; j < m && j < j0 + 64; j++) eb_axpy(p.r + i * k, p.a[i * m + j], p.b + j * k, k);
      return out;
    }
    double *packed = 0;
    if (posix_memalign((void **)&packed, 64, (size_t)(EB_MDEEP * ((k + EB_MCOLS - 1) / EB_MCOLS) * EB_MCOLS) * sizeof *packed)) eb_trap("out of memory");
    p.packed = packed;
    for (p.from = 0; p.from < m; p.from += EB_MDEEP) {
      p.deep = m - p.from < EB_MDEEP ? m - p.from : EB_MDEEP;
      for (int64_t j = 0; j < k; j += EB_MCOLS) { /* b's rows from .. from + deep, 12 columns side by side */
        double *q = packed + j * p.deep;
        int64_t w = k - j < EB_MCOLS ? k - j : EB_MCOLS;
        for (int64_t l = 0; l < p.deep; l++)
          for (int64_t c = 0; c < EB_MCOLS; c++) q[l * EB_MCOLS + c] = c < w ? p.b[(p.from + l) * k + j + c] : 0.0;
      }
      int64_t rows = 24; /* a run for a thread */
      if ((double)n * (double)p.deep * (double)k < 200000.0) rows = n;
      eb_kh_par(eb_amul_rows, &p, n, rows);
    }
    free(packed);
    return out;
  }
  const int64_t *a = (const int64_t *)EB_STR_BYTES(av), *b = (const int64_t *)EB_STR_BYTES(bv);
  int64_t *r = (int64_t *)EB_STR_BYTES(out);
  for (int64_t i = 0; i < n; i++)
    for (int64_t j = 0; j < k; j++) {
      __int128 s = 0;
      for (int64_t q = 0; q < m; q++) s += (__int128)a[i * m + q] * b[q * k + j];
      if (s > INT64_MAX || s < INT64_MIN) eb_aover();
      r[i * k + j] = (int64_t)s;
    }
  return out;
}
/* (139b) of elements by position: (array-take kind data ix), those ix names,
   ix i64s; (array-put kind data ix xs), data with xs there; (array-order
   kind data n order?), rows of n sorted, the least first and NaNs last,
   equal ones as they were, or the place in its row each had; (array-scan
   op flt data n), rows of n 64-bit elements, each with those before it, op
   as array-reduce's 0 .. 3; (array-search flt row xs after?), for each of xs
   how many of a sorted row are less than it, or not greater. */
static int64_t eb_acount(V data, int kind) {
  if (!eb_kind_is(data, K_STR)) eb_trap("array: its elements are a string's bytes");
  return EB_STR_LEN(data) / eb_asize(kind);
}
static void eb_amove(char *restrict o, int64_t to, const char *restrict p, int64_t from, long z) {
  if (z == 8) ((int64_t *)(void *)o)[to] = ((const int64_t *)(const void *)p)[from];
  else if (z == 4) ((int32_t *)(void *)o)[to] = ((const int32_t *)(const void *)p)[from];
  else o[to] = p[from];
}
static V eb_array_take(V kindv, V data, V ixv) {
  int kind = (int)eb_ival(kindv, "array");
  int64_t have = eb_acount(data, kind), n = eb_acount(ixv, 0);
  V out = eb_abuf(n, kind);
  const int64_t *ix = (const int64_t *)EB_STR_BYTES(ixv);
  for (int64_t i = 0; i < n; i++) {
    if ((uint64_t)ix[i] >= (uint64_t)have) eb_trap("array: an element outside its buffer");
    eb_amove((char *)EB_STR_BYTES(out), i, EB_STR_BYTES(data), ix[i], eb_asize(kind));
  }
  return out;
}
static V eb_array_put(V kindv, V data, V ixv, V xs) {
  int kind = (int)eb_ival(kindv, "array");
  int64_t have = eb_acount(data, kind), n = eb_acount(ixv, 0);
  if (eb_acount(xs, kind) != n) eb_trap("array-put: a position for each element");
  V out = eb_abuf(have, kind);
  const int64_t *ix = (const int64_t *)EB_STR_BYTES(ixv);
  memcpy((char *)EB_STR_BYTES(out), EB_STR_BYTES(data), (size_t)(have * eb_asize(kind)));
  for (int64_t i = 0; i < n; i++) {
    if ((uint64_t)ix[i] >= (uint64_t)have) eb_trap("array: an element outside its buffer");
    eb_amove((char *)EB_STR_BYTES(out), ix[i], EB_STR_BYTES(xs), i, eb_asize(kind));
  }
  return out;
}
typedef struct {
  uint64_t key;
  int64_t at;
} eb_akey;
/* a number's place among all of its kind, as an unsigned one: -0.0 is 0.0, a NaN the last */
static uint64_t eb_arank(eb_cell x, int flt) {
  if (!flt) return (uint64_t)x.i ^ ((uint64_t)1 << 63);
  if (x.f != x.f) return UINT64_MAX;
  x.f += 0.0;
  return x.i < 0 ? ~(uint64_t)x.i : (uint64_t)x.i | ((uint64_t)1 << 63);
}
static void eb_asort(eb_akey *x, eb_akey *y, int64_t n) { /* by the bytes of the keys that differ, the lowest first */
  if (n < 64) {
    for (int64_t i = 1; i < n; i++) {
      eb_akey v = x[i];
      int64_t j = i;
      for (; j > 0 && x[j - 1].key > v.key; j--) x[j] = x[j - 1];
      x[j] = v;
    }
    return;
  }
  static _Thread_local int64_t count[8][256];
  memset(count, 0, sizeof count);
  for (int64_t i = 0; i < n; i++)
    for (int d = 0; d < 8; d++) count[d][x[i].key >> (8 * d) & 255]++;
  eb_akey *from = x, *to = y;
  for (int d = 0; d < 8; d++) {
    if (count[d][from[0].key >> (8 * d) & 255] == n) continue;
    int64_t sum = 0;
    for (int b = 0; b < 256; b++) { int64_t c = count[d][b]; count[d][b] = sum, sum += c; }
    for (int64_t i = 0; i < n; i++) to[count[d][from[i].key >> (8 * d) & 255]++] = from[i];
    eb_akey *t = from;
    from = to, to = t;
  }
  if (from != x) memcpy(x, from, (size_t)n * sizeof *x);
}
static V eb_array_order(V kindv, V data, V nv, V order) {
  int kind = (int)eb_ival(kindv, "array"), flt = kind == 1 || kind == AK_F32, places = EB_TRUTHY(order);
  int64_t have = eb_acount(data, kind), n = eb_ival(nv, "array");
  if (n < 1 ? have > 0 : have % n != 0) eb_trap("array-order: rows of one length");
  V out = eb_abuf(have, places ? 0 : kind);
  char *o = (char *)EB_STR_BYTES(out);
  const char *p = EB_STR_BYTES(data);
  if (have == 0) return out;
  eb_akey *x = malloc((size_t)n * 2 * sizeof *x);
  if (!x) eb_trap("out of memory");
  for (int64_t row = 0; row < have; row += n) {
    for (int64_t i = 0; i < n; i += 256) {
      eb_cell c[256];
      int64_t m = n - i < 256 ? n - i : 256;
      eb_ain in = {.p = p, .kind = kind};
      const eb_cell *q = eb_ablock_in(&in, row + i, 1, m, c);
      for (int64_t j = 0; j < m; j++) x[i + j].key = eb_arank(q[j], flt), x[i + j].at = i + j;
    }
    eb_asort(x, x + n, n);
    if (places) for (int64_t i = 0; i < n; i++) ((int64_t *)(void *)o)[row + i] = x[i].at;
    else for (int64_t i = 0; i < n; i++) eb_amove(o, row + i, p, row + x[i].at, eb_asize(kind));
  }
  free(x);
  return out;
}
static V eb_array_scan(V opv, V fltv, V data, V nv) {
  int op = (int)eb_ival(opv, "array"), flt = EB_TRUTHY(fltv);
  int64_t have = eb_acount(data, 0), n = eb_ival(nv, "array");
  if (op < 0 || op > 3 || (n < 1 ? have > 0 : have % n != 0)) eb_trap("array-scan: rows of one length, and an operation");
  V out = eb_abuf(have, 0);
  const eb_cell *p = (const eb_cell *)(const void *)EB_STR_BYTES(data);
  eb_cell *o = (eb_cell *)(void *)EB_STR_BYTES(out);
  for (int64_t row = 0; row < have; row += n) {
    eb_cell c = p[row];
    o[row] = c;
    if (op == 0 && flt) for (int64_t i = 1; i < n; i++) c.f += p[row + i].f, o[row + i] = c;
    else if (op == 0) for (int64_t i = 1; i < n; i++) { if (__builtin_add_overflow(c.i, p[row + i].i, &c.i)) eb_aover(); o[row + i] = c; }
    else for (int64_t i = 1; i < n; i++) eb_ajoin(op, flt, &c, p + row + i, 1), o[row + i] = c;
  }
  return out;
}
static V eb_array_search(V fltv, V row, V xs, V afterv) {
  int flt = EB_TRUTHY(fltv), after = EB_TRUTHY(afterv);
  int64_t n = eb_acount(row, 0), m = eb_acount(xs, 0);
  V out = eb_abuf(m, 0);
  const eb_cell *p = (const eb_cell *)(const void *)EB_STR_BYTES(row), *q = (const eb_cell *)(const void *)EB_STR_BYTES(xs);
  for (int64_t j = 0; j < m; j++) {
    uint64_t k = eb_arank(q[j], flt);
    int64_t lo = 0, len = n;
    while (len > 0) {
      int64_t half = len / 2;
      uint64_t v = eb_arank(p[lo + half], flt);
      if (after ? v <= k : v < k) lo += half + 1, len -= half + 1;
      else len = half;
    }
    ((int64_t *)(void *)EB_STR_BYTES(out))[j] = lo;
  }
  return out;
}
/* (array-pack kind xs) -> a list's or a vector's elements unboxed */
static V eb_array_pack(V kindv, V xs) {
  int kind = (int)eb_ival(kindv, "array");
  long n;
  const V *v = 0;
  if (eb_kind_is(xs, K_VEC)) v = eb_vec_view(xs, &n, "array");
  else n = eb_ival(eb_list_length(xs), "array");
  V out = eb_abuf(n, kind);
  char *o = (char *)EB_STR_BYTES(out);
  for (long i = 0; i < n; i++) {
    V x = v ? v[i] : eb_car(xs);
    if (!v) xs = eb_cdr(xs);
    if (kind == 0) {
      if (eb_isbig(x)) eb_aover();
      if (!eb_isint(x)) eb_trap_got("array: every element must be an integer, as the first is", x);
      ((int64_t *)o)[i] = eb_ival(x, "array");
    } else if (kind == 1) {
      if (!eb_isflt(x)) eb_trap_got("array: every element must be a float, as the first is", x);
      ((double *)o)[i] = eb_fval(x, "array");
    } else if (kind > AK_BOOL) { /* a u8 or an i32 in range, or a float rounded */
      eb_cell c;
      if (kind == AK_F32) {
        if (!eb_isflt(x)) eb_trap_got("array: every element must be a float, not", x);
        c.f = eb_fval(x, "array");
      } else {
        if (!eb_isint(x) || eb_isbig(x)) eb_trap_got("array: every element must be an integer of its kind, not", x);
        c.i = eb_ival(x, "array");
      }
      eb_aput(kind, o + i * eb_asize(kind), &c, 1);
    } else {
      if (x != EB_TRUE && x != EB_FALSE) eb_trap_got("array: every element must be a bool, as the first is", x);
      o[i] = x == EB_TRUE;
    }
  }
  return out;
}
/* (array-item kind data i) -> element i, a value */
static V eb_array_item(V kindv, V data, V iv) {
  int64_t kind = eb_ival(kindv, "array"), i = eb_ival(iv, "array");
  if (!eb_kind_is(data, K_STR) || i < 0 || i >= EB_STR_LEN(data) / eb_asize((int)kind)) eb_trap("array: an element outside its buffer");
  const char *p = EB_STR_BYTES(data);
  if (kind > AK_BOOL) {
    eb_cell c;
    eb_awiden((int)kind, p + i * eb_asize((int)kind), 1, 1, &c);
    return kind == AK_F32 ? eb_flt(c.f) : eb_int(c.i);
  }
  return kind == 0 ? eb_int(((const int64_t *)p)[i]) : kind == 1 ? eb_flt(((const double *)p)[i]) : p[i] ? EB_TRUE : EB_FALSE;
}

/* -------------------------------------------- arrays filled in place (153) */
/* What lib/vars.eb makes of var a = e where a[i] = x follows: e's elements
   copied once into storage only this var has, so a write is in place, and
   given back by var-array-done as an array (or a vector) with no copy. It is
   a vector builder of these slots; an array's storage is a string, as its
   data is, a vector's a vector builder. */
enum { VA_KIND, VA_SHAPE, VA_STRIDES, VA_DATA, VA_FROM, VA_DONE, VA_SLOTS };
static int eb_va_kind(V k) {
  static const char *const names[] = {"i64", "f64", "bool", "u8", "i32", "f32"};
  for (int i = 0; i < 6; i++)
    if (EB_ISSYM(k) && !strcmp(eb_sym_name(k), names[i])) return i;
  eb_trap("array: not a kind of element");
  return 0;
}
static int eb_is_ndarray(V x) {
  if (!eb_kind_is(x, K_REC) || eb_rec_n(x) != 6 || !EB_ISSYM(eb_rec_at(x, 0))) return 0;
  const char *t = eb_sym_name(eb_rec_at(x, 0));
  return eb_source_len(t) == 7 && !memcmp(t, "ndarray", 7);
}
static V eb_va_strides(V shape, int64_t *n) { /* row by row; n: the elements */
  if (shape == EB_NIL) return *n = 1, EB_NIL;
  V rest = eb_va_strides(eb_cdr(shape), n);
  V s = eb_cons(eb_int(*n), rest);
  *n *= eb_ival(eb_car(shape), "array");
  return s;
}
static char *eb_va_copy(char *o, const char *data, V shape, V strides, int64_t at, long z) {
  if (shape == EB_NIL) return memcpy(o, data + at * z, z), o + z;
  int64_t n = eb_ival(eb_car(shape), "array"), step = eb_ival(eb_car(strides), "array");
  if (step == 1 && eb_cdr(shape) == EB_NIL) return memcpy(o, data + at * z, n * z), o + n * z;
  for (int64_t i = 0; i < n; i++) o = eb_va_copy(o, data, eb_cdr(shape), eb_cdr(strides), at + i * step, z);
  return o;
}
static V eb_var_array(V x) {
  V s[VA_SLOTS];
  s[VA_FROM] = x, s[VA_DONE] = EB_FALSE;
  if (eb_kind_is(x, K_VEC)) {
    long n;
    eb_vec_view(x, &n, "var");
    s[VA_KIND] = EB_FIX(-1), s[VA_SHAPE] = eb_cons(eb_int(n), EB_NIL), s[VA_STRIDES] = eb_cons(EB_FIX(1), EB_NIL);
    s[VA_DATA] = eb_transient(x);
  } else if (eb_is_ndarray(x)) {
    int kind = eb_va_kind(eb_rec_at(x, 1));
    int64_t n;
    s[VA_KIND] = EB_FIX(kind), s[VA_SHAPE] = eb_rec_at(x, 2), s[VA_STRIDES] = eb_va_strides(s[VA_SHAPE], &n);
    s[VA_DATA] = eb_abuf(n, kind);
    if (n) eb_va_copy((char *)EB_STR_BYTES(s[VA_DATA]), EB_STR_BYTES(eb_rec_at(x, 5)), s[VA_SHAPE], eb_rec_at(x, 3), eb_ival(eb_rec_at(x, 4), "array"), eb_asize(kind));
  } else if (eb_kind_is(x, K_MAP)) eb_trap("m[k] = x, where m begins as a map that isn't written there: say so, var m: map[str, int] = ...");
  else eb_trap_got("a[i] = x fills an array or a vector: what the var a begins as is neither", x);
  return eb_transient(eb_vector(VA_SLOTS, s));
}
static void eb_va_one(int kind, char *o, V x) { /* x as an element at o */
  eb_cell c;
  if (kind == AK_BOOL) {
    if (x != EB_TRUE && x != EB_FALSE) eb_trap_got("a[i] = x: an array of 'bool holds bools", x);
    *o = x == EB_TRUE;
    return;
  }
  if (kind == 1 || kind == AK_F32) {
    if (!eb_isflt(x)) eb_trap_got("a[i] = x: an array of floats holds floats", x);
    c.f = eb_fval(x, "array");
  } else {
    if (!eb_isint(x) || eb_isbig(x)) eb_trap_got("a[i] = x: an array of integers holds integers of its kind", x);
    c.i = eb_ival(x, "array");
  }
  if (kind < 2) memcpy(o, &c, sizeof c);
  else eb_aput(kind, o, &c, 1);
}
#define EB_VA_AXES 16
static V *eb_va_slots(V a) {
  eb_bld *b = eb_bld_of(a);
  if (!b || b->kind != B_VEC || b->n != VA_SLOTS) eb_trap("var-array: not one");
  return b->slots;
}
static int64_t eb_va_step(V *s, V *shape, V *strides, V i) { /* index i along the next axis */
  if (*shape == EB_NIL || !eb_is_pair(*shape)) eb_trap("a[...]: more indices than the array has axes");
  if (!EB_ISFIX(i)) eb_trap_got("a[i] of an array that is being filled takes an integer for each axis", i);
  int64_t k = EB_UNFIX(i), n = eb_ival(eb_pcar(*shape), "array"), step = eb_ival(eb_pcar(*strides), "array");
  if (k < 0 || k >= n) {
    char m[96];
    if (s[VA_KIND] == EB_FIX(-1)) snprintf(m, sizeof m, "vector-ref: index %ld out of range for length %ld", (long)k, (long)n);
    else snprintf(m, sizeof m, "index %ld out of range for an axis of %ld", (long)k, (long)n);
    eb_trap(m);
  }
  *shape = eb_pcdr(*shape), *strides = eb_pcdr(*strides);
  return k * step;
}
/* A part of it (153b): what keys that are ranges or _, or fewer than the axes, choose: its shape and steps */
typedef struct { int n; int64_t at, size[EB_VA_AXES], step[EB_VA_AXES]; } eb_va_part;
static int eb_va_name(V x, const char *name) {
  const char *t;
  return EB_ISSYM(x) && (t = eb_sym_name(x), eb_source_len(t) == (long)strlen(name) && !memcmp(t, name, strlen(name)));
}
static int eb_va_parts(V i, V j) { /* is a key not an integer? */
  for (; eb_is_pair(i); i = eb_pcdr(i)) if (!EB_ISFIX(eb_pcar(i))) return 1;
  return (i != EB_NIL && !EB_ISFIX(i)) || (j != EB_UNSET && !EB_ISFIX(j));
}
static void eb_va_axis(eb_va_part *p, int64_t n, int64_t step) {
  if (p->n == EB_VA_AXES) eb_trap("a[...] of an array that is being filled: too many axes");
  p->size[p->n] = n, p->step[p->n++] = step;
}
static void eb_va_key(V *s, eb_va_part *p, V *shape, V *strides, V k) {
  if (EB_ISFIX(k)) { p->at += eb_va_step(s, shape, strides, k); return; }
  if (!eb_is_pair(*shape)) eb_trap("a[...]: more indices than the array has axes");
  int64_t n = eb_ival(eb_pcar(*shape), "array"), step = eb_ival(eb_pcar(*strides), "array"), lo = 0, hi = n, by = 1;
  if (eb_kind_is(k, K_REC) && eb_rec_n(k) == 4 && eb_va_name(eb_rec_at(k, 0), "index-span")) {
    V a = eb_rec_at(k, 1), b = eb_rec_at(k, 2);
    if (!eb_va_name(a, "_")) lo = eb_ival(a, "a range's first index");
    if (!eb_va_name(b, "_")) hi = eb_ival(b, "a range's end");
    by = eb_ival(eb_rec_at(k, 3), "a range's step");
    if (lo < 0 || lo > hi || hi > n || by < 1) {
      char m[120];
      snprintf(m, sizeof m, "index %ld..%ld out of range for an axis of %ld", (long)lo, (long)hi, (long)n);
      eb_trap(m);
    }
  } else if (!eb_va_name(k, "_")) eb_trap_got("a[i] of an array that is being filled takes integers, ranges and _", k);
  eb_va_axis(p, (hi - lo + by - 1) / by, by * step), p->at += lo * step;
  *shape = eb_pcdr(*shape), *strides = eb_pcdr(*strides);
}
static eb_va_part eb_va_chosen(V *s, V i, V j) {
  eb_va_part p = {0};
  V shape = s[VA_SHAPE], strides = s[VA_STRIDES];
  if (eb_is_pair(i)) for (; eb_is_pair(i); i = eb_pcdr(i)) eb_va_key(s, &p, &shape, &strides, eb_pcar(i));
  else if (i != EB_NIL) eb_va_key(s, &p, &shape, &strides, i);
  if (j != EB_UNSET) eb_va_key(s, &p, &shape, &strides, j);
  for (; eb_is_pair(shape); shape = eb_pcdr(shape), strides = eb_pcdr(strides))
    eb_va_axis(&p, eb_ival(eb_pcar(shape), "array"), eb_ival(eb_pcar(strides), "array"));
  return p;
}
static V eb_va_shape(const eb_va_part *p) {
  V s = EB_NIL;
  for (int i = p->n; i-- > 0;) s = eb_cons(eb_int(p->size[i]), s);
  return s;
}
static int64_t eb_va_count(const eb_va_part *p) {
  int64_t n = 1;
  for (int i = 0; i < p->n; i++) n *= p->size[i];
  return n;
}
/* z bytes for each element: from f, at its steps, into o, at o's */
static void eb_va_move(const eb_va_part *p, int d, char *o, const int64_t *ostep, const char *f, const int64_t *fstep, long z) {
  if (d == p->n) { memcpy(o, f, z); return; }
  if (d == p->n - 1 && ostep[d] == 1 && fstep[d] == 1) { memcpy(o, f, p->size[d] * z); return; }
  for (int64_t i = 0; i < p->size[d]; i++) eb_va_move(p, d + 1, o + i * ostep[d] * z, ostep, f + i * fstep[d] * z, fstep, z);
}
static V eb_va_part_get(V *s, V i, V j) { /* a[i], a[lo..hi, j] ...: a copy, an array of its own */
  eb_va_part p = eb_va_chosen(s, i, j);
  if (s[VA_KIND] == EB_FIX(-1)) {
    long n;
    const V *xs = eb_vec_view(s[VA_DATA], &n, "vector-ref");
    V r = EB_NIL;
    for (int64_t k = p.size[0]; k-- > 0;) r = eb_cons(xs[p.at + k * p.step[0]], r);
    return eb_list_to_vector(r);
  }
  int kind = (int)EB_UNFIX(s[VA_KIND]);
  int64_t n = eb_va_count(&p), m, row[EB_VA_AXES];
  for (int k = p.n; k-- > 0;) row[k] = k == p.n - 1 ? 1 : row[k + 1] * p.size[k + 1];
  V data = eb_abuf(n, kind), shape = eb_va_shape(&p);
  long z = eb_asize(kind);
  if (n) eb_va_move(&p, 0, (char *)EB_STR_BYTES(data), row, EB_STR_BYTES(s[VA_DATA]) + p.at * z, p.step, z);
  V r[6] = {eb_rec_at(s[VA_FROM], 0), eb_rec_at(s[VA_FROM], 1), shape, eb_va_strides(shape, &m), EB_FIX(0), data};
  return eb_make_record(6, r);
}
static int64_t eb_va_place(V *s, V i, V j) { /* i an index, or a list of them; j the second, or EB_UNSET */
  V shape = s[VA_SHAPE], strides = s[VA_STRIDES];
  int64_t at = 0;
  if (eb_is_pair(i)) for (; eb_is_pair(i); i = eb_pcdr(i)) at += eb_va_step(s, &shape, &strides, eb_pcar(i));
  else {
    at = eb_va_step(s, &shape, &strides, i);
    if (j != EB_UNSET) at += eb_va_step(s, &shape, &strides, j);
  }
  return shape == EB_NIL ? at : -1; /* -1: fewer than its axes */
}
static V eb_va_get(V a, V i, V j) {
  V *s = eb_va_slots(a);
  if (eb_va_parts(i, j)) return eb_va_part_get(s, i, j);
  int64_t at = eb_va_place(s, i, j);
  long n;
  if (at < 0) return eb_va_part_get(s, i, j);
  if (s[VA_KIND] == EB_FIX(-1)) return eb_vec_view(s[VA_DATA], &n, "vector-ref")[at];
  return eb_array_item(s[VA_KIND], s[VA_DATA], EB_FIX(at));
}
static void eb_va_text(char *o, size_t n, V shape) { /* [2, 3] */
  size_t k = (size_t)snprintf(o, n, "[");
  for (const char *c = ""; eb_is_pair(shape) && k + 24 < n; shape = eb_pcdr(shape), c = ", ") k += (size_t)snprintf(o + k, n - k, "%s%ld", c, (long)eb_ival(eb_pcar(shape), "array"));
  snprintf(o + k, n - k, "]");
}
static void eb_va_unlike(const eb_va_part *p, V x) {
  char m[400], a[150], b[150];
  eb_va_text(a, sizeof a, eb_va_shape(p));
  eb_va_text(b, sizeof b, eb_kind_is(x, K_VEC) ? eb_cons(eb_vector_length(x), EB_NIL) : eb_rec_at(x, 2));
  snprintf(m, sizeof m, "a[...] = x: what is filled has the shape %s, and x %s", a, b);
  eb_trap(m);
}
static void eb_va_part_set(V *s, V i, V j, V x) { /* a[i] = row, a[lo..hi, j] = col: x stretched as with_part's is, or a number for each */
  eb_va_part p = eb_va_chosen(s, i, j);
  if (s[VA_KIND] == EB_FIX(-1)) {
    long n;
    if (!eb_kind_is(x, K_VEC)) eb_trap_got("v[lo..hi] = x: a part of a vector takes a vector", x);
    const V *xs = eb_vec_view(x, &n, "vector");
    if (n != p.size[0]) eb_va_unlike(&p, x);
    for (long k = 0; k < n; k++) eb_vector_set_x(s[VA_DATA], EB_FIX(p.at + k * p.step[0]), xs[k]);
    return;
  }
  int kind = (int)EB_UNFIX(s[VA_KIND]), from;
  long z = eb_asize(kind);
  char *o = (char *)EB_STR_BYTES(s[VA_DATA]) + p.at * z;
  int64_t step[EB_VA_AXES] = {0}, n = eb_va_count(&p);
  if (!eb_is_ndarray(x)) { /* one number */
    char one[8];
    eb_va_one(kind, one, x);
    if (n) eb_va_move(&p, 0, o, p.step, one, step, z);
    return;
  }
  from = eb_va_kind(eb_rec_at(x, 1));
  if ((kind == AK_BOOL) != (from == AK_BOOL) || (kind == 1 || kind == AK_F32) != (from == 1 || from == AK_F32))
    eb_trap("a[...] = x: x is an array of another kind of element: int->float.(x) makes floats of integers");
  V xshape = eb_rec_at(x, 2), xstep = eb_rec_at(x, 3);
  int64_t xs[EB_VA_AXES], xt[EB_VA_AXES], at = eb_ival(eb_rec_at(x, 4), "array");
  int m = 0;
  for (; eb_is_pair(xshape); xshape = eb_pcdr(xshape), xstep = eb_pcdr(xstep)) {
    if (m == EB_VA_AXES) eb_va_unlike(&p, x);
    xs[m] = eb_ival(eb_pcar(xshape), "array"), xt[m++] = eb_ival(eb_pcar(xstep), "array");
  }
  for (int k = 0; k < m; k++) {
    int d = p.n - m + k;
    if (xs[k] != 1 && (d < 0 || xs[k] != p.size[d])) eb_va_unlike(&p, x);
    if (d >= 0) step[d] = xs[k] == 1 ? 0 : xt[k];
  }
  if (!n) return;
  const char *f = EB_STR_BYTES(eb_rec_at(x, 5));
  if (from == kind) { eb_va_move(&p, 0, o, p.step, f + at * z, step, z); return; }
  int64_t k[EB_VA_AXES] = {0}; /* of another width: one at a time, checked */
  for (int64_t c = 0; c < n; c++) {
    int64_t to = 0, fr = at;
    for (int d = 0; d < p.n; d++) to += k[d] * p.step[d], fr += k[d] * step[d];
    eb_va_one(kind, o + to * z, eb_array_item(EB_FIX(from), eb_rec_at(x, 5), EB_FIX(fr)));
    for (int d = p.n; d-- > 0;) {
      if (++k[d] < p.size[d]) break;
      k[d] = 0;
    }
  }
}
static V eb_va_set(V a, V i, V j, V x) {
  V *s = eb_va_slots(a);
  if (s[VA_DONE] != EB_FALSE) eb_trap("var-array: written after it was given back");
  if (eb_va_parts(i, j)) return eb_va_part_set(s, i, j, x), EB_NIL;
  int64_t at = eb_va_place(s, i, j);
  if (at < 0) return eb_va_part_set(s, i, j, x), EB_NIL;
  long kind = EB_UNFIX(s[VA_KIND]);
  if (kind < 0) return eb_vector_set_x(s[VA_DATA], EB_FIX(at), x), EB_NIL;
  eb_va_one((int)kind, (char *)EB_STR_BYTES(s[VA_DATA]) + at * eb_asize((int)kind), x);
  return EB_NIL;
}
static V eb_var_array_at(V a, V i) { return eb_va_get(a, i, EB_UNSET); }
static V eb_var_array_at2(V a, V i, V j) { return eb_va_get(a, i, j); }
static V eb_var_array_put(V a, V i, V x) { return eb_va_set(a, i, EB_UNSET, x); }
static V eb_var_array_put2(V a, V i, V j, V x) { return eb_va_set(a, i, j, x); }
static V eb_va_array(V *s, V data) { /* the array that holds data */
  V r[6] = {eb_rec_at(s[VA_FROM], 0), eb_rec_at(s[VA_FROM], 1), s[VA_SHAPE], s[VA_STRIDES], EB_FIX(0), data};
  return eb_make_record(6, r);
}
static V eb_var_array_done(V a) { /* the value; asked again, the same */
  V *s = eb_va_slots(a);
  if (s[VA_DONE] != EB_FALSE) return s[VA_DONE];
  V r = s[VA_KIND] == EB_FIX(-1) ? eb_freeze(s[VA_DATA]) : eb_va_array(s, s[VA_DATA]);
  if (s[VA_KIND] == EB_FIX(-1)) eb_vector_set_x(a, EB_FIX(VA_DATA), r);
  return eb_vector_set_x(a, EB_FIX(VA_DONE), r);
}
static V eb_var_array_shell(V a) { /* what shape(a), size(a) and rank(a) read: the array with no elements */
  V *s = eb_va_slots(a);
  if (s[VA_DONE] != EB_FALSE) return s[VA_DONE];
  if (s[VA_KIND] == EB_FIX(-1)) eb_trap("shape: a vector has a length, vector_length(v)");
  return eb_va_array(s, eb_string("", 0));
}
static V eb_var_array_length(V a) {
  V *s = eb_va_slots(a);
  if (s[VA_KIND] != EB_FIX(-1)) eb_trap("vector-length: expected a vector, not an array: shape(a)[0], or size(a)");
  return eb_car(s[VA_SHAPE]);
}

/* ------------------------------------------------------------- equality */
static int eb_eqv(V a, V b) { /* eq?: atoms by value, as stage 0 does */
  if (a == b) return 1;
  if (eb_isbig(a) || eb_isbig(b)) return eb_isbig(a) && eb_isbig(b) && eb_big_cmp(a, b) == 0;
  if (eb_isint(a) && eb_isint(b)) return eb_ival(a, "eq?") == eb_ival(b, "eq?");
  if (eb_isflt(a) && eb_isflt(b)) { /* the same value, -0.0 apart from 0.0, every NaN one (80) */
    double x = eb_fval_of(a), y = eb_fval_of(b);
    return x != x ? y != y : x == y && signbit(x) == signbit(y);
  }
  if (eb_kind_is(a, K_STR) && eb_kind_is(b, K_STR))
    return EB_STR_LEN(a) == EB_STR_LEN(b) &&
           memcmp(EB_STR_BYTES(a), EB_STR_BYTES(b), EB_STR_LEN(a)) == 0;
  return 0;
}
static int eb_equal(V a, V b) {
  while (eb_is_pair(a) && eb_is_pair(b)) {
    if (!eb_equal(eb_pcar(a), eb_pcar(b))) return 0;
    a = eb_pcdr(a), b = eb_pcdr(b);
  }
  if (eb_kind_is(a, K_VEC) && eb_kind_is(b, K_VEC)) {
    long n = EB_NFIELDS(EB_OBJ(a));
    if (n != EB_NFIELDS(EB_OBJ(b))) return 0;
    for (long i = 0; i < n; i++)
      if (!eb_equal(EB_OBJ(a)[1 + i], EB_OBJ(b)[1 + i])) return 0;
    return 1;
  }
  if (eb_kind_is(a, K_REC) && eb_kind_is(b, K_REC)) {
    static V eq_sym;
    V f = eb_instance_of(eb_sym_of("eq", &eq_sym), a);
    if (f == EB_FALSE) eb_no_instance("eq", a);
    if (f != EB_TRUE) return EB_TRUTHY(eb_call_fn(f, 2, (V[]){a, b}));
    long n = eb_rec_n(a);
    if (n != eb_rec_n(b)) return 0;
    for (long i = 0; i < n; i++)
      if (!eb_equal(eb_rec_at(a, i), eb_rec_at(b, i))) return 0;
    return 1;
  }
  if (eb_kind_is(a, K_MAP) && eb_kind_is(b, K_MAP)) {
    if (EB_MAP_INST(a) != EB_MAP_INST(b)) eb_trap("==: two maps keyed by different instances (94d)");
    if (EB_MAP_N(a) != EB_MAP_N(b)) return 0;
    eb_ents es = eb_map_entries(a, "equal?");
    int same = 1;
    for (long i = 0; i < es.n && same; i++) {
      V *at = eb_map_place(b, es.e[i].k, "equal?");
      same = at && eb_equal(es.e[i].v, *at);
    }
    free(es.e);
    return same;
  }
  if (eb_kind_is(a, K_CLO) || eb_kind_is(b, K_CLO)) eb_trap("equal?: functions have no equality");
  return eb_eqv(a, b);
}

/* ------------------------------------------------------------- printing */
/* As stage 0's show and print: a string printed alone is its bytes; inside
   a list it is quoted, as the reader reads it (printer.py's show_str). */
/* A record whose type has a show instance (94c) prints as it says */
static int eb_shown_by_instance(FILE *o, V v) {
  static V show_sym;
  V f = eb_instance_of(eb_sym_of("show", &show_sym), v);
  if (f == EB_TRUE || f == EB_FALSE) return 0;
  V t = eb_call_fn(f, 1, &v);
  if (!eb_kind_is(t, K_STR)) eb_trap("show: an instance's show must return a string");
  fwrite(EB_STR_BYTES(t), 1, EB_STR_LEN(t), o);
  return 1;
}
static void eb_show(FILE *o, V v, int top) {
  if (v == EB_NIL) fputs("nil", o);
  else if (v == EB_TRUE) fputs("#t", o);
  else if (v == EB_FALSE) fputs("#f", o);
  else if (eb_isbig(v)) {
    char *t = eb_big_text(v);
    fputs(t, o);
    free(t);
  } else if (eb_isint(v)) fprintf(o, "%ld", eb_ival(v, "show"));
  else if (eb_isflt(v)) {
    char t[40];
    eb_float_text(eb_fval_of(v), t);
    fputs(t, o);
  } else if (EB_ISSYM(v)) fwrite(eb_sym_name(v), 1, eb_source_len(eb_sym_name(v)), o);   /* as code.eb's symbol-name */
  else if (eb_kind_is(v, K_STR)) {
    if (top) fwrite(EB_STR_BYTES(v), 1, EB_STR_LEN(v), o);
    else {
      fputc('"', o);
      for (long i = 0; i < EB_STR_LEN(v); i++) {
        unsigned char c = (unsigned char)EB_STR_BYTES(v)[i];
        if (c == '"' || c == '\\') fputc('\\', o), fputc(c, o);
        else if (c == '\n') fputs("\\n", o);
        else if (c == '\t') fputs("\\t", o);
        else if (c == '\r') fputs("\\r", o);
        else if (c < 32 || c == 127) fprintf(o, "\\x%02x", c);
        else fputc(c, o);
      }
      fputc('"', o);
    }
  } else if (eb_is_pair(v)) {
    fputc('(', o);
    for (int first = 1; eb_is_pair(v); v = eb_pcdr(v), first = 0) {
      if (!first) fputc(' ', o);
      eb_show(o, eb_pcar(v), 0);
    }
    if (v != EB_NIL) {
      fputs(" . ", o);
      eb_show(o, v, 0);
    }
    fputc(')', o);
  } else if (eb_kind_is(v, K_VEC)) {
    fputs("#(", o);
    for (long i = 0; i < EB_NFIELDS(EB_OBJ(v)); i++) {
      if (i) fputc(' ', o);
      eb_show(o, EB_OBJ(v)[1 + i], 0);
    }
    fputc(')', o);
  } else if (eb_kind_is(v, K_REC) && eb_shown_by_instance(o, v)) {
  } else if (eb_kind_is(v, K_REC)) {
    fputs("#<", o);
    for (long i = 0; i < eb_rec_n(v); i++) {
      if (i) fputc(' ', o);
      eb_show(o, eb_rec_at(v, i), 0);
    }
    fputc('>', o);
  } else if (eb_kind_is(v, K_CLO)) fputs("#<fn>", o);
  else if (eb_kind_is(v, K_MAP)) fprintf(o, "#<map %ld>", EB_MAP_N(v));
  else if (eb_kind_is(v, K_BLD)) fputs("#<builder>", o);
  else fputs("#<?>", o);
}
static V eb_print(long n, const V *xs) {
  for (long i = 0; i < n; i++) {
    if (i) fputc(' ', stdout);
    eb_show(stdout, xs[i], 1);
  }
  fputc('\n', stdout);
  return EB_NIL;
}
/* error's message. In a .ella program (program state slot
   EB_ERROR_MODE_SLOT set, expand.eb's), a value in it is written as the
   file would write it: the evaluator's 'error-text makes the message (104). */
#define EB_ERROR_MODE_SLOT 49
static V eb_error(long n, const V *xs) {
  static char buf[4096];
  static int asking;
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  long values = 0;
  for (long i = 0; i < n; i++) values += !eb_kind_is(xs[i], K_STR);
  if (values && !asking && s && s->n > EB_ERROR_MODE_SLOT && s->slots[EB_ERROR_MODE_SLOT] != EB_FALSE &&
      eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) {
    V l = EB_NIL;
    for (long i = n; i-- > 0;) l = eb_cons(xs[i], l);
    asking = 1;
    V t = eb_service("error-text", l, EB_NIL, EB_NIL);
    asking = 0;
    if (eb_kind_is(t, K_STR)) {
      long k = EB_STR_LEN(t) < (long)sizeof buf - 1 ? EB_STR_LEN(t) : (long)sizeof buf - 1;
      memcpy(buf, EB_STR_BYTES(t), k);
      buf[k] = 0;
      eb_trap(buf);
    }
  }
  FILE *o = fmemopen(buf, sizeof buf - 1, "w");
  for (long i = 0; i < n; i++) {
    if (i) fputc(' ', o);
    eb_show(o, xs[i], 1);
  }
  fclose(o);
  eb_trap(buf);
  return EB_NIL;
}
/* A value in a trap's message, as the evaluator writes it in a .ella
   program (152), else as show does. */
static void eb_said(FILE *o, V v) {
  static int asking;
  eb_bld *s = eb_state ? eb_bld_of(eb_state) : 0;
  if (!asking && s && s->n > EB_ERROR_MODE_SLOT && s->slots[EB_ERROR_MODE_SLOT] != EB_FALSE &&
      eb_kind_is(s->slots[EB_SERVICE_SLOT], K_CLO)) {
    asking = 1;
    V t = eb_service("said", v, EB_NIL, EB_NIL);
    asking = 0;
    if (eb_kind_is(t, K_STR)) {
      fwrite(EB_STR_BYTES(t), 1, EB_STR_LEN(t), o);
      return;
    }
  }
  eb_show(o, v, 0);
}

/* ------------------------------------------------------------- for hosts */
/* hosted-load's view of values and of a call: a guard returns what
   trapped, or NULL with the result in *out. */
long eb_tag(V v) {
  if (v == EB_NIL) return 0;
  if (v == EB_TRUE || v == EB_FALSE) return 1;
  if (eb_isint(v)) return 2;
  if (EB_ISSYM(v)) return 3;
  if (EB_ISRUN(v)) return 4; /* a pair in a run (126) */
  if (EB_ISPTR(v)) return 3 + EB_KIND(EB_OBJ(v)); /* 4 pair 6 str 7 clo 8 vec 9 rec 10 builder 11 map 13 float */
  return -1;
}
long eb_host_int(V v) { return eb_ival(v, "host"); }
V eb_host_mkint(long n) { return eb_int(n); }
double eb_host_flt(V v) { return eb_fval_of(v); }
V eb_host_mkflt(double x) { return eb_flt(x); }
V eb_host_cons(V a, V d) { return eb_cons(a, d); }
V eb_host_car(V p) { return eb_pcar(p); }
V eb_host_cdr(V p) { return eb_pcdr(p); }
V eb_host_intern(const char *s) { return eb_intern(s); }
const char *eb_host_sym_name(V s) { return eb_sym_name(s); }
V eb_host_string(const char *s, long n) { return eb_string(s, n); }
long eb_host_str_len(V s) { return EB_STR_LEN(s); }
const char *eb_host_str_bytes(V s) { return EB_STR_BYTES(s); }
V eb_host_vector(long n, const V *xs) { return eb_vector(n, xs); }
long eb_host_vec_len(V v) { return EB_NFIELDS(EB_OBJ(v)); }
V eb_host_vec_ref(V v, long i) { return EB_OBJ(v)[1 + i]; }
V eb_host_record(long n, const V *xs) { return eb_make_record(n, xs); }
V eb_host_empty_map(void) { return eb_empty_map(); }
V eb_host_map_set(V m, V k, V v) { return eb_map_set(m, k, v); }
long eb_host_map_size(V m) { return EB_MAP_N(m); }
void eb_host_map_fill(V m, V *kv) { /* its keys and values, alternating */
  eb_ents es = eb_map_entries(m, "hosted");
  for (long i = 0; i < es.n; i++) kv[2 * i] = es.e[i].k, kv[2 * i + 1] = es.e[i].v;
  free(es.e);
}
V *eb_host_top(void) { return eb_top; }
void eb_host_reset(V *mark) { /* what one call made is dropped */
  for (long i = 0; i < eb_nblds; i++)
    if (eb_blds[i] && eb_blds[i]->hdr >= mark) eb_bld_free(eb_blds[i]);
  for (long i = 0; i < eb_nlarge; i++)
    if (eb_larges[i].born >= mark) free(eb_larges[i].obj), eb_larges[i--] = eb_larges[--eb_nlarge];
  eb_top = mark;
}
void eb_host_stats(long *out) {
  long live = 0;
  for (long i = 0; i < eb_nblds; i++) live += eb_blds[i] != 0;
  out[0] = eb_allocated, out[1] = eb_collections, out[2] = eb_copied, out[3] = eb_peak, out[4] = live;
  eb_allocated = eb_collections = eb_copied = eb_peak = 0;
}
const char *eb_host_call(V f, long n, const V *args, V *out) {
  jmp_buf jb;
  eb_trap_to = &jb;
  if (setjmp(jb)) {
    eb_trap_to = 0;
    eb_fp = &eb_root;
    return eb_trap_msg;
  }
  eb_fp = &eb_root;
  *out = eb_call(f, n, args);
  eb_trap_to = 0;
  fflush(stdout);
  return 0;
}

#ifndef EB_SHARED_UNIT
/* ------------------------------------------------- copy and patch (122)
   The native program's cheaper tier: a function compiled by copying
   stencils (runtime/stencils.c's machine code, its bytes below) and
   patching their holes, in tens of microseconds, where cc takes a second.
   Its steps are native.eb's patch-steps: (c-patch steps (nslots arity
   limit) slow record), each step a vector #(stencil a b c d k fn next
   else): a, b, c and d slots or counts, k a constant (an immediate value,
   or a string: a position, a form's name, copied out of the heap), fn a
   runtime function's name (eb_jit_fns), next and else the steps that
   follow (-1: the next one). The result is a C closure (below). Code is
   never freed, as a shared unit's constants aren't. x86-64 Linux only:
   elsewhere c-patch is #f and the tiers go on to cc. */
#if defined(__x86_64__) && defined(__linux__)
#define EB_HAS_PATCH 1
typedef struct { unsigned long off; int hole; long addend; } eb_hole;
typedef struct { const char *name; const unsigned char *code; unsigned long size; const eb_hole *holes; int nholes; } eb_stencil;
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-const-variable"
/* stencils: begin (make stencils writes what is between these: do not edit it) */
/* written by runtime/stencils-gen.c from runtime/stencils.c (make stencils): do not edit.
   Each stencil's x86-64 code, and its holes: (offset, hole, addend), the hole one of
   A B C D K FN NEXT ELSE (0-7), patched with an absolute 64-bit value. */
static const unsigned char eb_stc_const[] = {
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0xb9,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x89,0x0c,0xc7,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0xff,0xe0};
static const eb_hole eb_sth_const[] = {{2, 0, 0}, {12, 4, 0}, {26, 6, 0}};
#define EB_STN_const 3
static const unsigned char eb_stc_move[] = {
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0x8b,0x04,0xc7,0x48,0xb9,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0x89,0x04,0xcf,0x48,0xb8,0x00,0x00,
  0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xe0};
static const eb_hole eb_sth_move[] = {{2, 1, 0}, {16, 0, 0}, {30, 6, 0}};
#define EB_STN_move 3
static const unsigned char eb_stc_call1[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8b,0x3c,0xc7,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0xff,0xd0,0x48,0xb9,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,
  0x04,0xce,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,
  0x89,0xde,0x48,0x83,0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_call1[] = {{12, 1, 0}, {26, 5, 0}, {38, 0, 0}, {52, 6, 0}};
#define EB_STN_call1 4
static const unsigned char eb_stc_call2[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8b,0x3c,0xc7,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x49,0x8b,0x34,0xc6,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
  0xff,0xd0,0x48,0xb9,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,0x04,0xce,
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,
  0x48,0x83,0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_call2[] = {{12, 1, 0}, {26, 2, 0}, {40, 5, 0}, {52, 0, 0}, {66, 6, 0}};
#define EB_STN_call2 5
static const unsigned char eb_stc_call3[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8b,0x3c,0xc7,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x49,0x8b,0x34,0xc6,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
  0x49,0x8b,0x14,0xc6,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xd0,
  0x48,0xb9,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,0x04,0xce,0x48,0xb8,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,
  0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_call3[] = {{12, 1, 0}, {26, 2, 0}, {40, 3, 0}, {54, 5, 0}, {66, 0, 0}, {80, 6, 0}};
#define EB_STN_call3 6
static const unsigned char eb_stc_callk[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xbf,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xd0,
  0x48,0xb9,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,0x04,0xce,0x48,0xb8,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,
  0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_callk[] = {{12, 4, 0}, {22, 5, 0}, {34, 0, 0}, {48, 6, 0}};
#define EB_STN_callk 4
static const unsigned char eb_stc_callv[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8d,0x34,0xc7,0x48,0xbf,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xd0,0x48,0xb9,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,0x04,0xce,0x48,0xb8,0x00,0x00,
  0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,0xc4,0x08,
  0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_callv[] = {{12, 2, 0}, {26, 1, 0}, {36, 5, 0}, {48, 0, 0}, {62, 6, 0}};
#define EB_STN_callv 5
static const unsigned char eb_stc_apply[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8b,0x3c,0xc7,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x49,0x8d,0x14,0xc6,0x48,0xbe,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xd0,0x48,0xb9,0x00,0x00,
  0x00,0x00,0x00,0x00,0x00,0x00,0x49,0x89,0x04,0xce,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,0xc4,0x08,0x5b,0x41,
  0x5e,0xff,0xe0};
static const eb_hole eb_sth_apply[] = {{12, 1, 0}, {26, 3, 0}, {40, 2, 0}, {50, 5, 0}, {62, 0, 0}, {76, 6, 0}};
#define EB_STN_apply 6
static const unsigned char eb_stc_tail[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x4c,0x8b,0x04,0xc7,0x48,0xbe,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x48,0xb9,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0xb8,0x00,0x00,
  0x00,0x00,0x00,0x00,0x00,0x00,0x48,0x89,0xdf,0x4c,0x89,0xf2,0xff,0xd0,0x85,0xc0,
  0x74,0x0c,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xeb,0x0a,0x48,0xb8,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,
  0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_tail[] = {{12, 0, 0}, {26, 1, 0}, {36, 2, 0}, {46, 5, 0}, {68, 6, 0}, {80, 7, 0}};
#define EB_STN_tail 6
static const unsigned char eb_stc_pos[] = {
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0xb9,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x89,0x01,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0xff,0xe0};
static const eb_hole eb_sth_pos[] = {{2, 4, 0}, {12, 5, 0}, {25, 6, 0}};
#define EB_STN_pos 3
static const unsigned char eb_stc_branch[] = {
  0x41,0x56,0x53,0x50,0x48,0x89,0xf3,0x49,0x89,0xfe,0x48,0xb8,0x00,0x00,0x00,0x00,
  0x00,0x00,0x00,0x00,0x48,0x8b,0x3c,0xc7,0x48,0xbe,0x00,0x00,0x00,0x00,0x00,0x00,
  0x00,0x00,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xd0,0x85,0xc0,
  0x74,0x0c,0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xeb,0x0a,0x48,0xb8,
  0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x4c,0x89,0xf7,0x48,0x89,0xde,0x48,0x83,
  0xc4,0x08,0x5b,0x41,0x5e,0xff,0xe0};
static const eb_hole eb_sth_branch[] = {{12, 0, 0}, {26, 4, 0}, {36, 5, 0}, {52, 6, 0}, {64, 7, 0}};
#define EB_STN_branch 5
static const unsigned char eb_stc_jump[] = {
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0xff,0xe0};
static const eb_hole eb_sth_jump[] = {{2, 6, 0}};
#define EB_STN_jump 1
static const unsigned char eb_stc_ret[] = {
  0x48,0xb8,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x48,0x8b,0x04,0xc7,0xc3};
static const eb_hole eb_sth_ret[] = {{2, 0, 0}};
#define EB_STN_ret 1
enum { EB_ST_const, EB_ST_move, EB_ST_call1, EB_ST_call2, EB_ST_call3, EB_ST_callk, EB_ST_callv, EB_ST_apply, EB_ST_tail, EB_ST_pos, EB_ST_branch, EB_ST_jump, EB_ST_ret, EB_ST_COUNT };
static const eb_stencil eb_stencils[] = {
  {"const", eb_stc_const, sizeof eb_stc_const, eb_sth_const, EB_STN_const},
  {"move", eb_stc_move, sizeof eb_stc_move, eb_sth_move, EB_STN_move},
  {"call1", eb_stc_call1, sizeof eb_stc_call1, eb_sth_call1, EB_STN_call1},
  {"call2", eb_stc_call2, sizeof eb_stc_call2, eb_sth_call2, EB_STN_call2},
  {"call3", eb_stc_call3, sizeof eb_stc_call3, eb_sth_call3, EB_STN_call3},
  {"callk", eb_stc_callk, sizeof eb_stc_callk, eb_sth_callk, EB_STN_callk},
  {"callv", eb_stc_callv, sizeof eb_stc_callv, eb_sth_callv, EB_STN_callv},
  {"apply", eb_stc_apply, sizeof eb_stc_apply, eb_sth_apply, EB_STN_apply},
  {"tail", eb_stc_tail, sizeof eb_stc_tail, eb_sth_tail, EB_STN_tail},
  {"pos", eb_stc_pos, sizeof eb_stc_pos, eb_sth_pos, EB_STN_pos},
  {"branch", eb_stc_branch, sizeof eb_stc_branch, eb_sth_branch, EB_STN_branch},
  {"jump", eb_stc_jump, sizeof eb_stc_jump, eb_sth_jump, EB_STN_jump},
  {"ret", eb_stc_ret, sizeof eb_stc_ret, eb_sth_ret, EB_STN_ret},
};
/* stencils: end */
#pragma GCC diagnostic pop
#endif

/* what patched code calls: R1 (43) as compiled code has it, a fixnum's
   arithmetic answered first, and the evaluator's index */
#define EB_J1(name, op, e)                                                          \
  static V eb_j_##name(V a) {                                                       \
    if (!EB_ISFIX(a) && eb_is_code(a)) return eb_r1(op, 1, (V[]){a});               \
    return e;                                                                       \
  }
#define EB_J2(name, op, e)                                                          \
  static V eb_j_##name(V a, V b) {                                                  \
    if (!(EB_ISFIX(a) & EB_ISFIX(b)) && eb_any_code(2, (V[]){a, b}))                \
      return eb_r1(op, 2, (V[]){a, b});                                             \
    return e;                                                                       \
  }
EB_J2(add, "+", eb_add(a, b))
EB_J2(sub, "-", eb_sub(a, b))
EB_J2(mul, "*", eb_mul(a, b))
EB_J2(div, "/", eb_div(a, b))
EB_J2(mod, "mod", eb_mod(a, b))
EB_J2(floor_div, "//", eb_floor_div(a, b))
EB_J2(float_div, "float-div", eb_float_div(a, b))
EB_J2(add_wrap, "+%", eb_add_wrap(a, b))
EB_J2(sub_wrap, "-%", eb_sub_wrap(a, b))
EB_J2(mul_wrap, "*%", eb_mul_wrap(a, b))
EB_J2(bit_and, "bit-and", eb_bit_and(a, b))
EB_J2(bit_or, "bit-or", eb_bit_or(a, b))
EB_J2(bit_xor, "bit-xor", eb_bit_xor(a, b))
EB_J2(bit_shl, "bit-shl", eb_bit_shl(a, b))
EB_J2(bit_shr, "bit-shr", eb_bit_shr(a, b))
EB_J2(bit_sar, "bit-sar", eb_bit_sar(a, b))
EB_J2(udiv, "unsigned-div", eb_udiv(a, b))
EB_J2(umod, "unsigned-mod", eb_umod(a, b))
EB_J2(uless, "unsigned-less", eb_uless(a, b))
EB_J1(bit_not, "bit-not", eb_bit_not(a))
EB_J1(bit_count, "bit-count", eb_bit_count(a))
EB_J1(leading_zeros, "leading-zeros", eb_leading_zeros(a))
EB_J1(trailing_zeros, "trailing-zeros", eb_trailing_zeros(a))
EB_J2(lt, "<", eb_lt(a, b))
EB_J2(gt, ">", eb_gt(a, b))
EB_J2(le, "<=", eb_le(a, b))
EB_J2(ge, ">=", eb_ge(a, b))
EB_J2(num_eq, "=", eb_num_eq(a, b))
EB_J2(eqv, "eq?", EB_BOOL(eb_eqv(a, b)))
EB_J2(equal, "equal?", EB_BOOL(eb_equal(a, b)))
EB_J2(vector_ref, "vector-ref", eb_vector_ref(a, b))
EB_J2(string_ref, "string-ref", eb_string_ref(a, b))
EB_J1(neg, "negate", eb_neg(a))
EB_J1(not, "not", EB_BOOL(!eb_cond(a, "not")))
EB_J1(null, "null?", EB_BOOL(a == EB_NIL))
EB_J1(pair, "pair?", EB_BOOL(eb_is_pair(a)))
EB_J1(car, "car", eb_car(a))
EB_J1(cdr, "cdr", eb_cdr(a))
EB_J1(vector_length, "vector-length", eb_vector_length(a))
EB_J1(string_length, "string-length", eb_string_length(a))
static V eb_j_cons(V a, V d) { return eb_cons(a, d); }
static V eb_j_int_p(V a) { return EB_BOOL(eb_isint(a)); }
static V eb_j_vector_p(V a) { return EB_BOOL(eb_kind_is(a, K_VEC)); }
static V eb_j_kinds(long n, const V *a) { /* (kind value) ...: is each surely of its kind, native.eb's pt-kind? (144b) */
  static V some, none;
  for (long i = 0; i < n; i += 2) {
    V k = a[i], v = a[i + 1];
    int ok = 0;
    if (!EB_ISFIX(k)) ok = eb_record_of(v, k);
    else
      switch (EB_UNFIX(k)) {
      case 0: ok = 1; break;
      case 1: ok = eb_isint(v); break;
      case 2: ok = eb_isflt(v); break;
      case 3: ok = eb_kind_is(v, K_STR); break;
      case 4: ok = v == EB_TRUE || v == EB_FALSE; break;
      case 5: ok = EB_ISSYM(v); break;
      case 6: ok = v == EB_NIL; break;
      case 7: ok = v == EB_NIL || eb_j_pair(v) == EB_TRUE; break;
      case 8: ok = eb_j_pair(v) == EB_TRUE; break;
      case 9: ok = eb_kind_is(v, K_VEC); break;
      case 10: ok = eb_kind_is(v, K_MAP); break;
      case 11:
        if (!some) some = eb_intern("some"), none = eb_intern("none");
        ok = eb_record_of(v, some) || eb_record_of(v, none);
      }
    if (!ok) return EB_FALSE;
  }
  return EB_TRUE;
}
static V eb_j_code_p(V a) { return EB_BOOL(eb_is_code(a)); }
static V eb_j_index(V x, V i) { /* x[i]: 119's test in place, else the native program's index */
  V r;
  if (eb_index_fast(x, i, &r)) return r;
  V f = eb_global_ref(eb_intern("index"));
  return EB_CALL2(f, x, i);
}
static V eb_j_cond_last_and(V v) { return eb_cond_last(v, "and"); }
static V eb_j_cond_last_or(V v) { return eb_cond_last(v, "or"); }
static int eb_j_test(V v, const char *form) { return eb_cond(v, form); }

/* A patched function: a C closure of its code, its frame's size, the
   function it is patched from (slow), what calls it through its tier (the
   record native.eb makes), and its counts, off the heap: the entries and
   tail calls it has made, and how many make it hot. Hot, its calls to
   itself go through the record, whose tier then compiles it with cc. Its
   frame: its parameters, itself, then its temporaries; its region a
   compiled function's (EB_ENTER, EB_LEAVE). */
#define EB_JIT_SLOTS 256
typedef struct { long count, limit, per; } eb_jit_counts; /* per: steps an entry counts (122a) */
/* The steps patched code would have taken interpreted, each entry and tail
   call its function's per (122a): what an unpatchable caller's tier counts */
static long eb_patch_ticks;
static eb_jit_counts *eb_jit_counts_of(V self) { return (eb_jit_counts *)EB_UNFIX(EB_FIELD(self, 4)); }
static V eb_jit_enter(V self, const V *args, long n) {
  V code = (V)EB_UNFIX(EB_FIELD(self, 0));
  long nslots = EB_UNFIX(EB_FIELD(self, 1));
  eb_jit_counts_of(self)->count++;
  eb_patch_ticks += eb_jit_counts_of(self)->per;
  EB_ENTER;
  EB_POS_ENTER;
  V f[nslots];
  for (long i = 0; i < n; i++) f[i] = args[i];
  f[n] = self; /* older than its region: a collection doesn't move it */
  for (long i = n + 1; i < nslots; i++) f[i] = EB_NIL;
  V r = ((V(*)(V *, void *))code)(f, &eb_f);
  EB_POS_LEAVE;
  return EB_LEAVE(r);
}
static int eb_jit_hot(V self) {
  eb_jit_counts *c = eb_jit_counts_of(self);
  return c->count >= c->limit && EB_FIELD(self, 3) != EB_FALSE;
}
static V eb_jit_run(V self, long n, const V *args) {
  if (eb_generating() || eb_deopt() || eb_any_code(n, args)) return eb_call(EB_FIELD(self, 2), n, args);
  EB_POLL;
  return eb_jit_enter(self, args, n);
}
static V eb_jit_selfcall(V self, long n, const V *args) { /* a call to itself, not a tail */
  if (eb_jit_hot(self)) return eb_call(EB_FIELD(self, 3), n, args);
  return eb_jit_run(self, n, args);
}
static V eb_jit_escape(V self, long n, const V *args) { return eb_call(EB_FIELD(self, 3), n, args); }
/* A call from patched code of a function the evaluator may run, or a
   primitive's record: its errors located as the evaluator locates them
   (82): eb_pos clear while it runs, so what it runs locates its own, and
   one that comes back with no position gets the call's (set before it,
   as compiled code sets it), as core-located gives a primitive's error the
   application's. */
static V eb_jit_pcall(V f, long n, const V *args) {
  jmp_buf jb, *saved = eb_trap_to;
  eb_frame *fp = eb_fp;
  const char *pos = eb_pos;
  eb_trap_to = &jb;
  if (setjmp(jb)) {
    eb_trap_to = saved;
    eb_fp = fp;
    const char *at = eb_pos ? eb_pos : pos; /* where compiled code called directly was (144), else the call's */
    if (at && !strstr(eb_trap_msg, "\n  ") && strncmp(eb_trap_msg, "StageError: ", 12)) {
      size_t m = strlen(eb_trap_msg);
      snprintf(eb_trap_msg + m, sizeof eb_trap_msg - m, "\n  %s", at);
    }
    eb_pos = pos;
    if (pos && !EB_SH.tries) eb_under_add((uintptr_t)__builtin_frame_address(0), 0, pos); /* (148b) */
    if (saved) longjmp(*saved, 1);
    static char msg[sizeof eb_trap_msg];
    memcpy(msg, eb_trap_msg, sizeof msg);
    eb_trap(msg);
  }
  eb_pos = 0;
  V r = eb_call(f, n, args);
  eb_trap_to = saved;
  eb_pos = pos;
  return r;
}
static int eb_jit_tail(void *fr, long n, V *f, long from, V self) { /* 0: hot, the call made as escape */
  eb_jit_counts_of(self)->count++;
  eb_patch_ticks += eb_jit_counts_of(self)->per;
  if (eb_jit_hot(self) || eb_generating() || eb_deopt() || eb_any_code(n, f + from)) return 0;
  V *ps[n > 0 ? n : 1];
  for (long i = 0; i < n; i++) ps[i] = &f[i];
  eb_tail((eb_frame *)fr, n, ps, f + from);
  EB_POLL;
  return 1;
}
static V eb_jit_clo0(V self) { return eb_jit_run(self, 0, 0); }
static V eb_jit_clo1(V self, V a) { return eb_jit_run(self, 1, (V[]){a}); }
static V eb_jit_clo2(V self, V a, V b) { return eb_jit_run(self, 2, (V[]){a, b}); }
static V eb_jit_clo3(V self, V a, V b, V c) { return eb_jit_run(self, 3, (V[]){a, b, c}); }
static V eb_jit_clo4(V self, V a, V b, V c, V d) { return eb_jit_run(self, 4, (V[]){a, b, c, d}); }
static V eb_jit_clov(V self, long n, const V *a) { return eb_jit_run(self, n, a); } /* 121g */
static int eb_is_patched(V f) {
  if (!eb_kind_is(f, K_CLO)) return 0;
  void *c = (void *)EB_OBJ(f)[1];
  return c == (void *)eb_jit_clo0 || c == (void *)eb_jit_clo1 || c == (void *)eb_jit_clo2 || c == (void *)eb_jit_clo3 ||
         c == (void *)eb_jit_clo4 || c == (void *)eb_jit_clov;
}

static const struct { const char *name; void *fn; } eb_jit_fns[] = {
  {"add", (void *)eb_j_add}, {"sub", (void *)eb_j_sub}, {"mul", (void *)eb_j_mul}, {"div", (void *)eb_j_div}, {"floor_div", (void *)eb_j_floor_div}, {"float_div", (void *)eb_j_float_div},
  {"mod", (void *)eb_j_mod}, {"add_wrap", (void *)eb_j_add_wrap}, {"sub_wrap", (void *)eb_j_sub_wrap}, {"mul_wrap", (void *)eb_j_mul_wrap},
  {"bit_and", (void *)eb_j_bit_and}, {"bit_or", (void *)eb_j_bit_or}, {"bit_xor", (void *)eb_j_bit_xor}, {"bit_shl", (void *)eb_j_bit_shl}, {"bit_shr", (void *)eb_j_bit_shr}, {"bit_sar", (void *)eb_j_bit_sar}, {"udiv", (void *)eb_j_udiv}, {"umod", (void *)eb_j_umod}, {"uless", (void *)eb_j_uless}, {"bit_not", (void *)eb_j_bit_not}, {"bit_count", (void *)eb_j_bit_count}, {"leading_zeros", (void *)eb_j_leading_zeros}, {"trailing_zeros", (void *)eb_j_trailing_zeros},
  {"lt", (void *)eb_j_lt}, {"gt", (void *)eb_j_gt}, {"le", (void *)eb_j_le},
  {"ge", (void *)eb_j_ge}, {"num_eq", (void *)eb_j_num_eq}, {"eqv", (void *)eb_j_eqv}, {"equal", (void *)eb_j_equal},
  {"vector_ref", (void *)eb_j_vector_ref}, {"string_ref", (void *)eb_j_string_ref}, {"neg", (void *)eb_j_neg},
  {"not", (void *)eb_j_not}, {"null", (void *)eb_j_null}, {"pair", (void *)eb_j_pair}, {"car", (void *)eb_j_car},
  {"cdr", (void *)eb_j_cdr}, {"vector_length", (void *)eb_j_vector_length},
  {"string_length", (void *)eb_j_string_length}, {"cons", (void *)eb_j_cons}, {"int_p", (void *)eb_j_int_p},
  {"vector_p", (void *)eb_j_vector_p}, {"index", (void *)eb_j_index}, {"cond_last_and", (void *)eb_j_cond_last_and},
  {"cond_last_or", (void *)eb_j_cond_last_or}, {"test", (void *)eb_j_test}, {"global", (void *)eb_global_ref},
  {"call", (void *)eb_jit_pcall}, {"self", (void *)eb_jit_selfcall}, {"tail", (void *)eb_jit_tail},
  {"escape", (void *)eb_jit_escape}, {"vector", (void *)eb_vector}, {"code_p", (void *)eb_j_code_p},
  {"island", (void *)eb_island}, {"kinds", (void *)eb_j_kinds},
};

/* What patched code keeps for good (122e): its constants' copies, its
   strings and its counts, pointed at only from code (mmap'd) or a fixnum.
   They are listed here, so they stay reachable (LeakSanitizer sees them), and
   a patch refused partway frees what it had kept. */
static void **eb_jit_kept;
static long eb_jit_nkept, eb_jit_capkept;
static void *eb_jit_keep(size_t size) {
  if (eb_jit_nkept == eb_jit_capkept) {
    long cap = eb_jit_capkept ? 2 * eb_jit_capkept : 64;
    void **k = realloc(eb_jit_kept, (size_t)cap * sizeof *k);
    if (!k) eb_trap("out of memory");
    eb_jit_kept = k, eb_jit_capkept = cap;
  }
  void *p = malloc(size);
  if (!p) eb_trap("out of memory");
  return eb_jit_kept[eb_jit_nkept++] = p;
}
static void eb_jit_unkeep(long from) {
  while (eb_jit_nkept > from) free(eb_jit_kept[--eb_jit_nkept]);
}

/* (c-patch steps (nslots arity limit [per]) slow record) -> the patched function, or #f;
   per, the steps each entry and tail call adds to eb_patch_ticks (122a) */
static V eb_c_patch(V steps, V info, V slow, V record) {
#ifdef EB_HAS_PATCH
  long kept = eb_jit_nkept;
  if (!eb_kind_is(steps, K_VEC) || !eb_kind_is(info, K_VEC) || (EB_NSHOWN(EB_OBJ(info)) != 3 && EB_NSHOWN(EB_OBJ(info)) != 4))
    eb_trap("c-patch: expected a vector of steps and (nslots arity limit [per])");
  long n = EB_NSHOWN(EB_OBJ(steps)), nslots = EB_UNFIX(EB_FIELD(info, 0)), arity = EB_UNFIX(EB_FIELD(info, 1));
  if (n == 0 || nslots > EB_JIT_SLOTS || arity < 0 || nslots <= arity) return EB_FALSE;
  unsigned long *at = malloc((size_t)(n + 1) * sizeof *at);
  if (!at) eb_trap("out of memory");
  at[0] = 0;
  for (long i = 0; i < n; i++) {
    V s = EB_OBJ(steps)[1 + i];
    long st = EB_UNFIX(EB_FIELD(s, 0));
    if (st < 0 || st >= EB_ST_COUNT) eb_trap("c-patch: not a stencil");
    at[i + 1] = at[i] + eb_stencils[st].size;
  }
  size_t page = 4096, len = (at[n] + page - 1) / page * page;
  unsigned char *code = mmap(0, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (code == MAP_FAILED) eb_trap("out of memory");
  for (long i = 0; i < n; i++) {
    V s = EB_OBJ(steps)[1 + i];
    const eb_stencil *st = &eb_stencils[EB_UNFIX(EB_FIELD(s, 0))];
    memcpy(code + at[i], st->code, st->size);
    for (int h = 0; h < st->nholes; h++) {
      const eb_hole *hp = &st->holes[h];
      uint64_t v = 0;
      if (hp->hole < 0) continue;
      if (hp->hole <= 3) v = (uint64_t)EB_UNFIX(EB_FIELD(s, 1 + hp->hole)); /* A B C D */
      else if (hp->hole == 4) {                                               /* K */
        V k = EB_FIELD(s, 5);
        long kk = EB_ISPTR(k) ? EB_KIND(EB_OBJ(k)) : 0;
        if (EB_UNFIX(EB_FIELD(s, 0)) == 0 && (kk == K_STR || kk == K_FLT || kk == K_BIG)) {
          /* const's string, float or bignum (122b): copied out of the heap, for good; it points at nothing, and a
             collection leaves what is outside its region where it is */
          V *o = EB_OBJ(k);
          size_t words = (size_t)(1 + EB_RAW(o) + EB_NFIELDS(o));
          V *c = eb_jit_keep(words * sizeof(V));
          memcpy(c, o, words * sizeof(V));
          v = (uint64_t)c;
        } else if (eb_kind_is(k, K_STR)) { /* a position or a form's name: out of the heap, for good */
          char *c = eb_jit_keep((size_t)EB_STR_LEN(k) + 1);
          memcpy(c, EB_STR_BYTES(k), (size_t)EB_STR_LEN(k)), c[EB_STR_LEN(k)] = 0;
          v = (uint64_t)c;
        } else if (EB_ISREF(k)) {
          munmap(code, len), free(at), eb_jit_unkeep(kept);
          return EB_FALSE; /* a constant on the heap moves: the tiers go on to cc */
        } else v = (uint64_t)k;
      } else if (hp->hole == 5) { /* FN: a runtime function, or eb_pos's address */
        V name = EB_FIELD(s, 6);
        if (!eb_kind_is(name, K_STR)) eb_trap("c-patch: a step's function is a name");
        if (EB_STR_LEN(name) == 3 && memcmp(EB_STR_BYTES(name), "pos", 3) == 0) v = (uint64_t)&eb_pos;
        else {
          for (unsigned long j = 0; j < sizeof eb_jit_fns / sizeof eb_jit_fns[0]; j++)
            if ((long)strlen(eb_jit_fns[j].name) == EB_STR_LEN(name) &&
                memcmp(eb_jit_fns[j].name, EB_STR_BYTES(name), (size_t)EB_STR_LEN(name)) == 0)
              v = (uint64_t)eb_jit_fns[j].fn;
          if (!v) eb_trap("c-patch: no such runtime function");
        }
      } else { /* NEXT, ELSE: a step's address */
        long to = EB_UNFIX(EB_FIELD(s, hp->hole == 6 ? 7 : 8));
        if (to < 0) to = i + 1;
        if (to >= n) eb_trap("c-patch: a step past the last");
        v = (uint64_t)(code + at[to]);
      }
      v += (uint64_t)hp->addend;
      memcpy(code + at[i] + hp->off, &v, sizeof v);
    }
  }
  free(at);
  if (mprotect(code, len, PROT_READ | PROT_EXEC) != 0) eb_trap("c-patch: mprotect failed");
  eb_jit_counts *c = eb_jit_keep(sizeof *c);
  c->count = 0, c->limit = EB_UNFIX(EB_FIELD(info, 2));
  c->per = EB_NSHOWN(EB_OBJ(info)) > 3 && EB_ISFIX(EB_FIELD(info, 3)) ? EB_UNFIX(EB_FIELD(info, 3)) : 0;
  static void *clos[] = {(void *)eb_jit_clo0, (void *)eb_jit_clo1, (void *)eb_jit_clo2, (void *)eb_jit_clo3,
                         (void *)eb_jit_clo4};
  return eb_closure(arity <= 4 ? clos[arity] : (void *)eb_jit_clov, arity, 5,
                    (V[]){EB_FIX((long)code), EB_FIX(nslots), slow, record, EB_FIX((long)c)});
#else
  (void)steps, (void)info, (void)slow, (void)record;
  return EB_FALSE;
#endif
}
/* (c-patch-count f limit): a patched function's count; limit, an integer, its new limit;
   (c-patch-count #f #f), the steps all patched code would have taken interpreted (122a) */
static V eb_c_patch_count(V f, V limit) {
  if (f == EB_FALSE) return EB_FIX(eb_patch_ticks);
  if (f == EB_TRUE) return EB_FIX(EB_SH.guard_fails); /* 120e */
  if (!eb_is_patched(f)) eb_trap("c-patch-count: not a patched function");
  eb_jit_counts *c = eb_jit_counts_of(f);
  if (EB_ISFIX(limit)) c->limit = EB_UNFIX(limit);
  return EB_FIX(c->count);
}
#endif

/* A unit defines these: its constants, made at load, and its expression. */
static void eb_unit_init(void);
static V eb_unit_main(void);
#ifdef EB_SHARED_UNIT
/* A unit on the program's heap (68): its constants made where no
   collection reaches (address space of its own, never freed: a constant
   points only at constants), then its expression run as a call. */
V eb_shared_run(eb_shared *h) {
  eb_shp = h;
  size_t words = (size_t)1 << 25;
  V *p = mmap(0, words * sizeof(V), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
  if (p == MAP_FAILED) eb_trap("out of memory");
  V *top = eb_top, *end = eb_end;
  eb_top = p, eb_end = p + words;
  eb_unit_init();
  if (EB_SH.npins + 2 > EB_SH.cappins) {
    EB_SH.cappins = EB_SH.cappins ? 2 * EB_SH.cappins : 64;
    EB_SH.pins = realloc(EB_SH.pins, (size_t)EB_SH.cappins * sizeof(V *));
    if (!EB_SH.pins) eb_trap("out of memory");
  }
  EB_SH.pins[EB_SH.npins++] = p, EB_SH.pins[EB_SH.npins++] = eb_top;
  eb_top = top, eb_end = end;
  return eb_unit_main();
}
#endif
const char *eb_host_run(V *out) {
  eb_init_arena();
  jmp_buf jb;
  eb_trap_to = &jb;
  if (setjmp(jb)) {
    eb_trap_to = 0;
    eb_fp = &eb_root;
    return eb_trap_msg;
  }
  eb_unit_init();
  *out = eb_unit_main();
  eb_trap_to = 0;
  fflush(stdout);
  return 0;
}
