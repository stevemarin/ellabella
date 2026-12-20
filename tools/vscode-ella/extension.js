// The .ella extension: highlighting and folding from tree-sitter-ella's
// tree (tools/tree-sitter-ella), through its queries, highlights.scm as
// semantic tokens and folds.scm as folding ranges. Indentation is
// language-configuration.json's: a line that ends with `:` opens a block.

const fs = require('fs');
const path = require('path');
const vscode = require('vscode');
const { Parser, Language, Query } = require('web-tree-sitter');

// highlights.scm's captures, as VS Code's semantic token types and modifiers
const CAPTURES = {
  comment: ['comment'],
  string: ['string'],
  'string.special.symbol': ['enumMember'],
  number: ['number'],
  boolean: ['keyword'],
  'constant.builtin': ['variable', 'readonly', 'defaultLibrary'],
  'variable.builtin': ['variable', 'defaultLibrary'],
  keyword: ['keyword'],
  'keyword.operator': ['keyword'],
  operator: ['operator'],
  function: ['function', 'declaration'],
  'function.call': ['function'],
  type: ['type', 'declaration'],
  property: ['property'],
  attribute: ['decorator'],
};
const TYPES = [...new Set(Object.values(CAPTURES).map(c => c[0]))];
const MODIFIERS = ['declaration', 'readonly', 'defaultLibrary'];
const legend = new vscode.SemanticTokensLegend(TYPES, MODIFIERS);

class Ella {
  constructor(parser, language, highlights, folds) {
    this.parser = parser;
    this.highlights = new Query(language, highlights);
    this.folds = new Query(language, folds);
    this.trees = new Map(); // uri -> {version, tree}
  }

  tree(document) {
    const key = document.uri.toString();
    const had = this.trees.get(key);
    if (had && had.version === document.version) return had.tree;
    if (had) had.tree.delete();
    const tree = this.parser.parse(document.getText());
    this.trees.set(key, { version: document.version, tree });
    return tree;
  }

  forget(document) {
    const key = document.uri.toString();
    const had = this.trees.get(key);
    if (had) had.tree.delete();
    this.trees.delete(key);
  }

  // One token per node: where patterns overlap, the first in highlights.scm
  // wins, as tree-sitter's highlighter has it. A token doesn't span lines.
  semanticTokens(document) {
    const tree = this.tree(document);
    const chosen = new Map();
    for (const c of this.highlights.captures(tree.rootNode)) {
      if (!CAPTURES[c.name]) continue;
      const k = `${c.node.startIndex}:${c.node.endIndex}`;
      const had = chosen.get(k);
      if (!had || c.patternIndex < had.patternIndex) chosen.set(k, c);
    }
    const tokens = [...chosen.values()].sort((a, b) => a.node.startIndex - b.node.startIndex || b.node.endIndex - a.node.endIndex);
    const builder = new vscode.SemanticTokensBuilder(legend);
    let end = { row: 0, column: 0 };
    for (const c of tokens) {
      const s = c.node.startPosition;
      const e = c.node.endPosition;
      if (s.row < end.row || (s.row === end.row && s.column < end.column)) continue; // inside one already made
      const [type, ...mods] = CAPTURES[c.name];
      const modBits = mods.reduce((bits, m) => bits | (1 << MODIFIERS.indexOf(m)), 0);
      for (let row = s.row; row <= e.row; row++) {
        const from = row === s.row ? s.column : 0;
        const to = row === e.row ? e.column : document.lineAt(row).text.length;
        if (to > from) builder.push(row, from, to - from, TYPES.indexOf(type), modBits);
      }
      end = e;
    }
    return builder.build();
  }

  foldingRanges(document) {
    const tree = this.tree(document);
    const ranges = [];
    const seen = new Set();
    for (const c of this.folds.captures(tree.rootNode)) {
      const s = c.node.startPosition.row;
      let e = c.node.endPosition.row;
      if (c.node.type !== 'block' && e > s) e--; // a bracket's last line, with the bracket, stays open
      if (e > s && !seen.has(`${s}:${e}`)) {
        seen.add(`${s}:${e}`);
        ranges.push(new vscode.FoldingRange(s, e));
      }
    }
    return ranges;
  }
}

async function activate(context) {
  const here = context.extensionPath;
  await Parser.init({ locateFile: () => path.join(here, 'node_modules', 'web-tree-sitter', 'web-tree-sitter.wasm') });
  const language = await Language.load(path.join(here, 'tree-sitter-ella.wasm'));
  const parser = new Parser();
  parser.setLanguage(language);
  const query = name => fs.readFileSync(path.join(here, 'queries', name), 'utf8');
  const ella = new Ella(parser, language, query('highlights.scm'), query('folds.scm'));
  const selector = { language: 'ella' };
  context.subscriptions.push(
    vscode.languages.registerDocumentSemanticTokensProvider(
      selector,
      { provideDocumentSemanticTokens: document => ella.semanticTokens(document) },
      legend,
    ),
    vscode.languages.registerFoldingRangeProvider(selector, {
      provideFoldingRanges: document => ella.foldingRanges(document),
    }),
    vscode.workspace.onDidCloseTextDocument(document => ella.forget(document)),
  );
}

function deactivate() {}

module.exports = { activate, deactivate, Ella, CAPTURES };
