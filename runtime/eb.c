/* eb.c: the hosted tier's runtime (roadmap Plan 5, S1; experiment 50).

   What generated code runs on when it has a heap: tagged values, the arena
   of roadmap §8, and the primitives. A unit (lib/hosted.eb's C) is compiled
   with this file in front of it.

   Values are words:
     ...xx1   a fixnum: 63 bits; an i64 outside that range is a box
     ...010   nil 0x02, #f 0x0a, #t 0x12
     ...110   a symbol: its number << 3
     ...000   a pointer to an object in the arena (never 0)

   An object is a header word, then its raw words (never scanned), then its
   fields (values). Header: fields << 24 | raw words << 8 | kind << 1;
   copying replaces it with the new address | 1.

   Memory (§8, measured in 21d): one reserved range, bump-allocated, so
   address order is age. Every function call records the top as its mark;
   when it returns, its region (mark .. top) keeps only what its result
   reaches: a Cheney copy that stops at anything below the mark, into a
   scratch range, with final addresses computed ahead, then moved down to
   the mark. Nothing older can point into the region, since nothing is ever
   written after it is made, so the result is the only root: no stack maps,
   no barrier. A region is collected only when it is bigger than EB_T words
   and at least twice what its callees already copied into it (21d), so
   a list returned up a deep recursion isn't copied at every level. */

#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-label"
#include <limits.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

typedef uintptr_t V;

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

enum { K_PAIR = 1, K_BOX, K_STR, K_CLO, K_VEC, K_REC };

/* ------------------------------------------------------------- traps */
/* A trap: stage 0 raises an error. Loaded (hosted-load), a guard around
   the call returns what trapped; a program prints it and exits. */
static jmp_buf *eb_trap_to;
static char eb_trap_msg[256];
static void eb_trap(const char *what) {
  snprintf(eb_trap_msg, sizeof eb_trap_msg, "%s", what);
  if (eb_trap_to) longjmp(*eb_trap_to, 1);
  fflush(stdout);
  fprintf(stderr, "trap: %s\n", what);
  exit(70);
}

/* ------------------------------------------------------------- arena */
#define EB_RESERVE ((size_t)1 << 34) /* address space only */
static V *eb_base, *eb_top, *eb_end, *eb_scratch;

typedef struct eb_frame {
  V *mark;
  long kept; /* words its callees copied into its region */
  struct eb_frame *up;
} eb_frame;
static eb_frame eb_root = {0, 0, 0};
static eb_frame *eb_fp = &eb_root;

#ifndef EB_T
#define EB_T 4096
#endif
/* what a unit's heap did: words allocated, collections, words copied,
   the most words the arena held */
static long eb_allocated, eb_collections, eb_copied, eb_peak;

static void eb_init_arena(void) {
  if (eb_base) return;
  int prot = PROT_READ | PROT_WRITE, fl = MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE;
  eb_base = mmap(0, EB_RESERVE, prot, fl, -1, 0);
  eb_scratch = mmap(0, EB_RESERVE, prot, fl, -1, 0);
  if (eb_base == MAP_FAILED || eb_scratch == MAP_FAILED) {
    perror("eb: mmap");
    exit(71);
  }
  eb_top = eb_base;
  eb_end = eb_base + EB_RESERVE / sizeof(V);
  eb_root.mark = eb_base;
}

static inline V *eb_alloc(long kind, long raw, long fields) {
  long n = 1 + raw + fields;
  V *p = eb_top;
  if (p + n > eb_end) eb_trap("out of memory");
  eb_top = p + n;
  eb_allocated += n;
  p[0] = ((V)fields << 24) | ((V)raw << 8) | ((V)kind << 1);
  return p;
}
#define EB_KIND(p) ((long)((p)[0] >> 1) & 0x7f)
#define EB_RAW(p) ((long)((p)[0] >> 8) & 0xffff)
#define EB_NFIELDS(p) ((long)((p)[0] >> 24))
#define EB_OBJ(v) ((V *)(v))
#define EB_FIELD(v, i) (EB_OBJ(v)[1 + EB_RAW(EB_OBJ(v)) + (i)])

