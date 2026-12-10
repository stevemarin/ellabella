"""
ellabella2 (msp) — a tiny untyped language whose ONLY metaprogramming facility is
MetaML-style multi-stage programming.

  `e      bracket: build code for e (one stage later)
  ~e      escape:  inside a bracket, evaluate e now and splice the code it returns
  (run e) run a code value (compile-and-execute the next stage)
  (lift v) turn a present-stage value into code for a literal

Deliberately absent: macros, quasiquote over data-as-code, any way to inspect,
pattern-match, compare or traverse a code value, gensym, eval of data, types.
Code values are opaque: you can only build them, splice them, run them, print them.

Binders inside brackets are renamed automatically (hygiene). A present-stage
variable used inside a bracket is "cross-stage persisted": numbers/bools become
literals, anything else (closures, lists) is embedded by reference as (% value).

Extensions, each measured separately (see README): effect-free let(rec)-insertion
(genlet / with-locus / mkgenlet / with-locus-rec), computed binders (gen-fn /
gen-let / gen-app / gen-cond), and one exception to opacity: code may reveal that
it is a constant (code-const? / code-value).

With --compile, `run` compiles generated code to Python (as do bracket-free
top-level definitions), so benchmarks measure wall-clock time. (offshore 'f
code) translates generated code to C instead (CGen), and c-load / c-time
compile it with cc.

Base language: ints, bools, strings, symbols ('x), cons lists, first-class fns,
let / letrec / if / cond / and / or / do, top-level def. Pure except `print`.
A file is a bracket: each top-level form is built (stage -1) before it runs,
and splices defined with def~ run then (experiment 23). let* with patterns and
case are splices in prelude.eb, and so are record, variant, match and derive-*
over records (24). Strings are UTF-8 bytes; a byte is an integer (# is 97);
integers are i64 and overflow is an error. Vectors and maps are immutable.
Kernels (offshore) also accept set! and while.

  python -m ellabella2 [--compile] [--cache=dir] [--erase-check] [--unchecked] file.msp ...
"""
