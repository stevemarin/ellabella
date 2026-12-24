# Language review, 24 December 2026

What using the language showed after 132b–142 and 123e, on x86-64 Linux with a quiet machine. Each entry was seen by
running a small program. Its steps are 143–154 in [roadmap-usable.md](roadmap-usable.md) §6.1, K.

## 1. Speed: code that is called once is never compiled

A function switches to compiled code at its next call, so a loop inside one call, or at the top of a file, is
interpreted to its end.

| program                                                 | time   | peak memory |
| ------------------------------------------------------- | ------ | ----------- |
| `for i in 0..3000000, t = 0: t + i % 7`                 | 9.0 s  | 804 MB      |
| the same with `@compile` on its def (cached unit)       | 0.7 s  | 773 MB      |
| the same steps in 300 calls of a def (cached unit)      | 0.55 s | 21 MB       |
| Python                                                  | 0.12 s |             |
| `foldl` of a lambda over 3,000,000 numbers              | 3.6 s  | 787 MB      |
| `length(split_spaces(s))`, a file of 5.3 MB             | 23 s   | 10 GB       |
| `length(chars(s))`, a file of 5.3 MB (40 GB of address) | crash  | 20 GB       |

`split_spaces` and `chars` recurse in local functions, so they are interpreted throughout. A copy of `split_spaces`
written as top-level defs took 0.34 s where the local one took 2.4 s (530 KB).

The benchmark suite (`python3 tests/bench.py`), eb's time over Python's: strings 92, lists 63, sieve 13, maps 7, fib
0.9, vecsum 0.55, floats 0.53. The results in tests/bench/results.md are older.

Also: a range is made as a whole list (the 800 MB); `repeat_string` copies what it has at each step, so it is quadratic
(530 KB takes 1.9 s and 2.6 GB); a file that imports `std.ella` starts in 170 ms, against 75 ms without, and `eb check`
takes as long, so the time is in reading and checking the library again on each run.

## 2. Safety

- Recursion without an end takes the machine's memory until the kernel kills it (seen on 31 GB).
- `/tmp/eb-c-UID`, the cache of built units, is never pruned: 7.4 GB and 25,000 files here, in memory where `/tmp` is.

## 3. Silent differences from Python

The syntax looks like Python's, so these are read wrongly without a word:

- `7 / 2` was 3; it is 3.5, and `7 // 2` is 3 (147).
- `"\x41"` was `x41`, an unknown escape losing its backslash; it is an error (147).
- `1 == 1.0` is `#f`, though `3 < 2.5` is an error for mixing them; the checker says so where it knows the types (147).

## 4. Messages

- `return x` is answered with "write return(x)", which isn't anything either.
- `sort(...)` without its import suggests `sqrt`; nothing says `std.ella` has it.
- `p(1)` for a record `p` has no hint of `make_p`.
- `+ expects integers` at run time says neither what it was given nor who called.
- A wrong `+` in a top-level call is reported twice.
- `for (k, v) in ...` says `for` is a keyword; `[k, v]` and `k . v` work.
- `"hello"[0..2]` shows `#<index-span 0 2>`: arrays take ranges, strings and vectors don't.
- A def named as an import (`sum`) is an error at the import's line.
- `x = x + 1` in a loop gets two different messages, one naming `set!`; neither shows `for x in xs, acc = 0: ...`.

## 5. Missing, and typed by habit

`2 in xs`, `**`, `0xff`, `f"{x}"`, `[e for x in xs if c]`, `a if c else b`, default arguments. Only `in` has a hint.
Values print as Lisp (`(1 2)`, `#t`, `#{"a" 1}`) though programs are written `[1, 2]`.

## 6. The steps

| what                                                  | step          |
| ----------------------------------------------------- | ------------- |
| 1: loops, local functions, ranges                     | 143–145       |
| 1: starting with `std.ella`                           | 149           |
| 2: endless recursion, the unit cache                  | 146           |
| 3: differences from Python                            | 147           |
| 4: messages                                           | 148           |
| 5: what is typed by habit, and printing               | 151, 152      |
| ideas: names without an import, local mutation, tests | 150, 153, 154 |
