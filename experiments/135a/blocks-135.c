/* the C 135 made of a u8 dot product and a filter's sum, for 135a's times */
#ifndef MSP_SLICE_U8
#define MSP_SLICE_U8
typedef struct { const uint8_t *p; int64_t n; } msp_slice_u8;
#endif

#ifndef MSP_SLICE_I8
#define MSP_SLICE_I8
typedef struct { const int8_t *p; int64_t n; } msp_slice_i8;
#endif

#ifndef MSP_LEFT
#define MSP_LEFT
/*@ requires 0 <= n; requires -1000000 <= c <= 1000000; assigns \nothing;
    ensures 0 <= \result <= n;
    ensures \result > 0 ==> 0 <= i && 0 <= i + c && i + c + \result <= m; */
static inline int64_t msp_left(int64_t n, int64_t i, int64_t c, int64_t m) {
  if (i < 0 || i > ((int64_t)1 << 62)) return 0;
  i += c;
  if (i < 0 || m <= i) return 0;
  return m - i < n ? m - i : n;
}
#endif

/*@ requires 0 <= a_1.n && \valid_read(a_1.p + (0 .. a_1.n - 1));
    requires 0 <= b_2.n && \valid_read(b_2.p + (0 .. b_2.n - 1));
    assigns \nothing;
    exits \true; */
int64_t dot8_135(msp_slice_u8 a_1, msp_slice_i8 b_2) {
  {
    int64_t x_4;
    int64_t x_5;
    int64_t x_6;
    x_4 = 0;
    x_5 = 0;
    x_6 = 0;
    { /* blocks in which nothing can overflow; the loop below does the rest, checked (135) */
      int64_t msp_n = INT64_MAX;
      msp_n = msp_left(msp_n, x_5, 0, a_1.n);
      msp_n = msp_left(msp_n, x_6, 0, b_2.n);
      /*@ loop invariant 0 <= msp_n; loop invariant msp_n > 0 ==> 0 <= x_5 && x_5 + msp_n <= a_1.n; loop invariant msp_n > 0 ==> 0 <= x_6 && x_6 + msp_n <= b_2.n; loop invariant \at(x_5, LoopEntry) <= x_5; loop invariant \at(x_6, LoopEntry) <= x_6; loop assigns msp_n, x_5, x_6, x_4; loop variant msp_n; */
      while (msp_n > 0) {
        int64_t msp_e = msp_n < 1024 ? msp_n : 1024;
        uint64_t msp_x_4 = 0;
        if (((uint64_t)x_4 + ((uint64_t)1 << 62)) >> 63) break;
    #pragma omp simd reduction(+:msp_x_4)
        /*@ loop invariant 0 <= msp_j <= msp_e; loop assigns msp_j, msp_x_4; loop variant msp_e - msp_j; */
        for (int64_t msp_j = 0; msp_j < msp_e; msp_j++) {
          const int64_t t_7 = (int64_t)a_1.p[x_5 + msp_j];
          const int64_t t_8 = (int64_t)b_2.p[x_6 + msp_j];
          const int64_t t_9 = ((int64_t)((uint64_t)t_7 * (uint64_t)t_8));
          msp_x_4 += (uint64_t)t_9;
        }
        x_4 = msp_add(x_4, (int64_t)msp_x_4);
        x_5 += msp_e;
        x_6 += msp_e;
        msp_n -= msp_e;
      }
    }
    /*@ loop invariant 0 <= x_5; loop invariant 0 <= x_6; loop assigns x_4, x_5, x_6; loop variant a_1.n - x_5; */
    while (1) {
      if ((x_5 >= a_1.n)) {
        return x_4;
      } else if ((x_6 >= b_2.n)) {
        return x_4;
      } else {
        uint8_t t_7 = a_1.p[msp_proof(x_5, a_1.n)];
        int8_t t_8 = b_2.p[msp_proof(x_6, b_2.n)];
        int64_t t_9 = msp_mul(t_7, t_8);
        x_4 = msp_add(x_4, t_9);
        x_5 = (x_5 + 1);
        x_6 = (x_6 + 1);
        continue;
      }
    }
  }
}

#ifndef MSP_SLICE_I64
#define MSP_SLICE_I64
typedef struct { const int64_t *p; int64_t n; } msp_slice_i64;
#endif

/*@ requires 0 <= xs_1.n && \valid_read(xs_1.p + (0 .. xs_1.n - 1));
    assigns \nothing;
    exits \true; */
int64_t evens_135(msp_slice_i64 xs_1) {
  {
    int64_t x_3;
    int64_t x_4;
    x_3 = 0;
    x_4 = 0;
    /*@ loop invariant 0 <= x_4; loop assigns x_3, x_4; loop variant xs_1.n - x_4; */
    while (1) {
      if ((x_4 >= xs_1.n)) {
        return x_3;
      } else {
        int64_t t_5 = xs_1.p[msp_proof(x_4, xs_1.n)];
        if ((msp_mod(t_5, 2) == 0)) {
          x_3 = msp_add(x_3, t_5);
          x_4 = (x_4 + 1);
          continue;
        } else {
          x_4 = (x_4 + 1);
          continue;
        }
      }
    }
  }
}
