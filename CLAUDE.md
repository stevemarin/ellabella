# ellabella2

A staged Lisp (MetaML-style brackets `` ` `` and escapes `~`, files as brackets, splices). The Python implementation is
the prototype and future bootstrap compiler; the end state is a self-hosted ellabella (docs/roadmap-usable.md, Plan 5).

## Layout

- `src/ellabella2/`: the implementation (was `msp.py` until experiment 34). Modules in layer order, lowest first:
  `values` (data, errors, symbols) → `placement` (genlet placement, names by content) → `core` (Core grammar) →
  `reader` → `syntax` (splices, module scope, authority) → `printer` → `interp` (the evaluator, cache) → `later` (code
  values as later values: staged functions, 43) → `images` → `fork` → `pygen` (`--compile`) → `cgen` (offshore to C) →
  `prims` → `memory` → `check` (level checker) → `ebeval` (the evaluator in eb's primitives, 52–55) → `native`
  (building and running `--native`'s program, 58–62) → `cli`. An import from a lower module is a plain
  `from .x import`; one from a higher module is `lazy from .x import` (Python 3.15), which is how the cycles between
  them are broken. Keep to that rule when adding imports.
- `prelude.eb`, `lib/`: the standard library. It stays at the repo root (`syntax.STDLIB`); experiments import it by
  relative path (`"../lib/streams.eb"`). `lib/std.ella` (74) is the library for programs, in the surface syntax: lists,
  numbers, strings, maps. The implementation's own libraries don't import it.
- `lib/surface.eb` (44): the surface-syntax reader, in eb. A `.ella` file is read with it (`Interp.read_forms`) into
  the same S-expressions; the harnesses run `.ella` experiments too. docs/surface-syntax.md §5.1 has the mapping.
  Surface splices (45) expand through `splice-args` in `prelude.eb` and run while generating (`later.splice_generate`).
  A module an experiment only imports goes in `experiments/NN/`, which the harnesses don't scan. `lib/surface-print.eb`
  (46) prints code in the surface syntax; the `surface-show` primitive calls it with the canonical form and returns
  text.
- `runtime/eb.c` (50): the hosted tier's C runtime (values, §8's arena, primitives). `lib/hosted.eb` compiles Core to C
  over it; `hosted-c` and `hosted-load` call it like `surface-show` does; `hosted-exe` (51) builds a standalone
  program. Experiment 19's program and compiler are in `experiments/19/selfcomp.msp`, loaded by 19 and 50.
- `lib/eval.eb` (52), `lib/bracket.eb` (53), `lib/place.eb` (54) and `lib/names.eb` (55): the evaluator, the bracket
  builder, placement, and names and splice calls in eb (Plan 5, S2), installed by `--eval=eb` in place of
  `Interp.ev`/`apply`/`build`/`guarded`/`global_name`/`effect`/ `check_statement`/`splice_call`/`code_of`/`in_module`
  and `placement`'s `Acc`/`place`/`strip_slots` (through `placement.EB`). A `%` primitive that calls an `Interp` method
  must look it up when called (a lambda), not when installed, or it keeps calling the prototype's. It reaches the
  prototype's data and its bracket builder through `%` primitives (`ebeval.py`, `syntax.EVAL_PRIMS`, privileged). It
  runs compiled, so it may not call prelude functions or `case`.
- Since 56 the implementation moves onto eb data and runs as native C (the Python consumers retire; roadmap Plan 5, "S2
  on eb data"). `lib/read.eb` is the reader, written to compile with the hosted tier. Since 57 the runtime has builders
  (malloc'd, registered as the collector's roots), maps and `try`, so eb code there may keep its state in builders (and
  `map-keys` since 61). Hosted code resolves relative paths against the file being run, as stage 0 does. `%` primitives
  aren't added any more.
- Since 58 the evaluator runs natively: `lib/core.eb` is eval.eb's `%` interface over eb data, and `lib/native.eb`
  links them (`hosted-exe`'s links: each `%` name compiled as a core.eb function) with the primitives and the top-level
  loop. The native program is built once into `build/native/`, keyed by its sources (`native.py`). A library has no
  effects, so `native-main` is handed `print` and `read-file`, and a configuration (the Python prelude's source,
  EFFECTS, PRIVILEGED, the prototype's primitive names, the standard library's directory). Keep eval.eb's interface the
  same on both sides: a change to it goes into ebeval.py and core.eb.
- Since 59 brackets, code values and placement run natively too: `lib/code.eb` is bracket.eb's and place.eb's `%`
  interface over eb data (code values, generated names as symbols, sets, Accs, printing code, the scope checks), and
  `lib/later.eb` is later.py (R1–R6, staged functions, genlet, genletrec, the computed binders). Their frames are
  `(%buf)`, a builder on both sides; eval.eb's `%frame` is a vector natively. What Interp keeps is in the native
  program's `(program-state)`. A link target's name must be unique among the unit's module-level functions (hence
  `cv-`, `later-`), and a name the prelude defines as a splice (`memq`, `record`, ...) can't be a library's function. A
  change to bracket.eb's or place.eb's interface goes into ebeval.py and code.eb.
- Since 60 expansion runs natively too, so `--native` runs a program with no Python: `lib/expand.eb` is
  Interp.expand_forms, the module system (ModCtx as a builder, a module's names as symbols `name·qN`), load and
  names.eb's `%` interface over eb data; `lib/surface.eb` is compiled in for `.ella` files. Its state is
  `(program-state)` from slot 11 (expand.eb's header says which). A parameter mustn't share a name with a module-level
  function it calls (`config`, `st`), and a module-level value can't hold closures (the hosted tier makes it a
  constant): make it a function. A change to names.eb's interface goes into ebeval.py and expand.eb.
- Since 61 the native program prints what printer.py prints (maps in stage 0's order: runtime/eb.c's `map-keys`, by
  blake2b content digests as values.key_hash), and `lib/surface-print.eb` is compiled in (`surface-show`). A primitive
  a native library calls must be one the hosted tier has (hosted.eb's table, runtime/eb.c) and one the prototype has
  too, while the prototype runs an experiment that loads the library (see the freeze, below). Natively a string's byte
  i may be inside a character: test prefixes with code.eb's `bytes-at?`, not `substring`, which refuses to split one.
- Since 62 `lib/hosted.eb` is compiled in too: `hosted-c`, `hosted-exe` and `hosted-load` are native (runtime/eb.c's
  `c-compile`, `c-exec` and `c-hosted-run`, handed to `native-main` as effects; `dlopen` for a unit). The prototype has
  the runtime's names as stubs, so native.eb expands there. `--native-self` runs a program with eb1, the native program
  built by the native program (`native.self_build`).
- Since 62b the native program reads what it needs to know itself: `builtins.eb` (effects, privileged names, eval.eb's
  `%` interface, the prototype's primitive names; syntax.py reads it too), `base.eb` (the Python prelude) and
  `runtime/prelude.h` (cgen's C prelude). A new primitive in prims.py goes into `builtins.eb`'s `prims` too
  (`tests/native.py` checks). `build/native/eb file.msp` runs a program; `build/native/eb --build` builds the native
  program with no Python (eb1 from eb0, eb2 from eb1: the same C, S4's fixed point).
- Since 63 `--native --compile` compiles: native.eb's compiler (program state slot 29) compiles what `run` runs and
  each module-level function, when first called, to a hosted unit (`dlopen`). Only data crosses into a unit
  (`unit-data?`), and only code whose closures don't escape is compiled (`escape-free?`); the rest stays interpreted.
  The runtime's error messages are stage 0's, since a compiled program's errors must read as the interpreter's.
- Since 64 the C back end is native: `lib/cgen.eb` is cgen.py (offshore, kernels, inference, ACSL, units; it must emit
  the prototype's C byte for byte, which `ellabella2 --native build` and `tests/verify.py --native` check), and
  `lib/check.eb` is check.py (`check`). native.eb's offshore section is prims.py's C primitives: a kernel is loaded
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
- Since 71 `ellabella2 file` runs the native program, compiling (`build/native/eb` too; `--interpret`: not), and
  `--proto` the prototype, which the harnesses run through golden.py's `MSP` (`ELLA` is the native command). The
  prototype's own flags (`PROTO_ONLY` in cli.py: only `--eval=eb` now) need `--proto`. The goldens are still the
  prototype's output.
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
  map key. A check for a literal atom (`int?`, then `str?`) needs `float?` too. Kernels refuse floats.
- Since the freeze (2026-12-14, after 80) the prototype gets no new features, and nothing needs it to run: the native
  program is built from a seed, `bootstrap/eb-seed.c`, the native program's C with no standard library's path in it
  (`build/native/eb --seed` writes it). native.py builds it with cc and has it build eb0 (`--build --stdlib=DIR`),
  compiling with the sources' own `hosted.eb`, run from source (`hosted-exe`'s third argument), so a seed older than
  the sources builds them, a new primitive included. Refresh the seed when it can't (its reader, expander or evaluator
  lacks what the sources need), and check that eb0 writes the same seed back. An experiment after 80 is the native
  program's alone (tests/golden.py's `FROZEN`): its golden is what it prints natively (`tests/native.py --update`:
  `NN.out`, and `NN--native-compile.out` where compiled differs), and the prototype's harnesses skip it. An earlier one
  still runs on the prototype, so a library it loads there (56–62 load native.eb and its libraries) must still run
  there; when a change can't, add the experiment to `RETIRED`. The prototype stays the reference for what it ran.
- Since the freeze the native program has what were the prototype's own flags (the first step to retiring
  `src/ellabella2`): `--check-proofs` (every C it builds a debug build), `--check-core` (every bracket checked as Core,
  the prototype's `MSP_CHECK_CORE`; tests/native.py passes it), `--erase-check` (later.eb's "--erase-check": how each
  code value was made, by its serial and itself, state 42; its report printed last, on stdout) and `--cache=DIR`
  (expand.eb's "the generation cache": a def's hash by content, Tarjan over what it reaches, state 44; images through
  native.eb's `cache-img-load`, names kept). `tests/erasure.py --native` and `tests/cache.py --native` run them. Where
  the counts differ from the prototype's, the native program compiles in what the prototype loads (surface.eb's and
  surface-print.eb's defs), and a map is an image natively (the prototype's isn't); 15 and 65 follow the clock. An
  image refuses a builder the program made (arena > 0), as the prototype's does; the evaluator's own (a letrec's
  environment) go across. A change to native-main's parameters or to build-source is one the seed runs: refresh the
  seed first.
- A string inside a value prints in double quotes, as the readers read it (`\\ \" \n \t` escaped): printer.py's
  `show_str`, code.eb's `show-str!` and runtime/eb.c's `eb_show` must agree. runtime/eb.c's `eb_text_repr` stays
  Python's `repr`: map keys' content digests are of that text.
- `experiments/NN-*.msp`: one numbered experiment per roadmap step, each with an acceptance test; README.md and
  docs/roadmap-usable.md §6 record results.
- `tests/golden/`: expected output of every experiment in both modes, and natively where that differs
  (`NN--native.out`, 61).
- `tests/verify/`: the C back end verified (roadmap §F, "Verifying the C back end"): kernels emitted by `kernels.msp`,
  CBMC harnesses, the same kernels annotated in ACSL by hand for Frama-C WP (`wp.c`, `wp-beh.c`; keep them in step with
  what CGen emits), and a random-program tester (`fuzz.msp`).

## Commands

```bash
uv run ellabella2 [--interpret] file.msp      # the native program runs it, compiling as it runs (71); --native-self: eb1 does (62)
build/native/eb [--interpret] file.msp        # the native program itself (62b); --build: it builds itself; --seed: writes bootstrap/eb-seed.c
uv run ellabella2 [--cache=DIR [--cache-trace]] [--erase-check] [--check-proofs] [--check-core] file.msp   # natively too
uv run ellabella2 --proto [--compile] [--cache=DIR] [--erase-check] [--eval=eb] file.msp   # the prototype runs it
uv run ellabella2 [--proto] build file.msp [dir/name]  # run it, then write its kernels as C (41; natively, 64)
uv run ellabella2 --proto --check-proofs file.msp     # C with proved indexes checked anyway (42)
python3 tests/all.py [--evaleb] [--no-verify] [NAME ...]  # every harness at once (evaleb if asked), mypy, ruff; reuses unchanged runs
python3 tests/golden.py [NN ...]      # the prototype, both modes, vs tests/golden/; --update rewrites
python3 tests/erasure.py [NN ...]     # staged code vs its erasure (31-builders has 1 expected mismatch)
python3 tests/cache.py [--native] [NN ...]     # two runs with --cache: all hits, same output
python3 tests/erasure.py [--native] [NN ...]   # every run against its erasure
python3 tests/evaleb.py [-v] [NN ...] # --eval=eb vs the interpreted goldens (52–55), live-peak's ideal peak aside (72); ~7 min
python3 tests/reader.py               # lib/read.eb, native, reads every source as the prototype (56)
python3 tests/native.py [-v] [NN ...] # every experiment natively, --interpret, vs native's golden (61); --update records them; --self: with eb1 (62); --compile: compiled, as a plain run (63, 71)
python3 tests/verify.py [--fast] [--native]  # the C back end: CBMC, Frama-C WP, a fuzzer, vs recorded results (§F); tools optional; ~7 min, --fast skips WP on every experiment; --native: on the native program's C (64)
uv run mypy                           # strict, src/ and tests/
uv run ruff check src tests
npx prettier --write '**/*.md'        # Markdown: prose wrapped at 119, tables aligned (.prettierrc.json)
npx markdownlint-cli2                 # Markdown lint (.markdownlint-cli2.jsonc)
```

Run `python3 tests/all.py`, Prettier and markdownlint before calling a change done, with `--evaleb` after a change to
the evaluator or to what it calls. Every harness reuses a run while none of the files it read has changed
(`tests/memo.py`: an audit hook records what Python opens, runtime/eb.c's read-file what the native program reads,
through `EB_DEPS_FILE`; entries in `build/test-memo/`), so all.py runs only what a change can affect: after an edit to
native.eb, the native harness and the few prototype runs that read it. Its harnesses share the machine's slots and
start the slowest runs first. `--fresh` (any harness, or `TEST_FRESH=1`) reuses nothing: use it when what changed isn't
a file in the repository (cc, the machine). 15-wall-clock's erasure counts vary from run to run (they follow the
clock), and a reused run keeps the counts it had.

## Conventions

- The Python back end (`pygen`) is frozen: new features go into the semantics, `prelude.eb`/`lib/` and the C back end.
  It refuses what it can't compile (brackets, `run`, since 75 `staged-fn`), which then runs interpreted. It may inline
  a new primitive (as it does `+%` and `unchecked-add`, 36) so `--compile` timings stay comparable.
- Write as much as possible in eb rather than Python; it carries over to the self-hosted version.
- Image and fork byte counts in goldens (32, 33) include pickled module names, so renaming or moving a class changes
  them.
- A module defines each name once (47): an experiment can't redefine a name it defined or one a file it loads defined;
  a later `load` may redefine an earlier load's. Use a new name.
- Stage 0 is immutable but for builders (49): `transient`/`push!`/`freeze!`, written only in the arena they were made
  in (each top-level form, each `with-arena`). Build vectors and maps with them (`lib/build.eb`), not with repeated
  `vector-set`. Kernel sized integers (48) are storage: narrow with `as-t`/`wrap-t`.
- Commit only when asked. Work happens on `extend-to-general-purpose`.
