<!-- markdownlint-disable-file MD034 -->

# Staging with fewer brackets, and a surface syntax

Design note, 10 December 2026. A hypothesis, not a decision. It asks two questions:

1. Staged code written with brackets and escapes is hard to write and to read. How much of it can be written without
   them?
2. What could user-facing ellabella code look like, with a whitespace-delimited, C/Python-style syntax?

The answers are separable. The first is a change to the semantics of code values (§2–4), tried in S-expressions by
experiment 43 (§9–10). The second is a reader (§5), which the roadmap leaves for last ([roadmap §4](roadmap-usable.md),
"a later, optional bet").

## 1. Summary

- **A code value behaves like the value it stands for.** A primitive given code builds code, an `if` on code generates
  both branches, and a name bound to code is a `genlet`. These are the rules of λ↑↓ [AR18], with values converted to
  code automatically.
- **A function's signature says what is known when.** Parameters in square brackets are known now; parameters in
  parentheses are known later: `def power[n](x):`. A staged call produces one generated function for each distinct
  value of the bracketed arguments, as Zig instantiates a function once for each distinct set of `comptime` arguments
  [Zig]. That one rule gives unrolling, loops in generated code and termination.
- **Generation is pure.** A capability called while generating is generated, not performed. That makes memoising on the
  bracketed arguments sound, and it makes a staged program's effects happen when the unstaged program's would.
- **Splices are written the same way.** A splice receives its arguments as code and returns code, with no brackets
  needed for most of them.
- **Brackets remain**, as `` `(e) ``, `quote:` and `$e`, for the cases the rules don't cover (§3.5).
- **The surface syntax** is Python-shaped. Statements have one shape, `name args: block`, and each statement form is a
  splice. Expressions have a fixed grammar, and the only words the reader knows are `elif` and `else`.

## 2. Values and code: six rules

Today a code value is opaque data: most primitives reject it. The proposal is that **a code value stands for a value
known later**, and the language acts on it accordingly.

**R1. Operations.** A pure primitive given any code operand builds code. Values among its operands are made code by R5.
This applies to arithmetic, comparisons, predicates (`null?`, `pair?`), accessors and so on. Only `code?`, `run`,
`show`, `print` (outside generation) and the code primitives (`genlet` and the rest) see a code value as code.

**R2. Branches.** `if`, `and`, `or` and `match` on code generate every branch. Each branch's result is made code by R5.

**R3. Names.** While generating, a name bound to code, by `=` or as a parameter, is a `genlet` named after it. Work is
never duplicated. Unused bindings vanish, and branch-aware placement (13) decides where each binding lands. Code that
has an effect, or reads a kernel's variable, is bound by a `let` where it is instead, since a `genlet` would move it. A
`var`, a kernel's variable, is always code.

**R4. Calls.** A function with a `[]` group in its signature, `def power[n](x)`, is a **staged function** (the group
may be empty: `def len[](xs)`). A call of one is **staged** if one of its `()` arguments is code; any other call is
evaluated, as now. A staged call `f[k](args)` calls **the generated function for `(f, k)`**, made where the key is
first met. Inside it, the `[]` parameters are the values `k` and the `()` parameters are code (values made code by R5).
A call that meets its key again while it is being generated is recursion in the generated code; a generated function
that isn't recursive is inlined. A function without `[]` parameters, given code, is evaluated, with R1 and R2 inside
it: it is inlined.

**R5. Values made code.** Numbers, strings, symbols and booleans become literals. Lists and vectors are converted
element by element, a list as `(list …)`. Any other value is persisted, as now; a function that captures code can't be
made code yet (§10).

**R6. Purity.** While generating, an effect (`print`, `read-file`, `error`, the clocks) is not performed: a call to it
is generated, and a `do` keeps the code of each line before the last as a statement. `run` may be called while
generating only on code that holds no capability, which `code-authority` (26) can check (not implemented).

"While generating" means inside a staged call or a branch on code. R1, R2 and R5 apply everywhere; R3 and R6 only while
generating, so a generator written with brackets keeps its meaning. Experiment 43 found that §2's first version, which
staged every call with a code argument, made the `()` parameters of every hand-written generator code (§10).

There are also two entry points and one error:

- `f[k]`, with no parentheses, is the generated function for `(f, k)`, compiled. It is memoised, and across runs it can
  be cached (32).
- `f[k](values)`, with no code anywhere, calls `f[k]`, compiled (47). Inside `f`'s own erasure, and while generating,
  it is the erasure, so `power(13, 2)` runs no generated code at all.
- A `[]` argument that is itself code is an error naming the parameter: "n must be known now". A `[]` argument may be
  data or a function that contains or captures code. Such keys are compared by identity.

### 2.1 What the rules guarantee

- **The erasure is the specification.** Moving the `[]` arguments into the parentheses gives the unstaged program.
  Generated code computes what it computes, and by R6 its effects happen at the same time, at run time. The `eval`
  builder (31) is the erasure, and `--erase-check` compares the two on every `run`. The one difference is the one
  `genlet` already has: a binding nothing uses is dropped, so a trap the unstaged program would hit in dead code
  doesn't happen.
- **Termination.** Each key is generated once, and a call that meets its own key again becomes recursion in the
  generated code. Generation terminates if each function's `[]` arguments take finitely many values, and if the
  computation on values in every branch terminates. That includes branches the program would never take. This is the
  guarantee Zig and C++ templates give.
- **Code size is linear in the number of keys along one path.** A key met again while it is being generated reuses its
  function. A key met twice in separate places is generated twice, since a generated function is placed where it is
  first met, inside the scope of the code it captures (§10).
- **Memoising is sound** because generation is pure (R6): a key determines the generated function.

### 2.2 Why the rules apply everywhere

R1 and R2 could be limited to staged functions, for example by compiling their bodies differently. That would split
functions into two kinds. A helper written as an ordinary function, such as `square = fn(x): x * x` passed to a
generator, would fail when given code, and libraries would need two versions of everything. This is the "function
colouring" problem of `async`. Applying the rules everywhere avoids it, at a cost listed in §8.

## 3. Examples

### 3.1 Unrolling: experiment 01

```python
def power[n](x):
    if n == 0: 1
    elif n % 2 == 0:
        y = power[n // 2](x)
        y * y
    else:
        x * power[n - 1](x)

cube = power[3]     # generated and compiled, once
cube(5)             # 125
power(3, 5)         # the erasure, also 125
```

`n` is a value, so `if` picks a branch (R2 doesn't apply). `x` is code, so each `power[…](x)` is a staged call (R4).
Each key, 13, 12, 6 and so on, is used once and inlined. `y` is a `genlet` (R3), and `x * …` builds code (R1). The
result is the code 01's `spower` generates.

### 3.2 An interpreter becomes a compiler: experiment 02

```python
def calc[t](x):
    match t:
        lit(n): n
        arg(): x
        add(a, b): calc[a](x) + calc[b](x)
        mul(a, b): calc[a](x) * calc[b](x)

f = calc[parse("x * x + 1")]     # fn(x): x * x + 1
```

### 3.3 Loops in generated code

A `while` in the interpreted language becomes a loop with no extra notation:

```python
def exec[s](env):
    match s:
        assign(v, e): env.set(v, value[e](env))
        seq(a, b): exec[b](exec[a](env))
        loop(test, body):
            if value[test](env): exec[s](exec[body](env))
            else: env
```

`value[test](env)` is code, so the `if` generates both branches (R2). `exec[s]` then meets its own key `(exec, s)`
(R4), so the generated function for `s` is recursive: a loop. This is what Similix achieves with specialisation points
[Bon91]. Here it is the same rule as unrolling.

### 3.4 Kernels: experiment 36

```python
kernel map_into[f](xs: slice[i64], out: inout slice[i64]) -> i64:
    var i = 0
    while i < len(xs):
        out[i] = f(xs[i])
        i = i + 1
    len(xs)

squares_into = map_into[fn(x): x * x]
```

In a kernel, a `var` is always code: it is a variable of the kernel, not of the generator. `f(xs[i])` is a staged call
of the lambda, used once, so it is inlined: `t = xs[i]` then `out[i] = t * t`. An ordinary function `square` would work
as well as the lambda (§2.2).

### 3.5 What still needs brackets

The rules leave four things to explicit brackets:

- **Code from values without computing them**: `` `(e) ``, or `lift(v)`.
- **Choosing where bindings land**: `with_locus` (13).
- **More than two stages**: nested brackets (07).
- **Partially static data across a join or a recursive call.** R2 and R4 convert values to code where branches meet and
  at `()` parameters, so static structure in data is lost there. Carry it in `[]` parameters instead. For example,
  experiment 18's continuations become `fn[row](acc): …`, with the row of column codes known now. Where that doesn't
  fit, use 04's explicit partially static domain.

| form           | meaning                                   | today         |
| -------------- | ----------------------------------------- | ------------- |
| `` `(e) ``     | bracket, inline                           | `` `e ``      |
| `quote:` block | bracket, a block                          | `` `(do …) `` |
| `$e`, `$(e)`   | escape: run now, splice the code returned | `~e`          |
| `run(c)`       | execute a code value                      | `(run c)`     |

`$` replaces `~` because it already means "insert here" to most programmers: shell, JavaScript template literals, Julia
[Julia]. Under R1, `` `($x * $y) `` and `x * y` build the same code when `x` and `y` are code, so brackets are rarely
needed for arithmetic.

## 4. Splices

A splice runs while the file is built (stage −1). It receives its arguments as code and returns code, which replaces
the call. Unlike a staged function, it is always expanded in place and never shared: that is what makes its arguments
lazy. Its body follows R1 to R6 like any other code.

Each parameter of a splice has a kind:

| kind          | the splice receives                                                     |
| ------------- | ----------------------------------------------------------------------- |
| (none)        | the argument's code, built in the caller's scope                        |
| `block`       | the block's code                                                        |
| `block(x, …)` | a function from code to code: the block, with `x` bound to its argument |
| `name`        | the name written                                                        |
| `syntax`      | the syntax closure, to inspect: patterns, case keys, declarations       |

```python
splice unless(c, body: block):
    if not c: body else: nil

splice for(i in range(n), body: block(i)):     # in a kernel
    var k = 0
    limit = n
    while k < limit:
        body(k)
        k = k + 1
```

`unless` has no brackets: `test` is code, so `not test` is code (R1), and the `if` generates both branches (R2).
`block(i)` is higher-order abstract syntax. The block arrives as a function, and calling it with code binds `i` to that
code (R3), keeping the user's name: `i` is a parameter, so it means the name the caller wrote in `for j in range(n)`. A
parameter can be a pattern, as `i in range(n)` is. Hygiene needs no `binds` list, because a block sees only the names
its kind declares. That is today's `code-of s binds`, written as a type.

`let*`, `case`, `record` and `match` inspect patterns and keys, so they take `syntax` parameters and use `syntax-parts`
as now ([roadmap §1](roadmap-usable.md)).

A `syntax` parameter can also carry names the caller wrote inside a literal (96): `datum->syntax(s, 'x)` is `x` written
where `s` was, so `code_of` of it is the caller's `x`; `syntax_bound?(s)` asks whether that name means anything there;
and `syntax_error(s, msg)` is an error while building, at the call's line (`error` in a splice's body is code the
splice generates, R6). std.ella's `fmt("x = {x}")` and `regex("^a+$")` are built so.

