// The tokens of .ella files that a context-free lexer can't make, as
// lib/surface.eb's lexer makes them (its `lex`, `line-start`, `indent`,
// `block-in-brackets` and `close-blocks`).
//
// The state is surface.eb's: `depth`, the brackets open since the innermost
// block in brackets (or the file), and `stack`, the indentation of the open
// blocks, where a block in brackets sits above a marker, the depth of the
// brackets around it (stored as -depth). Inside brackets a line break is
// space; outside, the end of a line is a NEWLINE, and the next line's
// indentation makes INDENT or DEDENTs. A block in brackets (47b) opens where
// a `:` ends a line inside brackets and the next line is indented past the
// enclosing block, and ends at a line dedented past its base, or at the
// bracket or comma that ends the brackets' item.
//
// Line ends, INDENT and DEDENT are zero-width, made at the end of the line
// as tree-sitter-python's are, so the comments after them are read as
// comments. They are made only where the grammar takes them, but for the
// reader's errors: a line end inside an expression, a line indented with no
// `:` before it, and a dedent to no enclosing block, which are made where
// they aren't valid, so the tree has an ERROR there.

#include "tree_sitter/array.h"
#include "tree_sitter/parser.h"

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum TokenType {
  NEWLINE,
  INDENT,
  DEDENT,
  CONTINUE,
  JUXT,
  OWN_COMMA,
  ACC_COMMA,
  WITH_COMMA,
  LPAREN,
  RPAREN,
  LBRACKET,
  RBRACKET,
  LBRACE,
  RBRACE,
  STMT_PROBE,
  ERROR_SENTINEL,
  FSTRING_TEXT, // in f"..." (151): the text up to a { } or the end
  TRIPLE_TEXT,  // in f"""...""" (157)
  HOLE_OPEN,
  HOLE_CLOSE,
};

typedef struct {
  uint16_t depth;
  Array(int16_t) stack; // a block's indentation (>= 0), or a marker (-depth)
} Scanner;

static inline void skip(TSLexer *lexer) { lexer->advance(lexer, true); }
static inline void advance(TSLexer *lexer) { lexer->advance(lexer, false); }

static int16_t top_width(Scanner *s) {
  for (uint32_t i = s->stack.size; i > 0; i--) {
    int16_t w = *array_get(&s->stack, i - 1);
    if (w >= 0) return w;
  }
  return 0;
}

static bool in_bracket_block(Scanner *s) {
  for (uint32_t i = 0; i < s->stack.size; i++) {
    if (*array_get(&s->stack, i) < 0) return true;
  }
  return false;
}

// DEDENT: the innermost block ends; if it was a block in brackets, the
// brackets around it go on.
static void pop_block(Scanner *s) {
  if (s->stack.size > 1) array_pop(&s->stack);
  if (s->stack.size > 1 && *array_back(&s->stack) < 0) {
    s->depth = (uint16_t)(-array_pop(&s->stack));
  }
}

static bool name_char(int32_t c) {
  return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
}

// The word at the lexer (advancing past it) into buf, NUL-terminated: ""
// if it is longer than buf, or goes on as a longer name (x?, x!, x->y),
// so it is none of the words the scanner asks about.
static void read_word(TSLexer *lexer, char *buf, int size) {
  int n = 0;
  while (name_char(lexer->lookahead)) {
    if (n < size - 1) buf[n] = (char)lexer->lookahead;
    n++;
    advance(lexer);
  }
  bool longer = n >= size || lexer->lookahead == '?' || lexer->lookahead == '!';
  if (!longer && lexer->lookahead == '-') {
    advance(lexer);
    longer = lexer->lookahead == '>';
  }
  buf[longer ? 0 : n] = 0;
}

static bool is_continue_word(const char *w) { return strcmp(w, "else") == 0 || strcmp(w, "elif") == 0; }

// The words that go on an expression, or a clause: never the next part of
// a statement.
static bool is_infix_word(const char *w) {
  return strcmp(w, "and") == 0 || strcmp(w, "or") == 0 || strcmp(w, "in") == 0 || strcmp(w, "with") == 0 ||
         strcmp(w, "if") == 0 || is_continue_word(w);
}

