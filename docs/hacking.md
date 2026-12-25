# Working on ellabella2

The details CLAUDE.md points to: the layout file by file, the rules that bite in particular areas, and every command.

## Layout

- `eb`: the command (builds the native program into `build/native/` when its sources change, then runs it).
- `prelude.eb`: the prelude, mostly splices (`def~`); `lib/`: the native program's libraries, in eb. `lib/native.eb`
  links them (primitives, `native-main`, the compiler); `lib/expand.eb` expansion and modules; `lib/eval.eb`/`core.eb`
  the evaluator, `lib/lift.eb` its hot local functions made module-level ones for the tiers (143); `lib/vars.eb` a
  function's `var`s written away before it is checked or run (153); `lib/bracket.eb`/`place.eb`/`code.eb`/`later.eb`
  brackets and generation; `lib/hosted.eb` Core to C; `lib/cgen.eb` kernels to C; `lib/bigint.eb` integers past i64
  (99); `lib/surface.eb` the `.ella` reader, `lib/surface-print.eb` its printer; `lib/errors.eb` how an error in a
  `.ella` file is reported (104); `lib/formatter.eb` the formatter (106, `./eb fmt`); `lib/lsp.eb` what
  `./eb check --json` prints (107); `lib/doc.eb` doc comments (108, `./eb doc`); the REPL is native.eb's `repl-command`
  and expand.eb's `repl-*` (109, `./eb repl`); `lib/types.eb` the type checker (90; 118a's inference; 118b's literal
  types, erasure types and the kernel checker); `lib/std.ella` the standard library for programs, its reference
  `docs/std.md` written from its `##` comments; `lib/unicode.ella` graphemes and normalization (100), its tables
  `lib/unicode-tables.ella`, which `lib/unicode-gen.ella` writes from the UCD.
- `builtins.eb`: effects, privileged names, the primitives' names (`prims`) and types (`types`). `base.eb`: the Python
  prelude, still read. `runtime/eb.c`: the C runtime. `bootstrap/eb-seed.c`: the seed. `runtime/stencils.c`: the
  copy-and-patch tier's stencils (122), whose bytes `runtime/stencils-gen.c` writes into runtime/eb.c.
  `runtime/contracts/`: the ACSL contracts ellabella keeps for system headers' functions (131), `<ctype.h>`'s.
