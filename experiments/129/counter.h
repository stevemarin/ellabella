/* 129: a C library's object, for experiments/129-foreign-resources.msp:
   a counter, calloc'd by counter_new and freed by counter_free.
   counter_lost makes one and loses it in C, never handing its address to
   ellabella: the leak check's control. */
#include <stdlib.h>
typedef struct counter { long n, adds; } counter;
static inline counter *counter_new(void) { return calloc(1, sizeof(counter)); }
static inline long counter_add(counter *c, long k) { c->adds++; return c->n += k; }
static inline long counter_adds(const counter *c) { return c->adds; }
static inline void counter_free(counter *c) { free(c); }
static inline long counter_lost(long k) {
  counter *volatile c = counter_new();
  return counter_add(c, k);
}