typedef struct {
  int32_t indent;        // the next line's indentation
  int32_t first_comment; // the first comment line's indentation, or -1
  bool eof;
} Peek;

// From a line break (or the end of the file), past blank lines and comment
// lines, to the next line's first character.
static Peek peek_line(TSLexer *lexer) {
  Peek p = {0, -1, false};
  for (;;) {
    int32_t c = lexer->lookahead;
    if (lexer->eof(lexer)) {
      p.indent = 0;
      p.eof = true;
      return p;
    }
    if (c == '\n') {
      p.indent = 0;
      skip(lexer);
    } else if (c == ' ') {
      p.indent++;
      skip(lexer);
    } else if (c == '\r' || c == '\f') {
      skip(lexer);
    } else if (c == '\t') {
      p.indent += 8;
      skip(lexer);
    } else if (c == '#') {
      if (p.first_comment < 0) p.first_comment = p.indent;
      while (!lexer->eof(lexer) && lexer->lookahead != '\n') skip(lexer);
    } else {
      return p;
    }
  }
}

static bool at_text(TSLexer *lexer, const char *t) {
  for (const char *k = t; *k; k++) {
    if (lexer->lookahead != *k) return false;
    advance(lexer);
  }
  return true;
}

// Does the word at the lexer continue an if?
static bool continue_follows(TSLexer *lexer) {
  if (lexer->lookahead != 'e') return false;
  char w[8];
  read_word(lexer, w, sizeof w);
  return is_continue_word(w);
}

static bool emit(TSLexer *lexer, enum TokenType t) {
  lexer->result_symbol = t;
  return true;
}

// The end of a line outside brackets. -> 1: a token, 0: none, -1: none,
// and the lexer is at the next line's first character, past only spaces
// and line breaks, for the caller to go on there.
static int line_end(Scanner *s, TSLexer *lexer, const bool *valid, bool recovery) {
  Peek p = peek_line(lexer);
  int32_t top = top_width(s);
  int32_t w = p.indent;

  if (!p.eof && lexer->lookahead == '>') {     // a pipeline's next step (85): the line goes on
    if (at_text(lexer, ">>>")) return 0;
  }
  bool word_continues = !p.eof && valid[CONTINUE] && !recovery && w == top && continue_follows(lexer);

  if (recovery) {
    if (valid[INDENT] && w > top && !p.eof) {
      array_push(&s->stack, (int16_t)w);
      return emit(lexer, INDENT);
    }
    if (valid[DEDENT] && w < top && s->stack.size > 1) {
      pop_block(s);
      return emit(lexer, DEDENT);
    }
    return 0;
  }
  if (valid[INDENT] && w > top && !p.eof) {
    array_push(&s->stack, (int16_t)w);
    return emit(lexer, INDENT);
  }
  if (word_continues) return emit(lexer, CONTINUE);
  if (valid[NEWLINE]) return emit(lexer, NEWLINE);

  bool boundary = valid[DEDENT] || valid[STMT_PROBE];
  if (w < top) {
    if (valid[DEDENT]) {
      if (p.first_comment >= top) return 0; // comments at the block's indentation are in it
      pop_block(s);
      return emit(lexer, DEDENT);
    }
    return boundary ? 0 : emit(lexer, NEWLINE); // a line end inside an expression: an error
  }
  if (w > top) {
    // indented with no `:` before (boundary), or inside an expression: an error
    return boundary ? emit(lexer, INDENT) : emit(lexer, NEWLINE);
  }
  if (!boundary) return emit(lexer, NEWLINE); // x = 1 + at the end of a line: an error
  if (p.eof || p.first_comment >= 0) return 0;
  return -1;
}