At the top level, `$e` is the escape of the bracket a file is: it runs `e` while the file is built. A line that is only
`$e` is that escape; in any other top-level form (`x = $e`, `def f(x): x + $k`, `print($e)`) the reader quotes the
form, as S-expressions write ``~`(def x ~e)``, so its `$` runs while the file is built and the form gets the code it
returns. Such code may read files in its own package (26). A function with `[]` parameters can't be quoted so: name the
value first (`k = $e`). A decorator `@d(a)` before a declaration of `x` is the declaration followed by the splice call
`d(a, x)`, made once `x` is declared, so `derive` can read its descriptor (45). Before a `def`, it is `d(a, def)`
instead: the splice is given the def, and the code it returns is defined in its place (98: std.ella's `@memo`). A `$`,
like a splice's body, sees the file's imports (95: `six = $lift(sum([1, 2, 3]))` under `import "std.ella" sum`), from
the library's instance for stage −1, made when first used; the file's own definitions exist only when it runs, so a `$`
can't call them. `import static` is `import~`, for names only the build uses.

## 5. The surface syntax

**Statements** have one shape: `name expr … [: block]`. A statement whose first word is a splice name is a splice call.
The reader needs no keyword list, because a splice name can't be rebound as a variable where it is visible
([roadmap §7](roadmap-usable.md)). The exceptions are `elif` and `else`: a line starting with one of them continues the
statement before it. Rhombus uses `|` alternatives for this instead [FAA+23]. Two fixed words are simpler, and they are
the words Python programmers expect.

**Expressions** have a fixed grammar, with Python's precedence table: `+ - * / // % == != < <= > >= and or not in ..`,
plus `+% -% *%` and `a: b` (an annotation, in parameter lists). Users can't define operators, so the reader parses
expressions completely and splices receive them parsed. This avoids Rhombus's enforestation step.

**The other rules:**

- `f(x)` is a call. Juxtaposition never means application: it only separates a statement's arguments.
- `x = e` binds a new immutable name for the rest of the block. Binding the same name twice in one block is an error,
  so `=` never looks like mutation. `x = e` on a `var` is assignment, in a kernel and, since 153, in a function.
- Blocks are expressions, and the last line is the value. There is no `return`.
- `fn(x): e` is a lambda, on one line, and so is `x => e` (84). A multi-line function is a local `def`, or `fn(x):` and
  a block.
- `xs[i]` and `power[3]` share a notation, and the value decides: a vector is indexed and a staged function is
  specialised. Python does the same with `xs[0]` and `list[int]`.
- `#` starts a comment, `'oslo` is a symbol, `[1, 2]` a list, `a . b` a pair and `{"x": 1}` a map (84).
- Wherever a name is bound, a pattern may be: `[a, ..rest] = xs`, `def area({"w": w, "h": h})`, `k . v => v` (84).
- `x >>> f >>> g(it)` is a pipeline (85), and `it` the value inside a step.
- `1..4` is the list `[1, 2, 3]` and `1..=4` is `[1, 2, 3, 4]` (86).
- `for x in xs: body` runs `body` for each `x`, for its effects; `x` may be a pattern (87).
- `for x in xs, acc = 0: acc + x` builds a value: the body's value is the accumulator's next (88); so does `while`.
- `x in xs`, `a ** b`, `f"{x:8}"`, `[e for x in xs if c]`, `def f(x, y = 2)` and `s[0..2]` are what they are in Python,
  with a range for its slices (151). There is no `a if c else b`: `if c: a else: b` is an expression.

```python
@derive(eq, show)
record point(x: int, y: int)

variant term:
    lit(n: int)
    arg()
    add(a: term, b: term)
    mul(a: term, b: term)

import "lib/streams.eb" s_map s_fold
export calc
```

### 5.1 The reader (44)

The reader is an eb program, [lib/surface.eb](../lib/surface.eb). The command line reads a `.ella` file with it, and
everything after reading is shared with S-expression files. It has three layers:

1. **Tokens.** Indentation becomes INDENT and DEDENT tokens, as in Python, and line breaks inside `(` and `[` don't
   count, except in a block there (47b, below). A tab is an error.
