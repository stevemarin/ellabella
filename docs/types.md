<!-- markdownlint-disable-file MD034 -->

# Types: what a value is, and when it is known

Design note for experiment 90, agreed 18 December 2026. The roadmap's 90 is two things: this design, the type language
written down with 91–94's features and std.ella's functions in it, and a checker for annotations only. This note is the
first, built with 90's checker (§7.3). Inference of unannotated code is 118a's, built (§7.4), and kernels, `code[t]`
and stage −1 are 118b's, built (§13); [staged-types.md](staged-types.md) §2 is 118a's design, and the rest of it
proposes what 118b and later could be. When the language reference (102) is written, this note is folded into it.

## 1. Summary

- **Two concepts, not one merged one.** A _type_ says what a value is; a _stage_ says when it is known. They are
  orthogonal: `n: int` in brackets is an integer known early, `x: int` in parentheses one known when the body runs.
- **Types are values.** `int`, `list[int]` and a record type are ordinary values of type `type`, computed by any code
  that runs early enough, as record descriptors (`declared`) already are.
- **Type parameters are bracket parameters.** `def first[t](xs: list[t]) -> t`, written as Python 3.12 and Mojo write
  generics. A bracket parameter has always meant "known before the body is generated"; a type is one such value. A call
  may leave one out when the later arguments' types determine it: `first(xs)`, but `power[3](x)`.
- **A type parameter only annotations use is erased; one the body uses specializes.** `first` is one function, a value
  like any other; `kernel total[t: type](xs: slice[t])` is a C function per `t`. There is no separate template feature.
- **Traits bound type parameters.** `def biggest[t: ord](xs: list[t]) -> t`; `[t: ord]` is an early parameter, the
  instance, found when `t` is. Instances obey the orphan rule; records derive theirs explicitly; operators are trait
  methods.
- **A structure keeps its instance in its type.** `map[k, v, h: key[k] = key[k]]`, as Rust's `HashMap<K, V, S>`: a map
  built with another hash has another type, so it can't be searched with the default.
- **Checks happen as early as the values are known**: while building for annotations and literals, while generating for
  what a staged key decides, and at a call's entry (a shallow check) for what is known only then.
- **Gradual.** Code without annotations is unchanged: an unknown type is `any`, which matches everything. 90's checker
  propagates, instantiates and checks lambdas against what they're passed to; it doesn't infer (118a does, and there
  `any` is `dynamic()`: [staged-types.md](staged-types.md) §2).
- **Missing is `option[t]`**, not `false` or `nil` (92), and a proof that a key is present is a value, as an index
  proof is.

## 2. What and when

### 2.1 Types are values

A type is a value of type `type`. The type language is ordinary code over such values: `list[int]` is `list` applied to
`int`, as `vector_ref(v, 0)` is `vector_ref` applied to `v` and `0`, and a function may return a type:

```python
def grid_of[t: type](cell: t) -> type: vector[vector[t]]
```

Types are compared with `==`. A record or variant declaration makes a type and binds its name to it, as it binds its
descriptor now.

### 2.2 Stages

Each binder has a stage, which says when its value is known. There are four places to write one:

| written                   | known                                                                                      |
| ------------------------- | ------------------------------------------------------------------------------------------ |
| `$e`, `x = $e`            | while the file is built (stage −1)                                                         |
| a bracket parameter `[k]` | before the function's body is generated: the specialization key                            |
| a parameter `(x)`         | when the body runs                                                                         |
| unmarked                  | whenever it is: an ordinary function called with code generates code (surface-syntax §2.2) |

The last row is what binding-time analysis calls polyvariance, and ellabella already has it: `square(x)` with `x` code
is code. Brackets _require_ early; they aren't the only way to be early. The level check (check.eb) is the type system
of this column; 118b types each stage's code by its erasure (§13), the level check staying check.eb's.

### 2.3 What combining them gives

| feature           | what + when                                            | example                                                       |
| ----------------- | ------------------------------------------------------ | ------------------------------------------------------------- |
| generics          | a bracket parameter of type `type`                     | `def first[t](xs: list[t]) -> t`                              |
| constant generics | a bracket parameter of another type                    | `def power[n: int](x: int) -> int`                            |
| dependent types   | a later parameter's type mentions an earlier value     | `def dot[n: int](xs: vector[float, n], ys: vector[float, n])` |
| `code[t]`         | a `t` one stage later, seen from earlier               | a splice's parameter                                          |
| bounds            | a trait instance, an early parameter found from a type | `def biggest[t: ord](xs: list[t]) -> t`                       |
| specialization    | an early parameter the body uses as a value            | `kernel total[t: type](xs: slice[t]) -> t`                    |

Dependent types are tractable here for one reason: `n` is known before `dot`'s code exists, so each specialization has
a concrete type and checking it is evaluation. Index proofs (36–42) already work this way: `n` bounds every `xs[i]`.
This is the idea of two-level type theory [Kov22]: the compile-time level computes with types as values, and the
run-time level is monomorphic.

## 3. The type language

| type                                                            | values                                                                                                                  |
| --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `int`                                                           | integers, one type at any size (99)                                                                                     |
| `float`                                                         | IEEE doubles (80); never mixed with `int`                                                                               |
| `str`, `sym`, `bool`                                            | strings (UTF-8 bytes), symbols, `true` and `false`                                                                      |
| `nil`                                                           | the value `nil`: the empty list, and what a function run for its effects returns                                        |
| `list[t]`                                                       | `nil` or `cons(x, xs)` with `x: t`, `xs: list[t]`                                                                       |
| `[t1, t2, ...]`                                                 | a list of exactly those elements: `[x, rest] = dequeue(q)`; a `list[t]` when every element is a `t`                     |
| `a . b`                                                         | a pair, `cons(x, y)`: positions are `int . int`                                                                         |
| `vector[t]`, `vector[t, n]`                                     | vectors, of any length or of length `n`                                                                                 |
| `map[k, v]`, `map[k, v, h]`                                     | maps, with the default key instance or `h` (§6)                                                                         |
| `set[t]`, `set[t, h]`                                           | sets (§6)                                                                                                               |
| `option[t]`                                                     | `some(value)` or `none()` (§8)                                                                                          |
| `t1 \| t2`                                                      | a value of either type: a union (118a; [staged-types.md](staged-types.md) §2)                                           |
| `5`, `"r"`, `'north`, `true`, `nil`                             | that one value: a literal type, fitting its base type (staged-types.md §2: symbols and bools in 118a, the rest in 118b) |
| `(t1, t2) -> r`, `(..ts: t) -> r`                               | functions, of fixed arity or with a rest parameter (§10)                                                                |
| records and variants                                            | as declared; generic ones take bracket parameters: `pair[int, str]` (§9)                                                |
| `type`                                                          | types                                                                                                                   |
| `code[t]`                                                       | code for a `t` (§13)                                                                                                    |
| `any`                                                           | anything: what an unannotated name is; it matches every type, both ways; from 118a, `dynamic()`                         |
| `i8` … `i64`, `u8` … `u64`, `f64`, `slice[t]`, `inout slice[t]` | the kernel types (§13), C's                                                                                             |

