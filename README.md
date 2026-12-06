# How far does "just multi-stage programming" go?

`msp.py` is a ~450-line interpreter for a small untyped Lisp-like language. Its
**only** metaprogramming feature is MetaML-style staging:

| form       | meaning                                                              |
| ---------- | -------------------------------------------------------------------- |
| `` `e ``   | bracket: code for `e`, one stage later                               |
| `~e`       | escape: inside a bracket, run `e` now and splice the code it returns |
| `(run c)`  | execute a code value                                                 |
| `(lift v)` | code for a literal value                                             |

Code values are **opaque**: you can build, splice, run and print them. You
cannot inspect, compare, traverse or rewrite them. Binders inside brackets are
renamed automatically (hygiene). A present-stage variable used inside a bracket
is persisted into the code (cross-stage persistence). The language has no
macros, no reflection, no `eval` of data and no types.

One extension sits on top, used only by the `b` experiments: **`(reset e)` /
`(shift k e)`**, one-shot delimited control. It lets 05 and 08 be redone in
direct style, to measure what plain MSP was missing there. Each `reset` runs its
body on its own thread, and `shift` suspends that thread, so a continuation can
be resumed only once. That is enough for let-insertion.

Every file also goes through a **static level checker** before it runs (11). The
language stays dynamically typed: the checker is _gradual_. It infers simple
types (`num`, `bool`, `str`, `sym`, `code(t)`), treats everything else as
unknown, and reports only what is definitely wrong. Two ways around it:

- `(unchecked e)` exempts one expression;
- `--unchecked` turns the checker off for the whole run.

```bash
python3 msp.py experiments/02-interpreter-to-compiler.msp
for f in experiments/*.msp; do echo "== $f"; python3 msp.py "$f"; done
python3 msp.py --unchecked some-file.msp     # skip the level checker
```

"Steps" are evaluator steps counted by the host, a rough cost measure.

## Results

| #   | experiment                                 | works?         | result                                                                                                                    |
| --- | ------------------------------------------ | -------------- | ------------------------------------------------------------------------------------------------------------------------- |
| 01  | specialise `power` on `n`                  | yes            | 148 → 28 steps                                                                                                            |
| 02  | staged interpreter → compiler (Futamura 1) | yes            | 878,756 → 24,761 steps; hand-written: 24,749                                                                              |
| 03  | macros as code→code functions              | partly         | control flow, unrolling and hygiene work. Anything that inspects its argument does not                                    |
| 04  | remove abstraction overhead and simplify   | yes, with work | needs "partially static" values, because generated code can't be simplified afterwards                                    |
| 05  | avoid duplicated computation               | yes, with work | let-insertion requires the generator to be in CPS                                                                         |
| 05b | the same, with `shift/reset`               | yes            | direct style: one `let!` call, no CPS. A misplaced `reset` produces ill-scoped code                                       |
| 06  | regex matcher → specialised matcher        | yes            | 5,130 → 1,757 steps                                                                                                       |
| 07  | three stages (degree → coefficients → x)   | yes            | first try was wrong in a way the language didn't catch (see below)                                                        |
| 08  | automatic differentiation                  | yes            | through staged dual numbers, not by rewriting code                                                                        |
| 08b | autodiff with sharing, `shift/reset`       | yes            | user's `f` unchanged. The CPS version forces `f` into CPS too; both generate identical code                               |
| 09  | edge cases                                 | —              | stage errors, running open code, code equality, mutual recursion                                                          |
| 10  | "deriving" validators from a schema        | yes            | only if the schema is supplied as data                                                                                    |
| 11  | static level checker                       | mostly         | catches 09a, 09b, 09h, the 07 bug, missing `~`. Misses anything through a function parameter, and 05b's misplaced `reset` |

### What plain MSP can do

- **Partial evaluation and specialization.** This is what staging is for:
  `power`, regex matching, dot products with known vectors.
- **Turning interpreters into compilers.** Stage an interpreter and you get a
  compiler (the first Futamura projection). In 02 the compiled program costs
  within 0.05% of the hand-written program. For building DSLs this is the most
  important result.
- **Removing abstraction overhead.** Code written once against an interface (a
  dictionary such as `+ * 0`) can be instantiated with staged operations, and
  the dictionary disappears from the generated code (04, 08). This is how
  generics and type classes compile to fast code without a dedicated compiler
  feature.
- **Hygienic macros**, as long as the macro only _places_ its arguments and
  never _examines_ them. Hygiene comes for free (03).
- **Code transformation through non-standard interpretation.** Differentiation
  usually means rewriting syntax. Here it works by running the program on staged
  dual numbers (08). A lot of "inspect and rewrite code" work can be turned into
  "run the program on a different domain."
- **Any number of stages.** Code that generates code that generates code (07).
- **Generic programming from a schema** (10), but only when the schema is data.

### What it can't do, and why

Almost every limit comes from one design decision: **code is opaque**. That
decision is also what gives hygiene and well-scoped output.

1. **No inspecting code.** You can't optimize after generation, pattern-match on
   an argument, test whether two pieces of code are equal (09d), find free
   variables, or count code size. You can't write macros that look at their
   arguments, such as `swap!` on arbitrary places, symbolic derivatives, or
   constant folding of an argument. **Workaround:** keep static information next
   to the code (partially static values, 04 and 08). This works well, but every
   operation has to be written twice, once for each binding time.
2. **The shape of a binder is fixed by the bracket's syntax.** `` `(fn (x) …) ``
   always has exactly one parameter. You can't bind a computed number of
   variables, or a variable whose name is data. n-ary functions become curried
   ones (02 `slam`/`sapp`). Mutually recursive definitions, generated in a
   number known only at generation time, need a dispatcher encoding (09f).
3. **Brackets are lexically scoped.** A bracket can mention only variables that
   lexically enclose it. In 07 a helper outside the `(fn (x) …)` wrote `` `x ``,
   which silently became a reference to a _global_ `x`. Generators have to pass
   the code for each variable around explicitly. This is correct behavior, but
   easy to trip over.
4. **Duplicated computation.** Splicing a code value twice computes it twice
   (05). Let-insertion fixes it, but because a bracket builds one expression,
   the generator has to be written in continuation-passing style. **Adding
   `shift/reset` removes the CPS completely** (05b, 08b):
   - `sfib` becomes the naive version plus one `let!` call.
   - In 08b, the user's function `f` stays untouched. Without `shift/reset`, CPS
     spreads past the library into the user's code (compare `f` with `f-cps`).

   The CPS cost was therefore entirely due to missing control operators, not to
   staging itself. What it costs instead:
   - **Scope extrusion comes back.** `let!` hoists a binding up to the nearest
     `reset`. If that `reset` sits outside a `fn` whose parameter the expression
     uses, the generated code is ill-scoped (05b "reset outside fn"). It is only
     caught when the code runs, if at all. Opaque code guaranteed well-scoped
     output; `shift` breaks that guarantee. Placing the `reset` is now a
     correctness decision.
   - **The same mechanism is also an optimization.** If the expression _doesn't_
     use the parameter, hoisting it past the `fn` is loop-invariant code motion,
     for free (05b, last example).
   - **Dead bindings.** Let-insertion binds every operation eagerly. In 08b the
     derivative-only code still computes the unused value of `f` (`t_10`,
     `t_11`). Removing dead bindings needs either inspecting code, which isn't
     possible, or tracking usage in the generator.

5. **Untyped staging has sharp edges.** Using a later-stage variable too early
   (09a), running open code (09b) and confusing levels (` `~~c `` in 09h) are
   all caught only at run time, or show up as wrong behavior. MetaOCaml-style
   typing rules these out statically. Once you add mutable state, _scope
   extrusion_ (code escaping its binder through a reference) becomes possible,
   and preventing it in a typed system is still an open research problem.

   **The gradual level checker (11) gets most of the way there with little
   machinery.** It tracks each variable's binding level. Code types carry the
   set of enclosing-bracket variables the code is _known_ to mention. That set
   is a cheap stand-in for environment classifiers: `run` on code that mentions
   one is open code.
   - **What it catches:** all of 09a, 09b and 09h, the 07 bug (as "unbound
     variable x" in the helper), and arithmetic on a code value (a missing `~`).
   - **A real bug it found:** 05 and 05b generated calls to an undefined
     `expensive`. Nothing ever ran that code, so the run-time checks never
     noticed.
   - **No false positives** on any experiment.
   - **What it misses** comes from gradual typing: function parameters are
     unknown, so open code passed through a function isn't caught, and neither
     is code that is open on only one branch.
   - **It also misses scope extrusion via `shift` (05b).** The checker doesn't
     know where `let!` will move a binding. Catching that needs classifiers that
     are _ordered_ by scope (refined environment classifiers).

6. **Binding times are the programmer's job.** Nothing works out what is static.
   If you unroll over something that isn't really static, the generator loops
   forever. An offline partial evaluator would do this automatically, but would
   give up control and predictability.
7. **No reflection on the program itself.** "Deriving" needs the type or schema
   as a separate piece of data (10), because nothing in the language reads its
   own definitions.

### Summary

Plain MSP covers most of what people use metaprogramming _for_ in performance
work: specialization, compiling DSLs, removing abstraction overhead, and code
generation that follows the shape of known data. It's weak where the input to
the metaprogram is _syntax_ rather than _values_: syntax-inspecting macros,
optimizing already-built code, and reflection. You can often get around that by
turning the task into non-standard interpretation over values (partially static
data, dual numbers, schemas as data), at the cost of boilerplate. Avoiding
duplicated work used to cost CPS as well. Delimited control removes that cost,
but brings back the scoping hazards that opaque code otherwise rules out.

## Possible next steps

- Grow the level checker into a real type system. Infer function types instead
  of treating parameters as unknown, which would close the "through a function
  parameter" gap. Then add refined environment classifiers so the misplaced
  `reset` in 05b is rejected (Kameyama, Kiselyov and Shan's work on
  let-insertion).
- Add mutable refs and show scope extrusion.
- Add a single code-inspection primitive (e.g. `code-const?`) and see which
  limits it removes and which guarantees it breaks.
- Compile `run` to Python closures or bytecode, so speedups are real wall-clock
  numbers rather than step counts.
