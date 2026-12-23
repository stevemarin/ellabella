#ifndef CLAMPS131A_H
#define CLAMPS131A_H
/* 131a: contracts a kernel's proof uses, for experiments/131a-c-proofs-in-kernels.msp */
/* proved by WP: c-import grades it verified */
/*@ requires lo <= hi;
    assigns \nothing;
    ensures lo <= \result <= hi; */
static inline long clamp(long x, long lo, long hi) { return x < lo ? lo : x > hi ? hi : x; }
/* the same contract, but loops WP has no invariant for: graded tested */
/*@ requires -1000 <= x <= 1000;
    requires 0 <= lo <= hi <= 1000;
    assigns \nothing;
    ensures lo <= \result <= hi; */
static inline long clamp_slow(long x, long lo, long hi) {
  long r = x;
  while (r < lo) r++;
  while (r > hi) r--;
  return r;
}
#endif