static V *eb_copy_mark, *eb_copy_end, *eb_copy_free;

static V eb_copy(V v) {
  if (!EB_ISPTR(v)) return v;
  V *p = EB_OBJ(v);
  if (p < eb_copy_mark || p >= eb_copy_end) return v; /* older: stays */
  if (p[0] & 1) return p[0] & ~(V)1;                   /* already copied */
  long n = 1 + EB_RAW(p) + EB_NFIELDS(p);
  memcpy(eb_copy_free, p, n * sizeof(V));
  V final = (V)(eb_copy_mark + (eb_copy_free - eb_scratch));
  p[0] = final | 1;
  eb_copy_free += n;
  return final;
}

/* A call returns r: collect its region if that is worth it. */
static V eb_leave(eb_frame *f, V r) {
  eb_fp = f->up;
  long region = eb_top - f->mark;
  if (eb_top - eb_base > eb_peak) eb_peak = eb_top - eb_base;
  if (region <= EB_T || region < 2 * f->kept) {
    eb_fp->kept += f->kept; /* its callees' survivors are now the caller's */
    return r;
  }
  eb_copy_mark = f->mark, eb_copy_end = eb_top, eb_copy_free = eb_scratch;
  r = eb_copy(r);
  for (V *scan = eb_scratch; scan < eb_copy_free;) {
    long raw = EB_RAW(scan), nf = EB_NFIELDS(scan);
    for (long i = 0; i < nf; i++) scan[1 + raw + i] = eb_copy(scan[1 + raw + i]);
    scan += 1 + raw + nf;
  }
  long kept = eb_copy_free - eb_scratch;
  memmove(f->mark, eb_scratch, kept * sizeof(V));
  eb_top = f->mark + kept;
  eb_collections++;
  eb_copied += kept;
  eb_fp->kept += kept;
  return r;
}
#define EB_ENTER eb_frame eb_f = {eb_top, 0, eb_fp}; eb_fp = &eb_f

/* A call to itself in tail position (51) is a jump: the parameters take the
   new values, and the region, which nothing older points into, keeps only
   what they reach (21c's collection at tail calls). The 2x rule is as at a
   return, against what the last collection kept. */
