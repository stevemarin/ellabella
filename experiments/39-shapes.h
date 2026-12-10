/* A C header for experiment 39: what a C program already has, which
   c-import reads. */
#ifndef SHAPES_H
#define SHAPES_H
enum shape_kind { SHAPE_SQUARE = 1, SHAPE_RECT, SHAPE_TRIANGLE = 4 };
struct shape {
  enum shape_kind kind;
  long a;
  long b;
};
#endif
