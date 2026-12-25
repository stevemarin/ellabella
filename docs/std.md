# std.ella

The standard library for programs, in the surface syntax (74). Import what you use:

```python
import "lib/std.ella" filter split join
```

`import "lib/std.ella"` with no names imports all of them. An example's `# =>` says what its line is: the tests check
that it is (`./eb doc --test lib/std.ella`).

## Lists

xs is a list, ok? a function to a truth value.

### `filter`

```python
def filter[t](ok?: (t) -> bool, xs: list[t]) -> list[t]
```

The x of xs for which ok?(x), in order.

```python
filter(fn(x): x > 1, [1, 2, 3])  # => [2, 3]
```

### `reject`

```python
def reject[t](ok?: (t) -> bool, xs: list[t]) -> list[t]
```

The x of xs for which ok?(x) doesn't hold, in order: filter's others.

```python
reject(fn(x): x > 1, [1, 2, 3])  # => [1]
```

### `reverse`

```python
def reverse[t](xs: list[t]) -> list[t]
```

xs, last first.

```python
reverse([1, 2, 3])  # => [3, 2, 1]
```

### `any?`

```python
def any?[t](ok?: (t) -> bool, xs: list[t]) -> bool
```

Does ok?(x) hold for some x of xs?

```python
any?(fn(x): x > 2, [1, 2, 3])  # => true
any?(fn(x): x > 2, [])         # => false
```

### `all?`

```python
def all?[t](ok?: (t) -> bool, xs: list[t]) -> bool
```

Does ok?(x) hold for every x of xs? True for nil.

```python
all?(fn(x): x > 0, [1, 2, 3])  # => true
all?(fn(x): x > 1, [1, 2, 3])  # => false
```

### `find`

```python
def find[t](ok?: (t) -> bool, xs: list[t]) -> option[t]
```

`some(x)`, the first x of xs for which ok?(x), or `none()`.

```python
find(fn(x): x > 1, [1, 2, 3])  # => some(2)
find(fn(x): x > 5, [1, 2, 3])  # => none()
```

### `count`

```python
def count[t](ok?: (t) -> bool, xs: list[t]) -> int
```

How many x of xs have ok?(x).

```python
count(fn(x): x > 1, [1, 2, 3])  # => 2
```

### `counts`

```python
def counts[t: key](xs: list[t]) -> map[t, int]
```

A map from each x of xs to how many times it occurs, its keys in the order they first occur.

```python
counts(["a", "b", "a"]) == map_from(["a" . 2, "b" . 1])  # => true
```

### `take`

```python
def take[t](xs: list[t], n: int) -> list[t]
```

The first n of xs: all of them if xs has fewer.

```python
take([1, 2, 3], 2)  # => [1, 2]
take([1, 2, 3], 5)  # => [1, 2, 3]
```

### `drop`

```python
def drop[t](xs: list[t], n: int) -> list[t]
```

xs without its first n.

```python
drop([1, 2, 3], 2)  # => [3]
```

### `last`

```python
def last[t](xs: list[t]) -> t
```

xs's last element; an error for nil.

```python
last([1, 2, 3])  # => 3
```

### `zip`

```python
def zip[a, b](xs: list[a], ys: list[b]) -> list[a . b]
```

The pairs of xs's and ys's elements, in order, as long as the shorter.

```python
zip([1, 2, 3], ["a", "b"])  # => [1 . "a", 2 . "b"]
```

### `append_all`

```python
def append_all[t](xss: list[list[t]]) -> list[t]
```

The lists of xss, one after another.

```python
append_all([[1], [], [2, 3]])  # => [1, 2, 3]
```

### `unique`

```python
def unique[t: eq](xs: list[t]) -> list[t]
```

xs with each value once, where it first occurs.

```python
unique([1, 2, 1, 3, 2])  # => [1, 2, 3]
```

### `sort`

```python
def sort[t](less?: (t, t) -> bool, xs: list[t]) -> list[t]
```

xs in order, where less?(a, b) when a goes before b. Stable: equal elements keep their order.

