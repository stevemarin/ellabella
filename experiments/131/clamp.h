/* 131: a C function with its body and its contract: c-import grades it
   verified when Frama-C's WP proves the body meets the contract. */
/*@ requires lo <= hi;
    assigns \nothing;
    ensures in_range: lo <= \result <= hi;
    ensures kept: lo <= x <= hi ==> \result == x; */
static inline long clamp(long x, long lo, long hi) { return x < lo ? lo : x > hi ? hi : x; }
