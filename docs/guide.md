# Writing ella: a quick reference

A guide to keep open while writing `.ella` programs. It covers what works today. For what each form means exactly, see
[reference.md](reference.md); for why things are the way they are, [surface-syntax.md](surface-syntax.md); for the
library, [std.md](std.md), written from [lib/std.ella](../lib/std.ella)'s doc comments (108).

```bash
./eb program.ella            # run it (compiling as it runs)
./eb --interpret program.ella
./eb fmt program.ella        # lay it out: 4-space blocks, spacing, aligned comments, lines to 120 (106)
./eb fmt --check *.ella      # name the files fmt would change (status 1 if any)
./eb check program.ella      # its errors, without running it (107)
./eb repl [session.img]      # try code: an input per line, a block to a blank line; :save, :quit, :help (109)
./eb help [name]             # the commands, or more about one (161)
```

In the REPL a name may be defined again, and the values that reach it run again; `:save` writes the session as an
image, and `./eb repl session.img` starts from it, taking each definition that hasn't changed from the image.

`make release` writes an archive for x86-64 Linux, and `sh install.sh` puts it in `~/.local`, as `eb` (142).

In VS Code, tools/vscode-ella's extension highlights `.ella` files and runs the language server (107): errors as you
type, go to definition, hover, completion, formatting on save (docs/hacking.md has how to build and install it).

## A program

```python
# a comment
import "@std/std.ella" pad_left        # what isn't known without one ("Names without an import")

def parse(text): text >>> split_lines >>> map(s => some_value(parse_int(s)))

def part1(xs): sum(xs)

xs = parse(read_file("day01.txt"))     # a path is relative to this file
print("part 1:", part1(xs))
```

- A file runs top to bottom. `x = e` at the top defines `x`; define a function before the line that calls it.
- `print(a, b, ...)` prints its arguments separated by spaces, then a newline: a string as its text, any other value as
  a file writes it, `[1, "a"]`, `{"k": 1}`, `true`, `some(1)`, `make_point(1, 2)` (152). `show(x)` is that text.
- Indentation is 4 spaces (a tab is an error). A line ending in `:` opens a block.
- A block's last line is its value. There is no `return`.

Input that doesn't change can be read and parsed while the file is built, with `$` (put `parse` in a library: a `$`
calls what the file imports, not what it defines):

```python
import "day01-parse.ella" parse
xs = $lift(parse(read_file("day01.txt")))   # xs is a constant in the program
```

Run it with `./eb --cache=DIR program.ella` and later runs take `xs` from the cache instead of reading and parsing
again; an edit to `day01.txt` or to `parse` makes the next run parse it again.

## Values

| Write                          | It is                                                 |
| ------------------------------ | ----------------------------------------------------- |
| `42`, `-7`, `1_000_000`        | an integer (any size: past 64 bits a bignum)          |
| `1.5`, `2.5e-3`                | a float: needs a digit after the point                |
| `f"{x} of {n:4}"`              | a string with values in it (see Strings)              |
| `[x * x for x in xs if x > 0]` | a list, made from another (see Lists)                 |
| `"text"`, `"a\tb\n\"q\""`      | a string (bytes; `\\ \" \n \t` escapes, no others)    |
| `"""text"""`                   | a string over several lines, where `"` is itself      |
| `'oslo`                        | a symbol; there is no `'text'`                        |
| `true`, `false`, `nil`         | booleans; `nil` is the empty list                     |
| `[1, 2, 3]`                    | a list                                                |
| `a . b`                        | a pair, `cons(a, b)`; spaces on both sides of the `.` |
| `1..4`, `1..=4`                | the lists `[1, 2, 3]` and `[1, 2, 3, 4]`              |
| `{"x": 1, "y": 2}`, `{}`       | a map                                                 |
| `{1, 2, 3}`                    | a set (see Sets)                                      |
| `vector(1, 2, 3)`              | a vector: `v[0]`, `length(v)`                         |
| `x => x + 1`, `fn(x): x + 1`   | a function                                            |
| `(+)`, `(<)`                   | an operator as a function: `foldl((+), 0, xs)`        |

Integers and floats never mix: `1 + 1.5` is an error. Convert with `int->float(n)` and `float->int(x)`. The two
divisions take either, or one of each: `/` makes a float (`7 / 2` is `3.5`) and `//` an integer, which rounds toward
minus infinity as `%` does (`7 // 2` is `3`, `-7 // 2` is `-4`, `-7 % 2` is `1`). Integers don't overflow: one that
outgrows 64 bits is a bignum, exact (`product(range(1, 101))` is 100!, all 158 digits), as in Python (99). A kernel's
integers are `i64`, and its arithmetic traps on overflow.

Test a value's type with `int?`, `float?`, `str?`, `sym?`, `pair?`, `null?`, `map?` and `vector?`.

## Names and bindings

```python
def hyp2(a, b):
    aa = a * a          # binds aa for the rest of the block
    bb = b * b
    aa + bb             # the block's value
```

- **Names are bound once.** Binding the same name twice in one block is an error, so `=` never changes anything. A new
  name is the way to "update": `total2 = total + x`.
- **Values are immutable.** `map_set`, `vector_set` and the like return a new value and leave the old one alone.
- **`_` in a name is `-`**: `string_append` is `string-append`. A name may end in `?` or `!`, and may contain `->`
  (`int->float`). `a-b` is subtraction, not a name.
- **`it` is reserved** for pipelines.

## Functions

```python
def square(x): x * x                     # one line

def fizzbuzz(n):                         # a block
    if n % 15 == 0: "FizzBuzz"
    elif n % 3 == 0: "Fizz"
    else: n

double = x => x * 2                      # lambdas are one expression
add = (a, b) => a + b
noop = () => nil
bigger = fn(a, b): if a > b: a else: b

def sum_squares(n):                      # local helpers; loops are tail calls
    def go(i, total):
        if i > n: total
        else: go(i + 1, total + i * i)
    go(1, 0)
```