```python
sort((<), [3, 1, 2])                                # => [1, 2, 3]
sort(fn(a, b): car(a) < car(b), [2 . "x", 1 . "y", 2 . "z"])  # => [1 . "y", 2 . "x", 2 . "z"]
```

## Numbers

Integers or floats, but not both at once: `1 + 1.5` is an error (80).

### `sum`

```python
def sum[t: number](xs: list[t]) -> t
```

The sum of xs; for nil, `zero()` of the call's type (0 for a `list[int]`, 0.0 for a `list[float]`): an error where the
call's type isn't known.

```python
sum([1, 2, 3])  # => 6
sum([0.5, 1.5])  # => 2.0
```

### `product`

```python
def product[t: number](xs: list[t]) -> t
```

The product of xs; for nil, `one()` of the call's type, as `sum`'s `zero()`.

```python
product([2, 3, 4])  # => 24
```

### `abs`

```python
def abs[t: number](n: t) -> t
```

n without its sign.

```python
abs(-3)   # => 3
abs(2.5)  # => 2.5
```

### `min`

```python
def min[t: number](a: t, b: t) -> t
```

The lesser of a and b.

```python
min(2, 1)  # => 1
```

### `max`

```python
def max[t: number](a: t, b: t) -> t
```

The greater of a and b.

```python
max(2, 1)  # => 2
```

### `minimum`

```python
def minimum[t: number](xs: list[t]) -> t
```

The least of xs; an error for nil.

```python
minimum([3, 1, 2])  # => 1
```

### `maximum`

```python
def maximum[t: number](xs: list[t]) -> t
```

The greatest of xs; an error for nil.

```python
maximum([3, 1, 2])  # => 3
```

## Strings

A string is bytes (24): `string_ref` is a byte, and lengths count bytes. In another base than 10, numbers are
`string->int` and `int->string` (under Bases).

### `string_index`

```python
def string_index(s: str, t: str) -> int
```

The index of the byte where t first occurs in s, or -1.

```python
string_index("banana", "na")  # => 2
string_index("banana", "x")   # => -1
```

### `starts_with?`

```python
def starts_with?(s: str, p: str) -> bool
```

Does s start with p?

```python
starts_with?("banana", "ban")  # => true
```

### `ends_with?`

```python
def ends_with?(s: str, p: str) -> bool
```

Does s end with p?

```python
ends_with?("banana", "na")  # => true
```

### `contains?`

```python
def contains?(s: str, t: str) -> bool
```

Does t occur in s?

```python
contains?("banana", "nan")  # => true
```

### `split`

```python
def split(s: str, sep: str) -> list[str]
```

The pieces of s between the occurrences of sep, which isn't empty.

```python
split("a,b,,c", ",")  # => ["a", "b", "", "c"]
```

### `split_spaces`

```python
def split_spaces(s: str) -> list[str]
```

The words of s: its runs of anything but whitespace (space, tab, newline, return).

```python
split_spaces("  one two\tthree ")  # => ["one", "two", "three"]
```

### `split_lines`

```python
def split_lines(s: str) -> list[str]
```

s's lines, without their newlines; a last newline ends a line, not starts one.

```python
split_lines("a\nb\n")  # => ["a", "b"]
```

### `join`

```python
def join(strs: list[str], sep: str) -> str
```

The strings of strs with sep between them.

```python
join(["a", "b", "c"], ", ")  # => "a, b, c"
```

### `chars`

```python
def chars(s: str) -> list[str]
```

s's characters (code points), each a string. A flag or an accented letter written as two code points is more than one:
lib/unicode.ella's `graphemes(s)` splits s by what a reader sees (100).

```python
chars("né")  # => ["n", "é"]
```

### `trim`

```python
def trim(s: str) -> str
```

s without the whitespace at either end.

```python
trim("  a b \n")  # => "a b"
```

### `repeat_string`

```python
def repeat_string(s: str, n: int) -> str
```

s, n times over.

```python
repeat_string("ab", 3)  # => "ababab"
```

### `to_text`

```python
def to_text(x)
```

x if it is a string, `show(x)` if not.

```python
to_text("a")     # => "a"
to_text([1, 2])  # => "[1, 2]"
```

### `pad_left`

```python
def pad_left(s: str, n: int) -> str
```

