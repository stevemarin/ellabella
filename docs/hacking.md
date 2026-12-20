# Working on ellabella2

The details CLAUDE.md points to: the layout file by file, the rules that bite in particular areas, and every command.

## Layout

- `eb`: the command (builds the native program into `build/native/` when its sources change, then runs it).
- `prelude.eb`: the prelude, mostly splices (`def~`); `lib/`: the native program's libraries, in eb. `lib/native.eb`
  links them (primitives, `native-main`, the compiler); `lib/expand.eb` expansion and modules; `lib/eval.eb`/`core.eb`
  the evaluator; `lib/bracket.eb`/`place.eb`/`code.eb`/`later.eb` brackets and generation; `lib/hosted.eb` Core to C;
  `lib/cgen.eb` kernels to C; `lib/bigint.eb` integers past i64 (99); `lib/surface.eb` the `.ella` reader,
  `lib/surface-print.eb` its printer; `lib/errors.eb` how an error in a `.ella` file is reported (104); `lib/types.eb`
  the type checker (90); `lib/std.ella` the standard library for programs; `lib/unicode.ella` graphemes and
  normalization (100), its tables `lib/unicode-tables.ella`, which `lib/unicode-gen.ella` writes from the UCD.
- `builtins.eb`: effects, privileged names, the primitives' names (`prims`) and types (`types`). `base.eb`: the Python
  prelude, still read. `runtime/eb.c`: the C runtime. `bootstrap/eb-seed.c`: the seed.
- `experiments/NN-*.msp|.ella`: one per roadmap step, each with an acceptance test (`experiments/NN/` holds modules one
  only imports). `tests/golden/NN.out` (interpreted) and `NN--compile.out` (compiled, where different).
- Docs: README.md (results table), docs/roadmap-usable.md (plan, §6.1 the open steps), docs/roadmap-done.md (the
  finished steps' rows), docs/reference.md (the language, its examples run by tests/reference.py), docs/guide.md,
  docs/surface-syntax.md, docs/types.md.

## Native libraries

- A link target's name must be unique among the unit's module-level functions.
- A name the prelude defines as a splice (`trait`, `instance`) can't be a library's function or variable.
- A parameter mustn't share a name with a module-level function it calls.
- A module-level value can't hold closures (make it a function).
- Test a string prefix with code.eb's `bytes-at?`, not `substring`.

## The runtime and generated code

- New runtime state goes in runtime/eb.c's `eb_shared` struct. A unit's text must depend on its functions alone.
- A unit that fails to build leaves its function interpreted silently: surface the error when one should compile.
- A map's keys come out in the order they were added (94b), not by hash: runtime/eb.c's `eb_trie_build` sorts by
  `eb_trie_hash`, which must be exactly the trie's 50 bits.
- An integer may be a bignum (99): `eb_isint` is true of one, and `eb_ival` traps on it, so C that treats an integer as
  a value (compares, hashes, prints, saves it) tests `eb_isbig` first.
- A string inside a value prints in double quotes: code.eb's `show-str!` and runtime/eb.c's `eb_show` must agree.
- A map keyed by an instance (94d) has a second field: read it with `EB_MAP_INST` (shown fields, as tracing adds one),
  and run any operation on its keys under `EB_KEYS_OF`, so the trie's hash and eq are the instance's.
- Image byte counts in goldens (32, 33) are the native program's image text, so a change to what an image holds changes
  them.

## The language

- A check for a literal atom (`int?`, then `str?`) needs `float?` too; integers and floats never mix.
- Variants' fields need types.
- Inside `[ ]` after a name, `l: e` reads as `(%label l e)` (94d), since a call `l(e)` reads as `(l e)`: `stmt`
  unlabels a def's, a splice's, a trait's and an instance's head, and `resolve` makes the rest instances given to a
  call.
- In a typed def with bounds, `-x` reads as `(negate x)` (94e), so `-` there is subtraction only; elsewhere it is still
  `(- x)`. A map type is `(map k v)` or `(map k v h)`: code reading one takes `cadr`/`caddr`, not its length.
- An S-expression `match` of plain cases generates the `cond` it did (24 and 37 print it); `.ella` matches take 91's
  patterns path.
- A module defines each name once (47): an experiment can't redefine a name it defined or one a file it loads defined;
  a later `load` may redefine an earlier load's.
- Stage 0 is immutable but for builders (49): `transient`/`push!`/`freeze!`, written only in the arena they were made
  in (each top-level form, each `with-arena`). Build vectors and maps with them (`lib/build.eb`), not with repeated
  `vector-set`. Kernel sized integers (48) are storage: narrow with `as-t`/`wrap-t`.

## Commands

```bash
./eb [--interpret] file.msp                 # the native program runs it, compiling as it runs (71); --self: eb1 does (62)
./eb [--cache=DIR [--cache-trace]] [--erase-check] [--check-proofs] [--check-core] [--unchecked] file.msp
./eb -v file.ella                           # an error with every position it names, the prelude's too (104)
./eb build file.msp [dir/name]              # run it, then write its kernels as C (41, 64)
build/native/eb --build | --seed            # the native program builds itself (62b), or writes bootstrap/eb-seed.c
python3 tests/all.py [--self] [--no-verify] [NAME ...]  # every harness at once (self if asked), mypy, ruff; reuses unchanged runs
python3 tests/golden.py [--interpret | --compile] [-v] [NN ...]  # every experiment, both modes, vs tests/golden/; --update rewrites; --self: with eb1, and eb1 builds eb2 (S4)
python3 tests/erasure.py [NN ...]           # every run against its erasure (31-builders has 1 expected mismatch)
python3 tests/cache.py [--compile] [NN ...] # two runs with --cache: all hits, same output
python3 tests/reader.py [--update]          # lib/read.eb, compiled, reads the experiments as recorded (56)
python3 tests/reference.py [--update]       # docs/reference.md's examples print what it says; it covers the experiments' constructs (102)
python3 tests/verify.py [--fast]            # the C back end: CBMC, Frama-C WP, a fuzzer, vs recorded results (§F); tools optional; ~7 min, --fast skips WP on every experiment
uv run mypy                                 # strict, tests/
uv run ruff check tests
npx prettier --write '**/*.md'              # Markdown: prose wrapped at 119, tables aligned (.prettierrc.json)
npx markdownlint-cli2                       # Markdown lint (.markdownlint-cli2.jsonc)
```

## How test runs are reused

Every harness reuses a run while none of the files it read has changed (`tests/memo.py`: runtime/eb.c's read-file
records what the native program reads, `./eb` the sources it was built from, an audit hook what a Python harness opens,
all through `EB_DEPS_FILE`; entries in `build/test-memo/`), so all.py runs only what a change can affect: after an edit
to an experiment, its runs; after one to the native program's sources, every run. Its harnesses share the machine's
slots and start the slowest runs first. `--fresh` (any harness, or `TEST_FRESH=1`) reuses nothing: use it when what
changed isn't a file in the repository (cc, the machine). 15-wall-clock's erasure counts vary from run to run (they
follow the clock), and a reused run keeps the counts it had.
