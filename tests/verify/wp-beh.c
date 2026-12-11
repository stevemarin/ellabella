/* tests/verify: wp.c plus behaviour, by hand. The stage-0 meaning of
   dot_indices and smooth_guarded as logic (the Models axiomatic), a
   postcondition that each returns or writes it, and loop invariants tying
   the loop's state to it. The kernels are wp.c's: keep the two in step.
   tests/verify.py runs frama-c -wp -wp-rte on it. */
#include <stdint.h>

typedef struct { const int64_t *p; int64_t n; } msp_slice_i64;
typedef struct { int64_t *p; int64_t n; } msp_mslice_i64;
#define msp_proof(i, n) (i)
/* A trap ends the program: it exits, it doesn't hang. */
/*@ terminates \true;
    assigns \nothing;
    exits \true;
    ensures \false; */
void msp_trap(void);

/* ---- the prelude: a trap is msp_trap(); each returns only without overflow */
/*@ assigns \nothing;
    ensures \result == a + b;
    exits \true; */
static int64_t msp_add(int64_t a, int64_t b) {
  if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b)) msp_trap();
  return a + b;
}
/*@ assigns \nothing;
    ensures \result == a - b;
    exits \true; */
static int64_t msp_sub(int64_t a, int64_t b) {
  if ((b < 0 && a > INT64_MAX + b) || (b > 0 && a < INT64_MIN + b)) msp_trap();
  return a - b;
}
/*@ assigns \nothing;
    ensures \result == a * b;
    exits \true; */
static int64_t msp_mul(int64_t a, int64_t b) {
  if (a > 0) {
    if (b > 0) { if (a > INT64_MAX / b) msp_trap(); }
    else if (b < INT64_MIN / a) msp_trap();
  } else if (a < 0) {
    if (b > 0) { if (a < INT64_MIN / b) msp_trap(); }
    else if (b != 0 && a < INT64_MAX / b) msp_trap();
  }
  return a * b;
}

/* ---- the stage-0 meaning, as logic (math integers: a normal return means
   nothing overflowed, since every operation traps instead) */
/*@ axiomatic Models {
      logic integer dot_model(int64_t *a, int64_t *b, integer n) reads a[0 .. n-1], b[0 .. n-1];
      axiom dot_0: \forall int64_t *a, *b; dot_model(a, b, 0) == 0;
      axiom dot_s: \forall int64_t *a, *b, integer n; n > 0 ==>
        dot_model(a, b, n) == dot_model(a, b, n - 1) + a[n-1] * b[n-1];
    } */
/*@ logic integer imin(integer x, integer y) = x < y ? x : y; */

/* ---- s-indices (40): the loop tests i against the least length */
/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= b_2.n && \valid_read(b_2.p + (0 .. b_2.n - 1));
    assigns \nothing;
    exits \true;
    ensures \result == dot_model((int64_t *)a_1.p, (int64_t *)b_2.p, imin(a_1.n, b_2.n)); */
int64_t dot_indices(msp_slice_i64 a_1, msp_slice_i64 b_2) {
  int64_t x_4 = 0, x_5 = 0;
  /*@ loop invariant 0 <= x_5;
      loop invariant x_5 <= imin(a_1.n, b_2.n) || x_5 == 0;
      loop invariant x_4 == dot_model((int64_t *)a_1.p, (int64_t *)b_2.p, x_5);
      loop assigns x_4, x_5;
      loop variant a_1.n - x_5; */
  while (1) {
    int64_t n_6 = b_2.n;
    if (x_5 >= ((a_1.n < n_6) ? a_1.n : n_6)) return x_4;
    int64_t t_7 = msp_mul(a_1.p[msp_proof(x_5, a_1.n)], b_2.p[msp_proof(x_5, b_2.n)]);
    x_4 = msp_add(x_4, t_7);
    x_5 = (x_5 + 1);
  }
}

/* ---- with-length 3 and s-windows 3 (40) */
/*@ requires 0 <= w_1.n && \valid_read(w_1.p + (0 .. w_1.n - 1));
    requires 0 <= x_2.n && \valid_read(x_2.p + (0 .. x_2.n - 1));
    assigns \nothing;
    exits \true; */
int64_t conv3_proved(msp_slice_i64 w_1, msp_slice_i64 x_2) {
  if (w_1.n < 3) msp_trap();
  int64_t x_4 = 0, x_5 = 0;
  /*@ loop invariant 0 <= x_5;
      loop assigns x_4, x_5;
      loop variant x_2.n - x_5; */
  while (1) {
    if (x_5 >= msp_sub(x_2.n, 2)) return x_4;
    int64_t t_6 = msp_add(msp_mul(w_1.p[msp_proof(2, w_1.n)], x_2.p[msp_proof((x_5 + 2), x_2.n)]),
               msp_add(msp_mul(w_1.p[msp_proof(1, w_1.n)], x_2.p[msp_proof((x_5 + 1), x_2.n)]),
               msp_add(msp_mul(w_1.p[msp_proof(0, w_1.n)], x_2.p[msp_proof(x_5, x_2.n)]), 0)));
    x_4 = msp_add(x_4, t_6);
    x_5 = (x_5 + 1);
  }
}

/* ---- s-guarded 1 .. n-1, offsets -1 .. 1, over a and out (42) */
/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= out_2.n && \valid(out_2.p + (0 .. out_2.n - 1));
    requires \separated(out_2.p + (0 .. out_2.n - 1), a_1.p + (0 .. a_1.n - 1));
    assigns out_2.p[0 .. out_2.n - 1];
    exits \true;
    ensures \forall integer i; 1 <= i < a_1.n - 1 ==>
      out_2.p[i] == a_1.p[i-1] + a_1.p[i+1] - 2 * a_1.p[i];
    ensures \forall integer i; 0 <= i < out_2.n && !(1 <= i < a_1.n - 1) ==>
      out_2.p[i] == \old(out_2.p[i]);
    ensures \result == (a_1.n > 2 ? a_1.n - 2 : 0); */