s with spaces before it, to n bytes.

```python
pad_left("7", 3)  # => "  7"
```

### `pad_right`

```python
def pad_right(s: str, n: int) -> str
```

s with spaces after it, to n bytes.

```python
pad_right("7", 3)  # => "7  "
```

### `char_count`

```python
def char_count(s: str) -> int
```

How many code points s has (`string_length` counts bytes).

```python
char_count("né")  # => 2
```

### `code_points`

```python
def code_points(s: str) -> list[int]
```

s's code points, as numbers.

```python
code_points("né")  # => [110, 233]
```

### `from_code_points`

```python
def from_code_points(cs: list[int]) -> str
```

The string of the code points cs, in UTF-8; an error for a number that isn't a code point.

```python
from_code_points([110, 233])  # => "né"
```

## Building a string (100)

### `string_builder`

```python
def string_builder()
```

An empty string builder. A string built with `string_append(acc, piece)` is copied each time, so one built from n
pieces takes time n²; a builder doesn't. It is filled where it was made (the guide's "for and assert"), and
`freeze!(b)` gives the string it holds, after which it takes nothing more.

```python
b = string_builder()
for x in [1, 2, 3]: append!(b, x)
freeze!(b)  # => "123"
```

### `append!`

```python
def append!(b, x)
```

b with x added at its end: a string as it is, anything else as `show(x)`.

### `upcase`

```python
def upcase(s: str) -> str
```

s with its ASCII letters in upper case, its other bytes as they are.

```python
upcase("née")  # => "NéE"
```

### `downcase`

```python
def downcase(s: str) -> str
```

s with its ASCII letters in lower case, its other bytes as they are.

```python
downcase("ABC")  # => "abc"
```

### `string->float`

```python
def string->float(s: str) -> option[float]
```

`some` of the float s spells, or `none()`; an integer's spelling is a float's too. (An integer: `string->int(s, 10)`.)

```python
string->float("2.5e-3")  # => some(0.0025)
string->float("-42")     # => some(-42.0)
string->float("4x")      # => none()
```

### `number->string`

```python
def number->string[t: number](n: t) -> str
```

n's digits; a float's, the shortest that read back as n. (In another base: `int->string`.)

```python
number->string(42)   # => "42"
number->string(0.1)  # => "0.1"
```

## Maps

### `map_entries`

```python
def map_entries[k, v, h](m: map[k, v, h]) -> list[k . v]
```

m's keys and values, `[k . v, ...]`, in map_keys's order.

```python
map_entries(map_from([1 . "a", 2 . "b"]))  # => [1 . "a", 2 . "b"]
```

### `map_values`

```python
def map_values[k, v, h](m: map[k, v, h]) -> list[v]
```

m's values, in map_keys's order.

```python
map_values(map_from([1 . "a", 2 . "b"]))  # => ["a", "b"]
```

### `map_from`

```python
def map_from[k: key, v](pairs: list[k . v]) -> map[k, v]
```

The map of the pairs `[k . v, ...]`; of two pairs with one key, the later wins.

```python
map_get(map_from([1 . "a", 1 . "b"]), 1)  # => "b"
```

### `map_update`

```python
def map_update[k: key, v, h](m: map[k, v, h], x: k, f: (v) -> v, d: v) -> map[k, v, h]
```

m with x's value v replaced by f(v), or set to f(d) if m has no x.

```python
m = map_from(["a" . 1])
map_get(map_update(m, "a", fn(n): n + 1, 0), "a")  # => 2
map_get(map_update(m, "b", fn(n): n + 1, 0), "b")  # => 1
```

## Lists, by a key (89)

### `sort_by`

```python
def sort_by[t, k: ord](key: (t) -> k, xs: list[t]) -> list[t]
```

xs in order of key(x), compared by `compare`; stable. Each key is computed once.

```python
sort_by(fn(s): string_length(s), ["ccc", "a", "bb"])  # => ["a", "bb", "ccc"]
```

### `min_by`

```python
def min_by[t, k: ord](key: (t) -> k, xs: list[t]) -> t
```

The first x of xs with the least key(x); an error for nil.

