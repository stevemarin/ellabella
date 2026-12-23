/* 131: <ctype.h>'s toupper, with no body here (it is the C library's): with
   nothing to prove, c-import grades its contract by fuzzing, a harness
   made from the contract calling it under ASan and UBSan. */
#include <ctype.h>
#undef toupper
/*@ requires 0 <= c <= 255;
    assigns \result \from c;
    behavior lower:
      assumes 'a' <= c <= 'z';
      ensures \result == c - 'a' + 'A';
    behavior other:
      assumes c < 'a' || c > 'z';
      ensures \result == c; */
int toupper(int c);
