# Implementation notes: what each step changed

The history of how the native program came to be what it is, step by step: what CLAUDE.md held until 91. Read the step
you are changing (grep for "Since NN" or a file name) rather than the whole file.

- `eb`: the command, a shell script. It builds the native program when its sources have changed (the seed with cc, then
  eb0 with the seed, in `build/native/`, keyed by the sources' digest) and runs it, in the program's directory with the
  deepest stack allowed. `build file [dir/name]` and `--self` (eb1) are its; the other flags are the native program's
  (lib/native.eb's native-main).
- The prototype, `src/ellabella2/` (Python, experiments 1–80), retired on 2026-12-14; its last commit is 71afd38. lib/
  names the Python each eb function was ported from (`prims.py`'s, `cli.py`'s, `values.key_hash`): read it there
  (`git show 71afd38:src/ellabella2/prims.py`). Below, "the prototype" is that program, as history: what it did, the
  native program does.
- `prelude.eb`, `lib/`: the standard library. It stays at the repo root; experiments import it by relative path
  (`"../lib/streams.eb"`). `lib/std.ella` (74) is the library for programs, in the surface syntax: lists, numbers,
  strings, maps, and since 89 sets (a map from each element's `show` text to it, since a map's keys are atoms), a
  queue, a deque, a pairing heap, grids and `compare`. The implementation's own libraries don't import it.
- `lib/surface.eb` (44): the surface-syntax reader, in eb. A `.ella` file is read with it into the same S-expressions;
  the harnesses run `.ella` experiments too. docs/surface-syntax.md §5.1 has the mapping. Surface splices (45) expand
  through `splice-args` in `prelude.eb` and run while generating (later.eb). A module an experiment only imports goes
  in `experiments/NN/`, which the harnesses don't scan. `lib/surface-print.eb` (46) prints code in the surface syntax;
  the `surface-show` primitive calls it with the canonical form and returns text.
- `runtime/eb.c` (50): the hosted tier's C runtime (values, §8's arena, primitives). `lib/hosted.eb` compiles Core to C
  over it; `hosted-c` and `hosted-load` call it like `surface-show` does; `hosted-exe` (51) builds a standalone
  program. Experiment 19's program and compiler are in `experiments/19/selfcomp.msp`, loaded by 19 and 50.
- `lib/eval.eb` (52), `lib/bracket.eb` (53), `lib/place.eb` (54) and `lib/names.eb` (55): the evaluator, the bracket
  builder, placement, and names and splice calls in eb (Plan 5, S2): installed in the prototype by `--eval=eb` (52–55),
  over its data through `%` primitives, and since 58–60 the native program's, over core.eb's, code.eb's and expand.eb's
  (builtins.eb's `eval-prims`). They run compiled, so they may not call prelude functions or `case`.
- Since 56 the implementation moves onto eb data and runs as native C (the Python consumers retire; roadmap Plan 5, "S2
  on eb data"). `lib/read.eb` is the reader, written to compile with the hosted tier. Since 57 the runtime has builders
  (malloc'd, registered as the collector's roots), maps and `try`, so eb code there may keep its state in builders (and
  `map-keys` since 61). Hosted code resolves relative paths against the file being run, as stage 0 does. `%` primitives
  aren't added any more.
- Since 58 the evaluator runs natively: `lib/core.eb` is eval.eb's `%` interface over eb data, and `lib/native.eb`
  links them (`hosted-exe`'s links: each `%` name compiled as a core.eb function) with the primitives and the top-level
  loop. The native program is built once into `build/native/`, keyed by its sources (`./eb`). A library has no effects,
  so `native-main` is handed `print` and `read-file`, and a configuration (the Python prelude's source, EFFECTS,
  PRIVILEGED, the prototype's primitive names, the standard library's directory). A change to eval.eb's `%` interface
  goes into core.eb.
- Since 59 brackets, code values and placement run natively too: `lib/code.eb` is bracket.eb's and place.eb's `%`
  interface over eb data (code values, generated names as symbols, sets, Accs, printing code, the scope checks), and
  `lib/later.eb` is later.py (R1–R6, staged functions, genlet, genletrec, the computed binders). Their frames are
  `(%buf)`, a builder on both sides; eval.eb's `%frame` is a vector natively. What Interp keeps is in the native
  program's `(program-state)`. A link target's name must be unique among the unit's module-level functions (hence
  `cv-`, `later-`), and a name the prelude defines as a splice (`memq`, `record`, ...) can't be a library's function. A
  change to bracket.eb's or place.eb's interface goes into code.eb.
- Since 60 expansion runs natively too, so `--native` runs a program with no Python: `lib/expand.eb` is
  Interp.expand_forms, the module system (ModCtx as a builder, a module's names as symbols `name·qN`), load and
  names.eb's `%` interface over eb data; `lib/surface.eb` is compiled in for `.ella` files. Its state is
  `(program-state)` from slot 11 (expand.eb's header says which). A parameter mustn't share a name with a module-level
  function it calls (`config`, `st`), and a module-level value can't hold closures (the hosted tier makes it a
  constant): make it a function. A change to names.eb's interface goes into expand.eb.
- Since 61 the native program prints what printer.py prints (maps in stage 0's order: runtime/eb.c's `map-keys`, by
  blake2b content digests as values.key_hash), and `lib/surface-print.eb` is compiled in (`surface-show`). A primitive
  a native library calls must be one the hosted tier has (hosted.eb's table, runtime/eb.c). Natively a string's byte i
  may be inside a character: test prefixes with code.eb's `bytes-at?`, not `substring`, which refuses to split one.
- Since 62 `lib/hosted.eb` is compiled in too: `hosted-c`, `hosted-exe` and `hosted-load` are native (runtime/eb.c's
  `c-compile`, `c-exec` and `c-hosted-run`, handed to `native-main` as effects; `dlopen` for a unit). The prototype has
  the runtime's names as stubs, so native.eb expands there. `./eb --self` runs a program with eb1, the native program
  built by the native program (`native.self_build`).
- Since 62b the native program reads what it needs to know itself: `builtins.eb` (effects, privileged names, eval.eb's
  `%` interface, the prototype's primitive names; syntax.py reads it too), `base.eb` (the Python prelude) and
  `runtime/prelude.h` (cgen's C prelude). A new primitive in prims.py goes into `builtins.eb`'s `prims` too (it was the
  prototype's list, which tests checked until it retired). `build/native/eb file.msp` runs a program;
  `build/native/eb --build` builds the native program with no Python (eb1 from eb0, eb2 from eb1: the same C, S4's
  fixed point).
- Since 63 `--native --compile` compiles: native.eb's compiler (program state slot 29) compiles what `run` runs and
  each module-level function, when first called, to a hosted unit (`dlopen`). Only data crosses into a unit
  (`unit-data?`), and only code whose closures don't escape is compiled (`escape-free?`); the rest stays interpreted.
  The runtime's error messages are stage 0's, since a compiled program's errors must read as the interpreter's.
- Since 64 the C back end is native: `lib/cgen.eb` is cgen.py (offshore, kernels, inference, ACSL, units; it must emit
  the prototype's C byte for byte, which tests/verify.py checked until it retired: its recorded results are that C's),
  and `lib/check.eb` is check.py (`check`). native.eb's offshore section is prims.py's C primitives: a kernel is loaded
  through generated C glue (`eb_kglue_NAME`, converting values through runtime/eb.c's `eb_kh` table) with the `c-call`
  effect, and a file written with `c-write`. The glue declares no libc header, since a kernel may be called `div`.
- Since 65 (S5) `--native --compile` is tiered: code `run` runs once is interpreted, and a function (what `run`
  returns, a module-level one) is compiled when its interpreted calls have spent what compiling it costs (ski rental).
  Since 77 what they spend is counted in evaluator steps (`ticks`) and a compile costs `tier-cost` steps, cached or
  not, so `(compiled? f)`, whether f is compiled now, is the same from run to run and a golden may print it. A tiered
  function's spent steps are its body's: no step a compiled function takes counts.
- Since 66 nothing an experiment uses is missing natively. The meters (native.eb's "the memory meters") count what the
  object program allocates (code.eb's `m-new!`, `m-words!`, `m-relist`: a primitive that makes a pair, a closure, a
  code value, a vector or a map calls one) while a meter runs (program state 31, the meter 32), and trace one call:
  runtime/eb.c's `trace-mark` copies an object with its number in a hidden last field (header bit 7; `EB_NSHOWN` is the
  fields it shows), and `trace-reach` lists the traced objects a value reaches. A renamed copy of a closure keeps its
  number (`closure-named`). Images and `par-map` are runtime/eb.c's `c-image-dump`, `c-image-load` and `c-fork-join`. A
  builder the object program makes has its arena (`builder-arena`, state 33 and 34), checked by the writes. The level
  check runs on the whole program before it does (`--unchecked`: not).
- Since 67 a native map is the prototype's trie (runtime/eb.c's "maps": `K_MAP` a count and a root, `K_HNODE` a bitmap
  and slots), hashed by content digest (`eb_trie_hash`), so it has the prototype's shape and `map-keys`' order; a map
  builder is a hash table until `freeze!`. The meters count a map's words as `(map-words)`'s growth (code.eb's
  `m-trie!`). Code that reads a map's entries uses `eb_map_entries`, not a table; a unit hands them over with
  `eb_host_map_fill`.
- Since 68 the compiler's units share the native program's heap: runtime/eb.c's state is one struct (`eb_shared`,
  reached through macros: `eb_top` is `EB_SH.top`), and a unit built with `EB_SHARED_UNIT` points at the program's
  (`eb_shared_run`). New runtime state goes in that struct, or a shared unit gets its own copy. Values cross as they
  are: a compiled function is a C closure (`host-fn?`), which the evaluator calls directly, and compiled code calls
  anything else through the evaluator's hook (program state 36, `EB_APPLY_SLOT`). Calls while generating, while a meter
  runs, with a builder or with more than 4 arguments stay interpreted. `hosted-load`'s units had heaps of their own
  until 78.
- Since 69 generators compile: native.eb's "islands" rewrites a function's Core before it is compiled, so what only the
  evaluator can do (a bracket, an escape, `run`, `set!`, `while`, a test that is code) is `(%island key i vars...)`,
  run by the evaluator through the unit's service hook (program state 37; the registry 38, key → (form . vars)). Each
  function body checks `%deopt?` (generating, or a meter running) and is then an island (R3–R6 are the evaluator's). R1
  is hosted.eb's `r1-guard`: a lifting primitive given code calls the evaluator's. A name the hosted tier can't compile
  is looked up when used (`dyn`); `evaluators-own` (print, error, builders' writes) is always the evaluator's. A unit's
  text must depend on its functions alone (`islands-start!`), or `c-compile`'s cache never finds it.
- Since 70 a compiled function has two bodies: `(if (%generating?) GEN NORMAL)`. In GEN a name bound to code (a
  parameter, a `let`) is bound by `later-bind` through the service (`%gen-bind key i k v...`: op `bind`, the registry
  entry (names . body)), the rest of the body a compiled continuation k; a `do` is `%gen-do` (`later-do-values`); an
  effect called through the hook (`unit-apply`) is generated. `%deopt?` is a meter only. A unit on the native heap
  calls an unknown function with more than 4 arguments through `eb_apply_hook`, and a varargs primitive as a value is
  the evaluator's (`eb_global_ref`). A unit that fails to build leaves its function interpreted, silently (unit-fast's
  `'no`): surface the error when a function that should compile doesn't.
- Since 71 a program runs with the native program by default, compiling (`--interpret`: not).
- Since 72 the native evaluator makes tail calls: eval.eb's `eb-ev` evaluates a form's last part by calling itself (a
  loop, in the hosted tier's C), and `ev-call` returns a closure's body as `(%tail body env)`, evaluated outside
  `%located`. A tiered function's inner call is a tail too (`%tail-call`: core.eb reads the tier's layout,
  `(spent stage fast timing count)`, from native.eb), and every 256th goes through the wrapper, which may compile it
  mid-call (`tier-due!`). The prototype has no tail calls: a loop deeper than about 100,000 is a RecursionError there.
- Since 73 proofs remove bounds checks in the hosted tier: `unchecked-ref`/`unchecked-set!` compile to runtime/eb.c's
  `eb_vector_ref_proved`/`eb_vector_set_proved` (the vector's kind checked, the index not, but under
  `MSP_CHECK_PROOFS`: `(hosted-load code 'check-proofs)`). `unchecked-add` is `+` there. In a unit on the native heap a
  module-level function of more than 4 parameters used as a value is the evaluator's (`eb_global_ref`): nothing calls a
  C closure of 5.
- Since 78 a `hosted-load` unit is on the native heap too (built with `EB_SHARED_UNIT`, but without the compiler's
  islands or `dyn`): its arguments and value cross as they are, and a closure of ours it is given is called through
  `eb_apply_hook` (program state 36, set whether compiling or not). Its C closures are wrapped (native.eb's
  `hosted-wrap`, `(hosted-shared f stats)`) so `hosted-heap` can say what their calls did: runtime/eb.c's
  `(c-hosted-stats #f)` reads the program heap's counters around each call. The prototype's units still copy.
- Since 79 the C prelude (`runtime/prelude.h`, so every emitted header) has `MSP_SLICE(T, array)`, a slice counted by
  `sizeof` that refuses a pointer at compile time, and `(c-exe files flags)` takes compiler flags (prims.py and
  native.eb's `c-exe-of`, the flags in the cache key): a debug build is `-DMSP_CHECK_PROOFS -fsanitize=address`.
- Since 80 there are floats, IEEE doubles in both tiers (runtime/eb.c's `K_FLT`, a box): a literal has a `.` or an
  exponent, or is `+inf.0`/`-inf.0`/`+nan.0` (values.py's `float_of_text`, eb.c's `eb_float_syntax`); one prints as the
  shortest text that reads back, as Python's `repr` (`show_float`, eb.c's `eb_float_text`, which must agree). Integers
  and floats never mix in arithmetic or comparisons (an error naming the pair, so `+` folds pairwise on both sides).
  `sqrt`, `exp`, ... are libm's on both sides (prims.py through ctypes), and C is linked with `-lm`. A float isn't a
  map key. A check for a literal atom (`int?`, then `str?`) needs `float?` too.
- Since 81 kernels take floats: `f64` is a kernel type, C's `double` (cgen.eb's "Floats in kernels"). `+ - * /` and the
  comparisons are a float's when an argument is known to be one by then (a literal, a declared type, a `(slice f64)`'s
  element), and then every argument must be (`f64-op`); otherwise an i64's, as before. libm's functions are C's
  (`round` is `nearbyint`), and their C names are reserved (`c-keywords`): a kernel named `sqrt` would call itself.
  `float->int` is `msp_f2i`, checked, emitted only where used, as is `#include <math.h>`, so headers without floats are
  unchanged. The glue converts a float through `eb_kh`'s `fval`/`mkflt` (kind 13), and its own names are `eb_` ones,
  since a kernel's C name may be anything. c-import reads a C `double` as f64; a C function with one is called at stage
  0 through value glue (native.eb's `cf-value-glue`), not an array of int64s. A record field may be `f64`.
- Since 82 compiled code has source positions: native.eb's `ast->datum-at` wraps a unit's applications in
  `(%where "at FILE:LINE" e)`, and hosted.eb's `comp-at` stores it in runtime/eb.c's `eb_pos` (shared state) before the
  call. `eb_try` appends it to a trap's message as `core-located` does; a compiled function restores `eb_pos` on return
  and the evaluator's hooks clear it. `%at` is eval.eb's own name, not a marker.
- Since 84 the surface syntax has patterns: `a . b` (a pair; spacing decides, `a.b` is kept for fields), `{"k": v}` (a
  map), `x => e`, and a pattern wherever a name is bound. The reader reads a pattern as the expression it looks like
  (`(list ...)`, `(cons ...)`, `(%ends ...)`, `(%map ...)`), makes a pattern parameter `%pN` with its body
  `(%let-pattern pattern %pN body fail)`, and passes `fail`, an `(error %pm %pv)` form at the pattern's line, so a
  mismatch is reported there (surface.eb's `fail-form`); prelude.eb's patterns section takes values apart. Since 85
  `x >>> f >>> g(it)` is `(%pipe x f (g %it))` (prelude.eb's pipelines section), `it` is reserved (`%it`), and `assert`
  is a prelude splice, as is `inspect(a, ..., x)` (it prints and is x; the reader reads it as `(%inspect print ...)`,
  since the prelude can't name an effect). New prelude sections go at its end: goldens print prelude line numbers.
  Since 86 `a..b` is `(range a b)` and `a..=b` `(range a (+ b 1))` (surface.eb's `range-expr`). Since 87
  `for x in xs: body` is a prelude splice (a `letrec`, for effects; a pattern `x` is surface.eb's `for-pattern?`); 45's
  kernel loop is `kfor`. Since 88 `for x in xs, acc = a: body` and `while c, acc = a: body` accumulate
  (`(for (in x xs) (%acc acc a) body)`, `(%while c ...)`: prelude.eb's accumulating loops, the body's tail a tail call,
  a tuple there with several); `for` and `while` are keywords and expressions (surface.eb's `loop-expr`).
- Since 90 there are types (docs/types.md): the reader reads `x: t`, `-> t`, `x: t = e`, function types and type
  parameters (a `[t]` a later type names, `[t: ord]` with a built-in trait), writes a type as a datum (surface.eb's
  "types") and lowers an annotated function's body to `(do (typed-entry 'SIG x ...) body)` and `x: t = e` to
  `(typed-value 'x 't e)`: primitives (native.eb's table, lib/types.eb's shallow checks), not Core forms.
  lib/types.eb's checker runs on the main file after the level check (`program-checked?`, and `check`), from
  builtins.eb's `types` (the primitives', `(.. t)` a rest), imported functions' signatures (state 28) and the file's
  own; an error stops the build. A new primitive gets its type in builtins.eb's `types`, or it is `any`. In untyped
  code a primitive's type parameter given two types is their join (`soften!`); in an annotated body each is one type. A
  test that wants a type error at run time writes `unchecked(e)`. Since 91 a `match` clause is any pattern or a
  record's case with patterns for fields, `pattern if test: body` a guard (the reader's `(%guard p test)`), and the
  reader adds `(%nomatch fail)` to a `match` block (prelude.eb's "match on patterns"); a match of plain cases without
  it, an S-expression file's, generates the `cond` it did (`match-simple?`), since 24 and 37 print that code.
- Since 92 `option` (`some`/`none`) is the prelude's ("options and key proofs"): patterns find a case a module doesn't
  declare in `builtin-variants` (`case-declared`, which match's code calls instead of `declared`). `m[k]` on a map is
  native.eb's `index-map`: `(make-record 'some v)` or `'none`, or the value for a key proof, a record
  `(key-in map key)`. The checker types `index`, `keys-of`, `key-in` itself (types.eb's `ty-keyed`); `(option t)` is a
  real type, and `(key-of m)` names a map's variable. `make-record` counts a record's words for the meters
  (`m-words!`). A lambda's one case parameter is a pattern (surface.eb's `lambda-expr`), since `(x t)` is also how
  `x: t` reads.
- Since 93 later.eb's `known-lookup` generates `map-get`, `map-has?` and `index` of a map known while generating and a
  key that is code (`known-map-limit` 16 unrolled, else the map a constant); native.eb's `lifted` calls it, and
  `staged-index`. `map-get`, `map-has?`, `record-of?`, `record-in?` and `record-get` are in `lifting` (and hosted.eb's
  copy, `hosted-lifting`).
- Since 94b a map's key is any data: runtime/eb.c's `eb_key_hash` hashes structurally, `equal?` compares, and
  `eb_trie_hash` is its top 50 bits (the trie's, which `eb_trie_build`'s sort must match). A trie slot is three words
  (key, value, the entry's number), a K_MAP two raw words (count, next number) and its root, a builder's table three
  words a slot; `eb_map_entries` sorts by number, so keys come out in the order added. An image's maps are built after
  every other object is filled in, inner maps first (`eb_unimg_build`), since a key's hash is of its whole value. The
  key digests (`eb_key_digest`, `eb_text_repr`) are gone; `eb_digest48` stays for content digests.
- Since 94c prelude.eb's traits section has `trait`, `instance`, `trait-default` and `typed-record`, which the reader
  writes (surface.eb's `top`: a trait's or an instance's block of defs as the form's arguments, each default its own
  form after the trait's so its body sees the methods; `typed-record name` after each record and variant), and
  `derive-instance`. They fill expand.eb's instance table (state 45, a persistent map: `(method . type)` -> the
  method's global, `(%instance trait . type)`, `(%typed . tag)`) through the expansion builtins `declare-instance!`,
  `declare-typed!`, `qualified-name` and `declared-here?` (the orphan rule); `check` keeps what it declares only while
  it runs (`ex-check-forms`'s `with-slot`). A method's function calls the primitive `instance-method`; runtime/eb.c's
  `eb_instance_of` asks the evaluator through `eb_service` ("instance", native.eb's `unit-service`, whose slot 37 is
  now set whether or not the program compiles) for a record's `eq`, `hash`, `compare`, `show`, `add`/`sub`/`mul`/`neg`
  in `eb_equal`, `eb_key_hash`, `eb_order` (`<`'s slow path and the primitive `compare`), `eb_show` (and code.eb's
  `show!`) and the arithmetic, and remembers the records that answer #t (the implementation's own). The checker gets
  the table (`type-check-forms`'s fourth argument): `satisfies?` asks it for records and a program's traits, and
  `ty-equal` checks `==`. cgen.eb's `instance` is `kernel-instance` (a library function can't share a prelude splice's
  name; nor can a variable, so `trait` is `tr` in the libraries).
- Since 94d an instance is also a value, prelude.eb's `(%instance trait tags methods name)`: a named one
  (`instance n: tr[type]`, the reader's `(instance (%named n) ...)`) is the global `n`, and a type's own is what its
  `tr/type/%instance` function makes, entered in state 45 as `(%tr-instance . tag)`. A K_MAP made by the primitive
  `map-keyed` has a second field, its instance; `map-set`/`map-remove` keep it, and every operation on its keys runs
  with `eb_shared`'s `key_inst` set (`EB_KEYS_OF`), which `eb_mkey_hash`/`eb_mkey_eq` in the trie use. A typed def
  whose type parameters have bounds has its body wrapped by the reader in `with-bounds`, which, when the body uses a
  bound's names, starts with `(take-instances f)` and runs a copy of the body with those names bound to functions that
  try the instance first; `apply-with-instances` (the reader's `f[ord: i](a)`, inside `[ ]` read as `(%label ord i)`)
  leaves the instances in `eb_shared` for the call's first `take-instances`. A body using `zero()` or `one()` declares
  `(%takes . f)`, and the checker's `type-check-program` returns the forms with each call of such an f whose type it
  knows rewritten to pass the instance, which `run-source` runs (`checked` now returns forms).
- Since 95 a module ctx has slot 16, the names a plain import gave its stage-0 code, each `(path . name)`. expand.eb's
  `ex-ctx-lookup` at stage −1 tries the stage −1 scope (slot 7), then `stage-1-view`, which instantiates the library
  one phase down (running it, as `import~` does) and returns its stage-0 name there; it raises a stage error for the
  module's own stage-0 definition in a qualified module (the prelude's splices call its functions, so not there).
  names.eb's `global-name` looks a name up at stage 0 when the code it is in runs at stage 0 or later
  (`stage + n >= 1`), so names in a stage −1 bracket are the module's stage-0 ones.
- Since 96 a surface splice has three more stage −1 primitives, expand.eb's: `datum->syntax` makes a syntax record of a
  datum with another's env, stage and module (`datum-core` gives a list the syntax's position); `syntax-bound?` asks
  what names.eb's `global-name` would: the binder env (`core-bound?`), then `ex-ctx-lookup` at the stage `global-name`
  uses, then effects, globals and defined names; `syntax-error` raises a `lang-error` at once, since `error` is in
  later.eb's `effect-names` and a splice's body runs while generating, where an effect is generated. A library function
  a splice's body calls (lib/regex.eb's) runs while generating too, so its `error`s are generated as well: regex.eb's
  `regex-problem` finds them first. expand.eb's `expand-def` keeps `(def (f x) ...)` a function def only when the body
  built to a `fn`; a genlet needing none of the parameters lands around it, `(let t e (fn ...))`, and the def becomes
  `(def f (let ...))`.
- Since 98 surface.eb's `top` gives a decorator before a `def` the def itself, `(d a ... (def ...))`, and defines what
  it returns instead; before anything else it is still the declaration, then `(d a ... name)`. std.ella's `memo` builds
  its defs with `gen-def` in one `gen-do`, so `gen-global` of `f%memo` resolves (top-forms defines a `do`'s defs before
  resolving). Code passed to a stage −1 function is let-bound unless it is a variable, and a closed let floats to the
  top form: write a builder's code where it is made, as `memo`'s `transient(empty_map)` is.
- Since 99 an integer is a fixnum, a box (an i64 past 63 bits) or a bignum, runtime/eb.c's `K_BIG` (fields: the sign,
  `EB_FIX(1)` or `EB_FIX(-1)`, and a vector of fixnum limbs base 10^9, least significant first, the last not 0), never
  one that fits in i64 (`eb_big_make` normalizes). `eb_isint` is true of all three; `eb_ival` traps on a bignum
  (`who: N doesn't fit in 64 bits`), so C that needs a machine integer (an index, a kernel's argument) refuses one.
  `eb_add`/`eb_sub`/`eb_mul`/`eb_div`/`eb_mod` keep their fixnum and i64 paths; on overflow, or a bignum operand,
  `eb_big_op` calls program state 48 (`EB_BIGNUM_SLOT`; native-main sets it to lib/bigint.eb's `big-op`) with each
  operand as `(sign . limbs)`, and normalizes what comes back. Without that slot (a hosted program on its own heap)
  overflow traps as before. Comparisons, `eq?`, hashing, printing, images (`I` and the digits), `int->float` and
  `float->int` are C over the limbs; hosted.eb writes a literal past i64 as `eb_big_lit("digits")`, and cgen.eb refuses
  one in a kernel.
- Since 97 bracket.eb's `%ev` is expand.eb's `ex-ev`, which under `--cache` hands an escape to `cached-esc` when a
  top-level `~` is running (state 46, set by `expand`'s `esc` branch) and the escape's environment is the globals
  themselves (no binder around it). `esc-hash` is `def-node` and `def-hash` for one expression: `core-canon` of its
  Core, each def it names by `def-hash`, other globals by `value-canon`. While a missed `$` runs, state 47 collects
  `(path . digest)` for each file the package reader (`ex-package-reader`, through `esc-read!`) gives it; its entry
  holds them before the image, and `esc-entry` takes it only if each file still has that digest. A `$` file's own
  `def~` function is a closure, which `value-canon` makes impure: such a `$` runs every time.
- Since 100 Unicode's tables are eb data: lib/unicode-gen.ella (run by hand, on UCD files copied to build/ucd/) writes
  lib/unicode-tables.ella, five strings of hex (`s:v` ranges, each up to the next `s`; `c=a+b` decompositions; `a+b=c`
  compositions), and lib/unicode.ella turns them into maps keyed by code point when it is imported (a few thousand
  `map-set!`s; a Hangul syllable's class and its composition are arithmetic, not entries). A pair of code points is one
  integer key, `a * 2^21 + b`. The primitive `string-find` is runtime/eb.c's `eb_string_find` for compiled code and
  native.eb's `string-find-from` (code.eb's `bytes-at?` in a loop, compiled by the hosted tier) at stage 0. Found while
  writing it: under `./eb`'s tiers, a `for` over a top-level list of about 40,000 elements, in a function that calls
  one that gets compiled, never finishes (a `for` over a range, or a recursion, is fine), so unicode-gen.ella runs with
  `--interpret`; and compiled, `string_append` in a loop is about 4× slower than interpreted.
- Since 101 a program's effects past print and read-file (stdin, `write-file`, `list-dir`, `env-var`, `run-process`,
  `exit`) are runtime/eb.c functions the hosted tier calls (`eb_read_line` ... `eb_run_process`; an option is a
  `some`/`none` record made in C), and the native program gets them from build-source as `native-main`'s last
  parameter, `io`, a list of (name arity f) that native.eb's `io-prims` installs with `command-line` (the arguments
  after the program's file; `split-at-file`: eb's flags are those before it). They are in later.eb's `effect-names`, so
  a genlet doesn't move them. The seed's build-source called native-main with the old parameters, so the seed was
  refreshed by having the old eb0 run the new build program (build-source's text, as a file), whose native program then
  wrote the seed (eb0 writes it back the same).
- Since 102 docs/reference.md is checked: tests/reference.py runs each `python` and `scheme` block as a program in a
  directory of its own under build/reference/ (with a `lib` link, so `import "lib/std.ella"` reads the repository's;
  memo keys each by its text), and compares its output with the `text` block after it. Its coverage reads the
  experiments with lib/read.eb and lib/surface.eb (a driver run by ./eb), keeps the heads that are constructs
  (code.eb's `keywords`, the prelude's `def~`s, std.ella's splices, surface.eb's `'%` symbols, `var`, `in`,
  `splice-args`), and wants each in the reference's last section. A new splice, keyword or reader form an experiment
  uses, or a new primitive, fails it until the reference describes it. surface.eb's `postfix` doesn't make `assert (` a
  call.
- Since 104 a surface position is (line . column), the column in characters: surface.eb's tokens are (kind val (line .
  column)), `lno` gives the pair, and a form is `(%at (line . column) ...)`; expand.eb's `surface->core` makes
  `at file:line:column`, so what reads a position (expand.eb's `where-file`, check.eb's `line-of`, types.eb's
  `line-of-form`, cgen.eb's `where-pos`) takes the first colon after the file, not the last. A reader error is
  `line:column: what`, and `source-forms` prefixes the file. A line break's token is where the line ends (it was the
  next line's), so a block is at its indent token. A call is at its callee's start (`postfix`'s `start`), an operator
  at the operator. check.eb's `check-forms-located` and types.eb's `type-check-program` keep each error with the
  position of the innermost form around it; native.eb's `report-error` and `report-checked` hand an error to
  lib/errors.eb's `render-error`, which takes the first `.ella` position the message names (a reader's prefix, `at`,
  `expanding ... at`), and prints the old way when there is none. State 49 says how `error` shows a value: 'value in a
  `.ella` program (run-source sets it), 'code while a splice called from a `.ella` file runs (`ex-splice-located`);
  runtime/eb.c's `eb_error` asks the evaluator (`'error-text`, the service of 69) when it is set and a value is given.
  State 50 is each `.ella` file's path by base name, for its lines; 51 `--verbose`.
- Since 105 a second parser reads `.ella` files, tools/tree-sitter-ella, for editors; surface.eb stays the language's.
  Its scanner (`src/scanner.c`) keeps surface.eb's lexer state, `depth` and the block stack with a marker under a block
  in brackets, and makes every bracket itself, so it knows the depth; it decides with the parser's valid tokens where
  the reader looks ahead (`continues`, `with-fields`, `juxtaposed`). tests/grammar.py loads surface.eb into a driver
  and calls its `lex` and `groups` (the lines and blocks, before `top`, `resolve` and `depattern`), and compares
  positions: a form's is its operator's or its start (104), so a statement, a block and an operator are each where the
  reader puts them. A change to what surface.eb reads changes grammar.js too, and the test says where they part.
- Since 106 lib/formatter.eb formats `.ella` files (`./eb fmt`, native-main's `--fmt`). Its lexer keeps each token's
  text and whether a space was before it, and comments, and its layout pass keeps surface.eb's lexer state: the block
  stack (`#(blk w indent)`, the source's indentation and the output's, with `#(mark n)` under a block in brackets), and
  the open brackets with their column and their line's indentation. Each line is placed as the lexer would read it (a
  new block, the same, a dedent, a line inside brackets, a `>>>` step), so the output's indentation opens the same
  blocks; a line inside brackets after a `:` that didn't open a block is kept at or before its block's indentation, so
  it doesn't open one, and a dedent that closes a block in brackets before it. A line too long is split into lines of
  its tokens, and the pass runs again, until no line breaks. The check that the output reads to the same forms drops
  positions and renumbers the `%dN` names a top-level pattern takes from its line.
- Since 107 `./eb check` (native-main's `--check-only`) is run-source with a `checked` that collects the level check's
  errors, else the type check's, and returns #f, so nothing runs; an error expansion stops at is one more. `--json`
  prints them through errors.eb's `error-parts` (what `render-error` prints, as data) and expand.eb's `ex-index`, as
  lib/lsp.eb's JSON: every module instance (state 22, 17), prelude.eb's (state 52, kept by run-source) and the
  program's, with its definitions (a module's 12 and 13, name -> where), its splices' positions (a module's new slot
  17, set by expand-def-splice), its exports; the program's stage-0 scope (slot 6, name -> instance name, so the server
  matches a name with its definition); the splices in its scope, each with the module whose own it is; and the globals
  the Python prelude and prelude.eb added (those past state 53, the count before base.eb ran) with builtins' prims and
  effects. An error's name not on its form's line is looked for on the lines continuing it (indented further), so a
  misspelt `>>>` step is underlined where it is. tools/vscode-ella/server.js reads that and tree-sitter's tree; what it
  knows of the language's binding forms (def, fn, `=>`, for, while, a match's clauses) is in its `bindingsAt`.
- Since 90b a condition is `#t` or `#f`. eval.eb's `if`, `cond`, `and` and `or` test `eq?` against both and call
  `%not-a-bool` (core.eb's `core-not-a-bool`) under `%located` at the form; a code value is R2's as before, and as
  `and`'s or `or`'s last operand it is the value. hosted.eb emits `eb_cond(v, "if")` (`"cond"`, `"and"`, `"or"`,
  `"not"`), which traps through `eb_trap_of`, and `eb_cond_last` for `and`'s and `or`'s last operand (a bool or code);
  `comp-cond` replaces `cond->if` so the error says cond. runtime/eb.c's own `EB_TRUTHY` (an `eq` instance's result,
  the meter's slot) is unchanged. A derived form's test goes through prelude.eb's `bool-test`: kept as it is when its
  datum is plainly a bool (a comparison, a `?` call, `and`, `or`, `not`), so its steps don't change, else checked under
  the form's name, at `assert`'s or `match`'s line by `located-error`.
- Since 110 prelude.eb's `test` splice makes `test "name": block` `(%test "name" (fn () block))`, and expand.eb's
  `run-def-or-form` takes a top-level form of that shape (`test-form?`) as a test: nothing without `--test`, else
  `run-test`. `%test` itself, a prelude function, is an error: only a top-level test runs. `--test` (native-main) sets
  state 56 (`#(dir out report passed failed cached ran nodes hashes)`, its dir `--cache=DIR`'s or `.eb-cache`) and,
  with no `--cache`, state 44 as a REPL has it, its directory `#f`, so `cache-register!` keeps the defs and `def-hash`
  works. A test's key is `esc-hash` of its thunk under state 57, which makes `core-canon` leave out each form's
  `core-where` and take `read-file` as the flag `'reads` instead of an effect, with `hash-memo` giving `def-node` and
  `def-hash` state 56's own memos, since the cache's hold hashes with positions; `cache-strong!` folds the flags
  (`worse-flag`), and a component that reads and holds a value def (`value-def?`) is impure, since that def read its
  file before any test ran. While a test runs, state 55 is a builder that runtime/eb.c's `eb_read_file`
  (`eb_note_read`, `EB_READS_SLOT`) pushes each path it opens to, so a compiled function's reads count too; a passing
  test's entry is `"0\nN\n"`, N lines `digest path`, then `passed`, which `esc-entry` reads as it does a `$`'s. A name
  the prelude defines as a splice can't be bound, so lib/'s locals named `test` became `cnd` (and others), and the
  examples' `unless(test, ...)` `unless(c, ...)`.
- Since 112 `@derive(random)` goes through prelude.eb's `derive-more` (derive's own `else`, so its line count is kept)
  to `derive-random`, whose three `derive-for`s are emitted least, random, shrink: expand.eb's `top-forms` declares a
  `do`'s `def`s before resolving its parts but not a nested `do`'s, so a `gen-global` can name only a def in its own
  `do` or an earlier one. The generated code calls stage 0 helpers named `%random-...` and `%shrink-...`; `property` is
  a splice that makes a `%test` whose thunk calls `%property` (#f, or the failure as text) and raises through the fail
  form surface.eb's `stmt` gives `property`, as it gives `assert`.
- Since 113 `--erased` (native.eb sets expand.eb's state 58) has run-source run the expanded forms under the eval
  builder (state 26 'eval), and `expand-forms` sets the code builder for as long as it expands, restoring the one it
  found, so splices always build code. later.eb's `entry` (f[k]) gives `staged-erasure` under eval. `check-erasure`
  takes what names the run: `run at` its form's `core-where`, or `f[k]` with its key.
- Since 114 `--record=LOG` and `--replay=LOG` (paths made absolute by ./eb, as `--cache=`'s) wrap, in native-main, the
  primitives named by native.eb's `rr-names` and the clock the program's `clock-ns`, `wall-time` and `time-per-call`
  use (`pclock`; the cache keeps the real one): `rr-call` logs `(name args ok value)` as an image (`img-dump`), or
  loads the next and checks name and arguments with `equal?`. `exit` writes the log first; otherwise `rr-end` writes it
  after the run. A divergence is kept in the log's state, so a run whose `try` caught it still fails. `--stop-at=N`
  calls `stop-at!` (runtime/eb.c's `eb_stop_at`: `eb_shared`'s `stop_at`) with `(ticks)` + N before run-program; past
  it every `eb_tick` traps "stopped at step", which `rr-stopped` turns into the run's end.
- Since 115 eval.eb's call branch asks `(%hooked?)` and calls `(%hook-apply e env)` with the form and its environment
  before the call; core.eb's `core-hooked?` is a tracing meter or the debugger (state 59, a closure native.eb's
  `dbg-at` makes), and `core-hook-apply` tells a form (the debugger's) from a function (the meter's, or, with only the
  debugger on, a closure's body as a `%tail`, so ev-call's tail calls stay). Under the debugger code.eb's `cv-fresh`
  keeps each generated binder's name in state 60 (`t·g12` was `t0`: base-name drops digits). native.eb's rr has a debug
  mode (pending entries given back, then calls made, all kept in `done`); `back` writes them and calls `exec-self`
  (runtime/eb.c: execv of /proc/self/exe, stdin seeked to where stdio read to) with `--replay`, `--record` and
  `--debug-to=` the step of the call before, which makes print quiet (state 43) until `dbg-at` reaches it.
  runtime/eb.c's `eb_big_stack` unbuffers stdin when the arguments have `--debug`, so a pipe's unread commands are the
  new process's.
- Since 116 `--profile` (native-main: interpreted, `compiling` off) sets state 59, the debugger's hook, to native.eb's
  `prof-at` and turns the meter on (state 31 = 32) for the run: each call with a `.ella` position charges the steps and
  `mt-counts` since the last to the def the last was in (`prof-fn`, by the source's lines: the nearest def above whose
  indentation is below every line between, memoized by position). `prof-end` prints and writes the JSON with `write-c`;
  server.js's `textDocument/codeLens` reads the newest profile in the file's directory.
- Since 117 expand.eb's "why" section keeps state 61, `#(version owns $s)`, read from `DIR/why.txt` when first asked
  (`why-st`): `cached-def` and `cached-esc` append `why-def`'s or `why-esc`'s reason to a store's trace line, and
  `cache-report` writes the file (`why-write!`) from the hash memo's defs (`why-own`: a digest of def-node's canon and
  leaves) and the `$`s seen (`why-esc-own!`). `why-roots` walks def-node's defs breadth first, stopping at each def
  whose own digest changed. A `$` whose key still names an entry missed because a file it read changed (`esc-changed`).
- Since 118a lib/types.eb's `type-check-full` checks twice: 90's pass (`'infer` off: joins to `any`, no inferred
  signatures, no declarations) whose `'supplied` instances rewrite the forms, then 118a's, whose errors stop the build.
  The second gives each unannotated def a signature `(() (any ...) r labels)` (`'inferred`), `r` from `%none`, and runs
  `check-top` quietly (`'quiet`: errors counted for arg-ok?, not kept) until `note-result!` changes nothing; ty-letrec
  does the same for a local def (`infer-local`). Inferred joins are `(either ...)` (`mk-union`, which merges proper
  lists into `list[...]`, pairs by position, literals into their base, and gives `any` past 8 members; `cap-depth` 4),
  annotations' unions `(union ...)`; narrowing keeps a declared union declared, so `match-exhaustive!` knows what a
  match's last `(error "match: no clause matches" v)` was left. Errors are located in the def's own file (`'home`): a
  form a splice generated is at the prelude's. The check's info (`'flows`, `'def-lines`, the inferred defs) is native
  state 54, which `run-unbound-hints` passes to `type-error-hints` for a run-time error, and `check-json` prints as a
  def's `"type"` (lsp.eb). expand.eb's `ex-declared-all` gives the records' and variants' descriptors; the type check
  takes them as `decls`.
- Since 118c a record's tag is its declaration's: prelude.eb's `record-defs` tags it `(qualified-name n)` (name·qN,
  which code.eb's `symbol-name`, runtime/eb.c's `eb_show` and surface-print.eb's `tag-source-name` print as name), and
  the descriptor keeps it, `(record name fields variant tag)`, `(variant name cases tag case-tags)`; `desc-tag`,
  `desc-case-tags` and `tag-of` read it, the name standing in where a descriptor has none (a C struct's, `option`).
  surface.eb writes an annotated body's `(typed-entry (%typed-sig SIG) x ...)` and a binding's
  `(typed-value 'x (%typed-type t) e)`, splices that quote the types with each record's name its tag and a variant's
  `(%variant tag case-tags)` (`type-with-tags`), which types.eb's `variants-as-tags` reads as the tag; its records and
  variants are keyed by tag (`declare-decls!`, `record-constructor?`), and `shallow?` checks a qualified tag exactly.
  surface.eb reads a record's or variant's field types with `type-datum` (`decl-types`), as an annotation's. A
  constructor checks its fields (prelude.eb's `checked-make`: `(do (typed-entry 'SIG x ...) (make-record ...))` when a
  field has a type to check), which cgen.eb's `prep` drops in a kernel. hosted.eb compiles `(typed-entry 'SIG x ...)`
  to a C test per parameter (`type-test`, from the primitives' own C) and calls the check through the evaluator only
  when one fails; a unit built alone calls `eb_error` with types.eb's `entry-fail-text`. In 90's pass, an `if` on
  `(record-of? v 'T)` whose `v` is a known record becomes the arm it takes (`known-arm!`, a `'supplied` entry
  `(e arm form)` that `supply-in` replaces), so `p.x` is one `record-get`. `--check-inferred` (native.eb's
  `program-checked?`) wraps each non-tail call of an inferred def in `typed-value` (types.eb's `with-inferred-checks`);
  hosted.eb's `comp-typed-value` compiles one as it does an entry, its operand bound first when it isn't a name.
- Since 118b types.eb's ints and strings are literal types `(quote x)` in infer mode (`walk` reads a raw one in an
  annotation as one), skipped by `zonk` and `occurs?`; `literal-base` widens them, `mk-union` past 8 members and
  `note-result!`/`infer-local` when a result grows again after the first round (`widen-literals`). `ty-literal-op` runs
  `literal-ops` (the pure primitives) on each combination of members, at most 64 (`lit-apply` under `try`): no result
  is `%none`, an operand of a base type `ty-call-known`, the ordinary call's messages. 90's `number-literal-fits?` is
  gone. In infer mode `code`, `esc`, `run` and `lift` are their operand's type, and a `staged-fn` is
  `(%staged n-params n-later R)`, which fits anything; each `run` and staged function notes its site (`'runs`,
  `'staged`, in `tc-info`), and `type-check-full` returns the tc fourth. Under `--erase-check` native.eb's
  `program-checked?` puts `erasure-verdict` in state 42's slot 7, and later.eb's `erase-type!` types each `run`'s code
  and each `f[k]`'s generated function against its site's union (`'agree`, `'untyped` when either is vague, or the
  disagreement's text, slots 8–11, which `erase-report` prints). The kernel checker is types.eb's `kernel-check`:
  cgen.eb's `infer-kernel` calls it (cg-config's `'kernel-check`, with `kc-iface`'s callbacks for C functions and
  module functions) before its own unification, which now reports what it can't type as `checker-missed`, a checker
  bug.
- Since 119 hosted.eb compiles `(index x k)` in a shared unit (`index-call?`: two arguments, `index` the native
  program's, a `dyn` global) as `comp-index`: its arguments computed once, then `eb_index_fast` (runtime/eb.c: a
  vector's or a string's element at a fixnum in range), and the call of `index` through `EB_CALL2` only when that
  fails, so every other case and every error is `index`'s. A constant of more than `image-limit` (256) objects
  (`datum-count`) is made at load by `eb_datum_image` from its image (`c-image-dump`, 32) as one string literal; one an
  image can't hold is `datum-c`'s calls as before.
- Since 120, while the compiler is on (state 62 a map builder, set where state 29 is), core.eb's `core-located` makes
  an `(index x k)` form's position state 63 while its call runs (put back after, so nested sites nest), and native.eb's
  `index` calls `site-note!`, which ors a bit into the site's entry: 1 a vector and a fixnum, 2 a string and a fixnum,
  4 anything else. unit-text's resolver answers `(%site . position)` with `site-bits`. hosted.eb's `comp-index` tests
  only `K_VEC` (`eb_vec_at`) or `K_STR` (`eb_str_at`) for a site of bits 1 or 2; `lift` takes the function's own name
  (`self`), finds the parameters every self-call outside a `fn` passes on unchanged (`invariant-params`, `passes-on?`),
  and puts `(%guard cf c)` entries in env, so `kind-guard` uses a flag `gd_c_vec` that `guard-decls` declares before
  `top:`. tier-call no longer adds a trapped call's steps to what was spent.
- Since 122 the compiler's `c` is `(lib load memo shapes clock tier-stats)`. compiled-run gives a closure whose shape
  (`generalized`: its literals as `(vector-ref %k i)`) has been seen more than `generalize-after` (4) times the shape's
  tier (`shared-shape`), called with its constants (`generalized-fn`). A tier is
  `(spent stage fast timing count patched calls limit)`: stage 1 is patched, slot 5 the patched closure (or `'no`), 6
  the calls counted while interpreted, 7 the count that makes it hot; tier-call and tier-due! take a `get-patch` beside
  `get-fast`. native.eb's `patch-steps` turns a function's Core into `c-patch` steps (a frame: the parameters, the
  function itself, then temporaries; island forms registered in `(st 38)` under `%patch-N`, counted by its `%patches`
  entry); runtime/eb.c's `eb_c_patch` copies runtime/stencils.c's stencils, whose bytes `make stencils` writes between
  eb.c's `stencils: begin` and `end` markers (runtime/stencils-gen.c reads clang's object file), and patches their
  holes. A patched function is a C closure of `eb_jit_clo0`..`4`: its code, frame size, the interpreted function
  (called while generating, under a meter, or given code), the tier's record (called once hot) and its counts
  (`eb_jit_counts`, malloc'd). A call from patched code to anything but itself is `eb_jit_pcall`: `eb_pos` clear while
  it runs, and an error back with no position given the call's, as `core-located` locates a primitive's (a primitive's
  record keeps `eb_pos` in `eb_code_other`, so `try` would otherwise give a thunk's error the `try`'s position).
  `steps` counts no patched code, as it counts no compiled code. `c-patch` and `c-patch-count` are privileged;
  `patched?` and `tier-stats` are a program's.
- Since 122's fix core.eb's `core-tail-call` hands a patched function's inner calls (stage 1) to its tier, as it does a
  compiled one's: it ran 255 of every 256 itself, so a long first call stayed interpreted (cold fib(32) 9.8 s).
- Since 122a a tier has a slot 8, `(c-patch-count #f #f)` when its outer call began: `eb_patch_ticks`, the steps
  patched code would have taken (each entry and tail call its function's `per`, `c-patch`'s fourth info field).
  `patched-ticks` adds its growth to what a function whose patch was refused (slot 5 `'no`) spends.
- Since 123 a compiled record is `(compiled f tier get-fast)`, so `hint!` (native.eb) can compile a def at once.
  std.ella's hints return `(do (def f ...) (hint! f 'what 'f))`, `f` by `gen_global`; a def `gen_def` makes is defined
  while the file is built, not by expand.eb's `run-def-or-form`, so `hint!` registers it in state 28 and tiers it
  (`tier-def!`). State 64 is the `@noinline` defs, which unit-text's resolver answers `dyn` for in any unit but the
  def's own. `--no-hints` makes `hint!` nothing.
- Since 121a R1's guard (hosted.eb's `r1-guard`) is `EB_CODE_MAYBE` per operand, in place, not `eb_any_code` over an
  array.
- Since 121e hosted.eb's `fixnum-path` compiles `+ - < > <= >= =` of two operands to `EB_FX_*(a, b, slow)`: slow is the
  primitive's call behind R1's guard, wrapped in `EB_AT(pos, ...)`, which stores the position and restores `eb_pos`
  after, so no `eb_pos` line comes before them.
- Since 121b lift skips `EB_ENTER`/`EB_LEAVE` when `keeps-nothing?` holds of the body, and its env gets a `%noframe`
  entry, so a tail call of itself assigns its parameters and jumps (no `&eb_f`; since 121c not through an array of
  their addresses, which kept them out of registers).
- Since 121c lift gives a function `float-params` finds a twin (`float-twin`, `cf_d`): its float parameters doubles,
  bound in env as `(x dvar "d_x")`, which comp-var boxes; comp-call computes `dtype?` arithmetic with `comp-d` and
  `dcompare?` comparisons in C; a tail call of itself in the twin is `float-tail`. A frameless loop's tail call assigns
  its parameters through `n_` temporaries; `x[i]` with a site's kind is `EB_VEC_AT`/`EB_STR_AT`, one expression.
- Since 123g arithmetic and comparisons of record fields are C's too (`comp-ftree`, `comp-fcompare`): the fields are
  read into doubles with `eb_field_d`, which makes no box, and if one isn't a float the expression is compiled as
  before in the other branch, under `%as-values`. `field-of` knows a field read by its shape, the field chain `%field`
  makes, also with a tier's `%code?` tests in it (`plain-if`). A loop that reads fields has no frame only when it gets
  a float twin (`without-fields` in `lift`): otherwise its boxes would be garbage no one collects.
- Since 121d `compilable-call?` takes builders and `evaluators-own` is `print`, `error` and the effects: hosted.eb's
  `arena-guard` wraps a builder write as `(eb_arena_ok(b) ? write : eb_r1(name, ...))` and `transient` as
  `eb_transient_here`.
- Since 121g a C closure of more than 4 parameters is `V(*)(V self, long n, const V *a)`, called with
  `EB_CALLV(f, n, (V[]){...})`; `eb_call` and `eb_apply_list` take any number. The evaluator's function of more than 4
  is called through `eb_trampv`, a patched one through `eb_jit_clov`. hosted.eb's `comp-global` makes such a def a
  closure in a shared unit too, `compilable-call?` takes any number, and `patch-steps` and `pt-call` patch them.
- Since 121h `eb_apply_hook` checks the number an evaluator closure (core.eb's `closure`, its params a `core` of names)
  is given before it clears `eb_pos`, so a wrong call traps at the call's position, as the evaluator locates it; and
  `eb_code`'s check says what the evaluator's says (`eb_arity_trap`: `arity: #<fn> wants 1 got 2`).
- Since 121f a keyed unit's resolver answers `%callees`, and hosted.eb's `unit-main` then returns
  `(value . ((name . closure) ...))`, a closure of each module-level function the unit took in; native.eb's `shared-fn`
  hands them to `callees-compiled!`, which makes each one's tier compiled (stage 2) with it, unless it is interpreted
  for good.
- Since 122b `c-patch` copies a `const` step's string, float or bignum out of the heap (malloc'd, never freed; since
  122e kept in `eb_jit_kept`, with the strings and counts, so they stay reachable and a refused patch frees its own);
  native.eb's `pt-eval!` makes `fn`, `letrec`, `code` and `run` islands run unconditionally (a
  `(letrec f (fn ...) body)`'s function only, its body patched); `pt` calls an expression's value. A shape's tier
  patches the shape (`shape-patch`: the shape's closure the slow path, a record through the shape's tier the hot one).
  State 65 is `#t` while `steps` runs, and `compilable-call?` is then false, so its thunk runs interpreted. A trapping
  call's patched entries raise the patch's limit (`uncount-patched!`), and `patched-ticks` counts for every tier not
  yet patched. A unit passes a module-level function as its C closure, so `compiled?` is true of a C closure.
- Since 122d cgen's `emit-instances` keys each instance by layout too (`layout-key`: a record of the kernel's, not a
  header's or a variant case's, is its fields' types in order); the first instance of a layout is emitted, and a later
  one is `layout-adapter!`'s: its own name and contract, a body that calls the first through unions of the two C types.
  The report's `shared-by-layout`, `(adapter . shared)`, is there only when one was made.
- Since 120e `EB_VEC_AT`/`EB_STR_AT` count a failed kind guard in `EB_SH.guard_fails` (`(c-patch-count #t #f)`). A tier
  has slots 9 and 10, the guards failed in its compiled calls and its deopts; `tier-compiled-call` adds each call's,
  and `tier-guards-failed!` drops the compiled code and the patch (stage 0, nothing spent) after `deopt-after`, up to
  `deopt-limit` times. `deopt-key` gives the unit a new memo key, so it is generated again from the new profile.
- Since 120d `--profile` sets state 62 to a map, so the evaluator notes x[i] sites as when compiling; `prof-end` prints
  them (`prof-sites`, by position, `site-kinds` of their bits) and writes them as the JSON's `sites`. server.js's
  `siteAt` adds a site's kinds to the hover on the x of x[i].
- Since 120f `prof-end` turns the sites into hints (`prof-hints`): a site given one kind whose x, read from the source
  at its column, is a parameter of the def around it with no type written (`prof-bare-params` parses the def's line)
  gives that parameter `vector[any]` or `str`; a parameter at sites of two kinds gets none. They are printed after the
  sites and written as the JSON's `hints`; server.js's `hintFor` adds one to the hover on the parameter. Nothing reads
  them as types: 118's check is unchanged.
- Since 123b state 64's value for a name is `#t` for `@noinline`, `inline` for `@inline` (`noinline?`, `inline?`).
  `pt-call` patches an `@inline` callee's body (`inline-body`, its canonical Core) over slots holding the arguments
  (`patch-env-at`), the patch state's slot 7 counting how deep (at most 4); `hint!` refuses one that names itself.
- Since 124a expand.eb's `run-form-here` calls state 66, if set, around each top-level form (`run-form-here-now` runs
  it); `--profile` sets it to `prof-statement`, which measures the form's steps and, for the program's own file, notes
  it (`prof-note-statement!`: static by `static-form?`, the prof state's slots 7 and 8 the names static and not static
  statements set). `prof-end` prints them (`prof-suggest-out`).
- Since 124b `prof-note-statement!` also walks the statement's Core (`bta`; the form 66 is given, a `def`'s function
  still `(def (f x) body)` and a call `f[k](x)` still `(f ([] k) x)`, a staged def already `staged-fn`): an environment
  of binding times, `S` or `D` or `staged`, from `[k]` parameters (`bta-binders`, a `staged-fn`'s mask by `bta-mask`),
  lets and the prof state's slot 8. Each key (`index` of a staged function, `([] k)` as a call's first argument,
  `with-instance`, `apply-with-instances`) goes into slot 9, and slot 10 holds the file's own names, those a suggestion
  names (`own`) said as to move into a library, since a `$` doesn't see them. The JSON has `suggestions` and `keys`;
  server.js's `buildTimeOf` makes them diagnostics and `lifted` the quick fix's line.
- Since 124c `static-name?` takes `in-def`: a `print` a def the statement reaches names is static, noted in its `seen`
  as `%prints`, so `static-form?` answers `'prints`; a suggestion's slot 6 and the JSON's `prints` say so, and
  `prof-suggest-out` and server.js's diagnostic add that its lines would be printed while building.
- Since 133a an i64 is also a word: ten primitives (`bit-and` ... `unsigned-mod`) in builtins.eb, hosted.eb's table and
  runtime/eb.c (the interpreter's copies among them), which refuse a bignum. In a kernel `word-op` (cgen.eb) writes C's
  operator, with `msp_shift` or `msp_nonzero` around an operand that isn't a number known now. A sized operand of a
  comparison is cast to `int64_t` (`as-longs`): C compares a `u32` and an `i8` unsigned. A constant vector becomes a
  `table` record in `prep`, a `(slice t)` for `infer`, and a `static const` array named by its elements' hash, so two
  kernels of a unit share one. c-import reads through a typedef in a function's result (`typedef-text`, native.eb).
- Since 132a a `read-file` in a splice's body looks under the splice's own module, then under that of the module that
  calls it (`ex-package-reader`), so a library's splice can read a file its user names. `eb_c_call` adds what the glue
  allocated to its caller's `kept`, so a large result isn't copied out of the function that made it until as much again
  is allocated. `./eb --sanitize` puts a `cc` of its own first on PATH, with a TMPDIR for what it builds.
- Since 140 lib/tasks.ella's tasks are runtime/eb.c's "tasks": all run on one C stack (`makecontext`), which isn't the
  program's, and in one range of the arena, above a gap of address space. A task that waits has the stack and the arena
  it used copied out, and put back at the same addresses, so 100,000 waiting ones cost what they use, and neither
  compiled code nor the evaluator knows. What goes between tasks (a task's function, a message, a result) is copied out
  of the range by `eb_blob_of` and to the receiver's top by `eb_blob_put`. A builder in it is refused if the program
  made it (its `arena` is set), and copied if it is the evaluator's, as a frame a closure has.
- Since 140 a builder older than the tasks (a cache, the program state) may be given something of the running task's:
  `eb_task_share` copies that into the gap when the task stops, where it stays until all are done. The program state
  slots that a call sets and puts back are kept for each task (`eb_task_slots`): a new slot of that kind goes there.
- Since 144b a collection scans such a builder once. The task that made it still holds its old header, so it was
  scanned as an older builder's slots and again through that header, whose second pass took moved addresses for unmoved
  ones.
- Since 140 tasks give way only where they wait. The evaluator's count of tail calls (72) would interrupt a long one,
  but where it falls depends on when a function's compiled code lands, and so would the program's order.
- Since 140 `task-poll`, which waits for timers, stdin and programs, is an effect that `--record` keeps, so a replay
  wakes the tasks in the order they woke.
- Since 141 `import "@name/file"` is expand.eb's `import-path`: the hash comes from `eb.lock`, the nearest at or above
  the importing file, or, for a file in the store, from that package's entry in the lock the program had. eb.lock is
  read by a small reader of its own (`lj-*`), since json.eb is a program's library. `eb lock` and `eb fetch` are
  lib/packages.ella, a program the launcher runs; it hashes and copies with `sha256sum`, `cp` and `git`.
- Since 142 a release is the sources the launcher runs from, with the native program built in a directory of its own.
  The file `installed` in it makes the launcher pass `--stdlib`, since the path the program was built with is gone. The
  launcher finds itself through links (`readlink -f`), so `~/.local/bin/eb` is one.
- Since 123e a record may have raw words: its tag, with a bit for each float field above it, and the floats
  (`eb_make_record_raw`). Which records are made so is by tag (`EB_SH.unboxed`, set by `record-unbox!`, which
  `@unboxed`'s hint calls), but each record says how it is kept. So C that takes a record apart uses `eb_rec_tag`,
  `eb_rec_n` and `eb_rec_at`, not its words; only the evaluator's own records (closures, code) may be read directly. A
  record read back from an image (a cache's) has its floats boxed.
- Since 139b `array-fuse` and a whole reduction run their blocks on 138's threads when there are about 400,000
  operations or more. A chunk's trap can't go through `eb_trap_to`, another thread's: `eb_trap` goes to `eb_achunk`
  where one is set. An `i64`'s sum stays in order, as whether it passes 64 bits on the way depends on it.
- Since 139b a function written in dots is `['lambda, f, parameters, names read, body, argument ..., leaf ...]` in the
  tree, made by the prelude's `dotted-lambda` from its syntax, since a compiled closure has no body to look at;
  ndarray.ella falls back on `['call, f, ...]` when a name isn't a number.
- Since 138b a thread's next run of a parallel loop is sized by the time its last one took (`EB_RUN_NS`, at most 4
  times as many iterations, and at most an even share of half of what is left). `bad` is the first iteration of the run
  that trapped, not the number of a run; runs are still taken in order, so the trap told is the first.
- Since 136b a loop whose counter steps by a constant, as a vector loop's by its lanes, has a variant and the bounds
  that go with it in its contract, so WP shows that it ends and what its counter is at most.
- Since 135b a block may read through an index it computed: a helper (`msp_gather_T_X`) checks 1024 indices and reads
  their elements with AVX2's gathers, which gcc doesn't write for this machine, and scalar code elsewhere. In a slice
  that is both read and written, a read is pinned (`fl-pin`) to a constant where the program has it: before this, an
  accumulator in a `while` that added an element stored to later in the iteration added the new one.
- Since 133b `|` is parsed as an operator above `^`, `&` and the shifts, and is `(%bar a b)` everywhere: types.eb takes
  it where a type is, and a prelude splice of that name makes it `bit-or` elsewhere. In eb `'~` starts an escape, so
  surface.eb makes the symbol from a string.
- Since 133b `kernel-check` (types.eb) checks a kernel again when a function within it is called with integers of
  different types: it gives back the names of the parameters to be `i64` (`'widen`), and `cg-function` infers with
  them. A table of records is an array of the record's struct (`kc-table-record`, `table-item`), a string in one a
  pointer and a length, and `equal?` on two strings is `msp_same`.
- Since 133c a dotted bar is the token `.bar` in surface.eb, for the reason `|` has a name of its own: `dotted-text-of`
  gives its text back. The plain operators and the dotted ones share a level in the parser, and a leaf's tree has
  `%bar` for a bar, which ndarray.ella's tables read as `bit-or`. The array loop's operations 41 to 44 (runtime/eb.c)
  are the bit operators C's `&` and the bar of two bools didn't cover already, and reductions 6 to 8 are the bits'.
- Since 135c two loops of which the inner is short are one loop of `msp_k` for the blocks alone (`flat-letrec`,
  `flat-while`, at the end of lib/cgen.eb): the loops as they are written follow, and go on where the blocks stop. So a
  block is whole rows of `w`, and whole vectors too where 32 rows fit in it: with blocks of 1023 bytes for rows of 3,
  the 31 left over in each made it 1.75 times as slow.
- Since 138c a parallel loop is a record on its caller's stack in a list of open loops, which the pool's threads take
  from, the oldest first (runtime/eb.c, and the same in lib/cgen.eb for C on its own). A thread that waits for its loop
  helps only loops opened inside it: helping any other could keep it past its own loop's end, on a stack that only
  grows. Before, a thread-local flag made an inner loop run in order.
- Since 139c a bracket's builder calls `bracket-form-check` (lib/later.eb, linked in as `%statement-check`) on each
  form it makes: a dotted form whose leaves are constants goes to `ex-dotted-misfit`, as the check of a file's
  constants does (states 75 and 76). Its position is the bracket's. A lambda in dots takes a call of a def into its
  tree when the head's code is known (`lambda-tree`), and ndarray.ella's `written_out` puts the def's own tree in its
  place; an index that is a sum of two is `(both i k c)` in a leaf's axes, an axis that ndarray.ella splits in two over
  the same strides.
- Since 140b a thread, the watcher (runtime/eb.c), sets `EB_SH.due` when one turn has gone on for a millisecond while a
  task waits for something outside. Compiled units look at it where a function starts and where it loops (`EB_POLL`,
  from hosted.eb's `poll-lines`), patched code at its calls, and the evaluator at each step (`tick!`); the native
  program's own code doesn't. The task then looks whether something has come, and only if so is it copied out, at most
  a twentieth of the time. It isn't ready again until the poller has woken what came. Sockets are numbers in the shared
  state, and what a socket gives is logged as an effect is.
- Since 141b an import's package is looked for in `eb-packages/` beside the `eb.lock` it comes from before the store
  (expand.eb's `package-dir`). `eb fetch` hashes a package it takes from there, so one changed by hand is refused; an
  import trusts both places alike.
- Since 144b what was hot is a text `c-snapshot` keeps under the program's path (native.eb's `hot-table`): each
  function compiled and what the `x[i]` sites its unit asked about had been given, since a unit's text depends on them;
  and for one not compiled yet, the steps it has taken in all runs (`hot-end!`). At a function's first call `hot-first`
  writes its unit's text again with those and loads it if the cache has it, or runs `cc` if its steps have paid for
  that. A program with one of `hot-words` in it, or a function that checks something only while warming up (120g),
  isn't remembered. Patched code tests an annotated function's arguments in place (`eb_j_kinds`), with the evaluator's
  `typed-entry` as an island where that isn't enough.
- Since 146b a builder of more than some 1000 slots has a card for each 512 of them: the newest pointer stored there
  since the last collection that read it (runtime/eb.c's cards). A write to a builder's slots goes through the
  functions that keep the card, and an operation that moves slots makes the cards again.
- Since 148b when an error is raised outside every `try` of the program's, runtime/eb.c's `eb_under_read` notes the
  calls under way: the forms in the evaluator's frames (`form-note!`, called by eval.eb), and the return addresses in
  units, which `addr2line` turns into lines of the unit's C, where the `eb_pos` stored last is the call's position.
  Units are built with `-g1` for it, and C that hosted.eb writes must store `eb_pos` on a line before a call, not on
  the call's. Patched code notes its calls as the error passes them. native.eb's `calls-out` prints them, from
  `call-note`.
- Since 149b a primitive whose function is a closure of the program's own is written in an image as any record, and a
  library's `read-file` as an `R` and its directory, made again by `package-reader-at` when it is loaded; one of a
  package's isn't.
- Since 151b a range with an end left out is read only in `[ ]`: `a[lo..]` is `(index-span lo '_)`, whose `'_` each
  `index` instance takes as its axis's end. `(%open-range lo)` is what the reader makes of `lo..` elsewhere, and is an
  error.
- Since 153b a key of a filled array that isn't an integer for each axis goes to runtime/eb.c's `eb_va_part_get` and
  `eb_va_part_set`, which find the part's shape and steps (`eb_va_chosen`) and copy; at most 16 axes. lib/vars.eb goes
  into a `staged-fn`'s body, which is stage 0's, and still leaves brackets alone. A binder whose name ends in digits
  keeps the name it was written with in state 1 (`cv-fresh`), where `source-name` finds it.
- Since 103 `renamed` is a form of a module (expand.eb's `renamed!`): slot 22 of its context has its former names. An
  import of one goes to `gave-up`, which asks program state 77 (native.eb's `old-name-warner`, or `fmt-upgrade`'s,
  which notes the names and lets even those gone through) and compares versions. A plain import binds no former names:
  they are looked up when nothing else has the name (`old-name!`), so that only a use is warned of.
- Since 155 lib/surface.eb goes over each line it has read with whether its value is used (`checked`): `idle?` says
  which can do nothing, and a call can. A line that is one token is `(%alone x)` until then, so it has a place, and an
  `if` with no `else` ends in `%no-else`. `surface-read-as`'s second argument says what is read: a file, a REPL's line
  (its vars, state 78), or neither (`surface-read`: the formatter, `source_code`), whose lines' values may be used.
- Since 156 leaving early is a label, `(let %return '%leaving body)`, that `(set! %return e)` gives its value:
  lib/surface.eb's `exits` makes one only where an `if`'s `else` can't say it, and lib/vars.eb writes it away with the
  vars, since what follows a loop is already a function it calls at its end (`low-label`, `leaves?`). So nothing after
  vars.eb knows of it, but brackets, and cgen.eb refuses it in a kernel. `(let %held a[i] %held)` is the `a[i]` of
  `a[i] += e`: a map's is its value, not an option. A file's `var x` is `x·0`, `x·1` ..., one name for each line that
  assigns it (`top-vars`). tree-sitter-ella's `values` is any expression with a comma that no bracket holds, which its
  scanner tells (`_own_comma`): a rule for each place one may be passes the parser's table limit.
- Since 157 a call's `x = e` is `(%argument 'x e)`, which expand.eb's `fill-named` puts in its place once the form is
  built, as `fill-defaults` does defaults (151): state 79 has the names of each def's parameters, from its header
  before any form is expanded, or from the `fn` a splice defines (a record's `make-p`). Arguments not in the
  parameters' order are bound first, in the order written. A default between two given arguments is `f·vK`, a def the
  reader makes for each default that others follow. `a < b < c` is `(%chain a (< b) (< c))` until `resolve`.
- Since 158 the reader's errors for other languages' forms are surface.eb's `no-expr`, `side-by-side` and `not-closed`,
  which look at the tokens only once the file doesn't read, so nothing that reads changes; a name's are errors.eb's
  `habits` and `methods`. An error whose lines name no `.ella` place takes the innermost of the calls that `call-note`
  kept (`called-from`).
- Since 159 the primitive `list-length` counts whatever it is given: runtime/eb.c's `eb_list_length` tests for a list
  first, and `eb_count_of` has the rest (an array is known by its record's name, `ndarray`). base.eb's `length` still
  calls it. In a kernel cgen.eb's `prep-list` reads base.eb's `length` as `vector-length`, which there takes a string
  too.
- Since 160 surface.eb's `plain-type` reads the types of a def, a `fn` and a binding, and refuses a sized one; a
  record's fields are read by `type-datum`, as before.
- Since 161 `./eb help` is answered by the script before the native program is looked for: the list is its `commands`,
  and `eb help NAME` prints the lines about NAME of the comment it begins with.
- Since 162 `--erase-part=K/N` compares only every Nth call (lib/later.eb's `erase-mine?`), and tests/memo.py's `slot`
  gives a job of `TIMED` a place only once no other waits: all of them for one that uses every processor.
- Since 132b `try` in a splice's body raises a library's `error` instead of generating it (R6): program state 67 is the
  branch depth `try` was called at, and `error` on that depth, on no branch of code, runs. Without it a checker's
  mistake, caught by `try` to add where it is, was generated as code, and 132a's `sql` told no mistake while building.
  `syntax-error` of a literal, which has no position, takes the splice call's (state 68).
- Since 132b an open statement is read by `sqlite-more`, 64 rows a call, into a builder that `with_rows` keeps; what
  `with-resource` opens is an address alone, since it opens in an arena of its own: what else the opening made
  (`with-sealing`'s header) stays beside the C state and is asked for by address.
- Since 139a `f.(a)` of a def asks the native program for the def as a tree (`function-tree`, native.eb, a service the
  runtime calls as it does `instance-method`): its Core with other defs' bodies in place of their calls, a name for
  what is computed once, and constants. `plan` puts the arguments in it; a name is a block left on the stack, copied by
  `A_COPY + k` and dropped by `A_LET`. An `if`'s branches are both computed, so a loop that traps is given up and the
  def called for each element (`inlining`): that gives the def's own error, or the answer, if the trap was in a branch
  not taken. A def with an effect has no tree, so nothing is done twice. A program with no evaluator (`eb build`'s C)
  gets `#f`, and calls.
- Since 139a a kind narrower than 64 bits is only storage: `eb_ablock_in` widens a block of it and `eb_aput` narrows
  the last one, and `plan` sees `wide(kind)`, so operations stay as they were. The matrix product packs `b` in panels
  of 12 columns and computes 4 rows of them at once, their sums in 12 of AVX2's 16 registers, over `eb_kh_par`'s
  threads. It adds each element's products in order, without a fused multiply-add, so its bits are those of the loop.
- Since 139a the surface reads `f(e for i, j)` as `(f (indexed e i j))`. The splice `indexed` (lib/array.eb) splits `e`
  into a tree and leaves, each array leaf with the indices its axes have; `index-views` (lib/ndarray.ella) makes each a
  view with an axis per index, its stride 0 where the leaf hasn't it, and the rest is a dotted expression.
- Since 139 a kernel's glue takes a string for a slice of `i64`, `f64` or `bool`: its elements' bytes, which is what an
  array's data is. A `(slice t)` points into the string; an `(inout (slice t))` gets a copy with a word before it
  saying it came from a string, so what comes back is a string too (`kslice-bytes`, cgen.eb). lib/array-kernel.eb
  flattens each array parameter into that slice, its named sizes and, for `strided`, its offset and strides. Its
  indices are records holding which size they are below, compared while the code is made, so the kernel has no test for
  them but the slice's.
- Since 139 an operator with a dot builds `(dotted op a b)`, and the prelude's `dotted` splice flattens the tree of
  them under it into `(dotted-call 'tree (list leaf ...))`: the first record among the leaves gives the `dotted`
  instance whose `fuse` runs it. lib/ndarray.ella's `plan` compiles the tree to a stack program for `array-fuse`
  (runtime/eb.c), which runs it a block of 1024 elements at a time, so a fused expression costs one array and its
  blocks stay in the cache. A `$` in a splice's argument isn't evaluated yet when the splice runs, so shapes known
  while building are checked later, by the level checker (`chk-dotted`), which sees the constants and asks the
  instance's `fits`. An array's elements are a string's bytes: one object, no pointers for the collector to follow, and
  `index` on a record asks its `at`. Float reductions add by lanes and blocks whose sizes are part of the meaning, not
  of the machine.
- Since 138a `eb_kh_par` keeps its threads: a loop is a counter they watch, for about 100 microseconds and then asleep
  on a condition. The caller works too, and waits only for threads that took a chunk. A process that forks has no
  threads in its child, so the pool belongs to the process id that made it, and a child makes its own when it needs
  one. C on its own has the same pool from `par-glue`, under `MSP_TRAP_EXITS` and Linux, where a trap ends the program;
  `-DMSP_SEQUENTIAL` leaves it out.
- Since 138 a kernel's parallel loop is two things. cgen.eb's `prep-par` turns lib/parallel.eb's `par_for` and
  `par_gather` (primitives known by their C function's header) into the letrec that does them in order, marked in
  `par`, so the type checker, the traps and a plain kernel's C know nothing new. In a fast kernel (135) `par-group`
  instead makes the iterations a static function and calls `msp_parallel`, which the glue defines (`par-glue`) through
  `eb_kh`'s last entry, `par` (runtime/eb.c's `eb_kh_par`). A chunk has a `setjmp` of its own, so `msp_trap_to` and
  `msp_trap_what` are per thread. `par-independent!` decides whether the kernel is made at all, plain or fast.
- Since 137a a header whose name ends in `intrin.h` is read by clang with `-ast-dump-filter` for each name wanted: the
  whole AST of `<immintrin.h>` is too large to read each time. A macro there (`_mm256_slli_epi64` is a function,
  `_mm256_extract_epi64` isn't) has no declaration, so it can't be imported.
- Since 136a an operation of lib/vec.eb has two C texts: GCC's vectors, and under `__FRAMAC__` a contract over the
  slice it reads or writes, so WP checks a vector loop's indices (but not `vec-fold`'s, whose loads are taken as
  proved, nor that a loop stepping by its lanes ends) and takes the lanes on trust, as `run` against the C tests them.
  Lanes of `f32` in `run` are floats that `as-f32` has rounded after every operation, which is what the instruction
  does: a double holds the exact sum or product of two `f32`s closely enough that rounding twice is rounding once.
- Since 136 a kernel type may be `(vec t n)`, which only C functions take and return: lib/vec.eb's operations are
  `c-function` values whose header is their definition's text, starting `#ifndef MSP_INLINE_`. `cf-declare!` (cgen.eb)
  puts that text in the unit instead of an `#include`, and `inline-arg` passes a slice whole. More than 4 lanes are a
  struct of 4-lane parts: GCC kept a 64-byte vector in memory on AVX2, and its dot product was slower than scalar.
- Since 135a a block of 135's may fail and the loop go on with blocks later: `cgen.eb`'s `fl-*` emit an outer loop
  whose checked part runs a budget of iterations that doubles, so a loop of bad blocks costs little more than the plain
  one. Every value has a width, from its element type and the operators over it, and those of at most 31 bits are
  `int32_t`; their sums over a block are bounded by 1024 of them, and added to the 64-bit accumulator after it. A
  branch becomes `c ? x : y` with both sides computed, so only what can't trap (or whose check is the block's) goes in
  one.
- Since 135 `c-load` makes a kernel again with cgen.eb's `fast` set (`kernel-made`, native.eb), so `kernel-source`
  still shows the plain C. `fast-letrec` and `fast-while` put blocks before a loop's own C and change nothing after
  them. A block commits only if the OR of `x + 2^k` over its unknown operands has no bit above `k`, with `k` the
  largest that keeps every checked result and 1024 terms under 2^62 (`fl-build`). An index is in bounds because
  `msp_left` cuts the blocks to every slice's length. The C starts with `/* msp: native */`, which `eb_c_compile` looks
  for: the flags and the processor's name and features then go into the digest that names what it builds. A prefix sum
  has no blocks: vectorized with OpenMP's `scan` it ran 5 to 10% slower than the checked loop on AVX2, which matches C
  by hand. A kernel named as an ISO C math function (`round`, `labs`) gets a `_` first, as `sqrt` did: with these flags
  cc inlined C's `round` where the glue called the kernel's.
- Since 132 glue can make every kind of value: `eb_kh` (runtime/eb.c) ends in `sym`, `tagged` (a record, its tag a
  symbol), `map` and `list` (packed, 126). cgen.eb's copy of the table stops before them; vendor/yyjson/eb_yyjson.h's
  has them all, and the two must agree in order. A record's tag goes to C as a value, since `symbol->string` drops the
  qualifier of its name (118c). `c-call`, listed as an effect since 64, is bound for programs. `eb_c_includes` records
  the headers it reads in `EB_DEPS_FILE`, so the tests' memo sees a vendored source change. `derive-json` (prelude.eb)
  makes data only; lib/json.eb's `json-shape-c` makes the C.
- Since 131a the `c-function` record has eleven fields: parameter names (8), the result bounds of an
  `ensures P <= \result <= Q` (9, `result-bounds`) and the `requires` C can say (10, `requires-checks`), from
  `contract-extras`. The value glue calls `cf-requires-fn`'s `eb_req_NAME` first. cgen.eb's `c-call-name` calls
  `req-wrapper-c`'s `msp_c_req_NAME`, which carries the contract, so WP proves a kernel's use of its `ensures`. c.eb's
  `c-index` makes `index-proof`s from field 9. The fuzzer draws arrays (`fuzz-decl`, `fuzz-cap`) and bounds from
  `requires` chains (`chain-bounds`). `grader-version` is part of a verdict's cache key.
- Since 130a cgen.eb's `while` emission starts with `hoist-calls!`. It collects the `const` and `pure` C calls whose
  arguments are `invariant?` in the loop (`loop-binds`: the variables the loop binds or assigns, and whether it writes
  memory), declares `eb_h<id>` and `eb_h<id>_made` before the loop, and `call-expr` emits `hoisted-expr`'s memo for
  each. `effect` calls `unused-result-check`. `cf-arg-c` and `read-view` (types.eb's `kc-read-view`) let an `inout`
  slice stand where C reads one. In native.eb, `cf-slices` makes write modes an `(inout (slice t))`; the value glue's
  `cf-slice-backs` returns `(elements . result)`, which `cf-write-back` stores into the builders.
- Since 131 `cc -E` runs with `-C`, and `cpp-chunks`, `cpp-tokens` and `chunk-contract` skip comments and directive
  lines. A function's contract is `cpp-contract`'s (its own header's) or `kept-contract`'s (runtime/contracts/). The
  `c-function` record grows to eight fields: preconditions (field 4) from `contract-preconditions` (`acsl-clauses`,
  `acsl-intervals`: `"uchar_or_eof"` or `((lo . hi) ...)`), the contract (6) and `(grade . how)` (7) from `cf-grade`.
  That runs `wp-grade` (frama-c `-wp -wp-rte -wp-fct`) when the header has the body (`has-body?`), and `fuzz-grade`
  otherwise. `fuzz-grade` builds `fuzz-harness`'s C from `acsl-c`'s translation of `requires`, `ensures` and `assumes`.
  Each verdict is cached at `grade-<content-digest>` in the C cache's directory. cgen.eb's `cg-c-preconditions` is
  gone.
- Since 130 `c-import-names` runs `cc -E -dD -P` after clang, in the same `sh`, separated by a `\001`: a wanted name's
  declarations, cut from the preprocessed text by `cpp-chunks` and tokenized by `cpp-tokens`, give its attributes
  (`cpp-attributes`, those in `cpp-kept`), the `c-function` record's sixth field (cgen.eb's `cf-attributes`, `nil` for
  a record without one). `cf-slices` turns an `access read_only` pointer with a count into a `(slice t)` or `str`. At
  stage 0 `cf-call` checks the claims (`cf-claims-check`), and the value glue copies a slice into a malloc'd array. In
  a kernel `cf-arg-c` passes `(a).p` and wraps a count in `msp_c_count` and a nonnull pointer in `msp_c_nonnull`, both
  checking only under `MSP_CHECK_PROOFS` (`c-claims-c`). A wanted name no declaration has is looked up as a `#define`
  (`cpp-macro`, `macro-literal`).
- Since 129b `ptr` is a kernel type: cgen.eb's `cf-kernel-types` and `kc-iface` give it as `long`/`i64`, and
  `call-expr` casts a `ptr` argument `(void *)(intptr_t)(a)` and a `ptr` result `((long)(intptr_t)f(...))`. `void` is
  still refused.
- Since 129c `eb_c_compile` names what it builds by a digest of the C text and, when it has any, of the local headers
  it includes (`eb_c_includes`: each `#include "h"` line's file, beside the including header or in the working
  directory, and theirs to depth 8), so a header edited between runs is built again; C with no local header keeps its
  name.
- Since 125a a stream (lib/streams.eb) is `(init step . size)`, its size code for how many elements it yields or `#f`
  (`sized-stream`, `s-size`; tested with `code?`, since `eq?` on code is lifted). `s-into` folds `push!` over a builder
  made `(reserve! (transient (vector)) size)` when the size is known, and `s-to-vector` freezes it.
- Since 123c a staged function's record (later.eb's `make-staged`) has a slot 8, its hints: `@static` sets its 0, and
  `staged-apply2` runs a call with values through `entry`, not the erasure, unless generating or erasing (the
  `staged-erasure` prim counts as erasing); `@dynamic` puts its parameters in its 1, and `entry` is then
  `shared-entry`: the entry for the other keys of the `sharer` (the record again, those parameters `()` ones, kept in
  slot 2), given them when called. std.ella's splices define the function first (`f%static`, `f%dynamic`; passed to
  `staged_fn` directly a `fn` would be let-bound and float above the defs), and native.eb's `staged-fn` takes the
  closure back from a def the tiers wrapped (`untiered`, by state 28). 124b's `bta` counts a call of a `@static`
  function (`static-mask`) as a key.
- Since 126 a list may be a run: runtime/eb.c's `K_RUN`, its fields the elements and then the tail, and a list value in
  it the word `eb_run_ref` makes, tagged `...100` (`EB_ISRUN`; `EB_ISREF` is a pointer or one, `EB_REFOBJ` its object).
  Every reader of pairs goes through `eb_is_pair`, `eb_pcar` and `eb_pcdr` (hosted.eb's `pair?` too). `eb_copy` packs a
  chain of untraced pairs it copies into one run (`eb_pack`), forwarding each pair to its place; `vector->list` makes
  runs. The walkers, images and `eb_tag` see a run's element as a pair, so meters, images and hosts are as before; the
  patcher refuses one as a constant. base.eb's `length` and `nth` are the primitives `list-length` and `list-drop`,
  which jump inside runs; the seed was refreshed for them.
- Since 127 a vector builder's slots are a block with a word in front (runtime/eb.c's `eb_vslots`), and `freeze!` of
  one past `EB_LARGE` (8192) elements writes the vector's header in that word and returns the block: a large object,
  out of the arena, in `eb_shared`'s `larges` with the region it was born in (`born`, a word `freeze!` allocates in the
  arena: a frame entered after it has a mark above it, which the arena's top would not be). Its elements are older than
  it, so only a collection of that region can move them: `eb_copy` queues a large object of the region it reaches,
  `eb_collect` scans the queue with the copy, frees the region's large objects it didn't reach and gives the others to
  the region below (`born = mark`). `eb_in` and a builder's `hi` (`eb_ref_at`) see a large object as at its `born`;
  `eb_host_reset` frees the call's. `EB_GROWABLES=1` prints, at exit, how many vector builders grew past `EB_LARGE`,
  and the most at once.
- Since 129 `c-import` reads a C function's pointer parameter or result (not a string) as `ptr` and a void result as
  `void` (native.eb's `cf-type`): at stage 0 a `ptr` is an i64 (`cf-stage0-types`), the glue casts it through
  `intptr_t`, and a void call returns nil; a kernel still refuses both (`cf-kernel-types`). lib/c.eb's `with-resource`
  is eb: the handle a vector builder `(resource address live?)` made inside a `with-arena`, `try` around the body (its
  error raised again without its class, `unclassed`), then `close` and the escape check (`resource-in?`).
  runtime/eb.c's `EB_FOREIGN_CHECK` (`eb_fc_copy`, `eb_fc_release`) gives `c-call`'s string arguments and a kernel
  glue's `sbytes` copies in mappings of their own, unmapped after the call.
- Since 123d a frame has `every` (runtime/eb.c's `EB_ENTER_REGION`): `eb_leave` and `eb_tail` collect a region of any
  size, without the threshold or the doubling rule. hosted.eb's `lift` makes one for a function `region-fn?` names,
  which asks the unit's lookup for `(%region . name)`: unit-text answers from the hint (program state 64, `region?`),
  set by `hint!`'s `region`. `reserve!` grows a builder's storage once (a vector's to exactly n, a map's table through
  `eb_map_regrow`, which growing on `map-set!` shares), and `eb_bld`'s `growths` counts each growth
  (`builder-growths`). Programs may ask `(c-hosted-stats #f)`, their own heap's meters.
- Since 123f surface.eb's `declared-name` of a `%decorated` is its def's name, so `@a @b def f` is `@b`'s code, then
  `(a f)`, as before a record; std.ella's tier hints given a name (`sym?(syntax_datum(d))`) make only their `hint!`
  call (`@region`'s two). State 64 maps a def to a list of its tier hints (`hint-add!`; `noinline?`, `inline?` and
  `region?` look in it).
- Since 120c `warming-up?` is a primitive the evaluator answers `#t` (native.eb's prims) and hosted.eb compiles to
  `EB_FALSE`, so a check under it is made while a function is interpreted and is constant-false C once it is compiled.
  lib/c.eb's `with-resource` walks its result for the handle (`resource-in?`) only then; compiled, it compares the
  result itself (`resource-is?`).
- Since 109 `./eb repl` (native-main's `--repl`, native.eb's `repl-command`) runs inputs in one program module,
  expand.eb's `repl-start!`: the preludes run as run-source runs them (`run-preludes!`), then a module for `repl.ella`
  in the current directory whose slot 18 lets `define-here` define a name again (the same `name·qN`, so closures see
  the new value). The generation cache's state (44) is always on in a REPL, its directory `#f` unless `--cache` gives
  one (`cached-def`, `cached-esc` and `cache-report` need a directory): its `def-hash` is what says a value must run
  again. A REPL runs interpreted, as an image holds an interpreted closure (its environment `G`) but not a compiled
  one. An input's text is padded with newlines to its line in the session, so positions, errors and hashes (canon
  includes `where`) are the session's; a restore expands the saved inputs at the same lines, registers each name's last
  def, runs the imports' forms, defines the functions and then the values, and compares hashes. surface.eb's
  `top-groups` reads a file's lines as `groups` did, but a name or constant alone on a line becomes `(do x)` at its
  line, since `top` and `at-build` took every top-level item for a form.
- Since 108 lib/doc.eb reads a file's `##` comments by lines, not through surface.eb: a definition is a line at column
  0 that starts with a declaring word (`def`, `splice`, `record`, `variant`, `trait`, `instance`) or is `name = ...`,
  after a doc comment and any decorator lines; its signature is its head (to the `:` at bracket depth 0, over lines
  while brackets are open) or, for a declaration, its line and the block under it. Its examples program
  (`./eb doc --test`, native-main's `--doc --test`) is run by run-source as `file.examples.ella` beside the file, never
  written: it has the file's line count, each example's lines at the file's lines (its `def` on the blank line above),
  the import on line 1 and `doc_expect` after the last, so an error in an example names its line. The page fills
  paragraphs at 119 columns, a code span one word, as Prettier does, so docs/std.md needs no ignore rule; the server's
  hover (server.js's `describe`) reads the same `##` lines.
- Since 94e types.eb's `resolve!` rewrites, among the forms `type-check-program` returns, a call of a prelude trait's
  name (`builtin-resolved`) or a program's trait's method whose bounded type parameter it knows as a type with the
  instance into a call of the instance's global, from state 45. `with-bounds` takes the def's arity, declares the def
  in state 45 as `(%bounded . name)` (the new stage −1 primitives `declare-bounded!` and `bounded-of`), and binds each
  name its body uses that is such a def sharing a trait, checked by `same-code?` (which now compares globals) against
  the body's own reference, to a function that calls it through `apply-with-instances` with the body's instances.
  surface.eb's `negate-unary` makes `-x` in such a body `(negate x)`. A map type may be `(map k v h)` (`set t h`), `h`
  a named instance the checker scans from `(def n (make-instance ...))`, `%default` when left out; `inst-fits?`
  compares them. `eb_trie_set` keeps the key a map has.
- Since 94 the reader makes `a.b` `(%field a b)` and `p with x: e` `(%with p (x e))`; prelude.eb's records section
  expands them over expand.eb's `declared-records` (the record descriptors in a module's stage-1 scope). types.eb
  learns a record from its constructor's `(fn (x y) (make-record 'point x y))` (`record-constructor!`), and `if-arms`
  narrows on `record-of?`. A record's case is a pattern in `=`, `for` and parameters (surface.eb's `record-pattern?`;
  `type-annotation?` wants a type's shape), and by name (prelude.eb's `pat-norm`).
- Since the freeze (2026-12-14, after 80) the prototype gets no new features, and nothing needs it to run: the native
  program is built from a seed, `bootstrap/eb-seed.c`, the native program's C with no standard library's path in it
  (`build/native/eb --seed` writes it). `./eb` builds it with cc and has it build eb0 (`--build --stdlib=DIR`),
  compiling with the sources' own `hosted.eb`, run from source (`hosted-exe`'s third argument), so a seed older than
  the sources builds them, a new primitive included. Refresh the seed when it can't (its reader, expander or evaluator
  lacks what the sources need), and check that eb0 writes the same seed back.
- Since the freeze the native program has what were the prototype's own flags: `--check-proofs` (every C it builds a
  debug build), `--check-core` (every bracket checked as Core, the prototype's `MSP_CHECK_CORE`; tests/golden.py passes
  it), `--erase-check` (later.eb's "--erase-check": how each code value was made, by its serial and itself, state 42;
  its report printed last, on stdout) and `--cache=DIR` (expand.eb's "the generation cache": a def's hash by content,
  Tarjan over what it reaches, state 44; images through native.eb's `cache-img-load`, names kept). tests/erasure.py and
  tests/cache.py run them. Where the counts differed from the prototype's, the native program compiles in what the
  prototype loaded (surface.eb's and surface-print.eb's defs), and a map is an image natively (the prototype's wasn't);
  15 and 65 follow the clock. An image refuses a builder the program made (arena > 0), as the prototype's does; the
  evaluator's own (a letrec's environment) go across. A change to native-main's parameters or to build-source is one
  the seed runs: refresh the seed first.
- Since the retirement (2026-12-14) nothing is Python but the test harnesses (`tests/`, through `./eb`), and the
  goldens are the native program's output: `NN.out` interpreted, `NN--compile.out` compiled where that differs (until
  then the prototype's, and the native program's own where it differed). tests/reader.py compares lib/read.eb with the
  prototype's reading of the experiments, recorded then (`tests/golden/reader.out`). A failed run exits 1
  (runtime/eb.c's `c-exit`), a usage error 2.
- A string inside a value prints in double quotes, as the readers read it (`\\ \" \n \t` escaped): printer.py's
  `show_str`, code.eb's `show-str!` and runtime/eb.c's `eb_show` must agree. (Until 94b, runtime/eb.c's `eb_text_repr`
  stayed Python's `repr`, since map keys' content digests were of that text.)
- Since 154 tests/tiers.py compares the tiers on random programs, and them with Python. Its table `KINDS` has each
  construct in `.ella` and in Python: one that is added, or meant to differ from Python, changes a row there. State 69
  is why a unit wasn't made (an error of hosted.eb's, `hosted: ...` when it is meant), which `@compile`'s warning
  shows.
- Since 143 a hot local closure is lambda-lifted (lib/lift.eb). At each call of a closure eval.eb asks core.eb's
  `core-local` (`%local` where the evaluator is compiled), whose table is state 70, made only while compiling;
  `patch-cost` reads `--eager` from it. A lifted function's name comes from the closure's by `symbol-name`, since a
  name with a generated mark is renamed by `canonical` and its tier would look for another. A closure is known by the
  identity of its body and parameters, and only if the body is a form: `true` or `x` as a body is every other's too.
- Since 144 runtime/eb.c's `eb_apply_hook` calls a lifted closure's function (`eb_direct`, from state 71) and a tiered
  module-level one's (`eb_direct_tiered`, which reads the tier's slots 1, 2, 5 and 9, so a change to `tier-new`'s
  layout changes it too), unless something watches calls. No `try` is between them and their caller, so `eb_jit_pcall`
  gives an error the position compiled code was at, before its own.
- Since 145 a run (126) with raw words is a range: its first integer and how many. Code that reads a run's elements
  goes through `eb_pcar`, `eb_pcdr`, `EB_RUN_N`, `EB_RUN_TAIL` and `eb_run_drop`, never its fields.
- Since 146 `eb_end` moves: past the program's limit it is a little past `eb_top`, till a `try` puts it back
  (`eb_mem_stop`, `eb_mem_calm`). A fault near the stack's end is taken on a stack of its own and is a trap like any
  other. Storage outside the arena that a program can grow asks `eb_room_for` first.
- Since 147 `.ella`'s `/` is the primitive `float-div` and its `//` the primitive `//`; the core's `/` is an
  S-expression's. A place that lists `/` lists the three.
- Since 148 the hints for Python's names are lib/errors.eb's `habits`; those for a library's names read its export list
  (lib/native.eb's `library-hint`, whose list of libraries a new one is added to); a run-time error's callers are
  lib/types.eb's `type-error-hints`.
- Since 149 a run starts from a snapshot (lib/native.eb's "snapshots"): the program state's slots in `snap-slots`, the
  globals and the checkers. A new slot of the program state that loading a library writes goes into `snap-slots`; a
  flag that changes how libraries load is left out of `snapshots?`, which then has none. The files are `*.snap` in
  `/tmp/eb-c-UID`; one that couldn't be made says why after `none:`.
- Since 150 a name a `.ella` file neither defines nor imports is looked up in std.ella if it is one of lib/expand.eb's
  `common-names`; a new one there must not be a primitive's or the prelude's.
- Since 151 `def f(x, y = e)` is read as the def of `f` and one of `f·d1`, whose entry in state 19 lists the numbers of
  arguments; lib/expand.eb's `fill-defaults` goes over each form once it is built, only in a program that has defaults,
  and makes `(f a)` a call of `f·d1`. A call that code makes while the program runs isn't gone over. An f-string is one
  token (`fstr`) that holds its expressions' tokens; the formatter and the editor grammar's scanner find its end by the
  same rule, so a change to one is a change to the three.
- Since 152 state 49 also decides what `print` and `show` write: a symbol there means the program's main file is a
  `.ella` file. It is set before the preludes and libraries run, and it is in the key of a snapshot (149) and of a
  cached generation (32), since a library may keep a text `show` made. `said` (lib/code.eb) is the text of a value in
  the implementation's messages; `show-value` stays for keys and digests, which mustn't depend on the program. In
  runtime/eb.c a trap's value goes through `eb_said`, which asks the evaluator.
- Since 153 lib/vars.eb's `lower-vars` goes over each form of a program once it is expanded, before the type check, and
  over code given to `run`, where it finds a `set!` or a `while` at stage 0: what is left has neither, so no pass after
  it knows of `var`s. Brackets are left alone. A loop is told from a nested function by its generated name and its
  place (`derived?`) and by being called only in tail position (`tails?`): a splice that makes a loop of its own passes
  both, or its body can't assign. A comprehension reads a `var` through a `let` the reader puts around it
  (`vars-held`).
- Since 120g a C function whose header claims something checked in warm-up has arity -2 in its `prim` record. core.eb's
  `core-call`, the evaluator's call, gives such a call to program state slot 74 (native.eb's `cf-warmer`) as a frame;
  compiled code's comes through `unit-apply` as a list, which means no check, only that an object it frees is
  forgotten. A kernel calls C itself, so what a kernel frees is not forgotten.
- `experiments/NN-*.msp`: one numbered experiment per roadmap step, each with an acceptance test; README.md and
  docs/roadmap-done.md record results.
- `tests/golden/`: expected output of every experiment, interpreted (`NN.out`) and compiled where that differs
  (`NN--compile.out`); `reader.out`, tests/reader.py's.
- `tests/verify/`: the C back end verified (roadmap §F, "Verifying the C back end"): kernels emitted by `kernels.msp`,
  CBMC harnesses, the same kernels annotated in ACSL by hand for Frama-C WP (`wp.c`, `wp-beh.c`; keep them in step with
  what CGen emits), and a random-program tester (`fuzz.msp`).
