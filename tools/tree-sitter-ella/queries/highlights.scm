; Highlights for .ella files. Capture names are tree-sitter's usual ones;
; the VS Code extension (tools/vscode-ella) maps them to semantic tokens.

(comment) @comment
(string) @string
(fstring) @string
(hole (format) @string.special)
(hole ["{" "}"] @punctuation.special)
(number) @number
(boolean) @boolean
(nil) @constant.builtin
(it) @variable.builtin
(symbol) @string.special.symbol
(quoted_list "'" @string.special.symbol)
(atom) @string.special.symbol

; The statement heads the prelude and the reader give meaning to. The
; grammar reads them as it reads any statement (h a: block), so a splice a
; program defines is a plain name here.
(statement
  head: (identifier) @keyword
  (#any-of? @keyword
    "def" "splice" "record" "variant" "trait" "instance" "match" "case" "import" "load" "export" "assert"
    "derive"))

(statement
  head: (identifier) @_def
  (#any-of? @_def "def" "splice")
  argument: [
    (call function: (identifier) @function)
    (call function: (index object: (identifier) @function))
    (index object: (identifier) @function)
    (identifier) @function
  ])

(statement
  head: (identifier) @_type
  (#any-of? @_type "record" "variant" "trait" "instance")
  argument: [
    (call function: (identifier) @type)
    (index object: (identifier) @type)
    (identifier) @type
  ])

(decorated "@" @attribute)
(decorated decorator: (identifier) @attribute)
(decorated decorator: (call function: (identifier) @attribute))

(call function: (identifier) @function.call)
(call function: (index object: (identifier) @function.call))
(field_access field: (identifier) @property)
(field_update field: (identifier) @property)
(function_type "->" @operator)

["if" "elif" "else" "fn" "for" "while" "quote" "var" "with" "return"] @keyword
((identifier) @keyword (#any-of? @keyword "break" "continue"))
["and" "or" "not" "in" "by" ".and" ".or" ".not"] @keyword.operator

(binary_expression operator: _ @operator)
(unary_expression operator: _ @operator)
(operator_section operator: _ @operator)
(escape "$" @operator)
(code "`" @operator)
["=" "=>" ">>>" "->" ".."] @operator
(augmented) @operator

["(" ")" "[" "]" "{" "}"] @punctuation.bracket
["," ":"] @punctuation.delimiter
