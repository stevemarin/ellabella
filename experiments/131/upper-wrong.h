/* 131: toupper with a wrong contract, which the fuzzer refutes: not every
   result is a capital. */
#include <ctype.h>
#undef toupper
/*@ requires 0 <= c <= 255;
    assigns \result \from c;
    ensures upper: 'A' <= \result <= 'Z'; */
int toupper(int c);