```python
min_by(fn(p): cdr(p), ["a" . 2, "b" . 1, "c" . 1])  # => "b" . 1
```

### `max_by`

```python
def max_by[t, k: ord](key: (t) -> k, xs: list[t]) -> t
```

The first x of xs with the greatest key(x); an error for nil.

```python
max_by(fn(p): cdr(p), ["a" . 2, "b" . 1, "c" . 2])  # => "a" . 2
```

### `group_by`

```python
def group_by[t, k: key](key: (t) -> k, xs: list[t]) -> map[k, list[t]]
```

A map from each key(x) to the xs with that key, in order; its keys in the order they first occur (any data, 94b).

```python
map_entries(group_by(fn(n): n % 2, [1, 2, 3]))  # => [1 . [1, 3], 0 . [2]]
```

### `partition`

```python
def partition[t](ok?: (t) -> bool, xs: list[t]) -> [list[t], list[t]]
```

`[the xs for which ok?(x), the others]`, each in order.

```python
partition(fn(x): x > 1, [1, 2, 3, 0])  # => [[2, 3], [1, 0]]
```

### `windows`

```python
def windows[t](xs: list[t], n: int) -> list[list[t]]
```

Each run of n consecutive elements of xs, in order; nil if xs has fewer than n.

```python
windows([1, 2, 3], 2)  # => [[1, 2], [2, 3]]
windows([1], 2)        # => []
```

### `enumerate`

```python
def enumerate[t](xs: list[t]) -> list[int . t]
```

Each x of xs with its index, from 0: `[0 . x0, 1 . x1, ...]`.

```python
enumerate(["a", "b"])  # => [0 . "a", 1 . "b"]
```

## Bases (89)

### `string->int`

```python
def string->int(s, base) -> option[int]
```

`some` of the integer s spells in base 2 to 36 (its letters either case, with a leading - for a negative), or `none()`.

```python
string->int("ff", 16)  # => some(255)
string->int("-101", 2)  # => some(-5)
string->int("12", 2)   # => none()
```

### `int->string`

```python
def int->string(n: int, base) -> str
```

n's digits in base 2 to 36, its letters lower case.

```python
int->string(255, 16)  # => "ff"
int->string(-5, 2)    # => "-101"
```

## Order (89)

`compare(a, b)`, a primitive (94c), is -1, 0 or 1: a before, the same as, or after b. Numbers (of one kind), strings
(by bytes, so by code point), symbols (by name), booleans (false first), lists, pairs and vectors, element by element
(a prefix first), and a record by its `ord` instance. It is `<`'s order.

```python
compare(1, 2)             # => -1
compare([1, 2], [1])      # => 1
compare("b", "b")         # => 0
```

### `string_less?`

```python
def string_less?(a: str, b: str) -> bool
```

Is a before b, by bytes (so by code point)? `sort(string_less?, names)` sorts names.

```python
string_less?("apple", "banana")  # => true
sort(string_less?, ["b", "a", "ab"])  # => ["a", "ab", "b"]
```

## Sets (89)

A set is a map from each element to itself, so an element may be any data, positions and lists too (94b: a map's keys
are), and `==` compares two sets.

### `add`

```python
def add[t: key, h](s: set[t, h], x: t) -> set[t, h]
```

s with x.

```python
has?(add(set([1]), 2), 2)  # => true
```

### `set`

```python
def set[t: key](xs: list[t]) -> set[t]
```

The set of xs's elements.

```python
set([1, 2, 1]) == set([2, 1])  # => true
set_size(set([1, 2, 1]))       # => 2
```

### `remove`

```python
def remove[t: key, h](s: set[t, h], x: t) -> set[t, h]
```

s without x.

```python
has?(remove(set([1, 2]), 2), 2)  # => false
```

### `has?`

```python
def has?[t: key, h](s: set[t, h], x: t) -> bool
```

Is x in s?

```python
has?(set([1, 2]), 2)  # => true
```

### `union`

```python
def union[t, h](a: set[t, h], b: set[t, h]) -> set[t, h]
```

The elements of a and of b. An error for two sets keyed by different instances (94d), found while building where their
types say so (94e); so for intersection and difference too.

