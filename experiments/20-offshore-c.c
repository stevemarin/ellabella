/* Hand-written C for experiment 20: what a C programmer would write for the
   same tasks, without a generator. 20-offshore-c.msp times these against
   the C that ellabella generates. */

/* ---- 01: x^n by repeated squaring, n known only at run time */
long power_hand(long n, long x) {
  long r = 1;
  while (n > 0) {
    if (n & 1) r *= x;
    x *= x;
    n >>= 1;
  }
  return r;
}

/* ---- 06: Kernighan and Pike's matcher, as in "The Practice of Programming"
   (1999), section 9.2: literal characters, '.', '*', '^' and '$'. */
static int matchhere(const char *re, const char *text);

static int matchstar(int c, const char *re, const char *text) {
  do { /* a * matches zero or more instances */
    if (matchhere(re, text)) return 1;
  } while (*text != '\0' && (*text++ == c || c == '.'));
  return 0;
}

static int matchhere(const char *re, const char *text) {
  if (re[0] == '\0') return 1;
  if (re[1] == '*') return matchstar(re[0], re + 2, text);
  if (re[0] == '$' && re[1] == '\0') return *text == '\0';
  if (*text != '\0' && (re[0] == '.' || re[0] == *text))
    return matchhere(re + 1, text + 1);
  return 0;
}

int match_hand(const char *re, const char *text) {
  if (re[0] == '^') return matchhere(re + 1, text);
  do { /* must look even if string is empty */
    if (matchhere(re, text)) return 1;
  } while (*text++ != '\0');
  return 0;
}

/* ---- 17: the three stream pipelines, as loops */
long sq_evens_hand(long n) { /* sum of squares of evens below n */
  long acc = 0;
  for (long i = 0; i < n; i++)
    if (i % 2 == 0) acc += i * i;
  return acc;
}

long tri_sum_hand(long n) { /* sum of x*y for y < x < n */
  long acc = 0;
  for (long x = 0; x < n; x++)
    for (long y = 0; y < x; y++) acc += x * y;
  return acc;
}

/* zip of two nested streams, summing products: the first stream is
   i for i < x for x < n, the second is j for y <= j < m for y < m. Each
   stream's position is kept by hand, since C has no generators. */
long zz_hand(long n, long m) {
  long acc = 0;
  long x = 0, i = 0, iend = 0; /* first: next outer x; inner i < iend */
  long y = 0, j = 0, jend = 0; /* second: next outer y; inner j < jend */
  for (;;) {
    while (i >= iend) {
      if (x >= n) return acc;
      i = 0;
      iend = x++;
    }
    while (j >= jend) {
      if (y >= m) return acc;
      j = y++;
      jend = m;
    }
    acc += i * j;
    i++;
    j++;
  }
}
