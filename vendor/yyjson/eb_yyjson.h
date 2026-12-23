/* eb_yyjson.h: JSON text to ellabella values with yyjson, for lib/json.eb
   (132), which includes it in the C it builds. Not part of yyjson.

   Every function is glue, called with runtime/eb.c's table of value
   functions (eb_kh there: this one must say the same). Allocating never
   collects, so the values held here stay where they are.

   js_read answers 0 where yyjson refuses the text or this file can't hold a
   value (an integer past int64_t, a number past double's range, nesting
   past JS_DEPTH): the caller then reads the text with the reference, so
   errors and big integers are the reference's. */
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define YYJSON_DISABLE_WRITER 1
#define YYJSON_DISABLE_INCR_READER 1
#define YYJSON_DISABLE_UTILS 1
#define YYJSON_DISABLE_NON_STANDARD 1
#include "yyjson.c"

typedef uintptr_t eb_v;
typedef struct {
  long (*kind)(eb_v);
  int64_t (*ival)(eb_v);
  eb_v (*mkint)(int64_t);
  eb_v (*boolean)(int);
  const char *(*sbytes)(eb_v);
  int64_t (*slen)(eb_v);
  eb_v (*string)(const char *, int64_t);
  int64_t (*vlen)(eb_v);
  eb_v (*vref)(eb_v, int64_t);
  eb_v (*vector)(int64_t, const eb_v *);
  const char *(*rtag)(eb_v);
  int64_t (*rlen)(eb_v);
  eb_v (*rfield)(eb_v, int64_t);
  eb_v (*record)(const char *, int64_t, const eb_v *);
  eb_v (*cons)(eb_v, eb_v);
  const char *(*show)(eb_v);
  eb_v (*nil)(void);
  double (*fval)(eb_v);
  eb_v (*mkflt)(double);
  eb_v (*sym)(const char *);
  eb_v (*tagged)(eb_v, int64_t, const eb_v *);
  eb_v (*map)(int64_t, const eb_v *);
  eb_v (*list)(int64_t, const eb_v *);
} eb_kh;

#define JS_DEPTH 1000
#define JS_UNUSED __attribute__((unused))

/* the values of the arrays and objects being read, a stack */
typedef struct { const eb_kh *h; eb_v *v; size_t n, cap; int failed, depth; } js_ctx;
static void js_push(js_ctx *c, eb_v x) {
  if (c->n == c->cap) {
    size_t cap = c->cap ? 2 * c->cap : 256;
    eb_v *v = realloc(c->v, cap * sizeof *v);
    if (!v) { c->failed = 1; return; }
    c->v = v, c->cap = cap;
  }
  c->v[c->n++] = x;
}
static eb_v js_fail(js_ctx *c) { return c->failed = 1, c->h->nil(); }
/* what was pushed since from, as a list */
static eb_v js_list(js_ctx *c, size_t from) {
  eb_v r = c->h->list((int64_t)(c->n - from), c->v + from);
  c->n = from;
  return r;
}
static eb_v js_str(js_ctx *c, yyjson_val *v) { return c->h->string(unsafe_yyjson_get_str(v), (int64_t)unsafe_yyjson_get_len(v)); }

