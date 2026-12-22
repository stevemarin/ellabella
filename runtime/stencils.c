/* stencils.c: the copy-and-patch tier's stencils (122), compiled by clang
   only when they change; runtime/stencils-gen.c turns the object file into
   the bytes between runtime/eb.c's stencils markers, so the native program
   still builds from the seed with cc alone.

     make stencils

   A stencil is one step of a compiled function: it works on the function's
   frame f (its parameters, then its temporaries) and ends by jumping to the
   next step, a tail call clang must make (musttail), so the steps run as one
   function's code at one stack depth. What a step needs to know is a hole:
   an address in the object file (H_A ...) that the tier patches with a slot,
   a constant, a runtime function or the next step's address. -mcmodel=large
   makes each one an absolute 64-bit relocation, patched anywhere in memory.
   Holes: A, B, C, D slots or counts; K a constant; FN a runtime function (or
   an address it writes); NEXT and ELSE the steps that follow. */
#include <stdint.h>

typedef uintptr_t V;
extern char H_A[], H_B[], H_C[], H_D[], H_K[], H_FN[];
extern V H_NEXT(V *f, void *x);
extern V H_ELSE(V *f, void *x);
#define A ((long)H_A)
#define B ((long)H_B)
#define C ((long)H_C)
#define D ((long)H_D)
#define K ((V)H_K)
#define NEXT __attribute__((musttail)) return H_NEXT(f, x)

V st_const(V *f, void *x) { /* f[A] = K: an immediate (a fixnum, a bool, nil, a symbol) */
  f[A] = K;
  NEXT;
}
V st_move(V *f, void *x) {
  f[A] = f[B];
  NEXT;
}
V st_call1(V *f, void *x) { /* f[A] = FN(f[B]) */
  f[A] = ((V(*)(V))H_FN)(f[B]);
  NEXT;
}
V st_call2(V *f, void *x) {
  f[A] = ((V(*)(V, V))H_FN)(f[B], f[C]);
  NEXT;
}
V st_call3(V *f, void *x) {
  f[A] = ((V(*)(V, V, V))H_FN)(f[B], f[C], f[D]);
  NEXT;
}
V st_callk(V *f, void *x) { /* f[A] = FN(K): a module-level name's value */
  f[A] = ((V(*)(V))H_FN)(K);
  NEXT;
}
V st_callv(V *f, void *x) { /* f[A] = FN(B, &f[C]): a primitive of any number of arguments */
  f[A] = ((V(*)(long, const V *))H_FN)(B, f + C);
  NEXT;
}
V st_apply(V *f, void *x) { /* f[A] = FN(f[B], C, &f[D]): a call of a function value */
  f[A] = ((V(*)(V, long, const V *))H_FN)(f[B], C, f + D);
  NEXT;
}
V st_tail(V *f, void *x) { /* FN(x, B, f, C, f[A]): its own parameters f[0..B) from f[C..], then NEXT, its
                               start; or, the function f[A] hot, ELSE: the call made through its tier */
  if (((int (*)(void *, long, V *, long, V))H_FN)(x, B, f, C, f[A])) NEXT;
  __attribute__((musttail)) return H_ELSE(f, x);
}
V st_pos(V *f, void *x) { /* *FN = K: the position an error is reported at */
  *(const char **)H_FN = (const char *)K;
  NEXT;
}
V st_branch(V *f, void *x) { /* FN(f[A], K) (a test's bool, K its form) ? NEXT : ELSE */
  if (((int (*)(V, const char *))H_FN)(f[A], (const char *)K)) NEXT;
  __attribute__((musttail)) return H_ELSE(f, x);
}
V st_jump(V *f, void *x) { NEXT; }
V st_ret(V *f, void *x) {
  (void)x;
  return f[A];
}