```python
set_items(union(set([1, 2]), set([2, 3])))  # => [1, 2, 3]
```

### `intersection`

```python
def intersection[t, h](a: set[t, h], b: set[t, h]) -> set[t, h]
```

The elements of a that are in b.

```python
set_items(intersection(set([1, 2, 3]), set([2, 3, 4])))  # => [2, 3]
```

### `difference`

```python
def difference[t, h](a: set[t, h], b: set[t, h]) -> set[t, h]
```

The elements of a that aren't in b.

```python
set_items(difference(set([1, 2, 3]), set([2])))  # => [1, 3]
```

### `set_items`

```python
def set_items[t, h](s: set[t, h]) -> list[t]
```

s's elements, in the order they were added; of equal ones, the first stays (94e).

```python
set_items(set([3, 1, 3]))  # => [3, 1]
```

### `set_size`

```python
def set_size[t, h](s: set[t, h]) -> int
```

How many elements s has.

```python
set_size(set([3, 1, 3]))  # => 2
```

## Queues (89)

Each a value: an operation returns a new one. Taking from an empty one is an error; a pop returns a list, so
`[x, q2] = dequeue(q)`.

### `empty_queue`

```python
empty_queue
```

An empty queue: first in, first out.

```python
[x, q] = dequeue(enqueue(enqueue(empty_queue, 1), 2))
x                # => 1
[y, rest] = dequeue(q)
y                    # => 2
queue_empty?(rest)   # => true
```

### `enqueue`

```python
def enqueue(q, x)
```

q with x at its back.

### `queue_empty?`

```python
def queue_empty?(q)
```

Is q empty?

```python
queue_empty?(empty_queue)  # => true
```

### `dequeue`

```python
def dequeue(q)
```

`[x, rest]`: x the first in, rest the queue without it; an error for an empty queue.

### `empty_deque`

```python
empty_deque
```

An empty deque, a queue with two ends: a run of pops from one end is amortized O(1).

```python
d = push_back(push_front(empty_deque, 1), 2)
car(pop_front(d))  # => 1
car(pop_back(d))   # => 2
```

### `push_front`

```python
def push_front(d, x)
```

d with x at its front.

### `push_back`

```python
def push_back(d, x)
```

d with x at its back.

### `deque_empty?`

```python
def deque_empty?(d)
```

Is d empty?

```python
deque_empty?(empty_deque)  # => true
```

### `pop_front`

```python
def pop_front(d)
```

`[x, rest]`: x d's front, rest d without it; an error for an empty deque.

### `pop_back`

```python
def pop_back(d)
```

`[x, rest]`: x d's back, rest d without it; an error for an empty deque.

### `empty_heap`

```python
empty_heap
```

An empty heap: a priority queue (a pairing heap), the least priority first. Priorities are numbers; equal ones come out
in no set order.

```python
h = heap_push(heap_push(heap_push(empty_heap, 3, "c"), 1, "a"), 2, "b")
[p, x, rest] = heap_pop(h)
[p, x]               # => [1, "a"]
take(heap_pop(rest), 2)  # => [2, "b"]
```

### `heap_empty?`

```python
def heap_empty?(h)
```

Is h empty?

```python
heap_empty?(empty_heap)  # => true
```

### `heap_push`

```python
def heap_push(h, priority, x)
```

h with x at priority.

### `heap_pop`

```python
def heap_pop(h)
```

`[priority, x, rest]`: x the element of least priority, rest h without it; an error for an empty heap.

## Grids (89)

A grid is a vector of rows, each a vector of cells; x is the column and y the row, from 0 at the top left, and a
position is `x . y`.

### `grid`

```python
def grid(text: str) -> vector[vector[str]]
```

A grid of text's lines, each cell a character, as a string.

```python
g = grid("ab\ncd")
grid_get(g, 1, 0)  # => some("b")
```

### `grid_height`

```python
def grid_height[t](g: vector[vector[t]]) -> int
```

How many rows g has.

```python
grid_height(grid("ab\ncd\nef"))  # => 3
```

### `grid_width`

```python
def grid_width[t](g: vector[vector[t]]) -> int
```

How many cells g's first row has; 0 for no rows.

