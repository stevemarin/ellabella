/* 129: a C library's object, for experiments/129-foreign-resources.msp:
   a counter, calloc'd by counter_new and freed by counter_free.
   counter_lost makes one and loses it in C, never handing its address to
   ellabella: the leak check's control. counter_live is how many are made
   and not freed (129a), counted in one shared library, the one
   $COUNTER129_LIB names (counter-live.c built), or -1 without it: each
   function c-import reads has glue of its own, and with it its own copy of
   a header's statics, so a count here would be one per function, and
   dlopen gives each the same library. */
#include <stdlib.h>
#include <dlfcn.h>
typedef struct counter { long n, adds; } counter;
static long *counter_live_slot(void) {
  static long *slot;
  static int tried;
  if (!tried) {
    const char *lib = getenv("COUNTER129_LIB");
    void *h = lib ? dlopen(lib, RTLD_NOW) : 0;
    slot = h ? (long *)dlsym(h, "counter_live_n") : 0;
    tried = 1;
  }
  return slot;
}
static inline void counter_count(long d) { long *s = counter_live_slot(); if (s) *s += d; }
static inline counter *counter_new(void) { counter_count(1); return calloc(1, sizeof(counter)); }
static inline long counter_add(counter *c, long k) { c->adds++; return c->n += k; }
static inline long counter_adds(const counter *c) { return c->adds; }
static inline void counter_free(counter *c) { counter_count(-1); free(c); }
static inline long counter_live(void) { long *s = counter_live_slot(); return s ? *s : -1; }
static inline long counter_lost(long k) {
  counter *volatile c = counter_new();
  return counter_add(c, k);
}