A record's field types are this language's, read as an annotation's are; `num` (an integer or a float) is retired in
favour of `int` and `float` (118c), and the sized integers and `f64` are a kernel's (an `int` in its range, a `float`).

### 3.1 In the surface syntax

- A parameter `x: t`, a result `-> t` after a function's parameters, and a binding `x: t = e`.
- A type is an expression read in a type position: `list[int]` reads as `(index list int)` already, and the checker
  reads that form back as a type. `[int, str]` is a list of types, `int . int` a pair of them, and `(int) -> bool` the
  one new form, a function type. 118a adds `t1 | t2`, a union: `|` is a new token, read where a type is (as `->` is)
  and an error elsewhere until types are values a program computes (§2.1), binding tighter than `->`, so
  `(int) -> int | str` returns a union. A symbol or bool literal in a type position is a literal type
  (`'north | 'south`), and since 118b an int's or a string's (`5 | 3`, `"a"`).
- The reader writes a type as a datum (`list[int]` is `(list int)`, `[a, b]` `(tuple a b)`, `a . b` `(pair a b)`,
  `(a) -> b` `(fn (a) b)`, and from 118a `a | b` `(union a b)`) and lowers an annotation to an ordinary call, so no
  Core form is new and code a splice builds keeps its annotations: an annotated function's body starts with
  `(typed-entry 'SIG x ...)`, SIG `(f tparams ((x t) ...) result)`, and `x: t = e` is `(typed-value 'x 't e)`. The
  checker reads its signatures from them; when the function runs, `typed-entry` is §7.2's shallow check, and its body
  stays in tail position.
- `->` is a new token. `vector->list` stays a name: `->` followed by a letter in a name is part of it (surface.eb's
  `name-end`), so a result type is written with spaces, `) -> int`.

## 4. Type parameters

### 4.1 Which bracket parameters are types

