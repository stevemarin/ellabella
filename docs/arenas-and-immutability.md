<!-- markdownlint-disable-file MD034 -->

# Getting more from arenas, immutability and the stage split

Research note, 9 December 2026. It follows the memory model decided in
[roadmap §8](roadmap-usable.md#8-memory-model-decided-9-december-2026): stage 0
is immutable and lives in a stack of arenas that copy their result out, and
kernels are mutable but nothing leaves them. This note asks three questions:

1. How can we get more out of that design?
2. What small choices would simplify it or make it much stronger?
3. What does it decide in advance about types, concurrency and the rest?

Short answers:

1. **Collect at returns.** It should move from "later, optionally" into the
   plan. Experiment 21b shows it cuts peak memory 7–12× wherever results are
   small, for 0–4% extra copying. That holds only with one small rule, without
   which copying becomes quadratic. Collecting at tail calls closes most of the
   remaining gap.
2. **Two more uses of the copy.** The same copy-out that frees an arena also
   gives saved images and caching of generated code. Both need stage 0 to be
   deterministic, which costs four small choices, made below.
3. **No lifetimes and no locks at stage 0.** Neither appears anywhere in the
   language. Most of the value restriction goes away, though not all of it.

## 1. What we measured

The probes hook the prototype's allocations (`Pair`, `Closure`, `Code`, `VB`) in
experiments 02, 17, 18 and 19, run unchanged. The sharing questions were
answered by throwaway scripts; collecting at returns is experiment 21b.

### Sharing and repetition

| question                                                    | result                                                                                            | consequence                                                                   |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| How much of the generated code's AST is shared?             | 95–100% of internal nodes are distinct: hygiene renames binders, so equal-looking subtrees differ | Hash-consing generated code saves nothing                                     |
| How often does a generator build the same code value twice? | 82–85% of code values are distinct                                                                | Memoising inside one generation saves little                                  |
| How much do unstaged runs repeat?                           | 02: 5,963 pairs built, 76 distinct; 18: 18% distinct; 19's `sort`: 35% distinct                   | Staging already removes this waste; generators repeat far less (86% distinct) |

### Peak memory when collecting at returns

Experiment [21b](../experiments/21b-collect-at-returns.msp) simulates the policy
with two new primitives:

- **`(live-peak thunk)`** measures the ideal: the most objects alive at once,
  each freed the moment nothing refers to it.
- **`(regions thunk T doubling)`** runs the policy:
  - Every closure call opens a region.
  - On return, a region of more than T objects keeps only what the result
    reaches inside it, and hands that to the caller. This is the Cheney copy
    that stops at older objects.
  - Smaller regions pass up unchanged.

Objects are pairs, closures and code values, as in 21. Each count below is the
number of objects held at the busiest moment of one call of the unstaged
program. "Never collect" is one arena for the whole call.

| one call                       | allocated | never collect |  T=256 | T=256, doubling |  ideal | copied (doubling) |
| ------------------------------ | --------: | ------------: | -----: | --------------: | -----: | ----------------: |
| 02 interpreter, `main 15`      |     7,943 |         7,943 |    673 |         **673** |     38 |                0% |
| 17 `tri-sum` with lists, n=200 |    60,101 |        60,101 | 28,557 |      **40,057** | 20,301 |               66% |
| 18 query, interpreted          |    71,889 |        71,889 | 18,742 |      **18,742** |     79 |                1% |
| 19 `sort 40`, interpreted      |    17,233 |        17,233 |  2,273 |       **2,273** |    440 |                4% |
| 19 `calc 40`, interpreted      |    17,113 |        17,113 |  2,298 |       **2,298** |    429 |                1% |

**Findings:**

- **Peaks drop 7–12× wherever results are small**, for almost no copying: 02, 18
  and 19 copy 0–4% of what they allocate.
- **A naive policy is quadratic.** A recursive list builder returns a list that
  grows by one element per level, and every return copies all of it again. With
  T=256 alone, 17's `tri-sum` copies **4,456%** of what it allocates. The fix is
  the rule a Cheney collector uses for heap growth:

  > Collect a region only if it is at least twice the size of what its callees
  > have already copied into it.

  It cuts the copying to 66% and keeps the peak below never collecting. It is
  three lines of code and bounds total copying by a constant times the
  allocation. Where results are small it changes nothing.

- **The threshold matters.** With T=0 the doubling rule copies 75–145%, and the
  peaks return almost to never collecting: copying every small call's result
  over and over makes the rule defer the large regions. A few hundred objects (a
  few KiB of arena) is enough.
- **Nothing escaped.** After each call, 21b searches everything the result and
  the globals reach for an object a collection dropped. It found none.
  - This checks the rule that newer objects point only to older ones, on the
    real programs.
  - It finds escapes only through the result and the globals. A mutable
    accumulator that is still live would not show up.
- **One gap is left: 18.** Its peak is 18,742 against an ideal of 79. The rest
  is garbage of calls that have not returned yet: a loop over 200 orders that
  calls deeper on each step. Returns alone cannot free it. Fixing it needs
  collection at tail calls, with the call's arguments as the roots, which is the
  other half of the roadmap's "returns and tail calls".

An earlier probe ran the same policy over whole files, with an arena per
top-level form underneath. It found the same pattern:

| file | arena per form peak | collecting at returns (doubling) |  ideal |
| ---- | ------------------: | -------------------------------: | -----: |
| 19   |             204,122 |                           23,586 | 24,854 |
| 17   |              55,121 |                           55,120 | 51,602 |

17's streams are genuinely live data, which is the shape of program the
roadmap's `loop-carry` handles.

**Recommendation:** move collection at returns and tail calls into the plan,
with the doubling rule. The roadmap's "Considered and dropped" section rejected
"collecting at every return with thresholds, a tenure watermark, a remembered
set and full collections". What these measurements support is far smaller:

- a threshold;
- one survivor counter per frame;
- no barrier, because stage 0 is immutable.

## 2. Getting more from the design

These ideas share one pattern. Stage 0 is immutable and allocates in address
order, so a value copied out of an arena is self-contained: one contiguous block
whose outgoing pointers all lead to older memory. Each idea finds another use
for that block.

### L1. Collect at returns and tail calls

Measured in §1. The test "is this pointer in the region?" is the same
`p >= mark` comparison the arena already uses. About 60 more lines of C in the
runtime.

### L2. Copy-out is serialization: images

If the copy uses offsets relative to the start of the block, or relocates it on
load, the block can be written to a file and mapped back in with `mmap`. GHC's
compact regions do this for Haskell values [Yang15]. Here it would serve three
purposes:

- **Fast start for the self-hosted compiler.** The compiler's stage-0 state
  after loading the prelude and the standard library is a single image.
- **The format of the generation cache** (L3).
- **Sending values between processes** without designing a separate
  serialization format.

Two things need care:

- **Symbols** must be written as indices into a symbol table stored in the
  image.
- **Large objects and resources** must be refused: a file handle cannot be put
  in an image.

GHC's measurements give one warning. Preserving sharing made their copy about
10× slower than copying without it [Yang15]. Our Cheney copy preserves sharing
anyway, but S1 below means it does not have to.

### L3. Content-addressed caching of generation

Stage −1 is deterministic and stage-0 values are immutable. So the result of
applying a generator to its arguments is a pure function of their content
hashes. This is how Unison caches compiled definitions [Unison], and it is the
model behind Nix.

E1 and E2 above show that hashing individual nodes of generated code buys
nothing. What pays is caching at the level of a call: a top-level form, a
module, a `(compile …)`. Cache entries are images (L2), so a hit costs one
`mmap`.

The prototype had a weak point here: `ast_key` used Python's `id()` for
`Const` and `Slot`, so its keys depended on memory addresses. Experiment 22a
replaced it with `content_key`; the native version needs content hashes in any
case.

### L4. Arenas as free rollback

Freeing an arena without copying anything out is an undo. A generator that
searches can run each candidate inside `with-arena` and keep only a description
of the winner. Examples are autotuning a kernel's tile size or trying several
join orders in 18.

Multi-shot continuations get cheaper for the same reason. The heap is never
mutated, so resuming a continuation twice only needs the stack segment copied;
the heap below the mark is shared. The prototype's `shift`/`reset` (05b, 08b)
re-run code instead.

The one rule is S4: a continuation captured inside an arena must not outlive it.

### L5. Older arenas are read-only

While an inner arena is open, nothing older than its mark can change. A debug
build can therefore `mprotect` the pages below the mark, rounded down to a page
boundary, as read-only. That turns any bug in the native runtime or in
`import-c` glue that writes there into an immediate fault. It costs one system
call per boundary, so it belongs in debug builds only.

### L6. Parallel generation for free

MPL/MaPLe gives each task of a fork-join program its own heap within a
hierarchy, and collects each heap independently. That is sound as long as the
program is _disentangled_: no task sees objects allocated by a task running
concurrently with it [WYFA20]. Only mutation can cause entanglement, and stage 0
has none. So fork-join at stage 0 is disentangled by construction:

- Each worker gets its own reserved address range. Reserving is cheap, and a
  handful of ranges is far from the `max_map_count` limit.
- A join copies the child's result into the parent's arena (MPL splices the
  memory chunks instead).
- Older data is shared without synchronization, because the parent is suspended
  while its children run.

The natural units are independent top-level forms and code generation per
function. The self-hosted compiler could compile a module's forms in parallel
without a lock anywhere.

### L7. Handing data to kernels without copying

Stage-0 vectors of bytes, `i64` or `f64` stored unboxed in C layout are already
the `(ptr, len)` slices kernels take. A kernel can write into a fresh vector in
the current arena, which stage 0 then freezes (S2) and reads as an ordinary
immutable value. Neither direction copies or marshals anything.

## 3. Small choices with large effects

| #   | choice                                                                                                                                                                                                 | why                                                                                                                                                                                                                                                                                                                       | cost                                                                     |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| S1  | **`eq?` works only on atoms** (symbols, integers, bytes, booleans, `()`). Every other comparison is structural `equal?`, sped up by a cached content hash.                                             | Identity is the only thing a copy has to preserve. Without it, the copy-out, images (L2), the cache (L3) and the join (L6) may duplicate small objects instead of keeping forwarding pointers, and no result can depend on memory addresses. The roadmap already found that nearly every `eq?` compares symbols or bytes. | One rule. Hashes are computed lazily, stored in a header word on demand. |
| S2  | **Transients, as in Clojure**: a builder (vector, map, bytes) is mutable until `freeze`, which takes O(1) time [CljT]. Writing is allowed only while the builder is in the current arena, `p >= mark`. | Gives stage 0 fast construction without breaking the rule that newer objects point only to older ones. Writing into an older arena is the one move that would break it, and it is refused by the comparison the arena already uses. Pony's `iso` and `recover` make the same guarantee statically [Pony].                 | One check on each transient write; no barrier anywhere else.             |
| S3  | **No lazy values or memoising thunks at stage 0.** Streams stay explicit closures, as in 17.                                                                                                           | Updating a thunk writes a newer value into an older object, which breaks the same rule. If `delay` is ever wanted, it becomes a transient (S2).                                                                                                                                                                           | None today: no experiment uses laziness.                                 |
| S4  | **A continuation cannot leave the `with-arena` it was captured in**: `reset` happens inside the arena.                                                                                                 | Keeps L4 sound and keeps copy-out from having to copy stack segments. Every use of `genlet` and `shift` already stays inside one form.                                                                                                                                                                                    | A dynamic check when a continuation is resumed.                          |
| S5  | **Generated names are numbered records, not interned symbols.** Symbols come from source and stage −1, and live in a table that is never freed.                                                        | Hygiene creates names in great numbers. Interning them would grow a table that is never freed, Erlang's well-known atom-table problem [ErlAtom]. It also gives images (L2) a small symbol table.                                                                                                                          | Already almost true: `Gen` variables are objects.                        |
| S6  | **Nothing at stage −1 or 0 can observe an address.** Hashing is by content, and persistent maps iterate in hash order.                                                                                 | Makes L2, L3 and L6 sound and builds reproducible. **It also settles a question the roadmap left open, the iteration order of maps.**                                                                                                                                                                                     | Follows from S1, plus a content hash in place of `id()` in `ast_key`.    |

S1, S5 and S6 form one decision: **stage 0 is purely a function of content.** S2
and S3 form another: **the only way to write to stage-0 memory is a transient in
the current arena.** Together they are all the runtime has to enforce.
Everything in §2 follows from them.

## 4. What this decides in advance

### Types

- **No lifetimes anywhere.** `with-arena` is dynamically scoped, and copying
  makes it invisible, so regions never appear in types (unlike Cyclone or Rust).
  Kernel references are second-class, so stage 1 has no lifetimes either. This
  is the "mutable value semantics" approach of Hylo [Hylo]. A whole language
  without lifetime annotations is a strong selling point against Rust (§4 of the
  roadmap).
- **Most of the value restriction goes away.** ML restricts which `let`s are
  generalized only because of mutable references [Wri95]. Stage 0 has none (S2's
  transients cannot be polymorphic containers before `freeze`).
- **Some of it stays.** First-class control is the other known way to make
  let-polymorphism unsound [HL93], and `genlet` uses delimited control. Kiselyov
  studies exactly this case, code generation with polymorphic `let` and
  let-insertion [Kis17]. So generalization stays restricted where `shift` can
  reach, and is free everywhere else. Garrigue's relaxed restriction [Gar04] is
  the likely fit.
- **Scope extrusion has one source left.** In typed MSP, extrusion happens when
  a stage-0 reference holds open code; MetaOCaml checks for it at run time. With
  no references, the only remaining path is control effects, which the C4C check
  already catches at run time. A static treatment would need only refined
  environment classifiers, which track exactly let-insertion [KKS16]. That is a
  much smaller type system than one that must also handle references.
- **Uniqueness is needed in one place only**: transients. It is a dynamic rule
  (S2), not a type discipline, until a program needs more.

### Concurrency

- **No locks at stage 0.**
  - Fork-join comes from L6.
  - Message passing is copy-out, which is Erlang's model: copy on send, one heap
    per process [ErlGC].
  - An actor would be an arena plus a mailbox. Sending a value that is the whole
    result of an arena can move the block instead of copying it.
- **Kernel concurrency is disjointness, proved at stage 0.**
  - The only way two kernels can race is by writing the same slice.
  - The generator can split a slice into disjoint parts and attach the proof
    (roadmap idea F), the staged equivalent of Rust's `split_at_mut`.
  - The emitted C can then use threads or OpenMP with no run-time checks.
- **The two tiers never share mutable memory.** Stage 0 cannot write, and
  kernels cannot keep references. So no memory model is needed between the
  tiers: a call into a kernel behaves like a function call on values.

### Other areas

- **Incremental builds and an editor server** come from L3: a changed form
  misses the cache and everything else hits.
- **A REPL with undo.** Past states are immutable arenas, so keeping them costs
  only address space.
- **Security.**
  - A generator can reach only its free variables (idea D) and cannot leave
    shared mutable state behind, so sandboxing a generator is just calling a
    function.
  - L5 catches stray writes in debug builds.
- **The foreign interface is the only source of mutation.** `import-c` calls at
  stage 0 must return fresh values or resources. That rule should be written
  into experiment 29.

## 5. Proposed changes to the roadmap

Applied to the roadmap on 9 December 2026: §7 decisions 10–12, §8 and the
experiment table in §6. A later review went further than S4: the roadmap
drops first-class continuations altogether (its §7.12), so L4's multi-shot
continuations are gone, and collection at tail calls (experiment 21c) replaces
`loop-carry`.

1. **§8, "Later, optionally" becomes part of the plan:** collection at returns
   and tail calls, using a threshold and the doubling rule. Add the table from
   §1 as the evidence. In "Considered and dropped", say that it is the _general_
   collector that is dropped, not collecting at returns.
2. **§8, Values: add S1 (`eq?` only on atoms) and S6 (content hashes; maps
   iterate in hash order).** This closes the open question about map iteration
   order.
3. **§8: add S2, transients with the arena-local write check, and S3, no lazy
   values.** Together these form the stage-0 write rule.
4. **§8: add S4, continuations stay inside their arena.**
5. **New experiments:**
   - **21b (done):** `regions` and `live-peak` in msp regenerate the table in
     §1.
   - **32:** images (L2) and the generation cache (L3) in the prototype, with
     `pickle` standing in for `mmap`.
   - **33:** compile the forms of 19 in parallel (L6), to see how many are
     independent.
6. **§7, decisions:** record "stage 0 is purely a function of content" and "the
   only stage-0 write is a transient in the current arena".

## References

- [CljT] Clojure, _Transient data structures_.
  https://clojure.org/reference/transients
- [ErlAtom] Erlang efficiency guide, atoms are never garbage-collected (system
  limits).
- [ErlGC] Erlang runtime documentation, _Erlang garbage collector_.
  https://www.erlang.org/doc/apps/erts/garbagecollection
- [Gar04] J. Garrigue, _Relaxing the value restriction_, FLOPS 2004.
- [HL93] R. Harper and M. Lillibridge, _Polymorphic type assignment and CPS
  conversion_, LISP and Symbolic Computation 6, 1993 (on the unsoundness of
  `callcc` with let-polymorphism).
- [Hylo] D. Racordon et al., _Implementation strategies for mutable value
  semantics_, JOT 2022. https://www.hylo-lang.org
- [Kis17] O. Kiselyov, _Generating code with polymorphic let: a ballad of value
  restriction, copying and sharing_, ML Family / OCaml workshop 2015,
  EPTCS 2017. https://arxiv.org/abs/1702.02280
- [KKS16] O. Kiselyov, Y. Kameyama, Y. Sudo, _Refined environment classifiers:
  type- and scope-safe code generation with mutable cells_, APLAS 2016.
- [Pony] Pony tutorial, _Reference capabilities_ and _Recovering capabilities_.
  https://tutorial.ponylang.io/reference-capabilities/
- [Unison] Unison, _The big idea_.
  https://www.unison-lang.org/docs/the-big-idea/
- [WYFA20] S. Westrick, R. Yadav, M. Fluet, U. Acar, _Disentanglement in
  nested-parallel programs_, POPL 2020. https://doi.org/10.1145/3371115
- [Wri95] A. Wright, _Simple imperative polymorphism_, LISP and Symbolic
  Computation 8, 1995.
- [Yang15] E. Z. Yang, G. Campagna, Ö. S. Ağacan, A. El-Hassany, A. Kulkarni, R.
  R. Newton, _Efficient communication and collection with compact normal forms_,
  ICFP 2015.
