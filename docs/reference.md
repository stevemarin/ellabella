# The ella language reference

What a program means, exactly: the syntax a file is read in, what each form becomes, the stages, the effects, the
values and their operations, and the errors. [guide.md](guide.md) is the quick reference for writing programs;
[surface-syntax.md](surface-syntax.md) is the design and its history; [types.md](types.md) is the type language. Where
they and this disagree, this is the language, and the others are wrong.

Every example here is a whole program. `tests/reference.py` runs each one with `./eb` and checks that it prints what
the block after it says, so the examples are true of the implementation as it is. It also checks that every construct
the experiments use is in the [index](#index) at the end, and that every operation the language gives a program is
named here. A block marked `python` is a `.ella` file, one marked `scheme` a `.msp` file, and the `text` block after
each is its output.

## 1. Programs

A program is a file, read in one of two syntaxes: `.ella`, the surface syntax, indented as Python is, or `.eb` and
`.msp`, S-expressions. The two are one language. The `.ella` reader turns each statement into the S-expression an `.eb`
file would have (§4), and everything after reading is shared: a module in either syntax imports the other.

```python
print("hello,", "world")
```

```text
hello, world
```

```scheme
(print "hello," "world")
```

```text
hello, world
```

`./eb file arg ...` runs a file (`eb`, where it was installed: `make release` writes an archive for x86-64 Linux, and
`sh install.sh archive` puts it in `~/.local`, 142). Four things happen, in order, and each can stop the program with
an error (§13):

1. **Reading** turns the text into forms.
2. **Building** (stage −1) expands each top-level form: splices run and return code, a `$e` at the top runs `e`, names
   are resolved, and the result is Core (§6). The level and scope checks and the type check (§12) run here, on the
   whole file, before any of it runs.
3. **Running** (stage 0) evaluates the forms top to bottom. Generated code (stage 1 and up) runs when stage 0 runs it.
4. **Ending**: the program's status is 0, the status `exit` gave, or 1 after an error.

A file is a bracket (23): its top-level forms are code that building makes and running runs. So a top-level `$e` (`~e`
in S-expressions) is that bracket's escape, run while the file is built, and the code it returns is the form:

```python
three = $lift(1 + 2)
print(three)
```

```text
3
```

## 2. Lexical structure

This section is the `.ella` reader's ([lib/surface.eb](../lib/surface.eb)); §5 gives the S-expression reader's.

**Lines and indentation.** A line is a statement. A line ending in `:` opens a block: the lines after it indented
further, ended by a line indented less. Indentation is spaces; a tab anywhere outside a string is an error ("a tab:
indent with spaces"), and a line indented to no enclosing block's level is one too. Blank lines and lines holding only
a comment don't count. Inside `( )`, `[ ]` and `{ }` line breaks don't count, except that a line in brackets ending in
`:` and followed by a line indented past the enclosing block opens a block there (47b), ended by a line dedented past
it or by the `)`, `]` or `,` that ends the item. A line that starts with `>>>` continues the line before it.

**Comments.** `#` to the end of the line, outside a string.

**Names.** A name is a letter or `_`, then letters, digits and `_`. It may end in one `?` or `!`, and `->` followed by
a letter continues it (`vector->list`, `int->float`). Every `_` in a name of two or more bytes reads as `-`, so
`vector_ref` is `vector-ref` and names written in either syntax are the same names; `_` alone stays `_`. `a-b` is
subtraction, never a name.

**Numbers.** An integer is digits (`42`), which a `_` between two may group (`1_000_000`, 157); integers have no size
limit (§11). A float has a `.` and digits after it, an exponent, or both: `1.5`, `2.5e-3`, `1e10`. `1.` is not a float.
A minus sign is the unary operator, applied to a literal at reading (`-1.5` is the literal). The infinities and NaN
have no literal.

**Strings.** `"..."` holds bytes. `\n` is a newline, `\t` a tab, `\r` a carriage return, `\x` and two hex digits the
byte they say (152), `\"` a quote and `\\` a backslash; a `\` at the end of a line keeps the line break, and one before
anything else is an error (147). A string may run over several lines, and holds any UTF-8 text. `"""..."""` (157) is a
string in which one or two `"` are text, and a `\` at the end of a line joins the next to it; nothing else about its
lines is changed. `'text'` is an error that says to write `"text"`.

**Printed values.** `print` and `show` write a value as a `.ella` file does when the program's main file is one (152):
`[1, "a"]`, `[]`, `{"k": 1}`, `true`, `'a`, `1 . 2`, `vector(1, 2)`, `some(1)`, `make_point(1, 2)`, code as
`` `(x + 1) ``. Read as an expression, that is an equal value. A string that is an argument of `print` is its text,
without quotes. What no expression writes prints as `#<fn>`, `#<string builder, 3 so far>` or `+inf.0`, and a type's
`show` instance decides for its values; a derived one writes `point(x: 1, y: 2)`. A `.msp` or `.eb` program prints
S-expressions: `(1 "a")`, `#t`, `#<point 1 2>`. Error messages, `assert`, a `property` and the REPL do as `print` does.

**f-strings.** `f"..."`, the `f` touching the quote, is a string with values in it (151): each `{e}` is the expression
`e` as text, a string as it is and anything else as `show(e)`. After a `:`, `{e:8}` puts spaces before that to 8 bytes,
as `{e:>8}` does, `{e:<8}` after it, and `{e:.2f}` writes a number with 2 decimals, rounded exactly, a tie to the even
digit; `{e:8.2f}` is both. `{e:05}` puts zeros before a number, after its sign, `{e:,}` commas between its thousands,
with decimals as `{e:,.2f}`, and `{e:d}` is for an integer alone (157). `{{` and `}}` are braces. A `{ }` is on one
line, may hold strings and f-strings of its own, and an `e` with a `:` outside brackets, such as `fn(x): x`, goes in
parentheses.

**Symbols and data.** `'name` is a symbol (with `_` read as `-` as in names), `'%name` one starting with `%`, `'+` and
`'<=` an operator's name, and `'(a (b 1) "s")` an S-expression datum, read by the S-expression rules (§5).

**Operators and punctuation**, all the reader knows:

```text
+  -  *  **  /  //  %  +%  -%  *%  ==  !=  <  <=  >  >=  =  =>  ->  >>>  ..  ..=  .  |  &  ^  ~  <<  >>
+=  -=  *=  /=  //=  %=  **=  &=  |=  ^=  <<=  >>=
(  )  [  ]  {  }  ,  :  `  $  @
```

A `.` with a space on both sides makes a pair (`a . b`); with neither, a field (`p.x`); with a space on one side only,
it is an error. `|` makes a union where a type is (§12), and elsewhere, as `& ^ ~ << >>` do, computes on the bits of an
`int` of 64 bits (133b); `>>` keeps the sign, and `bit_shr`, which doesn't, has no operator.

**Words.** These are never names: `if`, `elif`, `else`, `fn`, `var`, `quote`, `for`, `while`, `and`, `or`, `not`,
`true`, `false`, `nil`, `it`, `inspect` and `return`; `break` and `continue` alone on a line leave a loop. `with` after
an expression and `in` after a pattern are operators. Every other statement word (`def`, `match`, `record`, ...) is a
splice's name, which a program can't rebind (§7).

## 3. Grammar

The `.ella` grammar, as the reader parses it. `INDENT`, `DEDENT` and `NL` are the tokens indentation and line ends
make; `{x}` is zero or more `x`, `[x]` an optional one.

```text
file       = { group NL }
group      = "@" expr NL group                         decorator
           | "var" name [ ":" type ] "=" expr           a variable, assigned below
           | name ":" type "=" expr                     typed binding
           | expr "if" expr ":" body                    guarded clause
           | expr "=" expr                              binding, or assignment to a var
           | expr aug expr                              x += e (156)
           | exprs "=" ( expr | exprs )                 a, b = b, a (156)
           | "return" [ expr | exprs ] | "break" | "continue"        alone on a line (156)
           | expr { expr } [ "->" type ] [ ":" body ]   statement, clause or expression
exprs      = expr "," expr { "," expr }                 with no bracket around it
aug        = "+=" | "-=" | "*=" | "/=" | "//=" | "%=" | "**=" | "&=" | "|=" | "^=" | "<<=" | ">>="
body       = NL INDENT group { NL group } DEDENT | group

expr       = pipeline [ "with" field { "," field } ]
field      = name ":" expr
pipeline   = ">>>" step { ">>>" step } | step { ">>>" step }
step       = lambda
lambda     = disjunct [ "=>" lambda ]
disjunct   = conjunct { "or" conjunct }
conjunct   = negation { "and" negation }
negation   = "not" negation | comparison
comparison = pair { ( "==" | "!=" | "<" | "<=" | ">" | ">=" | [ "not" ] "in" | ".==" | ".!=" | ".<" | ".<=" | ".>" | ".>=" ) pair }
pair       = range [ "." pair ]
range      = bits [ ( ".." | "..=" ) bits [ "by" bits ] ]
bits       = xor { ( "|" | ".|" ) xor }
xor        = and { ( "^" | ".^" ) and }
and        = shift { ( "&" | ".&" ) shift }
shift      = sum { ( "<<" | ">>" | ".<<" | ".>>" ) sum }
sum        = term { ( "+" | "-" | "+%" | "-%" | ".+" | ".-" ) term }
term       = unary { ( "*" | "/" | "%" | "*%" | ".*" | "./" | ".%" | "@" ) unary }
unary      = "-" unary | "~" unary | ".-" unary | ".~" unary | operand [ ( "**" | ".**" ) unary ]
operand    = "$" operand | postfix
postfix    = primary { [ "." ] "(" [ args ] ")" | "[" [ keys ] "]" [ "(" [ args ] ")" ] | "." name }
args       = arg { "," arg }          arg = expr [ ":" type ] [ "=" expr ]    a def's default, a call's named argument
keys       = key { "," key }          key = expr [ ":" type ] | [ bits ] ".." [ "by" bits ] | ( ".." | "..=" ) bits [ "by" bits ]
primary    = number | string | fstring | "'" quoted | "true" | "false" | "nil" | name | "it"
           | "if" expr ":" body { "elif" expr ":" body } [ "else" ":" body ]
           | "fn" "(" [ args ] ")" [ "->" type ] ":" body
           | ( "for" { expr "," } | "while" ) expr { "," name "=" expr } ":" body
           | "quote" ":" body
           | "inspect" [ "(" [ args ] ")" ]
           | "`" "(" expr ")"
           | "(" operator ")"  |  "(" ")"  |  "(" expr { "," expr } ")"
           | "[" [ item { "," item } | expr clauses ] "]"
           | "{" [ item { "," item } | expr ":" expr clauses ] "}"
clauses    = "for" expr { "for" expr | "if" expr }      each for's expr is pattern "in" list
fstring    = 'f"' { text | "{" expr [ ":" format ] "}" } '"'      or between 'f"""' and '"""'
format     = [ "<" | ">" ] [ "0" ] [ digits ] [ "," ] [ "." digits "f" | "d" ]
item       = arg | ".." [ name ]
operator   = "+" | "-" | "*" | "**" | "/" | "%" | "+%" | "-%" | "*%" | "==" | "<" | "<=" | ">" | ">=" | "="
           | "&" | "|" | "^" | "~" | "<<" | ">>"
type       = expr [ "->" type ]                    whose "|" is a union's
```

What the grammar leaves to the forms: `elif` and `else` continue the `if` on the line before; `==`, `!=`, `<`, `<=`,
`>` and `>=` chain, and `in`, the dotted ones and ranges don't; a statement whose first expression isn't a name is an
error ("two expressions side by side: a call is f(x)") unless the rest are trailing lambdas (`f(a) fn(x):` and a
block); a block can't end with a `def`. An expression that ends in a block ends its line. `[` after `for` or `assert`,
and `(` after `assert`, start the statement's argument, not an index or a call: `for [a, b] in ps`, `assert [x] == y`,
`assert (xs >>> sum) == 30`.

## 4. From the surface to S-expressions

Each `.ella` statement becomes one S-expression, the same way every time:

| surface                                    | S-expression                                                                                         |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------------- |
| `h a b`, `h` a name                        | `(h a b)`: `h` must be a splice or Core form                                                         |
| `h a: block`                               | `(h a (%block line ...))`                                                                            |
| `h a: e` (one line)                        | `(h a e)`                                                                                            |
| `e: block`, `e` one expression             | `(e (%block ...))`: a clause                                                                         |
| `p if g: e`                                | `((%guard p g) e)`: a guarded clause                                                                 |
| `f(a, b)`, `f[k](x)`, `f[k]()`, `e[k]`     | `(f a b)`, `(f ([] k) x)`, `((f ([] k)))`, `(index e k)`                                             |
| `f(x: t)` in a def's header                | `(f (x t))`                                                                                          |
| `def f(x, y = e): b`                       | `(def (f x y) b)`, then `(def (f·d1 x) (f x e))`, and `(def (f·v1 x) e)` if more follow              |
| `f[ord: i](x)`                             | `(apply-with-instances f (list i) (list x))`                                                         |
| `m[h: i]`                                  | `(with-instance m i)`                                                                                |
| `x = e`, `var x = e`                       | `(%= x e)`, `(var x e)`                                                                              |
| `x = e`, `x` a `var` of a block above      | `(set! x e)`                                                                                         |
| `x: t = e`                                 | `(%= x (typed-value 'x (%typed-type t) e))`                                                          |
| `x += e`, `a[i] += e`                      | `(set! x (+ x e))`, `a[i] = a[i] + e` with `i` computed once                                         |
| `a, b = b, a`                              | each value named, then each name given its own                                                       |
| `return e` inside a loop                   | `(let %return '%leaving body)` around the function's body, and `(set! %return e)` where it is        |
| `break`, `continue` in a loop              | the same around the loop (`%break`) or its body (`%continue`)                                        |
| `for a, b in xs: body`                     | `(for (in p (entries-of xs)) body)`, `p` a pair's pattern after `enumerate` and `zip`, else a list's |
| `if c: a elif d: b else: e`                | `(if c a (if d b e))`                                                                                |
| `fn(x): e`, `x => e`, `(x, y) => e`        | `(fn (x) e)`, `(fn (x) e)`, `(fn (x y) e)`                                                           |
| `f(a) fn(x):` and a block                  | `(f a (fn (x) ...))`                                                                                 |
| `` `(e) ``, `quote:` and a block, `$e`     | `(code e)`, `(code (%block ...))`, `(esc e)`                                                         |
| `'x`, `'(a b)`, `[a, b]`, `nil`            | `(quote x)`, `(quote (a b))`, `(list a b)`, `()`                                                     |
| `a . b`, `[a, ..r]`, `[a, .., z]`          | `(cons a b)`, `(cons a r)`, `(%ends (list a) (list z))`                                              |
| `{k: v}`, `{k: v, ..}`, `{k: v, ..r}`      | `(%map (k v))`, `(%map-open (k v))`, `(%map-rest r (k v))`                                           |
| `a == b`, `a != b`, `a % b`, `x in s`      | `(equal? a b)`, `(not (equal? a b))`, `(mod a b)`, `(in x s)`                                        |
| `a < b < c`                                | `(and (< a b) (< b c))`, `a` and `b` named first if they aren't names or constants                   |
| `f(1, c=2)`                                | `(f 1 (%argument 'c 2))`, then `(f 1 d 2)`, `d` the default between them                             |
| `{1, 2}`, `{e for x in xs}`                | `(%set (list 1 2))`, `(%set (map (fn (x) e) xs))`                                                    |
| `x not in s`, `a ** b`                     | `(not (in x s))`, `(** a b)`                                                                         |
| `f"a{x}{y:8}{z:.2f}"`                      | `(string-append "a" (%text x) (%wide (%text y) 8) (%fixed z 2))`                                     |
| `f"{x:05}{y:,}{z:,.2f}"`                   | `(string-append (%zeroed (%number x #f) 5) (%grouped (%number y #t)) (%grouped (%fixed z 2)))`       |
| `[e for x in xs]`                          | `(map (fn (x) e) xs)`                                                                                |
| `[e for x in xs if c]`                     | `foldl`s in one another, over a list turned at the end                                               |
| `{k: v for x in xs}`                       | `(foldl (fn (%acc x) (map-set %acc k v)) empty-map xs)`                                              |
| `a / b`, `a // b`                          | `(float-div a b)`, `(// a b)`                                                                        |
| `p.x`, `p with x: 1`                       | `(%field p x)`, `(%with p (x 1))`                                                                    |
| `a .+ b`, `.-a`, `f.(a)`, `a .!= b`        | `(dotted + a b)`, `(dotted negate a)`, `(dotted (call f) a)`, `(dotted not (dotted equal? a b))`     |
| `a @ b`, `a[1..3, _]`                      | `(matmul a b)`, `(index a (index-span 1 3) '_)`                                                      |
| `a & b`, `a ^ b`, `~a`, `a << b`, `a >> b` | `(bit-and a b)`, `(bit-xor a b)`, `(bit-not a)`, `(bit-shl a b)`, `(bit-sar a b)`                    |
| `a \| b`                                   | `(%bar a b)`: a type's union, elsewhere `(bit-or a b)`                                               |
| `x >>> f >>> g(it)`, `>>> f`               | `(%pipe x f (g %it))`, `(fn (%pv) (%pipe %pv f))`                                                    |
| `inspect`, `inspect(a, x)`                 | `(%inspect print)`, `(%inspect print a x)`                                                           |
| `a[lo..]`, `a[..hi]`, `a[.. by c]`         | `(index a (index-span lo '_))`, `(index a (index-span '_ hi))`, `(index a (index-steps '_ '_ c))`    |
| `a..b by c`, `a..=b by c`                  | `(range-by a b c)`, `(range-through a b c)`; in `[ ]`, `(index-steps a b c)`                         |
| `a..b`, `a..=b`                            | `(range a b)`, `(range a (+ b 1))`                                                                   |
| `for x in xs: body`                        | `(for (in x xs) body)`                                                                               |
| `for x in xs, a = e: body`                 | `(for (in x xs) (%acc a e) body)`                                                                    |
| `while c: body`, `while c, a = e: body`    | `(while c body)`, `(%while c (%acc a e) body)`                                                       |
| `(+)`, `(=)`, `()`, `(a, b)`               | `+`, `=`, `(%tuple)`, `(%tuple a b)`                                                                 |
| `x = e` at the top of a file               | `(def x e)`                                                                                          |
| `[a, b] = e` at the top of a file          | `(def %dN (%let-pattern ...))`, then a `def` per name                                                |
| a top-level form holding a `$`             | `(esc (code form))`: the form, quoted (45)                                                           |
| `splice f(p, ...): b`                      | `(def~ (f . %args) (splice-args 'f '(spec ...) %args (fn (p ...) b)))`                               |
| `@d(a)` then `def f...`                    | `(d a (def f ...))`                                                                                  |
| `@d(a)` then another declaration of `x`    | the declaration, then `(d a x)`                                                                      |
| `import static "m" x`                      | `(import~ "m" x)`                                                                                    |
| `record r(...)`, `variant v: ...`          | the declaration, then `(typed-record r)`                                                             |
| `trait t[a]: ...`                          | the trait, then `(trait-default t m)` per default                                                    |
| `instance i: t[a]: ...`                    | `(instance (%named i) t[a] ...)`                                                                     |

The reader also makes forms and names a program never writes. Each list it makes is `(%at (line . column) item ...)`,
which the command line turns into a form that knows its line and column; a statement is
`(%stmt (line . column) h ...)`, so building can tell `print x` (a statement, an error unless `print` is a splice) from
`print(x)`. A parameter that is a pattern becomes a name `%p1`, `%p2`, ... bound by `%let-pattern`; a pipeline step's
value is `%it`, and a pipeline with nothing first a function of `%pv`; an error a pattern or `assert` raises is
`(error %pm %pv)`, made at the source's line, and a `match` ends with `(%nomatch ...)` for a value no clause takes. A
typed header carries `(%sig 'sig)`, read from `(%result t)` and the parameters' types, and its body starts with
`(typed-entry (%typed-sig sig) x ...)`; `(%typed-sig sig)` and `(%typed-type t)` quote their types with each record's
or variant's name its declaration's tag (118c), as the module's scope names it; `a -> b` in a type is `(%arrow a b)`;
`instance[t: b] ...` heads its instance with `(%where ...)`; `.. name` in a list or map is `(%dots name)`; `[k, l: e]`
keeps `l: e` as `(%label l e)` until it is resolved, as `(%comp e (for (in x xs)) (if c))` and `(%comp-map (k v) ...)`
do a comprehension; `x = e` in a header is `(%default x e)`, and a def with one `(%with-defaults def ...)`, the def and
one more for each number of arguments it may be given; `@d` is `(%decorated d decl)` until the top of the file places
it; a splice's parameters are `%args` and its patterns' specs `(%pat ...)`.

## 5. The S-expression syntax

[lib/read.eb](../lib/read.eb) reads `.eb` and `.msp` files. `( ... )` is a list; `;` comments to the end of the line.
An atom is `#t`, `#f`, `nil` (the empty list), an integer (digits with an optional sign, single `_` allowed between
digits), a float, a string as in `.ella` (§2), `#\a` (the byte 97; `#\space`, `#\newline`, `#\tab` and `#\nul` name
bytes too), or a symbol: any other run of bytes up to white space, `(`, `)`, `[`, `]`, `` ` ``, `'`, `;` or `"`, so
`def~` is one symbol. `'e` reads as `(quote e)`, `` `e `` as `(code e)`, `~e` as `(esc e)`, and `[a b]` as `([] a b)`.

```scheme
(print '(1 _2 #\a "s" sym) 1_000 2.5e-3)
```

```text
(1 _2 97 "s" sym) 1000 0.0025
```

## 6. Core: what a program means

Building turns every form into Core, the language every consumer of code reads: the evaluator, the compilers to C (the
hosted tier for programs, cgen for kernels), content hashes and images. [core.md](core.md) wrote it down (22c); it is
this:

```text
e ::= x                         a variable a binder below made
    | g                         a global or primitive name
    | literal                   integer, float, boolean, string, nil
    | (% v)                     a value persisted from generation time
    | (quote d)                 a datum
    | (fn (x ...) e)            the x distinct
    | (let x e e)
    | (letrec x e e) | (letrec ((x e) ...) e)
    | (if e e) | (if e e e)
    | (cond (e e) ... [(else e)])
    | (and e ...) | (or e ...)
    | (do e e ...)
    | (run e)                   run code
    | (code e')                 code: e' is Core one level up
    | (e e ...)                 application
    | (set! x e) | (while e e e ...)    kernels only
e' ::= the same, and (esc e), e one level down
top ::= (def x e) | (def~ x e) | (do top ...) | e
```

Binders are always fresh variables, never source names, so no Core program can capture a name: hygiene is a property of
the grammar. The keywords (`fn`, `let`, `letrec`, `if`, `quote`, `code`, `esc`, `run`, `def`, `do`, `cond`, `and`,
`or`, `else`, `unchecked`, `set!`, `while`, `def~`, `import`, `import~` and `export`) are never variables. What each
form means:

- **Values.** A literal is itself; `(quote d)` is the datum `d`; a variable is the value its binder gave it. Nothing is
  mutable at stage 0 but a builder (§11).
- **`fn`** makes a closure over the variables in scope. **Application** evaluates the function, then the arguments left
  to right, then calls; a wrong number of arguments is an error. A call in tail position doesn't grow the stack, so
  recursion is the loop.
- **`let x e body`** binds `x` to `e`'s value in `body`. **`letrec`** binds names the right-hand sides can see, so
  functions in a group can call each other.
- **`if`** evaluates the test, which is `true` or `false` (90b); any other value is an error naming the form and the
  value (`if 0:` is "if: the condition is 0, not a bool"). With no else branch its value is `nil` when the test is
  false. **`cond`** tries its clauses in order. **`and`** and **`or`** short-circuit and give a bool; `not`, `assert`,
  `while` and a `match` guard take one too. A default is an `if`, or an option's `value_or`, not `x or y`.
- **`do`** evaluates each form in order and is the last one's value.
- **`code e`**, a bracket, is the code for `e`; **`esc e`** inside a bracket evaluates `e` one stage down, and the code
  it gives takes its place; **`run c`** evaluates code `c` (§9).
- **`def`** at the top level defines a module-level name; **`def~`** a stage −1 one (a splice, §9.6).
- **`unchecked e`** is `e`, with the level and type checks not looking inside (§13).
- **`set!`** and **`while`** exist in kernels only (§9.8); stage 0 refuses them.

```python
def f(x): print("arg", x)
print(cons(f(1), f(2)))
print(if 1 < 2: "yes" else: "no", true and false, false or true, car(try(() => if unchecked(0): 1 else: 2)))
```

```text
arg 1
arg 2
[[]]
yes false true false
```

## 7. Definitions and modules

**Top-level definitions.** `x = e` defines `x` (`(def x e)`); `def f(x, y): body` defines a function
(`(def (f x y) body)`, in S-expressions also `(def f (fn (x y) body))`). A file runs top to bottom, so a function is
defined before a line that calls it runs, though a function may call one defined after it. A module defines each name
once (47): a second definition of a name, in the file or one it `load`s, is an error, and so is defining a name a
splice has.

```python
x = 1
x = 2
```

```text
!! example.ella:2:1: error[twice]: x is defined twice (first at example.ella:1:1): rename one of them
    2 | x = 2
      | ^
      = hint: = names a value once: var x = 3, at the first, makes one that x = 4 changes
```

**Default arguments** (151). A parameter of a `def` at the top of a file may have a default, `x = e` or `x: t = e`, if
every parameter after it has one. A call that names the function, or what an import calls it, may leave out the last
arguments: `f(a)` is then `f(a, e)`, `e` computed at that call, where it sees the parameters before `x` and the names
of `f`'s own file. As a value (`map(f, xs)`) the function takes every argument. A local `def`, a trait's or an
instance's, a staged one (`f[k](x)`) and a lambda have no defaults.

**Named arguments** (157). A call of a `def` of a file, or of a record's `make_p`, may name its last arguments:
`area(w=1, h=2)`. Each name is a parameter's and is given once, by position or by name; the arguments are computed in
the order written, and a parameter left out has its default. This is settled while the file is built, so an unknown, a
repeated or a missing name is an error there. A primitive, a staged function, a trait's method, a local `def` and a
function held in a variable take their arguments by position only.

```python
def area(w, h = w, scale = 1): w * h * scale
print(area(scale=10, w=2), area(2, h=3))
```

```text
40 6
```

```python
def area(w, h = w): w * h
print(area(3), area(3, 4))
```

```text
9 12
```

**Modules.** A file is a module, and a module is a `letrec*` of its definitions. `import "path" a b` reads the module
at `path` (relative to the importing file) and binds the names it lists; with no names it binds everything the module
exports. A module says what it exports with `export a b`; an `.eb` library lists them as `(export a b)`.
`renamed "0.3.0" old new` says that `old` is a former name of `new`: an import of it is a warning until the module's
version, in the file `VERSION` beside it or in the directory above, is 0.3.0, and an error from then on (103,
[stability.md](stability.md)). Each module is instantiated once per stage that uses it (25): `import` makes its names
available to stage 0 and, since 95, to stage −1 code (a `$`, a splice's body), its stage −1 instance made the first
time one is used there; `import static "path" a` (`import~`) makes them available to stage −1 only. std.ella's most
used names (docs/guide.md, "Names without an import") need none in a `.ella` file: one that the file doesn't define or
import is looked up there last (150). `load "path"` reads a file's forms into this module, as if written here, where a
later `load` may redefine an earlier one's names.

```python
import "lib/std.ella" sum split
print(sum([1, 2, 3]), split("a,b", ","))
```

```text
6 ["a", "b"]
```

**Packages** (141). A package is a directory with an `eb.json`, which names the packages its files need, each a
directory or a git repository and a commit:

```json
{
  "name": "house",
  "dependencies": {
    "walls": { "path": "../walls" },
    "floors": {
      "git": "https://example.com/rooms.git",
      "commit": "9fceb02d0ae598e95dc970b74767f19372d61af8",
      "dir": "floors"
    }
  }
}
```

`./eb lock` finds them and those they need, copies each to the store (`~/.cache/eb/packages`, or `$EB_PACKAGES`) under
the hash of what is in it, and writes `eb.lock`: the hash of each name, in the program and in each package. Then
`import "@walls/walls.ella"` reads that file of that package. A package's own imports have the versions it was locked
with, so two versions of one package can be in a program, each its own module. With `eb.lock` alone, `./eb fetch` gets
the same packages on another machine, and refuses one whose hash is another. Nothing is run when a package is fetched,
and a package is a library: it is given the effects it uses (§10).

`./eb vendor` copies the packages `eb.lock` names into `eb-packages/` beside it (141b). An import looks there before
the store, so a program kept with that directory builds with no network and no store; `eb lock` and `eb update` keep it
in step. `./eb outdated` lists the git packages whose branch (`"branch"`, or the repository's own) has newer commits,
with those commits and the files that differ, and `./eb update` writes the new commits into `eb.json` and locks again:
only that changes one. `./eb add . shapes https://example.com/shapes.git` puts a package into `eb.json`, by a
repository's address or a directory. There is no registry to look one up in.

`import "@std/array.eb"` reads the standard library's file, wherever the program is, and `std_dir("vendor/yyjson")` is
a directory beside it.

**Names.** A name means its innermost binder: a parameter, a block's `=`, a local `def`, a module-level definition, an
import, then the prelude's and the primitives'. A name the prelude or a module defines as a splice can't be bound as a
variable where the splice is visible: `def`, `match`, `for` and the rest are splices, and that is why the reader needs
no keyword list for statements. Names in a `.ella` file and an `.eb` file are the same names (`_` is `-`).

## 8. Derived forms

Everything a program writes beyond Core is a splice: `prelude.eb` defines the language's own, and a library may define
more (std.ella's `fmt`, `regex`, `memo` and `with_memo`). Each expands to Core while the file is built, so its meaning
is the Core it makes, and an error in its use is reported at the line that used it.

### 8.1 Blocks, `=` and `var`

A block (`%block`) is an expression: its lines run in order and its value is its last line's. `x = e` binds `x` for the
lines after it, as nested `let`s; binding a name twice in one block is an error, so `=` never changes anything. Local
`def`s in a row are one `letrec`, so they may call each other. A line that isn't the last, whose value nothing uses,
must be able to do something: a comparison, arithmetic, a constant or a name there is an error (155), as is an `if`
without an `else` whose value is used. `var x = e` declares a variable, `x = e` after it assigns it (`set!`), and
`a[i] = e` fills an array or a vector that it holds, an element or a part of it at a time (`a[i] = row`,
`a[.., j] = col`, 153b), all in the function that declares it (153): a nested function that mentions a `var`, and a
filled array used whole before its last write, are errors. Each is written away before the form is checked
(lib/vars.eb), so nothing outside the function sees a change; a kernel's are C's (§9.8). Where a `var` begins as a map
as it is written (`{}`, a map's operation, or a type `map[k, v]`), `m[k] = e` is `m = map_set(m, k, e)`, and
`m[k] += e` uses the value `m[k]` has, an error if it has none (156). A `var` at the top of a file belongs to the
file's own lines: a function of the file, a lambda or a task that mentions it is an error.

`return e` gives the nearest `def` or `fn` the value `e` at once, `return a, b` the list `[a, b]` and `return` alone
`nil` (156). `break` ends the nearest loop of the same function and `continue` its turn; a loop with accumulators keeps
the values they have. The rest of the function runs as it would have been written without them, so a loop that uses
none costs nothing more. In a kernel they are errors: C's loop ends by its test. `let*` is the S-expression form of a
block's bindings, with patterns.

```python
def hyp2(a, b):
    aa = a * a
    bb = b * b
    def even?(n): if n == 0: true else: odd?(n - 1)
    def odd?(n): if n == 0: false else: even?(n - 1)
    [aa + bb, even?(aa + bb)]
print(hyp2(3, 4))
```

```text
[25, false]
```

```scheme
(print (let* ((x 1) ((a b . rest) (list 2 3 4 5))) (list x a b rest)))
```

```text
(1 2 3 (4 5))
```

### 8.2 Patterns

A pattern may stand wherever a name is bound: `x = e` (at the top of a file too), a function's or a lambda's
parameters, `for`, and `match`. `%let-pattern` binds them; a value that doesn't match is an error at the pattern's
line, naming both.

| pattern                                     | matches                                                     |
| ------------------------------------------- | ----------------------------------------------------------- |
| `x`, `_`                                    | anything: binds `x`; ignores it                             |
| `1`, `"s"`, `'k`, `nil`, `true`             | a value equal to the literal                                |
| `[a, b]`                                    | a list of exactly two                                       |
| `[a, ..rest]`, `[a, ..]`                    | a list of at least one; `rest` the others                   |
| `[a, .., y, z]` (`%ends`)                   | a list of at least three: the first and the last two        |
| `a . b`                                     | a pair                                                      |
| `{"k": p}`, `{"k": p, ..}`, `{"k": p, ..r}` | a map with exactly these keys; at least these; `r` the rest |
| `point(a, b)`, `point(x: a)`                | a record of that case, its fields by position or name       |
| `some(v)`, `none()`                         | an option                                                   |

```python
[first, ..rest] = [1, 2, 3]
k . v = cons('a, 1)
{"name": n, ..} = {"name": "ada", "age": 36}
print(first, rest, k, v, n)
[a, b] = [1, 2, 3]
```

```text
1 [2, 3] 'a 1 ada
!! example.ella:5:1: error[no-match]: [a, b] doesn't match [1, 2, 3]
    5 | [a, b] = [1, 2, 3]
      | ^
```

### 8.3 `case` and `match`

`case e: k: body ...` compares `e` with literal keys (`eq?` on numbers, strings and symbols), `else` last. `match e:`
tries patterns in order, the first that matches winning; a clause `p if g:` is guarded, tested once `p` matches. A
value no clause matches is an error at the `match`'s line, and a `match` over a variant must cover every case unless a
clause matches anything (checked while building).

```python
def kind(c):
    case c:
        "r": "red"
        else: "other"

def describe(v):
    match v:
        0: "zero"
        [x, ..]: "a list"
        n if int?(n) and n < 0: "negative"
        _: "something else"

print(kind("r"), kind("x"), describe(0), describe(-2), describe([1]), describe("s"))
```

```text
red other zero negative a list something else
```

In S-expressions, `case` takes clauses of keys, and `match` matches records and variants by case:

```scheme
(print (case 'b ((a) 1) ((b c) 2) (else 3)))
```

```text
2
```

### 8.4 Records and variants

`record point(x: int, y: int)` declares a record type: `make_point`, `point?`, `point_x` and `point_y`, a case pattern
`point(a, b)`, fields `p.x` (`%field`) and copies `p with x: 1` (`%with`). `variant shape:` declares cases, each a
record. Field types are the checker's (`int float str sym bool any`, `list[int]` and the rest of the type language), or
another record or variant, and a record's constructor checks them when it is called (118c). A record has no `==`, hash,
order or `show` of its own (94c): `@derive(eq, hash, ord, show)` writes instances for them (`derive`, and
`typed-record`, which the reader adds after each declaration, registers the type). `@derive(random)` writes
`point_random(seed, size)` (a random point and the next seed), `point_shrink(p)` (the points a step smaller) and
`point_least()`, which a property draws and shrinks its cases with (§8.9). `@derive(json)` defines `point_json`, the
record's shape, which `json_reader` (§9.8) makes a reader of.

```python
@derive(eq, show)
record point(x: int, y: int)

variant shape:
    circle(r: int)
    rect(w: int, h: int)

def area(s):
    match s:
        circle(r): 3 * r * r
        rect(w, h): w * h

p = make_point(3, 4)
q = p with x: 10
print(p.x + p.y, q, p == make_point(3, 4), area(make_circle(2)), area(make_rect(2, 5)))
```

```text
7 point(x: 10, y: 4) true 12 10
```

### 8.5 Loops: `for` and `while`

`for p in xs: body` runs `body` for each element of the list `xs` (here `in` is part of the `for`), and is `nil`. With
accumulators, `for x in xs, a = e: body` builds a value: the body's value is the accumulator's next value, and the
loop's value the last; with several, the body gives a tuple and the loop is their list. `for a, b in xs` takes two from
each element: a key and its value where `xs` is a map, a pair's halves from `enumerate`, `zip` and `map_entries`, else
a list's elements (156). `while c, a = e: body` (`%while`) does the same with a test in place of the list. Both are
tail calls. `while` without accumulators is a kernel's loop (§9.8).

```python
for [a, b] in [[1, 2], [3, 4]]: print(a + b)
total = for x in 1..=4, acc = 0: acc + x
[n, steps] = while n > 1, n = 27, steps = 0:
    (if n % 2 == 0: n // 2 else: 3 * n + 1, steps + 1)
print(total, n, steps)
```

```text
3
7
10 1 111
```

A **comprehension** (151) is a list or a map in one expression: `[e for p in xs]` is `map`, and more clauses, each a
`for` or an `if`, nest from the left, so the last `for` turns fastest and an `if` skips what follows it.
`{k: v for p in xs}` sets each key in order, so a key's last value stays. A `p` that doesn't match an element is an
error, as in a `for`.

```python
print([x * x for x in 1..4], [[x, y] for x in 0..3 for y in 0..x if x + y > 1])
print(map_get({w: string_length(w) for w in ["a", "bcd"]}, "bcd"))
```

```text
[1, 4, 9] [[2, 0], [2, 1]]
3
```

### 8.6 Pipelines, `inspect` and `assert`

`x >>> f >>> g(a)` (`%pipe`) passes each step's value to the next: a name or lambda is called on it, a call gets it as
its last argument, and a step that mentions `it` gets it only where `it` is. `>>> f` with nothing first is a function.
`inspect` prints the value and passes it on (`%inspect`). `assert e` is an error at its line if `e` is false, showing
the two sides of a comparison. `>>>` is the loosest operator, so a pipeline in a comparison is parenthesized:
`assert (xs >>> sum) == 30`.

```python
import "lib/std.ella" sum take
xs = [1, 2, 3] >>> map(x => x * 10) >>> inspect("tens:") >>> take(it, 2)
print(xs, xs >>> sum)
assert (xs >>> sum) == 30
def wrong(): assert (xs >>> sum) == 31
print(car(try(wrong)))
assert sum(xs) == 31
```

```text
tens: [10, 20, 30]
[10, 20] 30
false
!! example.ella:7:1: error[assert]: assert failed: sum(xs) == 31: the sides are [30, 31]
    7 | assert sum(xs) == 31
      | ^^^^^^
```

### 8.7 Traits and instances

`trait name[t]: def m(x: t) -> r ...` declares a trait, its methods and their defaults (`trait-default`);
`instance name[type]: def m(x): ...` writes one, in the file that declares the trait or the type;
`instance n: name[type]:` is a named instance, given explicitly (`f[ord: n](...)`, `empty_map[h: n]`). A method finds
its instance by its first argument's type when it runs; where the checker knows the type, the call is direct. A bound
`[t: name]` on a function says `t` has an instance, and `with-bounds` passes a given one on. The prelude's traits are
`eq`, `hash`, `key` (`eq` and `hash`), `ord`, `show` and `number`, and two for what an operator does with a record:
`indexed` (`at(x, keys)`, what `x[k, ...]` is) and `dotted` (`fuse`, `fits` and `matmul`, §8.10).
[guide.md](guide.md)'s "Traits" has the rules.

```python
record version(major: int, minor: int)
instance show[version]:
    def show(v): string_append("v", show(v.major), ".", show(v.minor))

trait pretty[t]:
    def pretty(x: t) -> str
instance pretty[int]:
    def pretty(n): string_append("#", show(n))

print(make_version(1, 2), pretty(7))
```

```text
v1.2 #7
```

### 8.8 The library's splices

std.ella's splices read their argument while the file is built: `fmt("x = {x}")` checks its names and widths and builds
the string's code; `regex("^a+$")` compiles a matcher; `@memo` before a `def` keeps each call's result for the call
from outside that made it; `with_memo(f, () => e)` shares one table among `e`'s calls of `f`. The hints (123) are
splices too: `@compile` compiles a def at its first call, `@cold` never tiers it up, `@noinline` makes its callers call
it through its global, `@inline` runs a callee's body in its callers' patched code (123b), and `@pure` warns, naming
the path, when the def reaches an effect. `@static(k)` before `def f(k, x)` stages f on k, its calls running the code
generated for their k, and `@dynamic(n)` before `def f[k, n](x)` keeps n out of the code, one function generated for k
serving every n (123c). `@region` compiles a def that collects at each return and tail call (123d), and
`reserve!(b, n)` gives a builder room for n elements (`builder_growths(b)` counts how often its storage grew): both
change a cost, never a value. `@unboxed` before a record or a variant keeps its float fields as the numbers themselves,
one word each in place of three (123e); an array (§8.10) keeps its numbers so already. Compiled arithmetic and
comparisons read float fields with no box, `@unboxed` or not (123g). `kept_words(v)` is how many words `v` reaches.
Hints combine: `@inline` then `@pure` before one def, in either order, both apply (123f); `@memo`, `@static` and
`@dynamic` make the def themselves, so they go nearest it.

```python
import "lib/std.ella" fmt regex memo
x = 7
print(fmt("x = {x}, padded: [{x:3}]"))
is_word = regex("^[a-z]+$")
print(is_word("hello"), is_word("Hi"))

@memo
def fib(n): if n < 2: n else: fib(n - 1) + fib(n - 2)
print(fib(80))
```

```text
x = 7, padded: [  7]
true false
23416728348467685
```

### 8.9 Tests

`test "name": block` is a test (`(%test "name" (fn () block))`, the prelude's `test`): a statement at the top of a
file, built and checked with the program, which `./eb --test file.ella` runs where it stands, once the definitions
above it are defined, and nothing else runs. A test fails by raising an error, as a failed `assert` does; `--test`
reports each test that ran and each failure at its line, prints `tests: N passed, M failed; R ran, C cached` last, and
exits with 1 if one failed. A test that passed is kept in the generation cache (`--cache=DIR`, else `.eb-cache` in the
program's directory), keyed by its code and what it reaches, by content and not by position, and by the content of each
file it read: the next `--test` runs it again only if one of them changed. A test that reaches another effect (`print`,
the clock), or a value read from a file before it ran, runs every time.

```python
def double(x): x * 2
test "doubles": assert double(21) == 42
print(double(4))
```

```text
8
```

`property "name"(t: tree, k: int): block` is a test whose block runs on 100 cases
(`(property ("name" (t tree) (k int)) block fail)`, the prelude's `property`): each parameter drawn by its type's
`random` (`@derive(random)`, or a built-in type's: `int`, `float`, `str`, `sym`, `bool`, the sized integers, lists,
vectors, options, pairs and tuples of them), at sizes 0 to 19. A case fails if the block is false or raises an error.
The first that fails is shrunk, a parameter at a time, while a step smaller still fails, and the test fails at the
property's line naming the least case found, as code, and the case it came from. The cases come from a seed made from
the name, so a property draws the same ones every run, and one that passed is cached as a test is.

```python
@derive(random)
record span(lo: int, hi: int)
property "a span's width"(s: span): span_hi(s) - span_lo(s) <= 40
print(span_least())
```

```text
make_span(0, 0)
```

### 8.10 Arrays

lib/array.eb (139) has arrays: numbers or bools of one kind (`i64`, `f64` or `bool`), not boxed (8 bytes each, a bool
1), in any number of axes, row by row. `array([[1, 2], [3, 4]])` makes one from lists or vectors, `full(shape, x)` one
of the same element, and `elements` gives the lists back. `array_as('u8, a)` keeps `a`'s elements as another kind
(139a): `u8`, `i32` and `f32` too, which are ways to keep an element, 1 or 4 bytes each, and are computed with as
`i64`s and `f64`s. An integer that doesn't fit is an error, a float is rounded to the nearest `f32`. A `.npy` file has
any of the six.

- **Indexing.** Axes and indices count from 0. `a[i, j]` is an element, and with fewer keys, a range `lo..hi`, one with
  a step, `lo..hi by k` (139c), one with an end left out, `lo..`, `..hi` or `..` (151b), or `_` (all of an axis) a
  **view**: other strides over the same elements, no copy. `transpose`, `permute`, `broadcast` and, where the elements
  are next to each other, `reshape` are views too.
- **Shapes while a bracket is made** (139c). Where a bracket is built, `` `(fn(x): x .+ a .* b) ``, the shapes of the
  arrays put into it are known, so two that don't fit are an error there, not when it runs. What isn't known until
  then, as `x`'s shape, is still checked then.
- **Element by element.** An operator with a dot, `.+ .- .* ./ .** .% .& .| .^ .<< .>> .== .!= .< .<= .> .>=` and `.~`
  (bits, of integers: 133c), and `f.(a, b)` for any function, as in Julia. Shapes are aligned from the last axis and a
  size of 1 is stretched, as in NumPy; a number goes with any shape, and any other difference is an error naming the
  shapes, found while the file is built where the arrays are constants. An integer never meets a float, but in `./` and
  `.**`; `a .** b` of integers is exact, an error past 64 bits or with a `b` less than 0 (151b). An expression of them
  is one loop and makes one array: `dotted` hands its whole tree to the array's `dotted` instance. What is stretched
  within it is computed once. `.and`, `.or` and `.not` are for bools. In `f.(a)`, a def that computes with numbers
  alone (operators, names for values, `if`, and defs like it) becomes part of the loop; so does a function written
  there, `(x => x * k).(a)` (139b), of operators, numbers, names of numbers and calls of such defs (139c); any other
  `f` is called for each element, row by row. A large expression, and a reduction of a whole one, is computed by every
  processor, with the same result.
- **Index notation** (139a). `array(a[i, k] * v[k] for i, k)` has an element for each `i` and `k`, whose ranges are the
  axes they index: an index along axes of two sizes is an error, as is one no array has. `sum(e for k)`, and the other
  reductions, is over `k`, alone or inside: `array(sum(a[i, k] * b[k, j] for k) for i, j)`. `a[i, i]` is a diagonal,
  `a[j, i]` a transpose, and `i` itself a number. An `if` there needs brackets:
  `array((if i == j: 1 else: 0) for i, j)`. An index may have something added (139b), `a[i - 1] + a[i + 1]`: `i` then
  goes where every array has it, and the result's element 0 is for the first such `i`. In a sum of two, `a[i + k]`
  (139c), `i` goes as far as `a` has room for once something else says how far `k` does:
  `array(sum(v[i + k] * w[k] for k) for i)` is a convolution. Any other index of integers is computed, `v[ix[i]]` or
  `a[n - 1 - i]`, checked, and says nothing of how far `i` goes. `sum(a[i, k] * b[k, j] for k)` is computed as the
  matrix product, each element a sum in order.
- **Reductions.** `sum`, `product`, `least`, `greatest`, `all`, `any`, and for bits `bits_and`, `bits_or` and
  `bits_xor` (133c), take an array and give a number or a bool, or with `axis: k` an array where that axis has size 1,
  so it broadcasts against the one it came from. A sum of floats has an order of its own, the same on any machine:
  blocks of 1024 elements, each by 8 lanes, then the blocks in order.
- **`a @ b`** is the matrix product; a vector is a row on the left and a column on the right.
- **Order and parts** (139b). `sorted(a)`, `sort_order(a)` (where each was) and `cumulative_sum`, `_product`, `_least`
  and `_greatest` are along the last axis, or `axis: k`. `search_sorted(row, x)` is how many of a sorted row are less
  than `x`, and `search_after` how many aren't greater. `joined([a, b])` puts arrays one after the other along the
  first axis, or `axis: k`, and `stacked` along a new one. `with_part(a, [1..3, _], b)` is a copy of `a` with `b`, a
  number or an array, where `a[1..3, _]` is.

`==` on two arrays is one bool: the same kind, shape and elements. Arrays of one shape add and subtract, and a number
scales one, as with vectors: `a + b`, `-a`, `2 * a`. `a * b` and `a + 1` are errors that name the dotted form.

```python
import "@std/array.eb"
a = array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]])
print(shape(a), a[1, 2], a[_, 1], a[0..1, 1..3])
print(a .* 2.0 .+ array([10.0, 20.0, 30.0]))
print(sqrt.(a[0]), a .> 2.5)
print(sum(a), sum(a, axis: 0), a ./ sum(a, axis: 1))
print(a @ transpose(a), array(sum(a[i, k] * a[j, k] for k) for i, j) == a @ transpose(a))
print(array_as('u8, array([[1.5], [2.5]])), array(a[i, j] - a[i, 0] for i, j))
print(a .+ array([1.0, 2.0]))
```

```text
[2, 3] 6.0 [2.0, 5.0] [[2.0, 3.0]]
[[12.0, 24.0, 36.0], [18.0, 30.0, 42.0]]
[1.0, 1.4142135623730951, 1.7320508075688772] [[false, false, true], [true, true, true]]
21.0 [[5.0, 7.0, 9.0]] [[0.16666666666666666, 0.3333333333333333, 0.5], [0.26666666666666666, 0.3333333333333333, 0.4]]
[[14.0, 32.0], [32.0, 77.0]] true
[[1], [2]] [[0.0, 1.0, 2.0], [0.0, 1.0, 2.0]]
!! ndarray.ella:247:20: error[error]: shapes don't match: [2, 3] and [2]: from the last axis, sizes must be the same, or one of them 1
    247 |     if r == false: error(string_append("shapes don't match: ", join_text(" and ", map(shape_text, shapes)),
        |                    ^^^^^
      = called: the program at example.ella:9
```

**In a kernel** an array is a slice of its elements and a stride for each axis (lib/array-kernel.eb). `array_kernel`
makes one from its parameters' types and a function from handles to code: `(array f64 (n m))` is an array whose
elements are next to each other, `(strided f64 (n m))` a view as it is, `(out f64 (n m))` one the kernel makes. An
axis's size is a number, written into the code, or a name for one known at each call, the same for every axis of that
name. An index that a loop over an axis gives (`for-axis`, `for-inside`, `fold-axis`, `par-axis`) needs no test on any
axis of that size; `(near i -1)` is an error while the code is made unless the loop left room for it; any other index
is tested where it is used. `(array-call k c-load)` runs one on arrays, without converting them, and `(array-run k)`
says what it means.

**Files.** lib/npy.ella reads and writes NumPy's `.npy` files, as strings of bytes: `npy_array(read_file("a.npy"))` and
`write_file("a.npy", npy_bytes(a))`.

## 9. Stages

A value is known at a stage. Stage 0 is when the program runs; stage −1 is when the file is built; stage 1 is code that
stage 0 holds, to run later. A bracket moves up a stage and an escape down; the level check (11) rejects a program that
uses a value at a stage it doesn't exist at.

### 9.1 Brackets, escapes and `run`

`` `(e) `` (`code`) is the code for `e`; inside it `$e` (`esc`) evaluates `e` now and splices the code it gives;
`run(c)` runs code. A value used inside a bracket is persisted (cross-stage persistence, R5): a number, string, symbol
or boolean becomes a literal, a list or vector of them is rebuilt, and anything else is embedded by reference. `lift`
makes a value code explicitly. A module-level name inside a bracket stays a reference to it.

```python
def add_code(a, b): `($a + $b)
c = add_code(`(1), `(2))
k = 10
print(c, run(c), `(k + 1), code?(c))
```

```text
`(1 + 2) 3 `(k + 1) true
```

```scheme
(def (power n x) (if (= n 0) `1 `(* ~x ~(power (- n 1) x))))
(def c `(fn (y) ~(power 3 `y)))
(print c)
(print ((run c) 2))
```

```text
`(fn (y_1) (* y_1 (* y_1 (* y_1 1))))
8
```

An escape that isn't given code is an error, found before anything runs:

```scheme
(print `(+ 1 ~(+ 2 3)))
```

```text
!! level check failed for example.msp:
  - line 1: top-level form 1: ~ expects code, but this expression has type num
      in: ~(+ 2 3)
```

### 9.2 Code as later values

A code value stands for a value known later (43). A pure primitive given code builds code; `if`, `and`, `or` and
`match` on code generate every branch; while generating, a name bound to code is a `genlet`, placed where its uses are
(13); a value given where code is wanted is made code. While generating, an effect isn't performed: its call is
generated (R6). [surface-syntax.md](surface-syntax.md) §2 states the six rules. `genlet` names code explicitly, and
`gen-let`, `gen-fn`, `gen-app` and the other `gen-` functions build Core directly.

```python
def twice(x): x + x
print(`(fn(y): $twice(`(y))), twice(3))
```

```text
`(fn(y): y + y) 6
```

### 9.3 Staged functions

A function with a `[]` group, `def f[k](x)`, is staged: the `[]` parameters are known now and the `()` ones later. A
call `f[k](x)` with code among its `()` arguments is generated, once per distinct key `k` (a call that meets its own
key again while being generated is recursion in the generated code); `f[k]` is the generated function, compiled and
memoised; `generated(f, k)` is its code; and `f(k, x)`, the erasure, computes the same with nothing staged. A `[]`
argument that is itself code is an error ("n must be known now"). Locally, `staged-fn` makes one.

```python
def power[n](x):
    if n == 0: 1
    elif n % 2 == 0:
        half = power[n // 2](x)
        half * half
    else: x * power[n - 1](x)

print(surface_show(generated(power, 5)))
print(power[5](2), power(5, 2))
```

```text
fn(x):
    half = x * 1
    half2 = half * half
    x * (half2 * half2)
32 32
```

### 9.4 Building: stage −1 and `$`

At the top of a file, a line that is `$e` runs `e` while the file is built and is the code it returns; in any other
top-level form a `$` quotes the form (`x = $e` is ``~`(def x ~e)``), so it runs while building and the form gets its
code. `quote:` and a block is the code of the block. Stage −1 code has no effects but `read_file` of the program's own
package (26), so a build is deterministic and can be cached (`--cache=DIR`); it sees the file's imports, not its own
definitions, which exist only when it runs.

```python
import "lib/std.ella" sum
six = $lift(sum([1, 2, 3]))
c = quote:
    a = 1
    a + 1
print(six, run(c))
```

```text
6 2
```

### 9.5 The erasure

Moving every `[]` argument into the parentheses, and dropping brackets and escapes, gives the unstaged program, the
erasure (31): staging changes when work is done, never what is computed. `./eb --erase-check` compares each `run` with
its erasure, a mismatch named by the `run`'s position, and `./eb --erased` runs the whole program erased (113): right
there and wrong staged is a generator's bug. Code used as code (a kernel, `generated`) has no erasure. A binding
nothing uses is dropped from generated code, so a trap in dead code doesn't happen.

### 9.6 Splices

A splice runs while the file is built: it is given its arguments as code and returns the code that replaces the call.
`splice name(params): body` declares one (`def~` and `splice-args`); each parameter has a kind:

| kind            | the splice is given                                                     |
| --------------- | ----------------------------------------------------------------------- |
| (none), `code`  | the argument's code, built in the caller's scope                        |
| `block`         | a block's code                                                          |
| `block(x, ...)` | a function from code to code: the block, with `x` bound to its argument |
| `name`          | the name written                                                        |
| `syntax`        | the syntax closure: the source and its scope                            |
| a pattern       | `i in range(n)`: the parts of an argument of that shape                 |

The prelude's stage −1 helpers are visible to a splice's body, among them `concat`, `memq`, `assq`, `filter-list` and
`dispatch` (the function `derive` writes a method's dispatch with). A splice body follows the same rules as any code:
given code, `not test` is code and an `if` generates both branches. A syntax closure is read with `syntax_datum`
(`syntax->datum`) and `syntax-parts`, built in its own scope with `code_of` (`code-of`, `code-of-body`), made from a
name written where it was with `datum->syntax`, tested with `syntax-bound?`, and `syntax-error` reports an error at the
call's line. A block sees only the names its kind binds, so a splice's own names can't capture the caller's: splices
are hygienic. In S-expressions, `(def~ (name . params) body)` defines a splice given syntax closures, and
`(def~ name e)` a stage −1 value.

```python
splice unless(c, body: block):
    if not c: body else: nil

splice repeat(i in range(n), body: block(i)):
    quote:
        def go(k): if k < $n: do($body(`(k)), go(k + 1)) else: nil
        go(0)

unless 1 > 2: print("one isn't more than two")
repeat j in range(2): print("j =", j)
```

```text
one isn't more than two
j = 0
j = 1
```

```scheme
(def~ (swap-args f a b) `(~(code-of f) ~(code-of b) ~(code-of a)))
(def~ (show-source e) `(print ~(lift (show (syntax->datum e))) "is" ~(code-of e)))
(print (swap-args - 1 10))
(show-source (* 6 7))
```

```text
9
(* 6 7) is 42
```

### 9.7 Decorators

`@d(a)` on the line before a declaration of `x` is the declaration, then the splice call `d(a, x)`; before a `def`, it
is `d(a, def ...)`, and the code the splice returns is defined in the def's place (98). `derive` and `memo` are used
so.

### 9.8 Kernels

Code given to `offshore` (or `kernel`, or a library such as [lib/c.eb](../lib/c.eb)) is compiled to C by cgen, where
Core's `set!` and `while` exist: `var x = e` declares a variable a kernel assigns, `while c: body` loops, integers are
`i64` (their `+ - *` trap on overflow, and `+% -% *%` wrap), sized integers (`u8` ... `i32`, `u64`) are storage
narrowed with `as-u8` ... (`as-t` traps when a value doesn't fit) or `wrap-u8` ... (`wrap-t` wraps), a slice is a
vector the kernel reads and writes in place (`inout`), and proofs remove bounds checks (`index-proof`, `trust-index`,
`unchecked-ref`, which only the standard library may name). A sized integer is an operand wherever an `i64` is, and the
bit operators are C's, on words of 64 bits. A vector that the code holds as a constant (`~(lift v)`) is a
`static const` table in the C (133a): of integers, floats or bools, or (133b) of strings, or of a record whose fields
are these; `equal?` compares strings. A function within a kernel takes its parameters' types from its first call, and
one called with integers of different types takes `i64`s (133b). The experiments that define kernels are 20, 27, 36–42,
48, 79 and 81; [examples/07-proofs.ella](../examples/07-proofs.ella) is one in the surface syntax.

`c-import` reads a C function's contract (131): the ACSL comment before its declaration, or, for `<ctype.h>`, the one
in runtime/contracts/. A `requires` on one integer parameter that is a union of ranges is checked at stage 0. The
function is graded when it is imported:

- verified: the header has the body and Frama-C's WP proves it;
- tested: there is no body, and a harness made from the contract fuzzes it under ASan and UBSan. A counterexample is an
  error at the import;
- trusted: otherwise.

The verdict is cached by the digest of the header's preprocessed text. `(c-contract f)`, `(c-grade f)` and
`(c-grade-reason f)` read the result. `(c-needs grade f)` refuses a function graded below `grade`;
`(c-needs 'trusted f)` accepts any.

Since 131a every `requires` C can express is checked: at stage 0 in the glue before the call, and in a debug kernel
through `msp_c_req_NAME`, a wrapper that also carries the contract for WP. `(c-index f args vs g)` gives code for
`(let j (f ...) ~(g p))`, where `p` is a proof that `j` indexes `vs`. The proof comes from an
`ensures L <= \result <= H` on two of `f`'s parameters; `c-index` passes them `0` and `(- (vector-length vs) 1)`, and
`args` are the rest. It requires `f` to be verified. `(c-index-trusting trust-index f args vs g)` takes a lesser grade
on trust, and the proof is trusted. The fuzzer draws arrays of 64 for `access` parameters.

`c-import` also reads what a header says a function does (130), from the declarations `cc -E -dD` shows:
`(c-attributes f)` is the list of claims it kept: `(const)`, `(pure)`, `(nonnull k ...)`, `(returns_nonnull)`,
`(noreturn)`, `(warn_unused_result)`, `(malloc)` and `(access read_only p n)`. For an `access read_only` parameter with
a count, the parameter is a `(slice t)`, or a `str` for `char`s, and the count is the number of elements. A kernel
passes the slice's pointer, and stage 0 copies a vector into C. A name that is an object-like `#define` gives its
integer, float or string. A claim is trusted as `trust-index` is: stage 0 checks a count past its slice and a null
`nonnull` pointer at each call, and a kernel checks them only in a debug build. `(c-fold f args)` gives code for the
call `(f args ...)`, computed while generating if `f` claims `const` and every argument is constant.

Since 130a, an `access write_only` or `read_write` parameter is an `(inout (slice t))`. A kernel passes an `inout`
slice to it, and stage 0 passes a builder, whose elements C's writes go back into; `void *` and `char *` are bytes. In
a kernel's `while` loop, a `const` call whose arguments the loop doesn't change is made once each time the loop is
entered, at its first use. So is a `pure` one when the loop writes no memory. A kernel that discards a
`warn_unused_result` result is refused. A null `returns_nonnull` result is an error at stage 0 and traps in a debug
kernel. `(c-closer f)` names the function that `malloc(dealloc, k)` says frees `f`'s result, and `with-resource`
refuses to close with a different C function.

A C function `c-import` reads may take and return pointers, `ptr`: an address, which a program holds as an integer and
never follows (129), at stage 0 and in a kernel too, where it is an `i64` cast through `intptr_t` at the C call (129b).
A `void` result is a kernel's only refusal. lib/c.eb's `(with-resource open close body)` scopes such an object as a
builder is scoped: `open()` makes it, `body` is given a handle, in an arena of its own, and `close` frees it when
`body` returns or fails. `(resource-address h)` is the address, refused once the scope has ended, and a result that
reaches the handle is refused. With `EB_FOREIGN_CHECK=1` in the environment, each string C is handed is a copy in pages
of its own, unmapped when the call returns, so C that keeps the pointer faults when it uses it. The deep walk for an
escaping handle is a warm-up check (120c): `(warming-up?)` is true where the evaluator runs code and false in compiled
code, so it runs only while `with-resource` is interpreted.

Two more claims are checked while a program warms up (120g), at calls the evaluator makes and never at compiled code's.
A `pure` or `const` function is called twice at its 1st, 2nd, 4th, 8th ... call, and different results are an error. A
parameter or result that points to a struct with a flexible array marked `__counted_by(n)` is listed as
`(counted_by k type array n)`, `k` 0 for the result. If the object came from a function whose header says
`malloc(dealloc, k)`, its count must fit the size malloc gave it, when it is made and after each call it is passed to.
malloc rounds sizes up by at most 24 bytes, so a count too large by less than that is not found.

`(c-load k)` builds a kernel for the machine it runs on (135): `-O3 -march=native`, and before each counted loop it can
rewrite, blocks of 1024 iterations that `cc` can vectorize. A block computes wrapping and checks that its values are
too small for any sum or product in it to overflow; the first block that isn't so, and the rest, go through the checked
loop. Answers and traps are those of the plain C, bit for bit. Such a loop has counters that step by 1, integer
accumulators that add terms or keep the least or the greatest, and stores to slices that it reads, if at all, at the
index it stores to. A filter's sum is one (135a), an `if` in it computed both ways, and so are `/` and `%` by a
constant, a store through `as-u8` and the other sized integers, checked for a block at once, and an index `i * w + j`
whose `i * w` stays the same. What needs at most 31 bits is computed in 32: a `u8` dot product has lanes of 32 bits.
After a block fails, the checked loop does the next 1024 iterations and blocks are tried again, after twice as many
each time. A block also takes (135b) a float's least or greatest (a NaN, or zeros of both signs, end it), `float->int`
whose results fit 32 bits, `floor`, `sqrt` and the like, a store under an `if`, and a gather,
`(vector-ref a (vector-ref ix i))`, whose indices are checked for the block at once. A float's sum keeps the checked
loop, since lanes add in another order, unless the program asks: `(c-load (kernel-any-order k))` is `k` with its
floats' sums added in any order. A loop that stores its running sum keeps only the checked loop. `(kernel-fast k)` is
the kernel with that C, for `kernel-source`, `c-time` and `c-emit`; its `kernel-report` counts the loops with blocks as
`block-loops`. `(c-load k 'plain)` loads the kernel's own C at `-O2`, and `(c-load k 'check-proofs)` that C with its
proofs checked. `c-compile` and `c-time` use the machine's flags for C with the line `/* msp: native */`; `c-emit` and
`eb build` write no such line.

An `f32` is a kind of element, not of number (136a): a kernel's `(slice f32)` is read as `f64`s, computed with as
`f64`s, and written with what is an `f32` already: `(as-f32 x)`, the nearest one, an element of an `f32` slice, or a
number written there that is one. So the C and `run` give the same bits.

Vectors written by the program are [lib/vec.eb](../lib/vec.eb)'s (136): `(vec t n)` is the operations on `n` lanes (2,
4, 8 or 16) of `i64` or `f64`, or (136a) on 4, 8, 16 or 32 of `i32`, `f32` or `u8`, and each, such as `(vec-add v a b)`
or `(vec-load v xs i)`, takes code and returns code. In a kernel a vector is GCC's and Clang's `vector_size`, and under
`run` a vector of `n` elements, with the same bits. `i64` lanes wrap. `(vec-sum v a)` adds the lanes in order, so a sum
by lanes is a different function from a sum in order, and the program picks. `(vec-fold v u vs zero f finish)` writes
the loop, with `u` accumulators and proved loads, and `finish` the rest after it. `(vec-load-as v t xs i)` widens
elements of a narrower `t` to `v`'s lanes and `(vec-store-as! v t xs i a)` keeps the low bits of each, or its nearest
`f32`; `(vec-load-first v xs i m)` and `(vec-store-first! v xs i m a)` are of the first `m` lanes, the others 0 or left
alone, for a loop's remainder. `i32` and `u8` lanes wrap, as `i64`'s do. `(c-inline name params result text f)` makes a
C function from its definition's text, with `f` its meaning at stage 0. That the two agree is for a test to show.

[lib/intrinsics.eb](../lib/intrinsics.eb) has instructions those can't say (137): `(vec-fma v a b c)`, rounded once,
`(vec-hadd v a b)`, `(vec-gather v xs k)`, whose indices are checked, and `(vec-signs v a)`. Their C uses the
instruction where the compiler's flags have it and computes the same bits otherwise. Any other is imported (137a):
`c-import` reads an instruction's declaration from `<immintrin.h>`, `__m256i` as `(vec i64 4)` and `__m256d` as
`(vec f64 4)`, and `(intrinsic cf flag params result f)` is a function of a list of code, its lanes as `params` and
`result` say, `f` its meaning on vectors at stage 0, and `flag` the macro the compiler defines where the machine has it
(`"__AVX2__"`); C built without it doesn't compile. An instruction that is a macro, since one of its arguments must be
a constant, has no declaration to read: `(intrinsic-of name header flag params result f)` (137b) is given its types,
and is a function of the constant, 0 to 255, that gives the function of code; `(f k)` is its meaning.
`(vec-difference c-load v f columns)` is the first lane where the C and the stage-0 meaning of `f` differ, or `#f`: a
test for one made with `c-inline`.

A loop whose iterations are independent runs over the machine's processors (138), with
[lib/parallel.eb](../lib/parallel.eb): ``(par-for n grain (fn (i) `(vector-set! out ~i ...)))`` is code for one. A
thread takes `grain` iterations first, and then (138b) as many as would take it about 25 microseconds at the speed of
its last ones, fewer near the end, so iterations may cost unevenly and processors differ. The iterations may write an
`inout` slice at `i + c`, or at `i * w + j` with `j` a loop's within `0 .. w`, `c` and `w` the same for all; a loop
where one iteration may touch what another writes is refused while the kernel is made, as is one that calls a C
function not claimed `const` or `pure`. A reduction is `(par-blocks n block zero f join)`,
`(par-fold n block zero step join)` or `(par-sum xs block)`: each block of `block` indices has its result, and they are
joined in order, so a float's sum depends on `block` and not on the number of threads. Under `run` and in a plain
kernel these are loops in order; `c-load` uses a thread per processor, or `EB_THREADS` of them, kept between loops
(138a): they wait a little for the next one before they sleep, so a loop of 10 microseconds is worth dividing, and none
is used if one grain covers it. C on its own (`c-emit`, `eb build` and the C `tune` times) has the same threads on
Linux, so a grain can be chosen by `tune`. The answers are the same, and so are the traps: the one told is the first in
order. In an iteration, a loop over a row, `i * w + j`, has 135's blocks, and [lib/vec.eb](../lib/vec.eb)'s loads and
stores count for the elements they touch.

A kernel's variant can be chosen by timing it (134). With [lib/tune.eb](../lib/tune.eb),
`(tuner dir c-compile c-exec read-file write-file)` holds the effects it needs and the directory choices are kept in,
and `(tune t kernels setup call)` is the index of the fastest of `kernels` on this machine: `setup` is C that makes the
input, and `call` a function from a kernel's name to the C that calls it. The choice is timed again when a kernel, the
input, the processor or the C compiler changes.

These libraries reach C libraries this way (132, 132a). They name no effect: the program hands them its `c_compile` and
`c_call`.

- [lib/json.eb](../lib/json.eb): `json_parse(s)` and `json_write(v)` are written in eb. An object is a map, an array a
  list, `null` the symbol `null`, and an integer may have any size. `c = json_c(dir, c_compile, c_call)` builds yyjson
  from `dir` (`std_dir("vendor/yyjson")`), or is `false`. `json_parse_with(c, s)` parses by it, and
  `json_reader(c, point_json)` is a function from text to a `point`, compiled for the shape; `json_list_of(point_json)`
  is the shape of a list of them. A key the record has no field for is passed over; a missing one is an error, or
  `none()` for an `option` field. `json_writer(point_json)` is a function from a `point` to its text. A variant's case
  is the object of its fields and `"type"`, the case's name (`@derive(json)`), which no field may be called;
  `@derive(json("kind"))` names it by another key, and `json_keyed(event_json, 'event, "op")` is a shape as
  `event_json` that does (132b).
- [lib/compress.eb](../lib/compress.eb): `zlib_compress(c, s, level)` and `zlib_decompress(c, s, max)`, with
  `c = zlib_c(c_compile, c_call)`, and the same for `zstd`. `max` bounds the bytes that come out.

- [lib/sqlite.ella](../lib/sqlite.ella): `lite = sqlite(c_compile, c_call)`, then `with_database(lite, path, body)`
  calls `body(db)` and closes the database after it. `run_sql`, `query_sql`, `run_many`, `describe_sql` and
  `in_transaction` take `db`; a row is a vector, null the symbol `null`. `sql(schema, q)` is a function `(db, ...)` of
  the query's `?`s, checked while the program is built against `schema`, `create table` statements or a `.sql` file: a
  table or column it hasn't, or values that don't match in number, are errors at the call. `sql_as(schema, q, r)` gives
  records `r`, each field the column of its name. The checker, [lib/sql.eb](../lib/sql.eb), takes `select`, `insert`,
  `update` and `delete`, with `with`, windows and `on conflict` (whose columns must have a unique constraint),
  `values`, `create view`, `create table ... as` and `pragma` (132b), every join, row values (`(a, b) in (...)`,
  `set (a, b) = ...`) and a schema's triggers (132c); not `*` over a right or full join together with a join in
  parentheses that shares names, where SQLite repeats columns: name them. `sql_fold(schema, q)` is a function
  `(db, ..., zero, f)` that folds `f(acc, row)` over the rows, read from the open statement 64 at a time, so a result
  of any size takes constant memory; `fold_sql(db, text, args, zero, f)` is the same unchecked, and
  `with_rows(db, text, args, body)` calls `body(next)`, `next()` a row as `some(row)`, or `none()` after the last. A
  blob is a record `make_blob(bytes)`, bound and returned as one, since a string is SQLite's text.
- [lib/pcre.eb](../lib/pcre.eb): `pcre_match?(c, p, how, s)`, `pcre_find`, `pcre_all`, `pcre_replace` and `pcre_group`,
  by PCRE2, for a pattern made while the program runs, or one with what lib/regex.eb's don't have. One that backtracks
  past PCRE2's limit is an error.
- [lib/utf8proc.eb](../lib/utf8proc.eb): `utf8proc_map(c, form, s)`, `form` one of `'nfc`, `'nfd`, `'nfkc`, `'nfkd` and
  `'fold`.
- [lib/crypto.eb](../lib/crypto.eb): libsodium's `sha256`, `blake2b`, `random_bytes`, `seal` and `unseal`, `sign` and
  `signed?`, `password_hash` and `password_ok?`. `with_sealing(c, key, body)` calls `body(header, seal)`, where
  `seal(s, last)` seals a piece of a stream, and `with_unsealing(c, key, header, body)` calls `body(unseal)`:
  `unseal(piece)` is `#(s last)`, or `false` for a piece changed, missing or out of order. `exchange_keys(c)` is a
  party's `#(public secret)`, and `session_keys(c, side, mine, theirs)`, `side` `'client` or `'server`, the two keys it
  shares with the other, `#(receiving sending)` (132b).
- [lib/hash.eb](../lib/hash.eb): `xxhash(s, seed)`, XXH64 in eb, which code being generated can call, and
  `xxhash_with(c, s, seed)`, the machine's libxxhash.

With `c` `false`, or for text the C library refuses, the reference in eb does the work, so values and errors are the
same; zstd, SQLite, PCRE2, utf8proc and libsodium have no reference, and their `..._c` is `false` where the library is
missing.

`./eb --sanitize file` runs a program with the C it builds (glue, kernels, `c-inline` functions and, since 132b, the
functions it compiles) under the address and undefined-behaviour sanitizers: the first error they find is told, with
where, and ends the run.

## 10. Effects and capabilities

An effect is a primitive that acts on the world. Only the program's own stage-0 code, the file `./eb` was given, can
name one (26): a library that names one is an error where it is imported, so a library is given the effects it uses as
arguments (and a test can give it a fake). Stage −1 code (a splice's body, a `$`) has none but `read_file` of the
program's package. While generating code, an effect is generated, not performed (R6). The effects, from builtins.eb:

| effect                                                                                                                            | what it does                                                                                                                                                                    |
| --------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `print`                                                                                                                           | prints its arguments, separated by spaces, and a newline                                                                                                                        |
| `read-file`, `write-file`, `list-dir`                                                                                             | a file's bytes; write a file; a directory's names, sorted                                                                                                                       |
| `read-line`, `read-stdin`                                                                                                         | `some(line)` of stdin or `none()` at its end; the rest of stdin                                                                                                                 |
| `command-line`, `env-var`, `exit`                                                                                                 | the arguments after the file; `some(value)` or `none()`; end, with a status                                                                                                     |
| `run-process`                                                                                                                     | `run_process([prog, arg ...], input)`: `(status . output)`                                                                                                                      |
| `tcp-listen`, `tcp-connect`                                                                                                       | `tcp_listen(host, port)`, `tcp_connect(host, port)`: a socket, a number, for lib/tasks.ella's `listen` and `connect` (140b)                                                     |
| `clock-ns`, `wall-time`, `time-per-call`, `bench`                                                                                 | the clocks                                                                                                                                                                      |
| `load`, `check`, `compiled?`, `compiling?`, `patched?`, `tier-stats`                                                              | load a module at run time; type-check a source; ask the tier (`patched?` and `tier-stats`: 122's copy-and-patch tier, and the counts and nanoseconds of patching and compiling) |
| `trust-index`                                                                                                                     | an index proof, trusted (42)                                                                                                                                                    |
| `c-compile`, `c-exe`, `c-exec`, `c-run`, `c-load`, `c-call`, `c-import`, `c-write`, `c-emit`, `c-debug`, `c-time`, `c-hosted-run` | compile and run C (20, 27, 41, 62)                                                                                                                                              |
| `hosted-exe`, `hosted-heap`, `hosted-load`, `eb-build`                                                                            | build programs with the hosted tier; the native program builds itself                                                                                                           |
| `image-save`, `image-load`                                                                                                        | write and read an image of values (32)                                                                                                                                          |
| `allocs`, `steps`, `words`, `regions`, `live-peak`, `trace-regions`, `dump-trace`, `par-stats`, `module-instances`, `%quiet`      | the implementation's meters (21, 33, 34)                                                                                                                                        |

```python
args = command_line()
print(args, env_var("NO_SUCH_VARIABLE_HERE"))
r = run_process(["echo", "hi"], "")
print(r)
```

```text
[] none()
0 . "hi\n"
```

A library may not name an effect:

```python
import "lib/std.ella" sum
x = $print("while building")
```

```text
!! example.ella:2:6: error[effect]: print is an effect, and stage -1 code has none: a build must be deterministic (read-file reads only the package)
    2 | x = $print("while building")
      |      ^^^^^
```

**Tasks** (140, lib/tasks.ella) take turns on one processor. `tasks(f)` calls `f` with a scope, in which `spawn(s, g)`
starts `g()` as a task; it returns `f`'s value once every task of the scope is done, so none outlives it. A task runs
until it waits, and then the one that has been ready the longest goes on, so a program's order is the same each time.
It waits for a task's value (`wait(t)`), for a channel (`channel(n)` holds up to `n` messages: `send(c, x)` waits while
it is full, and `receive(c)` is `some(x)`, or `none()` once `close(c)` was called and nothing is left), for a time
(`sleep(ms)`), for a line, a program or a connection, given the effect (`next_line(read_line)`,
`run(run_process, cmd, input)`), or to let others go (`yield_now()`).

```python
import "@std/tasks.ella"
def numbers(c, n):
    for i in 0..n: send(c, i * i)
    close(c)
print(tasks(fn(s):
    c = channel(2)
    spawn(s, () => numbers(c, 5))
    receive_all((sum, x) => sum + x, 0, c)))
```

```text
30
```

A task that computes is interrupted, within a few milliseconds, when a time, a line, a program or a connection another
waits for has come (140b), and goes on after that one. Where nothing from outside is waited for, nothing is, and the
order is the same each time. A kernel, a single primitive (as a sort), and a run under `--record`, `--replay` or
`--debug` aren't interrupted.

`apart(s, f)` starts a task whose `f()` runs in a process of its own, on another processor: `f` sees the values there
are, has no effects, and its value comes back as a copy, which can't hold a builder. TCP connections are `listen` and
`connect`, given the program's effects, then `accept`, `read_from`, `write_to` and `hang_up`:

```python
import "@std/tasks.ella"
def echo(c):
    text = read_from(c)                  # some bytes, or "" once the other side has hung up
    if text == "": hang_up(c)
    else:
        write_to(c, text)
        echo(c)
print(tasks(fn(s):
    l = listen(tcp_listen, "127.0.0.1", 0)
    port = port_of(l)                    # 0 asked for any that is free
    spawn(s, () => echo(accept(l)))
    c = connect(tcp_connect, "127.0.0.1", port)
    write_to(c, "hello")
    answer = read_from(c)
    hang_up(c)
    hang_up(l)
    [answer, wait(apart(s, () => 6 * 7))]))
```

```text
["hello", 42]
```

The first task to fail stops the others of its scope: an error is raised in each where it waits or is interrupted, and
then the scope raises the first one's. When every task waits for another, that is an error too. A task may read any
value there was before it, and send any but a builder, which is the task's that made it. Under `--replay` what came
from outside comes in the order it did.

**Privileged names** (28) are what only the standard library (lib/ and the prelude) may name, as only Rust's std may
use `unsafe`: `index-proof`, `unchecked-add`, `unchecked-ref` and `unchecked-set!`, and the copy-and-patch tier's
`c-patch` and `c-patch-count` (122), which make and count machine code. The evaluator's interface to the implementation
(builtins.eb's `eval-prims`, all named `%...`) is privileged too.

## 11. Values and their operations

| value          | written                                     | tested with                 |
| -------------- | ------------------------------------------- | --------------------------- |
| integer        | `42`, `-7`: any size, a bignum past 64 bits | `int?`, `num?`              |
| float          | `1.5`, `2.5e-3`: IEEE double                | `float?`, `num?`            |
| boolean        | `true`, `false` (`#t`, `#f`)                |                             |
| string         | `"text"`: bytes                             | `str?`                      |
| symbol         | `'oslo`                                     | `sym?`                      |
| the empty list | `nil`                                       | `null?`                     |
| pair, list     | `a . b`, `[1, 2]`                           | `pair?`                     |
| vector         | `vector(1, 2)`                              | `vector?`                   |
| map            | `{"a": 1}`, `empty_map`                     | `map?`                      |
| record         | `make_point(1, 2)`                          | `record?`, `point?`         |
| array          | `array([1, 2])` (§8.10)                     | `ndarray?`                  |
| function       | `fn(x): e`, `x => e`, `(+)`                 |                             |
| code           | `` `(e) ``                                  | `code?`                     |
| syntax closure | a splice's `syntax` parameter               | `syntax?`                   |
| builder        | `transient(v)`, `string_builder()`          | `transient?`                |
| option         | `some(v)`, `none()`                         | `option?`, `some?`, `none?` |
| key proof      | `keys_of(m)`, `key_in(m, k)`                | `key-proof?`                |
| index proof    | the standard library's (28)                 | `proof?`                    |

Values are immutable: an operation returns a new value. The one exception is a **builder**: `transient(v)` makes a
mutable copy of a vector, map or string, `push!`, `map-set!`, `map-remove!` and `vector-set!` change it, and `freeze!`
makes it an ordinary value again. A builder is written only in the arena it was made in, each top-level form or
`with-arena` (49). Integers and floats never mix: `1 + 1.5` is an error. **Equality**: `==` (`equal?`) compares
structurally (a record by its `eq` instance), `eq?` compares identity (and small values: numbers, symbols, booleans),
and `=` is numeric; an integer is never `==` a float, and where both types are known the type check says so (147).
**Division**: `/` makes a float and `//` an integer, rounding down as `%` does; each takes integers, floats or one of
each. A quotient of integers is the float nearest the exact one, or an error past the largest. `x / 0` and `x // 0` are
errors, but a float's `/` is IEEE's: `1.0 / 0.0` is an infinity. **Powers**: `a ** b` of integers is exact, of any
size, and an error if `b` is below 0; with a float in it, it is `pow` of the two as floats. **Membership**: `x in xs`
is true if an element of the list or vector `xs` is `==` to `x`, if `x` is a key of the map or set `xs`, or if the
string `x` occurs in the string `xs`. In S-expressions these are `float-div` and `//`; their `/` is of two integers,
rounding down, or of two floats.

```python
print([1, [2]] == [1, [2]], eq?('a, 'a), 7 / 2, 7 // 2, -7 // 2, -7 % 2, 7.5 // 2)
print(foldl((a, b) => a * b, 1, 1..=25), 2.0 * 1.5)
```

```text
true true 3.5 3 -4 1 3
15511210043330985984000000 3.0
```

The operations, by what they work on. Each is a primitive of builtins.eb (`prims`, typed in its `types`), or a function
base.eb or the prelude defines.

| on                               | operations                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| numbers                          | `+ - * ** /` (of integers it rounds down), `//` and `float-div` (`.ella`'s `//` and `/`), `mod` (`%`), `+% -% *%` (wrapping), `negate`, `< <= > >= =`, `compare`                                                                                                                                                                                                                                                                                                                                                                |
| floats                           | `sqrt exp log sin cos tan atan atan2 pow floor ceiling truncate round`, `int->float float->int`, `float->string string->float`                                                                                                                                                                                                                                                                                                                                                                                                  |
| words of 64 bits                 | `bit-and bit-or bit-xor bit-not`, `bit-shl bit-shr` (0 comes in), `bit-sar` (the sign does), a shift by 0 to 63; `bit-count`, `leading-zeros`, `trailing-zeros` (both 64 of 0); `unsigned-less unsigned-div unsigned-mod`: an integer past 64 bits is an error                                                                                                                                                                                                                                                                  |
| sized integers                   | `as-i8 as-i16 as-i32 as-u8 as-u16 as-u32 as-u64` (trap if it doesn't fit), `wrap-i8 wrap-i16 wrap-i32 wrap-u8 wrap-u16 wrap-u32`                                                                                                                                                                                                                                                                                                                                                                                                |
| any value                        | `eq? equal? not in hash show print error try`, `int? float? num? str? sym? pair? null? vector? map? record? code?`                                                                                                                                                                                                                                                                                                                                                                                                              |
| pairs and lists                  | `cons car cdr list cadr cddr caddr cadddr`, `map foldl foldr length nth range append assoc lookup apply`, `list-drop list-length` (a packed list's jump, 126), `int-range` (145), `range-by range-through range-steps` (`a..b by c`, 139c)                                                                                                                                                                                                                                                                                      |
| strings                          | `string-length string-ref substring string-append string-concat string-find string`, `symbol->string string->symbol symbol-append`                                                                                                                                                                                                                                                                                                                                                                                              |
| vectors                          | `vector vector-ref vector-length vector-set list->vector vector->list`                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| maps                             | `empty-map map-get map-set map-has? map-remove map-size map-keys`, `map-keyed map-key-instance`, `index`                                                                                                                                                                                                                                                                                                                                                                                                                        |
| builders                         | `transient transient? push! freeze! map-set! map-remove! vector-set! with-builder builder-arena builder-arena! builder-info with-arena reserve! builder-growths`                                                                                                                                                                                                                                                                                                                                                                |
| options and keys                 | `some none some? none? option? some-value value-or`, `key-in keys-of key key-proof?`                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| records                          | `make-record record-get record-tag record-fields record? record-of? record-in? declared declared-records declared-here?`                                                                                                                                                                                                                                                                                                                                                                                                        |
| traits and instances             | `declare-trait! declare-instance! declare-instance-taker! instance-declared? instance-method instance-method-of instance? instance-trait instance-in make-instance inst-fn inst-fn0 value-kind in-syms? zero one number-int-instance number-float-instance with-instance apply-with-instances take-instances instance-lookups`                                                                                                                                                                                                  |
| types                            | `typed-value typed-entry declare-typed! declare-bounded! bounded-of check`                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| random values and properties     | `%random-next %random-below %random-in %random-int %random-float %random-bool %random-sym %random-str %random-list %random-vector %random-option %random-pair %shrink-int %shrink-float %shrink-str %shrink-list %shrink-option %shrink-pair %shrink-fields %each-shrunk %each-shrunk-by %each-dropped %take %drop %distinct %in? %same?`: what `@derive(random)` writes calls (112); `%property %seed-of %draw %fails %first-line %without %shrink-case %candidates %first-failing %why %shown`: what a `property` runs (§8.9) |
| code                             | `code? lift genlet mkgenlet run generated staged-fn same-code? code-const? code-value code-report code-authority source-code surface-show spelled content-hash content-digest qualified-name`, `gen-and gen-app gen-cond gen-def gen-do gen-fn gen-global gen-let gen-or`                                                                                                                                                                                                                                                       |
| syntax                           | `code-of code-of-body syntax-parts syntax->datum datum->syntax syntax-bound? syntax-error syntax? splice-generate block-fn`                                                                                                                                                                                                                                                                                                                                                                                                     |
| arrays                           | `dotted-call dotted-held dotted-instance matmul index-span index-steps`, `var-array  var-array-at var-array-at2 var-array-put! var-array-put2! var-array-done var-array-shell var-array-length` (what `a[i] = x` becomes), `array-fuse array-reduce array-matmul array-pack array-item array-take array-put array-order array-scan array-search function-tree`: what lib/array.eb is made of (§8.10)                                                                                                                            |
| tasks                            | `task-run task-running? task-group task-spawn task-poller task-cancel task-join task-value task-yield task-channel task-send task-receive task-close task-poll task-wake! task-sleep task-input task-process task-process-wait task-process-read task-process-end task-apart task-apart-value task-fork`, `tcp-wait tcp-accept tcp-read tcp-write tcp-port tcp-close` (140b): what lib/tasks.ella is made of (§10), privileged                                                                                                  |
| packages                         | `stdlib-dir`: the directory the standard library's `lib` is in (`std_dir`, §7)                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| proofs                           | `index-proof proof? proof-for? proof-index proof-lo proof-hi proof-vectors proof-trusted? trust-index unchecked-ref unchecked-add unchecked-set!`                                                                                                                                                                                                                                                                                                                                                                               |
| kernels and C                    | `offshore kernel c-prelude c-temp-path c-exit c-fork-join c-hosted-call c-hosted-stats c-image-dump c-image-load c-snapshot hosted-c host-fn? par-map`                                                                                                                                                                                                                                                                                                                                                                          |
| images                           | `image-save image-load image-info`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| the implementation's instruments | `warming-up? hint! record-unbox! kept-words ticks tick! stop-at! exec-self call-note form-note! form-tail! heap-objects heap-reach object-words map-words program-state scope-check with-locus with-locus-rec trace-floor! trace-id trace-mark trace-reach`: what the experiments measure the implementation with                                                                                                                                                                                                               |

`apply(f, xs)` calls `f` on a list of arguments; `assoc(k, pairs)` is the first `(k . v)` whose key is `eq?` to `k`, or
`#f`, and `lookup(k, pairs)` its `v`, an error if there is none; `bench(label, thunk)` prints what a thunk returns with
its cost, steps or time. std.ella's functions (`filter`, `sort`, `split`, sets, queues, heaps, grids, ...) are a
library, listed in [std.md](std.md), its reference, and in [guide.md](guide.md).

## 12. Types

Annotations are optional, and code without them means what it did. `def f[t](x: t, n: int) -> list[t]: e` types a
function, `x: int = e` a binding; the types are `int float str sym bool nil any`, `list[t]`, `vector[t]`, `map[k, v]`
(`map[k, v, h]` with a key instance), `set[t]`, `option[t]`, tuples `[a, b]`, pairs `a . b`, functions `(a, b) -> r`, a
record's or variant's name, unions `int | str`, a symbol's or a bool's literal type (`'north | 'south`, `true`), and
type parameters, bounded by traits (`[t: ord]`). The checker (90, 118a, [lib/types.eb](../lib/types.eb)) runs while the
file is built, and its errors stop the program before it runs; an annotated function also checks its arguments when it
is called, so untyped code passing the wrong value fails there, and a record's constructor checks its fields
(`make_point: x is an int, got "one"`). A record's or variant's name is its declaration: two modules' `point`s are two
types, and the error says so when their names agree (`got #<point 0 0> (another module's point)`). `unchecked(e)` skips
the build's checks for `e`; `./eb --check-inferred` adds, where each unannotated def is called, a check of the result
the checker inferred (118c). [types.md](types.md) is the design.

Code without annotations is checked too (118a): the checker infers what each def returns, its parameters `any`, and
reports a use only where it can never succeed ([staged-types.md](staged-types.md) §2). An inferred union fits where a
member does, a written one where every member does; a test (`int?(x)`, `x == 'north`, a pattern) narrows the variable
in its branches, and a branch that can't run is not checked. A condition must be able to be a bool, and a `match` over
an annotated union of literals must take every one.

```python
def first[t](xs: list[t]) -> t: car(xs)
def area([w, h]: [int, int]) -> int: w * h
print(first([5, 6]), area([2, 3]))
print(area(["2", 3]))
```

```text
!! example.ella:4:12: error[type]: area's argument 1 is a [int, int], but this is a [str, int]
    4 | print(area(["2", 3]))
      |            ^
```

```python
def parse(s): if s == "": none() else: some(string_length(s))
print(parse("ab") + 1)
```

```text
!! example.ella:2:7: error[type]: + wants a number, but this is an option[any]
    2 | print(parse("ab") + 1)
      |       ^^^^^
      = hint: m[k] on a map is an option, some(v) or none(): value_or(m[k], default), match it, or map_get(m, k, default)
```

## 13. Errors

An error stops the program and its status is 1. In a `.ella` file it is printed at its line and column,
`!! file:line:column: error[code]: message`, then the line and a caret under what is wrong, and a hint where the slip
is a known one; the codes are the guide's (docs/guide.md, "Errors"). A value in the message is written as the file
would write it, a splice's error is at its call, and `./eb -v` adds every position the error names. An S-expression
program's error is printed as `!! Kind: message` and where it was. There are three times one can happen:

- **Reading**: the text isn't the grammar (`expected an expression, at the end of the line`, a tab, an unclosed
  bracket, at its opening bracket).
- **Building**: a name defined twice or unbound, a value at the wrong stage (`level check failed`), a statement that
  isn't a splice, an effect where there are none (`StageError`), a type error (`type check failed`), or an error a
  splice raised with `syntax_error`. Nothing has run yet.
- **Running**: `error(...)`, a failed `assert` or pattern, a primitive given the wrong kind of value (`car of nil`), an
  integer and a float mixed, a kernel's trap (an index out of bounds, an overflow). Each is a `LangError`, at the line
  of the source that raised it.

```python
print("before")
print(car(nil))
```

```text
before
!! example.ella:2:7: error[type]: car of []
    2 | print(car(nil))
      |       ^^^
```

```python
print x
```

```text
!! example.ella:1:1: error[statement]: print isn't a splice, so a line that starts with it isn't a statement: a call is written print(...)
    1 | print x
      | ^^^^^
      = hint: write print(x)
```

An error at run time is not a value: `error` raises, unwinding to the nearest `try`, which gives `(true . value)` or
`(false . message)`. A lookup that may miss gives an option instead (`m[k]`).

```python
r = try(() => error("bad input:", 42))
print(r, try(() => 1 + 1))
```

```text
false . "LangError: bad input: 42\n  at example.ella:1:15" true . 2
```

## Index

Every construct the experiments use (as `tests/reference.py` finds them), and where it is described.

| construct                                                                                                                      | section                                                                   |
| ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| `fn`, `let`, `letrec`, `if`, `cond`, `and`, `or`, `else`, `do`, `quote`                                                        | [6](#6-core-what-a-program-means)                                         |
| `code`, `esc`, `run`                                                                                                           | [6](#6-core-what-a-program-means), [9.1](#91-brackets-escapes-and-run)    |
| `set!`, `while`, `var`, `unchecked`                                                                                            | [6](#6-core-what-a-program-means), [9.8](#98-kernels)                     |
| `def`, `def~`, `import`, `import~`, `export`, `renamed`, `load`                                                                | [7](#7-definitions-and-modules)                                           |
| `%at`, `%stmt`, `%block`, `%=`, `let*`                                                                                         | [4](#4-from-the-surface-to-s-expressions), [8.1](#81-blocks--and-var)     |
| `%let-pattern`, `%p1`, `%pm`, `%pv`, `%ends`, `%map`, `%map-open`, `%map-rest`, `%dots`                                        | [8.2](#82-patterns)                                                       |
| `case`, `match`, `%guard`, `%nomatch`, `%pat`                                                                                  | [8.3](#83-case-and-match)                                                 |
| `record`, `variant`, `derive`, `typed-record`, `%field`, `%with`                                                               | [8.4](#84-records-and-variants)                                           |
| `string-append`, `%text`, `%wide`, `%fixed`, `%number`, `%zeroed`, `%grouped`                                                  | [2](#2-lexical-structure)                                                 |
| `%default`, `%default-last`, `%with-defaults`, `%argument`                                                                     | [7](#7-definitions-and-modules)                                           |
| `%comp`, `%comp-map`, `%set`                                                                                                   | [4](#4-from-the-surface-to-s-expressions), [8.5](#85-loops-for-and-while) |
| `**`, `%zeros`, `%decimals`, `%whole`                                                                                          | [11](#11-values-and-their-operations)                                     |
| `for`, `in`, `%acc`, `%while`                                                                                                  | [8.5](#85-loops-for-and-while)                                            |
| `%pipe`, `%it`, `%inspect`, `assert`, `%tuple`                                                                                 | [8.6](#86-pipelines-inspect-and-assert)                                   |
| `trait`, `instance`, `trait-default`, `with-bounds`, `%named`, `%where`, `%label`                                              | [8.7](#87-traits-and-instances)                                           |
| `fmt`, `regex`, `memo`, `with-memo`, `compile`, `cold`, `noinline`, `inline`, `pure`, `static`, `dynamic`, `region`, `unboxed` | [8.8](#88-the-librarys-splices)                                           |
| `std-dir`                                                                                                                      | [7](#7-definitions-and-modules)                                           |
| `test`, `%test`, `property`                                                                                                    | [8.9](#89-tests)                                                          |
| `dotted`, `matmul`, `index-span`, `index-steps`                                                                                | [8.10](#810-arrays)                                                       |
| `splice-args`, `%args`, `syntax-datum`, `concat`, `memq`, `assq`, `filter-list`, `dispatch`                                    | [9.6](#96-splices)                                                        |
| `%decorated`                                                                                                                   | [9.7](#97-decorators)                                                     |
| `%sig`, `%result`, `%arrow`, `%bar`, `%typed-sig`, `%typed-type`                                                               | [12](#12-types)                                                           |