- A call is always `f(x)`. `print x` is an error ("a call is written print(...)").
- Local `def`s in a row can call each other (mutual recursion works).
- Tail calls don't grow the stack, so recursion is the loop. A recursion that isn't a tail call, such as `filter`
  building a list, is fine for lists of 100,000 or so.
- **Default arguments**: `def pad(s, n = 8): ...` may be called `pad(s)`. A default is computed at each call that needs
  it, and sees the parameters before it: `def area(w, h = w): w * h`. They are for a `def` at the top of a file, called
  by its name, there or where it is imported; the function as a value, as in `map(pad, xs)`, takes them all.
- **Named arguments**: `pad(n = 4, s = "a")` gives a `def`'s parameters by name, after those given by position, and
  `make_point(y=1, x=2)` a record's fields. They are computed in the order written. The names are looked up while the
  file is built, so it is an error to misspell one, and a function held in a variable has none.
- A multi-line function value is a local `def`, or `fn(x):` with a block below it.

**Memoization.** `@memo` before a top-level `def` keeps what each call returned, so a recursion that would redo the
same calls (counting paths, a dynamic program) does each once:

```python
import "lib/std.ella" memo with_memo

@memo
def ways(n, goal): if n == goal: 1 else: sum(map(fn(m): ways(m, goal), exits(n)))

ways("you", "out")                                    # one table, for this call and the calls under it
with_memo(ways, () => ways("a", "b") * ways("b", "c"))   # one table shared by both calls
```

- The table is keyed by the arguments, as a map's keys are (any data, compared by `==`), and belongs to one call from
  outside: it is gone when that call returns, so the next call starts with an empty one. `with_memo(f, () => e)` shares
  one table among the calls of `f` written in `e` (not calls inside functions `e` calls: pass them `f`).
- Parameters may have types or be patterns; a staged one (`def f[k](x)`) can't be memoized.
- A key is hashed on every call, so keep the arguments small (a node, a position) and the big data (the graph) a
  top-level name. With more than one parameter the key is a list made by each call, hashed and copied out of each
  call's memory, and a table holding them is rescanned when memory is collected: a 300 × 300 grid of positions takes
  2.3× as long keyed by a list as by one integer (125); an existing string as the key costs no more.

## Types

```python
def first[t](xs: list[t]) -> t: car(xs)   # t: a type parameter
def area([w, h]: [int, int]) -> int: w * h
def keep_if(ok?: (int) -> bool, xs: list[int]) -> list[int]: filter(ok?, xs)
def biggest[t: number](xs: list[t]) -> t: foldl(max, car(xs), cdr(xs))
limit: int = 10
def turn(d: 'north | 'south) -> 'north | 'south: if d == 'north: 'south else: 'north
```

- Annotations are optional. Types: `int float str sym bool nil any`, `list[t]`, `vector[t]`, `map[k, v]`, `set[t]`,
  `option[t]`, `[a, b]` (a tuple), `a . b` (a pair), `(a, b) -> r`, a record's name, a union `int | str`, and a
  symbol's or a bool's literal type (`'north`, `true`). `i64`, `u8`, `f32` and the like are sizes, for a kernel's types
  and a record's fields: in a `def`'s they are an error (160).
- Code without annotations is checked too (118a): the checker infers what each def returns, and reports a use that can
  never work, such as `parse(s) + 1` when `parse` returns an option, `m[k] * 2` (an option, not the value), a list as a
  condition, a call with too few arguments, or a field the record doesn't have. A parameter without a type is `any`.
  The language server shows the inferred type on hover (`parse(s) -> option[int]`).
- Mistakes are errors while the file is built (`!! type check failed`): a result or an argument of the wrong type, a
  lambda whose result doesn't fit where it's passed, a type parameter used as a particular type, a bound
  (`[t: number]`) broken, the wrong number of arguments.
- An annotated function checks its arguments when it is called, so untyped code passing a string where an `int` is
  wanted fails there: `even?: n is an int, got "2"`.
- `check(source, "file.ella")` gives the errors as data; `unchecked(e)` skips the checks for `e`.

## Control

```python
x = if n < 0: "neg" elif n == 0: "zero" else: "pos"   # if is an expression

def kind(c):                             # case: equal to a literal (number, string, symbol)
    case c:
        "r": "red"
        "g": "green"
        else: "other"

def area(s):                             # match: by a record's case (see Records)
    match s:
        circle(r): 3 * r * r
        rect(w, h): w * h
```

- `if c: x` with no `else` is fine where the value isn't used. Where it is used, as a function's last line is, it needs
  its `else`.
- `return e` leaves the function around it, from inside a loop too; `return` alone gives `nil`. A function that reaches
  its last line has that line's value, so most need no `return`.
- `and`, `or` and `not` short-circuit. `==` and `!=` compare structurally: `[1, 2] == [1, 2]` is true; a record by its
  `eq` instance (see Traits).
- Comparisons chain: `0 <= x < 10` is `0 <= x and x < 10`, with `x` computed once.

## Operators, loosest first

| Operator                          | Example                                                |
| --------------------------------- | ------------------------------------------------------ |
| `>>>` pipeline                    | `xs >>> sum`                                           |
| `=>` lambda                       | `x => x + 1`                                           |
| `or`, `and`, `not`                | `not done and ok`                                      |
| `== != < <= > >=`, `in`, `not in` | `0 <= x < n`; `x in xs`, which doesn't chain           |
| `.` pair (right to left)          | `1 . 2 . nil` is `[1, 2]`                              |
| `..` `..=` range (no chaining)    | `0..n + 1` is `range(0, n + 1)`                        |
| `\|`, then `^`, then `&`          | bits, as in Python: `x & 1 == 0` is `(x & 1) == 0`     |
| `<< >>`                           | shifts; `>>` keeps the sign, `bit_shr` doesn't         |
| `+ -`                             |                                                        |
| `* / // % @`                      | `@` is the matrix product                              |
| unary `-` `~`                     | `~x` flips the bits                                    |
| `**` (right to left)              | `-2 ** 2` is `-4`; `2 ** -1` an error, `2.0 ** -1` not |
| `f(x)`, `v[i]`                    |                                                        |
| `.+ .* .<` ...                    | as without the dot, element by element                 |