```python
grid_width(grid("abc\ndef"))  # => 3
```

### `grid_in?`

```python
def grid_in?[t](g: vector[vector[t]], x: int, y: int) -> bool
```

Is (x, y) a cell of g?

```python
grid_in?(grid("ab\ncd"), 1, 1)  # => true
grid_in?(grid("ab\ncd"), 2, 0)  # => false
```

### `grid_get`

```python
def grid_get[t](g: vector[vector[t]], x: int, y: int) -> option[t]
```

`some` of the cell at (x, y), or `none()` outside g.

```python
grid_get(grid("ab\ncd"), 0, 1)  # => some("c")
grid_get(grid("ab\ncd"), 0, 2)  # => none()
```

### `grid_set`

```python
def grid_set[t](g: vector[vector[t]], x: int, y: int, v: t) -> vector[vector[t]]
```

g with the cell at (x, y) v; an error outside g. It copies the row and the rows' vector.

```python
grid_get(grid_set(grid("ab\ncd"), 0, 1, "x"), 0, 1)  # => some("x")
```

### `neighbours`

```python
def neighbours[t](g: vector[vector[t]], x: int, y: int) -> list[int . int]
```

The positions above, right of, below and left of (x, y) that are in g.

```python
neighbours(grid("ab\ncd"), 0, 0)  # => [1 . 0, 0 . 1]
```

### `neighbours8`

```python
def neighbours8[t](g: vector[vector[t]], x: int, y: int) -> list[int . int]
```

The eight positions around (x, y), diagonals too, that are in g.

```python
neighbours8(grid("ab\ncd"), 0, 0)  # => [1 . 0, 1 . 1, 0 . 1]
```

### `grid_positions`

```python
def grid_positions[t](g: vector[vector[t]]) -> list[int . int]
```

Every position of g, row by row.

```python
grid_positions(grid("ab\ncd"))  # => [0 . 0, 1 . 0, 0 . 1, 1 . 1]
```

### `grid_find`

```python
def grid_find[t](g: vector[vector[t]], v: t) -> option[int . int]
```

`some` of the first position, row by row, whose cell is v, or `none()`.

```python
grid_find(grid("ab\ncd"), "c")  # => some(0 . 1)
```

## Checked while building (96)

Splices over a string literal, which they read while the caller's file is built, a mistake in it an error there.

### `fmt`

```python
splice fmt(f: syntax)
```

A string with the values of names in scope in it: `{x}` is `to_text(x)`, `{x:8}` that padded on the left to 8 bytes,
`{x:<8}` on the right, and `{{` and `}}` are braces. f is read while the caller's file is built, so a mistake in it, or
a name not in scope, is an error there; the code it generates is `string_append` of its pieces.

```python
x = 3
total = 12
fmt("x = {x}, total = {total:4}")  # => "x = 3, total =   12"
fmt("{{x}}")                       # => "{x}"
```

### `regex`

```python
splice regex(p: syntax)
```

A matcher, a function of a string: does pattern p match it somewhere? p, a string literal, is compiled while the
caller's file is built, and a mistake in it is an error there. Its patterns are lib/regex.eb's, on bytes: `.`, `[a-z]`,
`[^...]`, `\c`, `*`, `+`, `?`, `^` and `$`.

```python
word = regex("^[a-z]+$")
word("abc")   # => true
word("ab1")   # => false
```

## Memoization (98)

Splices too.

### `memo`

```python
splice memo(d: syntax)
```

`@memo` before `def f(x, y): body` makes f keep what each call returned in a table, keyed by its arguments (as a map's
keys are: any data), so a call it has made returns at once. The table belongs to one call of f from outside: its calls
of itself share it, and it is gone when that call returns. f is a module-level def; its parameters may have types, not
`[ ]`.

```python
@memo
def ways(n): if n < 2: 1 else: ways(n - 1) + ways(n - 2)
```

### `with_memo`

```python
splice with_memo(f: syntax, thunk: syntax)
```

The value of `thunk()`, the calls of f (an `@memo` function) written in it sharing one table, which is gone when it
returns.

```python
with_memo(ways, () => ways(30) + ways(31))
```

## Fake effects (111)

