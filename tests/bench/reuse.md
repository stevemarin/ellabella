# Reuse where generated code holds the last reference (125b)

Perceus (Koka) counts references and reuses a cell whose count is 1 where a function takes it apart: a `map` over a
list it alone holds builds its result in the cells it walks, so an immutable update runs in place. Generated code could
know the same without counting, where a list is made and consumed inside the code that was generated. This measures how
often that happens in what the experiments generate, what it would save, and what ellabella2's arenas allow.

## How

`python3 tests/bench/reuse.py [-v]` scans the generated code the experiments print (each `` `(...) `` in
tests/golden/\*.out, the `--compile` twins left out) as text. For each function a block defines it asks:

- **taken apart**: is a parameter used only by `car`, `cdr`, `null?`, `pair?`, `nth`, or passed on as its own `cdr`?
  Then the function walks it, and each cell is dead once walked.
- **rebuilding**: does that function also allocate (`cons`, `list`)? Then there is a cell to reuse into.
- **owned**: where does the walked list come from, at the calls that start the walk? Made here (a constructor, a
  function of the block that allocates, or a variable let-bound to one), an input (a parameter of an enclosing
  function: the caller's list, which others may hold), or a call of something else.

A cell is reusable where all three hold. `tests/bench/reuse-qsort.msp` then counts, by site, the cells the one program
that qualifies makes, and what its arena spends.

## What it found

Of the 154 goldens, 89 functions in printed code; 24 take a parameter apart, 10 of them allocating. The lists they walk
come from inputs (10: 18's and 43's query loops over their tables, 17's stream, 87's and 88's `for` loops), from other
calls (10: 16's and 10's walks of a caller's list, 18's index lookups) and from the block itself (4). The 4 are two
functions printed twice (19 and 50): 19's self-interpreter's `qsort`, whose recursive calls walk `filter`'s fresh
lists, and its `append`, which walks `qsort`'s result. Generated code mostly consumes what it is given and accumulates
what it returns: a query or a loop doesn't own the rows it walks, and an accumulator's cells are the result.

On 1000 numbers that qsort makes 18,920 cells: `qsort`'s `cons` 1000, the first `filter`'s 6014, the second's 5892,
`append`'s 6014. With each list used once as the test, `append`'s and `qsort`'s cells but the first call's are
reusable: 7,013 of 18,920 (37%). Knowing last uses too (the second `filter` is the last walk of `(cdr xs)`), 12,905
(68%). In a hosted unit the sort allocates 64,760 words, collects 12 times, copies 5,174 words and peaks at 30,177.

## What the arenas allow

A reused cell is written, and the collector's rule is that a region holds no pointer to a younger one: it is the rule
that refuses a builder written from another arena. `append`'s walked cells were made by an inner `qsort` and copied
into the caller's region at its return; reusing one from `append`'s frame writes into it `append`'s own result for the
rest of the list, which is younger. `qsort`'s `cons` is the same: its `cdr` is a call's result. So under the memory
model, reuse is sound only for a cell in the region being allocated in, or with contents no younger than the cell
(immediates, or values from older regions). In this qsort that holds for none of the 12,905. And the arena already
frees the walked cells cheaply: a collection copies only what survives (5,174 words of 64,760 allocated), where
reference counting would free each cell one at a time.

## The recommendation

Don't build Perceus-style reuse. It would apply to one program of the 154, and there the arenas forbid it.

- Where generated code makes a list only to consume it, the better tool is not making it: fusion (17's streams compile
  a pipeline to one loop with no list), and 125a's `s-to-vector`, which sizes the one result it does build.
- If a measurement later shows allocation in a loop dominating, reuse within a region is what the model allows: a cell
  made and taken apart within one frame, before its region is collected, rewritten with values no younger than it. That
  needs a last-use analysis over Core (like 124b's binding times), not a scan of text.
- A program that wants an update in place has builders already (`transient`, `push!`, `freeze!`): the ownership is
  written, not inferred.
