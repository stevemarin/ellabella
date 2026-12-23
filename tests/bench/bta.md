# What could run while building (124)

`python3 tests/bta.py [--profile] [--write] [FILE ...]` scans each file's top-level statements for ones whose inputs
are all known while the file is built (literals, values found so, pure defs, std's and builtins.eb's functions,
`read_file` of the package's files) and that name no effect. It counts beside them what was staged by hand: a `$` in a
top-level statement (it runs while building, 97), `import static`, and the key `k` of each `f[k]` call. `--profile`
runs each file with `./eb --profile` (116) and adds the steps of the defs that only static statements call: what
running them while building would have saved. Between the markers is what `--write` wrote last; below them, what 124
found.

<!-- bta.py: start -->

| file                                         | statements | static | `$` by hand | found | `f[k]` keys | static | steps saved |
| -------------------------------------------- | ---------: | -----: | ----------: | ----: | ----------: | -----: | ----------: |
| experiments/100-strings.ella                 |         51 |     31 |             |       |             |        |      485073 |
| experiments/101-effects.ella                 |         23 |     12 |             |       |             |        |         104 |
| experiments/104-errors.ella                  |          4 |      1 |             |       |             |        |             |
| experiments/106-formatter.ella               |         22 |      2 |             |       |             |        |             |
| experiments/107-language-server.ella         |         31 |     16 |             |       |             |        |         160 |
| experiments/108-documentation.ella           |         21 |      8 |             |       |             |        |             |
| experiments/109-repl.ella                    |         11 |      4 |             |       |             |        |             |
| experiments/110-tests.ella                   |         29 |      9 |             |       |             |        |             |
| experiments/111-fake-effects.ella            |         20 |      6 |             |       |             |        |             |
| experiments/112-random-and-properties.ella   |         31 |     14 |             |       |             |        |        1740 |
| experiments/113-erased.ella                  |         14 |      3 |             |       |             |        |             |
| experiments/114-record-replay.ella           |         25 |      5 |             |       |             |        |             |
| experiments/115-debugger.ella                |          9 |      2 |             |       |             |        |             |
| experiments/116-profile.ella                 |          8 |      2 |             |       |             |        |             |
| experiments/117-why-regenerated.ella         |         14 |      3 |             |       |             |        |             |
| experiments/118a-inferred-types.ella         |         32 |      9 |             |       |             |        |             |
| experiments/118b-kernels-and-generators.ella |         27 |      9 |             |       |             |        |             |
| experiments/118c-runtime-types.ella          |         38 |     12 |             |       |             |        |             |
| experiments/119-indexing.ella                |         25 |     15 |             |       |             |        |             |
| experiments/120-profile-guided-tiering.ella  |         17 |      4 |             |       |             |        |             |
| experiments/120d-profiles-shown.ella         |          7 |      3 |             |       |             |        |             |
| experiments/120e-deoptimization.ella         |         18 |     10 |             |       |             |        |             |
| experiments/120f-profile-hints.ella          |          5 |      3 |             |       |             |        |             |
| experiments/121c-unboxed-floats.ella         |         27 |     19 |             |       |             |        |             |
| experiments/121d-compiled-builders.ella      |         18 |     15 |             |       |             |        |      663368 |
| experiments/121f-callees-compiled.ella       |         14 |      9 |             |       |             |        |     2400250 |
| experiments/121g-many-parameters.ella        |         20 |     12 |             |       |             |        |             |
| experiments/121h-arity-located.ella          |         10 |      6 |             |       |             |        |             |
| experiments/122-patching.ella                |         41 |     24 |             |       |           9 |      9 |       19005 |
| experiments/122b-more-patching.ella          |         30 |     12 |             |       |           4 |      4 |         245 |
| experiments/123-hints.ella                   |         21 |     12 |             |       |             |        |       43010 |
| experiments/123b-inline.ella                 |         19 |      8 |             |       |             |        |          60 |
| experiments/123c-static-dynamic.ella         |          2 |        |             |       |           3 |        |             |
| experiments/123f-hints-combine.ella          |         18 |      6 |             |       |             |        |         177 |
| experiments/124a-profile-suggests.ella       |          1 |        |             |       |             |        |             |
| experiments/124b-binding-times.ella          |          2 |      1 |             |       |             |        |             |
| experiments/124c-profile-prints.ella         |          4 |      2 |             |       |             |        |             |
| experiments/44-surface-syntax.ella           |         42 |     21 |             |       |          17 |      7 |          41 |
| experiments/45-surface-splices.ella          |         45 |     20 |             |       |             |        |          27 |
| experiments/46-surface-printer.ella          |         42 |     17 |             |       |          14 |      5 |        3157 |
| experiments/47-surface-fixes.ella            |         30 |     16 |             |       |           5 |      3 |         207 |
| experiments/47b-surface-proofs.ella          |         45 |     13 |             |       |             |        |             |
| experiments/49-transients.ella               |         24 |     11 |             |       |             |        |         126 |
| experiments/74-standard-library.ella         |         80 |     18 |             |       |             |        |             |
| experiments/75-local-staged-functions.ella   |         12 |      8 |             |       |           1 |      1 |          50 |
| experiments/84-patterns.ella                 |         51 |     30 |             |       |             |        |          18 |
| experiments/85-pipelines.ella                |         54 |     39 |             |       |             |        |         179 |
| experiments/86-ranges.ella                   |         26 |     21 |             |       |             |        |          99 |
| experiments/87-for.ella                      |         30 |     12 |             |       |             |        |             |
| experiments/88-accumulating-loops.ella       |         47 |     18 |             |       |             |        |         118 |
| experiments/89-everyday-library.ella         |        124 |     32 |             |       |             |        |          14 |
| experiments/90-types.ella                    |         30 |     11 |             |       |           3 |      3 |          46 |
| experiments/90b-conditions-are-bools.ella    |         14 |      8 |             |       |             |        |         105 |
| experiments/91-match-patterns.ella           |         26 |     12 |             |       |             |        |         118 |
| experiments/92-options.ella                  |         45 |     24 |             |       |             |        |         224 |
| experiments/93-known-maps.ella               |         35 |     23 |             |       |          10 |     10 |             |
| experiments/94-records.ella                  |         52 |     13 |             |       |           2 |      2 |          70 |
| experiments/94b-map-keys.ella                |         41 |     35 |             |       |             |        |    38000128 |
| experiments/94c-traits.ella                  |         67 |     16 |             |       |             |        |          52 |
| experiments/94d-instances.ella               |         52 |     12 |             |       |           3 |        |             |
| experiments/94e-resolved.ella                |         45 |     15 |             |       |           3 |        |          80 |
| experiments/95-stage-imports.ella            |         23 |     19 |           4 |     4 |             |        |             |
| experiments/96-checked-formats.ella          |         41 |     31 |             |       |             |        |       22144 |
| experiments/97-parsed-input.ella             |          4 |      4 |           1 |     1 |             |        |       19000 |
| experiments/98-memo.ella                     |         28 |     15 |             |       |             |        |         423 |
| experiments/99-bignums.ella                  |         37 |     26 |             |       |             |        |        7830 |
| examples/01-basics.ella                      |         13 |     13 |             |       |             |        |         817 |
| examples/02-data.ella                        |         12 |      2 |             |       |             |        |         689 |
| examples/03-staging.ella                     |         12 |     10 |             |       |           6 |      6 |         412 |
| examples/04-interpreter-to-compiler.ella     |          6 |      5 |             |       |           6 |      6 |        2725 |
| examples/05-splices.ella                     |          8 |      2 |             |       |             |        |          29 |
| examples/06-reading-files.ella               |         14 |      7 |           1 |     1 |           3 |      2 |           5 |
| examples/07-proofs.ella                      |         44 |     11 |             |       |             |        |             |
| examples/aoc/2026/day01.ella                 |          4 |      4 |             |       |             |        |       28482 |
| examples/aoc/2026/day02.ella                 |         11 |     11 |           2 |     2 |           4 |      4 |       93168 |
| examples/aoc/2026/day03.ella                 |         15 |     15 |             |       |             |        |             |
| all 76                                       |       2040 |    929 |           8 |     8 |          93 |     62 |    41793775 |

<!-- bta.py: end -->

## What it found

Precision against what was staged by hand: every `$` written by hand in a top-level statement is found (8 of 8: 95's
four, 97's, 06's, day02's two), and 58 of the 86 `f[k]` keys are known from the staged function's parameters. The 28
missed name a local variable (44's `vars` and `k`, 06's `table`), an instance argument (94d's `ord: by_length`) or a
value the scan can't follow; a scan of text sees no binding sites, so an analysis over Core would find more of them.

Of 1841 statements, 820 could run while building, and almost none would pay. With `--profile`, those whose defs only
static statements reach spent 38,684,460 steps, and 38,000,128 of them are one statement: 94b's
`big = filled(1000000)`, a million-entry map, which running early would turn into a million-entry literal in the code.
The other 59 files' statements spent 684,332 steps, under 0.1 s at the interpreter's rate (`tier-cost`'s 5,000,000
steps take about half a second). Five files' spent more than 10,000. Three are work on a package file: 100's filter
over the Unicode test files (485,073), and the AoC days' answers computed from their inputs (day02's 93,168, day01's
28,482). 97's (19,000) is the same, on an input it already staged by hand with `$lift(parse(read_file(...)))`, so its
answers could follow the parse into the build. 123's (43,010) are the loops that drive its functions up the tiers
inside `assert`s: running them early would defeat the experiment. A cost model can't tell the last from the others;
only the program's author can, which is a reason to suggest and not rewrite.

The rest are literals, small calls whose results are printed (`print(sum([1, 2]))`), and asserts: running them early
saves nothing measurable and moves their errors from run time to build time, which a test file (110) doesn't want.

Statements whose value is dropped (a warm-up, a timed loop) aren't counted: they are pure, but they are run for what
they do to the tiers or the clock. A first version counted them, and 118c's and 120's warm-ups (204,000,000 steps)
looked like the biggest savings of all.

The AoC rows are from the files under examples/aoc/, which aren't in the repository: another checkout's will differ.

## Rerun after 126 (124c)

The table above is the rerun, on 76 files where 124 had 60. Of 2040 statements, 929 could run while building; 62 of the
93 `f[k]` keys are known, and the 8 `$` by hand are found. The statements spent 41,793,775 steps, 38,000,128 of them
still 94b's map. The rest, 3,793,647, are mostly the new tier experiments' loops, which drive functions up the tiers as
123's do (121f's 2,400,250, 121d's 663,368, 122's 19,005): running them early would defeat them too. 96's (22,144) is
new above 10,000; 100's, 97's and the AoC days' are as 124 found. 126's `length`, a jump, changed none of the scan's
figures. `--profile` (124a) measures each statement as it runs, and there 97's line-32 statement fell under the
10,000-step threshold after 126; since 124c it also names a statement whose defs print, so 100's grapheme check (line
96, 3,292,470 steps) is named with a note that its lines would be printed while building.

## The recommendation

No analysis that rewrites, and no language-server mark on every statement that could run while building: 820 marks for
a total of 0.1 s would be noise. What pays is narrow, and needs the profile and a cost model, so it is `--profile`'s to
say:

- 124a: `--profile` names the static statements that spent more than a threshold and whose result is small (the cost
  model: steps saved against the size of the literal the result becomes), with the `$lift(...)` that would stage it. On
  these files that is 100's, 97's and the AoC days' statements, and 123's, which its author declines; 94b's map is
  refused by size.
- 124b: if 124a's suggestions are wanted while editing, the analysis over Core (lib/, through 118a's inferred types and
  101's effects) rather than text, so that local variables and instance arguments are known; the language server (107)
  then shows 124a's suggestion where the last profile saw one.
