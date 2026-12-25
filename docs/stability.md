# What a program may rely on

ellabella2 has a version, in [VERSION](../VERSION), and this page says what a new one may change. It is step 103 of
[roadmap-usable.md](roadmap-usable.md).

## What is stable

A program that uses only these runs the same with the next version, or is told what to change before it stops working:

- The syntax of `.ella` files and of S-expressions, as [reference.md](reference.md) gives it, and what each form in it
  means.
- The names the prelude defines and the primitives that [reference.md](reference.md) lists, with their arguments and
  results.
- The names the libraries it lists export, with what their doc comments say; [std.md](std.md) is std.ella's.
- `./eb` with a file, `--test`, `fmt`, `check`, `doc`, `repl`, `help`, and the package commands, with the options
  [hacking.md](hacking.md) lists for them, and the files `eb.json` and `eb.lock`.
- Which programs the type checker refuses: a new version may refuse one that would fail when it runs, and says why.

## What isn't

- Anything a library doesn't export, a name with `%`, and what `import "@std/..."` finds that the reference doesn't
  list.
- The words of a message, where a warning is printed, and the order in which two mistakes are told.
- The C that is generated, the native program's own files (`lib/native.eb`, `runtime/eb.c`), the seed, and every cache:
  a new version makes them again.
- What `source_code`, `canonical_source` and `steps` give, and how a closure or a piece of code prints.
- How fast a program is, and which of its functions are compiled.
- Platforms other than x86-64 Linux.

A mistake in the implementation is corrected at once, though a program may have come to rely on it. A change that makes
a program mean something else without a word is not made: if the old meaning can't be kept, the old form is an error
first.

## How a stable part goes

1. **Warned.** The new form is there, and the old one works as it did, with a warning that names both, the version that
   ends it, and the command below. This lasts one minor version at least: what 0.2.0 warns of goes in 0.3.0 at the
   earliest.
2. **Rewritten.** `./eb fmt --upgrade file.ella` writes the new form in the file, and changes nothing else in it.
3. **Removed.** The old form is an error that says what the new one is. The command still rewrites it, so a program
   that missed the versions between is no worse off.

A step that changes a stable part does all of this, and its experiment shows it.

A library does it for a name with a line at its end:

```python
renamed "0.3.0" string->float parse_float
```

`string->float` means `parse_float` until the library's version, in the file `VERSION` beside it or in the directory
above, is 0.3.0. The line stays afterwards, for the error and the rewrite. It works for any library, not only the
standard ones. A form of the syntax has no such line: its step teaches the reader both forms, and the formatter the
rewrite, as `./eb fmt --division` did when `/` changed (147).

## Versions

A version is `major.minor.patch`. Before 1.0, a minor version may remove what the one before it warned of; a patch
removes nothing. From 1.0 on, only a major version removes anything.

| version | what changed                                                                                                     |
| ------- | ---------------------------------------------------------------------------------------------------------------- |
| 0.2.0   | std.ella's `string->float` is `parse_float` and its `string->int` is `parse_int`, as primitives have those names |

## 1.0

It is 1.0 when:

- [reference.md](reference.md) says what every form means, and its examples are run as tests (done, 102).
- The type checker knows ordinary code (done, 118a to 118c), and the editor has a language server (done, 107).
- Someone other than its author has written a program of some size in it, and what they stumbled on is settled.
- Two versions in a row have removed nothing that the one before them didn't warn of.
- There is a release to download, with a license.