`[k]` has meant a specialization key of any type since 43 (`power[n]`, 06's `to_mm[table]`), and it still does. A
bracket parameter is a _type parameter_ when it is a type by what is written:

| written                    | is                                                            |
| -------------------------- | ------------------------------------------------------------- |
| `[t]`, `t` in a later type | a parametric type parameter: the body can't use it as a value |
| `[t: ord]`, `ord` a trait  | a parametric type parameter with a bound (§5)                 |
| `[t: type]`                | a type the body may inspect: a specialization key             |
| `[n: int]`                 | a key of type `int`                                           |
| `[k]`, in no later type    | a key of any type, as now                                     |

So `def first[t](xs: list[t])` and `def power[n](x)` mean what they look like, and nothing written today changes.

### 4.2 At a call

A bracket parameter may be left out when the later arguments' types determine it, as Mojo infers parameters [Mojo]:
`first(xs)` with `xs: list[int]` is `first[int](xs)`. One nothing determines is written: `power[3](x)`. When the
arguments' types are unknown (`any`), an inferred type parameter is `any` too, and the call is checked at its entry
(§7.2).

### 4.3 Erased or specialized

An early parameter the body uses only in annotations is erased: `first` is one function, the same for every `t`, and a
first-class value (it may be stored, passed, put in a list), as ML's polymorphic functions are. One the body uses as a
value is a specialization key, as `[k]` always was: each distinct value generates code. That is Idris 2's distinction
between erased and used arguments [Bra21] and Kovács's guaranteed monomorphization [Kov22], chosen by use. A
specializing function can't be stored until its keys are given, as a staged function's key must be given now.

Kernels always specialize, since C has no polymorphism; for ordinary code a trait's instance (§5) may go either way,
and the tiers may later choose by how hot a function is.

### 4.4 Checking a generic body

A parametric body is checked once, at its definition, with `t` opaque:

```python
def first[t](xs: list[t]) -> t:
    car(xs) + 1          # an error while building: + needs a number (§5.4), and t isn't known to be one
```

It is an error even if nothing calls `first`, and it can't be hidden by calling `first` only with integers. In return
the signature is trustworthy: `def same[t](x: t) -> t` can only return `x`, fail or loop, since it can't make a `t`;
`def reorder[t](xs: list[t]) -> list[t]` may drop or repeat elements but never invent one. This is parametricity, which
Zig gives up by checking each instantiation and letting code inspect types [Zig].

A body that needs to look at its type says so, and is checked per specialization, with `t` known:

```python
def same[t](x: t) -> t:
    if t == int: x + 1 else: x          # an error: t is parametric; write [t: type] to inspect it

kernel total[t: type](xs: slice[t]) -> t:
    var acc = if t == f64: 0.0 else: 0  # decided while generating: total[i64] never sees 0.0
    for x in xs: acc = acc + x
    acc
```

| kind        | checked                               | an error is reported at                                                             |
| ----------- | ------------------------------------- | ----------------------------------------------------------------------------------- |
| `[t]`       | once, at the definition               | the definition                                                                      |
| `[t: type]` | per specialization, when `t` is known | the call that made it: while building when `t` is known then, else while generating |

### 4.5 Keys known only when the program runs

Kovács's compile-time level is known at compile time. ellabella also generates while the program runs: 06's
`to_mm[table]` and AoC 2026 day 2's `distance[colors]` are keyed by values the program computes (roadmap §E). A type
that depends on such a key, `vector[float, n]` with `n` from the input, is checked while generating: after the build,
but before the generated code runs. Type parameters inferred from annotated arguments are known while building, so this
touches dependent types and inspected keys only.

## 5. Traits

### 5.1 Traits and instances

A trait is a named set of operations over a type; an instance gives them for one type:

```python
trait ord[t]:
    def compare(a: t, b: t) -> int
    def less(a: t, b: t) -> bool: compare(a, b) < 0     # a default, used unless an instance gives its own

instance ord[point]:
    def compare(a, b): if a.x == b.x: compare(a.y, b.y) else: compare(a.x, b.x)

instance[t: ord] ord[list[t]]:      # generic: lists of anything ordered, element by element
    def compare(xs, ys): ...
```

An instance's own brackets are its early parameters, the same concept again. A trait may require another:
`trait number[t]: ord` (§5.4).

### 5.2 Bounds

`[t: ord]` is shorthand for a second early parameter, the instance: `def biggest[t: ord](xs: list[t]) -> t` means
`def biggest[t, o: ord[t]](xs: list[t]) -> t`, and `compare` in its body is `o`'s. At a call, `t` is inferred and the
instance found: types are values, so finding it is ordinary early code over the instances in scope (§5.3). This is how
Scala reads its context bounds and how Haskell compiles type classes [Wad89]. Several bounds are written
`[t: ord + show]`.

A one-off call may pass an instance explicitly, `sort_by[ord: by_length](words)`, for that call only. A structure that
keeps an instance gets it from its type instead (§6), so an explicit instance can't make a map disagree with itself.

### 5.3 The orphan rule

An instance `trait[type]` may be written only in the module that defines the trait or the one that defines the type:
Rust's rule, which it applies by crate, applied by module. So there is one instance per trait and type everywhere: a
map built in one module and searched in another uses the same hash; importing a library never changes which instance a
call uses; an instance is found in one of two modules, which the language server and the checker know; a cached
generation (32) depends on those two modules' contents, not on what the importing file brought in; and a conflicting
instance is an error where it's written, not when two libraries meet in a program. The costs are Rust's: a program
can't connect a type and a trait it doesn't own (it wraps the type in a record of its own,
`record my_config(c: config)`, and gives that the instance), and a library should derive the common traits for its
types, since users can't add them.

### 5.4 Deriving, and the built-in instances

A record or variant has no instance until it derives or writes one: `@derive(eq, hash, ord, show)` writes the blocks,
field by field in declaration order, as `@derive(eq, show)` writes `point_eq?` and `point_show` now. Plain data has
them built in: `int`, `float`, `str`, `sym`, `bool`, lists, pairs, vectors, options and maps of types that have them,
ordered as 89's `compare` orders them.

The prelude's traits:

| trait       | operations                                               | for                                                      |
| ----------- | -------------------------------------------------------- | -------------------------------------------------------- |
| `eq[t]`     | `eq(a, b) -> bool`                                       | `==`, `match`'s literal patterns                         |
| `hash[t]`   | `hash(a) -> int`                                         | the default key instance                                 |
| `key[t]`    | `hash(a) -> int`, `same(a, b) -> bool`, agreeing         | maps' and sets' keys (§6); `key[t]` from `eq` and `hash` |
| `ord[t]`    | `compare(a, b) -> int`, `less` by default                | `<` and the comparisons, `sort_by`, `min_by`             |
| `show[t]`   | `show(a) -> str`                                         | printing a value as its type wants                       |
| `number[t]` | `ord`, and `zero()`, `one()`, `add`, `sub`, `mul`, `neg` | `+ - *` and unary `-`                                    |

`number` has no `/`: it is integer division on `int` and real division on `float`, so a generic body using it would
mean two things (Python 2's trap); `/` and `%` stay on `int` and `float`, and an `integral` or `fractional` trait can
come later. Literals are monomorphic, since `int` and `float` don't mix (80): `0` is an `int`, and a generic body
writes `zero()`.

### 5.5 Operators are trait methods

`a + b` is `number`'s `add(a, b)`, `a < b` is `ord`'s `less(a, b)`, `a == b` is `eq`'s `eq(a, b)`. A record with a
`number` instance adds with `+`; a smaller trait for one operator (`add` alone, for a vector type) can come with the
first program that needs it. For `int` and `float` the instances are the primitives, and a known type compiles to them
directly, so nothing gets slower.

### 5.6 Untyped code

In code without annotations, a trait method's type isn't known while building, so `compare(p, q)` dispatches when it
runs, on its first argument's type, as Clojure's protocols do. A record knows its type and a primitive value its kind,
so the lookup is a table from type to instance. Typed code resolves the instance while building and never dispatches.

### 5.7 As built (94c)

Every method call dispatches when it runs, typed code too: explicit instances at a call, `number`'s `zero` and `one`
(which take no argument to dispatch on) and a trait requiring another came with 94d (§5.8); typed calls are resolved
while building since 94e (§5.9).

- `trait pretty[t]:` and its defs bind `pretty-trait` at stage −1 to a descriptor and define each method as a function
  that asks `instance_method('pretty, x)` for its first argument's instance, and errors if there is none
  (`pretty: no pretty instance for 1.5`). A def with a body is the method's default. The method's signature is
  `pretty[t: pretty](x: t) -> str`, so the checker finds a call on a type with no instance while building.
- `instance pretty[int]:` and `instance[t: pretty] pretty[list[t]]:` define each method as its own function and enter
  it in a table kept while the program is expanded (lib/expand.eb, state 45), keyed by the method and the type: a
  record's tag (a variant's cases', an option's `some` and `none`), or a kind
  (`int float str sym bool list vector map fn`). A method the instance leaves out is the default. The orphan rule, a
  second instance, a missing method and one the trait lacks are errors while expanding.
- The prelude's traits have no functions of their own: `==` asks a record's `eq` instance, a map's key and `hash(x)`
  its `hash`, `compare` and `<`, `<=`, `>`, `>=` its `ord`'s `compare`, `show` and `print` its `show`, and `+ - *` and
  unary `-` its `number`'s `add sub mul neg`. runtime/eb.c asks the evaluator (`eb_instance_of`), and remembers the
  answer for the implementation's own records.
- A record or variant a `.ella` file declares has none of these until it derives or writes them; `==` or a key on one
  is an error while building where the checker knows the type, and when it runs. Printing one without a `show` instance
  prints it as data (`#<bare 1>`; since 152 `make_bare(1)` in a `.ella` program), so a value is always printable. Other
  records (the prelude's and the S-expression files') keep 94b's: compared and hashed field by field.
- `@derive(eq, hash, ord, show)` writes `point_eq?`, `point_hash`, `point_compare` and `point_show` and makes them the
  instances: `==` on each field, `hash` of the list of fields, `compare` on it (a variant's cases in declaration order
  first), and `(point x: 1 y: 2)`.
- `compare` is a primitive (it was std.ella's), and `<` has its order: strings, symbols, booleans, lists and vectors as
  well as numbers, and records through `ord`.

### 5.8 As built (94d)

Instances chosen rather than found, at run time as 94c's are; resolving typed calls to an instance's functions while
building, and passing a body's instances on to what it calls, came with 94e (§5.9).

- `instance case_blind: key[str]:` defines a named instance: its methods, and `case_blind`, an instance as a value
  (`(%instance key (str) ((hash . f) (eq . g)) case_blind)`). It is no type's, so no orphan rule applies; the trait's
  methods it lacks are errors, as for a type's own.
- `f[ord: by_length](a)` calls `f` with the instance (the label is the reader's, for the reader of the call). The bound
  is not an extra parameter, as §5.2 planned: `f` stays a function of its own arguments, first-class, and a call
  without instances is the call it was. Instead a typed def whose type parameters have bounds checks, when its body
  uses a bound's names, whether its call was given instances, and if so runs its body with those names trying the
  instance first for a value of the instance's type. The names: `compare < <= > >=` for `ord`, `==` for `eq`, `hash`,
  `show`, `+ * zero one` for `number` (not `-`, which is also unary `-`), and a program's trait's methods.
- `zero()` and `one()` are `number`'s, with no argument to dispatch on: without an instance they are an error when they
  run. The checker gives a call of a function whose body uses them the instance of each bound whose type it knows,
  `int`'s and `float`'s too. 90's rule that a number's literals fit a `t: number` went with 118b's literal types
  ([staged-types.md](staged-types.md) §3.1): `sum` returns `zero()`, so `sum(nil)` needs the call's type.
- `trait ranked[t: ord]:` requires `ord`: `instance ranked[card]` is an error until `card` has `ord`, and a bound
  `[t: ranked]` gives `t` `<`.

### 5.9 As built (94e)

- A call of `compare`, `<`, `<=`, `>`, `>=`, `==`, `+`, `-` or `*`, or of a program's trait's method, whose first
  argument's type the checker knows, and whose type has the instance, calls the instance's function: `a < b` on cards
  is `(< (card_compare a b) 0)`, `pretty(c)` is `pretty/card/pretty(c)`. Nothing is looked up when it runs (the
  primitive `instance_lookups()` counts the lookups runtime/eb.c makes, for a test). Untyped code dispatches as in 94c.
- A typed def with bounds that is given instances gives them in turn to the typed defs with bounds it calls that share
  one of its traits, and to itself: `max_by[ord: by_length]` reaches `best_by`'s `compare`, and a function whose callee
  takes `zero()` is given the checker's instance and passes it on. A callee must be defined before its caller (the
  caller's expansion asks which of its names are such defs).
- In such a body `-x` reads as `negate(x)`, apart from `a - b`, so `-` is among `number`'s names: `neg` for one, `sub`
  for the other.

## 6. Structures keep their instance in their type

A map's layout depends on the hash it was built with: searched with another, it misses, silently. So a map's type
carries its key instance, as Rust's `HashMap<K, V, S>` [Rust] and C++'s `unordered_map<K, V, Hash, Eq>` do:

```python
map[k, v, h: key[k] = key[k]]       # the default: k's own instance, from its derived hash and eq
set[t, h: key[t] = key[t]]

m = empty_map[h: case_blind]        # m: map[str, int, case_blind]
m2 = map_set(m, "Apple", 1)         # h from m's type
map_get(m2, "APPLE")                # found
union(m2, empty_map)                # an error: case_blind against key[str]
```

`key` bundles the hash with the equality that must agree with it: a case-blind hash with case-sensitive equality would
make `"Apple"` and `"APPLE"` collide without being one key. The instance is chosen once, when the structure is made;
every operation gets it from the structure's type. It is an early parameter, so code using `m` specializes to
`case_blind` or is passed it (§4.3), and the map value holds only its entries: plain data, which an image (32) and a
compiled unit (63) take as they do now.

For code without types, a map made with an instance other than the default also stores its name, a symbol (data), and
an operation from untyped code compares it with the instance it would use: a mismatch is an error
(`map_get: m is keyed by case_blind, not key[str]`), not a miss. A default map stores nothing, so today's maps don't
change. Two maps of different instances are different types, so `==` and `union` on them are an error, in typed code
while building and in untyped code by the name. A map prints in its instance's hash order. The same shape serves an
ordered structure later: `sorted_map[k, v, o: ord[k] = ord[k]]`.

This changes roadmap 94b, which planned the hash per key type; 94b is the default (structural, xxHash or wyhash, over
any data) and the key instances.

As built (94b): the default only. A key is any data but a function, hashed structurally by runtime/eb.c's `eb_key_hash`
(wyhash's mixing) and compared by `equal?`; the `key` trait holds for every type but a function's. A map's keys come
out in the order they were added, so "a map prints in its instance's hash order" above no longer holds: no order
follows a hash. A program's own instances came with 94c (§5.7): a record's `eq` and `hash` decide which keys a map
holds as one.

As built (94d): a map's instance is in the map, not its type. `empty_map[h: case_blind]` makes a map keyed by
`case_blind` (the primitive `map-keyed`), which every operation on it uses, typed or not: untyped code uses the map's
instance rather than erring, so a lookup never misses by using the wrong hash. `==` of two maps keyed differently, and
std's `union`, `intersection` and `difference` of such sets, are errors when they run. The map holds the instance
itself, not its name, so it has no builder and an image can't hold it yet. Keeping the instance in the map's type, so
those are errors while building, came with 94e.

As built (94e): `map[k, v, h]`, `h` a named instance (`set[t, h]` for a set). `empty_map[h: case_blind]` is a
`map[str, v, case_blind]`, its key type the instance's; `map[k, v]` written, and `empty_map`, are keyed by `k`'s own.
The primitives on maps and std's map and set functions take `h` as a type parameter (`map_set[k: key, v, h]`,
`union[t, h](a: set[t, h], b: set[t, h])`), so an instance goes through them, and `union` of a case-blind set and a
default one, `==` of two such maps, or a case-blind map where a `map[str, int]` is wanted are errors while building.
The checker learns a named instance from the file it checks; one from an imported module is unknown, so its maps are
`any`. A map set with a key equal to one it holds keeps the key it had, as Python's and Rust's do.

## 7. Checking

### 7.1 As early as the values are known

| what                                                        | checked                                                                        |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------ |
| annotations, literals, `$` values                           | while the file is built, before the program runs (with check.eb's level check) |
| what a staged key decides (`[t: type]`, `vector[float, n]`) | while generating, once per key                                                 |
| an argument whose type is unknown (`any`)                   | at the annotated function's entry, shallowly                                   |

### 7.2 Shallow checks at run time

An annotated function checks each parameter whose argument wasn't proved while building, on entry and shallowly: its
outer shape only (`int?`, `str?`, `pair?` or `null?` for a list, the record's type; from 118a, `==` for a literal type
and any member's check for a union), not a list's every element. The error names the function and the parameter:
`first: xs is a list[t], got 3`. This is Reticulated Python's "transient" semantics [VSc17]: cheap, and it makes an
annotation mean something when untyped code calls typed code. A staged parameter is checked once, when generating. A
check the build proved is to be dropped, so typed code calling typed code pays nothing; 90 checks every annotated
parameter on entry, since a callee can't yet tell a proved call from another (an entry for typed callers is the later
step). A record's name checks the record, its declaration's own (118c: two modules' `point`s are two types); a
variant's, its cases, which the annotation carries, since a case's value doesn't say its variant. Compiled, each check
is a C test of the value's tag, and the check itself runs only when one fails (118c), so it costs a test, not a call. A
record's constructor checks its fields' declared types the same way. While generating, an argument that is code is a
later stage's, so a specialization's later parameters aren't checked inside it. Deep checks (every element, wrappers
for functions, as Typed Racket's contracts) are left out: they cost a walk per call.

### 7.3 What 90's checker does

It is gradual and bidirectional: an expression's type is known when it is a literal, an annotated name, a call of an
annotated function or a typed primitive, or built from those; everything else is `any`. An error needs two known types
that disagree.

It finds:

- `def f(x: int) -> str: x` (an `int` returned as a `str`), and `f("a")`;
- `y = x + 1` and then `-> str: y`: a type propagates through `=` in a block (that is reading a type off, not inferring
  one);
- `filter(even?, ["a"])` with `even?` annotated `(int) -> bool`: a polymorphic signature, `filter[t]`, instantiated at
  the call by unifying its parameters' types with the arguments';
- `map(fn(x): x + 1, ["a"])`: a lambda checked against the type it's passed as, so its `x` is a `str` and `x + 1` is an
  error.

It doesn't find what flows through code without annotations: `def g(x): x + 1` has an unknown type, so `g("a")` passes
while building and fails when it runs. Inferring `g`'s type is 118a's.

What 90 settled while building it:

- **Errors stop the build**, as level errors do (`!! type check failed`), after the level check of the whole file;
  `check(source, file)` returns them as data. A deliberate mistake that a test wants at run time is `unchecked(e)`, as
  a level error is (52, 80, 86).
- **A primitive's type parameter in untyped code is a join.** `map_set(m, 'a, 1)` then `map_set(m, "b", 2)`, or a fold
  from `nil`, gives `map_set`'s or `foldl`'s `t` two types; in untyped code that `t` is `any`, not an error. 118a makes
  it a union (staged-types.md §2). An annotated function's `t`, and every `t` in an annotated function's body, must be
  one type, so `filter(even?, ["a"])` is an error.
- **A rest argument of an unbounded `t` is a join** too: `vector(1, "a")` is a `vector[any]` (118a's: staged-types.md
  §2), but `1 + "a"` breaks `+`'s bound.
- **A number's literals were a `t: number`'s** in 90, so `sum[t: number]` could return `0`; 118b dropped the rule with
  literal types (staged-types.md §3.1), and `sum` returns `zero()`.
- **`<` and the arithmetic are `number`'s, not `ord`'s**, as the runtime's are: `min`, `max`, `minimum`, `maximum` and
  `abs` are `[t: number]`; `compare` and what takes `[k: ord]` (`sort_by`) are `ord`'s.
- **`[t: type]` is refused** until 118b specializes on types; a `[n: int]` key is checked when generating.
- **Only built-in traits** bound a parameter in 90: a program's traits and instances came with 94c (§5.7).

It needs the primitives' types (builtins.eb, §10), the prelude's traits (§5.4) and std.ella's signatures (§11).

### 7.4 What 118a adds

Unannotated code is checked by success typing ([staged-types.md](staged-types.md) §2): the checker infers what each def
returns (level 0: its parameters `any`), joins branches to unions instead of `any`, narrows on tests, skips a branch
that can't run, and reports only a use that can never succeed. It finds an option used as a number (`parse(s) + 1`
where `parse` returns `parse_int(s)`), `m[k]` used as its value, a list as a key of a map whose keys are strings, a
condition that can't be a bool, the wrong number of arguments to an unannotated def, a field the record doesn't have,
and a `match` over an annotated union of literals missing one; a record's declared field types are its fields' types. A
run-time type error the check can't see (a value through an untyped parameter) is explained by it:
`x is an option[int] when double is called at line 8, from parse("21") at line 7`. 90's pass runs first and alone
supplies instances, so they come only from annotations and literals; experiments 52, 58, 92 and 94d mark their
deliberate run-time errors `unchecked`.

### 7.5 What 118c adds

The run time knows the checker's types. A record is its declaration: its tag is its name qualified by its module
(printed as the name), and an annotation's record names are their tags, so the checker and the shallow check agree on
which `point` is meant. A constructor checks its fields; an annotated function's entry checks compile to tag tests; a
field read on a record an annotation gives is its one `record-get` (which checks the tag, so an annotated result that
broke its promise is an error there, not a wrong value). `./eb --check-inferred` checks, where each unannotated def is
called (not in tail position, so loops keep running in constant space), the result the checker inferred for it, and
`tests/golden.py --check-inferred` runs every experiment so: none fails, which staged-types.md §2 asked before
instances are resolved from inferred types. An annotated result isn't checked when it returns, and it is what a planted
wrong inference (experiments/118c/lie.ella) breaks.

## 8. Options, and proofs that a key is there

What may be missing is an `option`:

```python
variant option[t]:
    some(value: t)
    none()
```

`m[k]` on a map is an `option[v]`; `map_get(m, k, default)` stays a `v`. std.ella's functions that return a value or
`false` return an option: `find`, `grid_get`, `grid_find`, `parse_float`, `parse_int`, and the primitive `assoc`.
`map_get(m, k)` without a default goes, since its `nil` for a missing key can't be told from a stored `nil`. That
migration is 92's, and it changes experiments 74 and 89.

A lookup that is known to hit is a `v`, not an `option[v]`: where a proof says `k` is in `m`, as an index proof removes
a bounds check (36–42). The proof is a value, as index proofs are, not a type the checker narrows by following control
flow (type tests narrow, as 94's `record-of?` does: staged-types.md §2; key presence doesn't): `for k in map_keys(m)`
gives `k: key_of[m]`, `map_has?(m, k)` that held gives one, a key just set gives one, and `m[k]` with `k: key_of[m]` is
a `v`. Flow narrowing (TypeScript's) would make the checker follow every `if`, which is more than 90's and 92's checker
should; a proof value is something it can read off a type.

As built (92): the proof is a value at run time too, a record `(key-in map key)`, so what `m[p]` returns never depends
on what the checker inferred; `index` sees the proof and returns `v`, after checking its key is in `m` (a proof for
another map is an error, not a wrong value). So `map_keys(m)` stays a list of keys, and `keys_of(m)` is its proofs;
`map_has?` stays a `bool`, and `key_in(m, k)` is `some(proof)` or `none()`; `key(p)` is the key. A key just set gives
no proof yet. `map_get(m, k)` without a default stays, and so does `assoc`'s `#f`: the implementation's own libraries
use both. The checker types `keys_of(m)` as `list[key_of[m]]` and `key_in(m, k)` as `option[key_of[m]]` when `m` is a
variable (`key_of[any]` otherwise, which fits any map), and `m[k]` as `any` when `k`'s type is unknown, since it may be
either (from 118a, the union `option[v] | v`). A proof's type names a variable, so a proof that outlives its map's name
(returned from a function) is `key_of[any]` there.

## 9. 91–94 in these types

| step                      | in the type language                                                                                                                                                                                                                                                                                                          |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 91 `match` on patterns    | each clause's pattern is typed against the matched value's type, and binds its names at their parts' types; a literal pattern needs `eq` on that type; a guard is a `bool`; a `match` over a variant whose type is known covers every case (unless a `_` or name clause does)                                                 |
| 92 options and proofs     | `option[t]` (§8); `m[k]: option[v]`, or `v` with `k: key_of[m]`; a `some(v) => e` lambda or `>>>` step is a pattern of `option[t]`                                                                                                                                                                                            |
| 93 lookups in a known map | staging: the generated `if k == k1: v1 ...` has `map_get`'s type, an `option[v]` after 92                                                                                                                                                                                                                                     |
| 94 records                | `record pair[a, b](first: a, second: b)` and `variant tree[t]: leaf() \| node(left: tree[t], value: t, right: tree[t])` take bracket parameters; `p.x` is resolved by `p`'s type, and checked when it runs where that is unknown; `p with x: 3` has `p`'s type; a record pattern `point(x, y)` is typed as the constructor is |

As built (94): records aren't generic yet (no bracket parameters), and their fields' types aren't the checker's (a
field is `any`; `num` is retired by 99, not checked). The checker knows a record from its constructor,
`make_point: (any, any) -> point`; `(record-of? v 'point)` narrows `v` in an `if`, and `p.x` and `p with x: 3` expand
to such tests, so on a `p` whose record is known a field the record lacks is an error while building. A top-level
`p = make_point(...)` gives `p` its record's type; other untyped top-level values stay `any`.

## 10. Primitives and rest parameters

Each primitive gets its type in builtins.eb, beside its name: `string_length: (str) -> int`,
`vector_ref[t]: (vector[t], int) -> t`, `map_set[k, v, h]: (map[k, v, h], k, v) -> map[k, v, h]`. A primitive that
takes any number of arguments has a rest parameter, which the surface syntax gets too, written as a list pattern's rest
is:

```python
def string_append(..parts: str) -> str      # parts: list[str] in the body
def print(..xs: any) -> nil
def max[t: number](x: t, ..more: t) -> t
```

Core's `fn` has no rest parameters (only a `def~` splice takes a rest), so 90 writes them only in primitives' types, as
`(.. t)` in builtins.eb's `types`; a user function with one is a later step's. `print` takes `any` and shows each value
in the default form unless its type has a `show` instance.

The effects stay values passed to `main` (26), typed as the functions they are: `print: (..xs: any) -> nil`. Typing
what a function may do (an effect system) isn't part of this design.

## 11. std.ella's functions

As they will be declared, after 92's options. `pos` is `int . int`, a grid's position.

```python
# lists
filter[t](ok?: (t) -> bool, xs: list[t]) -> list[t]          reject: the same
reverse[t](xs: list[t]) -> list[t]
any?[t](ok?: (t) -> bool, xs: list[t]) -> bool               all?: the same
find[t](ok?: (t) -> bool, xs: list[t]) -> option[t]
count[t](ok?: (t) -> bool, xs: list[t]) -> int
counts[t: key](xs: list[t]) -> map[t, int]
take[t](xs: list[t], n: int) -> list[t]                      drop: the same
last[t](xs: list[t]) -> t
zip[a, b](xs: list[a], ys: list[b]) -> list[a . b]
append_all[t](xss: list[list[t]]) -> list[t]
unique[t: eq](xs: list[t]) -> list[t]
sort[t](less?: (t, t) -> bool, xs: list[t]) -> list[t]
sort_by[t, k: ord](key: (t) -> k, xs: list[t]) -> list[t]
min_by[t, k: ord](key: (t) -> k, xs: list[t]) -> t           max_by: the same
group_by[t, k: key](key: (t) -> k, xs: list[t]) -> map[k, list[t]]
partition[t](ok?: (t) -> bool, xs: list[t]) -> [list[t], list[t]]
windows[t](xs: list[t], n: int) -> list[list[t]]
enumerate[t](xs: list[t]) -> list[int . t]

# numbers
sum[t: number](xs: list[t]) -> t                             product: the same
abs[t: number](n: t) -> t
min[t: number](a: t, b: t) -> t                              max: the same
minimum[t: number](xs: list[t]) -> t                         maximum: the same
parse_int(s: str, base: int = 10) -> option[int]
int->string(n: int, base: int) -> str

# order
compare[t: ord](a: t, b: t) -> int                           ord's method
string_less?(a: str, b: str) -> bool

# strings
split(s: str, sep: str) -> list[str]
split_spaces(s: str) -> list[str]                            split_lines, chars: the same
join(strs: list[str], sep: str) -> str
trim(s: str) -> str                                          upcase, downcase: the same
starts_with?(s: str, p: str) -> bool                         ends_with?, contains?: the same
string_index(s: str, t: str) -> int
repeat_string(s: str, n: int) -> str
parse_float(s: str) -> option[float]                         (string->number split, 118a: string->int, string->float)
number->string[t: number + show](n: t) -> str

# maps
map_entries[k, v, h](m: map[k, v, h]) -> list[k . v]
map_values[k, v, h](m: map[k, v, h]) -> list[v]
map_from[k: key, v](pairs: list[k . v]) -> map[k, v]
map_update[k, v, h](m: map[k, v, h], key: k, f: (v) -> v, default: v) -> map[k, v, h]

# sets
set[t: key](xs: list[t]) -> set[t]
add[t, h](s: set[t, h], x: t) -> set[t, h]                   remove: the same
has?[t, h](s: set[t, h], x: t) -> bool
union[t, h](a: set[t, h], b: set[t, h]) -> set[t, h]         intersection, difference: the same
set_items[t, h](s: set[t, h]) -> list[t]
set_size[t, h](s: set[t, h]) -> int

# queues
empty_queue[t]: queue[t]
enqueue[t](q: queue[t], x: t) -> queue[t]
dequeue[t](q: queue[t]) -> [t, queue[t]]
queue_empty?[t](q: queue[t]) -> bool
empty_deque[t]: deque[t]
push_front[t](d: deque[t], x: t) -> deque[t]                 push_back: the same
pop_front[t](d: deque[t]) -> [t, deque[t]]                   pop_back: the same
deque_empty?[t](d: deque[t]) -> bool
empty_heap[p: ord, t]: heap[p, t]
heap_push[p: ord, t](h: heap[p, t], priority: p, x: t) -> heap[p, t]
heap_pop[p: ord, t](h: heap[p, t]) -> [p, t, heap[p, t]]
heap_empty?[p, t](h: heap[p, t]) -> bool

# grids: grid[t] is vector[vector[t]]
grid(text: str) -> grid[str]
grid_width[t](g: grid[t]) -> int                             grid_height: the same
grid_in?[t](g: grid[t], x: int, y: int) -> bool
grid_get[t](g: grid[t], x: int, y: int) -> option[t]
grid_set[t](g: grid[t], x: int, y: int, v: t) -> grid[t]
neighbours[t](g: grid[t], x: int, y: int) -> list[pos]       neighbours8: the same
grid_positions[t](g: grid[t]) -> list[pos]
grid_find[t: eq](g: grid[t], v: t) -> option[pos]
```

What writing them down shows:

- `queue`, `deque` and `heap` become types of their own (records over the pairs they are now), so a queue can't be
  passed where a deque is wanted. A set stops being a map of `show` texts (89) once keys may be any data with a `key`
  instance (94b), and then `set[t]` is `map[t, nil]` underneath.
- 89's heap compares priorities with `<`, so its priorities are numbers; `[p: ord]` lets them be anything ordered, a
  pair of a cost and a tie-breaker included.
- `string->number` returned an `int` or a `float`, which no single type is; it split into `string->int` and
  `string->float` (decided 21 December 2026, done in 118a), std.ella's `string->float` returning an option (the
  primitive's `#f` for a non-float hidden under it); a caller for an integer writes `string->int(s, 10)`. Since 103
  std.ella's are `parse_float` and `parse_int`.
- `sum` of an empty list is `zero()`: a `[t: number]` body can't write `0`.

## 12. Choices this design makes, and their costs

- **One instance per trait and type** (§5.3) costs wrapper records for types a program doesn't own.
- **Records derive every instance explicitly** (§5.4): a record without `hash` can't be a key outside its module, so
  libraries should derive the common traits.
- **Operators overload through traits** (§5.5): `+` on records is possible, and `+` on `int` and `float` must stay
  exactly as fast, which it does where the type is known; in untyped code `+` dispatches on its arguments as it does
  now.
- **Untyped code dispatches trait methods when it runs** (§5.6): a table lookup per call there, nothing in typed code.
- **Shallow checks** (§7.2) cost a tag test per unproved annotated parameter, and say nothing about a list's elements.
- **No narrowing on key presence** (§8; type tests do narrow): a proof is a value, so `if map_has?(m, k): m[k]` gets
  its proof from the `map_has?` that held, not from the checker following the `if`.

## 13. What is 118a's and 118b's, not 90's

- **Inference** (118a, built: §7.4): success typing for unannotated code, as [staged-types.md](staged-types.md) §2
  describes, with std.ella's annotations and builtins.eb's types as the declared types, and the language server (107)
  showing them. Hindley–Milner was the first plan, dropped (21 December 2026) because it rejects programs that run.
- **Literal types of ints and strings** (118b, built): `5`, `"a"`, and the pure primitives run on each combination of
  members ([staged-types.md](staged-types.md) §3.1).
- **Kernels as the subset** (118b, built): the kernel checker is types.eb's `kernel-check`, which cgen.eb calls before
  deriving C types: `i64` is an `int`, a sized int an `int` with a range refinement (`u8` is `int` in 0..255), `f64` a
  `float`, a slice a `vector[t]`. Its errors are the ones cgen.eb's unification gave; what it passes and C types can't
  is a checker bug cgen.eb reports as one. Index proofs stay cgen.eb's.
- **`code[t]` for generators** (118b, built): `code[t]` is `t` one stage later, not a separate kind of type: a bracket
  and `run` are typed as their erasure, a staged function as its erasure's function, and `--erase-check` types each
  piece generated (a `run`'s code, `f[k]`'s function) to report where it disagrees with its erasure's type, as
  MetaOCaml's and Scala 3's well-typed generators would guarantee [Stu21].
- **Stage −1** (118b): splices' and `$`'s code checked when it runs (its errors come while building); static types
  there wait, as typing it fully is research (typed macros, open code under let-insertion).

## 14. Open questions

- **Conditions**, decided (21 December 2026): only `true` and `false` are conditions, at run time and in the checker
  (90b), so `if xs:` with a list is an error and narrowing comes only from tests.
- **A rest parameter's type at a call** when the arguments' types differ, decided with 118a
  ([staged-types.md](staged-types.md) §2): an unbounded `t` is a union, and a bounded one bound to two different types
  is an error (`max(1, 2.0)`).
- **Explicit instances at a call** (`sort_by[ord: by_length]`) are allowed for parameters no structure keeps; the rule
  that tells which is "a bound on a structure's type parameter comes from the structure's type", to be checked against
  real programs.
- **Specializing an instance or passing it** in ordinary code (§4.3): which by default, and whether the tiers choose.
- **The default hash's order** (94b), decided: a map's keys come out in the order they were added, whatever the hash,
  so changing the hash reorders nothing.

## 15. Prior art

- **Two-level type theory** [Kov22, Kov24]: types as compile-time values, a monomorphic run-time level, polymorphism
  staged away; the 2024 paper's run-time language has no closures, as kernels haven't.
- **Mojo** [Mojo]: `fn f[T: Trait, n: Int](x: T)`, compile-time parameters in brackets, types and values alike,
  inferred from arguments; the closest syntax to this design.
- **Zig** [Zig]: generics as `comptime` parameters whose values are types, checked per instantiation; the source of
  "types are values", and of the warning about parametricity.
- **Idris 2** [Bra21]: quantities on binders, erased (0) or used, implicit type arguments erased by default: early and
  erased are separate questions.
- **Julia** [Bez18]: specialization on run-time types, `Val{n}` turning a value into a type to specialize on it.
- **Terra** [DHA+13]: types as Lua values, computed by Lua to generate a specialized type per input.
- **Scala 3, MetaOCaml** [Stu21]: `Expr[T]`, `Type[T]`, `code t`: well-typed generators build well-typed code.
- **Binding-time analysis as type checking** [DP99]: the level check's lineage, and polyvariance.
- **Type classes** [Wad89] and **Rust's traits** [Rust]: dictionary passing, coherence and the orphan rule, and
  `HashMap<K, V, S>`.
- **Reticulated Python** [VSc17]: transient (shallow) checks for gradual types.

## References

- **[Bez18]** Jeff Bezanson, Jiahao Chen, Benjamin Chung, Stefan Karpinski, Viral B. Shah, Jan Vitek, Lionel
  Zoubritzky. Julia: Dynamism and Performance Reconciled by Design. OOPSLA 2018.
  https://benchung.github.io/papers/jlov.pdf
- **[Bra21]** Edwin Brady. Idris 2: Quantitative Type Theory in Practice. ECOOP 2021. https://arxiv.org/abs/2104.00480
- **[DHA+13]** Zachary DeVito, James Hegarty, Alex Aiken, Pat Hanrahan, Jan Vitek. Terra: A Multi-Stage Language for
  High-Performance Computing. PLDI 2013.
- **[DP99]** Rowan Davies, Frank Pfenning. A Modal Analysis of Staged Computation; and Mini-ML2, binding-time analysis
  as type checking. https://www.cs.cmu.edu/~fp/papers/CMU-CS-99-153.pdf
- **[Kov22]** András Kovács. Staged Compilation with Two-Level Type Theory. ICFP 2022. https://arxiv.org/abs/2209.09729
- **[Kov24]** András Kovács. Closure-Free Functional Programming in a Two-Level Type Theory. ICFP 2024.
  https://andraskovacs.github.io/pdfs/2ltt_icfp24.pdf
- **[Mojo]** Modular. Mojo manual: parameters. https://docs.modular.com/mojo/manual/parameters
- **[Rust]** The Rust Reference: trait implementations and coherence (the orphan rule); `std::collections::HashMap`.
  https://doc.rust-lang.org/reference/items/implementations.html
- **[Stu21]** Nicolas Stucki, Jonathan Immanuel Brachthäuser, Martin Odersky. Multi-Stage Programming with Generative
  and Analytical Macros. GPCE 2021. https://se.cs.uni-tuebingen.de/publications/stucki21multistage.pdf
- **[VSc17]** Michael M. Vitousek, Cameron Swords, Jeremy G. Siek. Big Types in Little Runtime: Open-World Soundness
  and Collaborative Blame for Gradual Type Systems. POPL 2017.
- **[Wad89]** Philip Wadler, Stephen Blott. How to make ad-hoc polymorphism less ad hoc. POPL 1989.
- **[Zig]** Loris Cro. What is Zig's comptime? https://kristoff.it/blog/what-is-zig-comptime/
