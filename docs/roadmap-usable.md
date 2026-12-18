<!-- markdownlint-disable-file MD013 MD033 MD038-->

# ellabella2: the shortest road to a usable language

_9 December 2026. Builds on the README (experiments 01–20) and [staging-design-report.html](staging-design-report.html)
(§5–6 and its P0–P7 roadmap). Everything marked **proposed** is a design, not something that has been built. Revised
the same day, after the decisions in §7: the end state is a **self-hosted** ellabella, so `msp.py` (since 10 December
the package `src/ellabella2`) is now the prototype and bootstrap compiler, not the product._

## 0. The argument in one paragraph

The project's real discovery is not any single feature. It is that one data structure, a code value that knows its free
variables (`fv`) and carries its pending bindings (`vb`, `cand`), does the work that other languages split across
separate systems. This document claims that **seven small ideas** take that record the rest of the way to a usable
language. Each one reuses machinery that already exists, and each is a few hundred lines:

| #   | idea                                        | what the `Code` record does for it                                      | size (proposed)              |
| --- | ------------------------------------------- | ----------------------------------------------------------------------- | ---------------------------- |
| A   | **A file is a bracket**                     | loading = `build` + `run`; top-level `~` is an ordinary escape          | ~300 Python lines            |
| B   | **Splice arguments are syntax closures**    | `(code-of s)` is `build` in the caller's scope: hygiene for free        | ~150                         |
| C   | **Declarations are stage −1 data**          | records, generics and "deriving" read descriptors, not the program      | ~200 + library               |
| D   | **Authority is the free variables**         | resolve globals when code is built; `fv` + persisted values = authority | ~150 + migrating experiments |
| E   | **Dynamic generators, monomorphic target**  | the target needs only first-order inference, which `offshore` has       | grows `CGen` ~3×             |
| F   | **Proofs are stage-0 values**               | a generator that knows `i < len` emits the unchecked access             | ~200 + library               |
| H   | **Generated code carries its memory facts** | closed code with unique binders is cheap to analyse precisely           | ~200, in `cgen`              |

H came from experiment 21: staged code allocates only what the program needs, and what it allocates can be read off the
code before it runs.

There is also one optional research idea (G, _brackets over a builder_). It would close the last expressiveness gap in
experiment 18 and give every staged library a free unstaged reference implementation to test against. A second research
project extends F's proofs past indexes and ranges, to shapes, character boundaries, uniqueness, data invariants,
termination and relations between variables (§F, "Proofs of other facts").

Together, A–F remove most of the old roadmap's research items from the path to usability. Usability does not need
`match-code` (P1) or contextual types (P4). They stay research threads (§5). Compiled generators (P6) come for free
with self-hosting (Plan 5).

**Because ellabella will host itself, invest in what survives the port:**

- the `.eb` prelude and libraries
- golden tests that compare program output, not interpreter internals
- a written semantics, especially for `genlet` placement and the scope checks

Investment in Python-only parts does not survive: `PyGen`, Python threads under `shift/reset`, and `exec` as `run`.
Each feature below is specified as language semantics first, and the Python implementation is one way to meet it.

---

## 1. The ideas

### What users write: syntax, Core and C

msp has three representations, and every idea below works on one of them:

| layer      | what it is                                                                                                                | who reads it                                                         |
| ---------- | ------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- |
| **syntax** | the reader's output: s-expressions with source positions, plus their scopes as syntax closures (B)                        | splices, through `syntax-parts` and `syntax->datum`                  |
| **Core**   | what `build` produces: about ten core forms, binders renamed, generated variables, persisted values (slots and constants) | `run`, `offshore`, PyGen, `code-report`, content hashes, images (§8) |
| **C**      | the kernel tier or the hosted tier (E)                                                                                    | `cc`                                                                 |

**Core is the IR.** The s-expression is only the first layer of syntax. Core is what `run`, the C back end and the
cache consume. It is what step S2 must reimplement in eb, and what content hashes and images are defined over. So it
gets a written grammar first (experiment 22c), before the rest of the semantics.

There are three kinds of user:

