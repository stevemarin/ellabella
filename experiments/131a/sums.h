#ifndef SUMS131A_H
#define SUMS131A_H
/* 131a: functions over a pointer and its count, which the fuzzer draws as
   arrays. WP has no loop invariant to prove them with. */
/*@ requires 0 <= n <= 64;
    requires \valid_read(xs + (0 .. n-1));
    assigns \nothing;
    ensures n == 0 ==> \result == 0; */
__attribute__((access(read_only, 1, 2)))
static inline long sum_all(const long *xs, long n) { long s = 0; for (long i = 0; i < n; i++) s += xs[i]; return s; }
/* wrong: elements may be negative */
/*@ requires 0 <= n <= 64;
    requires \valid_read(xs + (0 .. n-1));
    assigns \nothing;
    ensures \result >= 0; */
__attribute__((access(read_only, 1, 2)))
static inline long sum_pos(const long *xs, long n) { long s = 0; for (long i = 0; i < n; i++) s += xs[i]; return s; }
#endif
