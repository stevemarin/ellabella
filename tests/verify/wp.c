/* tests/verify: what an annotating CGen would emit for five kernels of
   kernels.msp, written by hand. Bodies as CGen emits them in
   build/kernels.c (keep them in step), but each goto loop is a while (1),
   which WP needs (it refuses CGen's goto loops as non-natural), and:
     - slices: requires valid memory for their length, separated from an
       inout slice (the aliasing finding);
     - loops: invariants from the facts the library's proof already holds;
     - the prelude: portable checked arithmetic with contracts.
   tests/verify.py runs frama-c -wp -wp-rte on it. */
#include <limits.h>

typedef struct { const long *p; long n; } msp_slice_long;
typedef struct { long *p; long n; } msp_mslice_long;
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
static long msp_add(long a, long b) {
  if ((b > 0 && a > LONG_MAX - b) || (b < 0 && a < LONG_MIN - b)) msp_trap();
  return a + b;
}
/*@ assigns \nothing;
    ensures \result == a - b;
    exits \true; */
static long msp_sub(long a, long b) {
  if ((b < 0 && a > LONG_MAX + b) || (b > 0 && a < LONG_MIN + b)) msp_trap();
  return a - b;
}
/*@ assigns \nothing;
    ensures \result == a * b;
    exits \true; */
static long msp_mul(long a, long b) {
  if (a > 0) {
    if (b > 0) { if (a > LONG_MAX / b) msp_trap(); }
    else if (b < LONG_MIN / a) msp_trap();
  } else if (a < 0) {
    if (b > 0) { if (a < LONG_MIN / b) msp_trap(); }
    else if (b != 0 && a < LONG_MAX / b) msp_trap();
  }
  return a * b;
}

/* ---- s-indices (40): the loop tests i against the least length */
/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= b_2.n && \valid_read(b_2.p + (0 .. b_2.n - 1));
    assigns \nothing;
    exits \true; */
long dot_indices(msp_slice_long a_1, msp_slice_long b_2) {
  long x_4 = 0, x_5 = 0;
  /*@ loop invariant 0 <= x_5;
      loop invariant x_5 <= a_1.n || x_5 == 0;
      loop assigns x_4, x_5;
      loop variant a_1.n - x_5; */
  while (1) {
    long n_6 = b_2.n;
    if (x_5 >= ((a_1.n < n_6) ? a_1.n : n_6)) return x_4;
    long t_7 = msp_mul(a_1.p[msp_proof(x_5, a_1.n)], b_2.p[msp_proof(x_5, b_2.n)]);
    x_4 = msp_add(x_4, t_7);
    x_5 = (x_5 + 1);
  }
}

/* ---- with-length 3 and s-windows 3 (40) */
/*@ requires 0 <= w_1.n && \valid_read(w_1.p + (0 .. w_1.n - 1));
    requires 0 <= x_2.n && \valid_read(x_2.p + (0 .. x_2.n - 1));
    assigns \nothing;
    exits \true; */
long conv3_proved(msp_slice_long w_1, msp_slice_long x_2) {
  if (w_1.n < 3) msp_trap();
  long x_4 = 0, x_5 = 0;
  /*@ loop invariant 0 <= x_5;
      loop assigns x_4, x_5;
      loop variant x_2.n - x_5; */
  while (1) {
    if (x_5 >= msp_sub(x_2.n, 2)) return x_4;
    long t_6 = msp_add(msp_mul(w_1.p[msp_proof(2, w_1.n)], x_2.p[msp_proof((x_5 + 2), x_2.n)]),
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
    exits \true; */
long smooth_guarded(msp_slice_long a_1, msp_mslice_long out_2) {
  long start_3 = 1;
  long end_4 = msp_sub(a_1.n, 1);
  if (!((start_3 >= end_4) || ((0 <= msp_add(start_3, (-1))) && ((msp_add(end_4, 1) <= a_1.n) && (msp_add(end_4, 1) <= out_2.n)))))
    msp_trap();
  long x_6 = 0, x_7 = start_3;
  /*@ loop invariant start_3 <= x_7;
      loop invariant start_3 < end_4 ==> x_7 <= end_4;
      loop invariant start_3 < end_4 ==>
        0 <= start_3 - 1 && end_4 + 1 <= a_1.n && end_4 + 1 <= out_2.n;
      loop assigns x_6, x_7, out_2.p[0 .. out_2.n - 1];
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
long add_into(msp_slice_long a_1, msp_slice_long b_2, msp_mslice_long out_3) {
  if (b_2.n < a_1.n) msp_trap();
  if (out_3.n < a_1.n) msp_trap();
  long i_5 = 0, acc_6 = 0;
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
long gather(msp_slice_long a_1, msp_slice_long perm_2, msp_mslice_long out_3) {
  if (out_3.n < perm_2.n) msp_trap();
  long i_5 = 0, acc_6 = 0;
  /*@ loop invariant 0 <= i_5 <= perm_2.n;
      loop invariant perm_2.n <= out_3.n;
      loop assigns i_5, acc_6, out_3.p[0 .. out_3.n - 1];
      loop variant perm_2.n - i_5; */
  while (1) {
    if (i_5 >= perm_2.n) return acc_6;
    long j_7 = perm_2.p[msp_proof(i_5, perm_2.n)];
    out_3.p[msp_proof(i_5, out_3.n)] = a_1.p[msp_proof(j_7, a_1.n)];
    i_5 = msp_add(i_5, 1);
    acc_6 = msp_add(acc_6, 1);
  }
}