2. **Groups and blocks.** A line is a group, `:` at its end opens a block, and `elif`/`else` continue an `if`. This is
   shrubbery's layer [FAA+23] without its alternatives.
3. **Expressions** with a fixed precedence table, parsed completely, as Elixir and Julia do. There is no enforestation.

Every statement maps to an S-expression the same way:

| surface                               | S-expression                                 |
| ------------------------------------- | -------------------------------------------- |
| `h a b`                               | `(h a b)`, `h` a splice or Core form         |
| `h a: block`                          | `(h a (%block line …))`                      |
| `h a: e` (one line)                   | `(h a e)`                                    |
| `e: block`, `e` one expression        | `(e (%block …))`: a clause                   |
| `f(a, b)`, `f[k](x)`, `e[k]`          | `(f a b)`, `(f [k] x)`, `(index e k)`        |
| `x = e`, `var x = e`                  | `(%= x e)`, `(var x e)`                      |
| `x = e`, `x` a `var` of a block above | `(set! x e)`                                 |
| `a[i, j] = e`, `a` such a `var` (153) | `(set! a (var-array-put! a e i j))`          |
| `if c: a elif d: b else: e`           | `(if c a (if d b e))`                        |
| `fn(x): e`; `f(a) fn(x):` + block     | `(fn (x) e)`; `(f a (fn (x) …))`             |
| `a: b` in parentheses                 | `(a b)`: a field, a pattern                  |
| `` `(e) ``, `quote:`, `$e`            | `` `e ``, `` `(do …) ``, `~e`                |
| `'x`, `'+`, `'(a b)`, `[a, b]`        | `'x`, `'+`, `'(a b)`, `(list a b)`           |
| `a . b`, `[a, ..r]`, `{"k": v}` (84)  | `(cons a b)`, `(cons a r)`, `(%map ("k" v))` |
| `x => e`, `(x, y) => e` (84)          | `(fn (x) e)`, `(fn (x y) e)`                 |
| `x >>> f >>> g(it)` (85)              | `(%pipe x f (g %it))`                        |
| `a..b`, `a..=b` (86)                  | `(range a b)`, `(range a (+ b 1))`           |
| `for x in xs: body` (87)              | `(for (in x xs) body)`                       |
| `for x in xs, a = e: body` (88)       | `(for (in x xs) (%acc a e) body)`            |
| `while c, a = e: body` (88)           | `(%while c (%acc a e) body)`                 |
| `x in xs`, `x not in xs` (151)        | `(in x xs)`, `(not (in x xs))`               |
| `f"{x} b"` (151)                      | `(string-append (%text x) " b")`             |
| `[e for x in xs]` (151)               | `(map (fn (x) e) xs)`                        |
| `(+)`, `(=)`                          | the functions `+` and `=`                    |
| `x = e` at the top of a file          | `(def x e)`                                  |
| `x = $e`, any top-level form with `$` | ``~`(def x ~e)``: the form, quoted           |

**Blocks** need care. The reader can't tell a block of statements, such as the body of `def` or `if`, from a block of
clauses, such as the arms of `case`. Rhombus has `|` alternatives for this [FAA+23]. Here a block stays one node,
`%block`, and whatever receives it decides:

- In expression position, `%block` is a splice in `prelude.eb`. `x = e` and `var x = e` become nested `let`s, the last
  line is the value, and a name bound twice in one block is an error.
- A splice that takes clauses unwraps the block with `clauses-of`: `case`, `match` and `variant` do. `case` also
  accepts a key alone, `scan: …`.
- Whether `x = e` assigns a `var` is lexical, and a `while` body is a block of its own. So the reader resolves it in
  one pass, turning `x = e` into `(set! x e)` where `x` is a `var` of an enclosing block.

**A statement can't be a call.** `h a b` is read as a statement and marked as one. Building it is an error unless `h`
is a splice or a Core form: "print isn't a splice … a call is written print(...)".

**The words** the reader knows are `if`, `elif`, `else`, `fn`, `var`, `quote`, `it` (85), `inspect`, `and`, `or`,
`not`, `true`, `false` and `nil`. The first version of this section claimed only `elif` and `else`: the expression
grammar needs the others.

**Names** map `_` to `-`, so `vector_ref` is `vector-ref` and modules in either syntax import each other; `?` and `!`
may end a name. `==` is `equal?`. eb's numeric `=` is written `(=)` as a function and has no infix form. A trailing
lambda, `f(a) fn(x):` followed by a block, is the last argument of the call, as in Kotlin and Scala 3 [SIP-44]. So is
the call's in `$f(a) fn(x):` (47b).

**Numbers** (80) are integers, `42`, or floats: a `.` followed by digits, an exponent or both, `1.5`, `2.5e-3`, `1e10`.
`0xff` and `0b1010` are integers too, written in hexadecimal and in binary (133c); they print in decimal. `-1.5` is
unary minus on `1.5`, read as the literal. An integer and a float don't mix, so `x + 1` on a float is an error and
`x + 1.0` isn't. The infinities and NaN have no surface literal; they print as `+inf.0`, `-inf.0` and `+nan.0`, as the
S-expression reader reads them.

**A block in brackets** (47b). A line inside `(` or `[` that ends with `:`, followed by a line indented past the
enclosing block, opens a block, as it would outside brackets: a lambda passed in the middle of a call, a bracket of
several lines, or a trailing lambda inside either. Inside it, line breaks count again. It ends at a line dedented past
it, or at the `)`, `]` or `,` that ends the brackets' item, and then line breaks don't count again:

```python
add_code = `(fn(a, b, out):
    $guard_longer(`(b), `(a)) fn(to_b):
        fold_index(`(a), `(0)) fn(acc, p):
            `($acc + $at(`(b), to_b(p))))