- `lib/tune.eb`: a kernel's variant chosen by timing (134). `lib/vec.eb`: vectors of lanes in kernels (136);
  `lib/intrinsics.eb`: instructions with a meaning in eb (137). `lib/parallel.eb`: loops over threads in kernels (138;
  cgen.eb's last section, `eb_kh_par` in runtime/eb.c).
- `lib/array.eb`: arrays (139), its splices over `lib/ndarray.ella`'s functions; their loops are runtime/eb.c's
  "arrays" (`eb_array_fuse`, `eb_array_reduce`), the operators' forms the prelude's last section, and constants' shapes
  lib/check.eb's `chk-dotted`. `lib/array-kernel.eb`: arrays in kernels, whose data a kernel's glue takes as it is
  (cgen.eb's `kslice-bytes`). `lib/npy.ella`: `.npy` files. `experiments/139/expected.py` and `npy.py` write NumPy's
  answers and files (`uv run`), which the tests only read.
- `tools/release.sh` writes a release archive and `tools/install.sh`, which is in it, installs one (142); `VERSION` is
  its version. tests/install.py installs one in a sandbox.
- `lib/tasks.ella`: tasks and channels (140), over runtime/eb.c's "tasks".
- `lib/packages.ella`: `./eb lock`, `fetch` (141), `vendor`, `outdated`, `update` and `add` (141b), a program; the
  imports are lib/expand.eb's `import-path`.
- `lib/json.eb`, `lib/compress.eb`: JSON, zlib and zstd for programs, each a reference in eb and glue to the C library
  (132). `lib/clib.eb`: what such glue shares, and `lib/sqlite-c.eb`, `lib/pcre.eb`, `lib/utf8proc.eb`, `lib/crypto.eb`
  and `lib/hash.eb` on it (132a). `lib/sqlite.ella`: SQLite for programs, its queries checked while building by
  `lib/sql.eb`, a parser of SQL in eb (a build has no C). `vendor/yyjson/`: yyjson 0.13.0 as released (yyjson.c,
  yyjson.h, LICENSE), and `eb_yyjson.h`, ellabella's own.
- `experiments/NN-*.msp|.ella`: one per roadmap step, each with an acceptance test (`experiments/NN/` holds modules one
  only imports). `tests/golden/NN.out` (interpreted) and `NN--compile.out` (compiled, where different).
- `tools/tree-sitter-ella/`: the tree-sitter grammar of `.ella` files (105), for editors: `grammar.js`, the external
  scanner `src/scanner.c`, the generated `src/parser.c` (committed, so the tests need only cc), `queries/` (highlights,
  folds, indents) and `test/corpus/`. `tools/vscode-ella/`: the VS Code extension that uses it (`extension.js`), and
  the language server it starts (`server.js`, 107), which runs `./eb check --json` and `./eb fmt`, and the debug
  adapter (`debug-adapter.js`, 115), which runs `./eb debug --json`.
- Docs: README.md (results table), docs/roadmap-usable.md (plan, §6.1 the open steps), docs/roadmap-done.md (the
  finished steps' rows), docs/reference.md (the language, its examples run by tests/reference.py), docs/stability.md
  (what a program may rely on, and how a part of it goes: 103), docs/guide.md, docs/surface-syntax.md, docs/types.md,
  docs/staged-types.md (a proposal beyond 118), docs/c-bodies.md (133), docs/std.md (std.ella's reference, generated:
  edit std.ella's `##` comments, then `./eb doc lib/std.ella docs/std.md`; 108's golden checks it and runs their
  examples).

## Native libraries

- A link target's name must be unique among the unit's module-level functions.
- A name the prelude defines as a splice (`trait`, `instance`) can't be a library's function or variable.
- A parameter mustn't share a name with a module-level function it calls.
- A module-level value can't hold closures (make it a function).
- Test a string prefix with code.eb's `bytes-at?`, not `substring`.

## The runtime and generated code

- New runtime state goes in runtime/eb.c's `eb_shared` struct. A unit's text must depend on its functions alone, and on
  what its `x[i]` sites were given (120's profiles, keyed by position): never on time or on values that vary from run
  to run. A new state slot goes at the end of expand.eb's `ex-init!` (62 and 63 are 120's, 64 123's).
- A unit that fails to build leaves its function interpreted silently: surface the error when one should compile.
- A change to runtime/stencils.c is `make stencils` (clang, x86-64 Linux), which rewrites the bytes between
  runtime/eb.c's `stencils:` markers: never edit them by hand. A stencil's holes are absolute 64-bit relocations only.
  A function patched code calls goes in eb.c's `eb_jit_fns`.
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

- The surface syntax has two parsers: surface.eb, which is the language, and tools/tree-sitter-ella, for editors. A
  change to what surface.eb reads changes grammar.js (or the scanner) too: tests/grammar.py says where they disagree.
  lib/formatter.eb's lexer keeps surface.eb's state (brackets, blocks, blocks in brackets) to place each line: a change
  to where surface.eb's blocks start or end changes it too, and tests/format.py (or the formatter's own check that a
  formatted file reads to the same forms) says so.
- The language server (tools/vscode-ella/server.js) reads lib/lsp.eb's JSON and knows the binding forms (`def`, `fn`,
  `=>`, `for`, `while`, a match's clauses) in its `bindingsAt`: a change to either, or a new form that binds names,
  changes it too, and tests/lsp.py says so.

- A check for a literal atom (`int?`, then `str?`) needs `float?` too; integers and floats never mix.
- Variants' fields need types.
- The type check (118a) reports only what can never succeed: a program that runs must check with no error
  (tests/typecheck.py), and a test that wants a type error at run time writes `unchecked(e)`. `|` is read anywhere as
  `(%bar ...)`, a type only where a type is; a change to what it infers changes tests/golden/typecheck.out.
- Inside `[ ]` after a name, `l: e` reads as `(%label l e)` (94d), since a call `l(e)` reads as `(l e)`: `stmt`
  unlabels a def's, a splice's, a trait's and an instance's head, and `resolve` makes the rest instances given to a
  call.
- In a typed def with bounds, `-x` reads as `(negate x)` (94e), so `-` there is subtraction only; elsewhere it is still
  `(- x)`. A map type is `(map k v)` or `(map k v h)`: code reading one takes `cadr`/`caddr`, not its length.
- An S-expression `match` of plain cases generates the `cond` it did (24 and 37 print it); `.ella` matches take 91's
  patterns path.
- A module defines each name once (47): an experiment can't redefine a name it defined or one a file it loads defined;
  a later `load` may redefine an earlier load's.
- Stage 0 is immutable but for a function's own `var`s, which lib/vars.eb writes away (153), and builders (49):
  `transient`/`push!`/`freeze!`, written only in the arena they were made in (each top-level form, each `with-arena`).
  Build vectors and maps with them (`lib/build.eb`), not with repeated `vector-set`. Kernel sized integers (48) are
  storage: narrow with `as-t`/`wrap-t`.

## Commands

The Makefile names the common ones (`make help` lists them: `make run FILE=...`, `test`, `docs`, `lsp-install`, `seed`,
...); all of them:

```bash
./eb [--interpret] file.msp                 # the native program runs it, compiling as it runs (71); --self: eb1 does (62)
./eb [--cache=DIR [--cache-trace]] [--erase-check] [--check-proofs] [--check-core] [--unchecked] file.msp   # --cache-trace: each def's fate, a store's why (117)
./eb -v file.ella                           # an error with every position it names, the prelude's too (104)
./eb lock [dir]; ./eb fetch [dir]           # the packages dir/eb.json names found and written in eb.lock; those of eb.lock fetched (141)
./eb vendor [dir]; ./eb outdated|update [dir [name ...]]; ./eb add dir name address [subdir]   # kept in dir/eb-packages/; newer commits told, or written in eb.json; one put there (141b)
tools/release.sh [dir]                      # build/release/eb-VERSION-linux-x86_64.tar.gz and its .sha256 (142); sh install.sh [--prefix=DIR] [archive | --uninstall]
./eb --erased file.ella                       # the program run with its staging erased (113): brackets and run the identity, f[k] f called with k
./eb --eager file.ella                      # every function patched, local ones lifted, at its first call (143): the tiers tested on short programs
./eb --memory=4G file.ella                  # the most a program may hold (146); half of the machine's memory without it
./eb --no-hints file.ella                   # the program run with its hints ignored (123): @compile, @cold, @noinline, @inline, @pure, @static, @dynamic
./eb --record=LOG | --replay=LOG [--stop-at=N] file.ella  # its effects logged, or given back from the log (114); stopped at evaluator step N
./eb debug [--json] [--break=file:line ...] [--replay=LOG] file.ella  # run under the debugger (115): commands on stdin (help), back replays
./eb --profile file.ella                    # run interpreted, then each def's steps and allocations, the most first (116); .eb-cache/profile/FILE.json for the language server; the f[k] keys known while building (124b); x[i] sites' kinds (120d) and, from them, type hints for parameters inferred any (120f)
./eb --check-inferred file.ella             # each call of an unannotated def checks the result inferred for it (118c)
./eb --test [--cache=DIR] [--cache-trace] file.ella  # its tests run (110); a passing one is kept in DIR (else .eb-cache), rerun when its code, what it reaches or a file it read changes
./eb build file.msp [dir/name]              # run it, then write its kernels as C (41, 64)
./eb fmt [--check] file.ella ...            # format in place (106); --check: name those it would change, status 1
./eb fmt --division file.ella ...           # a / of integers written before 147 made //, those it can't tell named
./eb fmt --upgrade file.ella ...            # names a library gave up written as they are now (103, docs/stability.md)
./eb check [--json] [--stdin] file.ella     # build it, not run it (107): its errors; --json: them and its names; --stdin: the editor's text
./eb doc [--check | --test] file.ella [page.md]  # its page from its ## comments (108); --check: page.md current, every export documented; --test: its examples
./eb repl [session.img]                     # a REPL (109): stdin's inputs in one session; :save writes session.img, which a start restores
./eb help [name]                            # the commands, or the script's comment about one (161)
build/native/eb --build | --seed            # the native program builds itself (62b), or writes bootstrap/eb-seed.c
make stencils                               # runtime/stencils.c compiled by clang, its bytes into runtime/eb.c (122)
python3 tests/all.py [--self] [--no-verify] [NAME ...]  # every harness at once (self if asked), mypy, ruff; reuses unchanged runs
python3 tests/golden.py [--interpret | --compile] [-v] [NN ...]  # every experiment, both modes, vs tests/golden/; --update rewrites; --self: with eb1, and eb1 builds eb2 (S4)
python3 tests/golden.py --check-inferred    # every experiment interpreted with --check-inferred (118c): its golden, step counts aside
python3 tests/erasure.py [NN ...]           # every run against its erasure, and what it generated typed (31-builders has 1 expected mismatch)
python3 tests/cache.py [--compile] [NN ...] # two runs with --cache: all hits, same output
python3 tests/reader.py [--update]          # lib/read.eb, compiled, reads the experiments as recorded (56)
python3 tests/reference.py [--update]       # docs/reference.md's examples print what it says; it covers the experiments' constructs (102)
python3 tests/tiers.py [--seed=S] [-n N] [--fault]  # 10,000 random programs interpreted, compiled, compiled with --eager and in Python, one that differs shrunk; a fault put into the compiled % is found (154)
python3 tests/grammar.py [-v] [FILE ...]    # tree-sitter-ella on every .ella file: no ERROR where surface.eb reads it, the same statements, blocks and operators (105)
python3 tests/format.py [-v] [FILE ...]     # ./eb fmt on a copy of every .ella file: the same forms and comments, no ERROR, idempotent (106)
python3 tests/lsp.py [-v]                   # the language server driven over LSP on the AoC files (107); needs the extension's npm install and build
python3 tests/dap.py [-v]                   # the debug adapter driven over DAP on an AoC file (115): a breakpoint, locals, step back; needs node
python3 tests/typecheck.py [--update] [NAME ...]  # the type check on every program (118a): defs inferred, errors (none), literal sites, vs tests/golden/typecheck.out
(cd tools/tree-sitter-ella && npm install && cd node_modules/tree-sitter-cli && node install.js)  # the tree-sitter CLI, once: npm skips its install script
(cd tools/tree-sitter-ella && npx tree-sitter generate && npx tree-sitter test)  # after a change to grammar.js: src/parser.c again, then test/corpus/
(cd tools/vscode-ella && npm install && npm run build && npm test)  # the extension: the parser as wasm, the queries, its providers on every .ella file (tests/lsp.py: its server)
(cd tools/vscode-ella && npm run package && code --install-extension ella-0.1.0.vsix)  # into VS Code
python3 tests/bench.py [--runs N] [--interpret] [--write] [NAME ...]  # the benchmark suite (121): tests/bench/ as eb, OCaml, Python and C, whole processes timed
python3 tests/bta.py [--profile] [--write] [FILE ...]                  # what could run while building (124): static statements, `$` and `f[k]` by hand, steps saved; tests/bench/bta.md
python3 tests/golden.py 125                           # memory measured (125): hosted units' meters; tests/bench/memory.md has the survey
cc -O2 tests/bench/growth.c -o /tmp/growth && /tmp/growth  # growing a vector four ways (128); tests/bench/memory.md has the numbers
python3 tests/bench/reuse.py [-v] && ./eb tests/bench/reuse-qsort.msp  # reuse where generated code holds the last reference (125b): tests/bench/reuse.md
EB_GROWABLES=1 ./eb FILE                    # at exit: how many vector builders grew past 8192 elements, the most at once (127)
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
slots and start the slowest runs first. The goldens that say how long something took are in tests/memo.py's `TIMED`
(162): they run after every other job, four at a time, or alone where the experiment uses every processor, so a new
experiment that times something goes there. The longest erasure checks run in parts, each comparing every Nth call
(tests/erasure.py's `PARTS`, `./eb --erase-check --erase-part=K/N`). `--fresh` (any harness, or `TEST_FRESH=1`) reuses
nothing: use it when what changed isn't a file in the repository (cc, the machine). 15-wall-clock's erasure counts vary
from run to run (they follow the clock), and a reused run keeps the counts it had.