// In an f-string, outside its { }: its text up to a { or its closing quote,
// with {{ and }} for braces, or the { itself. The quote is the grammar's.
// In f"""...""", one or two quotes are text (157).
static bool fstring_part(Scanner *s, TSLexer *lexer, bool triple) {
  bool any = false;
  for (;;) {
    int32_t c = lexer->lookahead;
    lexer->mark_end(lexer);
    if (lexer->eof(lexer) || (c == '"' && !triple)) break;
    advance(lexer);
    if (c == '"') {
      int n = 1;
      while (n < 3 && lexer->lookahead == '"') {
        advance(lexer);
        n++;
      }
      if (n == 3) break; // marked before them
      any = true;
      continue;
    }
    if (c == '\\') {
      c = lexer->lookahead;
      if (c != 'n' && c != 't' && c != 'r' && c != 'x' && c != '"' && c != '\\' && c != '\n') return false;
      advance(lexer);
      for (int i = 0; c == 'x' && i < 2; i++) {
        int32_t h = lexer->lookahead;
        if (!((h >= '0' && h <= '9') || (h >= 'a' && h <= 'f') || (h >= 'A' && h <= 'F'))) return false;
        advance(lexer);
      }
    } else if (c == '{' || c == '}') {
      if (lexer->lookahead == c) {
        advance(lexer);
      } else if (c == '{' && !any) {
        lexer->mark_end(lexer);
        s->depth++;
        return emit(lexer, HOLE_OPEN);
      } else if (c == '{') {
        break; // marked before it
      } else {
        return false; // a } alone
      }
    }
    any = true;
  }
  return any && emit(lexer, triple ? TRIPLE_TEXT : FSTRING_TEXT);
}

static bool scan(Scanner *s, TSLexer *lexer, const bool *valid) {
  bool recovery = valid[ERROR_SENTINEL];

  if ((valid[FSTRING_TEXT] || valid[TRIPLE_TEXT]) && !recovery) return fstring_part(s, lexer, valid[TRIPLE_TEXT]);

  while (lexer->lookahead == ' ' || lexer->lookahead == '\r' || lexer->lookahead == '\f' ||
         lexer->lookahead == '\t') {
    skip(lexer);
  }
  lexer->mark_end(lexer);

  if (lexer->lookahead == '\n' || lexer->eof(lexer)) {
    if (s->depth == 0) {
      int r = line_end(s, lexer, valid, recovery);
      if (r >= 0) return r == 1;
    } else {
      Peek p = peek_line(lexer);
      if (valid[INDENT] && !recovery && !p.eof && p.indent > top_width(s)) {
        // a block in brackets (47b)
        array_push(&s->stack, (int16_t)(-(int16_t)s->depth));
        array_push(&s->stack, (int16_t)p.indent);
        s->depth = 0;
        return emit(lexer, INDENT);
      }
      if (p.eof || p.first_comment >= 0) return false;
    }
    lexer->mark_end(lexer);
  }

  int32_t c = lexer->lookahead;
  if (c == '#') return false;

  if (c == '}' && valid[HOLE_CLOSE] && !recovery) {
    advance(lexer);
    lexer->mark_end(lexer);
    if (s->depth > 0) s->depth--;
    return emit(lexer, HOLE_CLOSE);
  }

  // a bracket or comma that ends a block in brackets: its last line ends,
  // then its blocks
  if ((c == ')' || c == ']' || c == '}' || c == ',') && s->depth == 0 && in_bracket_block(s)) {
    if (valid[NEWLINE] && !recovery) return emit(lexer, NEWLINE);
    if (valid[DEDENT] || recovery) {
      pop_block(s);
      return emit(lexer, DEDENT);
    }
    return emit(lexer, NEWLINE); // the expression before it isn't finished: an error
  }

  switch (c) {
  case '(':
  case '[':
    advance(lexer);
    lexer->mark_end(lexer);
    s->depth++;
    return emit(lexer, c == '(' ? LPAREN : LBRACKET);
  case ')':
  case ']':
  case '}':
    advance(lexer);
    lexer->mark_end(lexer);
    if (s->depth > 0) s->depth--;
    return emit(lexer, c == ')' ? RPAREN : c == ']' ? RBRACKET : RBRACE);
  case ',': {
    bool own = valid[OWN_COMMA] && !recovery && s->depth == 0; // no bracket around it holds it (156)
    if ((valid[WITH_COMMA] || valid[ACC_COMMA]) && !recovery) { // , name: goes on with the fields of a with (94), , name = with a loop's accumulators
      advance(lexer);
      while (lexer->lookahead == ' ' || lexer->lookahead == '\n') advance(lexer);
      char w[64];
      if (name_char(lexer->lookahead) && !(lexer->lookahead >= '0' && lexer->lookahead <= '9')) {
        read_word(lexer, w, sizeof w);
        while (lexer->lookahead == ' ') advance(lexer);
        if (w[0] && valid[WITH_COMMA] && lexer->lookahead == ':') return emit(lexer, WITH_COMMA);
        if (w[0] && valid[ACC_COMMA] && lexer->lookahead == '=') {
          advance(lexer);
          if (lexer->lookahead != '=') return emit(lexer, ACC_COMMA);
        }
      }
    }
    return own && emit(lexer, OWN_COMMA);
  }
  default:
    break;
  }

  if (recovery) {
    if (c == '{') {
      advance(lexer);
      lexer->mark_end(lexer);
      s->depth++;
      return emit(lexer, LBRACE);
    }
    return false;
  }

  // a word: else or elif continuing an if, or after a finished expression
  // the statement's next part, as a literal is. Not ( [ or -, which go on
  // the expression, as surface.eb's postfix and binary operators do.
  if (name_char(c) && !(c >= '0' && c <= '9') && (valid[CONTINUE] || valid[JUXT])) {
    char w[8];
    read_word(lexer, w, sizeof w);
    if (valid[CONTINUE] && is_continue_word(w)) return emit(lexer, CONTINUE);
    if (valid[JUXT] && !is_infix_word(w)) return emit(lexer, JUXT);
    return false; // the lexer moved: tree-sitter goes back to the start
  }
  if (valid[JUXT] && ((c >= '0' && c <= '9') || c == '"' || c == '\'' || c == '{' || c == '`' || c == '$')) {
    return emit(lexer, JUXT);
  }

  if (c == '{') {
    advance(lexer);
    lexer->mark_end(lexer);
    s->depth++;
    return emit(lexer, LBRACE);
  }
  return false;
}

