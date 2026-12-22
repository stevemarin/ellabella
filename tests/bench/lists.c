#include <stdio.h>
#include <stdlib.h>
/* the same work through linked lists, allocated as the eb version does */
typedef struct cell { long v; struct cell *next; } cell;
static cell *cons(long v, cell *next) { cell *c = malloc(sizeof *c); c->v = v, c->next = next; return c; }
static void drop(cell *c) { while (c) { cell *n = c->next; free(c); c = n; } }
int main(void) {
  long acc = 0;
  for (long k = 2; k > 0; k--) {
    cell *xs = 0, *ys = 0, *zs = 0;
    for (long i = 999999; i >= 0; i--) xs = cons(i, xs);
    cell **t = &ys;
    for (cell *c = xs; c; c = c->next) *t = cons(c->v * 2 + k, 0), t = &(*t)->next;
    t = &zs;
    for (cell *c = ys; c; c = c->next) if (c->v % 3 == 0) *t = cons(c->v, 0), t = &(*t)->next;
    for (cell *c = zs; c; c = c->next) acc += c->v;
    drop(xs), drop(ys), drop(zs);
  }
  printf("%ld\n", acc);
  return 0;
}
