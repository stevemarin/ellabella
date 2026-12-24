/* yyjson's parse of a file of rows, and a C struct filled for each: the least
   time of 9, in nanoseconds (132a's experiment) */
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "../vendor/yyjson/yyjson.c"

struct row {
  int64_t id;
  const char *name;
  size_t len;
  double price;
  bool sold;
};
static long long now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1000000000LL + t.tv_nsec;
}
int main(int argc, char **argv) {
  FILE *f = argc > 1 ? fopen(argv[1], "rb") : NULL;
  if (!f) return 1;
  static char text[1 << 24];
  size_t n = fread(text, 1, sizeof text, f);
  fclose(f);
  long long best = 1LL << 60, sum = 0;
  for (int k = 0; k < 9; k++) {
    long long t = now();
    yyjson_doc *doc = yyjson_read(text, n, 0);
    yyjson_val *all = yyjson_doc_get_root(doc), *v;
    if (!yyjson_is_arr(all)) return 1;
    struct row *rows = malloc(yyjson_arr_size(all) * sizeof *rows);
    size_t i, m;
    yyjson_arr_foreach(all, i, m, v) {
      yyjson_val *id = yyjson_obj_get(v, "id"), *name = yyjson_obj_get(v, "name"), *price = yyjson_obj_get(v, "price"), *sold = yyjson_obj_get(v, "sold");
      if (!yyjson_is_int(id) || !yyjson_is_str(name) || !yyjson_is_num(price) || !yyjson_is_bool(sold)) return 1;
      rows[i] = (struct row){yyjson_get_sint(id), yyjson_get_str(name), yyjson_get_len(name), yyjson_get_num(price), yyjson_get_bool(sold)};
    }
    long long d = now() - t;
    best = d < best ? d : best;
    sum += rows[m / 2].id;
    free(rows);
    yyjson_doc_free(doc);
  }
  printf("%lld\n%lld\n", best, sum);
  return 0;
}