int64_t smooth_guarded(msp_slice_i64 a_1, msp_mslice_i64 out_2) {
  int64_t start_3 = 1;
  int64_t end_4 = msp_sub(a_1.n, 1);
  if (!((start_3 >= end_4) || ((0 <= msp_add(start_3, (-1))) && ((msp_add(end_4, 1) <= a_1.n) && (msp_add(end_4, 1) <= out_2.n)))))
    msp_trap();
  int64_t x_6 = 0, x_7 = start_3;
  /*@ loop invariant start_3 <= x_7;
      loop invariant start_3 < end_4 ==> x_7 <= end_4;
      loop invariant start_3 < end_4 ==>
        0 <= start_3 - 1 && end_4 + 1 <= a_1.n && end_4 + 1 <= out_2.n;
      loop invariant start_3 < end_4 ==> x_6 == x_7 - 1;
      loop invariant start_3 >= end_4 ==> x_6 == 0 && x_7 == start_3;
      loop invariant \forall integer i; 1 <= i < x_7 && i < a_1.n - 1 ==>
        out_2.p[i] == a_1.p[i-1] + a_1.p[i+1] - 2 * a_1.p[i];
      loop invariant \forall integer i; 0 <= i < out_2.n && !(1 <= i < x_7) ==>
        out_2.p[i] == \at(out_2.p[i], Pre);
      loop assigns x_6, x_7, out_2.p[1 .. out_2.n - 1];
      loop variant end_4 - x_7; */
  while (1) {
    if (x_7 >= end_4) return x_6;
    out_2.p[msp_proof(x_7, out_2.n)] =
      msp_sub(msp_add(a_1.p[msp_proof((x_7 + (-1)), a_1.n)], a_1.p[msp_proof((x_7 + 1), a_1.n)]),
              msp_mul(2, a_1.p[msp_proof(x_7, a_1.n)]));
    x_6 = msp_add(x_6, 1);
    x_7 = (x_7 + 1);
  }
}

/* ---- fold-index over a, guard-longer for b and out (42) */
/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= b_2.n && \valid_read(b_2.p + (0 .. b_2.n - 1));
    requires 0 <= out_3.n && \valid(out_3.p + (0 .. out_3.n - 1));
    requires \separated(out_3.p + (0 .. out_3.n - 1), a_1.p + (0 .. a_1.n - 1));
    requires \separated(out_3.p + (0 .. out_3.n - 1), b_2.p + (0 .. b_2.n - 1));
    assigns out_3.p[0 .. out_3.n - 1];
    exits \true; */
int64_t add_into(msp_slice_i64 a_1, msp_slice_i64 b_2, msp_mslice_i64 out_3) {
  if (b_2.n < a_1.n) msp_trap();
  if (out_3.n < a_1.n) msp_trap();
  int64_t i_5 = 0, acc_6 = 0;
  /*@ loop invariant 0 <= i_5 <= a_1.n;
      loop invariant a_1.n <= b_2.n && a_1.n <= out_3.n;
      loop assigns i_5, acc_6, out_3.p[0 .. out_3.n - 1];
      loop variant a_1.n - i_5; */
  while (1) {
    if (i_5 >= a_1.n) return acc_6;
    out_3.p[msp_proof(i_5, out_3.n)] = msp_add(a_1.p[msp_proof(i_5, a_1.n)], b_2.p[msp_proof(i_5, b_2.n)]);
    i_5 = msp_add(i_5, 1);
    acc_6 = msp_add(acc_6, 1);
  }
}

/* ---- fold-index over perm, and a proof trust-index made (42). Without
   TRUST_AS_PRECONDITION the claim is unchecked; with it, the claim becomes
   what the C caller must establish. */
/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= perm_2.n && \valid_read(perm_2.p + (0 .. perm_2.n - 1));
    requires 0 <= out_3.n && \valid(out_3.p + (0 .. out_3.n - 1));
    requires \separated(out_3.p + (0 .. out_3.n - 1), a_1.p + (0 .. a_1.n - 1));
    requires \separated(out_3.p + (0 .. out_3.n - 1), perm_2.p + (0 .. perm_2.n - 1));
#ifdef TRUST_AS_PRECONDITION
    requires \forall integer k; 0 <= k < perm_2.n ==> 0 <= perm_2.p[k] < a_1.n;
#endif
    assigns out_3.p[0 .. out_3.n - 1];
    exits \true; */
int64_t gather(msp_slice_i64 a_1, msp_slice_i64 perm_2, msp_mslice_i64 out_3) {
  if (out_3.n < perm_2.n) msp_trap();
  int64_t i_5 = 0, acc_6 = 0;
  /*@ loop invariant 0 <= i_5 <= perm_2.n;
      loop invariant perm_2.n <= out_3.n;
      loop assigns i_5, acc_6, out_3.p[0 .. out_3.n - 1];
      loop variant perm_2.n - i_5; */
  while (1) {
    if (i_5 >= perm_2.n) return acc_6;
    int64_t j_7 = perm_2.p[msp_proof(i_5, perm_2.n)];
    out_3.p[msp_proof(i_5, out_3.n)] = a_1.p[msp_proof(j_7, a_1.n)];
    i_5 = msp_add(i_5, 1);
    acc_6 = msp_add(acc_6, 1);
  }
}