void *tree_sitter_ella_external_scanner_create(void) {
  Scanner *s = ts_calloc(1, sizeof(Scanner));
  array_init(&s->stack);
  array_push(&s->stack, 0);
  return s;
}

void tree_sitter_ella_external_scanner_destroy(void *payload) {
  Scanner *s = payload;
  array_delete(&s->stack);
  ts_free(s);
}

unsigned tree_sitter_ella_external_scanner_serialize(void *payload, char *buffer) {
  Scanner *s = payload;
  unsigned n = 0;
  memcpy(buffer, &s->depth, sizeof s->depth);
  n += sizeof s->depth;
  for (uint32_t i = 1; i < s->stack.size && n + sizeof(int16_t) <= TREE_SITTER_SERIALIZATION_BUFFER_SIZE; i++) {
    memcpy(buffer + n, array_get(&s->stack, i), sizeof(int16_t));
    n += sizeof(int16_t);
  }
  return n;
}

void tree_sitter_ella_external_scanner_deserialize(void *payload, const char *buffer, unsigned length) {
  Scanner *s = payload;
  s->depth = 0;
  array_clear(&s->stack);
  array_push(&s->stack, 0);
  if (length >= sizeof s->depth) {
    memcpy(&s->depth, buffer, sizeof s->depth);
    for (unsigned n = sizeof s->depth; n + sizeof(int16_t) <= length; n += sizeof(int16_t)) {
      int16_t w;
      memcpy(&w, buffer + n, sizeof w);
      array_push(&s->stack, w);
    }
  }
}

bool tree_sitter_ella_external_scanner_scan(void *payload, TSLexer *lexer, const bool *valid_symbols) {
  return scan(payload, lexer, valid_symbols);
}
