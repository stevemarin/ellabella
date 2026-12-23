/* 129a: the one count of counter.h's live counters, a shared library every
   glue library dlopens (cc -shared -fPIC; $COUNTER129_LIB names it). */
long counter_live_n;