So `1..=3 == [1, 2, 3]` is a comparison, and a pipeline inside a comparison needs parentheses:
`assert (xs >>> sum) == 10`.

## Lists and ranges

`length(x)` counts what `x` has: a list's or vector's elements, a string's bytes, a map's or set's keys, a builder's so
far, an array's first axis (159). `vector_length`, `string_length` and `map_size` are the same for one kind only.

```python
xs = [3, 1, 2]
car(xs)  cdr(xs)  cons(0, xs)            # 3, [1, 2], [0, 3, 1, 2]
length(xs)  nth(xs, 0)  append(xs, [9])
map(f, xs)  foldl(fn(acc, x): acc + x, 0, xs)  foldr(cons, nil, xs)
range(0, 5)  0..5  1..=5                 # [0..4], [0..4], [1..5]
assoc(k, pairs)                          # the first (k . v) in pairs, or false
```

`x in xs` tests a list or a vector by `==`, a map or a set by key, and a string for a string in it; `x not in xs` is
its opposite. A **comprehension** makes a list or a map from others:

```python
[x * x for x in xs]
[x for x in 0..100 if x % 7 == 0]
[[x, y] for x in xs for y in ys if x != y]        # the last for turns fastest
[k for k . v in map_entries(m) if v > 10]         # a pattern, as in any for
{w: length(w) for w in words}
```

A choice inside one goes in parentheses: `[(if x > 0: x else: 0) for x in xs]`.

`map` takes one list. These are std.ella's, known without an import but for `append_all partition windows`:
`filter reject reverse any? all? find count counts take drop last zip append_all unique sort`,
`sort_by min_by max_by group_by partition windows enumerate`, and `sum product abs min max minimum maximum`.

`sort(less?, xs)` is stable: `sort((<), xs)`, or `sort((a, b) => cdr(a) > cdr(b), entries)`. `<` and `compare` order
numbers, strings, symbols, booleans, lists and vectors (element by element), and records by their `ord` instance, so
`sort((<), names)` sorts strings and a key may be a list: `sort_by(p => [cdr(p), car(p)], points)`. `min_by(key, xs)`,
`max_by`, `group_by(key, xs)` (a map of key to elements), `partition(ok?, xs)` (`[yes, no]`), `windows(xs, n)` (each
run of `n`), `enumerate(xs)` (`[0 . x0, 1 . x1, ...]`).

## Names without an import

A `.ella` file has std.ella's most used names without importing them:

- lists: `filter`, `reject`, `reverse`, `any?`, `all?`, `find`, `count`, `counts`, `take`, `drop`, `last`, `zip`,
  `unique`, `sort`, `sort_by`, `min_by`, `max_by`, `group_by`, `enumerate`
- numbers: `sum`, `product`, `abs`, `min`, `max`, `minimum`, `maximum`
- strings: `split`, `split_spaces`, `split_lines`, `join`, `chars`, `trim`, `starts_with?`, `ends_with?`, `contains?`,
  `string_index`, `repeat_string`, `upcase`, `downcase`, `parse_int`, `int->string`, `number->string`
- maps: `map_entries`, `map_values`, `map_from`, `map_update`

They come last: a name the file defines, or imports from another library, is its own, so `def sum(xs): ...` needs no
other name. The rest of the standard library is imported: `import "@std/std.ella" windows pad_left`.

## Sets, queues and heaps

Import them from std.ella; each is a value, and an operation returns a new one. A pop returns a list, for a pattern. A
set is a map from each element to itself:

```python
seen = {start}                       # any data: positions, lists, strings; set(xs) is a list's, set([]) the empty one
add(seen, p)  remove(seen, p)  has?(seen, p)  set_size(seen)  set_items(seen)
union(a, b)  intersection(a, b)  difference(a, b)

q = enqueue(empty_queue, start)      # first in, first out
[x, rest] = dequeue(q)               # queue_empty?(q); an empty one is an error
d = push_front(push_back(empty_deque, 1), 0)    # pop_front, pop_back, deque_empty?
h = heap_push(empty_heap, 0, start)  # a priority queue: least priority first
[cost, p, rest] = heap_pop(h)        # heap_empty?(h)
```

For Dijkstra, push each neighbour with its total cost and skip a position already done:
[experiments/89-everyday-library.ella](../experiments/89-everyday-library.ella)'s last sections search a grid with the
queue and with the heap.

## Patterns

A pattern can go wherever a name is bound: `x = e`, a function's parameters, a lambda's, and `for`.

```python
[a, b] = [1, 2]                  # exactly two
[first, ..rest] = xs             # at least one; rest the others
[first, ..] = xs                 # the same, rest ignored
[first, .., y, z] = xs           # at least three: first and the last two
k . v = cons('a, 1)              # a pair
{"name": n} = person             # exactly these keys
{"name": n, ..} = person         # these keys, and maybe others
{"name": n, ..others} = person   # others: the map without them
_                                # anything, ignored
1  "s"  'k  nil                  # a literal: must be equal to it

def area({"w": w, "h": h}): w * h
sort((_ . a, _ . b) => a > b, entries)
```

A value that doesn't match is an error at the pattern's line, naming both: `[a, b] doesn't match [1, 2, 3]`. A name
can't appear twice in one pattern.

## Pipelines

```python
p = read_file("input.txt")
    >>> split_lines                  # a name or lambda: called on the value
    >>> map(parse_float)             # a call: the value goes last
    >>> map(some_value)
    >>> take(it, 3)                  # it: the value, wherever you write it
    >>> map(k . _ => k)              # a lambda with a pattern
    >>> product

parse = >>> split_lines >>> map(parse_float)     # no value first: a function
```

- `>>> inspect` prints the value and passes it on; `>>> inspect("label:")` prints a label first. Outside a pipeline,
  `inspect(x)` prints `x` and is `x`. Like `it`, `inspect` is reserved.
