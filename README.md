<!-- markdownlint-disable-file MD033 -->

# How far does "just multi-stage programming" go?

ellabella2 is a small language, implemented in itself: a native program, eb compiled to C by its own hosted tier and
built from a C seed (`./eb`). It began as a ~7000-line Python interpreter (`msp.py` until experiment 34, then
`src/ellabella2`), the prototype, which ran experiments 1–80 and retired on 2026-12-14. Its **only** metaprogramming
feature is MetaML-style staging:

| form       | meaning                                                              |
| ---------- | -------------------------------------------------------------------- |
| `` `e ``   | bracket: code for `e`, one stage later                               |
| `~e`       | escape: inside a bracket, run `e` now and splice the code it returns |
| `(run c)`  | execute a code value                                                 |
| `(lift v)` | code for a literal value                                             |

Code values are **opaque**: you can build, splice, run and print them. You cannot inspect, compare, traverse or rewrite
them. Binders inside brackets are renamed automatically (hygiene). A present-stage variable used inside a bracket is
persisted into the code (cross-stage persistence). The language has no macros, no reflection and no `eval` of data.

Programs are usually written in the surface syntax, `.ella`, indented as Python is; `.msp` and `.eb` files are the same
language in S-expressions, which most of this page uses.

```python
import "lib/std.ella" sum split_lines fmt

@derive(eq)
record point(x: int, y: int)

def power[n](x): if n == 0: 1 else: x * power[n - 1](x)   # n known while generating: power[3] is x * (x * (x * 1))

print(sum([1, 2, 3]), make_point(1, 2) == make_point(1, 2), power[3](5))
```

`./eb file.ella` runs a file, building the native program first if its sources changed (it needs `cc`); `make release`
writes an archive that installs without it (142). Then:

- [docs/guide.md](docs/guide.md): writing programs. [docs/std.md](docs/std.md): the library.
- [docs/reference.md](docs/reference.md): what each form means, its examples run as tests.
- [docs/hacking.md](docs/hacking.md): the layout, the rules and every command.

**A file is a bracket** (23). Before a file runs, each top-level form is _built_, as if the whole file were inside a
bracket. That is stage −1, and it is where syntax is extended, with no separate macro system:

- `(def~ (name . params) body)` defines a **splice**. A later form `(name arg ...)` is a splice call: `name` runs while
  the form is built, and the code it returns takes the call's place. Splice names can't be rebound as variables.
- A splice receives each argument as a **syntax closure**, the source with the scope it was written in.
  `(syntax->datum s)` reads it as data, `(syntax-parts s)` splits a list form, and `(code-of s binds)` builds it as
  hygienic code in its own scope, plus exactly the binders in `binds`.
- A top-level `~e` runs `e` while the file is built; the code it returns is the form.

`prelude.eb` uses this for the two derived forms, which used to be read-time sugar in `msp.py`:

- `(let* ((p e) ...) body ...)` binds sequentially. Each `p` is a name, `_`, or a list pattern such as
  `(op (a b) . rest)`.
- `(case e ((k ...) body ...) ... (else body ...))` dispatches on `eq?` keys.

It also declares data (24):

- `(record point (x int) (y int))` defines `make-point`, `point?`, `point-x` and `point-y`, and binds `point` at stage
  −1 to a _descriptor_, plain data.
- `(variant expr (lit (n int)) (add (a expr) (b expr)) ...)` declares one record type per case.
- `(match e ((lit n) ...) ((add a b) ...) (else ...))` dispatches on the type and binds fields. A `match` over a
  variant without `else` must cover every case; that is checked while the file is built.
- `~(derive-eq point)`, `~(derive-show point)` and `~(derive-validate point)` read the descriptor and define
  `point-eq?`, `point-show` and `point-valid?`.

**A file is a module** (25). Its top level is `letrec*`, and the names it defines are its own.
`(import "file" name ...)` makes another module's exports visible to this file's stage-0 code, and
`(import~ "file" name ...)` to its stage −1 code. A module is instantiated once for each phase it is used at, after
Racket, and the instances share nothing. `(export name ...)` lists what a module exports; `(name new)` renames an
import. Splices are imported too, and two splices with one name must be renamed apart. The stream library of 17 is
[`lib/streams.eb`](lib/streams.eb).

**What code can do is what it names** (26). A name is resolved to its binding when code is built, so an unbound name in
a bracket is an error then, naming the bracket, and nothing looks a binding up by name. Effects (`print`, `read-file`,
the C tools, the clocks and counters) are the root capability: only the program's stage-0 code names them, a library
gets them as arguments, and stage −1 has none except `read-file` within its package, so builds are deterministic.
`(code-authority c)` lists what a code value can reach.

`apply`, `string->symbol` and `symbol->string` are primitives, and so are immutable vectors (`vector`, `vector-ref`,
`vector-set`) and persistent maps (`map-set`, `map-get`, `map-keys`, whose keys come in the same order on every run).
Strings are UTF-8 bytes: `string-ref` returns a byte, an integer, and `#\a` reads as 97. Integers were `i64` and
overflow an error; since 99 an integer past `i64` is a bignum (kernels keep `i64` and the trap). `eq?` compares atoms
and `equal?` contents (27).

Until 22b, one more extension sat on top: `shift`/`reset`, delimited control, on threads, made multi-shot by replay. It
let 05, 08 and 16 be written in direct style. 22b deleted it (roadmap decision 12), and those experiments are now in
explicit continuation-passing style, generating the same code.

A second way to do let-insertion needs no control effects at all (13): **`genlet` / `genletrec`**, after Kiselyov and
Yallop. A code value can carry _virtual bindings_, which float up as code is combined. Each lands at the narrowest of
an explicit `with-locus` and the binder of a variable it mentions, so it can never escape its scope. A binding with no
locus also stays inside a conditional branch if that is the only place it is used, so it is never computed before the
test that guards it. `genletrec` generates a group of mutually recursive functions whose size is only known at
generation time.

Two small holes in opacity are measured in 14:

- **`(gen-fn n f)` / `(gen-app f cs)`** build a function with a computed number of parameters, and a call with a
  computed number of arguments. `(gen-let 'x e f)` binds one variable whose name hint is data, so a compiler can keep
  its source program's names (19).
- **`(code-const? c)` / `(code-value c)`** let a generator ask whether code is a constant, and which one. A constant
  mentions no variables, so hygiene and scoping are unaffected.

Every file also goes through a **static checker** before it runs: of levels (11), and of types (90, 118). It is
_gradual_: annotations are optional, what a function returns is inferred, a type nothing says is `any`, and only what
can never work is reported. Two ways around it:

- `(unchecked e)` exempts one expression;
- `--unchecked` turns the checker off for the whole run.

Generation is also guarded by a **dynamic scope-extrusion check** (12), as in BER MetaOCaml. A generated variable is in
scope only while the body of its binder is being built. Every code value carries its free generated variables. Whenever
code is spliced, bracketed, run or printed, every one of those variables must be in scope at that moment, or the
generator stops with an error naming the variable and its binder. `(scope-check 'off)` turns checking off.

What a bracket builds is **Core** (22c), whose grammar is in [docs/core.md](docs/core.md). `run` and `offshore` check
it first, and the consumer decides which forms are legal: `offshore` accepts `set!` and `while` for C kernels, and
`run` refuses them with an error naming the bracket.

Errors name **source positions** (22): `at FILE:LINE` for the file's own code, and `in code generated at FILE:LINE` for
code a bracket made, naming that bracket. `python3 tests/golden.py` runs every experiment, interpreted and compiled,
and compares the output with `tests/golden/`, with times masked; it also checks the result of every bracket against the
Core grammar. `python3 tests/erasure.py` runs every experiment with `--erase-check` and reports where staged code and
the unstaged program disagree (31). `python3 tests/cache.py` checks the generation cache (32).

Since 71 a program is run by the native program (`lib/native.eb` compiled to C, built into `build/native/` the first
time, and again when its sources change), which compiles as it runs: code run once is interpreted, and a function is
compiled to C once it is hot. Until 2026-12-14 the Python prototype could run it too (`--proto`); the goldens of
experiments up to 80 were its output, and the native program's own where it measures itself. The prototype was frozen
after 80, and then retired once the native program did all it did, its own flags included; the goldens are now what the
native program prints. The native program is built from a seed, `bootstrap/eb-seed.c`, its own C, which cc builds and
which builds the native program from its sources; `./eb` does that when the sources change:

```bash
cc -O2 -o eb-seed bootstrap/eb-seed.c -lm && ./eb-seed --build --stdlib=$PWD   # prints the native program's path
```

```bash
./eb experiments/02-interpreter-to-compiler.msp
for f in experiments/*.msp; do echo "== $f"; ./eb "$f"; done
./eb --interpret some-file.msp                  # interpreted: nothing compiled
./eb --unchecked some-file.msp                  # skip the level checker
./eb build experiments/41-plan2.msp             # run it, then write its kernels as build/41-plan2.{h,c}
./eb --cache=/tmp/eb some-file.msp              # take defs from the generation cache
./eb --check-proofs some-file.msp               # C built with proved indexes checked: a false proof traps
./eb --erase-check some-file.msp                # every run compared with its erasure
./eb --erased some-file.msp                     # the whole program run with its staging erased
./eb --self some-file.msp                       # run by eb1, the native program the native program built
build/native/eb some-file.msp                   # the native program itself, once ./eb has built it
python3 tests/all.py                            # every harness: goldens, erasure, cache, reader, verify, mypy, ruff
python3 tests/golden.py                         # every experiment, both modes, vs tests/golden/
python3 tests/erasure.py                        # every experiment's staged code vs its erasure
python3 tests/cache.py                          # every experiment twice with --cache: all hits, same output
```

The test harnesses are Python (`uv sync` installs mypy and ruff for them); nothing else is. The standard library
(`prelude.eb` and `lib/`) stays at the root of the checkout, and experiments import it by path.

"Steps" are evaluator steps counted by the host, a rough cost measure. In the prototype, with **`--compile`**, `run`
instead turned generated code into Python source and exec'd it (the native program compiles to C: 63, 65), and the
results below up to 62 were measured so. So do top-level definitions and closed lambdas that contain no brackets, so
the unstaged program and the generated one are both Python, and the comparison measures staging rather than "compiled
vs interpreted". Generators and anything else the compiler doesn't handle (brackets, nested `run`) stay interpreted,
and compiled and interpreted functions call each other freely. A `letrec` group whose functions tail-call each other
(and make no closures) becomes one loop, since Python has no tail calls. `bench` then reports wall-clock time per call
instead of steps.

**Kernels** (27). `(c-export name (type ...) type code)`, from [`lib/c.eb`](lib/c.eb), makes code a C function with
that prototype. A vector is a C slice (a pointer and a length), a record a C struct laid out from its descriptor, and
`(inout t)` a parameter passed by pointer that `set!` writes through. Kernel code is ordinary code (`vector-ref`,
`point-x`), so the same generated pipeline runs under `run` and in C, and `(c-load k)` passes records and vectors in
and out. The module-level functions a kernel calls go into its C as static functions. Each kernel reports its memory:
no heap, its loops and the state they carry, structs built and bounds checks.

**Proofs** (28). Every slice access is checked unless the standard library proves it in bounds: `fold-index` in
[`lib/slices.eb`](lib/slices.eb) hands its loop body a proof for each index, and `(at a i)` drops the check when `i` is
a proof about `a`. A proof is a stage-0 value that only the standard library can make (`index-proof` and
`unchecked-ref` are privileged), so programs can pass proofs around but not forge them. `s-of-vector` reads unchecked,
so fused pipelines run without checks.

**C tools** (29). `(c-import "time.h" 'tm)` reads a struct from a C header through clang's JSON AST into a descriptor,
which a kernel can take as a type and `(c-printer d)` turns into a printer. `(c-emit "build/x" kernels)` writes `x.h`
and `x.c` for a C build. Every kernel's C carries `#line` directives, so a C error, or a debugger, lands on the line of
the `.msp` or `.eb` file that generated the statement: `(c-debug exe 'f n)` steps through `f` in gdb. Experiment 29
needs clang and gdb.

