# ellabella2

A staged Lisp (MetaML-style brackets `` ` `` and escapes `~`, files as brackets, splices). The implementation is the
native program: eb compiled to C by its own hosted tier, built from a C seed (`./eb` runs it). Everything but the test
harnesses is eb or runtime/eb.c's C.

Read before working in an area:

- docs/hacking.md: the layout file by file; rules for native libraries, the runtime and the seed; every command.
- docs/implementation-notes.md: how each step came to be ("Since 58 ..."). Grep it for the step or file; don't read it
  whole.
- docs/roadmap-usable.md §6.1: the open steps.

## Rules

- Commit only when asked. Work happens on `main`.
- New prelude sections go at the end of prelude.eb (goldens print its line numbers). An edit elsewhere keeps the line
  count.
- A module defines each name once (47): use a new name.
- No new `%` primitives. A new primitive goes into builtins.eb's `prims` (its type into `types`) and must be one the
  hosted tier has (hosted.eb's table, runtime/eb.c).
- Native libraries (`lib/`) run compiled: no prelude functions, no `case`. Their other rules are in docs/hacking.md.
- A change to native-main's parameters or to build-source is one the seed runs: refresh the seed first
  (`build/native/eb --seed`) and check eb0 writes the same seed back.
- A `.ella` record has `==`, a hash, `<`, `show` and `+` only through instances (94c): derive them
  (`@derive(eq, hash)`).
- A test that wants a type error at run time writes `unchecked(e)`.
- When a step is done: its row moves from roadmap-usable.md §6.1 to the end of roadmap-done.md's table, it gets a
  README row, and it gets a line in implementation-notes.md if it changes how the implementation works.

## Checks

```bash
python3 tests/all.py [--self] [NAME ...]   # every harness; reuses unchanged runs; --fresh reuses nothing
python3 tests/golden.py [NN ...] [--update]
npx prettier --write '**/*.md' && npx markdownlint-cli2
```

Run all.py, Prettier and markdownlint before calling a change done. Add `--self` after a change to what builds the
native program (native.eb's build, hosted.eb, runtime/eb.c).
