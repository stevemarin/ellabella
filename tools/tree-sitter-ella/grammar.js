/**
 * tree-sitter-ella: the surface syntax of ellabella2 (.ella files), as
 * lib/surface.eb reads it (docs/surface-syntax.md §5, docs/reference.md).
 *
 * One shape for every statement, as the reader has: `h a b` and
 * `h a b: block`, whatever h is, so a splice's call parses as def's does
 * (highlights.scm knows the prelude's heads by name). The tree keeps
 * comments, and recovers from errors, where the reader stops at the first.
 *
 * src/scanner.c makes the tokens a context-free lexer can't: line ends,
 * INDENT and DEDENT (as Python's), and every bracket, because a block can
 * open inside brackets (47b) and a bracket or comma closes it. It also
 * decides three things the reader decides by looking ahead: a line that
 * starts with `else`/`elif` continues an `if`, `, name:` continues a
 * `with`, and a word or literal after a finished expression is the next
 * part of a statement (juxtaposition), never a call.
 */

const PREC = {
  statement: -2,
  body: -1,
  values: 1, // a, b = b, a (156): above a line's own, 0
  with: 2,
  pipe: 3,
  lambda: 4,
  or: 5,
  and: 6,
  not: 7,
  compare: 8,
  pair: 9,
  range: 10,
  bit_or: 11,
  bit_xor: 12,
  bit_and: 13,
  shift: 14,
  sum: 15,
  term: 16,
  unary: 17,
  power: 18,
  postfix: 19,
};

const sep1 = (rule, by) => seq(rule, repeat(seq(by, rule)));
const sep = (rule, by) => optional(sep1(rule, by));
const sepTrailing = (rule, by) => optional(seq(sep1(rule, by), optional(by)));  // f(a, b,): the reader's args, seq

