#ifndef MSP_C_PRELUDE
#define MSP_C_PRELUDE
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
/* eb's i64 is int64_t: long is 32 bits on 64-bit Windows */
typedef struct { const char *p; int64_t n; } msp_str;
/* A slice a C caller builds from an array (79): MSP_SLICE(msp_slice_i64, xs)
   is {xs, its length}, counted by sizeof, so the length can't be wrong.
   Given a pointer, whose sizeof isn't its array's, it doesn't compile (GCC
   and Clang): a pointer's length is still the caller's to give. */
#if defined(__GNUC__) && !defined(__FRAMAC__)
#define MSP_COUNT(a)                                                                     \
  (sizeof(a) / sizeof((a)[0]) +                                                          \
   0 * sizeof(struct {                                                                   \
     _Static_assert(!__builtin_types_compatible_p(__typeof__(a), __typeof__(&(a)[0])), \
                    "MSP_SLICE needs an array, not a pointer");                        \
     int msp_;                                                                           \
   }))
#else
#define MSP_COUNT(a) (sizeof(a) / sizeof((a)[0]))
#endif
#define MSP_SLICE(T, a) ((T){(a), (int64_t)MSP_COUNT(a)})
/* A trap (36): an integer overflow, a division by zero or an index out of
   range stops the program, where stage 0 raises an error. Define MSP_TRAP
   before this to do something else (c-load does, to raise the error).
   msp_trap's contract says a trap ends the program: it exits, it doesn't
   return or hang (Frama-C reads abort as not terminating). */
/*@ terminates \true;
    assigns \nothing;
    exits \true;
    ensures \false; */
#ifdef __FRAMAC__
void msp_trap(const char *what);
#else
_Noreturn static inline void msp_trap(const char *what) {
  (void)what;
  __builtin_trap();
}
#endif
#ifndef MSP_TRAP
#define MSP_TRAP(what) msp_trap(what)
#define MSP_TRAP_EXITS 1 /* so a thread can trap (138a) */
#endif
/* integers are i64 and trap on overflow; +% -% *% wrap (36). GCC's and
   Clang's builtins, or, under MSP_PORTABLE (and for Frama-C, which doesn't
   know them), the same in standard C. */
#if defined(__FRAMAC__) || !defined(__GNUC__)
#define MSP_PORTABLE 1
#endif
#ifdef MSP_PORTABLE
/*@ assigns \nothing;
    ensures \result == a + b;
    exits \true; */
static inline int64_t msp_add(int64_t a, int64_t b) {
  if ((b > 0 && a > INT64_MAX - b) || (b < 0 && a < INT64_MIN - b))
    MSP_TRAP("integer overflow in +");
  return a + b;
}
/*@ assigns \nothing;
    ensures \result == a - b;
    exits \true; */
static inline int64_t msp_sub(int64_t a, int64_t b) {
  if ((b < 0 && a > INT64_MAX + b) || (b > 0 && a < INT64_MIN + b))
    MSP_TRAP("integer overflow in -");
  return a - b;
}
/*@ assigns \nothing;
    ensures \result == a * b;
    exits \true; */
static inline int64_t msp_mul(int64_t a, int64_t b) {
  if (a > 0) {
    if (b > 0) {
      if (a > INT64_MAX / b) MSP_TRAP("integer overflow in *");
    } else if (b < INT64_MIN / a) MSP_TRAP("integer overflow in *");
  } else if (a < 0) {
    if (b > 0) {
      if (a < INT64_MIN / b) MSP_TRAP("integer overflow in *");
    } else if (b != 0 && a < INT64_MAX / b) MSP_TRAP("integer overflow in *");
  }
  return a * b;
}
#else
static inline int64_t msp_add(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_add_overflow(a, b, &r)) MSP_TRAP("integer overflow in +");
  return r;
}
static inline int64_t msp_sub(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_sub_overflow(a, b, &r)) MSP_TRAP("integer overflow in -");
  return r;
}
static inline int64_t msp_mul(int64_t a, int64_t b) {
  int64_t r;
  if (__builtin_mul_overflow(a, b, &r)) MSP_TRAP("integer overflow in *");
  return r;
}
#endif
/* msp's / and mod round towards minus infinity; C's towards zero */
/*@ assigns \nothing;
    exits \true; */
