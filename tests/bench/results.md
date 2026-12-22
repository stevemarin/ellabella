# Benchmark results (121)

Seven programs, each as eb (`NAME.ella`), OCaml, Python and C, doing the same work and printing the same line:
`python3 tests/bench.py` runs them and checks that the lines agree. Between the markers is what `--write` wrote last;
below them, what 121 measured by hand.

<!-- bench.py: start -->

Written by `python3 tests/bench.py --write` on x86_64: the least wall time of 3 runs, each a whole process (eb's
includes warming up and `cc`).

| benchmark |      eb |  OCaml | Python |     C |  eb / C |
| --------- | ------: | -----: | -----: | ----: | ------: |
| fib       |  691 ms |   7 ms | 110 ms |  2 ms |  323.1× |
| floats    | 1328 ms |  30 ms | 266 ms | 12 ms |  110.1× |
| lists     | 6613 ms | 127 ms |  69 ms | 87 ms |   75.7× |
| maps      | 1016 ms | 105 ms |  85 ms |  2 ms |  664.3× |
| sieve     | 6748 ms |   5 ms |  25 ms |  2 ms | 4408.5× |
| strings   | 4156 ms |  30 ms |  35 ms |  6 ms |  645.3× |
| vecsum    | 2992 ms |  28 ms | 955 ms | 12 ms |  255.0× |

<!-- bench.py: end -->

## Where eb's time goes

A whole process is mostly warming up. An empty program takes 73 ms. A function is interpreted until it has spent
`tier-cost` (5,000,000 steps, about half a second), then compiled by `cc` (about a second cold, a load from the unit
cache after the first run). fib's 691 ms is about 76 ms of compiled code; the rest is the warm-up. The sieve is
interpreted throughout: a call with a builder stays interpreted (68), so its 6.7 s are the evaluator's.

The steady state, the fourth run of the same call in one process, compiled:

| program                     | eb compiled | OCaml (whole process) | C (whole process) |
| --------------------------- | ----------: | --------------------: | ----------------: |
| fib(32)                     |       79 ms |                  7 ms |              2 ms |
| floats (Mandelbrot 400×400) |      509 ms |                 30 ms |             12 ms |
| maps (1,000,000 updates)    |      267 ms |                105 ms |              2 ms |
| lists, one round            |      460 ms |                 63 ms |             43 ms |
| vecsum, one pass            |       14 ms |                       |           0.24 ms |

## What each candidate would pay

Measured with `tests/bench/variants.py`: a program's units rewritten by hand to what an optimization would generate,
then the same run loading them. Each row adds to the one above it.

fib(32):

| the unit                                                                    |  ms |
| --------------------------------------------------------------------------- | --: |
| as hosted.eb compiles it                                                    |  79 |
| R1's guards gone (`eb_any_code` on each lifting primitive's call)           |  32 |
| no position stores (`eb_pos = ...` before each call)                        |  28 |
| fixnum `+`, `-`, `<` in place, the call only when not two fixnums           |  23 |
| no region of its own (`EB_ENTER`/`EB_LEAVE`: it keeps nothing it allocates) |   6 |

floats:

| the unit                                                               |  ms |
| ---------------------------------------------------------------------- | --: |
| as hosted.eb compiles it                                               | 509 |
| R1's guards gone                                                       | 297 |
| no position stores, deopt and generating known false                   | 282 |
| `escapes` with its floats unboxed: unboxed at entry, a loop in doubles |  14 |

maps 267 → 254 ms, lists 460 → 374 ms and vecsum 14 → 9 ms with R1's guards, position stores, deopt and generating
tests gone and fixnums in place: their time is elsewhere (`map_set`'s trie, allocation and closure calls).

What pays, as roadmap items (§6.1, 121a–121f): R1's guard as a test in place (fib 2.5×, floats 1.7×); functions that
keep nothing they allocate without a region (fib 4× after that); floats unboxed (floats 20×); builders in compiled code
(the sieve, interpreted now); a cheaper warm-up (122's copy-and-patch: most of a short program's time); and positions
and fixnum arithmetic in place (fib 1.4× together).