A library has no effects of its own: it takes the ones it uses as arguments (26), so a test gives it fakes.

### `with_fakes`

```python
def with_fakes(files: map[str, str], run)
```

`[v, lines]`: v is `run(read_file, print)` given fakes of the two, lines what it printed. The fake read_file gives
`files[path]`, and a path files hasn't is an error, as a missing file is; the fake print takes one value (pass it
`fmt(...)` or `join(...)`) and keeps it as a line, a string as it is and anything else shown.

```python
def total(read_file, print, path):
    n = length(split_lines(read_file(path)))
    print(fmt("{n} lines"))
    n
with_fakes({"in.txt": "a\nb\n"}, (r, p) => total(r, p, "in.txt"))  # => [2, ["2 lines"]]
```

## Hints (123)

A hint before a def changes how it runs, never what it computes: a wrong one costs time, not an answer, and
`./eb --no-hints` runs the program as if there were none. One the implementation can't honour is a warning that says
why (`!! warning: ...`), and the program runs on.

Hints combine (123f): `@inline` then `@pure` before one def, in either order, both apply. `@memo`, `@static(k)` and
`@dynamic(n)` make the def themselves, so they go nearest it.

### `compile`

```python
splice compile(d: syntax)
```

`@compile` before `def f(...)`: f is compiled at once, not when its calls have paid for it.

```python
@compile
def step(x): x * 3 + 1
```

### `cold`

```python
splice cold(d: syntax)
```

`@cold` before `def f(...)`: f stays interpreted, never patched or compiled: for code that runs rarely, so the tiers
spend nothing on it.

### `noinline`

```python
splice noinline(d: syntax)
```

`@noinline` before `def f(...)`: a compiled caller calls f through its own tier, not a copy of f in the caller's unit,
so f is compiled once, on its own, and `compiled?(f)` says so.

### `pure`

```python
splice pure(d: syntax)
```

`@pure` before `def f(...)`: a claim, checked when f is defined, that f has no effects: it names none, and neither do
the defs it calls. A function it is given isn't checked. A false claim is a warning naming the effect.

### `inline`

```python
splice inline(d: syntax)
```

`@inline` before `def f(...)`: patched code (122) that calls f runs f's body in place, not a call back through f's
tier. Compiled code needs no hint: a module-level callee is already in its caller's C, which `cc` inlines. A recursive
f is called, as before.

```python
@inline
def clamp(x): if x < 0: 0 else: x
```

### `static`

```python
splice static(p: syntax, d: syntax)
```

`@static(k)` before `def f(k, x): body`: f is staged on k, as `def f[k](x)` is, and a call `f(k, x)` runs the code
generated for its k (made the first time, kept), not the body: for a parameter that takes few values, each worth
generating for. `f[k]` and `generated(f, k)` are f's as for any staged function. With `./eb --profile`, a call whose k
isn't known while building is named (124b): each value it is given generates.

```python
@static(op)
def apply_op(op, x, y): if op == 'add: x + y else: x * y
```

### `dynamic`

```python
splice dynamic(p: syntax, d: syntax)
```

`@dynamic(n)` before `def f[k, n](x): body`: f[k, n] runs one function generated for k, given n when it runs, so the
entries of every n share it: for a [ ] parameter whose values are many and alike (122's generalization, chosen by
hand). `generated(f, k, n)` is that function, n among its parameters.

```python
@dynamic(n)
def scale[unit, n](x): unit_of(unit) * n * x
```

### `region`

```python
splice region(d: syntax)
```

`@region` before `def f(...)`: f is compiled, as with `@compile`, and collects what it made at each return and each
tail call, however little, instead of past a threshold (4096 words, then twice what it last kept): a loop whose garbage
goes each iteration keeps a smaller peak, for more collections (123d). It changes no value.

### `unboxed`

```python
splice unboxed(d: syntax)
```

`@unboxed` before a record or a variant: each of its values keeps its float fields as the numbers themselves, one word
each in place of three. What a program prints is the same. Reading such a field makes a float, as arithmetic does, so
it is for data a program keeps. An array (lib/array.eb) keeps its numbers so already.

```python
@unboxed
record point(x: float, y: float)
```