- A line that starts with `>>>` continues the line above.
- A step that mentions `it` gets the value only where `it` is: `map(x => x + car(it), it)`.
- Each step's value is computed before the next step runs.

## for and assert

```python
for i in 1..=3: print(i)
for k . v in map_entries(m):
    print(k, v)
for [a, b] in pairs: print(a + b)

assert total == 186276               # an error at this line if false:
                                     # assert failed: total == 186276: the sides are [5, 186276]
```

A sample's answer is better as a **test**, which only `./eb --test day01.ella` runs:

```python
test "part 1, the sample": assert part1("day01-sample.txt") == 186276
```

`--test` runs each test where it stands and reports what failed. A test that passed is kept (in `.eb-cache`), and the
next `--test` runs it again only if its code, a function it reaches or a file it read has changed: an edit to part 2
reruns part 2's tests only.

A **property** is a test of many cases, drawn at random: name the parameters and their types, and the block says what
must hold. A record or variant used there derives `random` (and `eq` to compare them):

```python
@derive(eq, random)
variant tree:
    leaf()
    node(left: tree, key: int, right: tree)

property "insert keeps every key"(t: tree, k: int):
    sort((<), keys(insert(t, k))) == sort((<), cons(k, keys(t)))
```

When a case fails, it is shrunk (an int toward 0, a list shorter, a tree to a subtree) while a smaller one still fails,
and the report names the least, as code you can paste into a test:
`failed for t = make_node(make_node(make_leaf(), 0, make_leaf()), 0, make_leaf()), k = 0`. The cases are the same on
every run. See [experiments/112-random-and-properties.ella](../experiments/112-random-and-properties.ella).

`break` ends the nearest loop and `continue` goes on to its next turn. `for k, v in m` takes a map's keys with their
values, and `for i, x in enumerate(xs)` or `for a, b in zip(xs, ys)` a pair's halves:

```python
def find(grid, x):
    for i, row in enumerate(grid):
        for j, y in enumerate(row):
            if y == x: return i, j       # a list, [i, j]
    nil
```

A name bound with `=` never changes. One declared with **`var`** does, inside the function that declares it (153):

```python
def longest(lines):
    var best = ""
    for line in lines:
        if length(line) > length(best): best = line
    best
```

A `while c:` loop runs its body while `c` is true. A nested function, a lambda or a task can't use a `var` of the
function around it, as it may run when the `var` has changed: give it a name of its own, `k = best`, first (a
comprehension can). An array (or a vector) that a `var` holds is filled in place, an element at a time:

```python
import "@std/array.eb"

def primes(n):
    var composite = full([n], false)
    var count = 0
    for i in 2..n:
        if not composite[i]:
            count += 1
            for j in i..=(n - 1) // i: composite[i * j] = true
    count
```

`a[i, j] = x` fills a matrix, and a part of one is filled at once: `a[i] = row`, `a[.., j] = column`, `a[1..] = 0.0`.
Read while it is filled, `a[i]` of a matrix is a copy of the row, so `a[i], a[j] = a[j], a[i]` makes two rows change
places, as `x, y = y, x` does two vars. Return the array and it is an ordinary one that never changes again, with no
copy made; while it is still being filled only its elements, its parts and its `shape`, `size` and `rank` can be used.
Outside its function nothing of this shows: the same arguments give the same result, and lists, maps and records don't
change at all.

A `var` that begins as a map takes `m[k] = v`, which is a new map each time, and `m[k] += 1`, an error if `k` isn't
there yet:

```python
def tally(xs):
    var m = {}
    for x in xs: m[x] = map_get(m, x, 0) + 1
    m
```

A `var` at the top of a file is for the file's own lines and loops. Its functions can't use it: pass it to them.

Without a `var`, `for`'s value is `nil`. To build a value in a loop itself, give the loop **accumulators**,
`name = start` after its list: the body's value is the next value, and the loop's value the last. With several, the
body ends in a tuple, one value each (in every branch of an `if`), and the loop's value is their list. `while` takes
them too, with a test in place of the list:

```python
total = for x in xs, acc = 0: acc + x
[lo, hi] = for x in xs, lo = 99, hi = 0: (min(lo, x), max(hi, x))
[n, steps] = while n > 1, n = 27, steps = 0:
    (if n % 2 == 0: n // 2 else: 3 * n + 1, steps + 1)
```

These are tail calls, so a loop of millions runs in constant space. Or fold, or fill a **builder**, a mutable vector or
map that grows, and that you freeze when it's done:

```python
total = foldl((acc, x) => acc + x, 0, xs)

def squares(n):
    b = transient(vector())            # an empty vector builder
    for i in 1..=n:
        push!(b, i * i)
    freeze!(b)                         # vector(1, 4, 9, 16, 25): an ordinary, immutable vector

def tally_fast(xs):
    m = transient(empty_map)           # a map builder
    for x in xs:
        map_set!(m, x, map_get(m, x, 0) + 1)
    freeze!(m)
```

A builder is written only where it was made: in the same top-level form of the file (or the same `with-arena`). So make
it and fill it inside one function, as above. At the top of a file, a builder made on one line can't be filled by a
`for` on the next: that is "the builder was made in another arena".

## Maps

```python
m = {"a": 1, "b": 2}
map_get(m, "a")          # 1; nil if missing
map_get(m, "z", 0)       # 0: a default
map_has?(m, "a")  map_size(m)  map_keys(m)
m2 = map_set(m, "c", 3)  # a new map; m is unchanged
map_remove(m, "a")
empty_map
```

From std.ella: `map_entries(m)` (a list of `k . v`), `map_values`, `map_from(pairs)`, `map_update(m, k, f, default)`,
and `counts(xs)` (each element to how many times it occurs).

- **`m[k]` is an option**: `some(v)`, or `none()` for a missing key (so a stored `nil` is `some(nil)`). Take it apart
  with `match` (`some(v): ...`, `none(): ...`), a step (`m[k] >>> some(v) => v`) or `value_or(m[k], default)`;
  `map_get(m, k, default)` still gives the value.
