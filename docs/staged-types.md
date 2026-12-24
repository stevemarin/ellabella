<!-- markdownlint-disable-file MD034 -->

# Staged types: known values, keys, capabilities and erasure

Design note, proposed 21 December 2026. §2, 118a's design, is built (118a, 21 December 2026) but for level 1, which
waits (§2's last point); §3.1's literal types and §6's erasure typing are built (118b, 22 December 2026), with
`[t: type]` and `vector[t, n]`'s literal parameters left; the rest is not yet. It builds on [types.md](types.md) (90's
design) and is about what 118a, 118b and the steps after them could be. Four ideas, each from recent work on types and
staging, and each fitting something ellabella already has:

1. **Known values are types** (§3): a value known while building or generating is its own most precise type.
2. **Keys of any container** (§4): `key_of[x]`, 92's key proofs, generalized to vectors, grids and kernels' slices, so
   one kind of value replaces map key proofs and index proofs.
3. **Capabilities in types** (§5): a function's type lists the capabilities it uses, so a pure function is one whose
   type says so.
4. **Erasure is the staging rule** (§6): a staged function has its erasure's type, and well-formed levels plus a
   well-typed erasure mean the generated code is well-typed.

A fifth, locality as a mode beside types (§11), is to explore with 125's memory research before deciding.

In one sentence: a type says what is known about a value and when it's known, and a function's type also says which
capabilities it uses.

## 1. Summary

- Most programs still have no annotations. Types appear in hovers, error messages, and signatures where a library wants
  to promise something.
- Nothing new is a separate language: types are values (types.md §2.1), splices generate code, capabilities are
  arguments (26). The new syntax is unions and literal types (`int | str`, `'north | 'south` in 118a; `5 | 3` in 118b),
  a capability set on a function type, `->{read_file}`, and a container in `key_of[...]` that isn't a map.
- Code the checker can't type stays dynamic and runs as it does now (§2), apart from 90b's conditions.
- Examples here are sketches: function names such as `positions` and `filter_some` are proposed, not std.ella's yet,
  and the AoC program in §7 is rewritten to show the ideas, not today's examples/aoc/2026/day02.ella.

## 2. The base: gradual inference (118a)

This section is 118a's checker, agreed on 21 December 2026 after a brainstorm on the 20th, and the one place it is
described: the roadmap's row says what is built and how it is tested, and types.md describes the type language and 90's
checker. It replaces the Hindley–Milner inference the roadmap first planned, which rejects programs that run, such as a
list of mixed types. Four rules, from which the rest follows:

1. **An error only where a use can never succeed.** An inferred type is `dynamic(t)`: `t` is what inference found, and
   a use is an error only when `t` and what the use accepts share no value. This is Elixir's rule for its `dynamic()`
   [CDV23, Eli26]; Dialyzer [LS06] and Luau's new solver [Luau22] report only definite failures too.
2. **An annotation is a promise**, checked by 90's `fits` while building and, when the annotated function runs, by
   types.md §7.2's shallow check at its entry, as Elixir's strong arrows are.
3. **Conditions are bools** (90b): only `true` and `false` are conditions, so narrowing comes from tests, never from
   truthiness, and a condition that can't be a bool is a definite error.
4. **Staging stays dynamic until 118b.** Code in brackets is `code[dynamic]`, and `run`'s and `eval`'s results are
   dynamic. Since 118b they are their erasure's (§6). A splice's output is stage 0 code after expansion, so it is
   checked like any other, its errors pointing at the splice.

In detail:

- **Unions.** Where 90 joins two types to `any` (`join`, `soften!`), 118a makes a union (`int | str`); `none` is the
  empty type, `error(...)`'s. A union is shown as it is, in hovers and errors, and a program may write one in an
  annotation (`x: int | str`): a type fits a union when it fits a member, and a union fits a type when every member
  does. Missing is still `option[t]` (92), not `t | nil`.
- **`any` is `dynamic()`.** A written `any` (`print(..xs: any)`, `option[any]`) and an unannotated parameter are the
  same type: nothing known. There is no separate top type.
- **Symbols and bools are literal types.** A symbol literal, `true` and `false` are types with one value:
  `dir: 'north | 'south | 'east | 'west`, and `bool` is `true | false`. A literal fits its base type (`'north` fits
  `sym`), not the other way, and its shallow check is `==`. A symbol inferred in a variable keeps its literal type; in
  a container it widens (`['north, 'south]` is a `list[sym]`), so an enum comes from an annotation. Literal types of
  ints and strings, and computing with them, are 118b's (§3.1).
