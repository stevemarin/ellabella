# C bodies as Core, specialized

Research for step 133: whether ellabella should translate the bodies of C functions into Core, so its staging
specializes C the program didn't write. The prototype is [133/cbody.eb](../experiments/133/cbody.eb), run by
[133-c-bodies.msp](../experiments/133-c-bodies.msp).

## Recommendation

Don't build a C front end. A kernel that calls a header's `static inline` function already includes the header, and
`cc` specializes the body on the constants generation leaves in the call. The translation reaches the same speed and
adds a second meaning of C to keep right.

Build what the prototype was missing instead (133a), which helps programs written in eb too:

1. bit operators in Core (`and or xor not`, shifts, unsigned compare and divide);
2. sized integers as operands in kernels, not only for storage;
3. tables of constants in kernels, computed while generating, by calling the header's own function where it is `const`.

Return to this if a program needs a C function's body at stage 0 with no C compiler at hand, or needs to see inside
one: to prove something about it, or to fuse it with a loop.

## What the prototype does

`c-decls` reads a header's functions from clang's AST. `c-body` is a staged interpreter over that AST: a known value is
an integer, computed while generating; an unknown one is code. Calls are inlined. A loop whose test is known is
unrolled, and one whose test isn't becomes a `letrec` over the variables it assigns. After an `if` that isn't known,
what follows is one function that both branches call, so code doesn't double at each `if`. The result has no `set!`, so
it runs with `run` and as a kernel.

It is 288 lines. It translates `<linux/swab.h>`'s `__fswahw32` and `__fswahb32`, and a hash, a checksum, an exponent
loop, a table and a search written for the test (133/codes.h).

| subset     | taken                                                           | refused, by name                                              |
| ---------- | --------------------------------------------------------------- | ------------------------------------------------------------- |
| types      | integers of 1 to 64 bits, signed or not                         | floats, structs                                               |
| pointers   | a parameter read by index (a slice), a local table of constants | stores, pointer arithmetic, a pointer kept in a variable      |
| statements | `if`, `while`, `do`, `for`, `break`, `continue`, `return`       | `switch`, `goto`                                              |
| operators  | all of the integer ones; assignments and `++` as statements     | assignment inside an expression, a shift by an unknown amount |
| calls      | functions whose body the header has                             | everything else, `__builtin_*` and `asm` among them           |

The last row matters most for real headers. `<linux/swab.h>`'s `__fswab32` is `asm` on x86, and CPython's
`pycore_bitutils.h` uses `__builtin_popcount` and `__builtin_clzl`: the best-known bit functions are not C bodies at
all.

## Undefined behaviour

C's undefined behaviour is an error in the translation, never a value. Signed overflow, a shift by the type's width, a
division by zero and a read outside a slice stop the generation when the values are known, and trap in `run` and in the
kernel when they aren't. So a translated body refines the C: where the C is defined they agree, and where it isn't the
translation reports it. This was checked by comparison, not proved, and Cerberus was not used.

## Agreement

`run`, the kernel and the C as `cc` compiles it agree on every input tried: 1,000 random inputs for each of seven
integer functions, and 300 random buffers for each of three functions over bytes. CRC-32's check value comes out right.
The experiment tries a tenth of those, and all of them when given the argument `more`.

## Speed

Microseconds, the least of 25 runs, on a Core Ultra 9 285H at `-O2`: a bitwise CRC-32 of 1,000,000 bytes with its
polynomial known, and 1,000,000 calls of `power(x, 65537)`.

|                                           | gcc 15 | clang 21 |
| ----------------------------------------- | ------ | -------- |
| CRC: the C, its polynomial an argument    | 6,801  | 6,817    |
| CRC: the C, `cc` given the polynomial     | 6,793  | 4,511    |
| CRC: the kernel, specialized              | 4,614  | 6,453    |
| CRC: a table of 256 results of `crc_byte` | 1,432  | 1,439    |
| power: the C, `n` an argument             | 10,875 | 11,203   |
| power: the C, `cc` given `n`              | 17,322 | 10,683   |
| power: the kernel, specialized            | 10,690 | 10,688   |

The kernel is ahead of gcc on the CRC because it unrolled the eight-round loop, which gcc at `-O2` doesn't, and level
with clang's best on the power. The table, 256 results of the C function `crc_byte` computed ahead, is what beats them
all, and it needs no translation: only a kernel that can hold a table.