- **A key proof skips the option**: `keys_of(m)` gives a proof for each key, `key_in(m, k)` `some(proof)` or `none()`,
  and `key(p)` is its key. `m[p]` is the value itself, nothing allocated:

```python
total = for p in keys_of(prices), acc = 0: acc + prices[p]
```

- std.ella's lookups return options too: `find`, `grid_get`, `grid_find`, `parse_int`, `parse_float`.
- **A map known while the file is built is unrolled** in a staged function: with `def f[m](c): map_get(m, c, 0)`,
  `f[colors]` compares `c` with each key (up to 16 keys; past that it looks the key up in the map as a constant), so a
  kernel can index a known map too.
- **A key may be any data** (94b): an integer, string, symbol, float, `nil`, a boolean, a list or pair (a position
  `[x, y]`), a vector, a record or a map, compared by `==`. A function can't be a key. A record type you declare is a
  key once it has `eq` and `hash` instances (`@derive(eq, hash)`, or its own, which decide which keys are one).
- **Keys come out in the order they were added**: `map_keys`, printing and `for` follow it. Setting a key the map has
  keeps its place; a removed key added again goes last. `==` on maps ignores the order.

## Strings

```python
length(s)                      # in bytes
string_ref(s, i)               # byte i, a number: string_ref("a", 0) is 97
substring(s, i, j)             # bytes i up to j, also s[i..j]; a vector's v[i..j] too
string_append("a", "b", "c")   # any number of arguments
string_find(s, t, i)           # the first byte from i where t occurs in s, or -1
show(value)                    # any value as text
string->symbol("q")  symbol->string('q)
string(104, 105)               # "hi", from bytes
```

From std.ella: `split(s, sep)`, `split_spaces`, `split_lines`, `join(strs, sep)`, `chars(s)` (a list of one-character
strings, UTF-8 aware), `trim`, `starts_with?`, `ends_with?`, `contains?`, `string_index`, `repeat_string`, `upcase`,
`downcase`, `parse_float` (an option), `number->string`, `parse_int(s, base = 10)` (an option) and
`int->string(n, base)` (bases 2 to 36), and `string_less?` and `compare` for order. `char_count(s)` counts code points
(`length` counts bytes), `code_points(s)` is a list of numbers and `from_code_points(cs)` the string again.

Go through a string's characters with `chars(s)`. A character there is a code point; what a reader sees as one
character may be several (a flag, a family emoji, a letter and its accent), and one text may be spelled two ways (`é`
as one code point, or `e` and a combining accent). For those, lib/unicode.ella (Unicode 18.0):

```python
import "lib/unicode.ella" graphemes normalize
graphemes(s)                   # the user-perceived characters, each a string: a flag is one
normalize(a) == normalize(b)   # NFC: true for the two spellings of é; decompose(s) is NFD
```

Build a long string with a **string builder**, not `string_append` in a loop (which copies what it has built at every
step, so time grows with the square of the pieces):

```python
def csv_line(xs):
    b = string_builder()
    for x in xs:
        append!(b, x)                  # a string as it is, anything else as show(x)
        append!(b, ",")
    freeze!(b)
```

An **f-string** puts values in a text: any expression in `{ }`, a string as it is and anything else as `show` gives it.

```python
f"{name} has {n} of {length(xs)}"
f"{name:<8}|{n:4}|{share:.2f}"  # to 8 bytes, spaces after; to 4, before; a number with 2 decimals
f"{{braces}} {ages["ada"]}"      # {{ and }} are braces; quotes inside { } are fine
```

`fmt` and `regex` (std.ella) read their string while the file is built, so a mistake in it is an error at that line
before anything runs, and nothing is parsed when the program runs:

```python
fmt("x = {x}, total = {t:8}")  # string_append("x = ", to_text(x), ", total = ", pad_left(to_text(t), 8))
fmt("{name:<6}|{{braces}}")    # padded on the right; {{ and }} are braces; {y}, y not in scope: an error
is_word = regex("^[a-z]+$")    # a matcher: is_word("hello") is true; ., [a-z], [^...], *, +, ?, ^ and $
```

## Grids

```python
g = grid(text)                 # a vector of rows of one-character strings; x the column, y the row
grid_get(g, x, y)              # the cell, or false outside the grid
grid_width(g)  grid_height(g)  grid_in?(g, x, y)
neighbours(g, x, y)            # positions (x . y) above, right, below, left, inside g; neighbours8: diagonals too
grid_find(g, "S")              # the first position holding "S", or false
grid_positions(g)              # every position, row by row
grid_set(g, x, y, "#")         # a new grid
```

## Vectors

```python
v = vector(10, 20, 30)
v[1]                          # 20
length(v)                     # 3
w = vector_set(v, 1, 99)      # a new vector
list->vector(xs)  vector->list(v)
```

`s[i]` on a string is byte `i`, as `string_ref(s, i)` is. Use vectors for indexed lookups. `vector_set` copies, so
building one element at a time is slow; use a builder (see Memory), or build a list, then `list->vector`.

## Records and variants

```python
@derive(eq, show)
record point(x: int, y: int)

p = make_point(3, 4)
point_x(p)  point?(p)  point_eq?(p, q)  point_show(p)

variant shape:
    circle(r: int)
    rect(w: int, h: int)

def area(s):
    match s:
        circle(r): 3 * r * r
        rect(w, _): w * w
```

Field types are the checker's (`int float str sym bool any`, `list[int]` and the rest of the type language), or another
record or variant, and a record's constructor checks them when it is called (118c).

A field is read with `p.x`, and `p with x: 10` is a copy of `p` with fields changed (`p with x: 0, y: 0` changes two).
A record's case is a pattern wherever a pattern goes, its fields by position or by name:

```python
p.x + p.y                                # 7
q = p with x: 10                         # point(10, 4); p is unchanged
point(a, b) = p                          # = at the top of a file or in a block
def norm(point(x, y)): x * x + y * y     # a parameter
def height(rect(h: h)): h                # by name: the other fields are ignored
for point(x, y) in points: print(x, y)
```

