/* 64-bit Windows (LLP64), where long is 32 bits: eb's i64 must still be 64 */
#include "build/kernels.c"
_Static_assert(sizeof *((msp_slice_i64 *)0)->p == 8, "eb's i64 is 64 bits");
_Static_assert(sizeof ((msp_slice_i64 *)0)->n == 8, "a slice's length is 64 bits");