- **Narrowing is on tests**: `null?`, `pair?`, `int?`, `str?`, `sym?`, `record-of?`, `==` against a symbol or a bool,
  and a `match`'s patterns narrow in the branch they hold in (`if dir == 'north:` gives `dir: 'north` there and takes
  `'north` out of `dir`'s union in the else branch). Key presence doesn't: a lookup known to hit gets its proof from a
  value (types.md §8), so `map_has?` narrows nothing.
- **A branch that can't run** (its condition's type `true` or `false`) reports no errors, as in Dialyzer; the language
  server says it never runs.
- **Exhaustive matches** are a rule of the language beside rule 1, as 90b's conditions are: a `match` that leaves out a
  case is an error when its cases are declared, a variant's (91's rule, as built) or an annotated union's, and not when
  they were only inferred, since an inferred union is what inference saw, not what may arrive.
- **Bounds.** A trait isn't a type (`number` is `int`'s and `float`'s trait, and a record's), so a bound is checked by
  instances: a known type with no instance of the trait is a definite error (`product` given options: `option` has no
  `number` instance). Instances are all known after expansion (94c's table) and the orphan rule says where they may be,
  so the set is complete when the checker runs. A union is an error only if no member has an instance, and a dynamic
  type never is; the run time's dispatch checks it, as now. One instance serves a call, so a bounded `t` bound to two
  different known types is an error: `max(1, 2.0)`.
- **Instances resolved while building** (94e) only where they are now, from annotations and literals. Resolving from
  inferred types waits until a run-time check of inferred types has passed over the corpus, since a wrong inference
  would then call the wrong instance: 118c's `--check-inferred` is that check, and every experiment passes it.
- **Mutable containers.** A vector's or a transient's element type is `dynamic()` unless annotated, since a
  `vector-set!` the checker doesn't see may store anything. A variable assigned with `set!` has the union of every
  value assigned to it, all of which are in its scope. Immutable data (lists, maps, records) is inferred, and a
  `list[int]` fits a `list[int | str]`. An annotated vector fits a wider one as a list does, at TypeScript's and Java's
  cost for arrays: a write through the wider view can break the narrower promise, which no shallow check sees, so it is
  found only by what reads the element.
- **Widening.** A recursive group's types are found by iterating to a fixpoint, which unions can keep growing
  (`list[list[...]]`). A type nested deeper than a limit, or a union with more members than another, widens to
  `dynamic()`; the limits are set by the measurements (a start: depth 4, 8 members; Dialyzer's set limit is 13).
- **A definite error stops the build**, as 90's errors do (types.md §7.3), in unannotated code too, not a warning as in
  Dialyzer and Elixir; a test that wants the error when it runs writes `unchecked(e)`.
- **Run-time errors explained.** The run time's checks stay exact; a type error it finds is explained by the inferred
  types, naming the call the wrong value came from (`product` got `some(3)`, from `string->int(s, 10)`, which returns
  `option[int]`).
- **In levels**, each measured against the corpus: (0) infer what unannotated defs return, per group of mutually
  recursive defs (expand.eb's Tarjan), parameters `dynamic()`; (1) what a parameter accepts, from its uses: all uses in
  a straight line, either branch of an `if`, as a success typing; (2) polymorphic signatures for unannotated defs. 118a
  needs level 0; it builds level 1 and keeps it if the measurements say it finds more than it costs; level 2 waits for
  those measurements.
- **As built (118a).** Level 0, over the whole file rather than per group: every unannotated def's result starts at
  `none` and the file's defs are checked quietly until no result changes (8 rounds at most, then `any`), a local def's
  the same inside its `letrec` (4 rounds); the run-time check's explanations come from what the calls of each def were
  given. 90's checker runs first, alone, and supplies the instances (94d, 94e), so an inferred type never chooses one.
  tests/typecheck.py measures the corpus: no errors in 129 programs, and 868 of 1,996 unannotated defs inferred past
  `any`; 52 comparisons with an int or string literal are where §3.1's literal types would narrow. Level 1 waits: a use
  in one branch of an `if` must not constrain a use in the other, which needs a type variable per branch for each
  parameter, and the corpus's one bug level 0 missed (example day01's options, which ran into `product` through
  `by_value`'s untyped parameter) is level 1's or level 2's to find.

The ideas below use level 1 where a parameter's type is inferred from how its body uses it (§3's `distance`).

## 3. Known values are types

A value known while building (a `$e`, a top-level value computed from them) or while generating (a staged function's
`[k]`) has the most precise type there is: the value itself. Two-level type theory has compile-time values that index
types [Kov22, Kov24]; ellabella's compile time also includes generating while the program runs (types.md §4.5), so a
known value's type is checked once per key, when generating, not on every call. All of this section is 118b's.

### 3.1 Literal types of ints and strings

118a has literal types for symbols and bools (§2). 118b extends them to ints and strings, decided on 21 December 2026
and moved out of 118a to keep it small; 118a's harness measures what they would find first.

- **Literals.** An int or string literal, or `nil`, is a type with one value: `-> 5 | 3`. It fits its base type (`5`
  fits `int`), and its shallow check is `==`. Floats have no literal types, as `==` on them isn't equality (NaN,
  `-0.0`).
- **Operations run on each member.** A pure primitive (`+ - * < ==`, `string_append`, …) given literal types runs on
  every combination: `(5 | 3) + 2` is `7 | 5`, `(5 | 3) * (1 | 2)` is `5 | 10 | 3 | 6`, `(5 | 3) > 2` is `true`; an
  operand of a base type makes the base type (`(5 | 3) + x` with `x: int` is `int`). A member that fails adds nothing
  (`10 // (5 | 0)` is `2`), and it is a definite error only if every one does. A program's instance (a record's `+`)
  isn't run until §5 can say it is pure; its result is its type. Dialyzer computes on integer sets the same way [LS06],
  as Frama-C's Eva [Eva] and Pyright's literal math [Pyr] do.