`p.x` works on any record in scope with a field `x`. A value without one is an error when it runs
(`no field x in make_box(1, 2)`), or while the file is built where the checker knows `p`'s record (`p: point`, or
`p = make_point(...)`).

`match` takes any pattern (see Patterns), tried in order, the first that matches winning; a clause may have a guard:

```python
def describe(v):
    match v:
        0: "zero"
        n if n < 0: "negative"            # a guard: false falls through
        [x, ..rest]: "a list"
        circle(0): "a dot"                # a case's fields are patterns too
        circle(r): "a circle"
        _: "something else"
```

- A value no clause matches is an error at the `match`'s line.
- A `match` over a variant must cover every case unless a clause matches anything (a name, `_` or `else`), checked when
  the file is built; a guarded clause, or a case like `circle(0)`, doesn't count.
- A guard sees the pattern's names, and is tested only once the pattern matches: `n if n < 0` on a string is an error,
  so put the clauses for other kinds of value first.

## Traits

```python
@derive(eq, hash, ord, show)                # instances written field by field
record point(x: int, y: int)

record version(major: int, minor: int)
instance show[version]:                     # or written by hand
    def show(v): string_append("v", show(v.major), ".", show(v.minor))

trait pretty[t]:                            # a trait of your own
    def pretty(x: t) -> str
    def pretty_all(xs: list[t]) -> str: join(map(pretty, xs), ", ")   # a default
instance pretty[int]:
    def pretty(n): string_append("#", show(n))
instance[t: pretty] pretty[list[t]]:        # generic: lists of anything pretty
    def pretty(xs): string_append("[", pretty_all(xs), "]")

def label[t: pretty](x: t) -> str: pretty(x)   # a bound: t has an instance
```

- The prelude's traits: `eq` (`==`), `hash` (a map's keys, `hash(x)`), `ord` (`compare`, `<`, `sort_by`), `show`
  (`show`, `print`) and `number` (`add sub mul neg`: `+ - *` and unary `-`). A record or variant you declare has none
  of them until it derives them (`eq hash ord show`, or `key` for `eq` and `hash`) or writes them; `==` on one is an
  error, while the file is built where the type is known, else when it runs. Printing one without `show` prints the
  call that makes it, `make_point(1, 2)`; a derived `show` names its fields, `point(x: 1, y: 2)`.
- A method finds its instance from its first argument's type when it runs, in typed and untyped code alike, so
  `def describe(x): pretty(x)` works on anything with an instance.
- An instance goes in the file that declares the trait or the type (`instance ord[str]` in your file is an error),
  once.

Instances you choose rather than find:

```python
instance case_blind: key[str]:              # a named instance, no type's own: allowed in any file
    def hash(s): hash(downcase(s))
    def eq(a, b): downcase(a) == downcase(b)
m = empty_map[h: case_blind]                # keyed by it: "Apple" and "APPLE" are one key
instance by_length: ord[str]:
    def compare(a, b): compare(length(a), length(b))
sort_by[ord: by_length](fn(w): w, words)    # given to this one call

def total[t: number](xs: list[t]) -> t: foldl(fn(a, x): a + x, zero(), xs)
total([1, 2, 3])                            # 6: the checker gives the call int's instance
trait ranked[t: ord]:                       # an instance of ranked needs one of ord first
    def rank(x: t) -> int
```

- A map made with an instance keeps it through `map_set`, `map_remove` and the rest, in untyped code too. `==` or
  `union` of two maps or sets keyed by different instances is an error. Such a map has no builder (`transient`) and
  can't go in an image yet.
