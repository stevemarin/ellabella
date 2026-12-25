# Language review, 25 December 2026

What using the language showed after 143–154, their second halves and 103, on x86-64 Linux. As in the review before it
(below), small programs were written the way someone who knows Python, JavaScript or Rust would write them, and each
entry was seen by running one. What was found became 155–162, which are done but for the suite's length (162b), and a
second round of programs after them gave what is under "What is left".

The language holds up: the REPL, arrays, tasks, packages and printing did what was expected. What was found is of three
kinds: code that was accepted and did nothing, loops that had to be turned into recursive functions, and forms typed by
habit that were answered with a syntax error about the wrong thing.

## 1. Found, and done

| found                                                                                                                                    | since                  |
| ---------------------------------------------------------------------------------------------------------------------------------------- | ---------------------- |
| `x == 3` on a line of its own, for `x = 3`, was computed and thrown away; `def f(x) x + 1`, with no `:`, was a definition                | 155: errors            |
| `if` and `elif` with no `else`, as a function's last lines, gave `[]` when neither held                                                  | 155: an error          |
| no `break`, `continue`, early `return`, `i += 1`, `a, b = b, a`, `for k, v in m`, `seen[w] = 1` of a map, or `var` at the top of a file  | 156                    |
| no `1_000_000`, `"""text"""`, `1 < x < 10`, `f(b=1)`, `{x:05}`, `{x:,}` or `{1, 2, 3}`                                                   | 157                    |
| `lambda`, `let`, `import "std.ella": sum`, `s.upper()`, `max(xs)` and forty more were answered in the reader's words, or by a wrong hint | 158: each says the fix |
| `read_file` of a missing file said neither which nor why; an error inside the prelude had no line of the program's                       | 158                    |
| a list, a vector, a string and a map each had a name of its own for its length                                                           | 159: `length(x)`       |
| `n: i64` on an ordinary function gave four errors, and none said `int`                                                                   | 160: one, which does   |
| `eb` and `eb --help` printed nothing; a misspelt file name got no name and no list of commands                                           | 161                    |
| the suite took about an hour, most of it one experiment's erasure check, and the tests that time something failed beside the others      | 162, in part; 162b     |
| a program of tasks could crash: a builder made in a task and also held outside it was scanned twice in a collection, since 140           | 144b, which found it   |

## 2. What is left

Seen in the second round, after 161:

- **`<` doesn't order strings.** `"a" < "b"` is an error, which names `string_less?` and `compare`; `sort((<), words)`
  is one too. Python, JavaScript and Rust all order strings with `<`.
- **`xs[i]` isn't read in a kernel written as a `.ella` bracket**: `vector_ref(xs, i)` is. The error says that `index`
  can't be offshored.
- **A list goes only at the end of `[ ]`**: `[1, ..xs]` works, and `[..xs, 1]` and `[..xs, ..ys]` are errors that name
  `append`. `{..m, k: v}` is a pattern, and there is no value written so.
- **A `for` over a string** is an error when it runs, and names `chars(s)`; it could be found before, where the type is
  known, or do what Python does.
- **`break`, `continue` and `return` don't leave a loop in a kernel**: the loop's test has to end it.
- **A negative index** is an error, not the element from the end. It stays so: the error says how to write it.
- `f(e for x in xs)`, without the `[ ]`, stays an error, since `f(a[i] for i)` is index notation (139a).

## 3. Speed

The benchmark suite (`python3 tests/bench.py`), each a whole process, the least of 3 runs, on a quiet machine. `then`
is eb's time on 22 December.

| program |      eb |    then | Python | eb / Python |
| ------- | ------: | ------: | -----: | ----------: |
| fib     |   44 ms |   86 ms | 109 ms |         0.4 |
| floats  |   60 ms |  781 ms | 264 ms |         0.2 |
| lists   |  233 ms | 4333 ms |  68 ms |         3.4 |
| maps    |  292 ms |  529 ms |  83 ms |         3.5 |
| sieve   |  112 ms |  321 ms |  24 ms |         4.7 |
| strings | 1247 ms | 2895 ms |  33 ms |        37.8 |
| vecsum  |  363 ms |  327 ms | 943 ms |         0.4 |

Strings are what is far behind Python, then maps, lists and the sieve: each starts by warming up, and Python's strings
and dictionaries are C.

## Language review, 24 December 2026

What using the language showed after 132b–142 and 123e, on x86-64 Linux with a quiet machine. Each entry was seen by
running a small program. Its steps are 143–154 in [roadmap-usable.md](roadmap-usable.md) §6.1, K.

### 1. Speed: code that is called once is never compiled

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

### 2. Safety

- Recursion without an end takes the machine's memory until the kernel kills it (seen on 31 GB).
- `/tmp/eb-c-UID`, the cache of built units, is never pruned: 7.4 GB and 25,000 files here, in memory where `/tmp` is.

### 3. Silent differences from Python

The syntax looks like Python's, so these are read wrongly without a word:

- `7 / 2` was 3; it is 3.5, and `7 // 2` is 3 (147).
- `"\x41"` was `x41`, an unknown escape losing its backslash; it is an error (147).
- `1 == 1.0` is `#f`, though `3 < 2.5` is an error for mixing them; the checker says so where it knows the types (147).

### 4. Messages

- `return x` is answered with "write return(x)", which isn't anything either.
- `sort(...)` without its import suggests `sqrt`; nothing says `std.ella` has it.
- `p(1)` for a record `p` has no hint of `make_p`.
- `+ expects integers` at run time says neither what it was given nor who called.
- A wrong `+` in a top-level call is reported twice.
- `for (k, v) in ...` says `for` is a keyword; `[k, v]` and `k . v` work.
- `"hello"[0..2]` shows `#<index-span 0 2>`: arrays take ranges, strings and vectors don't.
- A def named as an import (`sum`) is an error at the import's line.
- `x = x + 1` in a loop gets two different messages, one naming `set!`; neither shows `for x in xs, acc = 0: ...`.

### 5. Missing, and typed by habit

`2 in xs`, `**`, `0xff`, `f"{x}"`, `[e for x in xs if c]`, `a if c else b`, default arguments. Only `in` has a hint.
Values print as Lisp (`(1 2)`, `#t`, `#{"a" 1}`) though programs are written `[1, 2]`.

### 6. The steps

| what                                                  | step          |
| ----------------------------------------------------- | ------------- |
| 1: loops, local functions, ranges                     | 143–145       |
| 1: starting with `std.ella`                           | 149           |
| 2: endless recursion, the unit cache                  | 146           |
| 3: differences from Python                            | 147           |
| 4: messages                                           | 148           |
| 5: what is typed by habit, and printing               | 151, 152      |
| ideas: names without an import, local mutation, tests | 150, 153, 154 |