- **Containers widen inferred literals**, as TypeScript's array literals do: `[1]` is a `list[int]`. An annotation
  keeps them: `xs: list[1 | 2] = [1]` is a `list[1 | 2]`. Whether a variable keeps one (`x = 5`: `5` or `int`) is what
  118a's measurements decide.
- **Widening** of a union of literals is to their base type, or to a range (`int[3..7]`) with 76's ranges (§9).
- **A literal in a type position is always a literal type**, a type parameter's argument included: `list[3]` is a list
  of 3s. A parameter's meaning is its declaration's, so no type is special: `vector[t, n: int]` takes a length that
  fits `int`, and `vector[float, 3]` has length 3, `vector[float, 3 | 4]` length 3 or 4, `vector[float, int]` (or
  `vector[float]`) any. `[n: int]` means the same in a function: `power[3]` passes `3`, and a body that uses `n` as a
  value needs one value (`power[int]` is an error); a shallow check of `vector[t, 3]` checks the length.
- **90's literal rule goes**: a number's literal no longer fits any `t: number` (`0` fits only `int`), so std.ella's
  `sum`, `product` and `abs` write `zero()` and `one()` (types.md §5.8).

### 3.2 Known maps and keys

A known map's keys have two types: `map_keys(colors)` gives the union of their literals (`"r" | "o" | ...`), and
`keys_of(colors)` gives proofs, `key_of[colors]` (§4), which a lookup needs to skip its option.

```python
colors = $lift(map_from(zip(chars("roygbv"), 0..6)))
# hover: colors: map[str, int] = {"r": 0, "o": 1, "y": 2, "g": 3, "b": 4, "v": 5}

def distance[colors](at, next):
    d = colors[at] - colors[next]
    if d < 0: -d else: 6 - d

dist = distance[colors]
# hover: dist: (key_of[colors], key_of[colors]) -> int
```

- **A lookup in a known map** by a key the program wrote has a known type, and returns what it always does:
  `colors["r"]` is a `some(0)`, and `colors["x"]` a `none()`, an error only where it is used as a value
  (`colors has no key "x"; its keys are "r" "o" "y" "g" "b" "v"`). Skipping the option needs a proof.
- **By a key that isn't known**, `colors[at]` is 92's `option[int]` unless `at` is a key of `colors`. `distance`'s body
  uses `colors[at]` as a number, so level 1 infers that `at` must be a `key_of[colors]` (§4), and a caller passes one.
  This is the step from 93's lookups in a known map, an optimization, to a typing fact.
- **A `match` on a key of a known map** with a clause per key is exhaustive, and one missing is an error: a known
  value's keys are declared, by §2's rule for exhaustive matches.
