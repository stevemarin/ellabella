/* The C program for experiment 41: hand-written, using what
   `ellabella2 build 41-plan2.msp` writes, build/41-plan2.h and .c. */
#include <stdio.h>
#include <string.h>
#include "41-packet.h"
#include "build/41-plan2.h"

static msp_str str(const char *s) { return (msp_str){s, (long)strlen(s)}; }

int main(void) {
  struct pkt p = {8080, 443, 1500, 1, "hello"};
  pkt_print(p);
  const char *reqs[] = {"GET /index", "GET /", "POST /index", "GET /Index", "GET"};
  for (int i = 0; i < 5; i++)
    printf("%-12s http-get? %d  get? %d\n", reqs[i], is_http_get(str(reqs[i])), is_get(str(reqs[i])));
  long xs[] = {1, 2, 3, 4, -5};
  printf("sum of squares: %ld\n", sum_squares(MSP_SLICE(msp_slice_i64, xs)));
  return 0;
}