static inline int64_t msp_div(int64_t a, int64_t b) {
  if (b == 0) MSP_TRAP("division by zero");
  if (a == INT64_MIN && b == -1) MSP_TRAP("integer overflow in /");
  int64_t q = a / b;
  return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q;
}
/*@ assigns \nothing;
    exits \true; */
static inline int64_t msp_mod(int64_t a, int64_t b) {
  if (b == 0) MSP_TRAP("division by zero");
  if (b == -1) return 0; /* INT64_MIN % -1 overflows in C */
  int64_t r = a % b;
  return (r != 0 && (r < 0) != (b < 0)) ? r + b : r;
}
/* sized integers (48): as-t narrows, checked; a u64 read is an i64 */
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline int8_t msp_as_i8(int64_t x) {
  if (x < INT8_MIN || x > INT8_MAX) MSP_TRAP("as-i8: out of i8 range");
  return (int8_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline int16_t msp_as_i16(int64_t x) {
  if (x < INT16_MIN || x > INT16_MAX) MSP_TRAP("as-i16: out of i16 range");
  return (int16_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline int32_t msp_as_i32(int64_t x) {
  if (x < INT32_MIN || x > INT32_MAX) MSP_TRAP("as-i32: out of i32 range");
  return (int32_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline uint8_t msp_as_u8(int64_t x) {
  if (x < 0 || x > UINT8_MAX) MSP_TRAP("as-u8: out of u8 range");
  return (uint8_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline uint16_t msp_as_u16(int64_t x) {
  if (x < 0 || x > UINT16_MAX) MSP_TRAP("as-u16: out of u16 range");
  return (uint16_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline uint32_t msp_as_u32(int64_t x) {
  if (x < 0 || x > (int64_t)UINT32_MAX) MSP_TRAP("as-u32: out of u32 range");
  return (uint32_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline uint64_t msp_as_u64(int64_t x) {
  if (x < 0 || x > INT64_MAX) MSP_TRAP("as-u64: out of u64 range");
  return (uint64_t)x;
}
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline int64_t msp_from_u64(uint64_t x) {
  if (x > (uint64_t)INT64_MAX) MSP_TRAP("a u64 out of i64 range");
  return (int64_t)x;
}
/* a slice index, checked: out of range traps (unless proved: 28) */
/*@ assigns \nothing;
    ensures \result == i && 0 <= i < n;
    exits \true; */
static inline int64_t msp_idx(int64_t i, int64_t n) {
  if (i < 0 || i >= n) MSP_TRAP("index out of range");
  return i;
}
/* a proved index: checked only in a debug build, where a false proof traps
   (42). So is a kernel's precondition that an inout slice shares no memory
   with another slice argument: stage 0 copies, C doesn't. */
#ifdef MSP_CHECK_PROOFS
/*@ assigns \nothing;
    ensures \result == i && 0 <= i < n;
    exits \true; */
static inline int64_t msp_proof(int64_t i, int64_t n) {
  if (i < 0 || i >= n) MSP_TRAP("false proof: index out of range");
  return i;
}
/*@ assigns \nothing;
    exits \true; */
static inline void msp_separate(const void *p, int64_t n, const void *q, int64_t m) {
  uintptr_t a = (uintptr_t)p, b = (uintptr_t)q;
  if (n > 0 && m > 0 && a < b + (uintptr_t)m && b < a + (uintptr_t)n)
    MSP_TRAP("an inout slice shares memory with another argument");
}
#define MSP_SEPARATE(x, y) \
  msp_separate((x).p, (x).n * (int64_t)sizeof *(x).p, (y).p, (y).n * (int64_t)sizeof *(y).p)
#else
#define msp_proof(i, n) (i)
#define MSP_SEPARATE(x, y) ((void)0)
#endif
/* an i64 passed to a C int parameter (39) */
/*@ assigns \nothing;
    ensures \result == x;
    exits \true; */
static inline int msp_i32(int64_t x) {
  if (x < INT_MIN || x > INT_MAX) MSP_TRAP("argument out of int range");
  return (int)x;
}
#endif
