# Memory with arenas and staging (125)

§8 of [docs/roadmap-usable.md](../../docs/roadmap-usable.md) decided the memory model on 9 December 2026, before
patterns, pipelines, builders in the surface syntax and the AoC programs:

- one bump-allocated range;
- collection when a call returns or makes a tail call, keeping what the result (or the callee's arguments) reaches;
- no write barrier, because nothing is written after it is made;
- builders apart: their storage is malloc'd, and the live ones are roots.

This note measures what that model costs now, surveys what other languages do, and says what §8 takes from each.
[experiments/125-memory-measured.msp](../../experiments/125-memory-measured.msp) has the measurements, each in a hosted
unit (62's `hosted_load`, compiled C with a heap of its own and exact meters). The times are this machine's, the best
of three.

## What the model costs now

| what                                                                | 125                                                                                            | now (125c)                                                                              | changed by                                    |
| ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- | --------------------------------------------- |
| a memo table (a builder) older than the calls filling it, 300 × 300 | keyed by a list: 24.0 ms, 12 collections, 1,094,400 words copied; keyed by an integer: 10.6 ms | keyed by a list: 30.4 ms, 17 collections, 1,274,400 words copied; by an integer: 9.4 ms | 126: its keys are packed lists                |
| the same, 50, 100 and 200 square                                    | by a list 0.6, 2.6 and 11.3 ms; by an integer 0.2, 1.0 and 4.6 ms                              | by a list 0.7, 3.1 and 12.1 ms; by an integer 0.2, 1.0 and 4.1 ms                       | 126                                           |
| the same, interpreted (experiments/125/grid.ella)                   | 300 × 300 by a list 0.2–1.0 s, by an integer 0.03–0.9 s, as the tiers compile it               | by a list 0.28–1.3 s, by an integer 0.04–1.0 s                                          | as before: when the tiers compile it          |
| a list of 100,000 against a vector of 100,000                       | 300,000 words against 100,005                                                                  | 300,000 words against 5 (the vector's storage outside the arena)                        | 127                                           |
| `nth` to the end of a list of 500,000                               | 0.5 ms a walk                                                                                  | 0.66 ms a walk                                                                          | no step changed it: this machine's difference |
| 10,000,000 `push!`es into one builder, then `freeze!`               | 53.9 ms (5.4 ns a push); `freeze!` copies all 10,000,005 words into the arena                  | 43.8 ms (4.4 ns a push); `freeze!` copies nothing, 5 words in the arena                 | 127                                           |
| a loop making 12 words of garbage a step, 1,000,000 steps           | 12,000,000 words allocated, 2,923 collections, 0 copied, a peak of 4,104 words                 | the same                                                                                |                                               |

What this says:

- **Collection at tail calls works as 21c predicted.** A loop's garbage costs nothing to collect: no word is copied,
  and the peak stays at 4,104 words, the threshold (`EB_T`, 4,096) plus the loop's state.
- **The rescanned builder is no longer the 12 s that 98 found.** A table keyed by lists is 2.3× one keyed by integers,
  and both grow with the table, about linearly: the doubling rule bounds how often an older builder is rescanned (12
  collections for 90,000 entries). The rest is the keys themselves (a 3-word list each, hashed and compared) and their
  copy out of each region. Interpreted, the same table varies from 0.2 to 1 s with when the tiers compile it: the
  evaluator's own allocation, not the rescanning, is most of it.
- **A list costs three times a vector,** and `nth` walks it, 0.5 ms to reach the 500,000th element compiled. That
  is 126.
- **`push!` is cheap, `freeze!` copies everything.** Growing in place by `realloc` (glibc maps a large block anew, not
  copying) costs 5.4 ns a push. Then `freeze!` copies the storage into a vector in the arena, 10,000,005 words. The
  copy that 127 and 128 can remove is this one, not the growth.

What changed since (125c, from the experiment's current output and its golden's history): 126's packed lists made the
memo table keyed by lists 27% slower at 300 × 300, with 17 collections where it had 12 and 16% more words copied, so it
is now 3.2× the table keyed by integers where it was 2.3×; its keys are packed lists, and why they cost more here isn't
measured. 127 made the vector the builder's own block, so a vector of 100,000 is 5 words in the arena and `freeze!`
copies nothing. The `nth` walk is slower with no step that changed it. The bullets below the table are 125's reading;
these numbers leave it as it was but for the ratio and `freeze!`'s copy, gone.

## What others do

**Region inference** (Tofte and Talpin, 1994; the ML Kit). The compiler infers for each value a region whose lifetime
is a lexical scope (`letregion`), and frees the region at the end of the scope, with no collector. Its known weakness
is lifetimes longer than necessary: a value stored in an outer region lives as long as that region does, and a loop
that allocates into one leaks until the loop ends. The ML Kit added a collector inside regions for that (Hallenberg,
Elsman and Tofte, 2002). §8's regions are dynamic, one per call, and keep only what the result reaches when the call
ends. That gets the inferred lifetime without the inference, and a tail call ends the caller's lifetime early, where
inference couldn't. What staging could add is inference where it is cheap: generated code knows its loops' bounds and
what each iteration returns.

**Cyclone's regions** (Grossman, Morrisett, Jim, Hicks, Wang and Cheney, 2002). Regions are explicit and lexically
scoped, and a pointer's type names its region, so a pointer can't outlive the region it points into. `with_arena` (49)
is the dynamic counterpart: its builders can't be written from outside it, which is checked when the write happens. A
type that names the region is what 129 needs for foreign handles, and a dynamic check is the first step.

**Perceus** (Reinking, Xie, de Moura and Leijen, 2021; Koka). Precise reference counting, with reuse: when a value's
count is 1 at the point where a function deconstructs it, its memory is reused for the value being built. "Functional
but in place" code (a map over a list, a tree insertion) then updates in place, and it is pure. The cost is a count in
every object, increments and decrements on every copy of a pointer (most removed by the analysis), and no cycles (an
immutable heap has none). §8's arenas make freeing short-lived values free, which reference counting doesn't. The reuse
is what's worth taking, and staging can find it without counts: generated code knows where a value is used for the last
time.

**Lobster** (van Oortmerssen). Compile-time reference counting: an ownership analysis removes most count operations,
and the rest run. The point for ellabella is that the analysis is local to a function and its callees' signatures, as
the tiers' compilation already is.

**Vale's generational references.** Each allocation carries a generation number, and each reference carries the
generation it expects. A dereference checks they match, and freeing increments the generation, so a reference to freed
memory fails its check instead of reading garbage. This fits foreign resources (129): a handle carries its scope's
generation, and a use after the scope ends fails the check with a message, as a write to another arena's builder does.

**Ownership** (Rust, Mojo). One owner per value, borrows checked statically, and the value freed when its owner goes
(Mojo frees it after its last use). It gives exact lifetimes, and asks the programmer to state them. ellabella's values
are immutable and copied out at returns, so ownership is needed only for what is written: builders (owned by their
arena, checked at each write) and foreign resources (129).

**What staging adds.** Generated code knows sizes and lifetimes that a general-purpose runtime has to discover:

- the length of a vector built by a loop whose bound is known, so it can be allocated once, at its size, instead of
  grown in a builder and copied by `freeze!`;
- where a staged loop ends, so a region can close there (`with_arena:` placed by the generator, 123d's `@region`);
- the last use of a value it consumes, so its memory can be reused for what it builds, as Perceus reuses a cell whose
  count is 1.

## What §8 takes from this

- **The model stands.** Collection at returns and tail calls, with tenuring and the doubling rule, costs nothing on
  loops and keeps peaks small. No region inference and no reference counting.
- **Lists get packed** (126): a list built in one go is one run of elements, a third of the memory, and `nth` and
  `length` jump.
- **The growable newest object** (127, 128): one builder at the top of its region grows in place, and `freeze!` makes
  it a vector without copying. The measurement above is the baseline: 10,000,005 words copied by one `freeze!`.
- **Foreign resources** (129) are scoped like builders, a handle checked against its scope at each use as Vale checks a
  generation.
- **Staging allocates exactly** (125a): a vector whose length is known while generating is allocated once, at its size,
  not grown and copied.
- **Reuse where generated code holds the last reference** (125b, to explore): a cell consumed and rebuilt in generated
  code reused in place, Perceus's reuse found from the code instead of a count.
- **The memory hints** (123d) follow: a builder's capacity, `@region` for a loop.

## Growables (127)

127 made the growable newest object free at `freeze!` without moving it to the top of its region. A vector builder's
storage was already outside the arena, `malloc`'d and grown by `realloc` (glibc moves a large block by remapping its
pages, not by copying them), so `push!` was already a store and, now and then, a remap. Only `freeze!` copied. Now a
builder's block has a word in front, and `freeze!` of one past 8192 elements writes the vector's header there and
returns the block. The vector is a large object outside the arena that never moves. It belongs to the region it was
frozen in: a collection of that region frees it if nothing reaches it and otherwise hands it to the region below,
without copying it. Its elements are older than it, so no other collection can move them.
[experiments/127-growables.msp](../../experiments/127-growables.msp) also checks that 20,000 pairs held by a large
vector come through 154 collections intact:

| what                                                  | before 127         | 127                      |
| ----------------------------------------------------- | ------------------ | ------------------------ |
| 10,000,000 pushes, then `freeze!`: words in the arena | 10,000,005 (above) | 5, none copied           |
| `freeze!` of 10,000,000 elements                      | a copy, 15 ms      | a `realloc` down, ~15 µs |

How often does a program have more than one growable at once? `EB_GROWABLES=1` counts the vector builders that grow
past 8192 elements, and the most alive at once. Over the 143 experiments, 8 have one. Only 57 has two at once (its
state vector and a test's). None of the AoC programs has one. So one growable at a time is the rule, and with the
storage outside the arena, several at once cost nothing extra: 127 needs neither a second bump pointer nor interleaved
chunks.

## Variable-sized objects through the address space (128)

The idea was to give each growable object a reserved range of addresses of its own. Reserving is free and pages are
committed when touched, so the object would grow in place, never move, and look like one fixed-size object to the rest
of the program. `freeze!` would give the unused pages back with `madvise`. [growth.c](growth.c) measures the four ways
to grow a vector of n words one push at a time, then freeze it. Each time is the best of several runs, `cc -O2`, glibc
2.44, Linux 6.18 (WSL2), x86-64:

| way       | how it grows                                     | ns a push: 1,000 | 100,000 | 10,000,000 | freeze: 10,000,000   |
| --------- | ------------------------------------------------ | ---------------- | ------- | ---------- | -------------------- |
| `copy`    | doubling with `malloc` and `memcpy`              | 0.37             | 4.42    | 11.10      | a copy, 32 ms        |
| `realloc` | doubling with `realloc` (runtime/eb.c's way)     | 0.26             | 0.15    | 3.09       | `realloc` down 15 µs |
| `mremap`  | doubling an `mmap`'d block with `mremap`         | 5.56             | 2.17    | 2.92       | `mremap` down 29 µs  |
| `reserve` | a 16 GiB range reserved once, committed by touch | 8.19             | 2.39    | 3.58       | `madvise` 12 µs      |

What it shows:

- **Past about 100,000 words, page faults set the cost, not the way.** `realloc`, `mremap` and a reserved range all
  fault each new page in once: about 3 ns a push at 10,000,000. glibc's `realloc` of a block past its mmap threshold is
  already an `mremap`, so the kernel moves page tables, not bytes.
- **Small objects pay for a mapping.** A range or an `mmap` costs a system call and a fault: 8 ns a push at 1,000
  elements against `realloc`'s 0.26. A mapping per object would need a pool of ranges for the small ones, and `malloc`
  already is one.
- **The address space is plentiful, but not endless.** A process can reserve 8,190 ranges of 16 GiB (128 TiB). A
  program with more growables than that would need smaller ranges, and a range too small has to move after all.
- **`freeze!` costs the same either way:** 12–29 µs to give back the unused capacity, against 32 ms for a copy.

What happens at the collections, at the images and on other systems:

- **Collections (21b):** since 127 a frozen large vector is never copied, whatever its storage. A reserved range would
  change nothing there.
- **Images (32)** write a vector by value either way.
- **Windows and macOS** both have reserve-then-commit (`VirtualAlloc` with `MEM_RESERVE`, then `MEM_COMMIT`; `mmap`
  with `MAP_NORESERVE` is Linux's), but neither has `mremap`. Their `realloc` copies large blocks, so on them 127's
  builders would copy as they grow (at doubling, about a byte moved for each byte pushed). That is the one case for a
  reserved range.

**Recommendation.** Keep `realloc`'d builder storage and 127's adoption at `freeze!`, which together grow in place and
freeze without a copy at every size measured. Don't reserve a range per object. If the runtime is ported to an
allocator whose `realloc` copies (Windows, macOS), switch builders past `EB_LARGE` to a reserved range there, the
`reserve` row above, behind the same `eb_vslots`. For strings (100), use the same plan when a long string built by
appending matters: adopt a string builder's bytes at `freeze!`, as 127 does a vector's slots, rather than give it a
range of its own.