static void eb_tail(eb_frame *f, long n, V **ps, const V *vals) {
  V nv[n > 0 ? n : 1];
  for (long i = 0; i < n; i++) nv[i] = vals[i];
  long region = eb_top - f->mark;
  if (eb_top - eb_base > eb_peak) eb_peak = eb_top - eb_base;
  if (region > EB_T && region >= 2 * f->kept) {
    eb_copy_mark = f->mark, eb_copy_end = eb_top, eb_copy_free = eb_scratch;
    for (long i = 0; i < n; i++) nv[i] = eb_copy(nv[i]);
    for (V *scan = eb_scratch; scan < eb_copy_free;) {
      long raw = EB_RAW(scan), nf = EB_NFIELDS(scan);
      for (long j = 0; j < nf; j++) scan[1 + raw + j] = eb_copy(scan[1 + raw + j]);
      scan += 1 + raw + nf;
    }
    long kept = eb_copy_free - eb_scratch;
    memmove(f->mark, eb_scratch, kept * sizeof(V));
    eb_top = f->mark + kept;
    f->kept = kept;
    eb_collections++;
    eb_copied += kept;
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
static inline int eb_isint(V v) {
  return EB_ISFIX(v) || (EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == K_BOX);
}
static long eb_ival(V v, const char *who) {
  if (EB_ISFIX(v)) return EB_UNFIX(v);
  if (EB_ISPTR(v) && EB_KIND(EB_OBJ(v)) == K_BOX) return (long)EB_OBJ(v)[1];
  char m[96];
  snprintf(m, sizeof m, "%s expects integers", who);
  eb_trap(m);
  return 0;
}
/* +, - and * on two fixnums stay fixnums unless 63 bits overflow; then
   they are computed as i64, which traps on overflow as stage 0 does. */
static V eb_add(V a, V b) {
  long r;
  if (EB_ISFIX(a) && EB_ISFIX(b) && !__builtin_add_overflow((long)a, (long)b - 1, &r))
    return (V)r;
  if (__builtin_add_overflow(eb_ival(a, "+"), eb_ival(b, "+"), &r))
    eb_trap("integer overflow in +");
  return eb_int(r);
}
static V eb_sub(V a, V b) {
  long r;
  if (EB_ISFIX(a) && EB_ISFIX(b) && !__builtin_sub_overflow((long)a, (long)b - 1, &r))
    return (V)r;
  if (__builtin_sub_overflow(eb_ival(a, "-"), eb_ival(b, "-"), &r))
    eb_trap("integer overflow in -");
  return eb_int(r);
}
static V eb_mul(V a, V b) {
  long r;
  if (__builtin_mul_overflow(eb_ival(a, "*"), eb_ival(b, "*"), &r))
    eb_trap("integer overflow in *");
  return eb_int(r);
}
static V eb_div(V a, V b) { /* rounds towards minus infinity, as msp's / */
  long x = eb_ival(a, "/"), y = eb_ival(b, "/");
  if (y == 0) eb_trap("division by zero");
  if (x == LONG_MIN && y == -1) eb_trap("integer overflow in /");
  long q = x / y;
  return eb_int((x % y != 0 && (x < 0) != (y < 0)) ? q - 1 : q);
}
static V eb_mod(V a, V b) {
  long x = eb_ival(a, "mod"), y = eb_ival(b, "mod");
  if (y == 0) eb_trap("division by zero");
  if (y == -1) return EB_FIX(0);
  long r = x % y;
  return eb_int((r != 0 && (r < 0) != (y < 0)) ? r + y : r);
}
static inline long eb_cmp(V a, V b, const char *who) {
  if (EB_ISFIX(a) && EB_ISFIX(b)) return (long)a < (long)b ? -1 : a != b;
  long x = eb_ival(a, who), y = eb_ival(b, who);
  return x < y ? -1 : x != y;
}
#define eb_lt(a, b) EB_BOOL(eb_cmp((a), (b), "<") < 0)
#define eb_gt(a, b) EB_BOOL(eb_cmp((a), (b), ">") > 0)
#define eb_le(a, b) EB_BOOL(eb_cmp((a), (b), "<=") <= 0)
#define eb_ge(a, b) EB_BOOL(eb_cmp((a), (b), ">=") >= 0)
#define eb_num_eq(a, b) EB_BOOL(eb_cmp((a), (b), "=") == 0)

/* ------------------------------------------------------------- symbols */
static char **eb_sym_names;
static long eb_nsyms, eb_sym_cap;
static long *eb_sym_table, eb_sym_slots; /* open addressing: symbol number + 1, or 0 */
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
static inline V eb_cons(V a, V d) {
  V *p = eb_alloc(K_PAIR, 0, 2);
  p[1] = a, p[2] = d;
  return (V)p;
}
static inline V eb_car(V p) {
  if (!eb_kind_is(p, K_PAIR)) eb_trap("car of a non-pair");
  return EB_OBJ(p)[1];
}
static inline V eb_cdr(V p) {
  if (!eb_kind_is(p, K_PAIR)) eb_trap("cdr of a non-pair");
  return EB_OBJ(p)[2];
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
static V eb_vector(long n, const V *xs) {
  V *p = eb_alloc(K_VEC, 0, n);
  memcpy(p + 1, xs, n * sizeof(V));
  return (V)p;
}
static V eb_vector_ref(V v, V i) {
  if (!eb_kind_is(v, K_VEC)) eb_trap("vector-ref: not a vector");
  long k = eb_ival(i, "vector-ref");
  if (k < 0 || k >= EB_NFIELDS(EB_OBJ(v))) eb_trap("vector-ref: index out of range");
  return EB_OBJ(v)[1 + k];
}
static V eb_vector_length(V v) {
  if (!eb_kind_is(v, K_VEC)) eb_trap("vector-length: not a vector");
  return EB_FIX(EB_NFIELDS(EB_OBJ(v)));
}

static V eb_string_length(V s) {
  if (!eb_kind_is(s, K_STR)) eb_trap("string-length: not a string");
  return EB_FIX(EB_STR_LEN(s));
}
static V eb_string_ref(V s, V i) {
  if (!eb_kind_is(s, K_STR)) eb_trap("string-ref: not a string");
  long k = eb_ival(i, "string-ref");
  if (k < 0 || k >= EB_STR_LEN(s)) eb_trap("string-ref: index out of range");
  return EB_FIX((unsigned char)EB_STR_BYTES(s)[k]);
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
  long i = eb_ival(a, "substring"), j = eb_ival(z, "substring");
  if (i < 0 || i > j || j > EB_STR_LEN(s)) eb_trap("substring: out of range");
  return eb_string(EB_STR_BYTES(s) + i, j - i);
}
static V eb_string_concat(V xs) { /* the strings of list xs, joined */
  long len = 0;
  for (V p = xs; p != EB_NIL; p = eb_cdr(p)) {
    if (!eb_kind_is(EB_OBJ(p)[1], K_STR)) eb_trap("string-concat: not a string");
    len += EB_STR_LEN(EB_OBJ(p)[1]);
  }
  V *r = eb_alloc(K_STR, 1 + (len + 8) / 8, 0);
  r[1] = (V)len;
  char *d = (char *)(r + 2);
  for (V p = xs; p != EB_NIL; p = EB_OBJ(p)[2]) {
    memcpy(d, EB_STR_BYTES(EB_OBJ(p)[1]), EB_STR_LEN(EB_OBJ(p)[1]));
    d += EB_STR_LEN(EB_OBJ(p)[1]);
  }
  *d = 0;
  return (V)r;
}
static V eb_list_to_vector(V xs) {
  long n = 0;
  for (V p = xs; p != EB_NIL; p = eb_cdr(p)) n++;
  V *v = eb_alloc(K_VEC, 0, n);
  long i = 1;
  for (V p = xs; p != EB_NIL; p = EB_OBJ(p)[2]) v[i++] = EB_OBJ(p)[1];
  return (V)v;
}
static V eb_read_file(V path) { /* a file's bytes, as a string */
  if (!eb_kind_is(path, K_STR)) eb_trap("read-file: not a string");
  FILE *f = fopen(EB_STR_BYTES(path), "rb");
  if (!f) eb_trap("read-file: can't open the file");
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  V *p = eb_alloc(K_STR, 1 + (n + 8) / 8, 0);
  p[1] = (V)n;
  if (fread(p + 2, 1, n, f) != (size_t)n) eb_trap("read-file: short read");
  ((char *)(p + 2))[n] = 0;
  fclose(f);
  return (V)p;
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
  memcpy(p + 3, fv, n * sizeof(V));
  return (V)p;
}
static inline void *eb_code(V f, long arity) {
  if (!eb_kind_is(f, K_CLO)) eb_trap("not a function");
  if ((long)EB_OBJ(f)[2] != arity) eb_trap("arity: wrong number of arguments");
  return (void *)EB_OBJ(f)[1];
}
#define EB_CALL0(f) ((V(*)(V))eb_code((f), 0))(f)
#define EB_CALL1(f, a) ((V(*)(V, V))eb_code((f), 1))(f, a)
#define EB_CALL2(f, a, b) ((V(*)(V, V, V))eb_code((f), 2))(f, a, b)
#define EB_CALL3(f, a, b, c) ((V(*)(V, V, V, V))eb_code((f), 3))(f, a, b, c)
#define EB_CALL4(f, a, b, c, d) ((V(*)(V, V, V, V, V))eb_code((f), 4))(f, a, b, c, d)
static V eb_call(V f, long n, const V *a) {
  switch (n) {
  case 0: return EB_CALL0(f);
  case 1: return EB_CALL1(f, a[0]);
  case 2: return EB_CALL2(f, a[0], a[1]);
  case 3: return EB_CALL3(f, a[0], a[1], a[2]);
  case 4: return EB_CALL4(f, a[0], a[1], a[2], a[3]);
  }
  eb_trap("a call with more than 4 arguments");
  return EB_NIL;
}

/* A record (51): its tag, a symbol, then its fields. */
static V eb_make_record(long n, const V *xs) {
  if (n < 1 || !EB_ISSYM(xs[0])) eb_trap("make-record: the tag must be a symbol");
  V *p = eb_alloc(K_REC, 0, n);
  memcpy(p + 1, xs, n * sizeof(V));
  return (V)p;
}
static int eb_record_of(V v, V tag) { return eb_kind_is(v, K_REC) && EB_OBJ(v)[1] == tag; }
static V eb_record_get(V r, V tag, V i) {
  if (!eb_record_of(r, tag)) {
    char m[160];
    snprintf(m, sizeof m, "expected a %s", EB_ISSYM(tag) ? eb_sym_name(tag) : "record");
    eb_trap(m);
  }
  long k = eb_ival(i, "record-get");
  if (k < 0 || k >= EB_NFIELDS(EB_OBJ(r)) - 1) eb_trap("record-get: no such field");
  return EB_OBJ(r)[2 + k];
}
static int eb_record_in(V v, V tags) {
  if (!eb_kind_is(v, K_REC)) return 0;
  for (; eb_kind_is(tags, K_PAIR); tags = EB_OBJ(tags)[2])
    if (EB_OBJ(tags)[1] == EB_OBJ(v)[1]) return 1;
  return 0;
}
static V eb_record_tag(V r) {
  if (!eb_kind_is(r, K_REC)) eb_trap("record-tag: not a record");
  return EB_OBJ(r)[1];
}
static V eb_apply_list(V f, V xs) {
  V a[4];
  long n = 0;
  for (; eb_kind_is(xs, K_PAIR); xs = EB_OBJ(xs)[2]) {
    if (n == 4) eb_trap("apply: more than 4 arguments");
    a[n++] = EB_OBJ(xs)[1];
  }
  return eb_call(f, n, a);
}

/* ------------------------------------------------------------- equality */
static int eb_eqv(V a, V b) { /* eq?: atoms by value, as stage 0 does */
  if (a == b) return 1;
  if (eb_isint(a) && eb_isint(b)) return eb_ival(a, "eq?") == eb_ival(b, "eq?");
  if (eb_kind_is(a, K_STR) && eb_kind_is(b, K_STR))
    return EB_STR_LEN(a) == EB_STR_LEN(b) &&
           memcmp(EB_STR_BYTES(a), EB_STR_BYTES(b), EB_STR_LEN(a)) == 0;
  return 0;
}
static int eb_equal(V a, V b) {
  while (eb_kind_is(a, K_PAIR) && eb_kind_is(b, K_PAIR)) {
    if (!eb_equal(EB_OBJ(a)[1], EB_OBJ(b)[1])) return 0;
    a = EB_OBJ(a)[2], b = EB_OBJ(b)[2];
  }
  if (eb_kind_is(a, K_VEC) && eb_kind_is(b, K_VEC)) {
    long n = EB_NFIELDS(EB_OBJ(a));
    if (n != EB_NFIELDS(EB_OBJ(b))) return 0;
    for (long i = 0; i < n; i++)
      if (!eb_equal(EB_OBJ(a)[1 + i], EB_OBJ(b)[1 + i])) return 0;
    return 1;
  }
  if (eb_kind_is(a, K_REC) && eb_kind_is(b, K_REC)) {
    long n = EB_NFIELDS(EB_OBJ(a));
    if (n != EB_NFIELDS(EB_OBJ(b))) return 0;
    for (long i = 0; i < n; i++)
      if (!eb_equal(EB_OBJ(a)[1 + i], EB_OBJ(b)[1 + i])) return 0;
    return 1;
  }
  if (eb_kind_is(a, K_CLO) || eb_kind_is(b, K_CLO)) eb_trap("equal?: functions have no equality");
  return eb_eqv(a, b);
}

/* ------------------------------------------------------------- printing */
/* As stage 0's show and print: a string printed alone is its bytes; inside
   a list it is quoted, as Python's repr quotes it. */
static void eb_show(FILE *o, V v, int top) {
  if (v == EB_NIL) fputs("nil", o);
  else if (v == EB_TRUE) fputs("#t", o);
  else if (v == EB_FALSE) fputs("#f", o);
  else if (eb_isint(v)) fprintf(o, "%ld", eb_ival(v, "show"));
  else if (EB_ISSYM(v)) fputs(eb_sym_name(v), o);
  else if (eb_kind_is(v, K_STR)) {
    if (top) fwrite(EB_STR_BYTES(v), 1, EB_STR_LEN(v), o);
    else {
      fputc('\'', o);
      for (long i = 0; i < EB_STR_LEN(v); i++) {
        char c = EB_STR_BYTES(v)[i];
        if (c == '\'' || c == '\\') fputc('\\', o);
        if (c == '\n') fputs("\\n", o);
        else fputc(c, o);
      }
      fputc('\'', o);
    }
  } else if (eb_kind_is(v, K_PAIR)) {
    fputc('(', o);
    for (int first = 1; eb_kind_is(v, K_PAIR); v = EB_OBJ(v)[2], first = 0) {
      if (!first) fputc(' ', o);
      eb_show(o, EB_OBJ(v)[1], 0);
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
  } else if (eb_kind_is(v, K_REC)) {
    fputs("#<", o);
    for (long i = 0; i < EB_NFIELDS(EB_OBJ(v)); i++) {
      if (i) fputc(' ', o);
      eb_show(o, EB_OBJ(v)[1 + i], 0);
    }
    fputc('>', o);
  } else if (eb_kind_is(v, K_CLO)) fputs("#<fn>", o);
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
static V eb_error(long n, const V *xs) {
  static char buf[256];
  FILE *o = fmemopen(buf, sizeof buf - 1, "w");
  for (long i = 0; i < n; i++) {
    if (i) fputc(' ', o);
    eb_show(o, xs[i], 1);
  }
  fclose(o);
  eb_trap(buf);
  return EB_NIL;
}

/* ------------------------------------------------------------- for hosts */
/* hosted-load's view of values and of a call: a guard returns what
   trapped, or NULL with the result in *out. */
long eb_tag(V v) {
  if (v == EB_NIL) return 0;
  if (v == EB_TRUE || v == EB_FALSE) return 1;
  if (eb_isint(v)) return 2;
  if (EB_ISSYM(v)) return 3;
  if (EB_ISPTR(v)) return 3 + EB_KIND(EB_OBJ(v)); /* 4 pair 6 str 7 clo 8 vec 9 rec */
  return -1;
}
long eb_host_int(V v) { return eb_ival(v, "host"); }
V eb_host_mkint(long n) { return eb_int(n); }
V eb_host_cons(V a, V d) { return eb_cons(a, d); }
V eb_host_car(V p) { return EB_OBJ(p)[1]; }
V eb_host_cdr(V p) { return EB_OBJ(p)[2]; }
V eb_host_intern(const char *s) { return eb_intern(s); }
const char *eb_host_sym_name(V s) { return eb_sym_name(s); }
V eb_host_string(const char *s, long n) { return eb_string(s, n); }
long eb_host_str_len(V s) { return EB_STR_LEN(s); }
const char *eb_host_str_bytes(V s) { return EB_STR_BYTES(s); }
V eb_host_vector(long n, const V *xs) { return eb_vector(n, xs); }
long eb_host_vec_len(V v) { return EB_NFIELDS(EB_OBJ(v)); }
V eb_host_vec_ref(V v, long i) { return EB_OBJ(v)[1 + i]; }
V eb_host_record(long n, const V *xs) { return eb_make_record(n, xs); }
V *eb_host_top(void) { return eb_top; }
void eb_host_reset(V *mark) { eb_top = mark; } /* what one call made is dropped */
void eb_host_stats(long *out) {
  out[0] = eb_allocated, out[1] = eb_collections, out[2] = eb_copied, out[3] = eb_peak;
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

/* A unit defines these: its constants, made at load, and its expression. */
static void eb_unit_init(void);
static V eb_unit_main(void);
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
