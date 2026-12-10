# Core

Core is what `build` makes from a bracket, and what every consumer of code
reads: `run` (the interpreter, and PyGen under `--compile`), `offshore` (C
kernels), `code-report`, content hashes and, later, images. A self-hosted msp
must produce exactly this language. Experiment 22c wrote it down.

`check_core` in `src/ellabella2/core.py` checks this grammar. `run` and
`offshore` call it on every program they are given. With `MSP_CHECK_CORE=1`,
which `tests/golden.py` sets, the result of every bracket is checked too.

## Grammar

```text
e ::= x                         generated variable (made by a binder below)
    | g                         global or primitive name, resolved when run
    | literal                   integer (a byte is one), float, boolean, string, nil
    | (% v)                     a value persisted from generation time
    | (quote d)                 a datum
    | (fn (x ...) e)            the x distinct
    | (let x e e)
    | (letrec x e e)            one recursive binding
    | (letrec ((x e) ...) e)    a group (genletrec's shape)
    | (if e e) | (if e e e)
    | (cond (e e) ... [(else e)])
    | (and e ...) | (or e ...)
    | (do e e ...)
    | (run e)                   multi-stage: run at the next stage
    | (code e')                 multi-stage: e' is Core one level up
    | (e e ...)                 application
    | (set! x e)                kernels only
    | (while e e e ...)         kernels only

e' ::= the same forms, plus (esc e) where e is one level down;
       an esc at level 1 is not Core

top ::= (def x e) | (def~ x e) | (do top ...) | e
        what a top-level splice call or ~ may return (24)
```

- **Definitions** (`top`) appear only at the top of code that a top-level splice
  call or `~` returns, and define module-level (source) names. The loader turns
  them into top-level forms; `run` and `offshore` refuse them.
- **Binders** (`x` in `fn`, `let`, `letrec`, `set!`) are always generated
  variables, never source names. Hygiene is a property of the grammar: no Core
  program can capture a name.
- **Keywords** (`fn`, `let`, `def`, `case`, `unchecked`, `else`, and the rest)
  are never variables, and `def`, `case`, `unchecked` and `else` outside `cond`
  are not forms. The sugar (`let` with patterns, `case`, `def`) does not reach
  Core; nor does `unchecked`, which only tells the level checker to look away.
- **Persisted values**: a number or boolean used inside a bracket becomes a
  literal. Anything else (a list, a closure) is embedded by reference as
  `(% v)`. `offshore` accepts `(% v)` only for strings.
- **Inside `build`**, before let-insertion has placed its bindings, a code value
  may also hold slots (one per conditional branch, `Slot` in
  `src/ellabella2/placement.py`). They are not Core. `closed_ast` removes them
  before any consumer sees the code, and the checker looks through them.

## The two consumers

| form                                    | `run` (stage 0, immutable)  | `offshore` (kernel, mutable)                             |
| --------------------------------------- | --------------------------- | -------------------------------------------------------- |
| `set! x e`                              | refused, naming the bracket | `x` bound by a `let` or parameter of the same C function |
| `while`                                 | refused, naming the bracket | the value is `#f`; used for its effect                   |
| `fn` value                              | yes                         | only as a `letrec` function called directly              |
| `(% v)`                                 | yes                         | strings only                                             |
| `quote`                                 | yes                         | no                                                       |
| `run`/`code`                            | yes                         | no                                                       |
| `make-record 'r`, `record-get v 'r i`   | yes                         | a C struct, if `r` is in the kernel's signature (27)     |
| `vector-ref`, `vector-length`           | yes                         | on a slice; each access bounds-checked (27)              |
| `unchecked-ref` (standard library only) | yes, checked                | no check; its variables may not be assigned (28)         |
| a module-level function                 | yes                         | in a kernel, a static C function of its own (27)         |

A code value never records which consumer it is for: the same generator can make
a kernel for `offshore` and a function for `run`, and only the consumer decides
whether its forms are legal (roadmap decision 13).

At stage 0, `set!` and `while` do not exist. The level checker rejects them
before a file runs, and the interpreter refuses them if `unchecked` hides them.