- **A known type key decides `if t == f64`** while generating (types.md §4.4), and `vector[float, n]` with `n` known is
  the same mechanism (types.md §2.3's dependent types).
- **A type is then a stage, a value type and refinements** (types.md §2.2), and a known value is the strongest
  refinement.

A known value can be large: a 10,000-entry map shouldn't become a 10,000-entry type. Beyond a size the type keeps the
value's identity, its content hash (32), not its contents (§9).

## 4. Keys of any container

92's `key_of[m]` is the type of a proof that a key is in map `m`, named by `m`'s variable, as Noonan's "ghosts of
departed proofs" name the value a proof is about [Noo18]. Kernels' index proofs (36–42) and 76's range proofs are the
same fact about vectors and slices. Dex makes an array a function from a typed index set, so an index of the right type
is in bounds by construction [PJW+21]. Generalized:

| container      | `key_of[x]` is          | from                                                  |
| -------------- | ----------------------- | ----------------------------------------------------- |
| a map `m`      | a key in `m` (92)       | `keys_of(m)`, `key_in(m, k)`, a known map's keys (§3) |
| a vector `v`   | an index in `0..len(v)` | `indices(v)`, `index_in(v, i)`                        |
| a grid `g`     | a position in `g`       | `positions(g)`, `step(g, p, d)`, `in_bounds(g, p)`    |
| a slice `xs`   | an index proof (36–42)  | a kernel's loop, `trust_index` (07)                   |
| an array (139) | a tuple of indexes      | its shape                                             |

```python
def part1(filename):
    g = read_file(filename) >>> split_lines >>> map(chars)
    for p in positions(g):                 # p: key_of[g]
        if g[p] == "@":                    # a str: no option, no bounds check
            count = count + length(filter(q => g[q] == "@", neighbours(g, p)))

def neighbours(g, p) -> list[key_of[g]]:
    eight_directions >>> map(d => step(g, p, d)) >>> filter_some    # step: option[key_of[g]]
```

- **A key can't be out of range**, so `x[k]` with `k: key_of[x]` needs no check in any tier: this is 119's compiled
  `w[i]` becoming a `vector-ref`, without a solver.
- **Arithmetic doesn't keep a key**: `p + 1` is an `int . int`, and a key comes back through `step` or a bounds test.
  That's the price of no solver; 76's range proofs are the alternative (§9).
- **The name.** `key_of` is 92's; `index_of` reads better for a vector. One name for all keeps them one concept.
- **At run time a key is the value 92 made it**, a record `(key-in container key)`, so what `x[k]` returns never
  depends on what the checker inferred. A tier may unbox it where the checker proved its container.

## 5. Capabilities in types

Effects are values passed to `main` (26, 101), and a library gets one only as an argument. Scala 3's capturing types
put the capabilities a closure captures in its type [BOL+23, Capless25]. Here, a function's type lists the capabilities
it reaches, and a type with none is pure:

```python
def load(read_file, path):
    read_file(path) >>> split_lines
# hover: load: (read_file, str) ->{read_file} list[str]

def count_words(lines):
    lines >>> map(words) >>> map(length) >>> sum
# hover: count_words: (list[str]) -> int
```

types.md §10 says "typing what a function may do (an effect system) isn't part of this design"; this changes that, for
capabilities only: no effect handlers, no effect polymorphism beyond what §9 needs.

What purity, proved by a type, is for:

| step                  | what it gains                                                                                |
| --------------------- | -------------------------------------------------------------------------------------------- |
| 110                   | a test that reaches no capability is cached by the hash of what it reaches, soundly          |
| 111                   | the sandbox checked while building: importing a library that captures what it wasn't given   |
| 114                   | record and replay logs exactly the calls whose types have capabilities                       |
| 123                   | `@pure` checked, not trusted                                                                 |
| 124                   | "this could run while building" offered only for pure code with known inputs                 |
| generation cache (32) | a splice is pure, or takes only a package-restricted `read_file`, which keying by hash needs |

07's trusted proofs become visible in types: `histogram_code(trust_index)` has type
`(trust_index) ->{trust_index} code[...]`, so whoever vouched for an index shows in the signature as well as in the
text.

## 6. Erasure is the staging rule

Tan and Wei prove that in a call-by-value two-stage calculus erasing the staging annotations always preserves
semantics, with let-insertion typed as a control effect [TW26]. ellabella already depends on it informally:
`--erase-check` (31) compares each `run` with its erasure, and 113 plans `--erased`. Taken as the typing rule:

- **A staged function has its erasure's type**: `def compile[e](x)` is typed as `def compile(e, x)` and shown as
  `compile: [e: expr](int) -> int`. 04's interpreter and compiler have the same type; only when `e` is known differs.
- **A generator's mistake is found once, at the definition**, before any key exists:

  ```python
  def compile[e](x):
      match e:
          lit(n): n + "px"
          add(a, b): compile[a](x) + compile[b](x)
  # !! line 3: + needs one number type, given int and str
  ```

- **Generated code isn't checked again**: its levels are well-formed (check.eb) and its erasure is well-typed, so what
  it generates is well-typed. `code[t]` is `t` one stage later, as types.md §13 says, and a splice's code has the type
  of what it computes, not of the syntax tree that holds it.
- **The assumption is tested on every run** where `--erase-check` runs: a generated program whose type differs from its
  erasure's is a counterexample to report, not a silent miscompile.

If it holds, 118b's `code[t]` step is a corollary of 118a, not research. The theorem is for a small calculus; §9 lists
what ellabella has beyond it.

## 7. Together

```python
import static "lib/std.ella" map_from zip chars

colors = $lift(map_from(zip(chars("roygbv"), 0..6)))

def position[entries](c):                  # erasure: (list[str . int], str) -> int
    if null?(entries): error("unknown color:", c)
    elif c == car(car(entries)): cdr(car(entries))
    else: position[cdr(entries)](c)

def part1(read_file, filename):
    chs = read_file(filename) >>> trim >>> chars
    zip(cons("r", chs), chs)
        >>> map(at . next => distance[colors](at, next))
# !! line 12: distance[colors] takes a key_of[colors], but chars gives a str:
#    look it up with key_in(colors, c)

def main(read_file, print):
    print(part1(read_file, "day02.txt"))
```

- `colors` is known while building (§3), so its keys are a `key_of[colors]` (§4), and `distance[colors]` asks for one,
  so the unchecked strings from the input are an error before the program runs.
- `part1`'s type is `->{read_file}` (§5), so its test is given a fake `read_file` (111), and pure helpers are cached.
- `position`'s generator is checked once, through its erasure (§6).
- There are no annotations.

## 8. What stays the same

- No annotation is required; a type is written where a library wants a promise.
- Types are values, splices generate code, capabilities are arguments: nothing here is a separate language.
- Code without known types runs as it does now, apart from 90b's conditions: `dynamic`, with 7.2's shallow checks where
  it meets annotated code.
- What a program computes never depends on what the checker inferred: a key is a value at run time (§4), and a
  capability is an argument.

## 9. Open questions

- **Arithmetic on keys.** `i + 1`, `p - d`: re-earn the key by a test (§4's style), or a small solver (76's ranges, or
  Liquid Types' qualifiers). Which one decides how pleasant grids are. Literal unions widening to ranges (§3.1) are a
  start: Frama-C's Eva turns small integer sets into intervals past a limit [Eva].
- **Large known values** (§3): where the size limit is, and whether a value past it keeps its keys as a type (a map's
  key set by hash) or only its identity.
- **Capabilities through higher-order functions.** `map(f, xs)` captures what `f` does; Scala needed capture
  polymorphism and reach capabilities for its collections [Capless25]. std.ella's signatures need a form of it:
  `map[c](f: (t) ->{c} u, xs: list[t]) ->{c} list[u]`.
- **What erasure's theorem doesn't cover** (§6): builders, which insert code out of order (let-insertion is the case
  [TW26] covers; a builder's `append!` may not be); `eval` and `run` of code built from data; effects while building;
  open code stored in a builder and used outside its binder, which gradual metaprogramming checks at run time [CSS+26,
  HSC26].
- **Inferring a parameter's key type** (§3's `distance`) needs level 1 of §2; whether level 0 can give it from a call
  site instead.
- **Names.** `key_of` for every container (§4), and how a capability set is written in a signature (`->{read_file}`).

## 10. On the roadmap

| idea            | changes                                                                                                          |
| --------------- | ---------------------------------------------------------------------------------------------------------------- |
| §2 the base     | is 118a                                                                                                          |
| §3 known values | 118b (int and string literal types, known maps' lookups and matches on their keys, known type keys); folds in 93 |
| §4 keys         | generalizes 92; 119's bounds checks, 76's ranges, 118b's kernels, 139's shapes                                   |
| §5 capabilities | a step of its own after 118a; 110, 111, 114, 123, 124 build on it                                                |
| §6 erasure      | 118b: `code[t]` and stage −1 by erasure; 113's `--erased` is its tool                                            |
| §11 locality    | to explore, with 125's memory research; 123's memory hints, 127, 129                                             |

A first experiment needs no new design: over the corpus's staged programs, compare 118a's types of each erasure with
the types of what was generated, and count the disagreements. None (or only the §9 cases) is evidence for §6; each
disagreement is either a counterexample to the theorem's fit or a checker bug.

## 11. To explore: locality as a mode

Not one of the four ideas: a fifth, to explore before deciding. OxCaml adds _modes_ beside types [LWD+24]: locality (a
local value doesn't escape its scope; a global one may), uniqueness and affinity. Modes have no variables a program
writes, are fully inferred, and leave existing code unchanged, and with them OCaml allocates on the stack and updates
immutable values in place, safely. types.md §2 already treats stage as orthogonal to type, which makes it a mode;
locality would be a second axis, inferred by the same checker.

**What it would conflict with.** [arenas-and-immutability.md](arenas-and-immutability.md) §4 decided "no lifetimes
anywhere": regions never appear in types, and copying at returns makes them invisible. Locality is lighter than
lifetimes (two modes, local and global, not a variable per region, and nothing to write), and unknown would default to
global, which is today's behaviour. Still, adopting it revisits that decision, and should be argued there.

**Where it could pay.** §8's model already frees what doesn't escape: a call's region keeps only what its result
reaches. So locality would pay less here than in OCaml, whose collector traces everything. What's left:

- **Resources scoped like builders (129).** A C library's handle must not outlive its scope; that is exactly "local",
  checked while building, where 129 plans a run-time rule.
- **Regions the compiler places.** 123's `@region` (a loop whose garbage goes each iteration) and `with_arena` blocks
  become checked: a value made in the loop body and local to it can't be in what the loop keeps. A region may then be
  reset without the copy at its end, and without 21b's size threshold deciding when.
- **Builders and transients.** 98's slow memo table is a builder holding objects younger than itself, rescanned at each
  collection; a builder whose contents are local to its scope needn't be. Uniqueness, the next axis, would type 49's
  transients, which §4 there keeps a dynamic rule.
- **Kernels.** A slice handed to a kernel without copying (L7 there) is local to the call: the kernel can't keep it.
- **Capabilities (§5).** A capability lent to a callback for one call, and local there, can't be stored and used later:
  Scala's scoped capabilities [BOL+23] do this.

**Staging.** Generated code knows sizes while generating (125), so a staged loop could get a region sized exactly, and
locality would say which of its values may go in it.

**The first measurement.** Before any design: over the experiments and AoC programs, how much collection time is the
copy at returns and the rescanning of builders, and how much of that a locality analysis (by hand at first) would
remove. If it's small, locality is worth only 129's and the kernels' guarantees, not the memory; that alone may be
enough, and 125's survey decides. Perceus-style reuse with uniqueness (FP² [LLS23]) is the comparison for in-place
updates.

## 12. Prior art

- **Two-level type theory** [Kov22, Kov24]: compile-time values index types, the run-time level is monomorphic; §3.
- **Erasure preserving semantics** [TW26], answering Inoue and Taha's question for a call-by-value calculus with
  let-insertion; §6.
- **Dex's index sets** [PJW+21] and **ghosts of departed proofs** [Noo18]: types of valid indexes, and proofs named by
  what they are about; §4.
- **Capturing types** [BOL+23, Capless25]: captured capabilities in types, the pure functions those with none; §5.
- **Gradual set-theoretic types** [CDV23, Eli26], **success typings** [LS06], **Luau** [Luau22]: errors only where
  values certainly disagree; §2.
- **Sets of values widened past a limit**: Dialyzer's integer sets and ranges [LS06], Frama-C's Eva [Eva], Pyright's
  literal math [Pyr]; §3.1's literal types. TypeScript has literal unions but no arithmetic on them [TS26382].
- **Gradual metaprogramming with references** [CSS+26] and **run-time scope checks** [HSC26]: what §6 needs where
  builders hold open code.
- **Staged type class constraints** [XPL+22]: an instance used at a stage must be available there, as `[t: ord]`'s is.
- **Modes for memory** [LWD+24] and **fully in-place functional programming** [LLS23]: locality and uniqueness inferred
  beside types; §11.

## References

- **[BOL+23]** Aleksander Boruch-Gruszecki, Martin Odersky, Edward Lee, Ondřej Lhoták, Jonathan Brachthäuser. Capturing
  Types. TOPLAS 45(4), 2023. https://se.cs.uni-tuebingen.de/publications/boruch2023capturing/
- **[Capless25]** System Capless: a new foundation for capturing types, and capture checking reimplemented in Scala 3.
  arXiv 2509.07609, 2025. https://arxiv.org/abs/2509.07609
- **[CDV23]** Giuseppe Castagna, Guillaume Duboc, José Valim. The Design Principles of the Elixir Type System. 2023.
  https://arxiv.org/abs/2306.06391
- **[CSS+26]** Tianyu Chen, Darshal Shetty, Jeremy G. Siek, et al. Taming Scope Extrusion in Gradual Imperative
  Metaprogramming. arXiv 2602.19951, 2026. https://arxiv.org/abs/2602.19951
- **[Eli26]** Elixir v1.20 released: type inference of all constructs. 2026.
  https://elixir-lang.org/blog/2026/06/03/elixir-v1-20-0-released
- **[Eva]** Frama-C's Eva plugin: small integer sets, converted into intervals past `-eva-ilevel`'s limit.
  https://frama-c.com/api/frama-c/Frama_c_kernel/Int_set/index.html
- **[HSC26]** Handling Scope Checks. POPL 2026. https://www.cl.cam.ac.uk/~jdy22/papers/handling-scope-checks.pdf
- **[Kov22]** András Kovács. Staged Compilation with Two-Level Type Theory. ICFP 2022. https://arxiv.org/abs/2209.09729
- **[Kov24]** András Kovács. Closure-Free Functional Programming in a Two-Level Type Theory. ICFP 2024.
  https://andraskovacs.github.io/pdfs/2ltt_icfp24.pdf
- **[LLS23]** Anton Lorenzen, Daan Leijen, Wouter Swierstra. FP²: Fully in-Place Functional Programming. ICFP 2023.
  https://www.microsoft.com/en-us/research/publication/fp2-fully-in-place-functional-programming/
- **[LS06]** Tobias Lindahl, Konstantinos Sagonas. Practical Type Inference Based on Success Typings. PPDP 2006.
- **[LWD+24]** Anton Lorenzen, Leo White, Stephen Dolan, Richard A. Eisenberg, Sam Lindley. Oxidizing OCaml with Modal
  Memory Management. ICFP 2024.
  https://icfp24.sigplan.org/details/icfp-2024-papers/19/Oxidizing-OCaml-with-Modal-Memory-Management
- **[Luau22]** Luau: Semantic Subtyping. 2022. https://luau.org/news/2022-10-31-luau-semantic-subtyping/
- **[Noo18]** Matt Noonan. Ghosts of Departed Proofs (Functional Pearl). Haskell Symposium 2018.
- **[PJW+21]** Adam Paszke, Daniel D. Johnson, David Duvenaud, et al. Getting to the Point: Index Sets and
  Parallelism-Preserving Autodiff for Pointful Array Programming. ICFP 2021. https://arxiv.org/abs/2104.05372
- **[Pyr]** Pyright's literal math: `2 * 4 + 2 ** 2` inferred as `Literal[12]`, widened to `int` in loops. Discussed in
  https://discuss.python.org/t/inference-on-literal-types/72018 and https://github.com/python/mypy/issues/11990
- **[TS26382]** TypeScript issue 26382, Math with Number Literal Type.
  https://github.com/microsoft/TypeScript/issues/26382
- **[TW26]** Jun Tan, Guannan Wei. When Do Staging Annotations Preserve Semantics? Mechanizing Typed
  Semantics-Preserving Multi-stage Programming with Let-Insertion. arXiv 2606.30854, 2026.
  https://arxiv.org/abs/2606.30854
- **[XPL+22]** Ningning Xie, Matthew Pickering, Andres Löh, Nicolas Wu, Jeremy Yallop, Meng Wang. Staging with Class: A
  Specification for Typed Template Haskell. POPL 2022. https://xnning.github.io/papers/staging-with-class.pdf
