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

| what                                                                | measured                                                                                       |
| ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| a memo table (a builder) older than the calls filling it, 300 × 300 | keyed by a list: 24.0 ms, 12 collections, 1,094,400 words copied; keyed by an integer: 10.6 ms |
| the same, 50, 100 and 200 square                                    | by a list 0.6, 2.6 and 11.3 ms; by an integer 0.2, 1.0 and 4.6 ms                              |
| the same, interpreted (experiments/125/grid.ella)                   | 300 × 300 by a list 0.2–1.0 s, by an integer 0.03–0.9 s, as the tiers compile it               |
| a list of 100,000 against a vector of 100,000                       | 300,000 words against 100,005                                                                  |
| `nth` to the end of a list of 500,000                               | 0.5 ms a walk                                                                                  |
| 10,000,000 `push!`es into one builder, then `freeze!`               | 53.9 ms (5.4 ns a push); `freeze!` copies all 10,000,005 words into the arena                  |
| a loop making 12 words of garbage a step, 1,000,000 steps           | 12,000,000 words allocated, 2,923 collections, 0 copied, a peak of 4,104 words                 |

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