- `f[ord: i](...)` gives `f` the instance for that call: in `f`'s body, the bound's names (`compare` and `<` for `ord`,
  `==` for `eq`, `+`, `-`, `*`, `zero()` and `one()` for `number`, a trait's own methods) use `i` for a value of `i`'s
  type, and the generic functions with bounds `f` calls are given it too (`max_by[ord: i]` passes it to `best_by`), if
  they are defined before `f`. In such a body `-x` is `number`'s `neg` and `a - b` its `sub`.
- Where the types are known, `compare(a, b)`, `a < b`, `a == b`, `a + b` and a trait's methods call the instance's
  function directly, with nothing looked up as the program runs.
- A map keyed by an instance has it in its type: `empty_map[h: case_blind]` is a `map[str, int, case_blind]`, and
  `map[str, int]` is keyed by `str`'s own, so `union` or `==` of the two is an error before the program runs. A generic
  function over maps takes the instance as a type parameter: `def keys_of[k, v, h](m: map[k, v, h])`.
- A map set with a key equal to one it holds keeps the key it had (Python's and Rust's rule): the case-blind map above
  keeps `"Apple"` after `"APPLE"` is set.
- `zero()` and `one()` have no argument to find an instance from: they work in a function whose bound is given an
  instance, which the checker does at a call where it knows the type. Called where nothing knows it (from untyped
  code), they are an error when they run.

## Memory

**What ella does for you.** There is nothing to free and no garbage collector pausing at random. All memory is one
range, allocated by bumping a pointer (a few nanoseconds per object). When a function returns, everything it allocated
is thrown away except what its result reaches, which is copied down into place. A tail call (a loop written as
recursion) does the same with its new arguments, so a loop's garbage is gone every iteration. This works because values
never change once made: nothing old can point at something new, so there is nothing to track.

**What you do:**

- **Return what you need, not what you built along the way.** A function that builds a big intermediate list and
  returns its sum frees the list on return. A top-level `x = ...` lives for the whole program.
- **Write loops as tail calls** (`def go(i, acc): ... go(i + 1, acc2)`), or with `foldl`, `for` and pipelines, which
  are. A recursion that isn't a tail call (`cons(f(x), recurse(rest))`) keeps its frames until it returns: fine for
  100,000 elements, not for 100,000,000.
- **Build vectors and maps with a builder**, not repeated `vector_set`/`map_set` in a loop. `vector_set` copies the
  whole vector, so n of them is O(n²); `push!` is amortized O(1). Make the builder and fill it in one function, then
  `freeze!` it.
- **Pick the representation by how you read it.** A vector is one word per element and indexes in O(1). A list is three
  while it is being built, and about one once it has been returned, when its cells are packed (126); it walks fast, and
  `nth(xs, i)` has to walk or jump to `i`. A float in either is a pointer and a box; in an array it is the number.
- **Strings are bytes**, one per ASCII character. `string_append` in a loop copies each time, like `vector_set`;
  collect the pieces in a list and `join` them once.

Hints change what a def or a record costs, never what it computes (123): `@compile`, `@cold`, `@inline`, `@region` and
`@unboxed`, which keeps a record's floats in the record; [reference.md](reference.md) §8.8 has them all.
`./eb --profile` says where the steps go.

## Arrays

A vector holds any values; an array holds numbers or bools of one kind, not boxed, in any number of axes (139):

```python
import "@std/array.eb"
a = array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
a[1, 2]    a[_, 0]    a[0..1, 1..3]      # an element, a column, a part: views, no copy
a .* 2.0 .+ 1.0                          # a dot: element by element, sizes of 1 stretched; one loop
(x => x * x).(a)                         # a function of each element
a @ transpose(a)                         # the matrix product
sum(a)    sum(a, axis: 0)    sorted(a)
array(a[i, j] - a[i, 0] for i, j)        # index notation
with_part(a, [0, _], 0.0)                # a copy with a row replaced: an array never changes
```

`a * b` without the dot is an error that says so. [reference.md](reference.md) §8.10 has the rest.

## Libraries

`import "@std/NAME"` is the standard library's file, wherever the program is.

| file                       | what it has                                                                                 |
| -------------------------- | ------------------------------------------------------------------------------------------- |
| `std.ella`                 | lists, strings, maps, sets, queues, heaps, grids, `fmt`, `regex`, `@memo`: [std.md](std.md) |
| `array.eb`, `npy.ella`     | arrays, and NumPy's files of them                                                           |
| `tasks.ella`               | tasks, channels and TCP connections: below                                                  |
| `json.eb`                  | `json_parse(s)`, `json_write(v)`; `@derive(json)` reads and writes a record                 |
| `sqlite.ella`              | SQLite: `sql("schema.sql", "select ...")` is checked while the program is built             |
| `compress.eb`, `crypto.eb` | zlib and zstd; hashes, sealing, signing and passwords, by libsodium                         |
| `pcre.eb`, `unicode.ella`  | PCRE2's patterns; graphemes and normalization                                               |

A library that gives a function a better name keeps the old one working with a line at its end,
`renamed "0.3.0" old_name new_name` (103): a program that uses `old_name` is warned, `./eb fmt --upgrade program.ella`
writes `new_name` in it, and from the library's version 0.3.0 on (the file `VERSION` beside it or in the directory
above) the old name is an error that says so. [stability.md](stability.md) says what else of the language a program may
rely on.

Those over a C library take the program's `c_compile` and `c_call`: `lite = sqlite(c_compile, c_call)`. See
[reference.md](reference.md) §9.8.

**Packages.** Someone else's code is a package: name it in `eb.json` by its directory, or its git repository and
commit, run `./eb lock`, and `import "@name/file.ella"`. `eb.lock` pins what was found; `./eb fetch` gets the same on
another machine, and `./eb vendor` keeps the packages beside the program, for one with no network. `./eb add`,
`./eb outdated` and `./eb update` change `eb.json` for you (§7 of the reference).

## Tasks

Tasks take turns: each runs until it waits, and the order is the same every run (140).

```python
import "@std/tasks.ella"
print(tasks(fn(s):                       # returns when every task of s is done
    c = channel(10)                      # holds up to 10 messages
    spawn(s, fn():
        for i in 0..5: send(c, i * i)    # waits while c is full
        close(c))
    receive_all((acc, x) => acc + x, 0, c)))   # 30
```

`wait(spawn(s, f))` is `f()`'s value, `sleep(ms)` waits, and `run(run_process, cmd, input)` and `next_line(read_line)`
let the others go on meanwhile. The first task to fail stops the others, and `tasks` raises its error. Tasks share one
processor; `apart(s, f)` is a task on another, in a process of its own, and arrays and kernels use them all. One that
computes is interrupted when a time, a line or a connection another waits for has come (140b).

`listen(tcp_listen, host, port)`, `accept(l)`, `connect(tcp_connect, host, port)`, `read_from(c)`, `write_to(c, s)` and
`hang_up(c)` are TCP connections, one task for each: see
[experiments/140b-interrupted.ella](../experiments/140b-interrupted.ella).

## Effects

```python
args = command_line()                 # the arguments after the file: ./eb prog.ella a b
line = read_line()                    # some(the next line of stdin), or none() at its end
text = read_stdin()                   # the rest of stdin
write_file("out.txt", text)           # the file's bytes; read_file reads one
names = list_dir(".")                 # a directory's names, sorted
home = env_var("HOME")                # some(value), or none()
r = run_process(["wc", "-w"], text)   # (status . output), text its stdin
exit(2)                               # end, with a status
```

Only the program's own code can name these. A library takes the ones it uses as arguments, so a test can hand it a
fake: `count_words(fn(cmd, input): cons(0, "3"), "a b c")` where the program passes `run_process`. A library that names
one itself is an error where it is imported (`write-file is an effect, and only the program has it`). A `$` has none
but `read_file` of the program's own directory. See [experiments/101-effects.ella](../experiments/101-effects.ella).

**Testing code with effects.** Effects are capabilities: the program's code is given them, and a library has only what
it is passed, so a library imported with none can't touch the world. Write the logic a test fakes to take the effects
it uses, and give it fakes in the test. std's `with_fakes(files, run)` calls `run(read_file, print)` with a `read_file`
that looks paths up in the map `files` (a missing one is an error) and a `print` that keeps each value as a line, and
returns `[run's value, the lines]`:

```python
import "lib/std.ella" with_fakes fmt split_lines

def report(read_file, print, path):
    n = length(split_lines(read_file(path)))
    print(fmt("{n} lines"))
    n

test "two lines":
    [n, lines] = with_fakes({"in.txt": "a\nb\n"}, (r, p) => report(r, p, "in.txt"))
    assert lines == ["2 lines"]

report(read_file, print, "in.txt")    # the program passes the real ones
```

