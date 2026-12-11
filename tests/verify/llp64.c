/* 64-bit Windows (LLP64): is eb's i64 still 64 bits? */
#include "build/kernels.c"
_Static_assert(sizeof(long) == 8, "eb i64 is long: 64 bits needed");