module.exports = grammar({
  name: 'ella',

  externals: $ => [
    $._newline,
    $._indent,
    $._dedent,
    $._continue, // before an else or elif that continues an if
    $._juxt, // between the parts of a statement, h a b
    $._own_comma, // before the , of a, b = b, a (156): one no bracket around it holds
    $._acc_comma, // before the , of for x in xs, a = 0, in brackets or not (88)
    $._with_comma, // before the , of p with x: 1, y: 2
    $._lparen,
    $._rparen,
    $._lbracket,
    $._rbracket,
    $._lbrace,
    $._rbrace,
    $._stmt_probe, // never made: valid where a statement may start
    $._error_sentinel, // never made: valid only in error recovery
    $.text, // an f-string's, between its { } (151)
    $._triple_text, // an f"""-string's (157)
    $._hole_open,
    $._hole_close,
  ],

  extras: $ => [/\s/, $.comment],

  word: $ => $.identifier,

  conflicts: $ => [
    [$.typed_binding, $._primary],
  ],

  rules: {
    source_file: $ => repeat($._statement),

    // ------------------------------------------------------------ statements
    _statement: $ => seq(optional($._stmt_probe), $._line, $._newline),

    _line: $ => choice($.decorated, $._group),

    // @d(a) on a line of its own, before the line it decorates
    decorated: $ =>
      seq('@', field('decorator', $._expression), $._newline, optional($._stmt_probe), field('declaration', $._line)),

    _group: $ => choice($._inline, $.else_clause),

    // what follows a `:` on its line: a line's group, but a clause's else
    _inline: $ =>
      choice(
        $.var_declaration,
        $.typed_binding,
        $.assignment,
        $.return_statement,
        $.guarded_clause,
        $.statement,
        prec(PREC.body, $._expression),
      ),

    block: $ => seq($._indent, repeat1($._statement), $._dedent),

    _body: $ => choice($.block, $._inline),

    _colon_body: $ => seq(':', field('body', $._body)),

    _result: $ => seq('->', field('result', $._type)),

    // h a b, h a: body, e: body (a clause), def f(x) -> t: body
    statement: $ =>
      prec.right(
        PREC.statement,
        choice(
          seq(
            field('head', $._expression),
            repeat1(seq($._juxt, field('argument', $._expression))),
            optional($._result),
            optional($._colon_body),
          ),
          seq(
            field('head', alias('assert', $.identifier)),
            field('argument', $._expression),
            repeat(seq($._juxt, field('argument', $._expression))),
            optional($._colon_body),
          ),
          seq(field('head', $._expression), $._result, optional($._colon_body)),
          seq(field('head', $._expression), $._colon_body),
        ),
      ),

    // var x = e, var x: t = e
    var_declaration: $ =>
      seq('var', field('name', $.identifier), optional(seq(':', field('type', $._type))), '=', field('value', $._expression)),

    // x: t = e (90)
    typed_binding: $ =>
      prec.dynamic(
        1,
        seq(field('name', $.identifier), ':', field('type', $._type), '=', field('value', $._expression)),
      ),

    assignment: $ =>
      prec.right(seq(field('left', $._expression), field('operator', $._assign_op), field('right', $._expression))),

    _assign_op: $ => choice('=', $.augmented),

    // x += e (156)
    augmented: $ => token(choice('+=', '-=', '*=', '/=', '//=', '%=', '**=', '&=', '|=', '^=', '<<=', '>>=')),

    // return, return e, return a, b (156); break and continue are names
    return_statement: $ => prec.right(seq('return', optional(field('value', $._expression)))),

    // pattern if test: body, a match's guarded clause (91)
    guarded_clause: $ =>
      seq(field('pattern', $._expression), 'if', field('guard', $._expression), $._colon_body),

    // else: body, a case's or a match's last clause
    else_clause: $ => seq('else', $._colon_body),

    // ------------------------------------------------------------ expressions
    _expression: $ =>
      choice(
        $.values,
        $.with_expression,
        $.pipeline,
        $.lambda,
        $.binary_expression,
        $.not_expression,
        $.unary_expression,
        $.escape,
        $._postfix,
      ),

    // a, b with no bracket around it (156): a, b = b, a; return a, b; for k, v in m.
    // Any expression may be one here: the scanner says which commas these are,
    // and a statement of its own for each place passes the table's limit
    values: $ => prec.left(PREC.values, seq($._expression, $._own_comma, ',', $._expression)),

    // p with x: e, y: e (94)
    with_expression: $ =>
      prec.right(
        PREC.with,
        seq(
          field('record', $._expression),
          'with',
          sep1(field('update', $.field_update), seq($._with_comma, ',')),
        ),
      ),

    field_update: $ => seq(field('field', $.identifier), ':', field('value', $._expression)),

    // x >>> f >>> g(it), or >>> f, a function (85)
    pipeline: $ =>
      prec.left(PREC.pipe, seq(optional(field('input', $._expression)), '>>>', field('step', $._expression))),

    // x => e, (x, y) => e, () => e (84)
    lambda: $ => prec.right(PREC.lambda, seq(field('parameters', $._expression), '=>', field('body', $._expression))),

    binary_expression: $ =>
      choice(
        ...[
          ['|', PREC.bit_or], // a | b, a union type (118a), or bits (133b)
          ['^', PREC.bit_xor],
          ['&', PREC.bit_and],
          ['<<', PREC.shift],
          ['>>', PREC.shift],
          ['or', PREC.or],
          ['and', PREC.and],
          ['+', PREC.sum],
          ['-', PREC.sum],
          ['+%', PREC.sum],
          ['-%', PREC.sum],
          ['*', PREC.term],
          ['/', PREC.term],
          ['//', PREC.term],
          ['%', PREC.term],
          ['*%', PREC.term],
          ['==', PREC.compare],
          ['!=', PREC.compare],
          ['<', PREC.compare],
          ['<=', PREC.compare],
          ['>', PREC.compare],
          ['>=', PREC.compare],
          ['.==', PREC.compare], // a .+ b, element by element (139)
          ['.!=', PREC.compare],
          ['.<', PREC.compare],
          ['.<=', PREC.compare],
          ['.>', PREC.compare],
          ['.>=', PREC.compare],
          ['.|', PREC.bit_or], // (133c)
          ['.^', PREC.bit_xor],
          ['.&', PREC.bit_and],
          ['.<<', PREC.shift],
          ['.>>', PREC.shift],
          ['.+', PREC.sum],
          ['.-', PREC.sum],
          ['.*', PREC.term],
          ['./', PREC.term],
          ['.//', PREC.term],
          ['.%', PREC.term],
          [token(prec(-1, '.or')), PREC.or], // a .or b (139a): below a field's ., so that p.order is one
          [token(prec(-1, '.and')), PREC.and],
          ['@', PREC.term],
          ['in', PREC.compare],
          ['..', PREC.range],
          ['..=', PREC.range],
          ['by', PREC.range], // a..b by c (139c): (a..b) by c, as a rule of its own passes the table's limit
        ].map(([op, p]) =>
          prec.left(p, seq(field('left', $._expression), field('operator', op), field('right', $._expression))),
        ),
        // x not in xs (151)
        prec.left(
          PREC.compare,
          seq(field('left', $._expression), field('operator', $.not_in), field('right', $._expression)),
        ),
        // a ** b: binds tighter than a - before it, not one after it (151)
        prec.right(
          PREC.power,
          seq(field('left', $._expression), field('operator', choice('**', '.**')), field('right', $._expression)),
        ),
        // a . b, a pair (84): spaced, where a.b is a field
        prec.right(
          PREC.pair,
          seq(
            field('left', $._expression),
            field('operator', alias(token(prec(1, '. ')), '.')),
            field('right', $._expression),
          ),
        ),
      ),

    // x not in xs (151)
    not_in: $ => seq('not', 'in'),

    not_expression: $ => prec(PREC.not, seq(choice('not', token(prec(-1, '.not'))), field('operand', $._expression))),

    unary_expression: $ => prec(PREC.unary, seq(field('operator', choice('-', '~', '.-', '.~')), field('operand', $._expression))),

    // $e: an escape, the value of e while the code around it is built
    escape: $ => prec(PREC.unary, seq('$', field('operand', $._expression))),

    _postfix: $ => choice($.call, $.index, $.field_access, $._primary),

    call: $ =>
      prec(
        PREC.postfix,
        seq(field('function', $._expression), optional(token.immediate('.')), field('arguments', $.arguments)), // f.(a) (139)
      ),

    // e[k], f[k], f[k](x)
    index: $ => prec(PREC.postfix, seq(field('object', $._expression), field('keys', $.keys))),

    // p.x (94)
    field_access: $ =>
      prec(PREC.postfix, seq(field('object', $._expression), token.immediate('.'), field('field', $.identifier))),

    arguments: $ => seq(alias($._lparen, '('), choice(sepTrailing($._argument, ','), $.index_notation), alias($._rparen, ')')),

    // array(a[i, k] * v[k] for i, k) (139a)
    index_notation: $ =>
      seq(field('value', $._expression), 'for', field('index', $.identifier), repeat(seq(',', field('index', $.identifier)))),

    keys: $ => seq(alias($._lbracket, '['), sepTrailing(choice($._argument, $.open_range), ','), alias($._rbracket, ']')),

    // a[lo..], a[..hi], a[..], a[.. by 2]: a range with an end left out (151b)
    open_range: $ =>
      choice(
        prec.left(PREC.range, seq(field('left', $._expression), field('operator', '..'), optional(seq('by', field('step', $._expression))))),
        prec.left(PREC.range, seq(field('operator', '..'), optional(choice(field('right', $._expression), seq('by', field('step', $._expression)))))),
        prec.left(PREC.range, seq(field('operator', '..='), field('right', $._expression))),
      ),

    _argument: $ => choice($._expression, $.labeled, $.default),

    // x = e, x: t = e: a parameter with a default, in a def's header (151)
    default: $ => seq(field('parameter', choice($._expression, $.labeled)), '=', field('value', $._expression)),

    // x: e in brackets: a named argument, a typed parameter, a map's entry,
    // a record's field, a key's label
    labeled: $ => seq(field('label', $._expression), ':', field('value', $._type)),

    _type: $ => choice(prec(PREC.body, $._expression), $.function_type),

    // (a, b) -> r (90)
    function_type: $ => prec.right(seq(field('parameters', $._expression), '->', field('result', $._type))),

    _primary: $ =>
      choice(
        $.identifier,
        $.number,
        $.string,
        $.fstring,
        $.symbol,
        $.quoted_list,
        $.boolean,
        $.nil,
        $.it,
        $.if_expression,
        $.function,
        $.for_expression,
        $.while_expression,
        $.quote_expression,
        $.code,
        $.parenthesized_expression,
        $.tuple,
        $.operator_section,
        $.list,
        $.map,
      ),

    // if c: a elif d: b else: e, on one line or with blocks
    if_expression: $ =>
      prec.right(
        seq(
          'if',
          field('condition', $._expression),
          $._colon_body,
          repeat(field('alternative', $.elif_branch)),
          optional(field('alternative', $.else_branch)),
        ),
      ),

    elif_branch: $ => seq($._continue, 'elif', field('condition', $._expression), $._colon_body),

    else_branch: $ => seq($._continue, 'else', $._colon_body),

    // fn(x, y) -> t: e
    function: $ => prec.right(seq('fn', field('parameters', $.arguments), optional($._result), $._colon_body)),

    // for x in xs, acc = a: body (87, 88)
    for_expression: $ =>
      prec.right(
        seq('for', field('header', $._expression), repeat(seq($._acc_comma, ',', $.accumulator)), $._colon_body), // k, v in m (156)
      ),

    while_expression: $ =>
      prec.right(seq('while', field('condition', $._expression), repeat(seq($._acc_comma, ',', $.accumulator)), $._colon_body)),

    accumulator: $ => seq(field('name', $.identifier), '=', field('value', $._expression)),

    // quote: block, code
    quote_expression: $ => prec.right(seq('quote', $._colon_body)),

    // `(e): code
    code: $ => seq('`', alias($._lparen, '('), field('body', $._expression), alias($._rparen, ')')),

    parenthesized_expression: $ => seq(alias($._lparen, '('), $._expression, alias($._rparen, ')')),

    // (), (a, b): a lambda's parameters
    tuple: $ =>
      seq(
        alias($._lparen, '('),
        optional(seq($._expression, repeat1(seq(',', $._argument)))),
        alias($._rparen, ')'),
      ),

    // (+): the operator as a function
    operator_section: $ =>
      seq(
        alias($._lparen, '('),
        field('operator', choice('+', '-', '*', '**', '/', '//', '%', '+%', '-%', '*%', '==', '<', '<=', '>', '>=', '=', '&', '|', '^', '~', '<<', '>>')),
        alias($._rparen, ')'),
      ),

    list: $ =>
      seq(
        alias($._lbracket, '['),
        choice(sepTrailing(choice($._argument, $.spread), ','), $.comprehension),
        alias($._rbracket, ']'),
      ),

    map: $ =>
      seq(
        alias($._lbrace, '{'),
        choice(sepTrailing(choice($._argument, $.spread), ','), $.comprehension),
        alias($._rbrace, '}'),
      ),

    // e for x in xs if c, k: v for x in xs (151)
    comprehension: $ =>
      seq(field('value', choice($._expression, $.labeled)), $.for_clause, repeat(choice($.for_clause, $.if_clause))),

    for_clause: $ => seq('for', sep1(field('header', $._expression), ',')),

    if_clause: $ => seq('if', field('condition', $._expression)),

    // .. or ..rest in a list or map pattern (84)
    spread: $ => seq('..', optional(field('name', choice($.identifier, $.it)))),

    // ------------------------------------------------------------ quoted data
    // 'name, '%name, '+
    symbol: $ =>
      token(
        choice(
          /'%?[A-Za-z_][A-Za-z0-9_]*(->[A-Za-z_][A-Za-z0-9_]*)*[?!]?/,
          /'[-+*\/%<>=!&^~]+/,
        ),
      ),

    // '(a (b 1) "c"): an S-expression
    quoted_list: $ => seq("'", $.sexp_list),

    sexp_list: $ => seq(alias($._lparen, '('), repeat($._datum), alias($._rparen, ')')),

    _datum: $ => choice($.sexp_list, $.string, $.atom),

    atom: $ => token(prec(1, /[^\s()"]+/)),

    // ------------------------------------------------------------ tokens
    // vector->list is a name: -> followed by a letter
    identifier: $ => /[A-Za-z_][A-Za-z0-9_]*(->[A-Za-z_][A-Za-z0-9_]*)*[?!]?/,

    number: $ => token(choice(/0x[0-9a-fA-F]+(_[0-9a-fA-F]+)*/, /0b[01]+(_[01]+)*/, /[0-9]+(_[0-9]+)*(\.[0-9]+(_[0-9]+)*)?(e[+-]?[0-9]+)?/)),

    // "text", and """text""" (157), where a " alone or two are text
    string: $ =>
      token(
        choice(
          seq('"', repeat(choice(/[^"\\]/, /\\([ntr"\\]|x[0-9a-fA-F]{2}|\n)/)), '"'),
          seq('"""', repeat(seq(optional(choice('"', '""')), choice(/[^"\\]/, /\\([ntr"\\]|x[0-9a-fA-F]{2}|\n)/))), '"""'),
        ),
      ),

    // f"text {e} {e:8.2f}" (151)
    fstring: $ =>
      choice(
        seq('f"', repeat(choice($.text, $.hole)), token.immediate('"')),
        seq('f"""', repeat(choice(alias($._triple_text, $.text), $.hole)), token.immediate('"""')),
      ),

    hole: $ =>
      seq(
        alias($._hole_open, '{'),
        field('value', $._expression),
        optional(field('format', alias(token(/:[<>]?[0-9]*,?(\.[0-9]+f|d)?/), $.format))),
        alias($._hole_close, '}'),
      ),

    boolean: $ => choice('true', 'false'),

    nil: $ => 'nil',

    // a pipeline step's value (85)
    it: $ => 'it',

    comment: $ => token(seq('#', /.*/)),
  },
});