The fake `print` takes one value: pass it `fmt(...)`. A test that reaches no effect is cached by its code alone (110).
See [experiments/111-fake-effects.ella](../experiments/111-fake-effects.ella).

## Errors

```python
error("bad input:", line)            # stop with a message
r = try(() => risky())               # (true . value) or (false . message)
if car(r): cdr(r) else: print("failed:", cdr(r))
```

An error isn't a value: `error` raises, unwinding to the nearest `try`, and the program stops if there is none. `try`
is what turns one into a value. A lookup that may miss gives an option instead (see Maps); `ok(v)` and `err(msg)`
results are planned.

An error that stops a program is reported where the file has it: its line and column, the line, a caret under what is
wrong, a short code for its kind, and a hint: for a known slip (the Gotchas below), what a name or a form of Python's
is written as here (`lambda`, `s.upper()`, `max(xs)`: 158), the import that has a name, or the call that passed a value
of the wrong type:

```text
!! b.ella:2:7: error[unbound]: unbound variable lenght
    2 | print(lenght(xs))
      |       ^^^^^^
      = hint: did you mean length?
```

An error met while the program runs also tells the calls that were under way (148b), the nearest first, each at the
line it was called from: a def that called itself is told once, and the library's own aren't.

```text
!! given.ella:1:18: error[type]: + expects integers, got "a"
    1 | def add(a, b): a + b
      |                  ^
      = called: all_plus at line 2, the program at line 3
```

A value in the message is written as you would write it (`[1, 2]`), and a splice's error is at its call; `./eb -v` adds
every position the error names, the prelude's too. The codes:

| code         | what went wrong                                                                                     |
| ------------ | --------------------------------------------------------------------------------------------------- |
| `syntax`     | the file doesn't read: a bracket or string not closed, an indentation, a missing `:`                |
| `unbound`    | a name nothing defines here; the hint is the import that has it, or the nearest name in scope       |
| `reserved`   | `it` or `inspect` where they mean nothing: `it` is a pipeline step's value                          |
| `statement`  | `print x`, for `print(x)`; Python's `return` or `class`; a block that ends with a binding           |
| `splice`     | a splice (`for`, `match`, `record`, your own) refused what it was given                             |
| `arity`      | a function or splice given the wrong number of arguments                                            |
| `twice`      | a name defined twice in one file, imported and defined, or bound twice in a pattern                 |
| `stage`      | a value used at the wrong stage: a bracket's variable outside it, code where a value must be known  |
| `effect`     | a library names an effect (`print`, `read_file` ...): only the program has them; pass one in        |
| `privileged` | a name only the standard library may use                                                            |
| `type`       | a value of the wrong type: the type check's, or an integer and a float mixed                        |
| `instance`   | a type with no instance of the trait an operation needs (`==` on a record that doesn't derive `eq`) |
| `no-match`   | no clause of a `match`, or a pattern, matches the value                                             |
| `index`      | an index out of range, or a list indexed                                                            |
| `zero`       | division by zero                                                                                    |
| `assert`     | an `assert` failed: its sides are shown                                                             |
| `memory`     | the program holds more memory than it may (`--memory=4G`): most often calls without an end          |
| `error`      | the program's own `error(...)`, and anything else                                                   |

## Gotchas

- **There are no methods**: `s.upper()` is `upcase(s)`, `m.keys()` is `map_keys(m)`, `xs.append(x)` is
  `append(xs, [x])`, a new list.
- **`=` binds; it doesn't assign**, unless the name was declared with `var` in the same function. A nested function
  can't use a `var`. Lists, maps and records never change; a builder (`transient`, `push!`, `map_set!`, `freeze!`)
  does: see "for and assert".
- **`m[k]` on a map is an option**, `some(v)` or `none()`, not the value: match it, or index with a key proof.
- **`f [x]` with a space is still `f[x]`**, an index. `for [a, b] in` and `assert [x] == y` are the exceptions.
- **`print x` isn't a call**: write `print(x)`.
- **A line that does nothing is an error**: `x == 3` for `x = 3`, `t + x` for `t += x`, a text where a comment is
  meant.
- **`for k, v in m`** takes a map's entries; of a list of pairs, write `for k . v in xs`, and of one of lists
  `for [k, v] in xs`.
- **A record `p` is made by `make_p(...)`**, not `p(...)`.
- **`xs[k]` indexes a vector, not a list**: `nth(xs, k)`, or `list->vector(xs)` once.
- **A record you declare has no `==`, hash, order or `+` until it derives or writes them** (`@derive(eq, hash)`): see
  Traits.
- **Lambdas are one line.** For more, use a local `def`.
- **`a.b` (without spaces) is a record's field**; a pair is `a . b`, with spaces.
- **Floats and integers don't mix.** `x + 1` on a float is an error; write `x + 1.0`. `x == 1` on a float is always
  false, which is an error too where the types are known.
- **`/` makes a float**, of two integers too: an index or a count is `n // 2`. A file from before `//` (147) is
  rewritten by `./eb fmt --division file.ella`, which says which divisions it can't tell.
- **An unknown escape is an error**: a pattern's `\d` is written `"\\d"`.
- **A `$` can call what the file imports, not what it defines.** `$lift(sum(xs))` runs `sum` while the file is built;
  the file's own functions exist only when it runs, so move one a `$` needs into a library and import it.

## More

- Staging (generating code while the file is built: `$e`, `` `(e) ``, `f[k](x)`):
  [examples/03-staging.ella](../examples/03-staging.ella),
  [examples/06-reading-files.ella](../examples/06-reading-files.ella).
- Writing your own splices (syntax): [examples/05-splices.ella](../examples/05-splices.ella).
- Kernels, functions compiled to C with their bounds checks proved: [reference.md](reference.md) §9.8.
- Every feature has an experiment with its tests, listed in the README's results: [experiments/](../experiments/).