**Builders** (31). Brackets build with the current builder. `(with-builder 'eval thunk)` erases them: `` `e `` is `e`,
`~e` is `e`, `run` is the identity, and the code primitives (`gen-fn`, `genlet`, `lift`, …) compute instead of
building, so `thunk` returns the value of the unstaged program. `(with-builder 'datum thunk)` returns a bracket's body
as an s-expression, the escapes' values in place. Code values stay opaque; what becomes readable is a generator run
under a builder you chose. With `--erase-check`, every `run` compares the staged result with its erasure, on every call
made through it, and a mismatch names the `run` (or the `f[k]`) whose code disagrees; `./eb --erased` runs the whole
program erased (113), so a wrong answer there is the logic's and one only staged is a generator's;
`python3 tests/erasure.py` does that for every experiment. Under `datum`, 18's bracketed predicates come back as data,
and its optimiser turns the join into an index join.

**Images and the generation cache** (32). `(image-save v "f.img")` writes a stage-0 value as an image: the objects it
reaches, with the references that leave it (symbols, module-level names, primitives) written as names; `image-load`
reads it back. `pickle` stands in for a block mapped from a file. Resources, such as a compiled C function, are
refused. With `--cache=DIR`, a `def` whose value is computed is taken from the cache when its key matches. The key
hashes the definition, every definition it reaches and the implementation itself; since 35, no counter. A `def` that
reaches an effect runs every time. `python3 tests/cache.py` runs every experiment twice with an empty cache. The second
run takes every `def` from the cache, and both runs print the golden output.

**Parallel generation** (33). `(par-map f xs)` is `(map f xs)` computed by forked worker processes, each with its own
heap, as a worker would have its own arena. A worker's result comes back as an image. Pointers into memory older than
the fork stay pointers, and what item `i` makes is numbered under (the number `par-map` took, `i`) (35), so the join
renumbers nothing. The result is the same as `map`'s, generated names included. A task has no effects. 19's compiler
generates each function body as a task, since `genletrec` hands back names, not code. 256 functions are generated 3.8×
faster with 8 workers, with byte-identical code.

**A long-running stage-0 program** (34). Maps are hash array mapped tries: `map-set` copies only the path to its key.
19's compiler, rewritten to compile a form at a time in a tail-recursive loop that carries the compiled forms in a map,
grows linearly: 1024 functions in 0.9 s, where `comp-prog` takes 3 s. `(heap-objects v)` counts what `v` reaches. Under
21c's policy the loop's peak stays at a small multiple of its result, but each collection copies the growing map again,
89% of what it allocates. With `(trace-regions thunk T 'tenure)`, survivors of a tail-call collection are set aside.
Later collections copy only newer objects and stop at older ones, which can't point back since stage 0 is immutable, so
no write barrier is needed. Copying falls to 9%. Content-hashing what was generated costs about 4% of generating it.

**Names by place** (35). Generated names, closures, code values, loci and slots used to be numbered by two counters for
the whole run, so the cache's key had to say where they stood, and an edit missed every later `def` once it changed how
many names were made. Now each top-level form numbers what it makes from its own namespace: a hash of its module, phase
and source text (not its position), and how many identical forms precede it. A number is a tuple of integers, and a
`par-map` item's are under (the number the call took, its index), so they compare in the order a sequential run makes
them. Changing 18's orders misses `orders` and `expected` only (it was 15 of its 18 defs), and prints what an empty
cache does; `tests/cache.py` makes that edit. Images and fork joins renumber nothing, and an image's size no longer
depends on what ran first (32's is 776 bytes in both modes). The cost: each number carries a 48-bit namespace, so a
fork's join copies about 14% more.

**Kernels that write, and trap** (36). A kernel parameter declared `(inout (slice t))` is the caller's array, which
`vector-set!` writes in place (stage 0 is immutable, so there it is an error, as `set!` is for `run`). Integers now
trap on overflow in C as they raise at stage 0: `+ - *` go through `__builtin_*_overflow`, and `/` and `mod` check for
zero, all through one `MSP_TRAP` macro. It is `__builtin_trap()`, so emitted C needs no runtime library; `c-load`
defines it to jump back, so a loaded kernel raises an error naming itself. `+% -% *%` wrap modulo 2^64 in both tiers,
for hashes. Prefix sums agree with a stage-0 reference, and 21!, division by zero and `LONG_MIN / -1` trap exactly
where `run` raises. On 28's dot product the checks cost 12% (279 ns against 250 for hand-written C). The loop counters
were half of the first measurement: the stream library now adds to them with `unchecked-add`, which, like
`unchecked-ref`, only the standard library may use, since only it knows the counter stays below a length.

**Kernels that match** (37). A variant in a kernel's signature is a read-only pointer to a tagged union,
`struct expr { long tag; union { … } u; }`, laid out from its descriptor by `c-type`; a field of the variant's own type
points to another node, so a tree goes in as it is. `match` becomes a chain of tag tests (`else if`) reading
`e->u.add.l`; a match that finds no clause traps, as `error` does, where stage 0 raises. A record the kernel builds and
its signature doesn't name is the kernel's own struct (`struct input_range_seen`), its fields typed by inference and
kept out of the header, so a helper can return two values. A kernel still has no heap, so it can't build a node; it can
return one it was given, and `c-load` hands back the very record. An evaluator over expression trees agrees with `run`
on a 2,000-node tree, and traps on division by zero, overflow, an index out of range and a hole exactly where `run`
raises.

**One C unit** (38). A kernel's C used to carry its own copy of every module function it reaches, so `c-emit` of four
kernels wrote `sq` three times, and a module function had one type per kernel. Now each call of a module function is
typed on its own, and calls whose types come out the same share one C function: `last` used on numbers and on points is
`geometry__last__slice_i64` and `geometry__last__slice_point`. A function's names are numbered on their own, so its C
doesn't depend on which kernel reached it first. A kernel record carries its code, and `c-emit` infers its kernels
together as one unit: four kernels that were 17 functions and 6,422 bytes of C separately are 11 functions and 4,843
bytes together, and a C program built from the unit prints what `c-load` returns. Lifted local functions that clash
across kernels take their kernel's name. A record type is still one layout per unit: a record built at two types isn't
monomorphised.

**C in** (39). `c-import` now reads enums, by tag or typedef name, as `(enum name ((NAME value) …) "h")`, and
prototypes as C function values. A C function value called at stage 0 goes through ctypes to the libraries the process
has loaded; in a kernel it is a call in C, and the kernel includes the header (by path, for one next to the program).
Nothing names a C function ambiently: there is no `extern`, `c-import` is a C tool only the program's stage-0 code may
call (26), and code calls a C function only if it was given the value, which `code-authority` counts as persisted.
Kernels built by generators handed `isalpha`, `isdigit`, `isspace` and `toupper` from `<ctype.h>` agree with `run`; an
i64 passed to a C `int` traps outside its range in both tiers; a kernel dispatches on an enum read from a header over
that header's structs. Varargs functions and parameters of types kernels lack (`double`) are refused.

**Proofs from ranges and constants** (40). `s-indices` streams the indices below the least of several vectors' lengths,
each a proof for all of them; `s-windows` streams window starts whose proofs cover `i + k` for every `k` below the
width; `with-length` checks a vector's length once and proves every constant index below it; `at-offset` reads
`a[i + k]` unchecked when a proof covers it (`at+` until 47b, a name the surface syntax couldn't write). The library
still makes every proof, where its own code tests the bound. 28's hand-indexed dot product goes from 2 checks per
element to 0 and runs as fast as hand-written C (244 against 265 ns; the checked range version takes 382); a 5-tap
convolution goes from 10 checks per window to 0 inside the loop and 1 before it, and beats the hand-written loop, since
the generator unrolled the taps (888 ns against 1.34 µs). A read a proof doesn't cover is checked as before.

**`eb build`** (41). Plan 2's example runs end to end. `ellabella2 build file` runs a program, then writes the kernels
its own definitions hold (the exported ones, if it exports) as one C unit, `build/file.h` and `.c`;
`(eb-build "dir/name")` does the same from inside it. Three libraries, written in eb, run at generation time:
`lib/regex.eb` compiles a pattern (classes, `* + ?`, anchors) to code with no pattern left in it, `lib/format.eb`
compiles a format string to one `putc` per literal byte and a shared digit loop, and derives a printer kernel from a
struct descriptor (replacing 29's `c-printer` text), and `lib/strings.eb` has `str-equal?`, `str-prefix?` (unrolled
against a literal) and `str-index`. The program imports `struct pkt` from a header, hands `putchar` to the printer as a
capability, and exports a printer, an HTTP-request regex, a prefix test and a fused sum of squares; its kernels agree
with `run`, and a C program built from `41-main.c` and the emitted `.c`, with no library but C's, prints what they
returned. C's `string-ref` now checks its index, as `vector-ref` does: before 41 a kernel could read past a string's
end (the check costs nothing measurable on 20's regex, whose loop tests the length first). Erasure caught a library bug
on the way: `str-prefix?` joined a list of tests with `gen-and`, so the erased program ran them all. Since 79 the C
prelude, and so every emitted header, has `MSP_SLICE(T, array)`: a slice whose length `sizeof` counts, so a C caller
passing an array can't get it wrong, and which doesn't compile given a pointer. `(c-exe files flags)` builds a debug
build (`-DMSP_CHECK_PROOFS -fsanitize=address`), where a slice given a wrong length by hand traps.

**Proofs users make** (42). A proof now covers a range of offsets, `i + k` for `lo <= k < hi`, and users can make one
three ways, by what must be trusted. _Checked construction:_ `(guard-range i vs lo hi f)` emits one test where the user
puts it and hands `f` the proof; `(s-guarded lo hi vs klo khi f)` tests a user's range once before its loop. _Lemmas_,
eb functions from proofs to proofs: `guard-longer` tests once that `b` is as long as `a` and carries proofs for `a`
over to `b`, `proof-join` merges proofs about one index, and `proof-shift` moves one to `j = i + k`. _Trust:_
`trust-index` is an effect, so only the program has it and a library must be handed it (importing one that names it is
an error); its proofs are marked trusted. A debug build, `(c-load k 'check-proofs)` or `--check-proofs` (C compiled
with `-DMSP_CHECK_PROOFS`), checks every proved index, so a false proof traps instead of reading out of bounds.
`set-at!` writes through a proof too (`unchecked-set!`). A lookup reading `t[i]` and `t[i+1]` goes from 3 checks to 1
test; a second-difference stencil over `1 .. n-2` written by the user, from 4 checks per element to 0 and one test
before the loop, running 1.8 times as fast (386 against 678 ns), and with wrapping arithmetic within a few percent of
hand-written C (256 against 240 ns); a sum into a third vector and a gather through a trusted permutation have no
checks. All agree with `run` or a stage-0 reference; a bad permutation traps in the debug build.

**Code values as later values** (43, roadmap idea I). A code value now behaves like the value it stands for, so staged
functions are written without brackets: `(def (power [n] x) …)`, `n` known now and `x` later, is 01's `power` with its
stages in the signature. A primitive given code builds code, an `if` on code generates both branches, and a name bound
to code while generating is a `genlet`. A call of such a function with code is staged: the generated function for its
`[]` arguments, inlined if used once, and recursion if met again while being generated, which is how an interpreter's
loop becomes a loop. While generating, an effect is generated, not performed. `(power [13])` is the compiled
`power[13]`, `(generated power 13)` its code, and `(power 13 2)` the erasure. `power[13]` and `calc[t]` generate
exactly 01's and a hand-staged calculator's code; `map-into[square]` generates 36's `squares-into` but for one `let`;
18's query compiler, rewritten, generates its code but for one `let`, and for the unoptimised plan takes 38% fewer
steps, since a binding that doesn't depend on a loop's parameters now lands outside the loop. Erasure checks pass. Two
generators asked a generic predicate whether a value was code and had to ask `code?` instead. Calls meant for run time
still need a bracket (docs/surface-syntax.md §10).

**A surface syntax** (44). A `.ella` file is read by `lib/surface.eb`, a reader written in eb, into the S-expressions
every other file is. Statements are `name args: block`, every statement form is a splice, and expressions have a fixed
precedence grammar: `def power[n](x): if n == 0: 1 else: x * power[n - 1](x)`. A block stays one `%block` node and the
splice receiving it decides whether it holds statements or clauses. 43's `power`, `calc`, statement interpreter,
`map_into` and 18's query compiler, written this way, generate exactly the code 43 does, which the experiment checks
against 43's golden output.

**Splices in the surface syntax** (45). `splice unless(test, body: block): if not test: body else: nil` defines a
splice whose body runs while generating (43): its parameters are its arguments' code, so it needs no brackets, and it
generates exactly the `if` written by hand. Parameters have kinds (`block`, `block(i)`, `name`, `syntax`) and may be
patterns, as `for`'s `i in range(n)` is; a kernel written with that `for` compiles to C and agrees with stage 0.
`@derive(eq, show)` before a `record` or `variant` derives after it is declared, and `import static` imports a module's
stage -1 code.

**A surface printer** (46). `surface_show(c)` prints generated code as the surface syntax reads it: `power[13]` is
`fn(x):` and four lines, `y = x * 1` to `x * (y3 * y3)`. A `let` inside an expression is printed as a line before it,
binding any operand it moves past to a temporary so the order of evaluation stays, and generated names print as the
names they came from. The printer is eb, and returns only text, so code stays opaque. Each of the eleven programs 43–45
generate reads back as itself and computes the same, at stage 0, in C, and against 18's rows.

**Fixes** (47). A module defines a name once: a second definition in a program's own source, or a splice named after a
visible function, is an error (a later `load` may still redefine an earlier one's names). It found a latent bug in 43.
`vector->list` reads in the surface syntax; `f[k](x)` calls the compiled `f[k]`; `==` and an `if` without `else`
compile in C kernels; and `if c: n = n + 1`, which read as a comparison, assigns.

**Sized integers** (48). A kernel's parameters, slice elements, struct fields and result may be
`i8 i16 i32 u8 u16 u32 u64`: storage, never arithmetic. A value keeps its type, any integer widens where an i64 is
needed, and a sized place takes a narrower type, a constant that fits, or a value narrowed by `as-u8` (checked: an
error at stage 0, a trap in C) or `wrap-u8` (modulo 2^8). Both are stage-0 primitives too, so `run` and C agree. A u64
is limited to the i64 range. `c-load` refuses an argument out of range rather than truncate it, and `c-import` reads
`short`, `unsigned char`, `size_t` and the rest as what they are.

**Transients** (49) are the one stage-0 write (decision 11). `(transient v)` makes a builder from a vector, map or
string; `push!`, `vector-set!`, `map-set!` and `map-remove!` write it in place, the readers read it as what it holds so
far, and `(freeze! b)` returns the immutable value in O(1) and kills the builder. A map builder owns the trie nodes it
copies (Clojure's edit token), so each is copied once. A builder may be written only in the arena it was made in: each
top-level form is one, and so is `(with-arena thunk)`, so nothing older is ever written. A kernel's `(inout (slice t))`
may be given a vector builder to write into. `lib/build.eb` builds with them (`build-vector`, `vector-map`,
`list->map`, `string-join`...), and `(words thunk)` counts what building allocates.

**The hosted tier** (50) is Plan 5's first step: Core with a heap, as C. `runtime/eb.c` is the runtime: tagged words
(63-bit fixnums, boxed past that, so integers stay i64), pairs, closures, symbols, strings and vectors, and §8's arena,
where each call's region keeps only what its result reaches when it returns. Immutability makes the result the only
root, so there are no stack maps and no barrier. `lib/hosted.eb`, in eb, lifts every function to C with its free
variables and keeps eb's evaluation order. `(hosted-load code)` runs it: experiment 19's compiler output, run this way,
agrees with `run` on every test and is 5–50× faster than `--compile`. Since 51 a unit takes whole programs: the
module-level functions its code reaches (the prelude's `map` and `assoc` too) become C functions, records and variants
live on the heap, and a function calling itself in tail position is a loop whose region is collected at each iteration,
so a million iterations that allocate 9 million words peak at about 4,000. `(hosted-exe code)` builds a standalone
program from the same C.

**The evaluator in eb** (52) is Plan 5's S2 begun: `lib/eval.eb` is the prototype's `Interp.ev` and `Interp.apply`, all
of stage-0 Core and the rules of generation, and `ellabella2 --eval=eb` runs a program with it. Every experiment prints
the same with it as with the prototype's evaluator, step counts and error positions included (`tests/evaleb.py`). Since
53 `lib/bracket.eb` builds brackets too: binders renamed, escapes spliced, values persisted; since 54 `lib/place.eb`
decides where genlets land, and since 55 `lib/names.eb` resolves names and calls splices. The module system is still
the prototype's, and all of it works over the prototype's data. Since 56 the implementation moves onto eb data and runs
natively instead, and the Python consumers retire: `lib/read.eb`, the first piece, is compiled by the hosted tier and
reads every source file as the prototype does, 765× faster than at stage 0. In 57 the runtime gained the state the rest
needs: builders (`transient`, `push!`, `map-set!`, `freeze!`), maps and `try`. A builder may be written by any function
its maker calls, so it can point into a younger region; a registry of live builders makes them roots of every
collection, and frees the dead ones. In 58 the evaluator runs natively: `lib/core.eb` is `eval.eb`'s `%` interface over
eb data (forms, environments, closures), and `lib/native.eb` links the two, adds the primitives and the top-level loop,
and the hosted tier compiles them to one program. `ellabella2 --native file.msp` expands the program in the prototype,
as before, and the native program evaluates its Core, with no Python. Experiment 58 and 10 print their goldens
natively, step counts and error positions included (`tests/native.py`), and the rest run until their first bracket (59)
or a primitive that isn't native; 9 queens (10 million steps) is 3× faster than the prototype's evaluator and 24×
faster than `--eval=eb`. In 59 brackets, code values and placement run natively too: `lib/code.eb` is the interface
`bracket.eb` and `place.eb` were written over, now over eb data (a code value is a record with its free names as a set,
its waiting bindings and their slots; a generated name is a symbol no source text can write), and it prints code as the
goldens show it. `lib/later.eb` carries generation's rules (R1–R6, staged functions, genlet and with-locus, genletrec,
`gen-fn` and the other computed binders). 27 of 64 experiments print their goldens natively, among them every staging
experiment that calls no retired consumer (the C back end, `check`, the meters) and nothing 60 brings (modules,
`map-keys`); 19's self-interpreter runs 3× faster than on the prototype. In 60 expansion runs natively as well, so
`--native` hands the native program only the file's path: `lib/expand.eb` is the module system over eb data (a module's
scope a builder of its names at both stages, its splices and what it exports; a module's name a symbol `name·qN`, one
per instance), `def~`, top-level `~`, `import`, `import~`, `export` and `load`, and `names.eb`'s interface (syntax
closures, splice calls, effects and privileges). The prelude's splices (`record`, `match`, `derive`, ...) and the
surface syntax's (`lib/surface.eb` is compiled in, 45) expand natively, and brackets build with the current builder
(`with-builder`, 31). 28 of 64 experiments print their goldens natively, with no Python at all: every one that uses no
retired consumer (the C back end, `check`, the meters, images, the hosted tier's Python side). Expansion included, 18
runs 2.8× and 19 3.3× faster than on the prototype. In 61 the native program prints what the prototype's printer
prints: maps with their keys in stage 0's order (that of their content digests: the runtime has blake2b and `map-keys`,
so hosted code has `map-keys` too), builders, and 46's surface syntax (`surface-show`, with `lib/surface-print.eb`
compiled in, and `source-code` to read it back); an overflow names the result that didn't fit, and a substring may not
split a UTF-8 character. `tests/native.py` is the native implementation's golden harness: every experiment's output is
compared with the interpreted golden, or, where native stops at a retired consumer, with its own
(`tests/golden/NN--native.out`, which records where). 30 of 66 run whole. In 62 the hosted tier runs natively too:
`lib/hosted.eb` is compiled into the native program, which builds C programs (`c-compile`, `c-exec`) and loads units
with `dlopen` (`hosted-load`), so 50, 51 and 57 run whole natively. The native program compiles `lib/native.eb` to the
same C as the prototype, byte for byte (about a megabyte), and the program built from that C (`eb1`, run with
`--native-self`) runs every experiment as the first does. 34 of 67 run whole. In 62b the bootstrap loop closes: what
the native program needs to know is in files it reads itself (`builtins.eb`, the names the language gives: effects,
privileged names and primitives; `base.eb`, the prelude that was a string in the CLI; `runtime/prelude.h`, the C
prelude), so `build/native/eb --build` builds the native program with no Python. eb1 builds eb2 from C identical to its
own, byte for byte, and the same binary: roadmap S4's fixed point. In 63 the native program compiles too:
`--native --compile` compiles what `run` runs, and each module-level function when it is first called, to hosted-tier
C, built with cc and loaded with `dlopen`, as the prototype's `--compile` compiles to Python. A call given a closure,
code or a builder, or made while generating, stays interpreted, and so does code whose closures would escape (a unit
can't call back). fib 20 compiled takes 70 µs, against 19.5 ms interpreted natively and 482 µs under the prototype's
`--compile`. Every experiment runs compiled; 59 of 69 print what the native interpreter prints, timings, step counts
and error locations aside, and the other 10 print what depends on the mode. `time-per-call` is native now, so 37 of 69
run whole interpreted. In 64 the C back end is native: `lib/cgen.eb` is cgen.py in eb (offshore, kernels, type
inference over records and variants, loops and lifted functions, ACSL contracts with inferred invariants and variants,
proofs, units), and `lib/check.eb` is the level checker. Kernels are loaded through C glue the back end writes for each
one, which converts values through a table of the runtime's accessors and traps as stage 0 raises; `c-time`, `c-import`
(clang's AST), `c-emit`, `eb-build`, `c-exe`, `c-run` and `c-debug` (gdb) are native too. The native program emits the
prototype's C byte for byte: `ellabella2 --native build` writes the same unit for each of the 13 experiments
`tests/verify.py` proves, and `tests/verify.py --native` finds what it found on the prototype's. 61 of 69 experiments
run whole natively; the 8 left use the meters, images, `par-map`, `wall-time` or `words`. Compiled
(`--native --compile`), 57 of 69 print what they print interpreted; one more than in 63 is the C back end's 37, since a
record a unit returns is a copy, not the one `eq?` compares it with. In 65 (roadmap S5) compiling is tiered, as a JIT's
is: under `--native --compile`, code `run` runs once is interpreted, and a function (what `run` returns, or a
module-level one) starts interpreted and is compiled when its calls have spent as long interpreted as compiling it
costs, the ski-rental rule, which keeps the total within about twice what knowing the number of calls in advance would
cost. A unit built before, in this process or another, is found by its content and only loaded, not built again; since
77 what calls spend is counted in evaluator steps, not nanoseconds, so when a function is compiled is the same in every
run, cached or cold. `run` costs 11 µs again (142 µs in 63, which compiled everything it ran), so 15's break-even
natively is about 16 calls, as interpreted, instead of about 2,100; a generated `letrec` that hands back its function
is compiled now (15's `fib`, 2.1 ms → 6.2 µs). `(compiled? f)` says whether f is compiled yet. A call doesn't change
tier while it runs: there is no on-stack replacement. In 66 the last gaps close, so every experiment runs to its end
natively: the memory meters (`allocs`, `words`, `heap-objects`, `code-report`, and `live-peak`, `regions`,
`trace-regions` and `dump-trace` on a trace of one call, which runtime/eb.c records by numbering each traced object in
a field of its own and walking what it points to), images (`image-info`, `image-save`, `image-load`, `content-hash`:
runtime/eb.c's text, sharing and cycles kept), `par-map` (forked workers, their results joined as images whose pointers
into the parent stay pointers, and their names by content unified with the parent's, so the code is byte-identical to
`map`'s for 1 to 16 workers, 4.5× faster with 16), builders kept to their arena (49), and the level check of the whole
program before it runs. The meters measure the native program: what the object program allocates agrees with the
prototype (19's sort: 11,342 pairs and 5,891 closures in both; the 02 interpreter's trace: 7,940 objects against 7,943,
the quoted constant made once), and what depends on the Python heap doesn't (maps are one object, not a trie's nodes;
the "ideal peak" is a collection at every return and tail call). They found one: natively `map-set` copies the map's
hash table, so building a map by `map-set` is quadratic (49: 2.7M words for 1,000 keys, against 47,240 in the
prototype's trie). In 67 a native map is the prototype's trie, in runtime/eb.c: a node is a 32-bit bitmap and its
slots, an entry or a node one level down, and a key's hash is its content's digest, so `map-set` copies one path and
shares the rest, the trie has the prototype's shape, and the keys come out in `map-keys`' order without sorting.
`(words thunk)` counts what the prototype counts, so building a map by `map-set` costs the same in both (1,000 keys:
47,240 words; 10,000: 698,369, about 70 a key), and `map-set` on 500 keys is twice as fast as it was. A map builder is
still a hash table, which `freeze!` makes a trie, so its counts differ (49: 1,613 words for 1,000 keys against 1,919).
In 68 compiled code runs on the native program's heap, the first step of compiling generators: a unit the compiler
builds is runtime/eb.c compiled again with `EB_SHARED_UNIT`, its own copy of every function but sharing the program's
state (arena, symbols, builders, trap handlers), so values cross with no copying and closures cross both ways. A
compiled function calls one that isn't compiled through the evaluator (a hook in program state), and the evaluator
calls a compiled closure directly, so a function that takes or returns closures is compiled now, and a call costs what
it does rather than what it is given (a call with a list of 200,000: 14.2 ms → 1.63 µs, as with a list of 10). What is
called while generating is still interpreted. In 69 generators compile: before compiling a function the compiler
rewrites its Core so that what only the evaluator can do is an island, handed to it with the values of the variables it
uses: a bracket, an escape, `run`, `set!` and `while`, and an `if`, `cond`, `and` or `or` whose test turns out to be
code (R2). A primitive that lifts, given code, calls the evaluator's (R1), and a function called while code is being
generated, or while a meter runs, runs as the interpreter would (R3–R6). So a generator's own work, walking its input
and choosing what to emit, is compiled, and it builds the code the interpreter builds. 19's compiler generating 16
functions takes 3.1 ms compiled, against 11.2 ms interpreted natively (22.6 ms in the prototype, 7.4 ms under its
`--compile`). In 70 a function called while generating (inside a staged call or a branch on code) runs compiled too: it
has a second body for then, chosen when it is called, in which a name bound to code (a parameter, a `let`) is bound by
the evaluator's rules (a genlet, or a `let` where it is), the rest of the body a compiled continuation, a `do`'s code
is statements, and an effect is generated. A staged Horner's rule whose coefficients are computed while generating
takes 0.77 ms compiled against 9.2 ms interpreted (9.7 ms under 69's compiler, which interpreted its helpers). In a
unit on the native heap a call with more than 4 arguments, and `+` used as a value, go through the evaluator rather
than keep the function from compiling. In 72 the native evaluator makes tail calls: what a form evaluates last is
evaluated by the evaluator calling itself, which the hosted tier makes a loop and collects at, so a loop written as a
tail call runs in constant space (ten million iterations interpreted: 10 MB and 10 s, against 23 GB and 43 s). A tiered
function's inner calls are tails too, and one of them may compile it while the outer call runs, so a single long call
finishes compiled (one of 1.5 million steps: 0.96 s, against 3.6 s interpreted). Under `--eval=eb` only live-peak's
ideal peak changes (21b, 21c): lower, since a finished caller's environment is no longer kept. In 73 proofs (28) remove
bounds checks in the hosted tier as they do in kernels: `unchecked-ref`, which the standard library emits where a proof
covers the index, compiles to an access that checks only the vector's kind, and a debug build
(`(hosted-load code 'check-proofs)`) traps on a false proof. 28's and 40's proved loops have no bounds check left; a
million-element sum is about 12% faster. In 74 the standard library for programs, `lib/std.ella`, is written in the
surface syntax: about forty functions on lists, numbers, strings and maps (`filter`, `sort`, `split`, `join`, `trim`,
`string->number`, `map_update`, ...), checked by experiment 74 and used by the examples. Writing it found that local
`def`s couldn't call each other; consecutive ones are now one `letrec`. In 75 a staged function may be defined inside a
block too, `def power[n](x): ...` in a function's body, using the function's variables and the local `def`s beside it.
In 77 the compiler's tier decisions are repeatable: a function is compiled once its calls have spent 5,000,000
evaluator steps (about a cold compile, interpreted), whether or not its unit is in the cache, so `(compiled? f)` no
longer follows the machine's speed or earlier runs. In 78 a `hosted-load` unit is on the native program's heap, as the
compiler's units are: a call given a million-element vector no longer copies it (about 5 ms against 60), returns it
`eq?`, and may be given our closures, which it calls through the evaluator. In 79 C callers build slices with
`MSP_SLICE(T, array)`, so the length a kernel trusts is counted, not typed. In 80 the language has floats, IEEE doubles
in both tiers: `1.5`, `2.5e-3`, printed as the shortest text that reads back (`0.1`, `1e+16`), arithmetic with no traps
(`(/ 1.0 0.0)` is `+inf.0`) that never mixes integers and floats (`int->float`, `float->int` convert), and libm's
`sqrt`, `exp`, `log`, ..., which the prototype calls too, so both print the same bits. Until then a float was the
prototype's accident (Python's `float()` in its reader) and the native program had none.

**`(offshore 'name code)`** translates generated code to C instead (20), as BER MetaOCaml's offshoring does: a
first-order subset (integers, booleans, characters, strings, `let`, `if`, and `letrec` functions called directly), with
types inferred by unification. Tail-calling `letrec` groups become labels and `goto`s; other groups become static C
functions. `c-load` compiles the result with `cc -O2` and calls it from msp; `c-time` times a C expression in a C loop.

Three tools measure memory (21). `(allocs thunk)` counts the pairs, closures and code values one call allocates.
`(code-report code)` reads generated code the way `offshore` does and reports what it will allocate: its known
functions, closures that never escape, allocation sites, constants and the state each loop carries. `(load "file")` at
the top of a program includes another experiment silently, so 21 can reuse 02, 17, 18 and 19. 21b adds two:
`(live-peak thunk)` is the most objects alive at once during a call, and `(regions thunk T doubling)` simulates
collecting at returns, where each call's region keeps only what its result reaches. 21c adds
`(trace-regions thunk T tail)`, which records a call and replays it collecting at tail calls as well, and checks
exactly that nothing dropped is used again. 21d runs the policy for real: `(dump-trace thunk)` writes a recorded call
to a file, and `(c-run "file.c" args…)` compiles a C program with `cc -O2` and returns what it prints. The program is
the arena runtime's core, replaying the trace.

Every experiment prints the same results in both modes, except where 15, 21, 21b, 21c and 21d say otherwise: compiled
code's closures are Python functions, which `allocs` can't count and `regions`, `trace-regions` and `dump-trace` can't
see. Compiled code also carries no source positions (22) and doesn't trap on integer overflow (24).

## Results

| #    | experiment                                                               | works?         | result                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| ---- | ------------------------------------------------------------------------ | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 01   | specialise `power` on `n`                                                | yes            | 148 → 28 steps. Compiled: 0.43 → 0.11 µs                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 02   | staged interpreter → compiler (Futamura 1)                               | yes            | 878,756 → 24,761 steps; hand-written: 24,749. Compiled: 7.9 ms → 35 µs; hand-written: 47 µs                                                                                                                                                                                                                                                                                                                                                                                          |
| 03   | macros as code→code functions                                            | partly         | control flow, unrolling and hygiene work. Anything that inspects its argument does not                                                                                                                                                                                                                                                                                                                                                                                               |
| 04   | remove abstraction overhead and simplify                                 | yes, with work | needs "partially static" values, because generated code can't be simplified afterwards                                                                                                                                                                                                                                                                                                                                                                                               |
| 05   | avoid duplicated computation                                             | yes, with work | let-insertion requires the generator to be in CPS                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 05b  | the same, after `shift/reset` (CPS)                                      | yes            | was direct style with `shift`; now explicit CPS (22b), same code. The misplaced `reset` that extruded scope can no longer be written                                                                                                                                                                                                                                                                                                                                                 |
| 06   | regex matcher → specialised matcher                                      | yes            | 5,130 → 1,757 steps. Compiled: 32 → 11 µs                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 07   | three stages (degree → coefficients → x)                                 | yes            | first try was wrong in a way the language didn't catch (see below)                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 08   | automatic differentiation                                                | yes            | through staged dual numbers, not by rewriting code                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 08b  | autodiff with sharing, in CPS                                            | yes            | was direct style with `shift`; now CPS (22b), same code, but the user's `f` must be rewritten in CPS. 13 keeps `f` unchanged                                                                                                                                                                                                                                                                                                                                                         |
| 09   | edge cases                                                               | —              | stage errors, running open code, code equality, mutual recursion                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 10   | "deriving" validators from a declaration                                 | yes            | since 24, from `(record person ...)` itself, with no separate schema; derived validators compose through field types                                                                                                                                                                                                                                                                                                                                                                 |
| 11   | static level checker                                                     | mostly         | catches 09a, 09b, 09h, the 07 bug, missing `~`. Misses anything through a function parameter                                                                                                                                                                                                                                                                                                                                                                                         |
| 12   | dynamic scope-extrusion check                                            | yes            | eager, as BER MetaOCaml. Without `shift` (22b), the extrusions left are a persisted closure and `run` of open code; both are caught                                                                                                                                                                                                                                                                                                                                                  |
| 13   | `genlet` / `genletrec`                                                   | yes            | 05b and 08b in direct style with no control effects: no `reset` to misplace, no dead bindings. Ackermann, n mutually recursive functions                                                                                                                                                                                                                                                                                                                                             |
| 14   | computed binders, constants in code                                      | yes            | 02's compiler emits real n-ary, mutually recursive functions. 04 and 08b lose their static/dynamic tagging                                                                                                                                                                                                                                                                                                                                                                           |
| 15   | wall-clock time with `--compile`                                         | yes            | staging gains differ from step counts in both directions. Compiling `run` moves break-even from ~4 calls to ~400                                                                                                                                                                                                                                                                                                                                                                     |
| 16   | if-insertion ("the trick")                                               | yes            | with `k` explicit (22b), same code as with multi-shot `shift`; a DFA compiles to one function per state                                                                                                                                                                                                                                                                                                                                                                              |
| 17   | staged stream library (strymonas-style)                                  | yes            | full fusion incl. zip of two nested streams (6 state functions). Steps within 4–21% of hand-written; 2.5–7× fewer than unstaged                                                                                                                                                                                                                                                                                                                                                      |
| 18   | staged query compiler + optimiser                                        | yes            | pushdown and index joins for data or tagless-final predicates; bracket generators only get pushdown (by probing). 75× over interpreting                                                                                                                                                                                                                                                                                                                                              |
| 19   | staged interpreter for a subset of msp                                   | yes            | 16 functions: within 1% of hand-written in steps, 0–22% faster with `--compile`, 400–750× over the meta-interpreter. Scales linearly                                                                                                                                                                                                                                                                                                                                                 |
| 20   | the generators of 01, 06, 17 emitting C                                  | yes            | generators unchanged. Regex 6× faster than Kernighan–Pike's C; fused streams as fast as hand-written loops; `power` no better than `cc`                                                                                                                                                                                                                                                                                                                                              |
| 21   | what staging says about run-time memory                                  | yes            | compiled code allocates only what the program needs (02: 5,963 pairs → 0; 18: 71,469 → 45, the output). Fused loops allocate nothing                                                                                                                                                                                                                                                                                                                                                 |
| 21b  | collecting at returns (simulated)                                        | yes            | peaks 7–12× lower for 0–4% copying (19 sort: 17,233 → 2,273); the doubling rule is needed (17: copying 4,456% → 66%); no escapes                                                                                                                                                                                                                                                                                                                                                     |
| 21c  | collecting at tail calls too (simulated)                                 | yes            | 18: peak 18,742 → 527; a stream loop 7,539 → 261 with no `loop-carry`; use-after-free 0 in every run                                                                                                                                                                                                                                                                                                                                                                                 |
| 21d  | the arena runtime in C, on replayed traces                               | yes            | bump allocation 3.5–3.8 ns per object vs 22–31 for `malloc`; copying 4–19 ns per object copied; a region per call costs 0.3–0.5 ns                                                                                                                                                                                                                                                                                                                                                   |
| 22   | golden outputs; source positions                                         | yes            | every experiment in both modes against `tests/golden/`; an error in generated code names the bracket that made it                                                                                                                                                                                                                                                                                                                                                                    |
| 22a  | generated names by content                                               | yes            | `genlet`'s memo and `genletrec`'s table deleted; the same code up to renaming everywhere; printing numbers names per code value                                                                                                                                                                                                                                                                                                                                                      |
| 22c  | Core and its two consumers                                               | yes            | [docs/core.md](docs/core.md), checked on every bracket; `offshore` compiles `set!`/`while` to C, `run` refuses them naming the bracket                                                                                                                                                                                                                                                                                                                                               |
| 23   | a file is a bracket; syntax closures                                     | yes            | `def~` splices; `desugar` deleted; `let*` and `case` are splices in `prelude.eb`; 18 and 19 generate the same code in the same steps                                                                                                                                                                                                                                                                                                                                                 |
| 24   | records, variants, `match`, `derive-*`                                   | yes            | all in `prelude.eb`; `match` over a variant checked for missing cases at load; bytes as integers, `#\a`, `i64` overflow traps                                                                                                                                                                                                                                                                                                                                                        |
| 25   | modules with phases                                                      | yes            | 17's streams are `lib/streams.eb`, imported at stage 0 and stage −1 in one program: two instances; a name used at the wrong stage is unbound                                                                                                                                                                                                                                                                                                                                         |
| 26   | lexical authority                                                        | yes            | 07's bug is an error naming the helper's bracket; a library that prints can't be imported; stage −1 reads only its package; all experiments pass                                                                                                                                                                                                                                                                                                                                     |
| 27   | eb/C kernels: structs, slices, `inout`                                   | yes            | 17's pipelines over C slices agree with `run`; records round-trip as structs; a memory report per export; bounds checks cost ~10% in `dot`                                                                                                                                                                                                                                                                                                                                           |
| 28   | proofs as values                                                         | yes            | fused pipelines keep 0 checks, a hand-written loop 1 per access; the proved `dot` runs as fast as hand-written C; proofs can't be forged                                                                                                                                                                                                                                                                                                                                             |
| 29   | `import-c`, `#line`, `emit`                                              | yes            | `struct tm` read from `<time.h>`; a derived printer runs in a hand-written C program; gdb steps through the `.msp` and `.eb` lines that generated each statement                                                                                                                                                                                                                                                                                                                     |
| 31   | builders: `eval` and `datum`                                             | yes            | the others agree with their erasure (7,321 runs, 7,380 calls in one run; most are 15's timing loop, which varies); 31's swapped constant fold is caught; 18's bracketed predicates get the index join                                                                                                                                                                                                                                                                                |
| 32   | images; a generation cache                                               | yes            | data and code saved and loaded; every experiment's second run takes all its defs from the cache with the same output; 18's defs: 285 ms to generate, 2 ms to load                                                                                                                                                                                                                                                                                                                    |
| 33   | parallel generation                                                      | yes            | 19's 16 bodies are independent tasks; the same code with 1–16 workers; 256 functions 351 → 92 ms with 8 workers (compiled 84 → 34)                                                                                                                                                                                                                                                                                                                                                   |
| 34   | a long-running stage-0 program                                           | yes            | a form at a time, linear to 1024 functions (comp-prog: 45× for 16×); tail-call collection bounds the peak but copies 89%; tenuring: 9%, no barrier; hashing ≈ 4%                                                                                                                                                                                                                                                                                                                     |
| 35   | names by place                                                           | yes            | an edit to 18's data misses 2 of 18 defs, not 15; output as with an empty cache; images and joins renumber nothing                                                                                                                                                                                                                                                                                                                                                                   |
| 36   | kernels that write, and trap                                             | yes            | an `(inout (slice t))` is written with `vector-set!`; C traps where stage 0 raises (12% on a dot product); `+% -% *%` wrap                                                                                                                                                                                                                                                                                                                                                           |
| 37   | kernels that match                                                       | yes            | variants as tagged unions, `match` as tag tests; an evaluator over expression trees agrees with `run` and traps where it raises; records a kernel builds for itself                                                                                                                                                                                                                                                                                                                  |
| 38   | one C unit                                                               | yes            | `c-emit` infers its kernels together: each module function once per set of types (17 → 11 functions for four kernels); a C program built from it agrees with `c-load`                                                                                                                                                                                                                                                                                                                |
| 39   | C in: enums, prototypes, capabilities                                    | yes            | C functions are values a generator is handed; `<ctype.h>` kernels agree with `run`; an enum from a header drives a kernel over its structs                                                                                                                                                                                                                                                                                                                                           |
| 40   | proofs from ranges and constants                                         | yes            | `s-indices`, `s-windows`, `with-length`: a dot product over two vectors and a 5-tap convolution compile with no checks in their loops, as fast as hand C                                                                                                                                                                                                                                                                                                                             |
| 41   | `eb build`: Plan 2 end to end                                            | yes            | a header's struct, a derived printer, a regex and a fused sum, built to `.c`/`.h`; a C program linked with them prints what `run` gave; regex, format, strings in eb                                                                                                                                                                                                                                                                                                                 |
| 42   | proofs users make                                                        | yes            | `guard-range`, `s-guarded`, lemmas, `trust-index`: a user's stencil over `1 .. n-2` with 0 checks in its loop (1.8× faster); a false trusted proof traps in a debug build                                                                                                                                                                                                                                                                                                            |
| 43   | code values as later values                                              | yes            | no brackets: `power[13]`, `calc[t]` exactly the hand-staged code; a loop from a staged interpreter; 18 rewritten: its code but for one `let`, 38% fewer steps; 2 generators changed                                                                                                                                                                                                                                                                                                  |
| 44   | a surface syntax                                                         | yes            | `.ella` files, read by an eb reader: 43's programs written with indentation and infix generate exactly 43's code; errors at surface lines                                                                                                                                                                                                                                                                                                                                            |
| 45   | splices in the surface syntax                                            | yes            | `splice unless(test, body: block)`: bodies without brackets, run while generating; a `for` kernel compiles to C and agrees; `@derive` decorators; `import static`                                                                                                                                                                                                                                                                                                                    |
| 46   | a surface printer                                                        | yes            | `surface_show`, in eb: twelve programs from 43–45 print in the surface syntax; eleven read back as themselves and compute the same, one is refused (`lib/` authority)                                                                                                                                                                                                                                                                                                                |
| 47   | what 44–46 found, fixed                                                  | yes            | a name is defined once (found 43's `q-gen2`); `vector->list`; `f[k](x)` compiled; `==` and one-armed `if` in C kernels; `if c: n = n + 1` assigns (it compared, silently); reader 3× faster                                                                                                                                                                                                                                                                                          |
| 47b  | 42's proofs in the surface syntax                                        | yes            | `at+`, `set-at+!`, `str=?` renamed (no surface spelling); a block in brackets ends at a dedent, `)`, `]` or `,`; `$f(a) fn(x):` passes the lambda to `f`; `'%block` quotes; the stencil, lemmas and gather with 0 checks in their loops                                                                                                                                                                                                                                              |
| 48   | sized integers in kernels                                                | yes            | `(slice u8)` is `uint8_t`, a record of four `u8` a 4-byte struct; `as-u8` checked, `wrap-u8` wraps, at stage 0 too: `run` and C agree and trap alike; c-import reads C's small integers at their sizes                                                                                                                                                                                                                                                                               |
| 49   | transients                                                               | yes            | a vector of 1,000 in 1,000 words (`vector-set`: 1,001,000), a map of 1,000 in 1,919 (`map-set`: 47,240); a builder is written only in its own arena; a kernel writes into one; `lib/build.eb`                                                                                                                                                                                                                                                                                        |
| 50   | the hosted tier (Plan 5, S1)                                             | yes            | 19's compiled program as native C with a heap: agrees with `run`, 5–50× faster than `--compile`; regions collected at returns; the C emitter is eb                                                                                                                                                                                                                                                                                                                                   |
| 51   | whole programs in the hosted tier                                        | yes            | module-level functions and records in C: a variant evaluator agrees with `run`; self tail calls loop, collected each iteration (a million iterations peak at ~4,000 words); `hosted-exe` builds a standalone program                                                                                                                                                                                                                                                                 |
| 52   | the evaluator in eb (Plan 5, S2)                                         | yes            | `lib/eval.eb` evaluates Core, R2/R3/R6 included; with `--eval=eb` all 57 experiments print what the prototype prints; 5–8× slower; brackets and placement still the prototype's                                                                                                                                                                                                                                                                                                      |
| 53   | building code in eb (Plan 5, S2)                                         | yes            | `lib/bracket.eb` builds brackets and the file as a bracket under `--eval=eb`; every experiment prints what the prototype prints; placement, module names and splice calls still the prototype's                                                                                                                                                                                                                                                                                      |
| 54   | placement in eb (Plan 5, S2)                                             | yes            | `lib/place.eb`: accumulators, `place`, slots and guarding for every caller under `--eval=eb`; every experiment prints what the prototype prints                                                                                                                                                                                                                                                                                                                                      |
| 55   | names and splice calls in eb (Plan 5, S2)                                | yes            | `lib/names.eb`: module-scope names, effects, privileges, splice calls and code-of under `--eval=eb`; every experiment prints what the prototype prints                                                                                                                                                                                                                                                                                                                               |
| 56   | the reader in eb, native                                                 | yes            | `lib/read.eb` as native C reads all 77 source files as the prototype does (`tests/reader.py`); 765× faster than at stage 0                                                                                                                                                                                                                                                                                                                                                           |
| 57   | state in the native runtime                                              | yes            | builders as roots of the collector, maps and `try` in `runtime/eb.c`: programs keeping their state in builders and maps across collected regions, and trapping, agree with stage 0, natively and as standalone programs; dead builders are freed                                                                                                                                                                                                                                     |
| 58   | the evaluator on eb data, native                                         | yes            | `eval.eb` over `lib/core.eb`'s eb data, compiled to one native program: `--native` runs a program's expanded Core with no Python; 58 and 10 print their goldens (`tests/native.py`); 3× faster than the prototype's evaluator                                                                                                                                                                                                                                                        |
| 59   | brackets and placement on eb data, native                                | yes            | `bracket.eb` and `place.eb` over `lib/code.eb`'s eb data, generation's rules in `lib/later.eb`: 27 of 64 experiments print their goldens natively, every staging one needing no retired consumer and nothing of 60's                                                                                                                                                                                                                                                                 |
| 60   | names, splices and modules on eb data, native                            | yes            | `lib/expand.eb`: the module system, `def~`, top-level `~`, `load` and `names.eb`'s interface over eb data; `--native` expands natively too: 28 of 64 experiments print their goldens, every one that uses no retired consumer                                                                                                                                                                                                                                                        |
| 61   | the printer in eb, native                                                | yes            | maps in stage 0's order (blake2b and `map-keys` in the runtime), builders, `surface-show` and `source-code` natively; a golden harness for the native implementation: 66 of 66 match their native goldens, 30 run whole                                                                                                                                                                                                                                                              |
| 62   | the hosted tier, native                                                  | yes            | `hosted-c`, `hosted-exe` and `hosted-load` natively (`c-compile`, `c-exec`, `dlopen`); the native program compiles itself to C byte-identical to the prototype's, and the program that builds (eb1) runs all 67 experiments as eb0 does                                                                                                                                                                                                                                              |
| 62b  | closing the loop                                                         | yes            | the native program's configuration in files (`builtins.eb`, `base.eb`, `runtime/prelude.h`); `eb --build` builds the native program with no Python, and eb1 builds eb2 from byte-identical C (S4's fixed point)                                                                                                                                                                                                                                                                      |
| 63   | the compiler, native                                                     | yes            | `--native --compile`: what `run` runs and the module-level functions compiled to hosted-tier C and loaded; every experiment runs compiled, 59 of 69 printing what they print interpreted (timings, steps and locations aside); fib 20 280× faster than interpreted                                                                                                                                                                                                                   |
| 64   | the C back end, native                                                   | yes            | `lib/cgen.eb` and `lib/check.eb`: offshore, kernels, their glue, contracts and proofs natively; the same C as the prototype for every verified experiment, and `tests/verify.py --native` as recorded; 61 of 69 experiments run whole natively                                                                                                                                                                                                                                       |
| 65   | `run` while a native program runs: tiered compiling                      | yes            | code run once interpreted, a hot function compiled by ski rental, units found by content; `run` 11 µs (142 in 63), 15's break-even natively ~16 calls (~2,100 compiling eagerly)                                                                                                                                                                                                                                                                                                     |
| 66   | the native gaps closed                                                   | yes            | the meters on a trace of the native heap, images, `par-map` (byte-identical to `map`), builders' arenas and the whole-program level check natively; every experiment runs to its end, 63 of 71 whole                                                                                                                                                                                                                                                                                 |
| 67   | persistent maps, native                                                  | yes            | the prototype's trie in runtime/eb.c, hashed by content digest: `map-set` copies a path, and words match the prototype (1,000 keys: 2.7M → 47,240); 64 of 72 whole                                                                                                                                                                                                                                                                                                                   |
| 68   | compiled code on the native heap                                         | yes            | units share the native program's runtime state: no copying, closures cross both ways (compiled code calls back into the evaluator); a call with 200,000 items 14.2 ms → 1.63 µs                                                                                                                                                                                                                                                                                                      |
| 69   | generators compiled                                                      | yes            | what only the evaluator can do (brackets, escapes, R1–R6) becomes islands it runs; generators compile and build the interpreter's code; 19's generation 11.2 → 3.1 ms                                                                                                                                                                                                                                                                                                                |
| 70   | compiled while generating                                                | yes            | a second body for generating, R3 and R6 compiled in (bindings by the evaluator's rules, a compiled continuation); a staged generator's helpers 9.2 → 0.77 ms                                                                                                                                                                                                                                                                                                                         |
| 71   | the native program by default                                            | yes            | `ellabella2 file` runs the native program, compiling as it runs; the prototype with `--proto`, still the goldens' reference                                                                                                                                                                                                                                                                                                                                                          |
| 72   | tail calls, and a running call compiled                                  | yes            | the evaluator's tail positions a loop: ten million iterations in 10 MB (23 GB); a tiered function compiled while its call runs, 3.6 → 0.96 s                                                                                                                                                                                                                                                                                                                                         |
| 73   | proofs in the hosted tier                                                | yes            | 28's and 40's proved loops compiled by `hosted-c` with 0 bounds checks, agreeing with `run`; a false proof traps in a debug build; a proved sum about 12% faster                                                                                                                                                                                                                                                                                                                     |
| 74   | a standard library in the surface syntax                                 | yes            | `lib/std.ella`: ~40 list, number, string and map functions, 55 checks pass in every mode; local `def`s in a row are one `letrec`                                                                                                                                                                                                                                                                                                                                                     |
| 75   | staged functions defined inside a block                                  | yes            | a local `def f[k](x)` is a `staged-fn` bound by the block's `letrec`: the same code as at the top level, natively and in the prototype                                                                                                                                                                                                                                                                                                                                               |
| 77   | repeatable tier decisions                                                | yes            | compiled at a counted 5,000,000 steps, cache or not: a 3,606-step function compiles at its 1,387th call in every run; 68's and 70's `compiled?` prints are back                                                                                                                                                                                                                                                                                                                      |
| 78   | `hosted-load` on the shared heap                                         | yes            | a million-element vector passed and returned as it is: 0 words allocated, ~5 ms a call (60 copying); our closures called from C; 50, 51 and 57's heap counts unchanged but peaks                                                                                                                                                                                                                                                                                                     |
| 79   | slices made safely in C                                                  | yes            | `MSP_SLICE(T, array)` in every header: 41's and 79's C programs use it; a pointer given to it is a compile error; a wrong length by hand traps in the debug build (ASan), on the stack and the heap                                                                                                                                                                                                                                                                                  |
| 80   | floats                                                                   | yes            | IEEE doubles in both tiers, interpreted, compiled and through `hosted-load`, printing the same; the C printer agrees with Python's `repr` on 3,000,000 doubles; mixing an integer and a float is an error; kernels still refuse floats                                                                                                                                                                                                                                               |
| 81   | floats in kernels                                                        | yes            | `f64` is a kernel type, C's `double`: parameters, results, slices, record fields; libm's functions; kernels and `run` give the same bits on signed zeros, infinities, NaN and subnormals; c-import reads C's `double`; a float dot product of 100,000 in 1.2 ms (`run`: 2.4 ms compiled, 299 ms interpreted)                                                                                                                                                                         |
| 82   | source positions in compiled code                                        | yes            | an error in a compiled function names its line, as interpreted: each call stores its position before it calls (a store repeating the last in a straight run dropped); fib 32 within noise of no positions; 56 compiled now prints what it prints interpreted                                                                                                                                                                                                                         |
| 84   | patterns                                                                 | yes            | `a . b` pairs, `{"k": v}` maps, `x => e` lambdas; patterns wherever a name is bound (`[a, ..rest] = xs`, `def area({"w": w, "h": h})`, `k . v => v`), lists exact or with `..`, maps exact or open; a mismatch is an error naming the pattern and value at its line                                                                                                                                                                                                                  |
| 85   | pipelines                                                                | yes            | `x >>> f >>> map(car) >>> take(it, 3)`: a name or lambda is called, a call gets the value last, `it` puts it anywhere; a step to a line; `>>> f >>> g` alone is composition; `assert e` with both sides' values; Advent of Code's day 1 as one pipeline                                                                                                                                                                                                                              |
| 86   | ranges                                                                   | yes            | `1..4` is `(1 2 3)`, `1..=4` is `(1 2 3 4)`: `(range a b)` from the reader; `..` binds below `+` and above `.` and the comparisons, and doesn't chain; `[a, ..rest]` is still a pattern                                                                                                                                                                                                                                                                                              |
| 87   | for loops                                                                | yes            | `for x in xs: body`, a prelude splice, for effects: any list or range, `x` a pattern, nested, generated as a `letrec`; `for [a, b]` and `assert [x]` no longer read as an index; 45's kernel `for` is imported as `kfor`                                                                                                                                                                                                                                                             |
| 88   | accumulating loops                                                       | yes            | `total = for x in xs, acc = 0: acc + x`: the body's value is the next, the loop's the last; several end in a tuple, `[lo, hi] = for ...`; `while c, n = a: ...` too; 1,000,000 steps in constant space                                                                                                                                                                                                                                                                               |
| 89   | the everyday standard library                                            | yes            | std.ella's sets (any data), a queue, a deque and a pairing heap, `sort_by`/`min_by`/`group_by`/`partition`/`windows`/`enumerate`, grids, bases, `compare` and `string_less?`; a maze and Dijkstra over grids; 100,000 through each queue                                                                                                                                                                                                                                             |
| 90   | types                                                                    | yes            | `x: t`, `-> t`, `x: t = e`, `(int) -> bool`, type parameters `def first[t](xs: list[t]) -> t` and built-in trait bounds; a gradual checker while building (polymorphic calls, lambdas checked as passed, opaque type parameters, bounds, arity); shallow checks on entry; std.ella annotated                                                                                                                                                                                         |
| 90b  | conditions are bools                                                     | yes            | only `true` and `false` are conditions, in every tier: `if`, `cond`, `and`, `or`, `not`, `assert`, `while` and a `match` guard given anything else err naming the form and the value; `and` and `or` give a bool                                                                                                                                                                                                                                                                     |
| 91   | match on patterns                                                        | yes            | each clause a pattern (literals, names, lists, pairs, maps, a case with patterns for fields), the first match winning; guards (`n if n < 0:`); a value no clause matches an error at the match's line; a variant's cases covered, checked while building                                                                                                                                                                                                                             |
| 92   | options and key proofs                                                   | yes            | `m[k]` is `some(v)` or `none()` (a stored `nil` is `some(nil)`); `keys_of(m)`'s and `key_in(m, k)`'s proofs make `m[p]` the value, 0 words allocated vs 2; std.ella's lookups return options; the checker types `option[t]` and `key_of[m]`                                                                                                                                                                                                                                          |
| 93   | lookups in a known map                                                   | yes            | a known map and a later key generate the lookup: unrolled compares up to 16 entries, a constant past that; agrees with stage 0 on hits and misses; a kernel indexes a known map in C; a `match` on generated code is generated (`record-of?` lifts)                                                                                                                                                                                                                                  |
| 94   | records: fields, updates, patterns                                       | yes            | `p.x` over the records in scope with the field, `p with x: 3`, a record's case (by position or name) as a pattern in `=`, parameters, `for` and `match`; a missing field an error naming the record, while building where the checker knows it                                                                                                                                                                                                                                       |
| 94b  | map keys of any data, in the order added                                 | yes            | positions, lists, records, floats and maps as keys, hashed structurally and compared by `==`; keys in insertion order through updates, builders and images; std's sets maps of their elements; a lookup in 1,000,000 integers 120 ns in the runtime, 410 before                                                                                                                                                                                                                      |
| 94c  | traits a program declares                                                | yes            | `trait` and `instance` with defaults, generic instances and the orphan rule; methods dispatched on the first argument's type, typed or not; `==`, keys, `<`, `show` and `+` on records through `eq hash ord show number`, derived or written, and none until then; a record's own hash deciding which keys are one                                                                                                                                                                   |
| 94d  | instances chosen, not found                                              | yes            | a named instance (`instance case_blind: key[str]`) and a map keyed by it, `empty_map[h: case_blind]`, through every operation; `sort_by[ord: by_length](...)`; `zero()` and `one()`, which the checker gives an instance where it knows the type; a trait requiring another, `trait ranked[t: ord]`                                                                                                                                                                                  |
| 94e  | instances resolved while building                                        | yes            | a typed `compare`, `<`, `==` or trait method calls the instance's function, no lookup; `max_by[ord: by_length]` passes it on to `best_by`; `-x` and `a - b` are `neg` and `sub`; `set[str, case_blind]`, so mixing it with a default set is refused while building; a map keeps the first of equal keys                                                                                                                                                                              |
| 95   | stage −1 sees a file's imports                                           | yes            | a `$` calls std.ella's functions under the one import the program's code uses, and a library's splice body its own plain import; the stage −1 instance is made only when a `$` uses it; a name in a `$` form's bracket is the stage-0 one; a `$` calling the file's own function an error naming it                                                                                                                                                                                  |
| 96   | format strings checked while building                                    | yes            | `fmt("x = {x}, total = {t:8}")` generates the `string_append` written by hand, nothing parsed at run time; `regex("^ab*$")` a matcher agreeing with one written by hand on 364 strings; a placeholder naming no variable in scope, a bad brace or width and a malformed pattern are errors at the call's line while building; `datum->syntax`, `syntax_bound?` and `syntax_error` for splices of one's own                                                                           |
| 97   | input parsed while building                                              | yes            | under `--cache`, a top-level `$` is cached as a def is: a second run takes the parsed input from its image (0.6–2.5 s of parsing, a 1 ms load) without running `read_file` or `parse`; an edit to the input file, or to `parse`, regenerates it, and one elsewhere in the program doesn't                                                                                                                                                                                            |
| 98   | memoization, scoped                                                      | yes            | `@memo def ways(n, goal)` counts a DAG's 8,455,810,186 paths in 28,416 evaluator steps, where the plain recursion's steps multiply with each step from the goal (825,765 at 12 steps out, against 9,275); the table is the outermost call's, gone when it returns, and `with_memo` shares one among the calls written in it                                                                                                                                                          |
| 99   | integers past 64 bits                                                    | yes            | an integer past i64 is a bignum, its arithmetic eb (lib/bigint.eb) that runtime/eb.c asks when i64 overflows, the same at stage 0 and compiled: 2^200 and 100! exact; kernels keep i64 and trap; the fixnum path untouched (a compiled fixnum loop 597–601 ms, against 600–607 ms before)                                                                                                                                                                                            |
| 100  | strings and Unicode                                                      | yes            | `graphemes` (UAX #29) and `normalize` (NFC) from Unicode 18.0's tables in eb, lib/unicode.ella: every line of GraphemeBreakTest.txt (853) and NormalizationTest.txt (20,171) as the files say; a string builder in std.ella, 200,000 pieces in 1.9× the time of 100,000; `split` and `string_index` search in C (a new primitive, `string-find`)                                                                                                                                     |
| 101  | effects for real programs                                                | yes            | stdin (a line, all of it), `write_file`, `list_dir`, `env_var`, `run_process` (status and output) and `exit` in main's scope, with `command_line` the arguments after the file; a stdin-to-file filter and a `wc` run as processes and given fakes in a test; a library naming an effect refused                                                                                                                                                                                     |
| 102  | a language reference                                                     | yes            | docs/reference.md: the grammar, each form's Core, the stages, effects, values and their operations, and the errors; its 32 examples run by tests/reference.py as written, which also finds the 70 constructs the experiments use all in its index and all 286 operations named; found that `assert (e) == x` never failed                                                                                                                                                            |
| 104  | better error messages                                                    | yes            | an error in a `.ella` file at its line and column, with the line, a caret, a code for its kind and a hint: did you mean, and each AoC slip; values and splice data as the file writes them; 37 kinds and slips, each run as a program                                                                                                                                                                                                                                                |
| 105  | a tree-sitter grammar for `.ella`                                        | yes            | tools/tree-sitter-ella: a grammar and an external scanner (indentation, brackets, blocks in brackets) whose tree keeps comments and recovers from errors, with highlight, fold and indent queries; tools/vscode-ella highlights and folds `.ella` files in VS Code from it; on all 93 `.ella` files the tree agrees with surface.eb on every statement, block and operator, and has an error in each of the 7 the reader rejects                                                     |
| 106  | a formatter                                                              | yes            | `./eb fmt` (lib/formatter.eb): one layout, the file's line breaks kept (4-space blocks, brackets' lines by their bracket, `>>>` steps, spacing, aligned trailing comments, one blank line, lines past 120 broken at a pipeline's steps or a bracket's items), written only if it reads to the same forms with the same comments; on all 95 `.ella` files: the same forms and comments, no tree-sitter ERROR, idempotent                                                              |
| 107  | a language server                                                        | yes            | `./eb check` builds a file without running it (`--json`: its errors and every name's definition); tools/vscode-ella/server.js, an LSP server started by the VS Code extension: diagnostics as you type at their line and column, definition and references, hover, completion, symbols, formatting, a staged function's code; tests/lsp.py drives it on the AoC files (23 checks), and `./eb check` reports what a run reports for the 24 of 104's 37 errors a build finds           |
| 108  | documentation tooling                                                    | yes            | `##` doc comments (lib/doc.eb); `./eb doc file.ella [page.md]` writes a module's page (its sections, each definition's signature and comment), `--check` says whether a page is current and names exports with no comment, `--test` runs the examples (`e  # => v`); hover shows the same text. std.ella's header is now doc comments, its reference [docs/std.md](docs/std.md) is generated from them, and its 86 examples run in 108's golden                                      |
| 109  | a REPL                                                                   | yes            | `./eb repl [session.img]`: inputs run in one module whose names may be defined again; an input re-runs only the values whose generation-cache hash it changed; `:save` writes the session as an image, and a start from it takes each definition whose hash is unchanged from the image (6 of 109's 7); code values print in the surface syntax                                                                                                                                      |
| 118a | stage 0 types, inferred                                                  | yes            | unannotated code checked by success typing: each def's result inferred, unions and `'north` literal types (`x: int \| str`), narrowing on tests, conditions that must be bools, records' field types, exhaustive matches over declared unions; all 129 programs check with no error, 868 of 1,996 unannotated defs inferred past `any`; the planted mistakes each found at its line; a run-time type error names the call its value came from; hover shows `parse(s) -> option[int]` |
| 118c | types the run time knows and checks                                      | yes            | records tagged by qualified name, field types checked by the constructor, `num` retired for `int`/`float`, signatures resolved to tags so a typed entry compiles to inline tag tests (a typed call costs a plain one's time), `--check-inferred` checks inferred results at run time                                                                                                                                                                                                 |
| 110  | tests that run while building, rerun when what they reach changes        | yes            | `test "name": block`, run by `./eb --test`; a passing test kept in the generation cache, keyed by what it reaches (positions left out) and the files it read, so a rerun runs only the tests an edit can affect                                                                                                                                                                                                                                                                      |
| 111  | fake effects for tests                                                   | yes            | `with_fakes(files, run)` in std: `run(read_file, print)` given a fake of each, a map of files and a print that keeps lines, so a test of a file-reading program needs no file; a library has only the effects passed to it                                                                                                                                                                                                                                                           |
| 112  | `@derive(random)` and property tests                                     | yes            | `@derive(random)` writes random, shrink and least from a descriptor; `property "name"(t: tree, k: int): block` runs 100 seeded cases and reports the least failing one as code; a planted bug in a search tree's insert found and shrunk to a 2-node tree, a 21-node counterexample shrunk to 4 nodes                                                                                                                                                                                |
| 113  | `--erased`: the logic or the staging                                     | yes            | `./eb --erased` runs a program with its staging erased (brackets, `run` the identity, `f[k]` `f` called with `k`); `--erase-check` names each mismatch's `run` by its line; a planted bug in a generator's shortcut: right erased, wrong staged, both mismatches named, all three agreeing once fixed                                                                                                                                                                                |
| 114  | record and replay                                                        | yes            | `./eb --record=LOG` logs each effect main makes, its arguments and result; `--replay=LOG` gives the results back without making the calls; a program using the clock, a file, stdin and its arguments replayed with the same output once all four were gone or changed; `--stop-at=N` stops at step N with the start of that output; a changed program's first different call refused                                                                                                |
| 115  | a debugger                                                               | yes            | `./eb debug file.ella`: breakpoints at lines, step, back (114's replay, in the same process), locals as the program names them, print; a breakpoint in an AoC program's loop hit, its locals shown, stepped back twice and forward again; the same through tools/vscode-ella's debug adapter over DAP (tests/dap.py, 14 checks)                                                                                                                                                      |
| 116  | `--profile`: where time goes                                             | yes            | `./eb --profile`: each def's evaluator steps, pairs, closures and words, the most steps first, interpreted so every def counts alike; a program's hot function (trial division's inner loop, 61%) first, the report the same from run to run; the language server shows each def's share as a code lens                                                                                                                                                                              |
| 117  | why a build regenerated                                                  | yes            | `--cache-trace` says why a def regenerated, by a digest of each def's own content from the last run: `dist: stored, because colors changed (through distances)`; three edits each regenerating exactly the defs that reach them, each with its cause, the rest hits; a `$`'s input file named when it changed; the language server's hover lists what a def uses                                                                                                                     |
| 118b | kernels, generators and stage −1 typed                                   | yes            | literal types of ints and strings, computed on (`flag(n) -> 1 \| 0`); `sum` and `product` of nil are `zero()` and `one()`; generated code typed by its erasure, `--erase-check` typing each piece generated: 3,882 pieces over the corpus, all agreeing, a planted one caught; the kernel checker folded into types.eb with the errors it had                                                                                                                                        |
| 119  | compiled `x[i]` as fast as `vector-ref`                                  | yes            | `w[i]` compiled to a test in place, the call to `index` only when it fails: 130 ms to 13 ms over 1,000,000 integers, `vector_ref` 19 ms; a large module-level constant made from its image at load, so a function over a 100,000-element vector compiles in seconds, not a minute                                                                                                                                                                                                    |
| 120  | profile-guided tiering                                                   | yes            | each `x[i]` site's profile noted while warming up; a site given only vectors compiled to one guard at the loop's entry and a bounds check per access, a failed guard calling `index`; a call that traps not counted toward compiling; the same units on two runs (floats unboxed, warm-up-only checks and the profile in tools left as 120b)                                                                                                                                         |
| 121  | research and improve optimization                                        | yes            | tests/bench/: seven programs as eb, OCaml, Python and C, `tests/bench.py` timing them; each candidate measured by rewriting units by hand: R1's guards 2.5× on fib, unboxed floats 20× on floats, no region for a function keeping nothing 4×; builders keep the sieve interpreted; rows 121a–121f                                                                                                                                                                                   |
| 122  | specialization by patching, not regenerating                             | yes            | a staged function's entries that differ only in constants share one unit; a copy-and-patch tier (clang's stencils, patched in about 50 µs, 11,000× a cold `cc`) for warm code, `cc` kept for hot; layer 2 (one kernel per layout) and other platforms left as 122a                                                                                                                                                                                                                   |
| 123  | hints: memory and staging annotations                                    | yes            | `@compile`, `@cold`, `@noinline` and a checked `@pure` (lib/std.ella), each changing when or what the tiers compile and no output; `--no-hints`; a hint not honoured is a warning; the rest left as 123a                                                                                                                                                                                                                                                                             |
| 124  | research: finding what can run while building                            | yes            | tests/bta.py scans a file's top-level statements for those whose inputs are known while building and that name no effect: it finds all 8 `$` staged by hand and 58 of 86 `f[k]` keys; 820 of 1841 statements could run early, and with `--profile` they saved 38,684,460 steps, 38,000,128 of them one million-entry map a cost model refuses; the rest under 0.1 s; recommended: suggestions from `--profile`, not rewrites; rows 124a, 124b (tests/bench/bta.md)                   |
| 121a | R1's guard as a test in place                                            | yes            | R1's guard tested per operand in place (a fixnum by its tag): fib(32) compiled 77 ms to 33 ms                                                                                                                                                                                                                                                                                                                                                                                        |
| 121e | positions and fixnum arithmetic in place                                 | yes            | fixnum + - < > <= >= = in place, the position stored only on the slow path: fib(32) 33 ms to 24 ms                                                                                                                                                                                                                                                                                                                                                                                   |
| 121b | functions that keep nothing they allocate, without a region              | yes            | a function keeping nothing it allocates compiles without a region of its own: fib(32) 24 ms to 12 ms, 1.7× OCaml                                                                                                                                                                                                                                                                                                                                                                     |
| 121c | floats unboxed in compiled code                                          | yes            | a float loop's twin over C doubles, boxed only where values leave: the floats benchmark 509 ms to 32 ms, 2.7× C                                                                                                                                                                                                                                                                                                                                                                      |
| 121d | builders in compiled code                                                | yes            | compiled code takes builders, checking a write's arena in place: the sieve 6.7 s interpreted to 16 ms compiled                                                                                                                                                                                                                                                                                                                                                                       |
| 122a | an unpatchable caller counts its patched callees' steps                  | yes            | an unpatchable function's tier counts its patched callees' steps: 69's comp-prog compiled in 200 calls again                                                                                                                                                                                                                                                                                                                                                                         |
| 121g | functions of more than four parameters compiled on their own             | yes            | functions of 5 or more parameters compiled and patched on their own                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 121f | where a short program's time goes                                        | yes            | a callee compiled in its caller's unit counts as compiled; patching measured                                                                                                                                                                                                                                                                                                                                                                                                         |
| 122b | specialization by patching, more of it                                   | yes            | string and float constants, inner functions, letrec, staging and shapes patched; steps exact                                                                                                                                                                                                                                                                                                                                                                                         |
| 120e | a failed guard deoptimizes the whole function                            | yes            | a function whose kind guards keep failing is compiled again                                                                                                                                                                                                                                                                                                                                                                                                                          |
| 120d | what the tiers saw, shown                                                | yes            | x[i] sites' profiles in `--profile` and in hover                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 123b | hints: `@inline`, typed parameters, decorators' defs tiered              | yes            | `@inline` in patched code; typed and decorated defs checked                                                                                                                                                                                                                                                                                                                                                                                                                          |
| 124a | `--profile` suggests what to run while building                          | yes            | `--profile` names statements worth running while building                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 124b | the binding-time analysis over Core, for the language server             | yes            | `--profile` counts the `f[k]` keys known while building; the language server's quick fix adds `$lift`                                                                                                                                                                                                                                                                                                                                                                                |
| 123c | hints: `@static` and `@dynamic`                                          | yes            | `@static(k)` and `@dynamic(n)`: choose what is generated                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 125  | research: memory with arenas and staging, and update ellabella's         | yes            | the memory model measured again and surveyed: it stands; rows 125a, 125b                                                                                                                                                                                                                                                                                                                                                                                                             |
| 126  | packed lists                                                             | yes            | lists built in one go are packed runs: a third of the memory, `nth` and `length` jump                                                                                                                                                                                                                                                                                                                                                                                                |
| 127  | growable objects last in their region                                    | yes            | `freeze!` of a large vector builder copies nothing: the block becomes the vector                                                                                                                                                                                                                                                                                                                                                                                                     |
| 128  | explore: variable-sized objects as fixed-size, through the address space | yes            | research: `realloc` grows in place as well as a reserved range does; no range per object                                                                                                                                                                                                                                                                                                                                                                                             |
| 129  | foreign resources scoped like builders                                   | yes            | C objects scoped like builders: `with-resource`, `ptr` from `c-import`, `EB_FOREIGN_CHECK`                                                                                                                                                                                                                                                                                                                                                                                           |
| 123d | hints: memory                                                            | yes            | memory hints: `reserve!` and `@region`; `@unboxed` split off as 123e                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 120c | warm-up checks                                                           | yes            | warm-up checks: `warming-up?`, and 129's escape walk only while interpreted                                                                                                                                                                                                                                                                                                                                                                                                          |
| 120f | profiles as hints to inference                                           | yes            | profiles as hints to inference: a parameter inferred `any` offered the kind its x[i] saw                                                                                                                                                                                                                                                                                                                                                                                             |
| 121h | arity errors located alike in both tiers                                 | yes            | arity errors located alike in both tiers                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 122d | kernels shared by records of one layout                                  | yes            | kernels shared by records of one layout                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 122e | the patcher's leak                                                       | yes            | the patcher's leak                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 123f | hints that combine                                                       | yes            | hints that combine                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 124c | `--profile`'s suggestions, current                                       | yes            | `--profile`'s suggestions, current                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 125a | allocation sized while generating                                        | yes            | allocation sized while generating                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 125b | explore: reuse where generated code holds the last reference             | yes            | explore: reuse where generated code holds the last reference                                                                                                                                                                                                                                                                                                                                                                                                                         |
| 125c | memory.md current                                                        | yes            | memory.md current                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 129a | a leak check a stale copy can't fool                                     | yes            | a leak check a stale copy can't fool                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 129c | C glue rebuilt when its header changes                                   | yes            | C glue rebuilt when its header changes                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 129b | pointers in kernels                                                      | yes            | C pointers in kernels                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 130  | C attributes: what a header says a function does                         | yes            | C attributes and macros from a header                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 131  | proofs for imported C                                                    | yes            | contracts and grades for imported C                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 130a | the rest of what a header says                                           | yes            | the rest of what a header says                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 131a | contracts a kernel's proof uses                                          | yes            | contracts a kernel's proof uses                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 132  | a standard library backed by C, JSON first                               | yes            | JSON by yyjson, zlib and zstd, each with a reference in eb; `@derive(json)` compiles a reader for a record                                                                                                                                                                                                                                                                                                                                                                           |
| 133  | research: C bodies as Core, specialized                                  | yes            | don't build a C front end: `cc` specializes a header's body as well; bit operators and constant tables are what kernels lack (docs/c-bodies.md)                                                                                                                                                                                                                                                                                                                                      |
| 134  | autotuning while generating                                              | yes            | variants of a kernel timed while the program is built, the choice kept by machine: a transpose in 8 by 8 blocks when it is large, whole when small                                                                                                                                                                                                                                                                                                                                   |
| 135  | C that `cc` can vectorize                                                | yes            | kernels cc can vectorize: 28's dot product 1.8 times as fast as its checked C, with the same answers and the same traps                                                                                                                                                                                                                                                                                                                                                              |
| 136  | vector types in kernels                                                  | yes            | vectors of lanes in kernels, C's and the same bits under `run`: a dot product 4 times as fast as in order, a histogram twice                                                                                                                                                                                                                                                                                                                                                         |
| 137  | intrinsics                                                               | yes            | AVX2's fused multiply-add, gather and two more in kernels, each with an exact meaning in eb that tests check the C against                                                                                                                                                                                                                                                                                                                                                           |
| 138  | parallel loops                                                           | yes            | loops of a kernel over the processors, made only if their iterations are independent, with the answers and traps of the loop in order                                                                                                                                                                                                                                                                                                                                                |
| 139  | arrays: shapes, broadcasting, fusion (Julia, NumPy)                      | yes            | unboxed arrays as NumPy has them, with Julia's dots fused into one loop, views, `@`, kernels over them, and `.npy` files                                                                                                                                                                                                                                                                                                                                                             |
| 133a | bit operators, sized operands and constant tables                        | yes            | bit operators and unsigned compare and divide everywhere; sized integers as operands; a constant vector is a table in a kernel's C; CRC-32 in eb, as fast as C and proved in bounds                                                                                                                                                                                                                                                                                                  |
| 135a | more loops cc can vectorize                                              | yes            | a filter, least and greatest, checked bytes and rows of a grid are vectorized, bytes in 32-bit lanes, and blocks are tried again after one fails                                                                                                                                                                                                                                                                                                                                     |
| 138a | parallel loops, the rest                                                 | yes            | a parallel loop's threads are kept, so one of 10 microseconds is worth dividing; C on its own has them too; rows are vectorized and in parallel at once                                                                                                                                                                                                                                                                                                                              |
| 132a | more of the standard library backed by C                                 | yes            | SQLite with queries checked while the program is built, PCRE2, utf8proc, libsodium and xxHash; JSON of variants; a large result of C isn't copied; `eb --sanitize`                                                                                                                                                                                                                                                                                                                   |
| 136a | more vector types                                                        | yes            | lanes of `i32`, `f32` and `u8`, loads that widen, stores that narrow and a loop's remainder by lanes; `f32` slices in kernels; WP checks a vector loop's indices                                                                                                                                                                                                                                                                                                                     |
| 137a | more intrinsics                                                          | yes            | instructions imported from `<immintrin.h>`, integer ones too, each given its meaning at stage 0 and tested against it                                                                                                                                                                                                                                                                                                                                                                |
| 139a | arrays, the rest                                                         | yes            | index notation, elements kept as `u8`, `i32` or `f32`, a user's def fused into the loop, `a + b` and `2 * a`, stencils in kernels vectorized, and a matrix product as fast as NumPy's                                                                                                                                                                                                                                                                                                |
| 132b | libraries, the rest                                                      | yes            | SQL's `with`, windows and `on conflict` checked while building; rows from an open statement in constant memory; blobs; a variant's JSON key chosen; streams and key exchange; compiled code under the sanitizers                                                                                                                                                                                                                                                                     |
| 133b | words, the rest                                                          | yes            | a hash whose rounds are a function of bytes and words, a perfect hash whose table of strings is in the C, and `.ella` with the bit operators                                                                                                                                                                                                                                                                                                                                         |
| 135b | loops cc still can't vectorize                                           | yes            | gathers, `float->int`, least and greatest, and stores under a test in blocks; float sums in any order on request                                                                                                                                                                                                                                                                                                                                                                     |
| 136b | vector types elsewhere                                                   | yes            | a loop that steps by its lanes has a variant, which WP proves                                                                                                                                                                                                                                                                                                                                                                                                                        |
| 137b | intrinsics elsewhere                                                     | yes            | instructions with a constant operand, as `_mm256_permute4x64_epi64`, each tested against its meaning                                                                                                                                                                                                                                                                                                                                                                                 |
| 138b | parallel loops: uneven work                                              | yes            | uneven iterations are shared evenly: a triangular loop within 1.2x of its work divided                                                                                                                                                                                                                                                                                                                                                                                               |
| 139b | arrays: indices, shapes and sorting                                      | yes            | offsets and computed indices, sorting, searching, joining, a copy with a part replaced, large expressions over threads                                                                                                                                                                                                                                                                                                                                                               |
| 140  | green threads                                                            | yes            | tasks and channels on one processor, in the same order each time: 100,000 in a ring, a pipeline, the same under `--replay`                                                                                                                                                                                                                                                                                                                                                           |
| 141  | packages                                                                 | yes            | packages from directories and git commits, pinned by the hash of what is in them; two versions of one side by side                                                                                                                                                                                                                                                                                                                                                                   |
| 142  | distribution and platforms                                               | yes            | a release archive and installer for x86-64 Linux, tested in an empty sandbox with and without `cc`                                                                                                                                                                                                                                                                                                                                                                                   |
| 123e | hints: `@unboxed`                                                        | yes            | a marked record keeps its floats as raw words: about half the words, the same output                                                                                                                                                                                                                                                                                                                                                                                                 |
| 154  | the tiers against each other, and Python                                 | yes            | 10,000 random programs give the same interpreted, compiled and in Python; two bugs found and fixed                                                                                                                                                                                                                                                                                                                                                                                   |
| 143  | loops compiled while they run                                            | yes            | a loop in a def called once, or at the top of a file, takes what it does under `@compile`: 0.8 s, from 9.0 s                                                                                                                                                                                                                                                                                                                                                                         |
| 144  | lambdas called directly                                                  | partly (144b)  | a `foldl` of a lambda takes 25 ns an element, from 190; `split_spaces` and `chars` of 5.4 MB under a second each                                                                                                                                                                                                                                                                                                                                                                     |
| 145  | ranges that aren't made                                                  | yes            | a loop over `0..100000000` in under 100 MB, 11 ns a step; a range equals, hashes and prints as its list                                                                                                                                                                                                                                                                                                                                                                              |
| 146  | a program's memory and the unit cache bounded                            | yes            | recursion without an end is an error at its call, naming the function; 50,000,000 calls deep works; the cache stays under 2 GB                                                                                                                                                                                                                                                                                                                                                       |
| 147  | `/` and `//`, as Python's                                                | yes            | `7 / 2` is 3.5 and `7 // 2` is 3, in every tier; an unknown escape and `1 == 1.0` are errors                                                                                                                                                                                                                                                                                                                                                                                         |
| 148  | errors that name the fix                                                 | yes            | `return`, `len`, a missing import, `for (k, v)`, a wrong argument: each error says what to write                                                                                                                                                                                                                                                                                                                                                                                     |
| 149  | the standard library loaded already checked                              | yes            | a file that imports std.ella starts in 34 ms, from 172; an edit to the library is seen by the next run                                                                                                                                                                                                                                                                                                                                                                               |
| 150  | names without an import                                                  | yes            | `sum`, `sort`, `filter`, `split_lines` and 42 more need none; a file's own `sum` is the file's                                                                                                                                                                                                                                                                                                                                                                                       |
| 151  | what is typed by habit                                                   | yes            | `x in xs`, `2 ** 100`, `f"{x:.2f}"`, `[x * x for x in xs if x > 0]`, `def f(x, n = 2)`, `s[0..2]`                                                                                                                                                                                                                                                                                                                                                                                    |
| 152  | values printed as they are written                                       | yes            | `print([1, "a"], {"k": 1}, true)` prints `[1, "a"] {"k": 1} true`; what `show` writes reads back                                                                                                                                                                                                                                                                                                                                                                                     |
| 153  | mutation inside a function                                               | yes            | `var total = 0`, `total = total + x`, `a[i] = x`: assigned and filled in place in one function, pure from outside                                                                                                                                                                                                                                                                                                                                                                    |
| 120g | a C header's claims, checked while warming up                            | yes            | a `pure` C function that counts its calls is found at its first call, and a `__counted_by` count larger than its object; compiled calls are not checked                                                                                                                                                                                                                                                                                                                              |
| 123g | float fields read with no box                                            | yes            | a loop over 10,000 records summing products of two fields allocates nothing                                                                                                                                                                                                                                                                                                                                                                                                          |
| 132c | every join, row values and triggers in checked SQL                       | yes            | a full join's columns are options in a record; a trigger's misspelt column is an error while building; 182 random joins as SQLite takes them                                                                                                                                                                                                                                                                                                                                         |
| 133c | hexadecimal, binary, and bit operators on arrays                         | yes            | a CRC-32 of 384 bytes in index notation, its polynomial written `0xedb88320`                                                                                                                                                                                                                                                                                                                                                                                                         |
| 135c | a short loop in a loop                                                   | yes            | a picture's 3 channels, by two loops, as fast as by one over its bytes                                                                                                                                                                                                                                                                                                                                                                                                               |
| 138c | parallel loops in one another                                            | yes            | a function that halves its work and calls itself on both halves uses every processor                                                                                                                                                                                                                                                                                                                                                                                                 |
| 139c | arrays: shapes while building, and steps                                 | yes            | arrays that don't fit are refused while a bracket is made; `sum(v[i + k] * w[k] for k)`, `a[0..10 by 2]`, and defs called in dots as one loop                                                                                                                                                                                                                                                                                                                                        |
| 140b | tasks: interrupted, on other processors, and connections                 | yes            | a timer is on time beside a task that loops; `apart(s, f)` on another processor; a server of 1000 connections                                                                                                                                                                                                                                                                                                                                                                        |
| 141b | packages: kept, updated, added                                           | yes            | a program built from `eb-packages/` beside it, with no network; `eb outdated`, `eb update`, `eb add`                                                                                                                                                                                                                                                                                                                                                                                 |
| 144b | short programs warm up faster                                            | yes            | what was hot in earlier runs is compiled from its first call; annotated functions are patched                                                                                                                                                                                                                                                                                                                                                                                        |
| 146b | a builder's pushes, whatever its size                                    | yes            | 4,000,000 pushes in at most 12 times the time of 400,000                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 148b | the calls of an error met while it runs                                  | yes            | `= called: all_plus at line 2, the program at line 3`, under the error, interpreted and compiled                                                                                                                                                                                                                                                                                                                                                                                     |
| 149b | a snapshot with C loaded                                                 | yes            | a program that imports sqlite.ella starts in 17 ms                                                                                                                                                                                                                                                                                                                                                                                                                                   |

### What plain MSP can do

- **Partial evaluation and specialization.** This is what staging is for: `power`, regex matching, dot products with
  known vectors.
- **Turning interpreters into compilers.** Stage an interpreter and you get a compiler (the first Futamura projection).
  In 02 the compiled program costs within 0.05% of the hand-written program. For building DSLs this is the most
  important result.
- **A real library: stream fusion** (17). `map`, `filter`, `take`, `take-while`, `flat-map` and `zip-with` over ranges,
  lists and infinite streams compile to tail-recursive functions with no intermediate lists, closures or tuples. That
  includes `zip` of two nested streams, the case strymonas was built to solve. Without loops or mutation, a stream's
  state is static data with code at the leaves. The consumer makes one function per state _shape_ with `genletrec`,
  with as many parameters as the state has code leaves (`gen-fn`), so the modes of `flat-map` and `zip` choose a
  function instead of being tested at run time. `genlet` binds each element once and drops unused ones, so `count` of
  `(map expensive xs)` never calls `expensive`. Everything from 13 and 14 was needed, and nothing else was. The one
  thing it exposed is outside staging: fused code is a state machine of tail calls, and Python has none, so at first
  the nested pipeline ran 3.4× slower than hand-written nested loops under `--compile` (a hand-written state machine
  was just as slow). The back end now compiles a `letrec` group whose members tail-call each other into one loop.
  Staged code then matches hand-written on the flat pipeline and is 1.4× slower on the nested one, and a
  million-element stream runs without growing the stack.
- **A query compiler with an optimiser** (18). Staging an interpreter of relational plans gives a query compiler, after
  Rompf and Amin's "SQL to C in 500 lines". The optimiser pushes filters below joins and turns equi-joins into index
  joins, and it composes with staging, because it rewrites the plan (data) before the plan is staged. Compiling alone
  is 17× faster than interpreting under `--compile`, and optimising as well gives 75×. `genlet` only reads the columns
  a query uses, which is projection pushdown for free. Predicates show where the limit really is (see limit 1).
- **A compiler for the language itself, at scale** (19). An interpreter for a real subset of msp (closures, n-ary and
  mutually recursive functions, `let`, quoted data), staged, compiles a 16-function program: list functions, `fib`,
  quicksort with closures, n-queens, and an interpreter for arithmetic running inside the object language. The compiler
  is the interpreter with brackets added, plus constant folding and static `if`s via `code-const?`. Compiled code is
  within 1% of the hand-written program in steps, and 0–22% faster under `--compile` (closed `letrec`, as in 15). The
  meta-interpreter is 400–750× slower, so generating (5 ms) and running (1 ms) the compiler's output pays off on the
  first call. At 16 copies of the program (256 functions), generating costs 19× as much and `run` 17×. The staging
  machinery (genletrec, placement, scope checks) grows linearly. The only superlinear part is the generator's own
  association list.
- **Generating another language** (20). The generators of 01, 06 and 17 emit C without any change: `offshore`
  translates the code they build, inferring its types. Every result agrees with msp and with hand-written C. The regex
  matcher is about 6× faster than Kernighan and Pike's C matcher (15 ns against 92 ns), even when the pattern is a
  constant in the C source, because `cc` doesn't unfold a recursive interpreter into the pattern's loops. The fused
  stream pipelines run as fast as loops written by hand. For `power`, `cc` specialises the loop itself once 13 is in
  the source, so staging only helps when `n` is known at run time. So the same generators can drive a language with a
  weak metaprogramming story, and staging pays exactly where the target's own optimiser stops.
- **Knowing run-time memory before running** (21). Staging removes the interpreter's allocation and leaves only the
  program's own: 02's compiled program allocates nothing (5,963 pairs interpreted), 19's compiled programs allocate
  exactly what the hand-written ones do, and 18's query allocates its 15 output rows (71,469 pairs interpreted). Fused
  stream loops have no allocation sites at all, and each carries a fixed number of values, known before it runs.
  Because generated code is closed and every binder is unique, a syntactic pass over it is precise: of the 19 `fn`s in
  19's output, 16 are known functions and 3 are predicates passed to a function that only calls them, so none needs the
  heap. Anything computed while generating is static data in the output, allocated zero times. Generation itself is a
  phase with an end: of everything a generator allocates, only the code it returns survives `run` (19: 266 code values
  made, 1 kept), so the staging boundary is a natural place to free memory.
- **Real speedups, not just fewer steps** (15). With `--compile`, staging speeds up 01 3.8×, 02 227× and 06 3×, against
  5.3×, 35× and 2.9× by step count. Steps weigh every evaluation the same. Compiled, the overhead staging removes
  (environment lookups, dispatch on syntax, calls through the global table) is expensive, and the arithmetic it leaves
  behind is nearly free, so 02 gains far more. In 02 the generated program even beats the hand-written one, 35 µs
  against 47 µs: generated code is closed, so its recursive calls go to local names, while a top-level definition is
  looked up in the global table on every call. The cost runs the other way too. `run` now calls Python's compiler
  (about 40 µs for `power13`), and each call saves only 0.3 µs, so generated `power13` pays for itself after about 400
  calls instead of 4.
- **Removing abstraction overhead.** Code written once against an interface (a dictionary such as `+ * 0`) can be
  instantiated with staged operations, and the dictionary disappears from the generated code (04, 08). This is how
  generics and type classes compile to fast code without a dedicated compiler feature.
- **Hygienic macros**, as long as the macro only _places_ its arguments and never _examines_ them. Hygiene comes for
  free (03).
- **Code transformation through non-standard interpretation.** Differentiation usually means rewriting syntax. Here it
  works by running the program on staged dual numbers (08). A lot of "inspect and rewrite code" work can be turned into
  "run the program on a different domain."
- **Any number of stages.** Code that generates code that generates code (07).
- **Generic programming from a schema** (10), but only when the schema is data.

### What it can't do, and why

Almost every limit comes from one design decision: **code is opaque**. That decision is also what gives hygiene and
well-scoped output.

1. **No inspecting code.** You can't optimize after generation, pattern-match on an argument, test whether two pieces
   of code are equal (09d), find free variables, or count code size. You can't write macros that look at their
   arguments, such as `swap!` on arbitrary places, symbolic derivatives, or constant folding of an argument.
   **Workaround:** keep static information next to the code (partially static values, 04 and 08). This works well, but
   every operation has to be written twice, once for each binding time.

   **The query compiler (18) shows where the line falls for an optimiser.** Anything the optimiser analyses must be
   data, not code. Plans are data, so rewriting them is easy. A predicate written as data (`(= cust cid)`) can be split
   at `and`, pushed to one side of a join, and recognised as an equality, which selects an index join. A predicate
   written as a generator, ``(fn (r) `(= ~(get r 'cust) ~(get r 'cid)))``, is opaque. It can still be _run_: calling it
   on a row that has only one side's columns, and seeing whether it asks for another, shows which columns it uses. That
   is enough to push separate filters down. But no experiment can show what it does with them, so a conjunction can't
   be split and the index join is out of reach.

   **What is opaque is the brackets, not the generator.** Write the predicate once over an interface instead,
   `(fn (col k eq gt both) …)`, in tagless-final style (18). Then it can be run with operations that build code,
   operations that build data for the optimiser, or operations that just compute. Reified as data, it gets the full
   optimisation, including the index join, and its compiled query is exactly the data version (194 µs against 196). It
   is still an ordinary function, so it can use helpers and loops at stage 0, which a quoted predicate can't. No
   language change is needed. The cost is giving up brackets inside the predicate, an extra parameter, and an interface
   fixed in advance: adding an operation means adding a case to every interpretation. So the line isn't "code vs data".
   It is between generators written against fixed builders (brackets), which can only build code, and generators
   written against abstract builders, which can be read by running them on data. Anything that inspects code someone
   else wrote with brackets, such as a macro, is still out of reach.

   **Revealing constants (14) removes the bookkeeping, not the idea.** `code-const?` and `code-value` answer one
   question about code: is it a literal or a lifted constant, and which. Then a value can just be code: the `(S . n)` /
   `(D . code)` tags, `sta`, `dyn`, `static?` and `reify` all go, and 04's dot product and 08b's derivative generate
   the same code as before. Constants mention no variables, so hygiene and scope checks are untouched. What is lost is
   extensionality: `` `3 `` and `` `(+ 1 2) `` are now distinguishable. Each operation still needs a static and a
   dynamic case, and nothing else about code can be seen.

2. **The shape of a binder is fixed by the bracket's syntax.** `` `(fn (x) …) `` always has exactly one parameter. You
   can't bind a computed number of variables, or a variable whose name is data. n-ary functions become curried ones (02
   `slam`/`sapp`). Mutually recursive definitions, generated in a number known only at generation time, need a
   dispatcher encoding (09f). **`genletrec` lifts the second half of this** (13): the system, not the bracket, builds
   the `letrec`, so its size can be computed. Ackermann specialised to `m` and "m is a multiple of n" each become `n`
   real mutually recursive functions. Memoising on a key makes recursive requests reuse a function instead of
   generating forever. **`gen-fn` and `gen-app` lift the first half** (14): `(gen-fn n f)` binds `n` fresh variables
   and passes their code to `f` as a list, and `(gen-app f cs)` builds a call with a computed number of arguments. With
   both, 02's compiler emits one `letrec` of real n-ary, mutually recursive functions, with no currying and no
   dispatcher. Parameter names can come from data (10's schema fields), but only as hints: the variables are still
   fresh. `gen-fn` is an ordinary binder for the scope check and for `genlet`.
3. **Brackets are lexically scoped.** A bracket can mention only variables that lexically enclose it. In 07 a helper
   outside the `(fn (x) …)` wrote `` `x ``, which silently became a reference to a _global_ `x`. Generators have to
   pass the code for each variable around explicitly. This is correct behavior, but easy to trip over.
4. **Duplicated computation.** Splicing a code value twice computes it twice (05). Let-insertion fixes it, but because
   a bracket builds one expression, the generator has to be written in continuation-passing style. **Adding
   `shift/reset` removed the CPS completely** (05b, 08b, before 22b; what follows is what that measured, and why 22b
   deleted it again):
   - `sfib` becomes the naive version plus one `let!` call.
   - In 08b, the user's function `f` stays untouched. Without `shift/reset`, CPS spreads past the library into the
     user's code (compare `f` with `f-cps`).

   The CPS cost was therefore entirely due to missing control operators, not to staging itself. What it costs instead:
   - **Scope extrusion comes back.** `let!` hoists a binding up to the nearest `reset`. If that `reset` sits outside a
     `fn` whose parameter the expression uses, the generated code is ill-scoped (05b "reset outside fn"). Opaque code
     guaranteed well-scoped output; `shift` breaks that guarantee. Placing the `reset` is now a correctness decision.
     The dynamic scope check (12) restores the guarantee for _finished_ code: the generator stops when the misplaced
     `reset` returns its ill-scoped result, and names the `shift` that carried `x` out of its binder. Without the
     check, that code would only fail when run.
   - **The same mechanism is also an optimization.** If the expression _doesn't_ use the parameter, hoisting it past
     the `fn` is loop-invariant code motion, for free (05b, last example).
   - **Dead bindings.** Let-insertion binds every operation eagerly. In 08b the derivative-only code still computes the
     unused value of `f` (`t_10`, `t_11`). Removing dead bindings needs either inspecting code, which isn't possible,
     or tracking usage in the generator.

   **`genlet` (13) gets the benefits without the costs.** A binding is data attached to the code that uses it, so:
   - **No CPS and no control effects.** `square` and `sfib` read as they did with `shift`, and 08b's user function `f`
     is unchanged. There is no `reset`.
   - **No scope extrusion.** A binding lands just inside the binder of any variable it mentions, even if its locus is
     further out. This is MetaOCaml's rule, and it makes 05b's misplaced `reset` impossible. Expressions that need no
     binder still float out (code motion).
   - **No dead bindings.** A binding only reaches the output if code that uses it does. 08b's derivative goes from 11
     `let`s to 5, and `sfib` loses its unused last sum. This needed no code inspection, only usage tracked on the code
     values.
   - **Shared bindings.** Two `genlet`s of identical code (for the same locus, in one top-level form) share one
     binding: ``(+ ~(genlet `(car xs)) ~(genlet `(car xs)))`` binds `(car xs)` once. Generated variables are fresh, so
     identical code means identical binders and the same value. That is common-subexpression elimination done by the
     system, while users still can't compare code. Like the rest of `genlet`, it assumes the expression is pure.
   - **No hoisting past a test.** "As far out as possible" would put `(car xs)` above the `(null? xs)` test that guards
     it, and the generated code would fail on `nil`. So an `if` (and each arm of `cond`, `and`, `or`) keeps a binding
     that only it uses, unless the binding names an explicit locus further out. A binding used in the test or in both
     branches runs on every path anyway, so it still floats. Bindings are data on the branch's code, so this needs one
     extra placement rule, not control-flow analysis.
   - **Branches don't decide alone.** When an `if` is built, a later use of the same binding (after the `if`, or in an
     enclosing test) may not exist yet. So a branch only marks its bindings as _candidates_ for a slot around it, and
     they are placed when they land. A binding that by then has a use outside every branch is computed once, where it
     would have landed anyway. One used only in branches goes into each of them, so it is never computed before its
     test. In 18 this removes a second read of `total` per match. Duplicating across branches is the safe choice:
     sharing would mean hoisting above a test that may guard the expression, as in
     `(if (and (pair? x) (> (car x) 0)) (car x) 0)`. `shift/reset` has the hoisting problem with a `reset` outside an
     `if`, and nothing fixes it there.

5. **Untyped staging has sharp edges.** Using a later-stage variable too early (09a), running open code (09b) and
   confusing levels (<code>``~~c</code> in 09h) are all caught only at run time, or show up as wrong behavior.
   MetaOCaml-style typing rules these out statically. Once you add mutable state, _scope extrusion_ (code escaping its
   binder through a reference) becomes possible, and preventing it in a typed system is still an open research problem.

   **The gradual level checker (11) gets most of the way there with little machinery.** It tracks each variable's
   binding level. Code types carry the set of enclosing-bracket variables the code is _known_ to mention. That set is a
   cheap stand-in for environment classifiers: `run` on code that mentions one is open code.
   - **What it catches:** all of 09a, 09b and 09h, the 07 bug (as "unbound variable x" in the helper), and arithmetic
     on a code value (a missing `~`).
   - **A real bug it found:** 05 and 05b generated calls to an undefined `expensive`. Nothing ever ran that code, so
     the run-time checks never noticed.
   - **No false positives** on any experiment.
   - **What it misses** comes from gradual typing: function parameters are unknown, so open code passed through a
     function isn't caught, and neither is code that is open on only one branch.
   - **It also missed scope extrusion via `shift` (05b, until 22b).** The checker doesn't know where `let!` will move a
     binding. Catching that statically needs classifiers that are _ordered_ by scope (refined environment classifiers),
     and those reject most useful let-insertion (see below).

   **The dynamic scope check (12) covers what the static checker can't.** (The points about `shift` and C4C below were
   measured before 22b deleted both; 12 now compares the eager check with no check.) It follows BER MetaOCaml
   (Kiselyov, FLOPS 2014), which dropped environment classifiers for a check like this, refined by Lee, Xie, Kiselyov
   and Yallop, "Handling Scope Checks" (POPL 2026):
   - **Scope is dynamic, not lexical.** A variable is in scope while its binder's body is being built, on the current
     stack. With `shift/reset` that means _deep_ binding: a fiber's scope is the scope where it was last resumed plus
     the binders it entered itself. A `shift` handler runs at its `reset`, outside any binder in the captured
     continuation. A simpler "alive until the body returns" flag would miss 05b, because the `fn` body is only
     suspended while the handler runs.
   - **Each code value carries its free variables**, so a check costs time in the number of free variables, not the
     size of the code. No measurable overhead on any experiment.
   - **What it catches:** the misplaced `reset`, a handler that discards `k` and returns open code, a closure that
     smuggles a bracket out of its binder, and `run` of open code. Each error names the variable and its binder in the
     generator source.
   - **Eager vs Cause-for-Concern.** BER's check is _eager_: code that leaves its binder's scope is an error at once,
     even if a continuation would have put it back. In the paper's Listing 10 the handler builds `(+ x 0)` outside
     `x`'s binder and hands it straight to `k`. The result is well scoped, but the eager check has already fired.
     Cause-for-Concern fixes this: `shift` _mutes_ the binders inside the continuation it captures. They are unmuted
     once control is back at the `reset`, where no captured continuation can restore them, and the `reset`'s result is
     checked then. On the paper's Listings 7–11 our two modes reproduce its expressiveness table exactly. Eager rejects
     10 and 11; C4C rejects only 11, which builds open code and then throws it away.
   - **The cost of C4C is a later error.** Eager stops at the `~c` inside `let!` that splices `(+ x 1)` outside its
     binder. C4C can only report when the `reset` returns, because until then `k` might still have put `x` back. It
     shows the whole ill-scoped result instead, and names the `shift` that carried `x` out.
   - **Multi-shot by replay avoids a hole.** With multi-shot continuations a binder can be re-entered inside itself,
     generating `(fn (x) (fn (x) …))` with the same name twice, which none of the dynamic checks catch (the paper's
     §4.5). That happens when the continuation is copied after its binder's fresh name was chosen. Replay re-runs the
     binder too, so each copy gets its own name: ``(reset `(fn (x) ~(shift k (k (k `1)))))`` gives
     `(fn (x_45) (fn (x_44) 1))` (16).

6. **Binding times are the programmer's job.** Nothing works out what is static. If you unroll over something that
   isn't really static, the generator loops forever. An offline partial evaluator would do this automatically, but
   would give up control and predictability.
7. **No reflection on the program itself.** "Deriving" needed the type or schema as a separate piece of data (10),
   because nothing in the language reads its own definitions. 19 needs its object program twice, once as data to
   compile and once written by hand to compare with, for the same reason. **24 retires the first half:** a declaration
   (`record`, `variant`) is a splice that keeps a descriptor at stage −1, and `derive-*` read it, so 10 now derives
   from the declaration itself. Function bodies are still not data, so 19 is unchanged.
8. **The language can't extend its own syntax.** Staging makes programs at run time. It can't define new forms. Every
   convenience a Lisp would add with a macro had to be written out by hand: `cddddr`, a five-argument `use` built from
   `nth`, `(cond ((eq? op 'scan) ...))` chains, and three nested `let`s over `cadr`/`caddr`/`cadddr` to take apart one
   node. A staged interpreter (19) is made of little else, so the language designer added list patterns, `case` and
   `apply` (sugar, expanded when read). With them, 18's engine generates exactly the same code with less text, and 19's
   interpreter and compiler read like any Lisp's. A user could not have done this. Staging makes programs fast; it
   can't make the language pleasanter to write.

   **23 retires this limit without a macro system.** A file is a bracket, so a stage −1 function (a splice, `def~`) can
   run while the file is built, and a splice argument is a syntax closure: data to look at, or code to build in its own
   scope. List patterns and `case` are now ordinary splices in `prelude.eb`, and 18 and 19 generate the same code in
   the same number of steps. A user can write the same things: 23 defines a `for` loop that can't capture the caller's
   names, and a `printf` that checks its format string while the file loads.

### Summary

Plain MSP covers most of what people use metaprogramming _for_ in performance work: specialization, compiling DSLs,
removing abstraction overhead, and code generation that follows the shape of known data. It's weak where the input to
the metaprogram is _syntax_ rather than _values_: syntax-inspecting macros, optimizing already-built code, and
reflection. You can often get around that by turning the task into non-standard interpretation over values (partially
static data, dual numbers, schemas as data), at the cost of boilerplate. Avoiding duplicated work used to cost CPS as
well. Delimited control removed that cost, but brought back the scoping hazards that opaque code otherwise rules out,
and needed threads and replay; a cheap dynamic check caught those hazards (12), and 22b deleted delimited control
again. Letting code values carry their pending bindings (13) does let-insertion with no effects at all, can't extrude,
doesn't speculate past a test, drops dead bindings, and generates mutually recursive groups of computed size. Two
narrow holes in opacity (14), computed binders and visible constants, remove the curried-function and tagging
workarounds without giving up hygiene or scope safety. Two case studies hold this up: a strymonas-style stream library
(17) fuses completely, including `zip` of nested streams, and a query compiler (18) optimises plans freely. Its
predicates can be optimised when given as data, or written once in tagless-final style and reified as data, but not
when written with brackets, since those can be run but not read, until 31 runs them under a builder that makes data. A
staged interpreter for a subset of the language itself (19) compiles a 16-function program to code as fast as
hand-written, and scales linearly to 256 functions. If-insertion needs the continuation once per branch, which an
explicit continuation gives at no extra cost (16). The cost of having only staging that the case studies felt most was
not expressiveness but syntax: nothing let a user add a form. 23 fixes that with the same machinery, by treating the
file itself as a bracket.

## Possible next steps

The open steps are rows of [docs/roadmap-usable.md](docs/roadmap-usable.md) §6.1; the finished ones, with their
results, are in [docs/roadmap-done.md](docs/roadmap-done.md). Of the ideas this list used to hold, the level checker
has grown into a type checker with inference (90, 118), and self-hosting is done (52–80). One is still open: going a
step past constants (14), to reveal whether code is a variable and test two variables for equality. That would allow
algebraic simplification such as `x - x = 0`, at the cost of exposing sharing.
