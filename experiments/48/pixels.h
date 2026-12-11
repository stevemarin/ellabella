/* A C header for experiment 48: a struct of small C integers. */
#ifndef PIXELS_H
#define PIXELS_H
#include <stddef.h>
#include <stdint.h>
struct sample {
  unsigned char level;   /* u8 */
  short delta;           /* i16 */
  unsigned int id;       /* u32 */
  size_t count;          /* u64 */
  int8_t tiny;           /* i8 */
};
#endif