- **Scripts** are plain stage-0 code: dynamic, immutable, no brackets.
- **Library authors** write generators, with `def~`, `` ` `` and `~`.
- **eb/C users**, the headline niche, mostly write stage-1 code by hand. The body of
  `(export (sum (xs (slice i64))) …)` is an implicit bracket, and the splices in it (`for`, `match`, a regex) look like
  ordinary calls (§7.2).

**One bracket language, two consumers.** Code in a bracket can end up as a kernel (`offshore`), which is mutable and
first-order, or as stage-0 code (`run`, the hosted tier), which is immutable. The consumer decides which forms are
legal: `offshore` accepts `set!`, `while` and `inout`, and `run` refuses them with an error naming the bracket, in the
place the scope check already reports from. A code value never records which tier it is for.

**Surface syntax.** S-expressions stay for now. Rhombus needed a different intermediate form, "shrubbery" notation, to
get infix syntax [FAA+23], so a later indentation reader would keep splices that use `syntax-parts` and break those
that pattern-match on `syntax->datum`. Libraries should prefer `syntax-parts`. [surface-syntax.md](surface-syntax.md)
sketches a Python-shaped reader that avoids most of Rhombus's machinery: statements have one shape, `name args: block`,
every statement form is a splice, expressions have a fixed grammar, and the reader knows a dozen words. Experiment 44
implemented it, as an eb program (`lib/surface.eb`) that reads `.ella` files into the same S-expressions; 43's staged
programs written in it generate exactly 43's code. Experiment 45 added splices written in it, without brackets, and 46
a printer that shows generated code in it.

### A. A file is a bracket (stage −1 needs no new machinery)

**Before 23**, each top-level form was evaluated with an empty environment, and globals live in a table
(`Interp.glob`). Compile-time splices were a decided direction ([memory: syntax extension via splices]) with no
mechanism. **Experiments 23 and 25 implement what follows**: 23 the loader, `def~` and top-level `~`; 25 module scope
as a `letrec*`, imports and phases (§6 lists what is still missing).

**Design.** Load a module by _building_ it, then running the result:

```text
load(file)  =  run( `(module-body …) )        ; at stage −1, the file is code
```

- A top-level `~e` is then just the escape at level 1 of that bracket. It runs while the file loads, which is stage −1.
  Nothing new is needed: experiment 07 already runs three levels, and here the loader is the extra level.
- **Module scope is specified as one `letrec*`** whose body interleaves definitions and expressions, in file order. It
  is not a global table. Every name in a program is then _lexically_ bound: by the module, by an import, or by a local
  binder. Idea D depends on this. Natively, each top-level name compiles to one static slot. In the prototype it can be
  implemented as a table of cells that is frozen after loading, which keeps `--compile`'s one Python function per
  `def`. That is an implementation detail, not semantics.
- `(def~ (name . params) body)` defines a name at stage −1, a _splice binding_. A form `(name args…)` whose head is a
  splice binding is read as `~(name <syntax closures of args…>)` (idea B). **Calls are written plainly**, as
  `(case x …)`: there is no marker. An explicit `~(case x …)` would not work anyway, because `~` evaluates its
  arguments at stage −1, where `x` has no value.
- **Splice names can't be rebound.** Binding a name as a variable where a splice of that name is visible is a load-time
  error, for example "`for` is a splice from `streams.eb`; rename your variable or rename the import". Core forms
  already work this way: `build` tests `h is FN` before it looks at the environment (`Interp.build` in
  [interp.py](../src/ellabella2/interp.py)). So whether `(name …)` is a splice call depends only on the module's
  definitions and imports, never on local scope. The expander needs one module-level table, and editors, highlighters
  and the self-hosted implementation can recognise splice calls without resolving scopes. Two imports that export the
  same splice name must be renamed on import.
- Phases follow from the structure. Stage −1 definitions exist while the module is being built and are gone when it
  runs. An imported module is instantiated once for each phase it is used in, after Flatt's "you want it when?"
  [Fla02]. Instantiating it per phase is just loading it again, so state never leaks between phases.

**Why this is the smart version.** There is no separate expander, phase machinery or macro environment. The renaming,
scope checks and `genlet` placement that `build` already does now apply to _the program itself_. All renamed names keep
their hints, so error messages can show the source names.

**Cost.** About 300 lines: the loader, module scope, `def~` and phase instantiation. Stage-0 code gets one extra
`build` pass when it loads, which is linear in its size (experiment 19 measured that `build` scales linearly).

### B. Splice arguments are syntax closures

A splice binding receives each argument as a **syntax closure** [BR88]: the source datum together with the static scope
it appeared in. It gets a handful of operations (implemented in experiment 23, with `code-of-body` for a list of forms
and `gen-cond` for a computed `cond`; `prelude.eb` calls the pattern `let` `let*`, since `let` is a Core form):

| operation           | result                                                                                      |
| ------------------- | ------------------------------------------------------------------------------------------- |
| `(syntax->datum s)` | the source as plain data: look at it freely (keys, patterns, field names)                   |
| `(syntax-parts s)`  | a list form's elements, as syntax closures in the same scope                                |
| `(code-of s)`       | `build` the syntax in _its own_ scope: an opaque, hygienic code value                       |
| `(code-of s binds)` | the same, with extra binders: `binds` maps source names to code that the expansion supplies |

`code-of` is `Interp.build(datum, scope ∪ binds, 1, acc)`, and `build` already takes an environment of `Gen` entries.
So a "macro" can **look at** its argument as data, but its **result** is always built with brackets. That matches the
decision recorded in memory: there is no second system and no re-reading of data as code. Splices stay the only
extension mechanism, and the syntax closure is just the argument a splice receives. It is also stage-−1 inspection on
_source_, the safe case the design report already wanted (§5.3–5.4).

Binders are where macros usually go wrong. Here hygiene comes from the `binds` argument, which is Herman and Wand's
_binding signatures_ [HW08] in their simplest form. The expansion says exactly which source names it binds, and
everything else in the body resolves in the caller's scope:

```scheme
;; prelude.eb: list patterns, which are read-time sugar in msp.py today
(def~ (destructure p v k)                    ; p: a pattern as data; v: code
  (cond ((symbol? p) (gen-let p v (fn (x) (k (list (cons p x))))))
        ((pair? p)   (destructure (car p) `(car ~v)
                       (fn (b1) (destructure (cdr p) `(cdr ~v)
                         (fn (b2) (k (append b1 b2)))))))
        (else (k nil))))
(def~ (let1 pat rhs body)                   ; (let1 (a . rest) xs (+ a 1))
  `(let v ~(code-of rhs)
     ~(destructure (syntax->datum pat) `v
        (fn (binds) (code-of body binds)))))  ; body sees a, rest; never v

;; case: the keys are data, the bodies are code in the caller's scope
(def~ (case-arms k cs)
  (if (null? cs) `(error "no case matched")
      (let (((keys . body) (syntax-parts (car cs))))
        (if (eq? (syntax->datum keys) 'else)
            (code-of-body body)
            `(if (member ~k ~(lift (syntax->datum keys)))
                 ~(code-of-body body)
                 ~(case-arms k (cdr cs)))))))
(def~ (case e . clauses) `(let k ~(code-of e) ~(case-arms `k clauses)))
```

**Acceptance test** (the one the design report set): `desugar`, `bind_pattern` and `bind_items` are deleted from
`msp.py`. `let` patterns and `case` are rebuilt in `prelude.eb`, and experiments 18 and 19 generate byte-identical
code. That retires limit 8.

**What it unlocks right away:** `cddddr`-style helpers, `when`/`unless`, `for`, `match` over records (C), `assert` that
prints its source, and a `printf` that checks its format string while the file loads.

**Cost.** About 150 lines. Prior art: syntactic closures [BR88], binding signatures [HW08], Scala 3's inline + splice
[SBO18] (whose arguments are quoted code), and Lean 4's hygiene [UdM20].

### C. Declarations are stage −1 data (Zig's insight, for free)

Limit 7 ("no reflection on the program itself") and experiment 10 ("deriving needs the schema as data") are the same
problem. Idea C solves it by making every user-visible declaration go **through a stage −1 function that keeps a
descriptor**:

```scheme
(record point (x f64) (y f64))     ; a splice: emits the constructor, accessors
                                   ; and predicate, and binds `point` at
                                   ; stage −1 to its descriptor (plain data)
~(derive-eq point)                 ; reads the descriptor; emits point-eq?
~(derive-show point)
(def~ (vec-of t)                   ; generic types are stage −1 functions
  (record-type (symbol-append 'vec- (type-name t))   ; returning descriptors
               (list (list 'data (array-of t)) (list 'len 'i64))))
(def~ vec-point (vec-of point))
```

This is Zig's "types are compile-time values" [Zig], without a type system: reflection is just reading data that stage
−1 already holds. Experiment 10's validators and the Staged SOP / staged generic programming results [PLW20, Yal17]
carry over directly. The descriptor is what drives `derive-*`, and the deriving code is a staged generic function.

The same descriptors are what the C back end (E) uses for structs, and what a C header importer produces (§3, plan 2).
So there is one representation for "a type" across stage −1, stage 0 and C.

**Cost.** About 200 lines of primitives (vectors, persistent maps, tagged records) plus `record`, `variant` and `match`
in the prelude (about 300 lines of eb).

### D. Authority is the free variables

**Before 26**, a name not bound in a bracket's scope was left as a bare symbol and looked up in the global table **when
the code ran**. Generated code could therefore reach _any_ global, chosen by name at run time. That is ambient
authority. It is also where 07's bug came from: a helper's `` `x `` silently became a global `x`. **Experiment 26
implements what follows** (see §6 for what it left out).

**Proposed.** Resolve every name when the code is **built**, as A already makes natural, because all names are
lexically bound:

- A generated variable becomes part of `fv`, as today.
- Any other name is resolved to its **binding**, and that binding is persisted into the code. A local's binding is its
  value, as in CSP today. A module-level name's binding is its slot (cell), which is read when the code runs.
  Persisting the slot rather than its current value lets a generator build code that calls a function defined later in
  the file: the slot is filled by the time the code runs.
- An unbound name is an error **at generation time**, naming the bracket that mentioned it. 07's bug becomes an error
  message instead of wrong behavior.
- There is no primitive that looks a binding up by name (no `global-ref 'name`, no `eval` of a symbol). Without one, a
  slot can only be reached by a bracket that names it in source.

What makes this a capability rule is resolving _which binding_ a name means at build time. Reading the binding's value
early is not required.

**The consequence is a security property:** everything a code value can do is its `fv` plus the bindings persisted into
it. That is the object-capability rule, "only connectivity begets connectivity" [Mil06], applied to generated code.
Lexical scope has served as a capability system before: Rees's W7 is a Scheme security kernel built that way [Ree96].
Odersky et al. state the same rule for code an AI agent writes: it may do only what its captured capabilities allow,
checked statically by Scala 3's capture checking with casts and reflection banned [OZX+26]. Staging fits it unusually
well, because hygiene already guarantees that generated code can't capture names it wasn't given, so eb gets the rule
without a type system. Then add two rules:

1. **No ambient effects.** The prelude exports only pure primitives. File, net, clock, process and FFI primitives reach
   the program only through `main`'s argument, a root capability, as in Austral [Bor23], but without linear types.
2. **Stage −1 is deterministic.** Load-time code receives no capabilities. Its only input is `(read-file "x")`
   restricted to the package directory, like Zig's `@embedFile`. Builds are reproducible, and a dependency can't run
   anything at build time.

Rule 2 addresses a live problem. Rust's `build.rs` and procedural macros run arbitrary code with full access to the
machine. Sandboxing them has been a Rust project goal since 2024 and has not shipped, and there have been real
incidents of crates downloading malware during builds [RustSandbox, Socket25]. ellabella can rule this out by
construction, because its compile-time code is _the same language_ with nothing ambient in scope.

**Cost.** About 150 lines, plus moving `print`, `read-file` and `c-load` behind a capability in every experiment
(mechanical). `offshore` has to map persisted primitives back to C operations, which is a lookup by name.

### E. Dynamic generators, monomorphic target

Experiments 17 and 20 show this already. A higher-order, dynamically typed stream library generates first-order code,
and `offshore` infers its C types by plain unification, with no annotations. Make that the language's architecture:

- **Stage 0 (the generator)** is dynamic, higher-order, and managed by arenas (§8). It holds all abstraction: generics,
  higher-order functions, iterators, type classes as dictionaries (04), and interpreters (02, 18, 19).
- **Stage 1 (the target)** is first-order, monomorphic and closure-free, and its types are inferred. It needs no
  polymorphism, closures or GC: staging has already done the monomorphisation and defunctionalisation.

**Two target tiers.** That first-order target is the **kernel tier**: no heap, no runtime library, memory-safe by F. It
is the right target for kernels, but too small to host ellabella itself, which needs dynamic values, closures and a
heap. Self-hosting (Plan 5) adds a **hosted tier**: the same C back end, plus heap values and a small runtime. Both
tiers use the arena model of §8. Kernel code stays a subset that never touches the runtime, so `eb build` output for
kernels still needs no runtime library.

This is Kovács's closure-free two-level type theory [Kov24] (and in practice Terra [DHA+13]). The difference is that
ellabella's meta level is dynamically typed, and ellabella guarantees well-scoped generated code with `genlet`
placement. The full type system the design report proposes (P4) is then needed **only to report generator errors
earlier**. Generated code is checked fully, because inferring types for first-order code is easy and already
implemented.

To make errors usable, add **provenance**:

- The reader records source positions.
- `build` attaches the position of the bracket form that produced each node.
- C output carries `#line` directives that point at the generator.

A C type error, a run-time trap or a `gdb` breakpoint then lands on the `.eb` line that generated the code. (Each
generated variable already records its binder for the scope check.) This is about 150 lines, and it is what makes
generated code debuggable rather than a black box.

### F. Proofs are stage-0 values (safety checks discharged by generators)

The target is **memory-safe by construction**:

- Arrays and slices carry their length, and every access is bounds-checked.
- There are no raw pointers and no `free`.
- References are **second-class** (`inout` parameters only), so they can't be stored, returned or captured [OEW+16,
  RSZ+22].

With mutable value semantics there is no aliasing, no use-after-free and no cycles, and none of that needs a borrow
checker. Hylo and the Swift-derived MVS work show it scales to real programs [RSZ+22].

The checks cost time. The trick is that **a generator often knows the proof**, so let it say so with a value:

```scheme
;; library (trusted). An index token can only be made by the library's private
;; constructor, so user code can't forge one.
(def (each-index a f)                       ; a: code for a slice
  (gen-for `0 `(len ~a) (fn (i) (f (index-token i a)))))
(def (at a i)                               ; the safe accessor everyone uses
  (if (index-for? i a)                      ; a proof, checked while generating
      `(unchecked-ref ~a ~(token-code i))   ; emitted without a check
      `(checked-ref ~a ~i)))                ; anything else keeps the check
```

The "proof" is an ordinary stage-0 value created by the library's control flow. It is unforgeable because the
constructor is not exported. This is the object-capability discipline again, now applied at stage 0. It is the idea of
Kiselyov and Shan's lightweight static capabilities [KS06], where a small trusted kernel alone makes the tokens that
certify an index in bounds, there as types (Rust's "branded" indexes descend from it); here they are dynamic values a
generator hands its loop body, and they leave no trace in the C. Compilers have carried such proofs too, as proof
variables in SSA from the test to the access [MGM+06]. Dependent types remove bounds checks by proving them [XP98];
here the generator, which wrote the loop, simply knows. `code-const?` (14) discharges the constant cases (`(at a 3)` on
a slice of known length 8).

**Measurable claim for an experiment:** fused stream pipelines over arrays (17 and 20) should run with **zero**
remaining checks inside their loops, and a hand-written indexing loop in user code should keep exactly one check per
access. **Experiment 28 confirms it** (`lib/slices.eb`): `index-proof` and `unchecked-ref` are privileged, usable only
in the standard library, and the C back end refuses an unchecked access through a variable that `set!` assigns. The
proved dot product runs as fast as hand-written C, the checked one about 10% slower; in a plain sum, `cc` removes the
check by itself. Fil-C shows what retrofitting safety onto full C costs (its pointers take twice the memory, and every
pointer load gains an indirection) [FilC]; ellabella avoids that by owning the target subset. Experiment 40 adds proofs
from ranges over several vectors (`s-indices`), from sliding windows (`s-windows`) and from one up-front length check
for constant indexes (`with-length`).

**Proofs users make (step 42, done but for 3).** Before 42 only the standard library makes proofs; user code can hold
and pass them on. Four ways to let users provide their own, by what they must be trusted for:

1. **Checked construction.** `(guard-index `i `a (fn (p) ...))` emits one test,
   `(if (< i (vector-length a)) body (error ...))`, and hands the body a proof: `with-length` generalised. Sound by
   construction, since the library emits the test where it makes the proof; what the user gains is choosing where the
   check goes (out of a loop, or one test for many reads). No new trust.
2. **Lemmas.** Library functions that derive proofs from proofs: `(proof-narrow p k)` (a window of width n starting at
   i is one of width n−k starting at i+k), a proof for `a` as one for `b` given a proof that `len b ≥ len a`, a proof
   for a user loop shaped like a range. Users compose them, and the library vouches for each step, so only the lemmas
   are trusted. This needs `Proof` to carry a general fact, `lo ≤ i + k < min(len a, …)` for k in a range, not today's
   fixed (index, vectors, width).
3. **A checker at generation time.** The user states a claim, `(claim `(< (\* 2 j) (vector-length a)))`, and a small
   decision procedure at stage 0 checks it against the facts the proofs in scope carry (linear arithmetic over index
   variables): DML-style reasoning [XP98], but over the generator's facts, not program text. The most expressive and
   the most work; it pulls toward the solver this design has avoided.
4. **Trust as a capability.** `main` hands out a `trust` capability whose holder may call `index-proof` directly.
   Forging becomes visible authority that `code-authority` reports (§D), like Rust's `unsafe` but granted, not ambient.
   A debug mode (`--check-proofs`, or under `--erase-check`) compiles unchecked reads with their checks anyway, so a
   false proof fails in tests, as a `debug_assert` would.

All four keep one rule: a proof is about variables, and the C back end refuses an unchecked read through an assigned
one. Recommended: 1 and 2 first (no new trust), then 4 as the escape hatch with its debug-mode check; 3 only when real
kernels show claims the lemmas can't express.

**Experiment 42 builds 1, 2 and 4.** A proof carries `lo ≤ k < hi` (offsets may be negative) besides its index and
vectors, and a flag for trust. `guard-range`/`guard-index` are 1; `s-guarded` is 1 for a user's range, one test before
the loop that every `i + k` is in bounds, passing an empty range. The lemmas are eb in `lib/slices.eb`: `guard-longer`
(one length test, then a function carrying proofs for `a` to `b`), `proof-join` (same index, by `same-code?`) and
`proof-shift` (2's `proof-narrow`, as a new variable bound to `i + k`). `trust-index` is an effect (§D) rather than a
capability value, so the existing rule gives the "granted, not ambient" part: a library that names it fails to import.
The debug mode is a C flag, `MSP_CHECK_PROOFS`: every proved index goes through `msp_proof`, the identity unless the
flag is set, so release code is unchanged and a C program built from `eb build` can turn it on too. `unchecked-set!`
lets `set-at!` write through a proof. Left: proofs made by a guard are sound only in the code the guard's test
dominates; `guard-range`'s proof names the variable it binds, so using it outside is a scope error, but
`guard-longer`'s lemma could in principle be kept at stage 0 and applied to code outside its test. A proof's facts are
still per index, not relations between indexes (`j < i`), which is what 3 would add.

**Range proofs (step 76, proposed 2026-12-13).** An index proof is one fact, `0 ≤ i + k < len v`, and the only check it
removes is a bounds check. Every other run-time check is on a value's range too: i64 `+ - *` trap on overflow
(`msp_add`, `eb_add`), `/` and `mod` on a zero divisor (and `/` on `INT64_MIN / -1`), and `as-t` (48) when a value
doesn't fit `t`. The standard library already knows such facts and uses them privately: its loops step with
`unchecked-add` because `i < len v` means `i + 1` can't overflow. Step 76 makes them proofs users get as they get index
proofs (42):

- **The fact.** A range proof says `lo ≤ x < hi` for code `x` (a variable or a constant), with `lo` and `hi` integers
  known while generating. An index proof gives one by a lemma (`0 ≤ i + k`, and below the largest vector length), so an
  index can be added to without a check.
- **What it removes.** Privileged unchecked primitives, as `unchecked-ref` is: `unchecked-add` (which exists),
  `unchecked-sub`, `unchecked-mul`, `unchecked-div` and `unchecked-mod` (no test of the divisor, nor of
  `INT64_MIN / -1` when either range excludes it), and `unchecked-as-t` (narrowing with no test). Both tiers compile
  them: CGen (cgen.py and cgen.eb, byte for byte) to plain C operators, hosted.eb to runtime/eb.c's unchecked
  operations. Under `MSP_CHECK_PROOFS` each goes through its checked version, so a false proof traps.
- **Makers, by what is trusted** (as in 42). _Guards:_ `(guard-in x lo hi f)` emits one test and hands `f` the proof;
  `guard-nonzero` for a divisor. _Lemmas_, eb in a new `lib/ranges.eb`, each returning the result's code and its proof:
  a constant's range; `r-add`, `r-sub`, `r-mul` (interval arithmetic, refusing a result range that leaves i64, so the
  generated operation is unchecked exactly when the proof says it can't overflow); `r-div` and `r-mod` (a divisor whose
  range excludes 0; `mod c` by a positive constant gives `0 .. c`); `r-narrow` (`as-t` unchecked when the range fits
  `t`); a byte (`string-ref`, a `u8` field: `0 .. 256`), a sized field's type, and an `s-range` with constant ends.
  Names have no `+` or `=`, so the surface syntax can spell them (47b). _Trust:_ `trust-range`, an effect, as
  `trust-index` is.
- **Proved C, checked.** CGen states each range proof it relies on as an ACSL `assert` before the unchecked operation,
  so WP (`tests/verify.py`) discharges what the lemmas proved and leaves a trusted range as the one open goal, as it
  does gather's read (42).

Open: whether a code value should carry its range, so that with 43's later values `x + y` on two proved values is
unchecked with no `r-add` written (a later value's arithmetic picking the primitive), or whether proofs stay explicit
values passed beside the code, as index proofs are. Explicit first; the implicit form is a library over it. Relations
between variables (`j < i`) are still 3's.

**Proofs of other facts (research, proposed 2026-12-13).** Indexes (28–42) and ranges (76) are two facts of many that a
generator knows and the code it emits checks anyway. Each fact below would be a proof the same way: a stage-0 value
only a library can make, guards and lemmas to get one, an effect to trust one, a privileged unchecked primitive it
licenses, a check of that primitive under `MSP_CHECK_PROOFS`, and an ACSL counterpart for WP. That proofs are values,
made by the generator's own control flow rather than inferred from the program text, is what separates this from
refinement types [RKJ08]; it is close to Noonan's "ghosts of departed proofs" [Noo18], there as phantom types, here as
values that are gone by the time the code runs. The candidates, roughly by what they would save:

1. **A value's shape.** A variant's tag (37) known in a `match` arm, a pair known non-empty in the arm that tested it,
   a record of a known type: `unchecked-car`, `unchecked-cdr` and field reads with no kind test, and a `match` with no
   trap for a missing case. The hosted tier tests a kind at every `car`, `cdr` and field read (`eb_car`), and the
   self-hosted compiler is mostly such reads, so this is the fact the native program would gain most from. Makers: the
   arm itself (a guard: the test is the `match`), and constructors (code built by `cons` is a pair).
2. **A character boundary.** A byte offset into a string that falls between UTF-8 characters, so `substring` needs
   neither its test nor its scan (natively it refuses to split a character, 61). Makers: 0 and the length, an offset
   past an ASCII byte found by a search, a reader loop that steps by characters. The native libraries test this by hand
   today (code.eb's `bytes-at?`).
3. **Uniqueness.** A value nothing else refers to may be updated in place: a builder written once, frozen with no copy,
   or a persistent vector or map whose old version is dead, updated as a transient (49) would be (Perceus's reuse
   [RXdML21], as a proof). Makers: allocation (a fresh value is unique), and lemmas over code where the old version is
   provably not used again, which is the hard part; inout slices' separation (§F, "Verifying the C back end", 1) is the
   same fact at the C boundary, a precondition today.
4. **Data invariants.** A vector is sorted, a list's keys are distinct, a map's keys are of one type. These remove no
   check; they make an algorithm valid (a binary search, a merge, a lookup with no fallback). Makers: the library
   functions that establish them (`sort`), and lemmas that keep them (a slice of a sorted vector is sorted). A trusted
   one checked in the debug build is a run-time contract.
5. **Termination.** A recursion whose argument decreases in a well-founded measure, the fact 37's variants give WP for
   a loop over a tree. WP leaves termination of loops that aren't counted ranges unproved (27, 41); a proof made where
   the generator writes the recursion would state the measure.
6. **Relations between variables.** `j < i`, `i + j < n`: option 3's claim checker, a small decision procedure at stage
   0 (difference constraints first) over the facts the proofs in scope carry. It generalises the index and range proofs
   rather than adding a kind.

Questions the project has to answer, besides which kinds pay for themselves:

- **One fact language or a record per kind.** A proof today is a fixed record (index, vectors, offsets, trust). A
  general one is a predicate over code (`(< j (vector-length a))`, `(pair? x)`), which lemmas build and primitives
  read; it unifies the kinds, and it is what 6 needs, but every consumer must then read predicates.
- **Where a proof holds.** A guard's proof is sound only in the code its test dominates (42's open point). Binding the
  variable the proof is about, as `guard-range` does, makes using it outside a scope error. Does that suffice when
  placement (54) moves a `genlet` above the guard, or a lemma is kept at stage 0 and applied elsewhere?
- **Erasure.** A proof must erase: the unstaged program (31) computes the same with every unchecked primitive checked.
  `tests/erasure.py` should run with proofs turned into checks.
- **Trust as authority.** Each kind's trusting effect is authority that `code-authority` (§D) should report, so a
  program's trusted facts are listed in one place.
- **What checks cost.** Measured first: count each kind of check in the native program's C and in the experiments'
  kernels, and time them with each kind turned off under a flag (unsound, for measuring only). That says which kinds
  are worth a proof; the guess is 1, then 2.

**Proofs at the C boundary (proposed).** Proofs exist only in kernels eb generates. Around them:

| code                                    | bounds safety today                                                                                                |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| eb kernels (`CGen`)                     | proofs remove checks; anything unproved goes through `msp_idx`                                                     |
| C functions a kernel calls (39)         | no slices cross: a pointer parameter is `(c "long *")`, opaque to kernels; only `msp_i32` checks an `int` argument |
| a C program calling kernels (41)        | `MSP_SLICE(T, array)` counts an array's length (79); a pointer's is the caller's, checked by ASan in debug         |
| the hosted tier (`runtime/eb.c`, 50–51) | proofs remove checks since 73 (`eb_vector_ref_proved`); anything unproved goes through `eb_vector_ref`             |

The hole is on the C-out side: a kernel's checks and proofs are all against the slice length `n` its C caller passes. A
caller that passes `{p, 1000}` for a 10-element array makes a proved kernel, and a checked one, read past the end. So
the C caller is trusted for every slice it builds, and nothing says so.

The trusted base for proofs is small but unchecked: `index-proof` (privileged), the makers and lemmas in
`lib/slices.eb` and `lib/streams.eb`, `CGen`'s rule that an unchecked access goes through an unassigned variable plus a
constant, `trust-index` (an effect), `msp_proof` under `MSP_CHECK_PROOFS`, and below them `CGen` and `cc`. Four ways to
extend proofs past kernels, in the order they pay off:

1. **Slices made safely in C (done, 79).** The emitted header gets `MSP_SLICE(array)`, a slice built with `sizeof`, so
   a C caller passing an array can't get `n` wrong; a pointer still needs its length from the caller. Tests build the C
   program with `-DMSP_CHECK_PROOFS` (and ASan). Acceptance: 41's `main.c` builds its slices with the macro, and a
   wrong length in a test program traps in the debug build. Done in 79: C has no way to name a slice type from its
   array, so the macro takes it, `MSP_SLICE(msp_slice_i64, xs)`; given a pointer it is a compile error (GCC's and
   Clang's `__builtin_types_compatible_p`, in a `_Static_assert`); `c-exe` takes flags for the debug build.
2. **Proofs in the hosted tier (done, 73).** `lib/hosted.eb` learns `unchecked-ref`, `unchecked-set!` and
   `unchecked-add`, and `runtime/eb.c` a proof check under the same flag, so library proofs remove checks in native
   code too. This belongs with Plan 5's S3: without it every vector access in the self-hosted compiler pays a check.
   Acceptance: 28's and 40's proved loops compiled by `hosted-c` with 0 checks, agreeing with `run`. Done in 73:
   `unchecked-add` stays `+`, since the hosted tier's test for overflow is its test for a fixnum; the debug build is
   `(hosted-load code 'check-proofs)`.
3. **Slices into C functions.** `c-import` reads a pointer-and-length pair as a `(slice t)` parameter when the header
   says they belong together (clang's `__counted_by`, GCC's `access` attribute, or an annotation of eb's own; which of
   these clang's JSON AST exposes on parameters is to be checked). That is the header's claim, so it is trusted like
   `trust-index`: the program grants it when it imports the function, and the debug build checks it at the call.
   Acceptance: a kernel passes a slice to a C function taking `(const long *, size_t)`, and a header with a wrong
   length traps in debug.
4. **Checking hand-written C** is a verifier's job (Frama-C, CBMC) and outside this design: ellabella's answer is to
   generate the C instead.

Which comes first depends on the user: calling eb from existing C code bases wants 1 and 3; the native compiler
wants 2.

**Verifying the C back end (tested 11 December 2026, proposed).** Rather than prove CGen correct once (a CompCert-style
verified compiler: person-years, and CGen is moving into eb), prove each kernel as it is generated. CGen already holds
the facts a prover needs: the loop bounds, the proofs (28–42) and the inferred types. It would write them as ACSL
annotations beside the C, and an independent tool would check every kernel. Cogent generates a refinement proof per
program the same way, and copilot-verifier checks Copilot's generated C per program [Cogent, CopilotV]. The proofs of
§F would then be certificates something else checks, not values the library is trusted for.

`python3 tests/verify.py` reruns every check below on `tests/verify/`, and prints any result that differs from these.
Tools are optional: CBMC 6.11, Frama-C 32.1 with Alt-Ergo, z3 and cvc5. The annotated C in `tests/verify/wp.c` is
written by hand, as CGen would emit it, from CGen's own output for 40's and 42's kernels.

| claim                                            | tool                                        | result                                                                                                                                                                                                                                                    |
| ------------------------------------------------ | ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| the C is portable                                | clang for x86_64-windows                    | **no**: eb's i64 is `long`, 32 bits on 64-bit Windows; use `int64_t` (fixed: 1 below)                                                                                                                                                                     |
| inout means what stage 0 means                   | the emitted unit, from C                    | **no**: stage 0 copies an inout slice and C doesn't; a caller passing one array as both a slice and an inout slice gets `5 4 3 4 5` from a reverse (stage 0: `5 4 3 2 1`); nothing says not to (fixed: a precondition, 1 below)                           |
| proved kernels are safe, bounded                 | CBMC, slices up to 16                       | yes, 1–14 s per kernel; the gather through a `trust-index` proof fails with a counterexample, as it should                                                                                                                                                |
| proved kernels are safe, unbounded               | Frama-C WP + RTE                            | yes for `dot_indices`, `conv3_proved`, `smooth_guarded`, `add_into` and the prelude's arithmetic, 1–3 s each, no proof steps by hand; gather's trusted read is the one goal left, and proves once the trust is a precondition (the C caller's obligation) |
| kernels compute what stage 0 computes, unbounded | WP, the Core term as an ACSL logic function | yes for the dot product (the stage-0 sum over the shorter vector) and the stencil (every element written, and the rest unchanged)                                                                                                                         |
| kernels trap exactly where stage 0 raises        | CBMC with z3, slices up to 3                | yes for the stencil, dot product and lookup; CBMC's SAT backend times out (600 s) on 64-bit `*` and `/`                                                                                                                                                   |
| random kernel Core agrees with `run`             | `tests/verify/fuzz.msp`                     | 2,300 programs, 18,400 comparisons, 0 mismatches; 42% of outcomes are traps                                                                                                                                                                               |
| CGen's own contracts and loop facts hold (1–5)   | WP + RTE on `build/kernels.c`               | every goal of every kernel, for any length, but gather's read through `trust-index`; about 35 s                                                                                                                                                           |
| the same, for every experiment's kernels         | WP + RTE on `ellabella2 build`'s units      | 13 experiments, 3,117 of 3,134 goals; 9 prove whole, and 42 all but gather's trusted read                                                                                                                                                                 |

What an annotating CGen needs, from the tests (all done on 11 December 2026; `tests/verify.py wp-cgen` and
`wp-experiments` run WP on what it emits):

1. **`int64_t`, and a precondition that slices don't overlap.** Say it in the header, as ACSL `\separated`, and check
   it under `MSP_CHECK_PROOFS`. Done: i64 is `int64_t` everywhere (an i64 slice is `msp_slice_i64`), the unit compiles
   for 64-bit Windows, and a kernel's contract requires each inout slice separated from its other slices; a
   `MSP_CHECK_PROOFS` build (`--check-proofs`) traps on an aliased call.
2. **Structured loops.** WP refuses CGen's `goto` loops ("non-natural loop"), and a loop invariant attaches only to a
   `while` or `for`. Tail-recursive `letrec`s become `while (1)`. Done: a group of one function is a `while (1)` whose
   tail calls `continue`; a group of several adds a `switch` on which function is running. The entry and a call from a
   nested loop jump forward. Timings (20) are unchanged.
3. **A prelude without GCC's builtins** under a flag: Frama-C doesn't know `__builtin_*_overflow`. The portable version
   proves in about a second. Done: `MSP_PORTABLE`, set for Frama-C and for compilers that aren't GCC or Clang. Every
   prelude function has a contract, and all of them prove.
4. **A trap is an exit.** Modelled as `abort()`, which Frama-C's libc says doesn't terminate, every termination goal
   fails; a declared `msp_trap` with `terminates \true; exits \true; ensures \false;` fixes it. Done: `MSP_TRAP` calls
   it unless it is defined first (c-load still raises).
5. **Annotations from facts it has:** `\valid_read`/`\valid` for each slice, `exits \true`, a `loop invariant` from
   each proof's bound (`0 <= i <= a.n` for `fold-index`; the `s-guarded` test, for every offset), a `loop variant` from
   each range's end. For behaviour: the Core term as a logic function, and an invariant tying each loop's state to it.
   Done: the contracts (valid slices, separation, `assigns`, `exits`) and each loop's `loop assigns`, and invariants
   and variants, inferred from the loop's shape: a parameter that starts at a value the loop doesn't assign and steps
   by 0 or 1 is at least that value, and a test that stops the loop (`>=`, `>`, `=`, or `<`, `<=` going on), of a
   counter that always steps by one against a bound the loop doesn't assign, gives the variant (and, for `=`, the
   invariant that the counter stays below the bound). That is the shape the library's proofs build (`s-indices`,
   `s-windows`, `s-guarded`, `fold-index`), and what a guard proved before the loop needs no invariant, since the loop
   doesn't assign what it is about. The library didn't have to say anything. A static function (a module function's
   instance, a lifted one) has the same contract less the separation, since eb code may pass one slice twice.

   Variants (37, done): CGen states each variant's logic. `msp_ok_V`, a recursive definition, says a node is valid
   memory and so are its parts; `msp_size_V`, a measure, has an axiom that each part has less of it (the tree's height
   satisfies it, so the axiom is consistent; the predicate is defined, not an axiom, because WP leaves the allocation
   out of an axiomatic predicate's memory and would quantify `\valid` over every state). A variant parameter requires
   `msp_ok_V`, a variant result ensures it, a recursion that goes on with a part of a parameter `decreases` its size,
   and a loop over one has it as invariant and its size as variant. 37 proves whole. That a C caller passes a finite
   tree is the caller's obligation. Variants that point to each other get nothing yet, because ACSL can't define one
   before the other. Until it can, their validity stays unproved.

   C functions' preconditions (39, done): WP found that 39 passed `isalpha` an `int` that eb only narrowed to int's
   range, where C requires an `unsigned char` value or `EOF` (C 7.4p1). A C function's preconditions are part of its
   type now: `c-import` adds what the C standard requires of the functions it can call (a table, `C_PRECONDITIONS`:
   `<ctype.h>`'s `is*` and `to*`), and both tiers check it before the call, as they check that an i64 fits an int. A
   byte from `string-ref` meets it as it is, so the byte classifiers don't check.

   What WP leaves, over all the experiments: termination of loops that aren't counted ranges (a `switch` loop, a
   recursion: 27, 41); 29's hand-written C; and gather's trusted read (42), the C caller's obligation.

Proposed steps, in order: the random tester with a sanitizer build (`c_build` needs a flags hook) in the test suite;
then behaviour contracts for kernels with division and records (37–39). Not yet tried: Cerberus as a check for
undefined behaviour, and checking the logic models against `lib/eval.eb` instead of writing them by hand.

### H. Generated code carries its memory facts

Experiment 21 measured what staging does to run-time memory, with two prototype primitives: `(allocs thunk)` counts
what one call allocates, and `(code-report code)` reads generated code (a privileged read, as `offshore`'s is). Three
findings:

- **Staging removes the interpreter's allocation and leaves only the program's own.** 02's compiled program allocates
  nothing (5,963 pairs and 1,980 closures interpreted). 19's compiled programs allocate exactly what the hand-written
  ones do. 18's query allocates its 15 output rows (71,469 pairs interpreted), plus the index the optimiser chose.
  Fused stream loops allocate nothing at all.
- **What remains can be read off the generated code.** It is closed, and hygiene makes every binder unique, so a
  syntactic pass is precise. Of the 19 `fn`s in 19's output, 16 are known functions (static in C) and 3 are predicates
  passed to a function that only calls them, so none needs the heap. Every fused loop carries a fixed number of values
  (3 to 8 in 17's `zz`), known before it runs.
- **What is computed while generating is static data.** It is allocated zero times when the code runs. (19's `calc`
  allocates less compiled than written by hand, because msp rebuilds a quoted constant each time it is evaluated and
  the generated code persisted it once.)

So the C back end should carry these facts through:

- compile closures that provably don't escape without heap allocation;
- report, for each exported function, its allocation sites, the state its loops carry and its constants
  (`eb build --memory`), as ella's `--placement` did, but read off the code instead of inferred;
- let libraries emit allocations of a known size from formulas they already hold: the query optimiser knows the index
  has one entry per customer;
- put persisted constants in read-only static data.

**Limits:** data-dependent quantities (how many rows match, how deep a recursion goes) are known only at run time; the
generator can give formulas and bounds, not numbers. Prior work agrees from the other side: PyPy removes allocations by
partially evaluating traces at run time [BCF+11]; LegoBase sizes its generated data structures from estimates of the
query [KKRC14].

### G (optional). Brackets over a builder

Experiment 18's line was: generators written against fixed builders (brackets) can only build code, while generators
written against abstract builders can be read by running them on data. **Proposed:** make brackets the abstract
builder. Read `` `e `` as calls to the _current_ builder, with binders in higher-order abstract syntax
(`(lam hint (fn (x) body))`). The default builder makes today's opaque `Code`. Others are opt-in:

| builder       | what `(with-builder B (gen …))` returns                                           |
| ------------- | --------------------------------------------------------------------------------- |
| `code`        | today's opaque code: the default, and the only one `run` and `offshore` accept    |
| `datum`       | an AST as data: experiment 18's bracketed predicates get the index join after all |
| `eval`        | the value of the **unstaged program**, by erasing the annotations                 |
| `size`/`cost` | static estimates, to decide whether to unroll                                     |

The `eval` builder is the larger win. **Every generator gets its unstaged reference semantics for free**, so
differential testing (`(gen x)` run as staged code versus erased) can be automatic across all experiments. This is the
property Tan and Wei prove for typed staging with let-insertion [TW26]. Here it becomes a test that runs on every
commit.

Opacity is kept where it matters: _code values_ stay opaque. What becomes readable is a _generator_ that you run
yourself with a builder you chose. This is Scala-Virtualized / polymorphic embedding [RAM+13, HORM08] for a
quotation-based language, related to quoted DSLs [NLSW16] and Squid [PVSK18]. It costs about 300 lines, refactoring
`build` into a dispatch on the current builder. It is optional for usability, which is why it is listed separately.

**Done in 31**, more cheaply than proposed: `build` is unchanged, and the `eval` and `datum` builders interpret a
bracket's body directly, the code primitives dispatching on the current builder. `--erase-check` makes every `run`
compare with its erasure, and `tests/erasure.py` runs it over every experiment.

### I (done, 43). Code values stand for later values

Staged code written with brackets and escapes is hard to write and to read. [surface-syntax.md](surface-syntax.md) §2
proposes that **a code value behave like the value it stands for**, and that **a function's signature say what is known
when**: `(def (power [n] x) …)`, with `n` known now and `x` later. Six rules:

1. A pure primitive given code builds code; values among its operands are lifted.
2. `if`, `and`, `or` and `match` on code generate every branch.
3. A name bound to code is a `genlet`.
4. A call with a code argument uses the generated function for `(f, [] arguments)`, made the first time that key is met
   (`mkgenlet`). Inside it, `[]` parameters are values and `()` parameters are code. A function used in one place is
   inlined.
5. Values become code element by element; a function becomes its generated function.
6. While generating, a capability call is generated, not performed.

Rules 1–3 and 5 are λ↑↓ [AR18] with automatic lifting; rule 4 is how Zig instantiates `comptime` parameters [Zig], and
gives unrolling, loops in generated code and termination (finitely many keys) from one rule, as Similix's memoisation
does [Bon91]. Rule 6 makes memoising sound and makes a staged program's effects happen when its erasure's would. The
erasure, the specification, is the function with the `[]` arguments moved into `()`, which `--erase-check` (31) already
tests. The power, interpreter and kernel examples of 01, 02 and 36 need no brackets; brackets remain for placement,
more than two stages, and code built from values without computing them.

Two choices to make first:

- **The rules apply everywhere, or only in staged functions.** Everywhere avoids two kinds of function (a plain
  `square` passed to a generator just works), but it changes generators that test "code or nil" with a generic
  predicate, such as `prelude.eb`'s `case-test`: their output stays correct but gets worse, and the test becomes
  `code?`.
- **`--compile`.** Rule 2 needs a compiled `if` to check for code, which the frozen Python back end doesn't do. Either
  PyGen gets that one check, or the experiment runs interpreted only.

**Result (43).** Rules 1, 2 and 5 apply everywhere; rules 3 and 6 only while generating (inside a staged call or a
branch on code), so a generator written with brackets keeps its meaning. Two generators had to change their test to
`code?`: `case-test` (its code had become exponential) and `lib/slices.eb`'s `vector-list` (it diverged); 09's
demonstration that `eq?` can't compare code now builds code. Under `--compile` the rules run interpreted: a compiled
function given code, or called while generating, runs its source; PyGen is unchanged. Rule 4 had to change, and so did
placement ([surface-syntax.md](surface-syntax.md) §10):

- Rule 4 applies only to functions with a `[]` group (`[]` may be empty). Applied to every call with a code argument,
  it would make `spower`'s `n` code and break every generator written with brackets. An ordinary function given code is
  evaluated, i.e. inlined; one that recurses on code is stopped with a message asking for `[]`.
- A generated function is made where its key is first met, not in one table for the whole generation: a continuation
  that captures code (18) would put it outside the scope of its free variables. Met again while it is being generated,
  the call is recursion; otherwise it is inlined.
- A binding used only in a recursive generated function, and not depending on its parameters, lands around the
  `letrec`, not in a branch inside the loop.
- A call meant to happen at run time (`build-index`, `nth`) still needs a bracket: given code, an ordinary function is
  inlined.

---

## 2. Novelty, honestly

| idea                                     | novelty                                  | closest prior art                                          | what is new here                                                                                                                                             |
| ---------------------------------------- | ---------------------------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A file is a bracket                      | medium                                   | Racket phases [Fla02], MacoCaml [XWNY23], [Uma26], [Mur25] | phases and macro scope come from the existing multi-level `build`, with no separate expander; [Uma26] goes the other way, staging built from hygienic macros |
| Syntax closures for splices              | low–medium                               | [BR88], [HW08], Scala 3 inline [SBO18]                     | binding signatures enforced by `fv` and the dynamic scope check rather than a type system                                                                    |
| Declarations as data                     | low                                      | Zig, Staged SOP [PLW20]                                    | the combination with staging-based deriving and a C importer                                                                                                 |
| Authority = free variables               | **medium–high** (was high; see [OZX+26]) | ocaps [Mil06], W7 [Ree96], LACUNA [Lac26], [OZX+26]        | hygiene + build-time resolution as the capability rule for _generated_ code, with no type system; deterministic stage −1                                     |
| Dynamic meta, monomorphic target         | low                                      | Terra, [Kov24]                                             | scope-safe let-insertion with branch-aware placement inside such a system                                                                                    |
| Proofs as stage-0 values                 | **medium** (was medium–high; see [KS06]) | [KS06], [MGM+06], DML [XP98], AnyDSL filters [LBH+18]      | the tokens are dynamic values generators make and pass, not types; no dependent types, no range analysis, nothing left in the C                              |
| Memory facts from generated code         | medium                                   | PyPy allocation removal [BCF+11], LegoBase [KKRC14]        | read off closed, hygienic generated code before it runs, instead of inferred from the source or found while it runs                                          |
| Brackets over a builder                  | medium                                   | LMS / Scala-Virtualized, Squid, [NLSW16]                   | quotation syntax over tagless builders; the `eval` builder as an automatic oracle for differential testing                                                   |
| Code values as later values (43)         | low–medium                               | λ↑↓ [AR18], Zig comptime, Similix [Bon91]                  | λ↑↓'s rules with Zig's signatures, untyped; `genlet` placement instead of ANF; generation pure by the capability rule                                        |
| Branch-aware `genlet` placement (exists) | high (per the report; still, Dec 2026)   | [KY22], [TW26], [MI26]                                     | already built; worth a short paper, soon                                                                                                                     |

The field is moving toward this project's territory. Stageleft brings typed staging to standard Rust because Rust's
macros are "unsafe, untyped" [Stageleft], and staging semantics are now being mechanised [LKXY26, TW26, MI26]. A
dynamically typed staged language that a person can actually use is still missing, and so is one that hosts itself
through its own staged interpreter (Plan 5).

**Checked against the literature (11 December 2026).** Two ratings came down. D's rule has now been stated for
agent-written code, statically, with capture checking [OZX+26]; what stays new is getting it from hygiene and
build-time resolution, for generated code, with a deterministic stage −1. F's tokens are Kiselyov and Shan's
lightweight static capabilities [KS06] made dynamic; what stays new is that generators make and pass them and the C
keeps none. Branch-aware placement held: the 2026 work types let-insertion [TW26] or rejects scope extrusion statically
[MI26], and none places a binding inside a branch. It is the claim most likely to be published by someone else first,
so write it up before S3. Yallop's GPCE 2026 keynote on mixed-stage OCaml [Yal26] may come near idea I (43); its
abstract wasn't found.

The ideas worth writing up are branch placement first, then D and F. They still form a coherent story: **"scope safety
is capability safety, and generators carry their own proofs"**, now argued against [OZX+26] and [KS06] rather than
claimed as unprecedented.

---

## 3. Five plans

Each plan is a set of the ideas above. Plan 1 is a prerequisite for the others. Sizes are added lines. Effort assumes
one person working steadily with an AI assistant at this project's demonstrated pace (experiments 11–20 took a few days
each); treat it as ±50%.

### Plan 1: "Self-extending core" (prerequisite)

**Ideas:** A, B, C, golden tests (P0), provenance (from E).

| step                                                                     | size                      | experiment |
| ------------------------------------------------------------------------ | ------------------------- | ---------- |
| golden outputs for 01–21 in both modes (timings masked)                  | ~80 py                    | 22         |
| content-addressed generated names; no `genlet`/`genletrec` tables        | ~100 py                   | 22a        |
| no `shift`/`reset`: 05b, 08b, 16 in explicit continuation-passing style  | −150 py                   | 22b        |
| the grammar of Core; one bracket, two consumers                          | ~50 py + a document       | 22c        |
| strings as bytes, `#\a` as an integer, `i64` range checks (§8)           | ~80 py                    | 22         |
| reader positions + provenance in errors                                  | ~150 py                   | 22         |
| file-as-bracket loader, module scope, `def~`, top-level `~`              | ~300 py                   | 23         |
| syntax closures; delete read-time sugar; `prelude.eb`                    | ~150 py, −100 py, ~300 eb | 23         |
| vectors, persistent maps, records, `record`/`variant`/`match`/`derive-*` | ~200 py, ~300 eb          | 24         |
| modules and imports, instantiated per phase                              | ~200 py                   | 25         |

**Result:** `msp.py` grows from ~3.4k to ~4.2k lines (or splits into `reader`, `build`, `eval`, `pygen`, `cgen`,
`check`), plus a ~600-line `prelude.eb`. The language gets `match`, records, modules and user-defined forms, and the
experiments become a regression suite. **About 3–5 weeks.** **Risk, settled:** `--compile` compiles each top-level
`def` separately today. Implementing the `letrec*` module scope as frozen cells (§1.A) keeps that, so `compiled_fn`
changes only in how it reads a top-level name.

**Portability, settled** (§8): integers are `i64` and trap on overflow; bytes are integers (`#\a` is 97); strings are
immutable UTF-8 bytes; stage 0 uses persistent maps, not mutable hash tables, and they iterate in the order of their
content hashes, the same on every run (§7.10). Printing is settled too (§7.14), since the golden tests compare printed
output: generated names are numbered in order of appearance, and floats print as the shortest string that reads back to
the same value.

### Plan 2: "eb/C: the preprocessor C should have had" (headline niche)

**Ideas:** E, F, C over C types, D's deterministic build, provenance as `#line`.

**What exists:** `offshore` handles ints, bools, chars, strings, `let`, `if` and `letrec`, plus tail calls as `goto`
(20). Since 27, kernels (`lib/c.eb`) add structs from descriptors, read-only slices, `while`, `set!` and `inout`, the
module-level functions a kernel reaches as static functions, and a memory report per export; 28 adds proofs, and 29
`c-import` (structs, via clang's JSON AST), `c-emit` and `#line`.

**What to add:**

- structs from descriptors (C), arrays and slices with lengths, mutable locals and `while`, `inout` parameters
  (second-class references only)
- checked and unchecked accesses with proof tokens (F)
- `(emit "out.c" "out.h" exports…)`, `#line` directives, `static` for everything not exported
- tree shaking from `fv`: a C function is emitted only if exported code reaches it through persisted values, which the
  code values already record
- a header importer: run `clang -Xclang -ast-dump=json` and read the structs, enums and prototypes into descriptors
  (C), so generators can derive serializers, printers and hash functions for **existing C types**
- `extern` C functions arrive as capabilities (D), never ambiently
- memory facts (H): no heap for closures that don't escape, a memory report for each exported function, constants in
  static data

Write as much of this as possible in eb rather than Python: `derive-*`, the header-descriptor reader, the C library and
formatting. These carry over to the self-hosted version unchanged. `offshore` itself stays in the implementation,
because only the implementation may read code values.

What a user writes, ideally:

```scheme
(import-c "packet.h")                          ; struct pkt → descriptor `pkt`
~(derive-print pkt)                            ; → void pkt_print(const struct pkt*)
(def~ match-http (compile-regex "^GET /[a-z]*")) ; 06's generator at build time
(export (http-get? (s str)) ~(match-http `s))  ; 6× Kernighan–Pike, per exp 20
(export (sum (xs (slice i64)))                 ; fused, zero bounds checks (F)
  ~(sfold (smap square (of-slice `xs)) `0 (fn (a b) `(+ ~a ~b))))
```

**Final shape:** Python, ~8–10k lines total (a ~2k-line `cgen`); a standard library of ~2–3k lines of eb (containers,
strings, formatting, regex, streams, derive); `eb build` writes `.c`/`.h` files that need no runtime library.
**Performance**, using numbers already measured: generated C runs like hand-written C (17, 20). It beats hand-written C
where `cc` doesn't specialise across an interpreter (regex: 6×). Build time is dominated by `cc`; generation for 256
functions is ~0.1 s even in the Python tree-walker (19 × 5 ms). **About 2–4 months.** **Novelty:** medium as a system,
high in F and D. **Competition:** Terra (Lua + LLVM, needs LLVM installed), Zig (a whole new language, not "your C plus
generators"), Cakelisp (Lisp-to-C, compile-time code is unsandboxed C++), Nim. The pitch against them: _keep your C and
your build, and get generators that are hygienic, scope-safe, deterministic and debuggable at the generator's line._

### Plan 3: "eb/py: the specializer you call from Python" (dropped)

**Dropped** (December 2026), with its experiment, 30. Self-hosting makes eb/py a C library with Python bindings that
can pass only buffers and scalars, and an outside Python user isn't worth the time before eb/C is usable. The plan is
kept here for the record.

**Ideas:** Plan 2's C subset (arrays, structs), E, G's `eval` builder for testing, and a cache.

```python
import ellabella as eb

k = eb.load("kernels.eb")  # generates, compiles with cc, caches by content hash
k.match_http(b"GET /index")  # C speed, called through cffi or ctypes
q = k.compile_query(plan)  # generation at run time, as in 18; result cached
q(customers_np, orders_np)  # numpy buffers arrive as (pointer, length) slices
```

**Final shape:** a pip package, ~1.5k lines beyond Plan 1 and the array part of Plan 2. **About 3–6 weeks.**
**Novelty:** low, but useful early. **Positioning:** Numba and Cython speed up _code you wrote_. eb/py speeds up
_programs that only exist at run time_: regexes, queries, parsers, schemas, rule sets and protocol decoders, which come
in as data and leave as C. SPy's "redshifting" [SPy] is the closest relative, since it partially evaluates compile-time
("blue") Python away before emitting C. eb gives that phase to the user, with brackets, and lets it run at run time
too. **Honest cost:** `cc` takes about 100 ms or more per new kernel, and each call crosses the FFI at about a
microsecond, so this suits coarse-grained kernels over arrays, not tiny functions.

**Self-hosting weakens this plan.** Once ellabella is native, eb/py becomes a C library with Python bindings instead of
an in-process package. It can no longer persist arbitrary Python objects into generated code; only buffers and scalars
cross. Do it only if an outside Python user is worth more than the time.

### Plan 4: "Safe code generation" (the security niche)

**Ideas:** D, F, MVS in the target, injection-proof foreign targets.

- D (lexical authority, root capability, deterministic stage −1), measured over all experiments.
- **`run` of untrusted code is safe.** A code value can only do what its `fv` and persisted values allow, so `run` on
  code that came from a plugin, a config file or an LLM is bounded by the capabilities handed to it. The scope check
  already ensures it is well-formed.
- **Injection-proof foreign code.** Add backends that emit SQL, HTML and shell in the way `offshore` emits C. A
  persisted string can only become a _bound parameter_ or an escaped literal, never syntax, because `~` accepts only
  code. With staging, SQL injection is a type error you cannot write. Experiment 18's query compiler can emit SQL as a
  third target.
- Second-class references and value semantics (F) for the C target.

**Final shape:** ~1–2k lines on top of Plan 1. **About 1–2 months.** **Novelty:** high as a framing; the pieces are
known. **Honest limits:** data-race freedom isn't addressed, since there is no concurrency yet. FFI needs a trusted
wrapper. Cyclic data in the target needs arenas and indices. "More secure than Rust" is true for the _build_ (no
unsandboxed build code) and for _generated_ code; for hand-written target code, the claim is "safe like Swift/Hylo,
without lifetimes", not "as expressive as Rust".

### Plan 5: "Self-hosting" (the end state)

ellabella compiles itself to native code, through C. This is the first Futamura projection applied to the language
itself. Experiment 19 already did it for a 16-function subset, within 1% of hand-written code.

| step | what                                                                                                                                                                                | acceptance test                                                                                                                             |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| S1   | **Hosted C tier and runtime.** Heap values (pairs, closures, vectors, records, strings, code values), the arena runtime of §8, primitives and I/O, written in C                     | experiment 19's compiled output runs as native C with a heap (done: 50)                                                                     |
| S2   | **The full interpreter in eb.** Grow 19's interpreter to the whole language, including `build`, the `Code` record, `genlet` placement and both scope checks                         | runs every experiment, with the same golden output as the prototype (the evaluator: 52; building: 53; placement: 54; names and splices: 55) |
| S3   | **Stage it.** The staged interpreter is the compiler; `offshore` emits hosted-tier C, with proofs removing checks there as in kernels (§F, "Proofs at the C boundary", 2)           | the compiler, run by the prototype, compiles all experiments                                                                                |
| S4   | **Bootstrap.** The prototype compiles the compiler to `eb1`; `eb1` compiles it again to `eb2`                                                                                       | `eb1` and `eb2` produce byte-identical C: the fixed point                                                                                   |
| S5   | **`run` while a native program runs.** Interpret generated code at first; compile code that is used often with `cc` + `dlopen` behind a content-hash cache (what `c-load` does now) | experiment 15's break-even measured natively                                                                                                |

**S2 on eb data, natively (decided 2026-12-11).** Experiments 52–55 put the evaluator, the bracket builder, placement
and names in eb, but over the prototype's Python data, through `%` primitives, so they run only on the prototype. The
Python consumers (`pygen`, `cgen`, the printer, the level checker, images, the cache) retire instead of being taught eb
data: the implementation moves onto eb data and runs as native C through the hosted tier, and the prototype stays as
the bootstrap and the reference the goldens come from. Until a consumer is rewritten in eb, what it gave is missing
from the native implementation (`--compile`, kernels, the cache). The steps:

| step | what                                                                                                                                                                                                 | acceptance test                                                         |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------- |
| 56   | the reader in eb, native (`lib/read.eb`): forms are records with an items vector, a file and a line                                                                                                  | reads every source file as the prototype does (done: `tests/reader.py`) |
| 57   | what the implementation needs from the runtime: maps, catching errors, and state (fresh names, accumulators, module tables) as builders, which a callee may write, so they are the collector's roots | a native program with maps, builders and `try` agrees with `run` (done) |
| 58   | the evaluator on eb data, native: eval.eb with its `%` interface written in eb                                                                                                                       | stage-0 programs run natively with the goldens' output (done: 58)       |
| 59   | brackets, code values and placement on eb data, native (bracket.eb, place.eb; the `Code` record)                                                                                                     | the staging experiments without splices, natively (done: 59)            |
| 60   | names, splices and modules on eb data, native (names.eb; the module system)                                                                                                                          | every experiment that uses no retired consumer, natively (done: 60)     |
| 61   | the printer in eb (code as the goldens show it)                                                                                                                                                      | a golden harness for the native implementation (done: 61)               |

Then S3: the implementation, compiled by the hosted tier, is the compiler. Its steps (planned 2026-12-12):

| step | what                                                                                                                                                                           | acceptance test                                                                                                                                                      |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 62   | the hosted tier, native: `lib/hosted.eb` compiled into the native program, which builds C programs and loads units itself (`hosted-c`, `hosted-exe`, `hosted-load`)            | the native program compiles `lib/native.eb` to C byte-identical to the prototype's, and the program built from it runs every experiment as the first does (done: 62) |
| 62b  | closing the loop: what the native program is handed in files it reads itself (`builtins.eb`, `base.eb`, `runtime/prelude.h`), and `eb --build`, which builds it with no Python | eb1 builds eb2 from byte-identical C (done: 62b)                                                                                                                     |
| 63   | the compiler: a program's top-level forms compiled to hosted-tier C instead of interpreted, `--compile` on C                                                                   | every experiment compiles and prints its golden (done: 63)                                                                                                           |
| 64   | kernels in eb: `cgen` (offshore, kernels, ACSL contracts, proofs) ported to eb                                                                                                 | the C back end's experiments (20, 27, 36–43) natively, and `tests/verify.py` on what it emits (done: 64)                                                             |

Then S4: `eb1` compiles itself to `eb2`, and the two give identical C. Its acceptance test holds since 62b
(`tests/native.py --self`): eb1 and eb2 have the same C and are the same binary.

Then S5, `run` while a native program runs, is step 65 (done): generated code is interpreted at first and compiled when
it is hot, behind `c-compile`'s content cache; 15's break-even natively is about 16 calls. Step 66 closes the gaps
left: the memory meters, images, `par-map`, builders' arenas and the level check are native, so every experiment runs
to its end with no Python, and the prototype is needed only to bootstrap and as the reference. Step 67 fixes what 66's
meters found: a native map is the prototype's trie, so `map-set` copies a path instead of the whole map.

Then P6, compiling generators, in two steps (planned 2026-12-13). Generation leans on the evaluator's R1–R6 (43): a
primitive given code builds code, a test that is code makes an `if`, code bound to a name is a genlet, and so on, so
code that runs while generating can't simply be compiled. Step 68 puts compiled code on the native program's heap, so
code values, closures and the bracket builder are reachable from it with no copying; step 69 compiles code that runs
while generating, with R1–R6 compiled in (each primitive, test and binding checks for code and hands it to later.eb),
and brackets compiled as calls to the builder with their escapes compiled closures. Its acceptance test: 19's
generation compiled natively, its cost measured against interpreting it. Step 69 (done) took a shorter way: what only
the evaluator can do becomes an island it runs (a bracket with its escapes, R2's code tests, a function called while
generating), and R1 is compiled in. 19's generation takes 3.1 ms compiled, against 11.2 ms interpreted. Step 70 (done)
compiles what runs while generating too: a function has a second body for then, with R3 and R6 compiled in. What is
left to the evaluator is building code (brackets, placement), which is native C already. With that, step 71 (done)
makes the native program the way a program is run: `ellabella2 file` and `build/native/eb file` run it natively,
compiling as it runs, and the prototype runs it only with `--proto`. The prototype stays the bootstrap and the
reference the goldens come from (decided 2026-12-11; confirmed 2026-12-13). Step 72 (done) closes the tiers' gaps 65
left: the evaluator makes tail calls, and a running call can be compiled. Step 73 (done) finishes S3 as its row says:
proofs remove bounds checks in the hosted tier as in kernels. Step 74 (done) writes the standard library for programs
in the surface syntax, as a test of it on everyday code, step 75 (done) lets a staged function be defined inside a
block, step 77 (done) makes S5's tier decisions repeatable, step 78 (done) puts `hosted-load`'s units on the native
heap, step 79 (done) gives C callers slices whose length can't be wrong, step 80 (done) adds floats, and step 81 (done)
lets kernels take them.

**The prototype frozen (decided 2026-12-14).** After 80 the prototype gets no new features, so each is written once,
natively, and nothing needs the prototype to run: the native program is built from a seed, `bootstrap/eb-seed.c`, its
own C with no standard library's path in it (`eb --seed` writes it). cc builds the seed, and the seed builds the native
program from the sources as they are, compiling with their `hosted.eb` run from source, so a seed older than the
sources builds them (a new primitive included); the native program built writes the same seed back. Experiments up to
80 kept the prototype's goldens and its harnesses (golden, erasure, cache, evaleb); a later one had the native
program's alone. What is lost is a second implementation checking new work: an experiment after 80 checks the native
program against itself (interpreted and compiled, and eb1 against eb2), not against the prototype.

**The prototype retired (2026-12-14).** The same day, once the native program did everything the prototype did, the
prototype went. First its own flags were ported, each checked against it: `--check-proofs`, `--check-core`,
`--erase-check` (every run's erasure, with the prototype's counts on every experiment but the two that follow the
clock) and `--cache` (the same content hashing, every def hit on a second run, and 18's edit missing exactly the defs
it reaches). That found two native bugs (an image of a string with a newline in it didn't load, and an image took a
builder the program made, which the prototype refuses as a resource) and one gap (a failed run exited 0). Then
`src/ellabella2` was deleted (its last commit is 71afd38). `./eb`, a shell script, builds the native program from the
seed when its sources change and runs it. The goldens are the native program's output, which matched the prototype's
wherever the native program doesn't measure itself; the reader's is the prototype's reading of every experiment,
recorded before it went. Nothing is Python now but the test harnesses.

**What it decides early.** S2 is the hard step: the `Code` record, placement and C4C must be written in eb, so they
need a written semantics before that point, which is one more reason to write it during Plans 1–2. S2 also needs the
generator's own state to obey the stage-0 write rule; experiment 22a removes the two tables that don't (§8). Memory
management is decided (§8): arenas with copy-out and collection at returns and tail calls, about 450 lines of C, no
tracing collector. Experiment 21d measured its core in C: allocation and copying cost a few nanoseconds per object, and
a region per call under half a nanosecond. The compiler compiles each top-level form in its own arena, so its memory is
bounded by the largest form.

**After S4**, the old research items become ordinary work. Generators are compiled, because the compiler compiles
everything (P6). Brackets in the object language give the tower [AR18] (P7). Typed contextual code (P4) and
`match-code` (P1) can be built in eb.

**Final shape:** a C runtime of ~2–3k lines and a compiler and standard library of ~10–15k lines of eb. The prototype,
the reference implementation the golden tests were first made with, is retired (2026-12-14); a seed of C is the
bootstrap. **About 6–12 months after Plan 2.**

---

## 4. Niches: where ellabella could be the obvious choice

Ranked by how directly the existing results support each one.

1. **C's missing preprocessor (Plan 2).** Code generation for C today means `#define`, X-macros, Python scripts that
   print C, or switching to a new language. eb sits in between: an ordinary C build, with generators that are hygienic,
   scope-safe, deterministic, tied to source lines, and able to read your headers. Evidence: experiment 20 (generators
   unchanged, 6× faster than K&P regex, fused loops as fast as hand-written ones).
2. **Interpreter → compiler, for people building DSLs.** Rule engines, query engines, packet filters, protocol
   decoders, regex, validators. 02, 18 and 19 show that a staged interpreter is a compiler as good as hand-written
   code. A sharp sub-niche is **eBPF**: its verifier demands bounded loops and explicit bounds checks, which is exactly
   what generators that carry their own proofs (F) can supply.
3. **Safe code generation, at build time and at run time (Plan 4).** No build-time malware path (contrast Rust's
   `build.rs` and proc macros), `run` bounded by capabilities, and no injection into SQL, HTML or shell. As more code
   is written by LLMs, a language where generated code is _structurally_ unable to exceed the authority it was handed
   has a strong story. LACUNA (2026) argues for lexically scoped authority for agent-written code [Lac26], and Odersky
   et al. enforce it with Scala 3's capture checking [OZX+26]; eb gets it from hygiene, without types, and for code
   built by generators, which neither addresses.
4. **The specializer for Python (Plan 3).** Dropped: see Plan 3. Smaller than Mojo or SPy, and aimed at a different
   job: Python data → generated C kernels, at import or at run time.
5. **Teaching and research: multi-stage programming you can see.** The experiments, the primer and the design report
   already make a course. Branch-aware placement, C4C and replay are each worth a paper or a lecture.

What ellabella should **not** aim at: competing with Rust on shared-memory concurrency, a Python-compatible surface, or
its own optimising native back end. C, and `cc`, is the back end.

A later, optional bet: **surface syntax.** S-expressions limit adoption. Because every extension is a splice over
syntax closures (B), a Rhombus-style indentation reader [FAA+23] could replace the reader later, keeping every splice
written with `syntax-parts` rather than `syntax->datum` (§1, "What users write").
[surface-syntax.md](surface-syntax.md) §5 describes one, and 44 implemented it after idea I (43) had removed most
brackets from staged code.

---

## 5. What this plan drops or defers from the old roadmap

| old item                    | status here                                                                                                                                                                                  |
| --------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P0 golden tests             | **kept**, first (exp 22)                                                                                                                                                                     |
| P1 `match-code`             | **deferred.** B gives inspection of _source_ at stage −1, and G gives inspection of generators. What remains is inspecting code someone else built at run time, which no planned niche needs |
| P2 compile-time splices     | **kept**, as A + B                                                                                                                                                                           |
| P3 refs and extrusion       | **narrowed.** Refs in the target are second-class (F), so they can't extrude. Refs in generators stay covered by C4C                                                                         |
| P4 gradual contextual types | **deferred.** Generated code is fully checked by inference (E); generator typing only reports errors earlier                                                                                 |
| P5 data and modules         | **kept**, as C + modules (exp 24–25)                                                                                                                                                         |
| P6 compile generators       | **comes with self-hosting** (Plan 5). Until then generation is ~5 ms per 16 functions and `cc` dominates any eb/C build, so it isn't worth doing in Python                                   |
| P7 the tower                | **after Plan 5's bootstrap**                                                                                                                                                                 |

## 6. Recommended order, as experiments

Each step has one measurable acceptance test, in the style of 01–20. The finished steps (21–91), their acceptance tests
and results, and what each left for later are in [roadmap-done.md](roadmap-done.md).

### 6.1 What comes next, in order

The open steps, numbered in the order they should be built and grouped by what they serve. A step names the steps it
needs; within a group the order is the numbering. Each is an experiment with one acceptance test, as above.

#### A. The everyday language

What AoC 2026 ran into first, after loops that build a value (88) and the standard library (89): `match` and lookups
that may miss, records, and the effects a real program needs. 90 designs the type language before the steps whose
features are types (91's exhaustive `match`, 92's options, 94's records, 99's one `int`), so they are built to fit what
118 will check; it is a design and a check of annotations, not inference, so the steps after it aren't held up. 92
comes before 93 (a miss in a known map is what a miss is then), 95 before 97, and 94b, keys of any data hashed by type,
after 94's records.

| exp | step                                  | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| --- | ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 92  | options, and maps indexed with proofs | `m[k]` on a map was an error (`index` knew staged functions, strings and vectors), and `map_get` gives `nil` for a missing key, which a program can't tell from a stored `nil`. `error` raises, and only `try` turns it into a value. Plan: an `option` variant in the prelude, `some(value)` or `none()`; `m[k]` is `some(v)` or `none()`, and `v` itself where a proof says `k` is in `m`, as an index proof removes a bounds check (36–42): the keys of `for k in map_keys(m)`, a `map_has?` that held, a key just set. `map_get(m, k, default)` stays. In generated code `x[k]` is still a `vector-ref` (later.eb's `staged-index`), so a kernel indexes only vectors. Open: how a proof shows up in a program (an explicit value, as index proofs are, or narrowing inside `if map_has?(m, k):`, which needs the checker to follow control flow); variant patterns, left for later in 84, so `some(v) => ...` works in a lambda or a `>>>` step; the cost of a `some` per unproved lookup, which compiled code could avoid where it sees the `match`. Later, as its own step: `try` giving `ok(v)` or `err(message)` rather than a pair. The acceptance test: an experiment where every lookup either matches an option or is proved, a missing key is `none()` and never `nil`, and the proved lookups allocate nothing                                                                                                                                                                                                                                                                                                                                                                           |
| 93  | lookups in a known map                | In a staged function, `map_get(m, k)` with `m` known and `k` later was an error (`map-get` refuses code as its key), so a program unrolled the lookup by hand: a staged `position[entries](c)` over `map_entries(m)` (AoC 2026 day 2). Plan: a known map and a later key generate the lookup, unrolled into `if k == k1: v1 elif ...` over the entries in `map_keys` order up to a size (16, say), and past it the map as a constant in the code with a run-time `map-get`; a miss is what a miss is then (`nil`, or `none()` after 92), and `map-has?` likewise. With 92's `m[k]` and 91's `match`, day 2's `distance[colors]` is `match abs(colors[at] - colors[next]): 0: 6 ...`. In a kernel the unrolled chain is C compares, which cc may make a switch. The acceptance test: generated code for small and large known maps, its lookups agreeing with stage 0's on hits and misses, and a kernel indexing a known map                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 94  | records: fields, update, patterns     | A record is declared (`record point(x: num, y: num)`) and read with `point_x(p)`; `a.b` was kept for fields in 84 and nothing reads it yet. Plan: `p.x` reads a field (the reader makes it `(%field p x)`, resolved by the record's type where it is known and otherwise checked when it runs); `p with x: 3, y: 4` is a copy with fields changed; a record pattern (`point(x, y)`, `point(x: a)`) wherever a pattern goes (84), not only in `match` (91), so `def norm(point(x, y)): x * x + y * y`. The acceptance test: field reads, updates and record patterns in `=`, parameters, `for` and `match`, a field a record doesn't have an error naming the record                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 94b | map keys of any data, hashed by type  | A map's keys are atoms (integers, strings, symbols), hashed by the BLAKE2b digest of their text (runtime/eb.c's `eb_trie_hash` over `eb_text_repr`): slow for a hash table, and no pair, list, record or float can be a key, so 89's sets map each element's `show` text to it. Plan: any data as a key, hashed structurally by a fast non-cryptographic default (xxHash or wyhash) with structural equality, the trie gaining buckets for keys that collide; and a program's own hash and equality, a `key` trait instance (types.md §5–6), derived (`@derive(eq, hash)`) or written. A map's instance is in its type, `map[k, v, h: key[k] = key[k]]`, as Rust's `HashMap<K, V, S>`, chosen when it is made, so the map value stays plain data an image (32) and a compiled unit (63) take; a map made with another instance also stores its name, so untyped code that would search it with the default errors rather than misses. The content digests the generation cache, images and 98's memo tables key by stay BLAKE2b: a hash for tables and a digest for identity are separate things. Open: a map prints in its hash's order (`map-keys`, 61), so a new default reorders every printed map and the goldens with it; decide first whether printing should follow the hash at all (insertion order, or `compare`'s, 89). Then std.ella's sets are maps of their elements, and `group_by` and `counts` take any keys. The acceptance test: positions, lists, records and floats as keys at stage 0 and compiled; a record with its own hash (one that ignores a field) and two keys equal by it; lookups in a map of 1,000,000 integers measured against today's; and a cached build unchanged |
| 94c | traits a program declares             | 90's checker knows the built-in traits (`number`, `ord`, `eq`, `hash`, `key`, `show`) and their instances for plain data only. Plan: types.md §5: `trait ord[t]: def compare(a: t, b: t) -> int`, `instance ord[point]:`, generic instances (`instance[t: ord] ord[list[t]]`), defaults, the orphan rule, `@derive` for records, operators overloading through traits, a trait's methods dispatched on the first argument's type in untyped code, and explicit instances at a call (`sort_by[ord: by_length]`); `number`'s `zero` and `one` replacing 90's rule that a number's literals fit a `t: number`. With 94's records and 94b's keys. The acceptance test: a record with derived and written instances, a generic instance, an orphan instance refused, `<` on records, and untyped code dispatching on them                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 95  | stage −1 sees a file's imports        | `$e` runs at stage −1, which sees only `import static`'s names, so a program that uses a library both when it runs and in a `$` imports it twice (`import "std.ella" zip` and `import static "std.ella" zip`), as Racket's `for-syntax`; Zig's `comptime` calls any function. Plan: a plain `import` of a library without effects (std.ella, the implementation's libraries) is visible to `$` too, the module instantiated at stage −1 when a `$` first uses it; `import static` stays for code only the build runs. Not needed for staged functions: `f[k]` generates its code when the program runs (06's `to_mm[table]`, AoC 2026 day 2's `distance[colors]`), so a known value there is an ordinary one. Open: what an imported library with effects gives a `$` (stage −1 has no effects but a package-restricted `read-file`). The acceptance test: a `$` calling std.ella's functions under one import, the module built at stage −1 only when a `$` uses it, and the generation cache (32) unchanged                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| 96  | format strings checked while building | Plan: `fmt("x = {x}, total = {t:8}")`, a splice that parses its literal while the file is built: a placeholder naming no variable in scope, a bad width or an unclosed brace is an error at the call's line, and the code generated is `string_append` of the pieces and `show`s, with nothing parsed at run time. The same shape for `regex("...")` (compiled while building into a matcher, as experiment 06's regex compiler does), `printf`-style formats checked against their arguments, and `sql`/`json` templates. No reader change: a splice over a string literal. The acceptance test: `fmt` and `regex` generating what is written by hand, their mistakes errors at the call's line while building                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| 97  | input parsed while building           | `input = $lift(parse(read_file("day02.txt")))` parses while the file is built, and the generation cache (32) makes a rerun take the parsed value from its image. Plan: with 95 (`$` seeing a file's imports), say so in the guide as the way to read a program's data that doesn't change, and check that a change to the data file regenerates (the cache keyed by the file's content, as `read-file` at stage −1 is restricted to the package). The acceptance test: an AoC program whose second run reads no file and parses nothing, and an edit to the input regenerating it                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 98  | memoization, scoped                   | Plan: `@memo def f(...)`, its table keyed by content digests (`content-hash`) of the arguments. The table is mutable, so it lives in one call tree, as a builder lives in its arena (49): `with_memo(f, () => solve(input))`, made and dropped there, or threaded through `f`'s calls when `f` is staged (generated code passing the table along). No table outlives its scope, so stage 0 stays immutable outside it. The acceptance test: an AoC dynamic program (counting paths) exponential without `@memo` and linear with it, the table gone after the call                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 99  | integers past 64 bits                 | `i64` traps on overflow (24), so a program whose numbers outgrow it stops with an error rather than an answer (AoC's puzzles do, now and then). Plan: an integer that outgrows a fixnum or an i64 box becomes a bignum, as Python's and Lisp's do, written in eb (schoolbook multiplication is enough at first), the same at stage 0 and compiled; kernels keep `i64` and its trap, since C has no bignum; `int` stays one type (118's). The acceptance test: 2^200 and 100! exact, the trap gone at stage 0 and kept in kernels, and arithmetic on fixnums no slower                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 100 | strings and Unicode                   | Strings are UTF-8 bytes (24): `chars` splits by code point, but there is nothing for graphemes (a flag, a family emoji) or normalization (é as one code point or two), `string_append` in a loop is O(n²), and there is no string builder in std. Plan: a string builder (`transient("")` and `push!` exist, 49: a std wrapper that appends strings, then `freeze!`); `graphemes(s)` and `normalize(s)` (NFC), from utf8proc when 132's C-backed modules exist and a table in eb until then; `string_length` kept in bytes and `char_count` added. The acceptance test: a string built from 100,000 pieces in linear time, graphemes and NFC on Unicode's own test files                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 101 | effects for real programs             | A program has `print`, `read-file` and `command-line` (26). Plan, each an effect `main` is given and passes on, so 111's fakes and 114's replay cover them: reading stdin (a line, all of it), writing a file, listing a directory, environment variables, running a process (its output and status), and exit codes; the network later, with 140's tasks. The language server (107) needs stdin first. The acceptance test: a filter reading stdin and writing a file, a program running a process, each replaced by a fake in a test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |

#### B. Saying what the language is

Before the tools and the types, which need one answer to what a program means.

| exp | step                 | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| --- | -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 102 | a language reference | surface-syntax.md is a design document (with history and comparisons), and the guide a quick reference: nothing says exactly what a program means. Plan: `docs/reference.md`, the surface syntax's grammar (what 105's tree-sitter grammar and the reader agree on), each form's meaning in terms of Core, the stages, the effects and their capabilities, the values and their operations, and the errors; kept true by tests (each example in it run, as tests/ runs the experiments). The acceptance test: every construct the experiments use described, every example in the reference run by the tests |
| 103 | a stability policy   | 84–87 each changed the reader, and each change can break a program written against the last. Plan: say what is stable (the forms in the reference, 102) and what isn't yet; a change to a stable form keeps the old one working with a warning for a release and a rewrite the formatter (106) can apply; criteria for 1.0 (the reference, 118's types, 107's language server). The acceptance test: the policy written, and one deprecation carried through: warned, rewritten by the formatter, removed                                                                                                    |

#### C. Errors and the editor

105 before 106 and 107; 107 needs 101's stdin and 104's columns.

| exp | step                              | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| --- | --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 104 | better error messages             | Errors are reported in the implementation's words: a `.ella` program sees S-expressions (`for: expected for x in xs: body, got (in 3 xs)`), a splice's error located in the prelude (`at prelude.eb:656, expanding ...`), "unbound variable in" for `x in xs` outside a `for`, and a line with no column. Plan: columns in surface.eb's tokens (with 107); each error printed with its source line and a caret; code and values in an error shown in the surface syntax (`surface-show`: `[1, 2]`, not `(1 2)`, for a `.ella` file); a splice's error located at its call, the prelude's line kept for `-v`; "did you mean" for an unbound name (the names in scope, by edit distance) and for the known slips (`x in xs` outside `for`, `m[k]` on a map, a list as a map key, `print x`); each kind of error a short code, explained in the guide. The acceptance test: a golden of every error the experiments provoke, in the surface syntax for `.ella` files, each with its line, column and caret, and the slips met writing AoC 2026 each with its hint                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 105 | a tree-sitter grammar for `.ella` | Editors know nothing of the surface syntax: no highlighting, folding or structure, and the only parser is lib/surface.eb, which reads a whole file into forms and stops at the first error. Plan: `tree-sitter-ella` (a `grammar.js`, and an external scanner in C for INDENT and DEDENT, as tree-sitter-python has), giving a concrete syntax tree that keeps comments and blank lines and recovers from errors; highlight, fold and indent queries; a VS Code extension that uses them. 105–107 are tools around the language, so they may be in tree-sitter's formats and others' tools rather than eb. The grammar must agree with surface.eb: tests/ parses every `.ella` file in the repository (experiments, examples, lib) with no `ERROR` node, and for each compares the tree's statements, blocks and operators, by line, with what surface.eb reads. Open: how far the grammar follows splices (`h a: block` is one shape for all of them). The acceptance test: every `.ella` file parses with no error, its structure agreeing with the reader's, and highlighting in VS Code                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 106 | a formatter                       | Code is laid out by hand, and lib/surface-print.eb prints code, not source: it drops comments and blank lines. Plan: `./eb fmt file.ella` (and `--check`, for tests), one layout with no options: 4-space indentation, Prettier's width (120), a one-line `if`, lambda or `def` kept on one line when it fits, a `>>>` pipeline a step to a line when it doesn't, aligned trailing comments. Built on 105's tree, with Topiary (tree-sitter queries that say how to lay out each node) or a printer in eb over the tree; comments and blank lines (collapsed to one) kept where they were. The acceptance test: on every `.ella` file in the repository, formatting is idempotent, keeps every comment, and surface.eb reads the formatted file to the same forms as the original                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 107 | a language server                 | An error is reported by running the program, with a line and no column, and nothing answers "where is this defined" or "what can go here". Plan: an LSP server for `.ella` files: diagnostics (the reader's errors, the level check's, and splice errors from expansion, without running the program), go to definition and find references (expand.eb knows each name's module and line, an import's file), hover (a `def`'s parameters and the comment above it; std.ella's header for its names), completion (the names in scope: locals, imports, a module's exports, the prelude's splices), document symbols, and formatting through 94. Syntax comes from 105's tree, which survives errors; meaning from the native program. Needed first: columns in surface.eb's tokens and forms (a token has only a line), and a way to build a file without running it (the reader, expansion and the check, as `check` does). Open: the server in eb, which needs a stdin effect for JSON-RPC (the native program has `print` and `read-file`), or in TypeScript inside 105's VS Code extension, calling `./eb` for diagnostics and definitions. Staging: the server expands (splices, which define names such as a record's `make_point`, and `$`, stage −1 code with no effects but a package-restricted `read-file`) with a step budget, through the generation cache (32) so an edit re-expands only the defs it changed, and doesn't run the program, so a staged function's code, made when `f[k]` runs, is a command (show the generated code for a key the file names), not a diagnostic. The acceptance test: in VS Code on the AoC files, an error underlined at its line and column while typing, go to definition into std.ella, completion of an import's names, and format on save |
| 108 | documentation tooling             | std.ella's header is its API reference, kept by hand, and the guide too. Plan: doc comments (`##` before a `def`, a splice or a record), `./eb doc file.ella` writing a page per module (signatures, the comment, 118's types once there are some, the examples in a comment run as tests), and the language server's hover showing the same text. The acceptance test: std.ella's reference generated from its doc comments, its examples run by the tests                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 109 | a REPL                            | There is no interactive way to try code. Images (32) and the generation cache make one unusual: `./eb repl` keeps the session's definitions as a module, re-expands only what an input changes (the cache's hashes), saves and restores a session as an image, and shows a staged function's generated code (`surface_show`); in the surface syntax, a block ending at a blank line. The acceptance test: a session defining, redefining and staging functions, saved and restored, its second start taking its defs from the image                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |

#### D. Testing and debugging

Each built on what the design already has: the generation cache (110), capabilities (111), descriptors (112), erasure
(113), effects as values (114, 115), the tiers' counts (116), content hashes (117).

| exp | step                                                              | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| --- | ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 110 | tests that run while building, rerun when what they reach changes | Plan: `test "name": block`, a splice run by `./eb --test file.ella` (otherwise nothing), its failures `assert`'s (85). A test's result is kept in the generation cache (32), keyed by the content hashes of what it reaches (expand.eb's Tarjan over defs), so a rerun runs only the tests whose code changed: incremental testing in the language, as tests/memo.py is outside it. The acceptance test: an AoC file whose sample answers are tests, a second `--test` running none, and an edit to one part running only that part's tests                                           |
| 111 | fake effects for tests                                            | Effects are capabilities (26): `main`'s code is given `print`, `read-file` and the rest, and a library uses only those passed to it. Plan: say so in the guide, and a std helper for tests: a function given a fake `read_file` (a map from paths to text) and a `print` that collects lines, so a test runs a program's logic with no files and checks what it printed; a library imported with no capabilities is sandboxed by construction. The acceptance test: a test of a file-reading program with no file, and a library refused an effect it wasn't given                    |
| 112 | `@derive(random)` and property tests                              | `derive` reads a record's or variant's descriptor (24, 45). Plan: `@derive(random)` generates random values of the type (sizes bounded, recursion bounded by depth) and shrinks a failing one (fields toward their least, a variant toward its smallest case); `property "name"(p: point): test` runs a test on many and reports the least failing value, as QuickCheck and Hypothesis do. The C back end's random tester (§F) is the pattern. The acceptance test: a property finding a planted bug in a binary search tree's insert, reporting a shrunk tree of at most three nodes |
| 113 | `--erased`: the logic or the staging                              | `--erase-check` compares each `run` with its erasure (31), and `with-builder 'eval` runs a generator unstaged. Plan: `./eb --erased file.ella` runs the whole program with its staging erased (brackets the identity, `run` the identity, staged functions called directly), and a mismatch under `--erase-check` says which: the erased program right and the staged one wrong is a generator's bug. The acceptance test: a staged program with a planted generator bug that `--erased` runs right and the staged run gets wrong, with the message naming the `run`                  |
| 114 | record and replay                                                 | Every effect goes through a capability and values never change, so a run is determined by its effects' results. Plan: `./eb --record log file.ella` wraps the effects `main` is given and logs each call and result (`read-file`, `clock-ns`, `wall-time`, `command-line`); `--replay log` gives back the logged results, so the run is the same, and a debugger can step backwards by replaying to an earlier step (the steps are counted, 77). The acceptance test: a program using the clock and files replayed with the same output, and a replay stopped at step n               |
| 115 | a debugger                                                        | `c-debug` steps through a kernel in gdb (29), and nothing steps through ellabella code. Plan: breakpoints at surface lines, stepping, and the values of names in scope, in the evaluator (compiled code falls back to it where a breakpoint is, as islands do, 69); with 114's replay, stepping backwards; through the Debug Adapter Protocol, so VS Code drives it with the language server (107). The acceptance test: a breakpoint in an AoC program hit, its locals shown, a step back to the call before                                                                         |
| 116 | `--profile`: where time goes                                      | The tiers count each function's evaluator steps (77), and the meters what code allocates (66). Plan: `./eb --profile file.ella` prints, when the program ends, the functions by steps and by words allocated, compiled or not, and the language server (107) shows them inline. The acceptance test: a program's hot function first in the report, its counts the same from run to run (steps, not time)                                                                                                                                                                              |
| 117 | why a build regenerated                                           | The generation cache keys each def by its content and what it reaches (32). Plan: `--cache-trace` says why a def regenerated, in the program's words ("distance changed because colors changed"), and the language server shows what a def depends on. The acceptance test: an edit to one def reporting exactly the defs it reaches, each with the change that reached it                                                                                                                                                                                                            |

#### E. Types

The language is designed in 90, before the everyday steps whose features are types; here it is inferred and checked
everywhere. Nearly everything after builds on it (129's resources, 132's bindings, 139's shapes), and the items before
it are checked by it when it arrives.

| exp | step                             | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| --- | -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 118 | a stronger type system, inferred | Today there are three partial systems and none for ordinary code: levels (`check`, binding-time types: code or value, at which stage), kernel types (`i64`, `u8`, `f64`, slices, records, with index proofs as refinements, checked when offshoring) and record field types (`num str sym bool any`, for `derive`). Stage 0 is dynamic, so mistakes such as `m[k]` on a map or a list as a map key are found only while running. Decision: one type language for every stage, with a discipline per stage, not separate systems: a value crosses stages (`lift`, `f[k]`), a library serves both (95), and a well-typed generator builds only well-typed code because `code t` has the same `t` (MetaOCaml; Scala 3's `Expr[T]` and `Type[T]`). The language: `int`, `float` (kept apart, as now), `str`, `sym`, `bool`, `list t`, `vector t`, `map k v` (keys atoms), records, variants, functions, `option t` (92) and `code t`. Per stage: stage 0 static and inferred (Hindley–Milner with records and variants, as OCaml and Elm), with the surface syntax's `x: t` where a program wants one (parameters have it) and a result type (`def f(x) -> t`); generators (splices, `$`, `f[k]`) the same types plus `code t`, where a type is also a value a splice may compute (as Zig's `comptime` and Terra's Lua types; record descriptors, `declared`, already are), so a splice and a staged function say what they take and generate; kernels a subset (sized integers, `f64`, slices, records of those, no closures) with refinements (index proofs; map key proofs, 92), folding in the kernel checker. A type is then a level, a value type and refinements, and the level check becomes part of it. Steps: (1) the type language (90, done before); (2) stage 0 inferred, std.ella and the primitives declaring their types, patterns (84), `match` (91) and options (92) checked and exhaustive, the language server (107) showing types; (3) kernels as the subset; (4) `code t` for generators; (5) stage −1 code checked when it runs at first (its errors already come while the file is built, so static types there are worth most to the language server) and statically later. Why not stricter at stage −1 now: it handles syntax, descriptors and shapes, and typing it (typed macros, MacroML, open code under let-insertion) is research that would hold up the rest. The acceptance test: every experiment and example type-checks with no annotation it didn't have, the AoC programs' mistakes found before running, and a staged function's generated code typed |

#### F. Speed and the tiers

119 is the measured fix; 120 subsumes it in general; 122's copy-and-patch tier is what 132 needs for short programs.

| exp | step                                          | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| --- | --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 119 | compiled `x[i]` as fast as `vector-ref`       | Measured (compiled, 1,000,000 integers): summing a vector with `w[i]` takes 130 ms, with `vector_ref(w, i)` 20 ms, and walking a list 6.6 ms. `x[i]` compiles to the generic `index` (native.eb), which tries a staged function, then a string, then a vector. Plan: compile `(index x k)` to a vector check and `vector-ref`, falling back to `index` otherwise; the same for a string. Also found: a benchmark whose compiled function read a 100,000-element module-level vector didn't finish in 250 s (suspected: the vector compiled into the unit as a constant); find out and fix. The acceptance test: `w[i]` within 10% of `vector_ref` compiled, and a function over a large module-level vector compiling in the usual time                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| 120 | profile-guided tiering                        | A function is interpreted until its calls have spent what a compile costs (65, 77), and what the interpreter saw is then thrown away. Compiled code already traps as interpreted code does (63, 82), so this is about speed and cost, not correctness: a run that went well proves nothing of the next input. Plan: while a function warms up, the evaluator records, per call site and operation, what it saw (fixnums only, vectors only, a float that never leaves a loop) and how its calls ended; compiling then (1) specializes on what was seen, each assumption a guard, a failed guard falling back to the evaluator through what islands do already (69–70: `%deopt?`), as V8, LuaJIT and PyPy do: `x[i]` on a vector as `vector-ref` (119), a float unboxed (121); (2) puts off a function whose warm-up calls trapped or ended in `try`'s failures, as a compile likely wasted; (3) runs, during warm-up only, the checks too costly for every call (that a C function declared `pure` gives the same result twice, a `__counted_by` length against the object, a deep walk for a resource escaping its scope, 129), a sample, so at most 131's "tested", never "verified"; cheap checks (bounds, preconditions) stay on in every tier. What is seen also reaches the language server's hover (107), 118's inference as a hint, and `--profile` (116). Determinism: a profile is what was seen and the steps taken, never time, so the same input compiles the same code and `compiled?` stays the same from run to run (77); a profile is kept only while its function warms up. The acceptance test: a loop over a vector compiled with one guard that it is a vector instead of `index`'s tests on each access (its bounds still checked), a guard that fails falling back with the same output, a trapping function not compiled during its warm-up, compiled code the same on two runs, and every experiment's output unchanged |
| 121 | research and improve optimization             | The compiler is a tier (63, 65): Core compiled to C at `cc -O2`, a compile costing `tier-cost` (5,000,000 steps, a cold `cc` run). Measure first: a benchmark suite (the AoC programs, the experiments' loops, a few classics) against OCaml, Python and hand-written C. Then the candidates: floats unboxed in compiled code (a float is a box, `K_FLT`), known calls and inlining across modules, escape analysis (a closure or pair that doesn't escape allocated in place), defunctionalization of closures a function only calls, specializing on 118's types, a cheaper tier (copy-and-patch, 122) so more code compiles sooner, and what 135's C hints give compiled stage-0 code. The outcome: the suite in tests/, each candidate measured on it, and the ones that pay as items here                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 122 | specialization by patching, not regenerating  | Specialization makes a new implementation per key: a staged function's entry per key's content (later.eb's `entry`), a kernel's module function per type (38, sharing those whose C comes out the same), each compiled by `cc`. Plan, three layers: (1) generalization: the code for two keys that is the same up to constants (anti-unified: content hashes of code modulo constants) becomes one function taking the constants as arguments, chosen when a staged function's entries pass a count, as partial evaluators generalize static values that don't steer control flow (Similix's polyvariance control); (2) shapes: one kernel instance per layout (types of the same size and kind share one, with a small table for what differs), as Go's generics stencil by GC shape with dictionaries; (3) copy-and-patch (Xu and Kjolstad, 2021; CPython 3.13's JIT): the native program built with machine-code stencils for Core's operations, holes for constants and addresses, so a new key's code is copied and patched in microseconds rather than compiled by `cc`, the `cc` compile kept for hot code. The acceptance test: a staged function over 1,000 keys differing only in constants generating one function, not 1,000; a kernel over two records of the same layout one instance; a copy-and-patch tier compiling a staged entry 1,000× faster than `cc` and the tiers choosing it for warm code. 132 depends on layer 3: without it a short program's calls into a C library stay interpreted, through the glue                                                                                                                                                                                                                                                                                                                                                                                                              |
| 123 | hints: memory and staging annotations         | Plan: annotations a program may add that change how it runs, never what it computes, so `--erase-check` and `--erased` (113) still hold and a wrong hint costs speed, not correctness: `@inline`, `@noinline`, `@compile` (compile now, not when it pays), `@cold`; `@static(k)` (a parameter known when generating: a staged function without the `[k]` syntax) and `@dynamic(x)` (keep a known value out of the generated code, to share it: 122's generalization); `@pure` (checked: a function with no effects, so 130's folding and 124's suggestions apply); memory: `with_arena:` blocks (49), a builder's capacity (`transient(vector(), capacity: n)`), `@unboxed` on a record or array (139), `@region` for a loop whose garbage goes each iteration. A hint that can't be honoured is a warning naming why. The acceptance test: each hint changing a measured cost (steps, words, time) and never an output, every experiment's output the same with every hint ignored                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 124 | research: finding what can run while building | A program says what runs while the file is built: `$`, brackets and staged functions' `[k]` (offline binding-time annotation, written by hand). Research: binding-time analysis (Similix, Tempo, C-Mix's offline partial evaluators) over a whole file, to find code whose inputs are all known while building (constants, the package's files, std's functions on them) and that is pure, so it may run then; with a cost model (ski rental, as the tiers have) for whether it pays. What it would do: suggest, not rewrite — the language server (107) marking "this parse could run while building" with a quick fix to add the `$` or `[k]`, and `--profile` (116) saying what the suggestions would have saved. Safety: stage −1 has no effects but a package-restricted `read-file`, and runs under a step budget. The outcome: the analysis's precision on the experiments and AoC programs (what it finds against what was staged by hand), and a recommendation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |

#### G. Memory

125, the research, settles 126–128 before they are built; 129 is what 132 needs.

| exp | step                                                                     | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| --- | ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 125 | research: memory with arenas and staging, and update ellabella's         | §8's model (one bump range, collection at returns and tail calls keeping what the result reaches, no write barrier because nothing is written after it is made, builders apart) was decided on 9 December 2026, before patterns, pipelines and the AoC programs. Survey and measure: region inference (Tofte and Talpin, the MLKit), Cyclone's regions, Perceus reference counting with reuse (Koka's "functional but in-place": an immutable update done in place when the value is unshared), Lobster's compile-time reference counting, Vale's generational references, ownership (Rust, Mojo), and what staging adds: sizes known while generating, so generated code can allocate exactly, put a region where a staged loop ends, and reuse a dead value's memory; 126–128's results. The outcome: §8 updated, and the experiments it implies in this table                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 126 | packed lists                                                             | A list's cells are 3 words (header, car, cdr) against a vector slot's one, and `nth`/`length` walk it: `nth(xs, 500000)` is 4.7 ms. Walking is already fast, since bump allocation lays a list built in one go out in order. Plan: CDR-coding (the Lisp machines'), which immutability makes simple (what broke it was `set-cdr!` changing a cell's successor; an element is always one word, so the layout never changes): a list built in one go (`[...]`, a range, `map`, `split_lines`, `vector->list`, a Cheney copy at a return, 21b, which follows `cdr` first) is one packed run, its elements a word each, with its length and tail; `car`, `cdr` and `null?` work as on pairs, `nth` and `length` jump inside a run, and `cons` onto a run is an ordinary pair. Open: how a `cdr` into a run is a value (an interior pointer with its offset; runtime/eb.c's tags), and what each primitive that takes a list must learn. Related: VLists (Bagwell 2002), unrolled lists, Clojure's chunked sequences. The acceptance test: `nth` and `length` O(1) on a packed list, a third of the memory, every experiment's output unchanged                                                                                                                                                                                                                                                                                                                                                           |
| 127 | growable objects last in their region                                    | A builder is `malloc`'d and copied as it grows (57). A bump allocator grows its newest object in place (Zig's arena allocator, Rust's bumpalo), but only while it is the newest. Plan: an analysis of a loop or function, when it is compiled (and while generating, where staging knows more), of what it allocates: when one growable object (a builder, a list built at its end) grows in a loop and the rest is short-lived or of known size, put the rest elsewhere (a second bump pointer, or space reserved ahead) so the growable stays at the top and `push!` is a store and a bump; `freeze!` costs nothing. Several growables: measure how often (the experiments, std.ella, the AoC programs), then give each its own range (128) or interleave chunks. The acceptance test: a loop pushing 10,000,000 elements copying nothing, and how often programs have more than one growable at once                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 128 | explore: variable-sized objects as fixed-size, through the address space | 64-bit virtual addresses are plentiful: reserving is free, and memory is committed by the page when touched. Idea: give a growable or variable-sized object (a builder, a vector built by pushes, a string being appended to) a reserved range of its own, or the end of the arena, so it grows in place, never moves, and to the rest of the program behaves as one fixed-size object (a pointer and a length); `freeze!` gives the unused pages back (`madvise`). Questions: how this meets the collection at returns, which copies a region (21b), and images (32); the cost of a mapping per object (a pool of ranges); Windows and macOS. The outcome is a recommendation for 127 and 100, with measurements                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 129 | foreign resources scoped like builders                                   | A C library's objects (a parser, a database handle, a compressor's state) are `malloc`'d, and ellabella has no finalizers: memory goes when a call returns, by copying what its result reaches (§8), and an object's address moves then, so C must never keep a pointer to one past the call it was given it in (passing one is safe: allocating never collects). Plan: a foreign resource lives in a scope, as a builder lives in its arena (49): `with_parser(p => ...)` makes it, the scope's end frees it (its C destructor), and a handle that would escape its scope (returned, stored in a value that outlives it) is an error, as writing another arena's builder is. Data crossing back is copied into ellabella values, or read in place by code generated for it (132's extraction). With green threads (140) a resource is its task's. Needed first, from the tiers: a call with a builder stays interpreted (68), and a resource modelled on builders would too, so the hot loop over a parser would never compile; compiled code (and islands, 69) must check a resource's scope as the evaluator checks a builder's arena, with the same messages (a compiled program prints what an interpreted one prints). The acceptance test: a loop over a scoped resource compiled (`compiled?`), a handle freed at its scope's end under AddressSanitizer's leak check, a handle returned from its scope refused, and C holding no ellabella pointer past a call (checked in the debug build) |

#### H. C and kernels

130 and 131 make imported C known and graded, 132 builds the standard library on them, and 135–139 make kernels fast;
139's arrays use 135–138.

| exp | step                                                | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| --- | --------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 130 | C attributes: what a header says a function does    | `c-import` reads a C function's shape (prototypes, structs, enums: 29, 39) but not what it does, so staging can't call one while generating, hoist one out of a loop, or pass it a slice; preconditions are a hand-written table (`C_PRECONDITIONS`). Plan: read what clang's JSON AST gives of a declaration's attributes: `const` and `pure` (no effects: a generator may call it on known arguments, folding a constant or building a table, and generated code may hoist or share a call), `nonnull` and `returns_nonnull` (checks, or proofs), `noreturn`, `warn_unused_result`, `malloc` (who frees), and `__counted_by` and `access(read_only, p, n)` (a pointer and a length are a `(slice t)`: §F's "slices into C functions"); and a header's macro constants (`clang -dM -E`), now unread. A header's attributes are its claims, trusted as `trust-index` is: granted when the program imports the function, checked at the call in the debug build (`--check-proofs`). The acceptance test: a generator folding a `const` C function's call on known arguments, a kernel passing a slice to a `__counted_by` function, a wrong length trapping in the debug build, a `#define` constant read                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| 131 | proofs for imported C                               | 130 reads what a header claims and trusts it; §F proves the C ellabella generates. Plan: a C function's contract from its header (ACSL, or 130's attributes), checked and graded when imported: verified (its source given, and Frama-C WP or CBMC proves the body against the contract, the result kept in the generation cache by the C's content hash, so it reruns only when the C changes), tested (no source: a harness generated from the contract fuzzes it under the sanitizers, §F's tester, in the debug build), or trusted (`trust-index`'s grant, as now). The grade is part of the function's type (118's refinements): a kernel that needs a verified precondition can't be given a trusted one without saying so. The acceptance test: `<ctype.h>`'s preconditions read from a header's ACSL rather than `C_PRECONDITIONS`, a C function with source verified once and cached, a wrong contract found by the fuzzer, and a kernel refusing a merely trusted function where it needs a verified one                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 132 | a standard library backed by C, JSON first          | Writing compression, crypto or a fast parser in eb would take long and come out worse. Plan: std modules that call C libraries through `c-import` (39) and 129's scoped resources, each with: a capability (the library reaches only what it is given, 26); its boundary proved (slices, 79 and §F; preconditions; 130's attributes) and checked under the sanitizers in the debug build; a grade (131); and, where it is cheap, a reference in eb that is at once the fallback when the C library isn't installed (the seed builds with `cc` alone, so no C library is required), the stage-0 meaning `run` and the tests use, and the oracle a differential fuzzer compares the C with (earning 131's "tested"). Staging is the gain beyond safety: with a known shape (`@derive(json) record point(x: num, y: num)`), the generated code walks the parser's on-demand interface and extracts those fields into a record, allocating nothing else, rather than converting a whole document into maps (a map is a trie, so that would cost more than the parse). Pilot: JSON with yyjson (C; simdjson, C++, later through an `extern "C"` shim). Through the tiers: compiled code `#include`s the library's header and calls it directly (`cc` may inline it), with no marshalling, while interpreted code calls through the glue that converts values (39, 81); `f[k]` can generate extraction code for a shape first seen while running (a schema read from a file), compiled when hot. Needed for that: every boundary check (129's scopes, preconditions, slice proofs) the same in the evaluator, compiled code and islands; a unit's cache key covering the header's content and the library's version (69: a unit's text is its key), so an upgrade doesn't reuse stale units; the library loaded before any unit is `dlopen`ed, and the choice of it or the eb reference made per machine and kept in the cache; a sanitized build of the library for the debug build's leak checks; and 122's copy-and-patch tier, since a short program never pays `tier-cost` and so runs its parsing interpreted, through the glue. Then xxHash (pure: `const`, callable while generating), zstd and zlib (slices in and out), SQLite (handles scoped; 96's `sql` checked while building), utf8proc and PCRE2, and libsodium (trusted, confined). The acceptance test: JSON parsed by yyjson and by the eb reference agreeing on a fuzzed corpus under the sanitizers, a record extracted by staged code allocating only the record and within 2× of yyjson's own speed, the reference used when yyjson is absent, and the native program still built from the seed with `cc` alone |
| 133 | research: C bodies as Core, specialized             | What staging can't know of C is a body: a separately compiled `.so` is opaque, but a header's `static inline` functions and C source handed to the program come with their bodies in clang's AST. Plan: translate a subset of C (integers, floats, structs, loops, calls; pointers only as slices, no address arithmetic beyond them) into Core, so the partial evaluator specializes C code the program didn't write on known arguments, as C-Mix and Tempo did for C in the 1990s, here through the staging ellabella has (Plan 2, "eb/C"). Questions: the subset worth having (what `<ctype.h>`, a hash function, a codec need), undefined behaviour in the translation (a C body's overflow is not eb's trap; Cerberus as the reference), and a translated body checked against the C it came from (both compiled, compared, as 81 compares kernels with `run`). The outcome: a recommendation, with a prototype translating and specializing a real header's inline functions                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 134 | autotuning while generating                         | Staging knows what it can compute, and it can measure: `c-time` times C, and the tiers count steps (77). FFTW's planner and ATLAS pick among variants by running them. Plan: a generator that builds several variants of a kernel (block sizes, unrolling, a library routine or its own loop), times each on the machine while the file is built, and keeps the fastest, with the choice recorded in the generation cache (32) keyed by the machine, so a rebuild reuses it and a different machine measures again. The acceptance test: a kernel whose chosen variant differs across two sizes of input or two machines, within 5% of the best variant chosen by hand, and a cached rebuild that measures nothing                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 135 | C that `cc` can vectorize                           | Kernels are plain C99 at `cc -O2`: no `restrict`, no `#pragma`, and every `+ - *` a checked `__builtin_*_overflow` whose trap keeps most loops scalar. Staging knows what a vectorizer needs: which loops are counted ranges (`s-indices`, 40), which accesses are proved (28–42, 73), which slices are only read. Plan: `restrict` on slices proved not to overlap (an `inout` against its inputs: a check at the kernel's entry, or the caller's proof), `#pragma omp simd` (with `-fopenmp-simd`, no runtime) on counted loops, overflow checks dropped where a range proof covers them (§F's "relations between variables"), and `-O3 -march=native` for kernels, the flags in `c-compile`'s cache key (79) so a machine builds its own. Integer loops only, and float loops that don't reassociate (no `-ffast-math`): kernels and `run` agree bit for bit (81). The acceptance test: 28's dot product and 36's prefix sums vectorized (`-fopt-info-vec` says so), as fast as hand-written C with the same flags, agreeing with `run`; the C still proved by WP (§F)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| 136 | vector types in kernels                             | Plan: `(vec t n)` a kernel type (`t` an integer type or `f64`, `n` a power of two), C's vector extensions (`typedef double v4d __attribute__((vector_size(32)))`: GCC and clang, x86 and ARM, `+ - * /` and comparisons on lanes), at stage 0 a vector of `n`; loads and stores from a slice (proved, 28), lane access, broadcast, shuffles that C's `__builtin_shufflevector` has. Staging writes the vector loop, its scalar remainder and its unrolling, with `n` chosen per machine (134). The float rule: a reduction over lanes adds in a different order from a sequential one, so its stage-0 meaning says which: a lane-wise `sum` is a function of its own (`n` partial sums, then their sum in a fixed order), the sequential one stays, and the program picks; kernels and `run` then agree bit for bit on both. The acceptance test: a float dot product and an integer histogram with `(vec _ 4)` and `(vec _ 8)` agreeing with `run` bit for bit, faster than 135's auto-vectorized C, on x86 and ARM                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 137 | intrinsics                                          | Plan: after 106, `c-import` (130) reads `<immintrin.h>` and `<arm_neon.h>` intrinsics whose types are vector types (`__m256d` is `(vec f64 4)`), callable in kernels as C functions are (39). Every kernel must agree with `run`, so each intrinsic needs a stage-0 reference in eb: a table per instruction set, written for those a program needs (fused multiply-add, horizontal ops, gathers), each checked against the C on random inputs (§F's tester). 136's portable vectors stay the default (as Google's Highway is); an intrinsic is for what they can't say. The acceptance test: a kernel with AVX2's and NEON's fused multiply-add, chosen per machine, agreeing with its stage-0 reference                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| 138 | parallel loops                                      | Plan: a kernel's loop whose iterations are independent (each writes only its own indices of an `inout`, which cgen knows from the loop's writes, proved as 36's are) runs in parallel: `#pragma omp parallel for`, or the partition generated by staging and run by `par-map`'s fork-join (`c-fork-join`, 66) with no OpenMP. Needed first: per-thread kernel state (traps go through `eb_kmsg`, allocation through `eb_kmem`, both globals). Reductions follow 136's float rule: a parallel float sum is a function of its own, its order fixed by the partition. Open: OpenMP or ellabella's own fork-join (a runtime dependency against threads it manages), and the partition size (134). The acceptance test: a stencil and a reduction over 10,000,000 elements scaling to the machine's cores, agreeing with `run` bit for bit, and a trap in one thread reported as stage 0 reports it                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 139 | arrays: shapes, broadcasting, fusion (Julia, NumPy) | Numbers in bulk are vectors of tagged words today, a float in each a box (80), with no shape: a matrix is a vector of vectors or an index computed by hand, and kernels take one-dimensional slices. Plan: an n-dimensional array, `array t shape`, its elements unboxed (`t` an integer type, `f64` or `bool`) in one buffer with a shape and strides, row-major. Indexing `a[i, j]` (`index` with several keys), slicing with ranges (86) and `_` (`a[1..3, _]`) as a view (new strides, no copy), checked against the shape, or unchecked where a proof covers it (28–42). Element-wise operations broadcast by NumPy's rule (shapes aligned from the last axis, a 1 stretched; anything else an error naming both shapes); written with Julia's dot (`a .+ b`, `f.(a)`), since `+` on numbers stays `+`, and fused: an expression of element-wise operations is one loop that allocates only its result, as Julia's dot fusion, through staging (17's streams fuse already). Reductions by axis (`sum(a, axis: 0)`), `reshape`, `transpose` (a view), matrix product (an operator to reserve: `@`, Python's). Shapes and staging: where a shape is known while generating (a literal, a constant, a `$`), a mismatch is an error while the file is built and the loops are specialized and unrolled on it (Julia's `StaticArrays`, by staging rather than types); where it isn't, one check where the expression starts, not one per element. Types (118): `array f64 [n, m]`, a shape a stage −1 value. In kernels an array is a slice and strides, so 135–138 vectorize and parallelize its loops; reductions follow 136's float rule (an order fixed in the stage-0 meaning, agreeing with `run` bit for bit). Interop: `.npy` files read and written. The acceptance test: broadcasting agrees with NumPy on a table of shape pairs, a shape mismatch is an error at build time when shapes are known and at run time naming both shapes otherwise, a fused expression of five operations allocates one array, matrix product and a stencil in kernels agree with `run`, and element-wise operations and reductions over 10,000,000 floats within 2× of NumPy                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |

#### I. Concurrency and the ecosystem

| exp | step                       | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| --- | -------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 140 | green threads              | Plan: lightweight tasks (`spawn(f)`) and channels (`send`, `receive`), scheduled by the runtime, many thousands to a process. Immutability makes sharing safe: a task can be handed any value, and only builders (each in its arena, 49) and effects (capabilities, 26) are a task's own. A task yields where the evaluator already counts (every 256th tail call, 72) and in a blocking effect; compiled code, on the C stack, needs a stack per task (`makecontext`, or ranges reserved as 128's) or yields only at its calls into the evaluator. Memory: a region per task, so a task's garbage goes when it returns, as a call's does (§8). Scheduling is deterministic under `--replay` (114) and in tests; tasks over cores is 138's question for the evaluator. Open: preemption of compiled loops, and blocking I/O (an effect that parks its task). The acceptance test: 100,000 tasks passing a token around a ring, a producer and consumer pipeline over a channel, and the same output under replay |
| 141 | packages                   | There is no way to use someone else's ellabella code but copying it. Plan: a package is a directory with a manifest; a dependency is fetched and pinned by its content hash (the generation cache already hashes code by content), so two versions of a library can coexist and nothing resolves versions against each other, as Unison does; a lockfile of hashes; capabilities (26) make a dependency's powers what it is given. The acceptance test: a program depending on two packages that depend on different versions of a third, built from the lockfile on another machine                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 142 | distribution and platforms | `./eb` runs from the repository. Plan: an installer and release binaries (the seed and `cc` build the native program anywhere they run, 62b), an `eb` on the `PATH` finding its standard library; macOS and Linux on ARM tested; Windows, where §F found eb's `long` 32 bits (its i64 must be `int64_t` throughout: runtime/eb.c and cgen). The acceptance test: the experiments passing on Linux x86 and ARM and on macOS, and a fresh machine running an AoC file after installing                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |

## 7. Decisions (settled 9 December 2026)

1. **Splices may read their arguments as source.** A splice receives syntax closures and may inspect them as data, but
   its result is always built with brackets and never re-read as code. Inspection happens only at stage −1, only on
   source, and only to decide what to build. This is inside "splices, not macros": a Lisp macro returns data that is
   expanded again, and a splice returns an opaque, hygienic code value. (Recommended, and not contested.)
2. **Splice calls are written plainly, and splice names can't be rebound** (§1.A). `(case x …)`, not `~(case x …)`,
   which couldn't work anyway. Rebinding a visible splice name as a variable is a load-time error, as rebinding `fn`
   already is. Whether a form is a splice call therefore depends only on module-level definitions and imports.
3. **Module scope is specified as one `letrec*`.** The prototype may implement it as frozen cells. Brackets resolve
   each name to its binding when the code is built and persist the binding, not its value (§1.D). Earlier I preferred a
   global table, for the Python back end's sake. That reason goes away once ellabella is native, because both forms
   compile to the same static slots.
4. **ellabella will host itself** (Plan 5). `msp.py` (now `src/ellabella2`) becomes the prototype, the bootstrap
   compiler and the reference for golden tests. Its Python back end is frozen.

5. **Memory** (§8). Stage 0 is immutable, in a stack of arenas, and leaving an arena copies its result out. Kernels are
   mutable, in the same arenas, and nothing escapes them. No tracing GC and no Boehm.
6. **Virtual memory** is used only inside the runtime: one reserved range for the arenas and one for copying. It is
   never part of the semantics.
7. **Integers** are `i64` and trap on overflow, in both tiers, with explicit wrapping operators (`+%`, `*%`) and sized
   types in kernels (48: `i8`–`u64` are storage, never arithmetic; `as-t` narrows checked, `wrap-t` modulo 2^bits).
8. **Bytes and strings.** A byte is an integer (`#\a` is 97), and strings are immutable UTF-8 bytes, in both tiers.
9. **Maps.** Stage 0 uses persistent hash maps, not mutable tables.
10. **Stage 0 is purely a function of content.** No program at stage −1 or 0 can observe an address. `eq?` works only
    on atoms (symbols, integers, bytes, booleans, `()` and generated names); everything else compares with `equal?`,
    sped up by a cached content hash. Maps iterate in hash order, so the order is the same on every run. Generated
    names are atoms but never interned symbols. The names `genlet` and `genletrec` make are derived from content (the
    expression or key, and the locus), so the same request gets the same name without a table (§8, experiment 22a).
    This is what makes copying invisible, and what images, caching and parallel generation rely on.
11. **The only stage-0 write is a transient in the current arena.** A builder (vector, map, bytes) is mutable until
    `freeze`, which is O(1), and can be written only while it is in the current arena: the same `p >= mark` test the
    arena already makes. There are no lazy values or memoising thunks at stage 0.
12. **No first-class continuations.** `genlet` passes its bindings up inside code values and never needed them; only
    05b, 08b and 16 use `shift`/`reset`, and 11 shows the scope extrusion they cause. Without them the runtime never
    captures a stack, copying out never meets one, 11's bug can't be written, and the last reason for ML's value
    restriction at stage 0 goes away (references were the other, and there are none). Experiment 22b deleted them from
    `msp.py` and rewrote those experiments in explicit CPS. (This replaces the earlier rule that a continuation stays
    inside its arena.)
13. **Core is the IR** (§1, "What users write"). One bracket language; the consumer decides which forms are legal:
    kernels accept mutation and `run` refuses it.
14. **Printing.** Generated names print numbered in order of appearance in the printed code (`x_1`, `x_2` per top-level
    form), so output doesn't depend on how many names were made before, or in which worker. Floats print as the
    shortest string that reads back to the same value.
15. **Foreign code never keeps a stage-0 pointer.** Collection moves young objects, so C receives second-class slices
    it may use during the call only. Anything C keeps is a resource (§8).
16. **Errors are a second kind of return.** An error value leaves each arena by being copied out, like a result, and
    resources in the dropped arenas are finalized.

Decisions 10–11 come from [arenas-and-immutability.md](arenas-and-immutability.md) §3; 12–16 from a review of the whole
roadmap after experiment 21c.

The syntax of kernel types and exports was settled by experiment 27: a signature in the export form,
`(c-export name (type ...) type code)`, with record names as struct types, as a C prototype has; everything inside is
inferred.

## 8. Memory model (decided 9 December 2026)

> **Stage 0 (and −1): immutable values in a stack of arenas; leaving an arena copies its result out.** **Stage 1
> (kernels): mutable values in the same stack of arenas; nothing leaves, because references are second-class.**

It is one mechanism, a bump allocator that resets. The tiers differ only in how a value leaves an arena: by copying at
stage 0, and not at all at stage 1. That is the stage split itself, a functional meta level and a first-order
imperative object level [Kov24], applied to memory.

### Why this is enough

- **Stage 0 has no mutation.** None of experiments 01–21 uses `set!`, vectors or mutable tables; nearly every `eq?`
  compares symbols or bytes. Mutation exists only inside the implementation (the `genlet` memo table, which is already
  cleared after each top-level form).
- **In an immutable heap, pointers only point from newer objects to older ones.** An object can only refer to what
  existed when it was built. Erlang's per-process collector rests on the same property [ErlGC]. So everything in an
  arena opened after a mark is reachable only from that arena's result, and freeing the arena needs nothing but copying
  the result out: no write barrier, no remembered set, no stack maps, no full collections.
- **Staged code allocates only what the program needs** (21, §1.H), and the generator's own memory is a phase with an
  end: of everything 19's compiler allocates, only the code it returns survives `run` (266 code values made, 1 kept).
  Staging boundaries are natural arena boundaries.

### The runtime (about 450 lines of C)

- **One reserved address range,** bump-allocated. Address order is age, so "is this object in the arena being freed?"
  is one comparison, `p >= mark`.
- **`(with-arena body)`** records `mark`, runs `body`, and copies its result out with a Cheney copy that stops at any
  pointer below `mark`: only the new part of the result is copied. The copy goes to a scratch range with final
  addresses already computed, then moves down to `mark` in one block. `eq?` sees only atoms (§7.10), so the copier may
  preserve sharing or not, whichever is cheaper.
- **Large objects** (over about 64 KiB) live outside the arena, as in Erlang; leaving an arena moves them to the
  parent's list. **Resources** (files, `dlopen` handles) carry a finalizer that moves the same way, as in ella.
- **Boundaries:** loading a module, compiling each top-level form (in the self-hosted compiler), `run`, and explicit
  `with-arena`. None is needed for correctness: a program without boundaries never frees, which is what DMD does on
  purpose (a bump allocator nearly doubled its speed), though its users report running out of memory [Bri]. So the
  compiler puts a boundary around each form.
- **Collection at returns and tail calls.** When a call returns, its region keeps only what the result reaches. At a
  tail call the caller is finished, so its region keeps only what the callee and its arguments reach, and the callee
  goes on in that region. Immutability makes this sound without a barrier, and there are no stack maps: the caller's
  locals are all older than the mark. Two rules make it cheap:
  - **A threshold:** a region of a few hundred objects isn't collected.
  - **Doubling:** a region is collected only if it is at least twice what its callees already copied into it, so total
    copying stays proportional to allocation.

  Experiment 21b simulates it. Peaks drop 7–12× where results are small, for 0–4% copying (19's `sort`: 17,233 objects
  → 2,273). Without the doubling rule, a recursive list builder copies 45× what it allocates. Returns alone leave
  garbage in loops that haven't returned yet (18: 18,742 objects against an ideal of 79), so tail calls are needed too.
  Experiment 21c simulates them: 18 falls to 527 objects, and a stream loop (17's unstaged `zz`) from 7,539 to 261. An
  exact check finds no use-after-free in any run. What remains in 19 belongs to calls in the middle of non-tail
  recursion; freeing it would need stack maps, which it isn't worth. About 60 more lines of C.

- **Measured in C** (21d). The runtime's core (bump allocation, regions, the Cheney copy and the move back down, about
  60 lines) replays 21c's traces with real addresses. Bump allocation costs 3.5–3.8 ns per object where calls are few,
  against 22–31 ns for `malloc` without ever freeing. Copying costs 4–19 ns per object copied, microseconds per run. A
  region costs a compiled call one saved pointer and one comparison: 0.3–0.5 ns on `fib`, a function that does nothing
  but call. Functions that allocate nothing, which `code-report` already finds, can skip even that. No use-after-free
  with real addresses either.

- **Long-running state** needs one more rule. A loop that carries a large persistent map is a tail call, so each step
  keeps only the current map, and the doubling rule stops it from copying the whole map every step. But experiment 34
  measured it still copying the map over and over: 89% of what 19's compiler allocates over 1024 functions, at a peak
  of 2,628 objects for a result of 1,336. The rule that fixes it is **tenuring at tail calls**. What survives a
  tail-call collection is set aside, and later collections copy only what was made since, stopping at the tenured
  objects. Stage 0 is immutable, so a tenured object never points to a younger one: no write barrier, no remembered
  set. The tenured objects are collected in turn when they have doubled. Copying falls to 9%, and the peak to 1,904
  objects for a result of 1,336.
- `with-arena` is dynamically scoped, so no function signature mentions an arena. That avoids what put Go's arena
  proposal on hold: arenas had to be passed through every API [GoArena].

### At run time, concretely

```text
low   images (mapped read-only)        oldest: never point upward
      symbol table                     never freed
      ── arena range (one reservation) ──────────────────────────
      module and static data
      the current form's arena
      one region per active call       bump pointer grows up; p >= mark is "young"
      ── scratch range ──────────────────────────────────────────
      survivors are copied here, then moved down to the mark
      ── one arena range per worker (parallel generation) ───────
high
      elsewhere: large objects and resources, on malloc'd lists with
      finalizers, moved from arena to arena
```

- **Values** are tagged 64-bit words: 63-bit integers, immediate atoms (bytes, booleans, `()`, symbols and generated
  names as indices) and pointers. An object has one header word: its type, its size, and room for a content hash
  computed when first needed.
- **Roots** are never found by scanning: at a return the result, at a tail call the callee and its arguments, at a
  boundary the boundary's result.
- **Kernels** run on the C stack and in buffers their caller provides, with an optional arena of their own. Nothing in
  them moves.
- **Foreign calls** (§7.15) receive second-class slices. A C library that keeps a pointer must be given a resource
  instead.
- **Errors** (§7.16) leave arenas the way results do.

### Kernels

No heap by default: fused loops, regex and `power` allocate nothing, and results go into buffers the caller provides. A
library can open a `with-arena` block; its memory is reached only through second-class slices, so nothing escapes and
nothing is copied. Output that uses arenas gets the ~50 lines of arena code emitted as `static` functions, so eb/C
still needs no runtime library. What a kernel allocates is in its memory report (§1.H).

### Values

|          | stage 0 (and −1)                                                                       | kernels                                                                                                        |
| -------- | -------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| integers | `i64`, trap on overflow; unboxed when they fit in 63 bits, boxed otherwise (invisible) | `i8` to `u64`, inferred, `i64` by default; trap on overflow (`__builtin_*_overflow`); proofs (F) remove checks |
| wrapping | explicit operators `+%`, `*%`                                                          | the same                                                                                                       |
| bytes    | integers; `#\a` is 97; `string-ref` returns one                                        | `u8`                                                                                                           |
| strings  | immutable UTF-8 bytes; Unicode is a library (`utf8-each`)                              | a read-only `(ptr, len)` slice, not NUL-terminated                                                             |
| floats   | `f64`, boxed                                                                           | `f32`, `f64`                                                                                                   |
| maps     | persistent hash maps (HAMTs)                                                           | caller-provided or arena memory                                                                                |

Go's strings work the same way: immutable bytes, indexing yields bytes. The byte-as-integer rule removes `offshore`'s
guess between `char` and `str`.

**Equality and identity** (§7.10). `eq?` is defined only on atoms, so no result depends on whether a copy preserved
sharing. The copier may duplicate small objects, and saved images need no identity table. GHC found that preserving
sharing made its compact-region copy about 10× slower [Yang15]. Nearly every `eq?` in the experiments already compares
symbols or bytes.

### The stage-0 write rule

In an immutable heap, objects point only from newer to older. One write breaks that: storing a newer object into an
older one. Three rules (§7.11, §7.12) remove every way to make that write:

- **Transients** are the one mutable stage-0 value, as in Clojure [CljT]. A write is allowed only while the transient
  is in the current arena, which is one comparison. Pony's `iso` and `recover` make the same guarantee with types
  [Pony]; here it is a run-time check until a program needs more.
- **No lazy values.** Updating a thunk writes a newer value into an older object. Streams (17) are explicit closures
  already.
- **No continuations** (§7.12), so no stack is ever captured or copied.
- **The generator's own state.** In the prototype, `genlet`'s common-subexpression memo and `genletrec`'s table of
  requested functions are written from deep inside generator calls into a table made earlier, which is exactly the
  forbidden write. A native version would leave them pointing at freed memory. With names derived from content (§7.10)
  both tables go: equal `genlet`s get the same name and are merged when bindings are placed, and `genletrec` requests
  travel up inside code values the way `genlet` bindings already do. Experiment 22a.

### What the copy is also for

Copying out of an arena produces one self-contained block, whose outgoing pointers all lead to older memory. The same
block serves:

- **Images.** With offsets relative to the block, it can be written to a file and mapped back in, as GHC's compact
  regions are [Yang15]. The self-hosted compiler starts from an image of its loaded state. Symbols are written as a
  table; resources are refused. Experiment 32.
- **A generation cache.** Generation is a pure function of the content hashes of the generator and its arguments, as
  compiled definitions are in Unison [Unison]. Cache entries are images. The useful granularity is a form or a module:
  hashing individual nodes of generated code buys nothing, since hygiene makes 95–100% of them distinct. Experiment 32.
- **Parallel generation.** Fork-join without mutation is disentangled by construction, the property MPL needs to give
  each task its own heap [WYFA20]. Each worker allocates in its own reserved range, and a join copies the child's
  result into the parent. Experiment 33.
- **Rollback.** Freeing an arena without copying anything is an undo, which helps generators that search, such as
  autotuning a tile size.

### Virtual memory

Two reservations in total, the arena range and the scratch range, plus one arena range per worker for parallel
generation. Targets without virtual memory (wasm, eBPF, embedded) use fixed buffers; the semantics never depends on it.
One range per object is out: Linux's default `vm.max_map_count` is still 65,530, though Fedora 39+ and Arch raise it
[MaxMap].

### Considered and dropped

- **Boehm**, then a custom collector: one runtime from the start instead.
- **A general collector** with a tenure watermark, a remembered set and full collections: immutability removes the
  need. Collecting at returns stays, with only a threshold and the doubling rule (above).
- **Reference counting** (Perceus [RXdML21]): `letrec` closures form cycles.
- **`loop-carry`,** a form that compacted a loop's arena every k iterations: collection at tail calls does the same
  with no form (21c).
- **First-class continuations** (§7.12).
- **Pools with generational references** (Vale): they detect a use after free but don't decide when to free; dropped
  until a program needs them.

No 2025–2026 work on arenas with copy-out for an immutable language was found; region work (ML Kit, Elsman) is older.
The nearest relative is Kovács's note on region memory in a two-stage language [Kov-reg], to read before the runtime
grows past S1.

- **ella's placement inference** (most of its `lower.py`): needed there because its data was mutable with value
  semantics. Here immutability makes copying invisible, and in kernels the generator does the placement.

### In the prototype now

Strings become Python `bytes`, `#\x` reads as an integer, integer operations check the `i64` range, and experiments 06
and 20 compare with `#\*` instead of `"*"`. `with-arena` (49) only names a new arena: copying out is unobservable, so
the prototype's behaviour is the specification. `(regions thunk T doubling)` and `(live-peak thunk)` simulate
collecting at returns and measure the ideal (21b); `(trace-regions thunk T tail)` replays a recorded call collecting at
tail calls as well (21c). Generated names come from content and `content_key` replaced `id()`-based keys (22a), and
`shift`/`reset` are gone (22b). Still to do: `eq?` refuses non-atoms (it still compares them by identity). Transients
(49) are the one stage-0 write: each top-level form and each `with-arena` is an arena in name only, and a builder may
be written only in the one it was made in.

---

## References

New in this document (the design report's list covers the rest: [Fla02], [KY22], [Kov22], [SBO18], [TW26], [XWNY23],
[PVSK18], [DHA+13] and others).

- **[BCF+11]** Carl Friedrich Bolz, Antonio Cuni, Maciej Fijałkowski, Michael Leuschel, Samuele Pedroni and Armin Rigo.
  Allocation Removal by Partial Evaluation in a Tracing JIT. PEPM 2011. doi:10.1145/1929501.1929508
- **[AR18]** Nada Amin and Tiark Rompf. Collapsing Towers of Interpreters. Proc. ACM Program. Lang. 2, POPL, Article
  33, 2018.
- **[Bon91]** Anders Bondorf. Automatic Autoprojection of Higher Order Recursive Equations. Science of Computer
  Programming 17(1–3):3–34, 1991.
- **[BR88]** Alan Bawden and Jonathan Rees. Syntactic closures. LFP 1988.
- **[Bor23]** Fernando Borretti. Introducing Austral; How capabilities work in Austral.
  <https://borretti.me/article/introducing-austral>, <https://austral.github.io/tutorial/capability-based-security>
- **[Bri]** Walter Bright. Increasing Compiler Speed by Over 75%. <https://digitalmars.com/articles/b87.html>; users on
  memory: <https://digitalmars.com/d/archives/digitalmars/D/DMD_memory_management_265888.html>
- **[CljT]** Clojure. Transient data structures. <https://clojure.org/reference/transients>
- **[Cogent]** Liam O'Connor et al. Cogent: uniqueness types and certifying compilation. Journal of Functional
  Programming 31, e25, 2021. doi:10.1017/S095679682100023X
- **[CopilotV]** Ryan G. Scott et al. Trustworthy Runtime Verification via Bisimulation (Experience Report). ICFP 2023.
  copilot-verifier: <https://hackage.haskell.org/package/copilot-verifier>
- **[ErlGC]** Erlang garbage collector documentation. <https://www.erlang.org/doc/apps/erts/garbagecollection>
- **[FAA+23]** Matthew Flatt et al. Rhombus: A New Spin on Macros without All the Parentheses. OOPSLA 2023.
  doi:10.1145/3622818
- **[FilC]** Fil-C. <https://fil-c.org/>; LWN coverage, Oct 2025: <https://lwn.net/Articles/1042938/>
- **[GoArena]** Go proposal: memory regions (arenas on indefinite hold).
  <https://go.googlesource.com/proposal/+/HEAD/design/70257-memory-regions.md>
- **[HORM08]** Christian Hofer, Klaus Ostermann, Tillmann Rendel and Adriaan Moors. Polymorphic embedding of DSLs.
  GPCE 2008.
- **[HW08]** David Herman and Mitchell Wand. A Theory of Hygienic Macros. ESOP 2008.
- **[KKRC14]** Yannis Klonatos, Christoph Koch, Tiark Rompf and Hassan Chafi. Building Efficient Query Engines in a
  High-Level Language (LegoBase). VLDB 2014. doi:10.14778/2732951.2732959
- **[Kov-reg]** András Kovács. Lightweight region memory management in a two-stage language. Note,
  <https://gist.github.com/AndrasKovacs/fb172cb813d57da9ac22b95db708c4af> (not yet read).
- **[Kov24]** András Kovács. Closure-Free Functional Programming in a Two-Level Type Theory. PACMPL 8 (ICFP 2024),
  659–692. <https://andraskovacs.github.io/pdfs/2ltt_icfp24.pdf>
- **[KS06]** Oleg Kiselyov and Chung-chieh Shan. Lightweight Static Capabilities. PLPV 2006; ENTCS 174(7):79–104, 2007.
- **[Lac26]** LACUNA: Safe Agents as Recursive Program Holes. arXiv:2605.28617 (2026). I read excerpts only.
- **[LBH+18]** Roland Leißa et al. AnyDSL: A Partial Evaluation Framework for Programming High-Performance Libraries.
  OOPSLA 2018. <https://anydsl.github.io>
- **[LKXY26]** Li, Kramarz, Xie and Yallop. Mechanised Semantics of Multi-stage Programming. PACMPL 10 (OOPSLA1 2026).
  doi:10.1145/3798260
- **[MaxMap]** Fedora change: increase vm.max_map_count. <https://fedoraproject.org/wiki/Changes/IncreaseVmMaxMapCount>
- **[MGM+06]** Vijay S. Menon, Neal Glew, Brian R. Murphy, Andrew McCreight, Tatiana Shpeisman, Ali-Reza Adl-Tabatabai
  and Leaf Petersen. A Verifiable SSA Program Representation for Aggressive Compiler Optimization. POPL 2006.
- **[MI26]** Yuito Murase and Atsushi Igarashi. Refined² Environment Classifiers. arXiv:2608.07888 (August 2026).
  Static scope safety for MetaML-style staging with mutable state, mechanised in Rocq; no let-insertion. Read up to
  §7.1.
- **[Mil06]** Mark S. Miller. Robust Composition. PhD thesis, Johns Hopkins, 2006; see also
  <https://en.wikipedia.org/wiki/Object-capability_model>
- **[Mur25]** Yuito Murase. Hygienic Macros via Staged Environment Machines (position paper). Scheme Workshop 2025.
  <https://www.fos.kuis.kyoto-u.ac.jp/~murase/files/scheme2025-stagedenvmachine.pdf>
- **[NLSW16]** Shayan Najd, Sam Lindley, Josef Svenningsson and Philip Wadler. Everything old is new again: quoted
  domain-specific languages. PEPM 2016.
- **[Noo18]** Matt Noonan. Ghosts of Departed Proofs (Functional Pearl). Haskell Symposium 2018.
- **[OEW+16]** Leo Osvald, Grégory Essertel, Xilun Wu, Lilliam I. González Alayón and Tiark Rompf. Gentrification Gone
  too Far? Affordable 2nd-Class Values for Fun and (Co-)Effect. OOPSLA 2016.
  <https://www.cs.purdue.edu/homes/rompf/papers/osvald-oopsla16.pdf>
- **[OZX+26]** Martin Odersky, Yaoyu Zhao, Yichen Xu, Oliver Bračevac and Cao Nguyen Pham. Tracking Capabilities for
  Safer Agents. arXiv:2603.00991 (2026); published as Securing Agents With Tracked Capabilities, CAIS 2026.
  doi:10.1145/3786335.3813127 (DOI not verified). Read through §3.5.
- **[Pony]** Pony tutorial: reference capabilities, recovering capabilities.
  <https://tutorial.ponylang.io/reference-capabilities/>
- **[PLW20]** Matthew Pickering, Andres Löh and Nicolas Wu. Staged Sums of Products. Haskell Symposium 2020.
  doi:10.1145/3406088.3409021
- **[RAM+13]** Tiark Rompf, Nada Amin, Adriaan Moors, Philipp Haller and Martin Odersky. Scala-Virtualized: linguistic
  reuse for deep embeddings. HOSC 2013.
- **[Ree96]** Jonathan Rees. A Security Kernel Based on the Lambda-Calculus. MIT AI Memo 1564, 1996.
- **[RKJ08]** Patrick M. Rondon, Ming Kawaguchi and Ranjit Jhala. Liquid Types. PLDI 2008.
- **[RSZ+22]** Dimitri Racordon, Denys Shabalin, Daniel Zheng, Dave Abrahams and Brennan Saeta. Implementation
  Strategies for Mutable Value Semantics. JOT 2022.
- **[RustSandbox]** Rust project goal "Explore sandboxed build scripts" (2024H2):
  <https://rust-lang.github.io/rust-project-goals/2024h2/sandboxed-build-script.html>; discussion:
  <https://internals.rust-lang.org/t/sandbox-build-rs-and-proc-macros/16345>
- **[RXdML21]** Alex Reinking, Ningning Xie, Leonardo de Moura and Daan Leijen. Perceus: Garbage Free Reference
  Counting with Reuse. PLDI 2021.
- **[Socket25]** Socket. Popular Rust crates compromised in build-time supply chain attack.
  <https://www.socket.dev/blog/popular-rust-crates-compromised>
- **[SPy]** Antonio Cuni. SPy (Static Python), redshifting.
  <https://antocuni.eu/2026/03/25/inside-spy-part-2-language-semantics>
- **[Stageleft]** Shadaj Laddad et al. Stageleft: Multi-stage Programming in Standard Rust. GPCE 2026.
  doi:10.1145/3814885.3816414
- **[UdM20]** Sebastian Ullrich and Leonardo de Moura. Beyond Notations: Hygienic Macro Expansion for Theorem Proving
  Languages. IJCAR 2020.
- **[Uma26]** Seiji Umatani. Hygienic-macro-based Domain-specific Language for Multi-stage Programming That Requires No
  Changes to the Host Implementation. Journal of Information Processing 34:413–428, 2026. doi:10.2197/ipsjjip.34.413
- **[Unison]** Unison: the big idea. <https://www.unison-lang.org/docs/the-big-idea/>
- **[WYFA20]** Sam Westrick, Rohan Yadav, Matthew Fluet and Umut A. Acar. Disentanglement in Nested-Parallel Programs.
  POPL 2020. doi:10.1145/3371115
- **[XP98]** Hongwei Xi and Frank Pfenning. Eliminating Array Bound Checking Through Dependent Types. PLDI 1998.
- **[Yal17]** Jeremy Yallop. Staged Generic Programming. ICFP 2017.
- **[Yal26]** Jeremy Yallop. Bringing mixed-stage programming to OCaml. Keynote, GPCE 2026.
  <https://2026.ecoop.org/home/gpce-2026>
- **[Yang15]** Edward Z. Yang, Giovanni Campagna, Ömer S. Ağacan, Ahmed El-Hassany, Abhishek Kulkarni and Ryan R.
  Newton. Efficient Communication and Collection with Compact Normal Forms. ICFP 2015.
- **[Zig]** Zig language reference, comptime: <https://ziglang.org/documentation/master>