s_fold(fn(acc, i):
        left = at_offset(`(a), i, -1)
        `($acc + $left)
    , `(0), is)
```

A `:` at the end of a line in brackets followed by a line no further in is what it was, and the brackets go on. Until
47b, a lambda anywhere but last in a call was on one line or a local `def`, and the lines of a block in brackets ran
together.

`f[k](values)` calls the compiled `f[k]` (§2, since 47). In 44 it was the erasure, so 44 names the compiled query
first: `q = query[p]`.

Since 47: a binding is `(%= x e)`, so `(=)(a, b)`, eb's numeric `=` called as a function, is never read as one. `x = e`
on a branch's one line, as in `if c: n = n + 1`, assigns the var `n`, and is an error if `n` isn't a var.
`vector->list` is a name, since `->` followed by a letter continues one.

Since 47b, no name the standard library exports needs a spelling the reader lacks: `at+`, `set-at+!` and `str=?` are
`at-offset`, `set-at-offset!` and `str-equal?`. A quoted name may start with `%`, as `'%block` (the printer prints such
a symbol so); until then `'%` was an operator's name.

### 5.2 The printer (46)

`surface_show(v)` prints a value as the reader reads it; since 152 so do `print` and `show` in a `.ella` program. It
prints code as the surface syntax and other values as expressions that make them (`[1, 'a, "s"]`, `vector(…)`,
`make_point(1, 2)`). The printer of code is an eb program, [lib/surface-print.eb](../lib/surface-print.eb), and of
values lib/code.eb's `write-value`. Only its text comes back to the program: the primitive passes it the code's
canonical form, so code stays opaque, and `code?` is still the only question a program can ask of it. It has three
passes:

1. **Blocks.** Generated code nests `let`s inside expressions, as in `(* x (let y … ))`, and the surface syntax has no
   inline `let`. Such a `let` becomes statements before the expression. Any operand it would move past, unless that
   operand is a variable or a constant, is bound to a temporary first, so everything runs in the order it did. An `if`
   or `fn` that needs lines of its own, as an operand, is bound to a temporary too.
2. **Names.** A generated name prints as the name it was generated from: `x`, not `x_1`. When several share one, they
   print as `y`, `y2`, `y3` in the order they are printed. The reader drops a hint's digits, so text read back numbers
   the same way.
3. **Lines.** Each statement goes on its own line, with blocks after `:`. An `if`, `fn` or `def` stays on one line when
   it fits in 78 columns. A `let` whose body assigns its name prints as `var`. A `cond` prints as `if`/`elif`/`else`.

## 6. Why this fits ellabella

- **Immutable stage 0** ([roadmap §8](roadmap-usable.md)) makes R2 sound: generating both branches changes nothing.
- **`genlet` with branch-aware placement** (13) makes R3 safe and gives R4 its generated functions (`mkgenlet`, already
  memoised on a key).
- **Cross-stage persistence** makes R5 total.
- **The erasure** (31) is the specification, and is already tested.
- **Deterministic stage −1** ([roadmap idea D](roadmap-usable.md)) is R6 applied to the file's build; R6 extends it to
  all generation.

## 7. Prior art, and what is new

- **λ↑↓ and Pink** [AR18] are the closest. Their elimination forms are overloaded, deciding "based on whether their
  arguments are code values or not". `If` on code reifies both branches, and `Lift` of a function makes a λ-abstraction
  by two-level η-expansion. λ↑↓ needs no type system. It treats mixed code and values as an error, noting that
  automatic conversion "would be conceivable". R1 to R3 and R5 are λ↑↓ with that conversion, and with `genlet`
  placement instead of let-insertion in A-normal form. Ofenbeck et al. call writing one function for both stages _stage
  polymorphism_ [ORP17].
- **Signatures that fix binding times.** Zig's `comptime` parameters: a function is instantiated once for each distinct
  set of comptime arguments, which is R4 [Zig]. Mojo writes compile-time parameters in square brackets,
  `def multiplier[factor: Int](x: Int) -> Int` [Mojo]. Triton's `tl.constexpr` compiles one kernel for each set of
  constant values [Triton]. JAX has `static_argnums` [JAX], and AnyDSL has `@(?n)` filters [LBH+18].
- **Specialisation with memoisation, without types.** Similix [Bon91].
- **Both branches of an `if` on a later value, in a dynamic language.** AutoGraph rewrites Python control flow on
  tensors into graph operations [MDV+19]. BuildIt does the same for `dyn_var` conditions in C++ [BA21].
- **Quotation in a non-Lisp syntax.** Converge, with Python-like syntax and compile-time splices [Tra05]; Julia
  [Julia]; Terra [DHA+13]; Nim [Nim].
- **The reader.** Rhombus's shrubbery notation [FAA+23].

Little of the mechanism is new. What is new is the combination: λ↑↓'s rules with Zig's signatures in a dynamically
typed language, hygienic placement instead of ANF, generation made pure by the capability rule, and the same code going
to C kernels.

## 8. Costs, risks and open questions

- **R1 changes what existing generators mean.** A generator that tests "code or nil" with a generic predicate now
  builds code instead. For example, in ``(if (null? b) a `(or ~a ~b))`` ([prelude.eb:72](../prelude.eb#L72)), `b` is
  nil or code. Under R1, when `b` is code the test becomes part of the generated code. The result is still correct but
  worse. Such tests become `code?`. Experiment 43 should count them.
- **`--compile` and the frozen Python back end.** R1 can be added to `Code` through Python's operator methods, but R2
  can't: a compiled `if` is a Python `if`. Either `pygen` compiles `if` with one extra check, against the freeze, or
  the new semantics run interpreted only. This needs a decision.
- **Binding times are dynamic.** `check`'s levels describe brackets, not R1, so they can't shade "later" expressions. A
  small dataflow analysis from the `()` parameters of each staged function can, conservatively.
- **Generation runs every branch** that depends on code, including ones the program never takes. A computation on
  values that diverges in such a branch makes generation diverge.
- **Static structure is lost at joins and `()` parameters** (§3.5). An alternative was considered: let `()` arguments
  keep their values and convert them only when a function meets its own key. That keeps more static information in
  calls such as `nth(xs, 2)`. But it makes binding times depend on the caller, and it unrolls one iteration of every
  recursive function. The signature rule is simpler to explain.
- **Inlining "used in one place"** is new work in placement. `genlet` already drops bindings used nowhere.
- **Speed of generation.** R1 sits on the slow path of each primitive, where it would otherwise raise a type error, so
  it costs nothing on values. R2 adds a check to each `if`. Kernels contain no code values, so they don't pay it.
- **The reader is real work.** Rhombus took years. Splices written with `syntax-parts` carry over; those that match on
  `syntax->datum` don't.

## 9. Next step: experiment 43

Implement R1 to R6 in the interpreter, with `[]` parameters written as `(def (power [n] x) …)` or similar. This is a
semantic change, so it belongs in `interp` and `prims`, with `mkgenlet` for R4.

**Acceptance test:**

- `power[13]` generates 01's code, up to where the lets are placed.
- `calc[t]` matches a hand-staged `calc`.
- The `exec` of §3.3, specialised to a program with a loop, generates a loop.
- `map_into[(fn (x) (* x x))]` generates 36's `squares-into`. An ordinary `square` function passed instead gives the
  same kernel.
- 18's query compiler, rewritten with `[]` parameters, generates the same code as the hand-staged version.
- `--erase-check` passes on all of them, and a `print` inside a staged function runs at run time, not while generating.
- Every existing experiment still passes, with a count of the generators that had to change their tests to `code?`.

## 10. Result of experiment 43

Implemented in the prototype's `later.py` (deleted since; `git show 71afd38:src/ellabella2/later.py`), in
S-expressions: `(def (power [n] x) …)` defines a staged function. `[a b]` reads as `([] a b)`, so `(power [13])` is
`power[13]`, and `(generated power 13)` is its code. Every acceptance test passes, with no brackets in the staged
functions:

| test                           | result                                                                                                |
| ------------------------------ | ----------------------------------------------------------------------------------------------------- |
| `power[13]`                    | 01's code, exactly                                                                                    |
| `calc[x * x + 1]`              | the hand-staged code, exactly                                                                         |
| `exec[s]` of a loop (§3.3)     | a `letrec` loop                                                                                       |
| `map_into[fn(x): x * x]`       | 36's `squares-into` but for one `let` (the element is read once); a plain `square` gives the same     |
| 18 rewritten                   | the optimised query: its code but for one `let`; unoptimised: 38% fewer steps (see below)             |
| `--erase-check`                | 17 runs, 21 calls compared, 0 mismatches                                                              |
| a `print` in a staged function | generated: it runs when the function is called                                                        |
| existing experiments           | all pass; 2 generators changed to `code?`, found by logging R1 and R2 outside generation in every run |

The two generators: `prelude.eb`'s `case-test` (correct, but its code had become exponential in the number of keys) and
`lib/slices.eb`'s `vector-list` (it diverged). Experiment 09's demonstration that `eq?` can't compare code now builds
code instead.

The rules as implemented differ from §2 in five ways:

- **R4 applies only to functions with a `[]` group.** The group may be empty: `(def (len [] xs) …)`. Applied to every
  call with a code argument, as §2 has it, R4 makes the `()` parameters code. Then `spower`'s `n` is code, and every
  generator written with brackets breaks: the risk §8 missed. An ordinary function given code is evaluated, i.e.
  inlined, with R1 and R2 applying inside it, so §2.2's `square` still works. One that recurses on code doesn't end.
  Generation stops after 150 nested branches on code with a message asking for `[]`.
- **A generated function is made where its key is first met.** There is no table for the whole generation: in 18, a
  continuation captures the outer loop's row, so the inner loop's function must be inside the outer one. A call that
  meets its key again while it is being generated is recursion; a function that turns out not to be recursive is
  inlined. A key met twice, not nested, is generated twice, so §2.1's linear bound holds only along one path.
- **R3 has exceptions.** Code that has an effect, or reads a kernel's variable, is bound by a `let` where it is, since
  a `genlet` would move it (out of a `while` loop, for example). A `let` whose body `set!`s the name binds a kernel's
  variable, which is always code. R3 and R6 apply only while generating, inside a staged call or a branch on code.
  Elsewhere a generator's `let` and `print` mean what they did. `error` counts as an effect.
- **Loop-invariant bindings.** A binding used only inside a recursive generated function, and not depending on its
  parameters, lands around its `letrec`, not in a branch inside the loop. Branch-aware placement (13) would otherwise
  put 18's index build inside the scan loop. The rule also moves 18's reads of the outer row out of the inner loop,
  which 18's hand-staged code repeats per inner row: 254,592 steps fall to 156,907 for the unoptimised query, and
  71,334 to 65,854 with generator filters.
- **A call meant for run time still needs a bracket.** Given code, an ordinary function is inlined, so
  `` `(build-index ~rows ~i) `` stays a bracket in 18's rewrite. A form for "call this later" is the obvious addition.
  None was needed for the other tests.

R5 turns a list holding code into `(list …)`. R6's restriction on `run` during generation is not implemented. Under
`--compile` the rules run interpreted: a compiled function given code, or called while generating, runs its source
instead, and PyGen is unchanged. A compiled function that is handed code inside a list by a generator written with
brackets behaves as before. The level checker accepts `set!` and `while` in a function with `[]` parameters.

## 11. Result of experiment 44

[44-surface-syntax.ella](../experiments/44-surface-syntax.ella) is 43 in the surface syntax: `power`, `calc`, the
statement interpreter, `map_into` and 18's rewritten query compiler. Each generates exactly the code its S-expression
twin in 43 does, which the experiment checks against 43's golden output. Errors name the surface line: an unclosed
bracket, an indentation that matches no block, a tab, and a statement whose head isn't a splice.

The reader is about 390 lines of eb. It reads 44's 7 KB in 0.9 s interpreted and 0.23 s with `--compile`, about 130 µs
a byte. That is fine for programs of this size; the generation cache (32) could keep reads too.

What the S-expression side needed: `%block` and `clauses-of` in `prelude.eb`, `case` keys written alone, an `index`
primitive for `e[k]`, a `Statement` form, `.ella` dispatch in `read_forms`, and the test harnesses finding `.ella`
files.

Left for 45 and 46 (both done: §12, §13): splices written in the surface syntax with §4's parameter kinds, decorators
and `import static`; `record` and `variant` declarations (`record point(x: num, y: num)` reads as
`(record (point (x num) (y num)))`, which `record` doesn't accept yet); destructuring with `=`; and a printer that
shows generated code in the surface syntax. Generated code still prints as S-expressions. A nested inline `if` without
an `else` takes the next line's `else`, the dangling `else` Python avoids by not allowing one compound statement inside
another on one line.

## 12. Result of experiment 45

[45-surface-splices.ella](../experiments/45-surface-splices.ella) defines splices in the surface syntax, in itself and
in a module, [45/loops.ella](../experiments/45/loops.ella). `splice name(p, …): body` reads as
`(def~ (name . %args) (splice-args 'name '(spec …) %args (fn (x …) body)))`. `splice-args`, in `prelude.eb`, matches
the arguments to the parameters' kinds and patterns. One primitive, `splice-generate`, then runs the body while
generating, with each parameter bound to its argument's code as it is. A genlet there would move an argument out of the
branch that uses it, and a splice's arguments must stay lazy.

- `unless` generates exactly the `if` written by hand.
- `kfor i in range(n): …` (`for` until 87, when the prelude got its own `for`; `kfor` since 88, when `for` became a
  keyword), used in a staged kernel, is a `while` loop with the bound read once, outside it. The kernel compiles to C
  and agrees with stage 0. A caller's `k` and `limit` stay its own, and nested `kfor`s get a counter each.
- `unroll` reads its count from the source (`syntax`) and recurses while the file is built. `block(i)` given a constant
  puts it in place.
- `sum_for` calls 17's streams, imported with `import static`, and builds 25's fused loop. The streams run while
  generating, so R3 binds their code parameters: the loop gains two `let`s, correct but noisier than 25's.
- `trace` (a `syntax` parameter) and `ensure` (a `name` parameter) generate a `print` and an `error` (R6). A splice
  body may name an effect it generates only if its module could name that effect at stage 0 (26): a library splice
  can't generate `print`.
- `@derive(eq, show)` on a `record` and `@derive(eq, show, validate)` on a `variant` work, and so does `match` over the
  variant.
- Misuse is reported against the splice: a pattern that doesn't match, a name that isn't one, the wrong number of
  arguments.

Python gained about 150 lines: the two primitives, generated effects, and `code_of` building with generating off, so a
prelude splice inside a block keeps its build-time meaning. A splice's `def~` isn't compiled under `--compile`, so its
body keeps its source. `check` reads `.ella` source when given a `.ella` name. The reader gained `@`, `in`, `splice`,
`import static`, and a local `def`, which is a `letrec` around the lines after it. (Since 74, local `def`s in a row are
one `letrec`, so they may call each other; since 75 a local `def f[k](x)` is a staged function, as at the top level.)

Found on the way:

- Defining a splice named after a primitive shadows it silently. The first version of `ensure` was called `check` and
  captured the `check` primitive, as 44's `exec` captured 18's. Redefinition should be an error (fixed in 47).
- Names containing `->` (`vector->list`, `string->symbol`) can't be written in the surface syntax, because `->` is an
  operator. They need a rule, such as `vector_to_list`, or aliases. (Fixed in 47.)
- A splice library's `.ella` modules can't sit beside the experiments, which the harnesses run, so they live in
  `experiments/45/`.

Left for 46: a printer for the surface syntax. `trace` shows `(* a a)`, and generated code is still printed as
S-expressions.

## 13. Result of experiment 46

[46-surface-printer.ella](../experiments/46-surface-printer.ella) prints twelve programs that 43 to 45 generate in the
surface syntax, reads each text back with `source_code` (a bracket built from source), and prints it again. Eleven of
them print the same text again (the twelfth is refused; see below), and all compute the same as the code they were
printed from: run at stage 0, compiled to C for the kernels, and checked against 18's expected rows for the queries.
`power[13]` is:

```python
fn(x):
    y = x * 1
    y2 = x * (y * y)
    y3 = y2 * y2
    x * (y3 * y3)
```

The interpreter loop prints as a local `def`, the kernels as `var` and `while`, and the optimised query as two nested
`def`s with the index built once, outside them. The printer is about 380 lines of eb, and the experiment runs in 5 s.

What printing showed:

- **Printed code doesn't carry its authority.** `sum_for` generates a call of `unchecked_add`, which only `lib/` may
  name (42). The text prints, but reading it back in the program is refused. A generated program is trusted because of
  where it came from, and text doesn't record that.
- **Reading back isn't the identity on Core.** Temporaries add `let`s, and a `cond` comes back as nested `if`s.
  Printing again gives the same text, and the code computes the same, but the comparison is of text, not of Core.
- **eb's `=` has no infix form**, so numeric equality prints as `(=)(t, t3)` (since 47, as `t == t3`). Making `==` mean
  `=` on numbers would read better.
- **Functions don't print as expressions:** `(+)` prints as `#<prim>`.
- **Not every program can be printed yet.** A `while` test or the second operand of `and`/`or` that binds a name can't
  be: hoisting it would change when it runs. None of 43 to 45's programs has one.

## 14. Result of experiment 47

[47-surface-fixes.ella](../experiments/47-surface-fixes.ella) fixes what 44 to 46 found.

- **A module defines a name once.** A second definition in a program's own source is an error naming the first, and so
  is a splice named after a function the module can see. An experiment a program loads may still redefine what an
  earlier load defined, since each is a whole program loaded to reuse it: 21 loads 02 and then 19, which both define
  `prog`. The check found two more cases. 43 defined `q-gen2` as the query compiled from 18's plan of the same name,
  which worked only because of evaluation order. 22 redefined `field` on purpose, to show a fix. Both now use new
  names. `check` is still a sandbox: its source may define the module's names over.
- **`vector->list` is a name** in the surface syntax, and prints as one.
- **`f[k](x)` calls the compiled `f[k]`.** 44 had to write `q = query[p]` first; `query[q](orders, customers)` now
  works and agrees with 18.
- **`==` works in a kernel.** The C back end compiles `equal?` on integers, bools and bytes to C's `==`. An `if` used
  as a statement there is C's `if`, so its branches need no common type and one may be `nil`:
  `if xs[i] == 0: n = n + 1` compiles. 41's formatting kernel changes from `?:` to an `if`, and computes the same.
- **A silent bug, found on the way.** `if c: n = n + 1` read as `(if c (= n (+ n 1)))`, a numeric comparison, because
  only a block's own lines resolved `x = e`. A binding is now `(%= x e)`, which nothing else makes, and the reader
  resolves it wherever it is.
- **The printer shows numeric `=` as `==`.** Read back, it is `equal?`. That is the same on numbers and in C, so
  printing stays a fixed point.
- **The reader and printer always run compiled** (PyGen), as data-in, data-out programs. Reading 44's 7 KB takes 0.29
  s, down from 0.9 s, about 40 µs a byte.

One finding stays as it is, by design: **printed code doesn't carry its authority.** Text records no provenance, so
code read from it has the authority of the module that reads it. A program that reads back a library's generated text
can't name what only the library may name (`unchecked_add`). That is the rule working.

## 15. Patterns (84)

Until 84 the surface syntax couldn't take a value apart. Now a pair is `a . b` (`(cons a b)`, right-associative, so
`a . b . nil` is `[a, b]`), a map is `{"x": 1, "y": 2}`, and `x => e` is a one-expression lambda (`(a, b) => e`,
`() => e`). The spaces around `.` matter: `a . b` is a pair, `a.b` is kept for a record's field, and `a .b` is an
error. `.` binds below `+` and above the comparisons.

Wherever a name is bound, in `x = e` (at the top of a file too), `fn` and `def` parameters and `x => e`, a pattern may
be:

| pattern                            | matches                                                |
| ---------------------------------- | ------------------------------------------------------ |
| `x`, `_`                           | anything, named or ignored                             |
| `1`, `"s"`, `'k`, `nil`            | a value `equal?` to the literal                        |
| `a . b`                            | a pair                                                 |
| `[a, b]`                           | a list of exactly two                                  |
| `[a, ..rest]`, `[a, ..]`           | a list of at least one, the rest named or ignored      |
| `[a, .., y, z]`                    | a list of at least three: the first and the last two   |
| `{"x": v}`                         | a map with exactly the key `"x"`                       |
| `{"x": v, ..}`, `{"x": v, ..rest}` | a map with that key and maybe others, the others named |

A pattern is read as the expression it looks like (a cover grammar, as JavaScript's destructuring is), and prelude.eb's
`%let-pattern` takes the value apart: the reader makes a parameter that is a pattern a name, `%pN`, and its body
`(%let-pattern pattern %pN body)`. A value that doesn't match is an error naming the pattern and the value,
`[a, b] doesn't match [1, 2, 3]`, at the pattern's line: the reader hands the splice an `(error …)` form at that line,
and the splice makes its error from it. A map pattern's keys are literals. Forms that only patterns have (`[a, .., z]`,
`{k: v, ..}`) and a lambda's `(a, b)` are errors as values. Records and variants are left for later.
[84-patterns.ella](../experiments/84-patterns.ella) is the acceptance test.

## 16. Pipelines (85)

`x >>> step >>> …` passes a value through steps, top to bottom, and a line that starts with `>>>` continues the
expression above:

```python
p = "day01.txt"
    >>> read_file
    >>> split_lines
    >>> map(parse_float)         # a call: the value is its last argument
    >>> take(it, 3)              # it: the value, wherever it is written
    >>> map(k . _ => k)          # a lambda with a pattern takes it apart
    >>> product
```

A step that is a name or a lambda is called on the value; a step that says `it` has the value there, wherever it is
(even inside a lambda, `map(x => x + car(it), it)`); any other call gets it as its last argument, which suits
`map(f, xs)`, `filter`, `sort`. `it` is reserved: binding it is an error, and so is using it outside a pipeline. With
no value first, `>>> f >>> g` is a function (left-to-right composition): `parse = >>> split_lines >>> map(…)`. `>>>`
binds lowest, below `=>`, so a step may be a comparison or a lambda, and a pipeline inside a comparison needs
parentheses: `assert (xs >>> sum) == 10`.

The reader makes `(%pipe x step …)`, and prelude.eb's `%pipe` rewrites it while the file is built: each value is bound
(a `let`) before its step, so stages run in order, and what runs is those bindings and calls.

`inspect(a, …, x)` prints its arguments and is `x`, its last: `>>> inspect` prints the value on its way and
`>>> inspect("parsed:")` the label first (a call gets the value last), and either passes the value on. `print` is an
effect, which the prelude can't name, so the reader passes the program's: `inspect(…)` reads as `(%inspect print …)`,
and `inspect`, like `it`, is reserved.

`assert e` (85) is nothing if `e` holds and otherwise an error at its line, with `e`'s text and, for a comparison, both
sides: `assert failed: 2 + 2 == 5: the sides are (4 5)`. [85-pipelines.ella](../experiments/85-pipelines.ella) is the
acceptance test; its last section is Advent of Code's day 1 as a pipeline.

## 17. Ranges (86)

`a..b` is the list of integers from `a` up to `b`, without it, and `a..=b` the list up to `b`, with it: `1..4` is
`[1, 2, 3]`, `1..=4` is `[1, 2, 3, 4]`, and a range from `a` to anything not above it is `nil`. The reader makes
`(range a b)` or `(range a (+ b 1))`. `..` binds below `+` and `-`, so `0..n + 1` is `range(0, n + 1)`, and above `.`
and the comparisons; ranges don't chain. `a..b by c` (139c) goes by steps of `c`: `0..10 by 4` is `(0 4 8)`, and
`10..0 by -5` goes down, `(10 5)`. In `[ ]` it takes every `c`th place of an array's axis, a string or a vector, and
`c` is 1 or more. `1..3` lexes as `1`, `..`, `3`, since a float needs a digit after its point. In `[ ]` and `{ }` an
item that starts with `..` is still a pattern's rest (84): `[first, ..rest] = 1..=4`.
[86-ranges.ella](../experiments/86-ranges.ella) is the acceptance test.

## 18. For loops (87)

```python
for i in 1..=10: print(i)
for k . v in map_entries(m):
    print(k, v)
for [a, b] in pairs: print(a + b)
```

`for x in xs: body` runs `body` once for each `x` of the list `xs`, in order, for its effects; its value is `nil`. `x`
may be a pattern (84), and a value that doesn't match is an error at the `for`'s line. `for` is a prelude splice:
`(for (in x xs) body)` becomes a `letrec` of its own, a tail call per element, with `body` a function of `x`; the
reader makes a pattern `x` the name `%p1` and takes it apart in `body`. Until 153 a body couldn't change a `var` (that
was a kernel's loop, 45's); to build a value there is also `map`, `filter`, `foldl` or a pipeline (85).
`for [a, b] in xs` reads as `for` and then a pattern, not as an index, and so does `assert [x] == y`. `for` is a
keyword (88), so 45's kernel loop is its module's `kfor`. [87-for.ella](../experiments/87-for.ella) is the acceptance
test.

## 19. Accumulating loops (88)

```python
total = for x in xs, acc = 0: acc + x
[lo, hi] = for x in xs, lo = x0, hi = x0: (min(lo, x), max(hi, x))
steps = while n > 1, n = 27, k = 0: (next(n), k + 1)
```

A `for` may have accumulators, `name = value` after its list. Each starts at its value; the body's value is its next
value, and the loop's value is its last. With several, the body ends in a tuple, one value for each, and the loop's
value is the list of their last values, which a pattern takes apart. `while c, acc = a: body` is the same with a test,
which sees the accumulators, in place of a list. Without accumulators `for` is 87's and `while` a kernel's.

The reader makes `(for (in x xs) (%acc acc a) ... body)` and `(%while c (%acc acc a) ... body)`, and the prelude a
`letrec` over the list and the accumulators. The body is code in the loop, so a tuple in its tail (a block's last line,
each branch of an `if`, a pattern's body) is the loop's next call, a tail call: a loop runs in constant space, and
nothing in the runtime changed. A tuple is only syntax: with several accumulators the body must end in one in every
branch, so an `if` without an `else` (which ends in `nil`), a `match` or a call is an error while the file is built,
naming what it ends in. `for` and `while` are now keywords and expressions, as `if` is: they go on the right of `=` and
in an argument list, and neither is a name (`for(x)` or `def while()` is an error; 45's kernel loop became `kfor`). A
`var` changed in a body is 153's (§25). [88-accumulating-loops.ella](../experiments/88-accumulating-loops.ella) is the
acceptance test.

## 20. Types (90)

```python
def first[t](xs: list[t]) -> t: car(xs)
def apply_to[a, b](f: (a) -> b, x: a) -> b: f(x)
def biggest[t: number](xs: list[t]) -> t: foldl(max, car(xs), cdr(xs))
def area([w, h]: [int, int]) -> int: w * h
limit: int = 10
```

A parameter may have a type, `x: t` (a pattern too), a function a result, `-> t` after its parameters, and a binding
one, `x: t = e`. A type is an expression read in a type position and made a datum: `list[int]` is `(list int)`,
`[int, str]` `(tuple int str)`, `int . int` `(pair int int)`, `(int, int) -> bool` `(fn (int int) bool)`, `nil` the
symbol `nil`; `->` is the one new form, and `fn(x: int) -> bool: e` is a lambda's. In `[ ]`, a bare name that a later
type mentions is a type parameter (`[t]`), and so is `[t: ord]` with a built-in trait (`number`, `ord`, `eq`, `hash`,
`key`, `show`); both are erased, so `def first[t](xs)` is an ordinary function, and the other bracket parameters stay
keys (`[n: int]`, checked when generating). `[t: type]` is still refused (types.md §13).

The reader lowers an annotated function's body to `(do (typed-entry 'SIG x ...) body)`, SIG
`(f tparams ((x t) ...) result)`, and `x: t = e` to `(typed-value 'x 't e)`: two primitives, so no Core form is new, a
splice's code keeps its annotations, and the body stays a tail. lib/types.eb's checker reads them while the file is
built; when the function runs, `typed-entry` checks its arguments' outer shape. [docs/types.md](types.md) is the
design, and [90-types.ella](../experiments/90-types.ella) the acceptance test.

## 21. match on patterns (91)

```python
match v:
    0: "zero"
    n if n < 0: "negative"
    [first, .., last]: last - first
    circle(r): r
    _: "else"
```

Each clause of `match` is a pattern (§15) or a record's case, whose fields are patterns too; `pattern if test: body` is
a guarded clause, which the reader reads as `((%guard pattern test) body)`: `if` after a line's first expression is a
guard, never an `if` expression. A `match` with a block gets one more clause from the reader, `(%nomatch fail)`, 84's
fail form at the `match`'s line, so a value no clause matches is an error there. prelude.eb's "match on patterns"
builds each clause on 84's pattern code, a mismatch the next clause's code (or a call of it, bound as a function first,
when the clause may fail in several places). A match whose clauses are all cases with names for fields and that has no
`(%nomatch ...)`, an S-expression file's, generates the `cond` it did before. `case` stays for S-expression code: its
clause is a list of keys. [91-match-patterns.ella](../experiments/91-match-patterns.ella) is the acceptance test.

## 22. Options and key proofs (92)

```python
match m[k]:
    some(v): v
    none(): 0
m[k] >>> some(v) => v * 2
total = for p in keys_of(m), acc = 0: acc + m[p]
```

`option` is the prelude's variant, `some(value)` or `none()` (prelude.eb's "options and key proofs"): a `match` or a
pattern finds a case a module doesn't declare in the prelude's `builtin-variants`, so `some(v)` and `none()` are
patterns anywhere, with 91's coverage. `some`, `none`, `some?`, `none?`, `some_value` and `value_or` are functions. A
lambda's one parameter that is a case, `some(v) => e`, is a pattern (the reader's `(fn (%p1) (%let-pattern ...))`),
since a parameter list reads `some(v)` as `some: v`; a case with several fields is a pattern in any parameter list.
`m[k]` on a map is the `index` primitive's: `some(v)` or `none()`, or the value itself when `k` is a key proof, a
record `(key-in map key)` that `keys_of(m)` and `key_in(m, k)` make. The proof is checked when it is used: its key must
be in the map indexed. The checker types `m[k]` as `option[v]`, `m[p]` as `v` where `p: key_of[m]`, and a proof for
another map's variable as an error. [92-options.ella](../experiments/92-options.ella) is the acceptance test.

## 23. Lookups in a known map (93)

```python
def score[m](d): map_get(m, d, 1)
score[{0: 6, 1: 4, 2: 2}]     # (fn (d) (let k d (if (= k 1) 4 (if (= k 0) 6 (if (= k 2) 2 1)))))
```

`map_get`, `map_has?` and `m[k]` of a map known while generating and a key that is code generate the lookup (later.eb's
"known maps"): a constant key is looked up then; a map of up to 16 entries is unrolled, the key bound once and compared
with each key in `map_keys` order (`=` when every key is an integer, `equal?` otherwise), each hit its value as a
constant, a miss what one is at run time (the default; `map_get`'s own lookup on the map as a constant, for its `nil`;
`#f`; `m[k]`'s `index` on the constant, which is `none()` or a key proof's value); a bigger map is a constant looked
up. `map-get`, `map-has?`, `record-of?`, `record-in?` and `record-get` are lifting primitives (R1) since 93, so a
`match` on a generated option is generated too. [93-known-maps.ella](../experiments/93-known-maps.ella) is the
acceptance test.

## 24. Records: fields, updates, patterns (94)

```python
p.x                       # (%field p x)
p with x: 3, y: 4         # (%with p (x 3) (y 4))
point(a, b) = p           # a pattern: (%let-pattern (point a b) p ...)
def height(rect(h: h)): h # by name: (rect (h h)), rect(_, h)
```

`a.b` with no space on either side of the `.` is a field (a pair is still `a . b`), postfix like a call: `s.b.x`,
`f(x).y`. `%field` (prelude.eb's records section) tries each record in scope with that field, `declared-records` (an
expansion builtin since 94: the record descriptors in the module's stage-1 scope, in name order) and the prelude's own
(`some`'s `value`):
`(if (record-of? v 'box) (record-get v 'box 0) (if (record-of? v 'point) ... (error "no field x in" v)))`. No record
with the field is an error while the file is built. `with` comes after an expression, below `>>>`; its fields are
`name: value`, the list ending at anything else, and a value may be a `with` itself (which takes the fields after it).
`%with` tries the records that have every field named, and builds each with `make-record`, the new values bound once
first, in the order written.

A record's case is a pattern wherever 84's patterns go: `point(a, b) = e` at the top of a file (so `f(x) = e` defines
nothing) and in a block, `for point(x, y) in xs`, parameters, lambdas and `match`. Fields go by position, then by name
(`segment(p, b: q)`); prelude.eb's `pat-norm` makes a named pattern positional, `_` for the fields it leaves out. A
parameter `x: t` is a type annotation only where `t` reads as a type, so `point(x: a)` as a parameter is a pattern;
`point(a)`, one field by position, still reads as a parameter `point` of type `a`.

The checker learns a record from its constructor, `(def make-point (fn (x y) (make-record 'point x y)))`: `point` is a
record with fields `x` and `y`, and `make_point(...)` is a point. `(record-of? v 'point)` narrows an `if`, so where
`v`'s record is known one branch is dead and `p.w`'s `(error "no field w in" v)` is reached: an error while the file is
built. Field types weren't the checker's then (a field was `any`); since 118c they are, read as an annotation's, and a
record's constructor checks them, so an experiment that wants a record with a wrong field builds it with `make-record`
and the record's tag. [94-records.ella](../experiments/94-records.ella) is the acceptance test.

## 25. Vars inside a function (153)

```python
def sieve(n):
    var composite = full([n], false)
    var count = 0
    for i in 2..n:
        if not composite[i]:
            count = count + 1
            for j in i..=(n - 1) // i: composite[i * j] = true
    count
```

**The rule.** A `var` is assigned only in the function that declares it. A `for`, a `while`, an `if`, a `match` and a
block are part of that function; a `def`, an `fn`, a `=>` and a task's function in it are not, and may not mention the
`var` at all, since they may run when it has changed. A comprehension runs where it stands, so it may use one. An array
or a vector that a `var` holds is filled in place by `a[i] = x`. Used whole (returned, passed, bound to a name) it is
an ordinary array, and no write may follow that use: one that could, further down or in the next turn of a loop around
it, is an error at the use.

**What it means.** Nothing changes. [lib/vars.eb](../lib/vars.eb) writes each `var` away once the form is built and
before it is checked, compiled, cached or run: `x = e` binds a new `x` for what runs after it, an `if` gives the `x`s
its branches assign, and a loop is a local function of the `x`s its body assigns. So the type check sees names that are
bound once, a function with `var`s in it is as pure as one without, and the erasure (113), a replay (114), the
generation cache (32) and `@pure` needed no change. Code that runs is written the same way when `run` is given it, and
so is a staged function's own code, which runs while code is made (153b). In a kernel `var` and `while` are what they
were: C's.

**Filled arrays.** `var a = e` copies `e`'s elements once, into storage only `a` reaches, so the array `e` was is never
seen to change; writes are in place, and the use of `a` as a whole gives that storage back as an array, with no copy.
`a[i]`, `shape(a)`, `size(a)` and `rank(a)` read it while it is filled. With fewer indices than axes, a range or `_`
among them, `a[i]` is a part of it (153b): read, it is a copy, which later writes don't change; written, `a[i] = x`
takes an array stretched to the part's shape as `with_part` does, or one number for all of it.

**Refused**, each at its line: a `var` in a nested function, a lambda or a task; `a[i] = x` where `a` is not a `var` of
this function; a filled array used whole before its last write; a list, a map, a string or a record filled; a part
given an array of another shape or kind of element. The acceptance tests are
[153-vars-inside-a-function.ella](../experiments/153-vars-inside-a-function.ella) and
[153b-rows-filled.ella](../experiments/153b-rows-filled.ella).

## 26. Leaving early, and assignments (156)

```python
def first_factor(n):
    var d = 2
    while d * d <= n:
        if n % d == 0: return d
        d += 1
    n
```

**The rule.** `return e` leaves the nearest `def` or `fn`, `break` and `continue` the nearest loop of the same
function. Each is a line of its own, or what follows `if c:`. A function that reaches its last line has that line's
value still.

**What it means.** No jump and no exception. Most of them the reader removes: a `return` that would be the function's
value anyway is that value, and lines after `if c: return a` are that `if`'s `else`. One inside a loop is a label
around the function's body, `(let %return '%leaving body)`, that `(set! %return e)` leaves.
[lib/vars.eb](../lib/vars.eb) writes labels away with the `var`s: what follows a loop is called where the loop ends and
is not called where it is left, so both are tail calls, and a function without a loop to leave is the same code as
before.

**Assignments.** `x += e` is `x = x + e`, for each binary operator that computes; `a[i] += e` computes `i` once.
`a, b = b, a` computes every value before it gives any. `m[k] = e`, where the `var` begins as a map, is a new map each
time, so `m` may be used whole between; an array's `a[i] = e` still writes in place (153).

**The top of a file.** There a `var` is a name for each value it has had: `var x = e` is `x·0 = e`, and a line that
assigns `x` is `x·1 =` a block that begins with `var x = x·0` and ends with `x`. So a file's names are still bound
once, and a function of the file, which may run at any time, can't use one. At the REPL a `var` is an ordinary name,
which may be given again there anyway.

The acceptance test is [156-leaving-and-assigning.ella](../experiments/156-leaving-and-assigning.ella), whose programs
print what the same ones in Python do.

## References

- **[AR18]** Nada Amin and Tiark Rompf. Collapsing Towers of Interpreters. Proc. ACM Program. Lang. 2, POPL, Article
  33, 2018. https://www.cs.purdue.edu/~rompf/papers/amin-popl18.pdf
- **[BA21]** Ajay Brahmakshatriya and Saman Amarasinghe. BuildIt: A Type-Based Multi-stage Programming Framework for
  Code Generation in C++. CGO 2021. https://commit.csail.mit.edu/papers/2021/ajay-cgo21-buildit.pdf
- **[Bon91]** Anders Bondorf. Automatic Autoprojection of Higher Order Recursive Equations. Science of Computer
  Programming 17(1–3):3–34, 1991. (Similix; first at ESOP 1990.)
- **[DHA+13]** Zachary DeVito, James Hegarty, Alex Aiken, Pat Hanrahan, Jan Vitek. Terra: A Multi-Stage Language for
  High-Performance Computing. PLDI 2013.
- **[FAA+23]** Matthew Flatt et al. Rhombus: A New Spin on Macros without All the Parentheses. OOPSLA 2023.
  doi:10.1145/3622818
- **[JAX]** JAX documentation, `jax.jit`, `static_argnums`. https://docs.jax.dev/en/latest/_autosummary/jax.jit.html
- **[Julia]** Julia manual, Metaprogramming. https://docs.julialang.org/en/v1/manual/metaprogramming/
- **[LBH+18]** Roland Leißa et al. AnyDSL: A Partial Evaluation Framework for Programming High-Performance Libraries.
  OOPSLA 2018.
- **[MDV+19]** Dan Moldovan et al. AutoGraph: Imperative-style Coding with Graph-based Performance. SysML 2019.
  https://arxiv.org/abs/1810.08061
- **[Mojo]** Mojo manual, Parameterization: compile-time metaprogramming.
  https://docs.modular.com/mojo/manual/parameters/
- **[Nim]** Nim manual, Templates and Macros. https://nim-lang.org/docs/manual.html
- **[ORP17]** Georg Ofenbeck, Tiark Rompf, Markus Püschel. Staging for Generic Programming in Space and Time.
  GPCE 2017.
- **[SIP-44]** Martin Odersky. SIP-44: Fewer Braces. Scala Improvement Process, 2022.
  https://docs.scala-lang.org/sips/44.html
- **[Tra05]** Laurence Tratt. Compile-time Meta-programming in a Dynamically Typed OO Language. DLS 2005, 49–64.
  (Converge.)
- **[Triton]** Triton documentation, `triton.language`. https://triton-lang.org/main/python-api/triton.language.html
- **[Zig]** Zig language reference, comptime. https://ziglang.org/documentation/master/#comptime
