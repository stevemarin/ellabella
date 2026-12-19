# ellabella2

A staged Lisp (MetaML-style brackets `` ` `` and escapes `~`, files as brackets, splices). The implementation is the
native program: eb compiled to C by its own hosted tier, built from a C seed (`./eb` runs it). The Python prototype
retired on 2026-12-14 (its last commit is 71afd38); the end state is a self-hosted ellabella (docs/roadmap-usable.md,
Plan 5). How each part came to be, step by step ("Since 58 ..."), is docs/implementation-notes.md: grep it for the step
or file you are changing, don't read it whole.

## Layout

- `eb`: the command (builds the native program into `build/native/` when its sources change, then runs it).
- `prelude.eb`: the prelude, mostly splices (`def~`); `lib/`: the native program's libraries, in eb. `lib/native.eb`
  links them (primitives, `native-main`, the compiler); `lib/expand.eb` expansion and modules; `lib/eval.eb`/`core.eb`
  the evaluator; `lib/bracket.eb`/`place.eb`/`code.eb`/`later.eb` brackets and generation; `lib/hosted.eb` Core to C;
  `lib/cgen.eb` kernels to C; `lib/surface.eb` the `.ella` reader, `lib/surface-print.eb` its printer; `lib/types.eb`
  the type checker (90); `lib/std.ella` the standard library for programs.
- `builtins.eb`: effects, privileged names, the primitives' names (`prims`) and types (`types`). `base.eb`: the Python
  prelude, still read. `runtime/eb.c`: the C runtime. `bootstrap/eb-seed.c`: the seed.
- `experiments/NN-*.msp|.ella`: one per roadmap step, each with an acceptance test (`experiments/NN/` holds modules one
  only imports). `tests/golden/NN.out` (interpreted) and `NN--compile.out` (compiled, where different).
- Docs: README.md (results table), docs/roadmap-usable.md (plan, §6.1 the open steps), docs/roadmap-done.md (the
  finished steps' rows), docs/guide.md, docs/surface-syntax.md, docs/types.md.

## Rules that bite

- New prelude sections go at the end of prelude.eb, because goldens print prelude line numbers. An edit elsewhere in it
  must keep the line count.
- `%` primitives aren't added any more. A primitive a native library calls must be one the hosted tier has (hosted.eb's
  table, runtime/eb.c). A new primitive goes into builtins.eb's `prims`, and its type into `types` (or it is `any`).
- Native libraries run compiled: they may not call prelude functions or `case`. A link target's name must be unique
  among the unit's module-level functions; a name the prelude defines as a splice (`trait`, `instance`) can't be a
  library's function or variable; a parameter mustn't share a name with a module-level function it calls; a
  module-level value can't hold closures (make it a function). Test a string prefix with code.eb's `bytes-at?`, not
  `substring`.
- A check for a literal atom (`int?`, then `str?`) needs `float?` too; integers and floats never mix.
- A string inside a value prints in double quotes: printer.py's `show_str`, code.eb's `show-str!` and runtime/eb.c's
  `eb_show` must agree.
- A map's keys come out in the order they were added (94b), not by hash: runtime/eb.c's `eb_trie_build` sorts by
  `eb_trie_hash`, which must be exactly the trie's 50 bits.
- New runtime state goes in runtime/eb.c's `eb_shared` struct. A unit's text must depend on its functions alone.
- A unit that fails to build leaves its function interpreted silently: surface the error when one should compile.
- A change to native-main's parameters or to build-source is one the seed runs: refresh the seed first
  (`build/native/eb --seed`) and check eb0 writes the same seed back.
- A test that wants a type error at run time writes `unchecked(e)`. Variants' fields need types.
- A record type a `.ella` file declares has `==`, a hash, `<`, `show` and `+` only through instances (94c): an
  experiment that compares records or keys a map with them derives them (`@derive(eq, hash)`).
- An S-expression `match` of plain cases generates the `cond` it did (24 and 37 print it); `.ella` matches take 91's
  patterns path.
- When a step is done: its row moves from roadmap-usable.md §6.1 to the end of docs/roadmap-done.md's table, a README
  row, and a line in docs/implementation-notes.md if it changes how the implementation works.

## Commands

```bash
./eb [--interpret] file.msp                 # the native program runs it, compiling as it runs (71); --self: eb1 does (62)
./eb [--cache=DIR [--cache-trace]] [--erase-check] [--check-proofs] [--check-core] [--unchecked] file.msp
./eb build file.msp [dir/name]              # run it, then write its kernels as C (41, 64)
build/native/eb --build | --seed            # the native program builds itself (62b), or writes bootstrap/eb-seed.c
python3 tests/all.py [--self] [--no-verify] [NAME ...]  # every harness at once (self if asked), mypy, ruff; reuses unchanged runs
python3 tests/golden.py [--interpret | --compile] [-v] [NN ...]  # every experiment, both modes, vs tests/golden/; --update rewrites; --self: with eb1, and eb1 builds eb2 (S4)
python3 tests/erasure.py [NN ...]           # every run against its erasure (31-builders has 1 expected mismatch)
python3 tests/cache.py [--compile] [NN ...] # two runs with --cache: all hits, same output
python3 tests/reader.py [--update]          # lib/read.eb, compiled, reads the experiments as recorded (56)
python3 tests/verify.py [--fast]            # the C back end: CBMC, Frama-C WP, a fuzzer, vs recorded results (§F); tools optional; ~7 min, --fast skips WP on every experiment
uv run mypy                                 # strict, tests/
uv run ruff check tests
npx prettier --write '**/*.md'              # Markdown: prose wrapped at 119, tables aligned (.prettierrc.json)
npx markdownlint-cli2                       # Markdown lint (.markdownlint-cli2.jsonc)
```

Run `python3 tests/all.py`, Prettier and markdownlint before calling a change done, with `--self` after a change to
what builds the native program (native.eb's build, hosted.eb, runtime/eb.c). Every harness reuses a run while none of
the files it read has changed (`tests/memo.py`: runtime/eb.c's read-file records what the native program reads, `./eb`
the sources it was built from, an audit hook what a Python harness opens, all through `EB_DEPS_FILE`; entries in
`build/test-memo/`), so all.py runs only what a change can affect: after an edit to an experiment, its runs; after one
to the native program's sources, every run. Its harnesses share the machine's slots and start the slowest runs first.
`--fresh` (any harness, or `TEST_FRESH=1`) reuses nothing: use it when what changed isn't a file in the repository (cc,
the machine). 15-wall-clock's erasure counts vary from run to run (they follow the clock), and a reused run keeps the
counts it had.

## Conventions

- Everything but the test harnesses is eb (or runtime/eb.c's C): new features go into `prelude.eb`/`lib/`, the native
  program's libraries and the runtime.
- Image byte counts in goldens (32, 33) are the native program's image text, so a change to what an image holds changes
  them.
- A module defines each name once (47): an experiment can't redefine a name it defined or one a file it loads defined;
  a later `load` may redefine an earlier load's. Use a new name.
- Stage 0 is immutable but for builders (49): `transient`/`push!`/`freeze!`, written only in the arena they were made
  in (each top-level form, each `with-arena`). Build vectors and maps with them (`lib/build.eb`), not with repeated
  `vector-set`. Kernel sized integers (48) are storage: narrow with `as-t`/`wrap-t`.
- Commit only when asked. Work happens on `extend-to-general-purpose`.
