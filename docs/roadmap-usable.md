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

Each step has one measurable acceptance test, in the style of 01–20.

| exp | step                                                                                  | acceptance test                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| --- | ------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 21  | run-time memory, seen from staging (done)                                             | staged code allocates only what the program needs; `code-report` reads the rest off the generated code (§8)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| 21b | collecting at returns, simulated (done)                                               | peaks 7–12× lower for 0–4% copying with the doubling rule; no escapes (see [arenas-and-immutability.md](arenas-and-immutability.md))                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 21c | collecting at tail calls, simulated (done)                                            | 18: 18,742 → 527 objects; a stream loop 7,539 → 261 without `loop-carry`; an exact use-after-free check finds 0                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 21d | the arena runtime in C (done)                                                         | bump allocation 3.5–3.8 ns per object vs 22–31 for `malloc`; 4–19 ns per object copied; a region costs a compiled call 0.3–0.5 ns                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 22  | golden outputs; source positions (done)                                               | every experiment in both modes against `tests/golden/`; an error in generated code names the bracket that made it (interpreted only)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 22a | generated names by content (done)                                                     | `genlet_memo` and `Locus.table` deleted; the same code up to renaming, except that 13 now shares one `(expensive 10)` across forms                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 22b | no first-class continuations (done)                                                   | `shift`/`reset`, fibers, replay and C4C deleted; 05b, 08b and 16 in explicit CPS generate the same code                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 22c | Core and its two consumers (done)                                                     | [core.md](core.md), checked on every bracket of every experiment; `offshore` compiles `set!`/`while`, `run` refuses them                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| 23  | file as a bracket; syntax closures (done)                                             | `desugar` deleted; `let*` and `case` are splices in `prelude.eb`; 18 and 19 generate byte-identical code in the same number of steps                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 24  | records, variants, `match`, `derive-*` (done)                                         | 10 derives from `(record person ...)` with no separate schema; `point` derives eq/show/validate; bytes, `#\a`, `i64` traps                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| 25  | modules with phases (done)                                                            | `lib/streams.eb`, imported at stage 0 and with `import~` at stage −1 in one program: two instances; wrong-stage uses are unbound                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 26  | lexical authority (D) (done)                                                          | 07's bug is an error naming the helper's bracket; effects only in programs' stage-0 code; every experiment and library passes                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| 27  | eb/C: structs, slices, loops, `inout` (done)                                          | 17's pipelines over slices agree with `run`; `box` of two `point`s round-trips; reports per export; bounds checks cost 8–12% in `dot`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 28  | proofs as values (F) (done)                                                           | fused pipelines: 0 checks; a hand-written loop: 1 per access; proved `dot` = hand C, checked +8–10%; `cc` already removes some checks                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 29  | `import-c`, `#line`, `emit` (done)                                                    | `struct tm` from `<time.h>` via clang's AST; a derived printer runs in a C program; gdb steps through the `.msp` and `.eb` lines                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 31  | builders (G) (done)                                                                   | every other experiment agrees with its erasure: 7,321 runs, 7,380 calls (most in 15, varying by run); 12's extrusions counted apart; 18's bracketed predicates get the index join                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 32  | images and a generation cache (done)                                                  | data and code saved and loaded with `pickle`; every experiment's second run takes all its defs from the cache, same output; 18: 285 ms of generation loads in 2 ms                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 33  | parallel generation (done)                                                            | 19's bodies generated by forked workers, joined as images: byte-identical for 1–16 workers; all 16 forms independent; 256 functions 3.8× faster with 8                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 34  | a long-running stage-0 program (done)                                                 | maps as HAMTs; 1024 functions compiled a form at a time in linear time; peak a small multiple of the result; copying 89% → 9% with tenuring; hashing ≈ 4% of generation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 35  | names by place (done)                                                                 | an edit to 18's data misses 2 of 18 defs (32: 15), output as with an empty cache; goldens unchanged but 32/33's bytes; no renumbering                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 36  | kernels that write (done)                                                             | prefix sums into an `(inout (slice t))` agree with stage 0; traps on the inputs where `run` raises; checked arithmetic costs 12% on a dot product                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 37  | variants and `match` in C (done)                                                      | tagged unions from descriptors, `match` as a chain of tag tests: an evaluator over a 2,000-node tree agrees with `run`, traps where it raises; a kernel's own structs                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 38  | one C unit (done)                                                                     | `c-emit` of four kernels holds each module function once per set of types (17 functions → 11); `last` at two types is two C functions; a C program built from it agrees                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 39  | C in, C out (done)                                                                    | `c-import` reads enums and prototypes; a C function is a value a kernel calls only if given it: `<ctype.h>` kernels agree with `run`; an `int` argument traps out of range                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| 40  | proofs from ranges and constants (done)                                               | `s-indices`/`s-windows` for ranges, `with-length` for constants: 28's indexed dot product 2 checks → 0 (= hand C), a 5-tap convolution 10 per window → 1 in all                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 41  | `eb build` and the library (done)                                                     | Plan 2's example end to end: `ellabella2 build` writes one `.c`/`.h`, a C program with no other library prints what `run` gave; `lib/regex.eb`, `format.eb`, `strings.eb`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 42  | proofs users make (done)                                                              | a user's stencil over `1 .. n-2` via `s-guarded`: 4 checks per element → 0 and one test, 1.8× faster, within a few % of hand C with wrapping arithmetic; lemmas carry proofs across vectors; a false `trust-index` proof traps in a debug build                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 43  | code values as later values (I) (done)                                                | no brackets: `power[13]` and `calc[t]` generate 01's and the hand-staged code exactly; an interpreter's loop becomes a `letrec` loop; 36's `squares-into` but for one `let`; 18 rewritten: its code but for one `let`, 38% fewer steps unoptimised; 0 erasure mismatches; 2 generators changed                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 44  | a surface syntax (done)                                                               | `.ella` files read by an eb reader: 43's `power`, `calc`, interpreter, `map_into` and 18's rewrite generate exactly 43's code; same output in both modes; 0 erasure mismatches; errors at surface lines                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 45  | splices in the surface syntax (done)                                                  | `splice f(test, body: block)` without brackets: `unless` is the hand-written `if`; a `for` kernel compiles to C and agrees; `block(i)`, `name`, `syntax`, patterns; `@derive` on records and variants; `import static`; library splices can't generate effects                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 46  | a surface printer (done)                                                              | `surface_show`, in eb: 43–45's eleven generated programs print in the surface syntax, read back as themselves, and compute the same (stage 0, C, 18's rows); `power[13]` is four lines; printed text loses its authority (`unchecked_add`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| 47  | what 44–46 found, fixed (done)                                                        | a name defined twice in a program's source is an error (found 43's `q-gen2`); `vector->list` reads; `f[k](x)` is the compiled call; `==` and one-armed `if` in C kernels; a silent `if c: n = n + 1` bug; reader 3× faster                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| 47b | 42's proofs in the surface syntax (done)                                              | Writing 42's kernels as `.ella` found four gaps, fixed in `lib/surface.eb` and the library. `at+`, `set-at+!` and `str=?` had no surface spelling (`+` and `=` read as operators): they are `at-offset`, `set-at-offset!` and `str-equal?`. Line breaks in brackets didn't count, so a block written in a bracket ran together: a line in brackets ending in `:` and followed by a line indented further now opens a block, ended by a dedent past it or by the `)`, `]` or `,` that ends the item. `$f(a) fn(x):` gave the lambda to the escape, not to `f`. `'%block` was `%` and `block`. The acceptance test: 42's guarded stencil, lemmas and trusted gather, written with blocks in brackets and nested trailing lambdas, have no checks in their loops and agree with stage 0; a false trusted proof traps in a debug build; each new reader case reads as its one-line form                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 48  | sized integers in kernels (done)                                                      | `i8`–`u64` as storage: a `(slice u8)` is C's `uint8_t`, a record of four `u8` a 4-byte struct; arithmetic widens, a sized place takes `as-u8` (checked) or `wrap-u8`, the same at stage 0, so `run` and C agree and trap alike; c-import reads `short`, `unsigned char`, `size_t` at their sizes                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 49  | transients (done)                                                                     | `transient`, `push!`, `map-set!`, `freeze!`: a vector of 1,000 in 1,000 words where `vector-set` takes 1,001,000, a map of 1,000 in 1,919 words where `map-set` takes 47,240; a builder written only in its own arena (each top-level form, `with-arena`); a kernel writes into one; `lib/build.eb`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 50  | the hosted tier (Plan 5, S1) (done)                                                   | 19's compiled program as native C over `runtime/eb.c`: all its tests agree with `run`, 5–50× faster than `--compile`; regions collected at returns (sort 2000: arena peak 37% of what it allocates); closures, symbols, i64 past 63 bits and traps as at stage 0; the emitter is eb (`lib/hosted.eb`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 51  | whole programs in the hosted tier (done)                                              | module-level functions (the prelude's too) and records in C: an evaluator over a variant, its trees built at run time, agrees with `run`; a self tail call is a loop collected at each iteration (a million iterations allocating 9M words peak at about 4,000); `hosted-exe` writes a standalone program that prints what stage 0 prints                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 52  | the evaluator in eb (Plan 5, S2, first piece) (done)                                  | `lib/eval.eb` is `Interp.ev` and `Interp.apply`: all of stage-0 Core and 43's R2, R3 and R6; with `--eval=eb` every experiment prints what the prototype prints, step counts, memory meters and error positions included (`tests/evaleb.py`); 5–8× slower than the prototype's evaluator; brackets, placement and the prototype's data still reached through privileged primitives                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 53  | building code in eb (Plan 5, S2) (done)                                               | `lib/bracket.eb` is `Interp.build`: binders renamed, escapes evaluated by eval.eb, stage-0 values persisted, positions kept, binders and conditional parts as scopes for genlets; brackets and the file as a bracket are built by it under `--eval=eb`, and every experiment still prints what the prototype prints; placement, module names and splice calls still the prototype's                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 54  | placement in eb (Plan 5, S2) (done)                                                   | `lib/place.eb` is the accumulator, `place`, slots, `strip_slots` and guarding: every `Acc`, `place` and `strip_slots` of the prototype (`closed_ast` too) runs it under `--eval=eb` (`placement.EB`); every experiment still prints what the prototype prints                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| 55  | names and splice calls in eb (Plan 5, S2) (done)                                      | `lib/names.eb` is `Interp.global_name`, `effect`, `check_statement`, `splice_call`, `code_of` and `in_module`: what a name bound by no binder means (module scope, effects, privileges), splice calls with rest lists, code-of; every experiment still prints what the prototype prints                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| 56  | the reader in eb, native (Plan 5, S2 on eb data) (done)                               | `lib/read.eb`, compiled by the hosted tier, reads all 77 source files as the prototype does, form by form and line by line (`tests/reader.py`); 765× faster than the same reader at stage 0; the runtime gained `read-file`, `list->vector`, `string-concat` and hashed symbols                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 57  | state in the native runtime (Plan 5, S2 on eb data) (done)                            | `runtime/eb.c` has builders, maps and `try`. A builder's storage is malloc'd and a registry of live builders makes them roots: a collection copies what an older builder points to in the region (when the newest pointer written into it is there), scans one made in the region when the copy reaches its header, and frees it when not. Programs that keep their state in builders and maps across collected regions, and trap and recover, agree with stage 0, natively and standalone; dead builders are freed. A region that nothing can survive is now collected despite the 2x rule (21d), which bet that what callees kept was still live: a loop calling an allocating loop no longer keeps everything until it returns. `map-keys` is still missing: stage 0's key order follows content digests. Hosted code resolves relative paths as stage 0 does, against the file being run (56's standalone program had failed on that)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 58  | the evaluator on eb data, native (Plan 5, S2 on eb data) (done)                       | `lib/core.eb` is `eval.eb`'s `%` interface over eb data: a form is (core items where), an environment a chain of frames over the module's map builder, a closure and a primitive records. `lib/native.eb` links the two (`hosted-exe`'s links compile each `%` name as core.eb's function), adds the primitives a stage-0 program calls and the top-level loop, and the hosted tier compiles it all to one program. `ellabella2 --native` expands the program in the prototype (60 moves that) and writes its Core as text `read.eb` reads; the native program evaluates it. 58's own stage-0 programs and 10 print their goldens, step counts and error positions included; every other experiment runs natively until its first bracket (59) or a primitive that isn't native (meters, C tools, `check`); `tests/native.py` keeps the count. 9 queens, 10 million steps: 0.9 s, 3× faster than the prototype's evaluator (2.7 s) and 24× faster than `--eval=eb`. Argument frames are vectors natively (`%frame-push`): as builders they were the collector's roots for as long as each call lasted, and every return scanned them all: 58 took 41 s, and takes under half a second. Not yet: printing a map (stage 0's key order, `map-keys`), floats, the stage-0 write rule, and records with more than 8 fields                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 59  | brackets, code values and placement on eb data, native (Plan 5, S2 on eb data) (done) | `lib/code.eb` is `bracket.eb`'s and `place.eb`'s `%` interface over eb data: a code value is (code ast fv vb cand uid), fv a set of generated names, vb its virtual bindings; a generated name a symbol no source text can write (base·gN, or base·cN by content from a table, 22a); an Acc a vector builder; sets are records over a vector and a map, since the runtime has no `map-keys`. It also prints code (printer.flat, pretty, canonical) and does the scope checks. `lib/later.eb` is later.py: R1–R6, staged functions (R4), genlet, with-locus, genletrec, the computed binders, and kernels' set! and while while generating; run refuses set! and while as check_core does. `lib/native.eb` links bracket.eb and place.eb to code.eb as 58 linked eval.eb to core.eb. Their frames became `%buf`, a vector builder on both sides: eval.eb's `%frame` is a vector natively. What Interp keeps (fresh names, the scope, generating, staging) is in the native program's state, `(program-state)`, a builder a hosted-exe program's main makes at the arena's base. A StageError's message keeps its class through `try`. 27 of 64 experiments print their goldens natively (from 2): every staging experiment that calls no retired consumer (the C back end, `check`, the meters, images) and nothing 60 brings (modules, `map-keys`), and 59's own, which builds a 400-genlet function. 19's self-interpreter is 3× faster than on the prototype. Not yet: syntax closures and splice calls at run time (60), `with-builder` (31), content keys of closures (named by their printed form, not their identity)                                                                                                                                                                                                                                                                                                                          |
| 60  | names, splices and modules on eb data, native (Plan 5, S2 on eb data) (done)          | `lib/expand.eb` is Interp.expand_forms and the module system over eb data, and `names.eb`'s `%` interface: the native program reads the file (read.eb, or surface.eb for .ella), expands it and runs it, so `--native` hands it only the path (and, once, what it is built with: the Python prelude's source, the effects, the privileged names, the prototype's primitive names). A module's scope (ModCtx) is a builder of persistent maps: its names at stage 0 and -1, its splices (a box shared as Python shares the dict), its own names in order, what it defined where, its exports. A module's name is the symbol name·qN, N numbering (file, phase), so instances share nothing and the printer drops the suffix. `def~` (a splice, or a stage -1 value), top-level `~`, `import`/`import~` with specs and renaming, `export`, `load` (quiet), definitions once (47), splice names (26), gen-global resolved where a splice's code becomes top-level forms; syntax closures and their primitives, gen-def, declared, module-instances; surface splices' splice-generate and block-fn (45); with-builder's eval and datum builders (31). A name the prototype has as a primitive but the native program lacks fails where it is called, not where a bracket names it. 28 of 64 experiments print their goldens natively: every one that uses no retired consumer, and 60's own (modules at both phases, splices that define, a load). Expansion included, 18 is 2.8× and 19 3.3× faster than on the prototype. Not yet: the eb surface printer (46's surface-show), `map-keys`, content keys of closures                                                                                                                                                                                                                                                                                                                                    |
| 61  | the printer in eb, native (Plan 5, S2 on eb data) (done)                              | The native program prints what printer.py prints. A map prints its keys in stage 0's order, that of their content digests: runtime/eb.c has BLAKE2b (RFC 7693) over the text of Python's repr of (type name, atom), as values.key_hash, and `map-keys`, so the hosted tier has `map-keys` too. A builder prints as `#<vector builder, 3 so far>` or `#<frozen map builder>` (`builder-info`; a builder's header keeps its kind after freezing). `surface-show` (46) runs natively: `lib/surface-print.eb` is compiled in (its value printer takes what to print for what isn't data, since native closures are records), and `source-code` reads printed code back in a copy of the module's scope. Messages: an overflow says what didn't fit (`__int128`), a substring may not split a UTF-8 character (and the native libraries test prefixes by bytes, not by substring). The acceptance test: `tests/native.py` is a golden harness for the native implementation. Each experiment's native output is compared with the interpreted golden, or, when native stops at a retired consumer, with `tests/golden/NN--native.out`, which records where; `--update` records them. 66 of 66 match, 30 run whole: those 29 and 61's own (map order, builders, pretty code, surface-show and reading it back, the messages). 46 runs whole but for its two checks in C. Not yet: sized integers (48's `as-u8`, `wrap-i8`, ...), and the arena check on builders across top-level forms (49)                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 62  | the hosted tier, native (Plan 5, S3) (done)                                           | `lib/hosted.eb` is compiled into the native program. What it asks of a module-level name (its Core, a value, or a primitive) the native program answers from what it records running each definition (Interp.fn_asts natively, state slot 28), and a module's name name·qN is name in C, as at stage 0. The runtime builds and runs programs: `c-compile` (C text to a program or a shared library with cc -O2, named by the text's content) and `c-exec` (with arguments), effects handed to the native program as `print` is; and `hosted-load` is `dlopen`, a unit with a heap of its own whose values are copied through its eb_host_* functions, functions coming back as functions (what one call made dropped unless its result holds one), with `hosted-heap`. A string over 512 KB was copied short by the collector (16 bits of raw words in a header): a header has 28 bits each for raw words and fields now. The level checker knows eval.eb's `%` interface, so a program may import `lib/native.eb`. The acceptance test: the native program compiles `lib/native.eb` to C byte-identical to the prototype's (1,065,983 bytes), and eb1, the program the native program builds itself (`--native-self`), runs every experiment as eb0 does (`tests/native.py --self`: 67 of 67). 34 of 67 experiments run whole natively: 50, 51 and 57, the hosted tier's, and 62's own (C natively, a unit loaded, the native program compiled). Not yet: compiling a program (63), kernels (64)                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| 62b | closing the loop (Plan 5, S3–S4) (done)                                               | What `native.py` handed the native program is in files that both it and the prototype read: `builtins.eb` (effects, privileged names, eval.eb's `%` interface, the prototype's primitive names, which `tests/native.py` checks), `base.eb` (the Python prelude, which was a string in cli.py) and `runtime/prelude.h` (cgen's C prelude). The native program is handed only where the standard library is. `eb --build` runs the program that builds the native program (native.eb's `build-source`, native.py's `BUILD`) and prints the path of what it built; `build/native/eb` is the current one, and it raises its own stack limit, so it runs with no `ulimit`. The acceptance test: eb1, built by eb0, builds eb2 afresh from C identical to eb1's, byte for byte, and eb2 is eb1's binary (`tests/native.py --self`): S4's fixed point.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 63  | the compiler, native (Plan 5, S3) (done)                                              | `--native --compile` compiles a program as the prototype's `--compile` does in Python: what `run` runs, and each module-level function when it is first called (all it calls compiled into its unit), to hosted-tier C, built with cc and loaded with `dlopen`; `compiling?` and `time-per-call` are native (the runtime's `clock-ns`, handed in). A unit has a heap of its own and can't call the native program back, so only data crosses: a call given a closure, code or a builder, or made while generating (R1–R6), is the interpreted function's; so is all of a function whose Core lets a closure escape (a local function may only be called, a module-level one only named where it is called), and what the hosted tier doesn't compile (brackets, `run`, a module-level closure), so a compiled function never hands back a function but itself. The runtime's errors now read as stage 0's (`car of 10`, `expected a point, got 7`, `index 3 out of range for length 2`, `ZeroDivisionError`), and its `=` is the evaluator's (integers by value, anything else as `eq?`). `c-compile` builds under a per-process name and renames, since experiments now compile the same units at once. The acceptance test: `tests/native.py --compile` runs every experiment natively compiled against the prototype's `--compile` golden (29 whole: the prototype's has Python's unbounded integers and TypeErrors) or its own (`NN--native-compile.out`): 69 of 69; and 59 of 69 print what the native interpreter prints, timings, step counts and error locations aside (the 10 others print their mode, or count steps the compiled code doesn't take). fib 20 takes 70 µs compiled, 19.5 ms interpreted natively, 482 µs under the prototype's `--compile`. Not yet: kernels (64), closures passed into units (a unit calling back)                                                                                                         |
| 64  | the C back end, native (Plan 5, S3) (done)                                            | `lib/cgen.eb` is cgen.py in eb: offshore's subset, kernels (records, variants, slices, sized integers, inouts), inference by unification, tail-calling groups as loops and the rest as static functions, ACSL contracts with the loop invariants and variants it infers, proved indexes, C functions from `c-import` with their preconditions, and units (`c-emit`, `eb-build`). Generated names are canonical's, renamed per instance (`x_1·hN`, printed `x_1`), so two instances' types never meet. `lib/check.eb` is the level checker (`check`), its messages the prototype's. A kernel is loaded through C glue the back end writes for it (`eb_kglue_NAME`): it converts arguments and results through a table of the runtime's accessors (`eb_kh`), traps as stage 0 raises (`setjmp`), declares no libc header (a kernel may be called `div`), and is called with a new effect, `c-call`, which `dlopen`s it once; files are written with `c-write`. `c-time`, `c-import` (clang's JSON AST, read by a JSON reader in eb), `c-exe`, `c-run` and `c-debug` (gdb) are native, as are the proof primitives and `code-authority`. `ellabella2 --native build` writes, for each of the 13 experiments `tests/verify.py` proves, the unit the prototype writes, byte for byte, and `tests/verify.py --native` finds what was recorded. 61 of 69 experiments run whole natively (from 37); the 8 left use the meters (21–21d), images, `par-map`, `wall-time` or `words`. Compiled, 57 of 69 print what they print interpreted (37 now runs to a record a unit returns, a copy, so `eq?` to the original is `#f`). Not yet: the whole-program level check before a native run (check.eb is there), the meters and images                                                                                                                                                                                                                            |
| 65  | `run` while a native program runs (Plan 5, S5) (done)                                 | Under `--native --compile` compiling is tiered. Code `run` runs once is interpreted. A function, what `run` returns or a module-level one, starts interpreted and is compiled when its interpreted calls have spent what compiling it costs (ski rental, within about 2× of knowing the number of calls in advance): after a millisecond (`tier-probe`) its unit's C is made and looked up in `c-compile`'s cache by content (`(c-compile src 'probe)`, in the runtime and the prototype), and a unit built before, in this or another process, is loaded at once; otherwise it waits for a cold compile's cost, the last one measured (0.3 s at first: cc -O2 on the runtime and the unit). A `letrec` that hands back one of its functions is compilable now (15's generated `fib`: 2.1 ms → 6.2 µs). `(compiled? f)` (new, both implementations) says whether f is compiled now; `wall-time` and `clock-ns` are native, so 34 runs further. The acceptance test, 15's break-even natively: `run` takes 11 µs (142 µs in 63, which compiled all it ran), so the generated power pays for itself after about 16 calls, as when interpreted (5 in the prototype), against about 2,100 compiling eagerly (270 under the prototype's `--compile`). Experiment 65 shows a function from `run` interpreted for its first 10,000 calls and compiled within a million, and a module-level one compiled after its first calls. Compiled, 60 of 70 experiments print what they print interpreted (57 of 69), since what runs once is interpreted. Not yet: on-stack replacement (a call doesn't change tier while it runs), and a call through a tiered function isn't a tail call (a deep loop through one grows the stack)                                                                                                                                                                                                                                 |
| 66  | the native gaps closed (done)                                                         | The meters run natively, measuring the native program: what the object program allocates is counted where a primitive makes it (a pair, a closure, a code value, a vector, a map), and a trace of one call records each object made with the traced objects it points to (runtime/eb.c numbers a traced object in a hidden field and walks what a value reaches), each closure call and each return, replayed under 21b-34's policies. Where the object program's allocations are the same they agree with the prototype (19's sort: 11,342 pairs and 5,891 closures; 18's query: 71,889 objects and an ideal peak of 79), and where the prototype counts its Python heap they don't (a quote is made once natively; maps are hash tables, one object each; the ideal peak is a collection at every return and tail call). Images are runtime/eb.c's text, with sharing and cycles; `par-map` forks workers and joins their results as images whose pointers into the parent stay pointers, numbering each worker's names in a range of its own and unifying names by content with the parent's, so its code is byte-identical to `map`'s for 1 to 16 workers (4.5x faster with 16). Builders keep to their arena (49), and the whole program is level-checked before it runs. The acceptance test: no experiment stops early natively (`tests/native.py`: 0 stop early, 63 of 71 print their interpreted golden exactly, the other 8 differ only in what they measure); experiment 66 prints the same in both. Found: natively `map-set` copies a map's hash table, so building a map key by key is quadratic (49: 2.7M words for 1,000 keys; 47,240 in the prototype's trie)                                                                                                                                                                                                                                                                       |
| 67  | persistent maps, native (done)                                                        | A native map is values.py's HAMT in runtime/eb.c (K_MAP: the count and a root; K_HNODE: a 32-bit bitmap and its slots, each an entry or a node one level down; at the tenth level, the entries whose hashes are equal). A key's hash is its content's digest, 48 bits shifted to 50 as values.key_hash (kept for a symbol and a small integer), so the trie has the prototype's shape and lists keys in `map-keys`' order with no sort. `map-set` and `map-remove` copy one path; a map builder stays a hash table, which `freeze!` builds into a trie at once; images, `equal?` and units (`eb_host_map_fill`, in the prototype's ctypes too) read a map's entries in order. `(words thunk)` counts the nodes made, a word a slot and one a node, as the prototype does. The acceptance test: words to build a map by `map-set` match the prototype's and grow as log n a key (experiment 67, the same in both: 10 keys 68 words, 100 2,588, 1,000 47,240, 10,000 698,369; one more key into 10,000: 78), and 49 natively drops from 2,697,904 words to 47,240. `map-set` into 500 keys is twice as fast; `map-get` is as fast as before. Not yet: a map builder as a trie written in place (the prototype's transient, 49: 1,613 words natively against 1,919)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 68  | compiled code on the native heap (P6, done)                                           | A unit the compiler builds (`--native --compile`) is runtime/eb.c compiled again with `EB_SHARED_UNIT`: the runtime's state is one struct (`eb_shared`: the arena, frames, builders, symbols, trap handlers, program state, counters), the program's own, and a unit's copy of the runtime points at it (`eb_shared_run`, which `c-hosted-run` calls when a unit has it), so the unit allocates in the program's arena and its values are the program's. Its constants are made in address space of its own, which no collection reaches (and which a `par-map` worker's image points into, as into the arena, if it was loaded before the fork). A C closure is the compiled function; a call passes its arguments as they are. Compiled code calling something that isn't a C closure (an interpreted closure, a primitive) goes through the evaluator (program state 36, `EB_APPLY_SLOT`), and the evaluator calls a C closure (`host-fn?`, new) directly; in a unit `record?` doesn't see the evaluator's own records, as the native program's doesn't. So the escape checks go (63's `escape-free?`): a function that takes, makes or returns closures is compiled. Calls made while generating stay interpreted, and so do calls while a meter runs (it counts what the evaluator makes, so 21 compiled now prints what it prints interpreted instead of what the clock decided), calls with a builder (its arena check is the evaluator's) or with more than 4 arguments. The acceptance test: experiment 68's functions over closures compile and agree with the interpreter in all four modes, and a compiled call with a list of 200,000 costs what one with 10 does (1.63 µs; 14.2 ms in 67, which copied it in). 51 compiled now prints the prototype's `--compile` golden. Not yet: code run while generating (69)                                                                                                                      |
| 69  | generators compiled (P6, done)                                                        | Before compiling a function, `--native --compile` rewrites its Core (native.eb's islands): what only the evaluator can do becomes `(%island key i vars...)`, which compiled code hands to the evaluator with the values of the variables it uses (a service hook in program state, 37). Those are a bracket with its escapes, `run`, `set!` and `while`, and an `if`, `cond`, `and` or `or` whose test is code when it runs (R2, tested once). A lifting primitive given code calls the evaluator's (R1, hosted.eb's `r1-guard`, in shared units only), and each function body, called while code is being generated or while a meter runs, runs as the interpreter would (R3–R6). A name the hosted tier can't compile (a primitive only the evaluator has, a closure in a module-level value, a function that isn't plain) is looked up when used, and `print`, `error` and builders' writes are always the evaluator's (a load is quiet; arenas are checked). A unit's C depends on its functions alone, so a probe finds a unit built by an earlier run. The acceptance test: experiment 69's generators compile in every mode that compiles natively and build the interpreter's code, R1 and R2 included, and 19's compiler generating 16 functions takes 3.1 ms compiled against 11.2 ms interpreted (68: 5.5 ms; the prototype 22.6 ms, 7.4 ms under its `--compile`). Compiled, 62 of 74 experiments print what they print interpreted. Not yet: a function called while generating (in a staged call or a branch on code) is interpreted as a whole, and brackets aren't compiled as calls to the builder. (19's `cv` is compiled, inside `comp-prog`'s unit, so `(compiled? cv)` is #f: 19 doesn't generate in R3–R6's sense, since a bracket's escapes aren't generating)                                                                                                                                                                |
| 70  | compiled while generating (P6, done)                                                  | A compiled function has two bodies, chosen when it is called (`%generating?`, program state 4): the one it runs, and the one it runs while generating, inside a staged call (R4), a branch on code (R2) or a splice. In the second, a name bound to code, a parameter or a `let`'s, or one the body assigns, is bound by later.eb's `later-bind` (a genlet, or a `let` where it is if the code has an effect or reads a kernel's variable: R3), through the unit's service hook, with the rest of the body a compiled continuation given what each name is bound to; a `do`'s code before its last is statements (`later-do-values`, R6); and an effect compiled code calls through the evaluator's hook is generated (R6). A function of more than 4 parameters still runs as the interpreter would then. Meters still interpret what they count. In a unit on the native heap a call of an unknown function with more than 4 arguments and a primitive of any number of arguments used as a value go through the evaluator instead of keeping the function from compiling (most experiments had a unit refused for one of them). The acceptance test: experiment 70's helpers, called from a staged function, compile and build the interpreter's code (genlets for a `let` and a parameter, a generated `print` as a statement, R2's branches), and a staged Horner's rule whose coefficients are computed while generating takes 0.77 ms compiled, against 9.2 ms interpreted natively (9.7 ms under 69's compiler; 29 ms in the prototype). Not yet: brackets compiled as calls to the builder; what remains of generation is the evaluator's building of code, native C already                                                                                                                                                                                                                                                                |
| 71  | the native program by default (done)                                                  | `ellabella2 file` runs the native program (built into `build/native/` from its sources the first time, and again when they change), compiling as it runs (65's tiers), as `build/native/eb file` does; `--interpret` turns compiling off. The prototype runs a program with `--proto`, and what only it has (`--cache`, `--erase-check`, `--eval=eb`, `--check-proofs`) needs `--proto`; the harnesses run it so (golden.py's `MSP`). The prototype stays the reference: the goldens are its output, and the native program's own goldens are for what measures the implementation (the meters, image and fork bytes), for which nothing in the native program needed to change. Fixed on the way: the command's exit status (main runs on a thread, so `sys.exit` only ended the thread), and a relative path given to the native program (its directory was taken to be the current one, so a relative `load` failed outside it). Found: a golden that prints whether a function is compiled can depend on what `c-compile`'s cache holds from earlier runs (69's `(compiled? cv)`, now not printed). The acceptance test: with no flags a program is compiled as it runs (experiment 71: `(compiling?)` is #t, and a function called 10,000 times is compiled), every experiment prints its golden so (`tests/native.py --compile`: 76 of 76), and the prototype's harnesses pass with `--proto`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| 72  | tail calls, and a running call compiled (done)                                        | The native evaluator made every call a C call, so a loop written as a tail call took stack and arena for each iteration, freed only when its first call returned (300,000 iterations: 710 MB; ten million: 23 GB in 43 s, and compiled, killed after 27 GB). eval.eb's eb-ev now evaluates what a form evaluates last itself: an `if`'s branches, a `let`'s, `letrec`'s and `do`'s bodies, `cond`'s chosen clause, and a call's closure body, which `ev-call` returns from inside `%located` as `(%tail body env)`. The hosted tier makes eb-ev's calls of itself a loop, collecting at each (§8), so the loop runs in constant space. Errors keep their positions, since an error takes its innermost application's. `and`, `or` and what generating evaluates aren't tails. A tiered function's wrapper timed each outer call and made its inner calls C calls; now an inner call is a tail as well (`%tail-call`, new in eval.eb's interface: core.eb's `core-tail-call`, always #f in ebeval.py), and every 256th goes through the wrapper, which compiles the function if what the running call has spent pays for it, so the rest of the loop runs compiled. The acceptance test: experiment 72's loops through each tail position, self- and mutually recursive, give the prototype's values (within its Python recursion limit), and ten million iterations interpreted take 10 MB and 10 s (23 GB and 43 s before), a million compiled 1.3 s; one call of 1.5 million steps is compiled while it runs, 0.96 s against 3.6 s interpreted (37.5 ms once compiled). Under `--eval=eb` 21b's and 21c's ideal peaks fall (6993 to 6531 in 21c's streams), since eval.eb no longer keeps a finished caller's environment, as the prototype's evaluator does; `tests/evaleb.py` doesn't compare that number. Found again: what a golden says about whether a function is compiled can follow `c-compile`'s cache (71's `longest`, now not printed) |
| 73  | proofs in the hosted tier (done)                                                      | §F's "Proofs at the C boundary", 2, the part of S3 left: a proof removed bounds checks in kernels only, and the hosted tier's `eb_vector_ref` checked every index. `lib/hosted.eb` now compiles `unchecked-ref` and `unchecked-set!`, which only the standard library emits where a proof covers the index, to `eb_vector_ref_proved` and `eb_vector_set_proved` (runtime/eb.c), which check the vector's kind, since a proof is about the index alone, but not the index; a debug build, `(hosted-load code 'check-proofs)`, checks it too and traps on a false proof, as a kernel's `msp_proof` does. `unchecked-add` stays `+`: the hosted tier's test for overflow is its test for a fixnum, so a proof saves nothing. The acceptance test: experiment 73 compiles 28's and 40's proved loops with `hosted-c` with no bounds check (10 of 10 accesses proved in 40's 5-tap convolution, against 10 checked by hand), the hand-indexed ones keep theirs, every one agrees with `run`, and a `trust-index` lie traps in the debug build. A million-element sum, repeated in the unit, is about 12% faster proved (8.7 against 9.9 ns per element); a call of a `hosted-load` unit copies its arguments into the unit's own heap, which at first hid the difference. Found on the way, with every unit rebuilt cold: a module-level function of more than 4 parameters used as a value in a unit on the native heap was a C closure that nothing can call (70's; `EB_CALL` stops at 4), so it is the evaluator's now, as `+` is; and 68's and 70's goldens no longer print whether a function compiled when that follows the unit cache                                                                                                                                                                                                                                                                                                             |
| 74  | a standard library in the surface syntax (done)                                       | The base library had `map`, `foldl`, `foldr`, `length`, `nth`, `range`, `assoc`, `lookup` and `append`, so the examples wrote their own `filter`, `split` and number parsing. `lib/std.ella` is the library programs import: lists (`filter`, `reject`, `reverse`, `any?`, `all?`, `find`, `count`, `take`, `drop`, `last`, `zip`, `append_all`, `unique`, a stable merge `sort`), numbers (`sum`, `abs`, `min`, `max`, `minimum`, `maximum`), strings (`split`, `split_spaces`, `split_lines`, `join`, `trim`, `starts_with?`, `ends_with?`, `contains?`, `string_index`, `repeat_string`, `upcase`, `downcase`, `string->number`, `number->string`) and maps (`map_entries`, `map_values`, `map_from`, `map_update`), about 200 lines of the surface syntax. The acceptance test: experiment 74's 55 checks, edge cases and UTF-8 included, pass natively and in the prototype, interpreted and compiled, and examples 01 and 06 use the library instead of their own helpers. What writing it found: local `def`s couldn't call each other (each was a `letrec` around the lines after it), so `split_spaces`'s two states had no way to be written; consecutive local `def`s are now one `letrec` group, as a module's top level is. Two names a library wants are taken by primitives or build-time functions every module sees, `words` (a memory meter) and `concat` (a prelude splice helper), so the library has `split_spaces` and `append_all`. There is no re-export, so `join` wraps build.eb's `string-join`. A substring test can't compare with `substring`, which refuses to split a UTF-8 character, so the library compares bytes                                                                                                                                                                                                                                                                                                 |
| 75  | staged functions defined inside a block (done)                                        | A staged function could be defined only at the top of a file: inside a block, `def power[n](x)` read as a `letrec` of `(fn (([] n) x) ...)`, which nothing accepts (found fixing `f[]()`). The reader now makes a local `def` with `[]` parameters what a top-level one is, `(staged-fn 'power '(#t #f) (fn (n x) ...))`, bound by the block's `letrec` with the `def`s beside it. The acceptance test: experiment 75's local staged functions generate the code a top-level one does, use the enclosing function's variables and the local `def`s beside them, take several `[]` parameters or none, and agree with their erasure, natively and in the prototype, interpreted and compiled. PyGen (frozen) gained one refusal: a function that calls `staged-fn` isn't compiled under `--compile`, since `staged-fn` needs its `fn`'s source, as it refuses brackets                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| 76  | range proofs (proposed)                                                               | §F, "Range proofs": a proof that `lo ≤ x < hi` removes overflow, division and narrowing checks as an index proof removes a bounds check. Guards (`guard-in`, `guard-nonzero`), lemmas in `lib/ranges.eb` (`r-add`, `r-mul`, `r-div`, `r-mod`, `r-narrow`, a byte's range, an index's), `trust-range` as an effect; privileged unchecked arithmetic in both tiers, checked under `MSP_CHECK_PROOFS`; CGen asserts each relied-on range in ACSL. Acceptance: (overflow and narrowing) a grayscale kernel over `u8` pixels, `(77r + 150g + 29b) / 256` narrowed to `u8`, has no overflow or narrowing check, and its loop's index arithmetic none either; (division) a loop dividing by a divisor proved non-zero by one guard before it has no division check in the loop; each kernel's report counts its overflow, division and narrowing checks besides its bounds checks; every kernel agrees with `run`, natively and on the prototype, and in the hosted tier (`hosted-c`); a false `trust-range` traps in the debug build; WP proves every range assertion but the trusted one; the proved loops timed against the checked ones                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| 77  | repeatable tier decisions (done)                                                      | S5's compiler (65) decided when to compile by nanoseconds: a function's calls spent time interpreted, and compiling it cost a probe's millisecond when `c-compile`'s cache had its unit, else the last cold compile's time. So whether `(compiled? f)` was `#t` at a point followed the machine and earlier runs, and three goldens broke on it (68's `mapv`, 70's `coef` and `binom`, found in 73). Now a tier counts evaluator steps (`ticks`, which every step increments and compiled code doesn't), and compiling costs `tier-cost`, 5,000,000 steps (about a cold compile's 0.4 s, interpreted at about 13 million steps a second), cached or not: the probe is gone, and a cached unit is only loaded sooner. The acceptance test: experiment 77's function of 3,606 steps a call is compiled at its 1,387th call (5,000,000 / 3,606 = 1,386.6) with the unit cache cold and warm, and 68 and 70 print `compiled?` again for every function, the same both ways. The cost: a function whose unit an earlier run built is now interpreted for its first 5,000,000 steps, where it was loaded after a millisecond                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| 78  | `hosted-load` on the shared heap (done)                                               | Natively a `hosted-load` unit had a heap of its own, as in the prototype: each call copied its arguments in and its value out, so a call given a million-element vector cost about 60 ms however little it did (73 repeated its sums inside the unit to time them). A unit is now built with `EB_SHARED_UNIT`, as the compiler's have been since 68, but without islands or `dyn` (it is closed code): what a call is given and returns cross as they are, and a closure of ours it is given is called through the evaluator's hook (program state 36, now set whether compiling or not), where it was refused. Its C closures are wrapped so `hosted-heap` still reports per function: runtime/eb.c's `(c-hosted-stats #f)` reads the program heap's counters before and after each call. The acceptance test: experiment 78's call on a million-element vector allocates 0 words, takes about 5 ms (60 copying; the prototype's ctypes copy takes 286), and returns the vector `eq?`; our closures and another unit's are called from C; 50, 51 and 57 print the same allocations, collections and words copied as with a heap of their own, but for 57's first call (91 words fewer: its arguments aren't copied), and peaks without the unit heap's own words. Differences: an error raised in our closure, called from C, reads `hosted: ...` as a trap in the unit does; a builder made and dropped in a call is freed when the caller's region is, not when the call returns (57's last count shows 1 live); a function inside a call's value (not the value itself) is the bare C closure, which `hosted-heap` doesn't take. The prototype still copies, so 50, 51, 57, 62 and 78 have native goldens of their own                                                                                                                                                                                                                           |
| 79  | slices made safely in C (done)                                                        | §F, "Proofs at the C boundary", 1: a kernel's checks and proofs are against the length its C caller passes in each slice, so a caller passing `{xs, 1000}` for a 5-element array makes a proved kernel, or a checked one, read past the end. `runtime/prelude.h`, and so every header `eb-build` writes, has `MSP_SLICE(T, a)`, `(T){a, sizeof a / sizeof a[0]}`; C can't name a slice type from its array's, so T is given. A pointer, whose `sizeof` isn't its array's, is refused at compile time under GCC and Clang (`_Static_assert` on `__builtin_types_compatible_p(typeof(a), typeof(&a[0]))`, in a `sizeof(struct {...})` so the macro stays an expression); under Frama-C and other compilers it is the plain count. `(c-exe files flags)` takes compiler flags (both implementations; the cache key includes them), so a test builds a debug build, `-DMSP_CHECK_PROOFS -fsanitize=address`. The acceptance test: 41's `main.c` and experiment 79's `79-main.c` build their slices with the macro (an inout slice too, `msp_mslice_i64`) and print what the kernels print at stage 0; a pointer given to `MSP_SLICE` doesn't compile; a length given wrong by hand traps in the debug build, as a stack and as a heap buffer overflow, natively and in the prototype. Not done: a kernel can't check at entry that a slice's length fits its memory (ASan does at the read), and `msp_str` has no macro (a string literal's `sizeof` counts its NUL)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| 80  | floats (done)                                                                         | §6, "Values, partly": a float was the prototype's accident (its reader fell back on Python's `float()`, so `inf` and `nan` read as floats too) and the native program had none. Now a float is an IEEE double in both tiers (natively a box, `K_FLT`). A literal has a `.` or an exponent, or is `+inf.0`, `-inf.0` or `+nan.0`, in both readers and the surface syntax; it prints as the shortest text that reads back, laid out as Python's `repr` (decision 14). Arithmetic is IEEE's with no traps, and never mixes integers and floats (`(+ 1 1.5)` is an error; `int->float` and `float->int` convert), so a kernel's C types follow from its literals when kernels get an `f64`. `=` and `<` are IEEE's, `eq?` is the same value (`-0.0` apart, NaN itself), and a float isn't a map key. `sqrt`, `exp`, `log`, `sin`, `cos`, `tan`, `atan`, `atan2`, `pow`, `floor`, `ceiling`, `truncate` and `round` are libm's, called by the prototype through ctypes, so both give the same bits. The hosted tier compiles floats and `hosted-load` passes them; kernels refuse them still The acceptance test: `experiments/80-floats.msp` prints the same in the prototype and natively, interpreted and compiled; runtime/eb.c's printer agrees with Python's `repr` on 3,000,000 doubles                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| 81  | floats in kernels (done)                                                              | §6, "Values, partly" and "Kernels": 80 left kernels refusing floats. Now `f64` is a kernel type, C's `double`, wherever a type goes (parameters, results, variables, `(slice f64)`, `(inout (slice f64))`, record fields). A literal 1.5 is an f64, and `+ - * /` and the comparisons are a float's when an argument is known to be one, the rest then floats too (integers and floats never mix, refused when offshoring); `sqrt` ... `round` are libm's in C as at stage 0 (`round` is `nearbyint`); `float->int` is checked in C; `eq?` of floats is refused. c-load passes floats as floats, c-import reads a C `double` as an f64 (struct fields, and C functions, called at stage 0 through glue that converts values). Found on the way: a kernel named like a libm function it calls called itself, and one named like a local of the glue (`r`) didn't compile. The acceptance test: `experiments/81-floats-in-kernels.msp`: kernels and `run` agree bit for bit on signed zeros, infinities, NaN and subnormals, libm included; a header's doubles computed with; the type errors that keep integers and floats apart                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 82  | source positions in compiled code (done)                                              | §6, "Compiled code has no source positions": since compiling is the default (71), an error in a compiled function was located at its nearest interpreted caller, or nowhere. Now native.eb's `ast->datum-at` gives a unit Core's positions (`(%where "at FILE:LINE" e)` around an application), and hosted.eb's `comp-at` stores one in runtime/eb.c's `eb_pos` after a call's arguments, before the call (a store repeating the one before it in a straight run is dropped). A trap caught by `try` gets `eb_pos`'s position unless its message has one, as core.eb's `core-located` appends the innermost application's; a compiled function restores on return the `eb_pos` it found, and the evaluator's hooks (`eb_apply_hook`, `eb_service`) clear it while interpreted code runs, but for a primitive only the evaluator has (`error`), which keeps its call's. The acceptance test: `experiments/82-positions-in-compiled-code.msp`: errors in compiled bodies, `error` called from one, compiled calling compiled and interpreted code, interpreted errors after a compiled call returns, and generated code compiled, each located as interpreted (one golden for both runs); 56's `--compile` golden retired, since its compiled errors now match                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| 84  | patterns (done)                                                                       | The surface syntax couldn't take a value apart (`[a, b] = q` was an error) and had no syntax for a pair or a map. Now `a . b` is a pair (spaced: `a.b` is kept for a record's field, `a .b` is an error), `{"x": 1}` a map, `x => e` a one-expression lambda, and a pattern may go wherever a name is bound: `=` (at the top of a file too), `fn`/`def` parameters, `=>`. Patterns: names, `_`, literals, `a . b`, `[a, b]` (exact), `[a, ..rest]`, `[a, .., y, z]`, `{"k": p}` (exact), `{"k": p, ..}` and `{"k": p, ..rest}`. A pattern is read as the expression it looks like and taken apart by prelude.eb's `%let-pattern`; a mismatch is an error naming the pattern and the value, at the pattern's line (the reader hands the splice an `error` form there). Records and variants are left for later. The acceptance test: `experiments/84-patterns.ella`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| 85  | pipelines (done)                                                                      | `x >>> step >>> ...`, a step to a line (a line starting with `>>>` continues the one above): a name or lambda is called on the value, a call without `it` gets it last, and `it` (reserved) is the value wherever a step writes it; `>>> f >>> g` alone is a function. The reader makes `(%pipe x step ...)`, rewritten by prelude.eb into a `let` per value and calls; `>>>` binds lowest. `assert e` errors at its line with `e`'s text and, for a comparison, both sides. Found on the way: `assert [1, 2]` reads as `assert[1, 2]`, an index. The acceptance test: `experiments/85-pipelines.ella`, Advent of Code's day 1 its last section                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| 86  | ranges (done)                                                                         | `a..b`, the integers from `a` up to `b` without it, and `a..=b`, with it: the reader makes `(range a b)` or `(range a (+ b 1))`. `..` binds below `+` and `-` and above `.` and the comparisons; ranges don't chain. The lexer already read `1..3` as `1`, `..`, `3` (a float needs a digit after its point), and an item of `[ ]` or `{ }` that starts with `..` is still a pattern's rest. The acceptance test: `experiments/86-ranges.ella`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| 87  | for loops (done)                                                                      | `for x in xs: body` runs `body` for each `x`, for its effects (nil): a prelude splice, `(for (in x xs) body)` a `letrec` of its own with `body` a function of `x`. A pattern `x` is the reader's: it makes `x` the name `%p1` and `body` a `%let-pattern`, so a mismatch is an error at the `for`'s line. Found on the way: a first `for` over `while` and `var`, like 45's, can't be stage 0's (immutable: `while` and `set!` are a kernel's), and a recursive splice body unrolls while generating rather than looping (scope extrusion), so the prelude generates the loop itself; a module can define a splice the prelude has but not import one, so 45 and 46 import their kernel loop as `kfor`; `for [a, b]` and `assert [x]` read as an index, now not. The acceptance test: `experiments/87-for.ella`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

Steps 21–21d are done: they measured what staging says about run-time memory, simulated collecting at returns and at
tail calls, and ran that policy in C (§8). Steps 22–29 and 31–62 are done too. What they left for later:

- **Values, partly.** 24 added records, immutable vectors and persistent maps, and the value rules: strings are UTF-8
  bytes (`string-ref` returns an integer, `#\a` is 97) and `i64` arithmetic traps on overflow. Transients (49, §7.11)
  build a vector, map or string in O(n). Floats (80) are IEEE doubles that print as the shortest text that reads back
  and never mix with integers; kernels take them since 81 (`f64`, C's `double`). Wrapping operators (`+% -% *%`) exist
  since 36. The prototype's compiled Python code didn't trap on overflow (PyGen was frozen); the native program's C
  does, interpreted or compiled.
- **Kernels, as 27–48 left them.** `(c-export name (type ...) type code)` in `lib/c.eb` is the export syntax; the types
  are `i64 bool str`, the sized integers `i8`…`u64` (48), `(slice t)`, record names (C structs from their descriptors),
  variant names (tagged unions, 37) and `(inout t)`. Since 36, `(inout (slice t))` is an array the kernel writes with
  `vector-set!`, and C traps on overflow and division by zero (a loaded kernel raises an error instead). A kernel may
  build its own structs (37); a module function it calls is copied once per set of types (38); `c-emit` and
  `ellabella2 build` write one `.c`/`.h` unit (38, 41). A kernel can't build a variant node (it has no heap), and a u64
  is limited to the i64 range. Strings inside values print in double quotes, as the reader reads them.
- **Proofs, as 28, 40 and 42 left them.** `fold-index`, `s-of-vector`, `s-indices`, `s-windows` and `with-length` make
  proofs; a plain `s-range` is still checked, since its bound is just code, and so is a constant index outside a
  `with-length`. (The roadmap's row for 40 named 17's pipelines, but they range over integers and read no vectors: 40
  measures 28's.) User code makes proofs through tests the library emits and lemmas over proofs, or trusts them with
  `trust-index`, an effect (42, §F). "Standard library" means `prelude.eb` and `lib/`, by path. At stage 0
  `unchecked-ref` is still checked. Proofs stop at the kernel: a C caller is trusted for each slice's length, C
  functions take no slices (§F, "Proofs at the C boundary", proposed). The hosted tier has them since 73.
- **C tools, as 29 and 39 left them.** `c-import` reads structs, enums and prototypes (not unions), and maps types it
  doesn't know to `(c "type")`; a kernel can pass such fields along but not compute with them, nor call a C function
  whose prototype has one (pointers; `double` is an f64 since 81) or takes varargs. A C function is a value (39): at
  stage 0 it is found by name in the libraries the process has loaded, so one defined only in the program's own C can't
  be called at stage 0 or through `c-load` (untested in a `c-emit` unit). `c-printer` writes C text from a descriptor;
  `derive-print` (41) builds a kernel instead, but prints a `cstr` field as `...`, since kernels can't read one.
  Strings have no proofs yet: the regex and prefix kernels keep a check per byte read, which `cc` removes where the
  length was just tested. A header's structs depend on the C dialect (glibc hides `tm_gmtoff` under `-std=c11`), so
  import and build share one flag. `#line` is restated before almost every C line, since C counts lines on from each
  directive; the C is noisy but every statement lands on its generator. `c-debug` reads gdb's (or lldb's) text output;
  the golden tests of 29 need clang and gdb.
- **Builders, as 31 left them.** `eval` and `datum` exist; `size`/`cost` don't. Brackets aren't refactored into calls
  on a builder in higher-order abstract syntax: `build` is unchanged, and the other builders interpret the bracket's
  body directly (≈270 lines, plus `tests/erasure.py`). `datum` gives binders their source names and refuses nested
  brackets; its output is for reading, not for splicing back. A generator that decides at stage 0 from the code it is
  given (`code-const?`, `code?`) is read and erased along its general path, which is what makes the erasure a reference
  for its shortcuts. The check runs under `--erase-check` only, interpreted; it doubles the work, and under it 15's
  timings mean nothing. An ill-staged program (12) is a staging error, not a mismatch: erasure is defined for
  well-staged programs.
- **Images and the cache, as 32 left them.** An image is a `pickle` of the value, with symbols, module-level names and
  primitives written as names; sharing is kept. Since 35 the cache's key holds no counter, so an edit misses only the
  `def`s that reach it (18's data: 2 of 18, was 15). Positions and module paths are part of the key, so moving a file
  starts over. The unit is a `def`: generation inside `print` or `bench` (most of 19's) runs every time. Compiled
  closures are Python functions, a resource. `offshore` keeps types for `c-load` in a table, so a `def` that reaches it
  isn't cached. An image keeps no erasure (31).
- **Parallel generation, as 33 left it.** A worker is a forked process, and its result is copied in at the join as an
  image. Its pointers into memory older than the fork are addresses, valid because the child is a copy of the parent;
  arenas would make that the rule rather than a trick. Tasks run in contiguous runs, one fork per worker per `par-map`,
  so forking and copying limit the speedup (16 workers: 4.4× interpreted, 2.5× compiled). Placing bindings stays
  serial. A task's effects are errors, but only those named through the module scope; compiled code calling a primitive
  directly isn't caught. Under `--erase-check` a `par-map` of generators isn't erasable, since an erased `gen-fn` is a
  host function. Since 35 an item's numbers are under (the number `par-map` took, its index), so the join renumbers
  nothing; a genlet whose content names a binder an item made is that item's own, as it should be. Each number carries
  a 48-bit namespace, so a join copies about 14% more.
- **The hosted tier, as 51 left it.** `runtime/eb.c` has pairs, closures, symbols, strings, vectors, records and boxed
  i64s, but no maps. A unit compiles the module-level functions its code reaches, the prelude's included; a
  module-level name bound to data is a constant, copied at load. Core with `set!`/`while`, `run`/`code`, a `letrec`
  binding anything but functions, or an unknown call of more than 4 arguments is refused. A call a function makes to
  itself in tail position is a loop, collected at each iteration (21c's policy); any other tail call, mutual recursion
  included, is a C call and grows the C stack. Units are loaded with `hosted-load` (a shared library per unit, each
  with its own arena) or built as a program with `hosted-exe`, which prints its value; that program has no I/O but
  `print`. Symbols are interned by a linear search, so `string->symbol` at run time is slow. Compiled Python doesn't
  trap on i64 overflow, so `run` and C differ there under `--compile`. Stage 0 recurses in Python for every call, tail
  or not, so a loop the hosted tier runs a million times deep overflows it.
- **The evaluator in eb, as 55 left it.** `lib/eval.eb` evaluates every form, `lib/bracket.eb` builds every bracket,
  `lib/place.eb` places every genlet and `lib/names.eb` resolves names and calls splices (`ellabella2 --eval=eb`), but
  over the prototype's data: a form is a Python list they see as a vector (`%items`, `%seq`) and build as a frame
  (`%form`, `%at`); an environment, a set of variables and a slot's keys are Python dicts and sets (`%set-*`,
  `%dict-*`); a closure, a code value, a virtual binding (`VB`), an `Acc`, a syntax closure and a module context
  (`ModCtx`) are the prototype's objects, and the interpreter's dynamic state is its attributes (`%state`).
  `set!`/`while` and `run` are still `Interp.ev` given that one form; so are `later`'s rules beyond R2/R3/R6 (genlet
  itself, staged functions) and the module system (`expand_forms`, imports, instances, `def~`). They run compiled by
  PyGen, so `--eval=eb` is 5–8× slower than the prototype's evaluator, and take about four Python frames for each of
  its, so `--eval=eb` raises the recursion limit to four million. This bridge is not extended further: since 56 the
  implementation moves onto eb data and runs natively (Plan 5, "S2 on eb data"), and these files are ported onto it
  there, their `%` interface written in eb.
- **Long-running programs, as 34 left them.** Tenuring is simulated by replaying traces, like 21c's policy; 21d's C
  runtime doesn't do it yet. The memory tools count a code value as one object and its syntax not at all, and records
  and vectors not at all. Hashes of map keys are memoised in a table, standing in for the header word; content hashes
  of values aren't memoised. Hashing is about 4% of generation interpreted and 10–12% compiled, since hashing is the
  prototype's own Python either way. `--erase-check` compares only the outermost call of a compared function: calls
  made through a table during a comparison run once, since comparing each level doubled the work per level of
  recursion.
- **Module scope.** Since 25 and 26, every module's names are its own, the program's included: uninterned symbols per
  module and phase. A program that defines `concat` doesn't change the prelude's. An `import~` brings no splices, and a
  module has one splice table, not one per phase.
- **Instances live in one process.** A stage −1 instance is gone, in principle, when the file runs, but in the
  prototype its values stay in `Interp.glob`, and code it generates may still refer to them. A kernel can't (27: it
  reaches only functions, compiled into its C), but code for `run` still can.
- **`load` is an include.** Since 26, `(load "file")` at the top of a program expands the file's forms into the
  program's scope, so 21 can measure 02, 17, 18 and 19. Libraries are imported instead, and can't load.
- **Authority, as 26 left it.** Effects are the names in the root capability: only the program's stage-0 code can name
  them, and stage −1 gets `read-file` limited to its package. They are still primitives a program names, not fields of
  `main`'s argument, so experiments keep writing `(print ...)`. A splice that computes a name with `gen-global` can
  name any stage-0 definition of the module that called it, and so whatever those definitions can do: the caller grants
  that by calling it, as with Racket's unhygienic identifiers. `code-authority` reports names and counts persisted
  values, but a persisted closure's own authority isn't traced. Imports may read any file, not only the package's.
- **Definitions from stage −1.** Since 24, a top-level `~` or splice call may return definitions (`(def x e)`,
  `(def~ x e)`, or a `do` of them), and Core allows them at the top of such code. That is how `record` and `derive-*`
  define functions. Stage-0 code can't see a stage −1 name (the level checker reports it as unbound).

**Step 35 (done): names by place.** Generated names and serials are numbered by two counters for the whole run, so the
cache's key must include where they stand (32), images renumber what they load, and a fork's join renumbers what its
task made (33). Instead, number them within the top-level form that makes them: a form's namespace hashes its module,
phase and source text and how many identical forms precede it, a name's key is `ns.n`, and a `par-map` task's names are
numbered under the parent's, as (its counter at the call, the task's index, the task's own counter). A form is
deterministic given its inputs (stage 0 has no effects or mutation), so the output doesn't change, and the key needs no
counters. Naming binders by content, as 22a named `genlet`s, was considered and set aside: a binder is named before its
body is built, so it would need renaming after, a pass over the body per binder. The audit (10 December): only
`with-locus-rec` orders serials, and only the requests of one locus, all made while one call runs, so within one form;
tasks of a `par-map` inside it keep their order under the nested numbering, as the join's renumbering keeps it now.
Everything else uses serials and keys for identity (content names, images, forks). One order read name strings and so
depended on the counters: which variable a scope error names. It now follows the printed code (`first_printed`), with
no golden output changed. `offshore` sorts lifted parameters by name too, but of code already renamed by `canonical`,
so its C never depended on them. `def_hash` can't be the namespace: expansion makes binders before the hash exists (it
hashes the expanded code), and runs without `--cache` don't compute it. The Python prelude is forms too, so nothing
runs outside one; `time-per-call` restores the form's counter rather than the global ones. An `image-load` of an image
from another run keeps that run's namespaces, so it should map them to fresh ones.

**Steps 36–41: finishing eb/C** (all done). What Plan 2 still lacks, in an order where each step uses the last: kernels
that write and trap (36), sum types (37), then one C unit per build instead of a static copy of every function in every
kernel (38), C functions and types coming in (39), the checks proofs don't yet remove (40), and the tool and library a
user needs (41). Then proofs users make themselves (42, §F, done). Sized integer types (`i8`…`u64`, decision 7, 48) and
transients (49, decision 11) finish this track; Plan 5's S1 is next.

Steps 22–26 are Plan 1 plus D, about 5–7 weeks. After 29 ellabella is a tool someone else could use for real work,
about 4–6 months from now. Step 30 (eb/py, Plan 3) is dropped; the numbers after it are kept. Plan 5's steps S1–S5
follow 29. Steps 32 and 33 test what immutability buys beyond freeing memory
([arenas-and-immutability.md](arenas-and-immutability.md) §2); they and 34 can go anywhere after 25.

**From now on, freeze the Python back end.** `PyGen` keeps working, so the `--compile` columns of the golden tests stay
meaningful, but it gets no new features. New features go into the semantics, `prelude.eb` and the C back end.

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