/* any value: an object is a map, an array a list, null the symbol null */
JS_UNUSED static eb_v js_any(js_ctx *c, yyjson_val *v, int depth) {
  if (c->failed || depth > JS_DEPTH) return js_fail(c);
  switch (yyjson_get_tag(v)) {
    case YYJSON_TYPE_NULL | YYJSON_SUBTYPE_NONE: return c->h->sym("null");
    case YYJSON_TYPE_BOOL | YYJSON_SUBTYPE_TRUE: return c->h->boolean(1);
    case YYJSON_TYPE_BOOL | YYJSON_SUBTYPE_FALSE: return c->h->boolean(0);
    case YYJSON_TYPE_NUM | YYJSON_SUBTYPE_SINT: return c->h->mkint(unsafe_yyjson_get_sint(v));
    case YYJSON_TYPE_NUM | YYJSON_SUBTYPE_UINT:
      return unsafe_yyjson_get_uint(v) > INT64_MAX ? js_fail(c) : c->h->mkint((int64_t)unsafe_yyjson_get_uint(v));
    case YYJSON_TYPE_NUM | YYJSON_SUBTYPE_REAL: return c->h->mkflt(unsafe_yyjson_get_real(v));
    case YYJSON_TYPE_STR | YYJSON_SUBTYPE_NONE:
    case YYJSON_TYPE_STR | YYJSON_SUBTYPE_NOESC: return js_str(c, v);
    case YYJSON_TYPE_ARR | YYJSON_SUBTYPE_NONE: {
      size_t from = c->n, i, max;
      yyjson_val *x;
      yyjson_arr_foreach(v, i, max, x) {
        eb_v e = js_any(c, x, depth + 1);
        if (c->failed) return e;
        js_push(c, e);
      }
      return js_list(c, from);
    }
    case YYJSON_TYPE_OBJ | YYJSON_SUBTYPE_NONE: {
      size_t from = c->n, i, max;
      yyjson_val *k, *x;
      yyjson_obj_foreach(v, i, max, k, x) {
        eb_v e = js_any(c, x, depth + 1);
        if (c->failed) return e;
        js_push(c, js_str(c, k)), js_push(c, e);
        if (c->failed) return e;
      }
      eb_v m = c->h->map((int64_t)((c->n - from) / 2), c->v + from);
      c->n = from;
      return m;
    }
    default: return js_fail(c);              /* raw: a number too large */
  }
}

/* what a record's fields read */
JS_UNUSED static eb_v js_int(js_ctx *c, yyjson_val *v) { return yyjson_is_int(v) ? js_any(c, v, 0) : js_fail(c); }
JS_UNUSED static eb_v js_float(js_ctx *c, yyjson_val *v) {
  if (yyjson_is_real(v)) return c->h->mkflt(unsafe_yyjson_get_real(v));
  if (yyjson_is_uint(v) && unsafe_yyjson_get_uint(v) <= INT64_MAX) return c->h->mkflt((double)unsafe_yyjson_get_uint(v));
  if (yyjson_is_sint(v)) return c->h->mkflt((double)unsafe_yyjson_get_sint(v));
  return js_fail(c);
}
JS_UNUSED static eb_v js_bool(js_ctx *c, yyjson_val *v) { return yyjson_is_bool(v) ? c->h->boolean(unsafe_yyjson_get_bool(v)) : js_fail(c); }
JS_UNUSED static eb_v js_string(js_ctx *c, yyjson_val *v) { return yyjson_is_str(v) ? js_str(c, v) : js_fail(c); }

/* text xs[0] read by f -> #(value), or nil: read it with the reference */
typedef eb_v (*js_reader)(js_ctx *, yyjson_val *);
static const char *js_read(const eb_kh *h, const eb_v *xs, eb_v *out, js_reader f) {
  js_ctx c = {h, 0, 0, 0, 0, 0};
  *out = h->nil();
  yyjson_doc *d = yyjson_read_opts((char *)(uintptr_t)h->sbytes(xs[0]), (size_t)h->slen(xs[0]), YYJSON_READ_BIGNUM_AS_RAW, 0, 0);
  if (!d) return 0;
  eb_v v = f(&c, yyjson_doc_get_root(d));
  if (!c.failed) *out = h->vector(1, &v);
  yyjson_doc_free(d);
  free(c.v);
  return 0;
}
JS_UNUSED static eb_v js_whole(js_ctx *c, yyjson_val *v) { return js_any(c, v, 0); }
const char *eb_json_value(const eb_kh *h, const eb_v *xs, eb_v *out);
const char *eb_json_value(const eb_kh *h, const eb_v *xs, eb_v *out) { return js_read(h, xs, out, js_whole); }
