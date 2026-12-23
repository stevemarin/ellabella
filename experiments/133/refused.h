/* 133: C the translation has no Core for */
struct pair { int a, b; };
static inline int bump(int *p) { *p = 1; return 0; }
static inline int by_case(int x) { switch (x) { case 1: return 2; default: return 3; } }
static inline unsigned rotate(unsigned x) { unsigned n = x & 31; return x << n; }
static inline int first_of(struct pair *p) { return p->a; }
static inline double half(double x) { return x / 2; }
