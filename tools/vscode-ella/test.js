// The extension's providers outside VS Code (its API stubbed): every .ella
// file in the repository gets semantic tokens and folding ranges, and a
// sample of what they say is checked.
//
//   node test.js            (after node build.js)
const Module = require('module');
const fs = require('fs');
const path = require('path');

const made = [];
class SemanticTokensBuilder {
  constructor() { this.tokens = []; }
  push(line, char, length, type, mods) { this.tokens.push({ line, char, length, type, mods }); }
  build() { return this.tokens; }
}
const stub = {
  SemanticTokensLegend: class { constructor(types, mods) { this.tokenTypes = types; this.tokenModifiers = mods; } },
  SemanticTokensBuilder,
  FoldingRange: class { constructor(start, end) { this.start = start; this.end = end; } },
};
const load = Module._load;
Module._load = function (request, ...rest) { return request === 'vscode' ? stub : load.call(this, request, ...rest); };

const { Ella, CAPTURES } = require('./extension.js');
const { Parser, Language } = require('web-tree-sitter');
const TYPES = [...new Set(Object.values(CAPTURES).map(c => c[0]))];

function documentOf(text, name) {
  const lines = text.split('\n');
  return {
    uri: { toString: () => name }, version: 1, getText: () => text,
    lineAt: row => ({ text: lines[row] }),
  };
}

(async () => {
  const here = __dirname;
  await Parser.init({ locateFile: () => path.join(here, 'node_modules', 'web-tree-sitter', 'web-tree-sitter.wasm') });
  const language = await Language.load(path.join(here, 'tree-sitter-ella.wasm'));
  const parser = new Parser();
  parser.setLanguage(language);
  const q = n => fs.readFileSync(path.join(here, 'queries', n), 'utf8');
  const ella = new Ella(parser, language, q('highlights.scm'), q('folds.scm'));

  const root = path.join(here, '..', '..');
  const files = [];
  const walk = d => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name);
      if (e.isDirectory() && e.name !== 'build') walk(p);
      else if (e.name.endsWith('.ella')) files.push(p);
    }
  };
  for (const d of ['experiments', 'examples', 'lib']) walk(path.join(root, d));

  let tokens = 0, folds = 0, failed = 0;
  const kinds = {};
  for (const f of files) {
    const text = fs.readFileSync(f, 'utf8');
    const doc = documentOf(text, f);
    const ts = ella.semanticTokens(doc);
    const fr = ella.foldingRanges(doc);
    tokens += ts.length;
    folds += fr.length;
    const lines = text.split('\n');
    for (const t of ts) {
      const word = lines[t.line].slice(t.char, t.char + t.length);
      const kind = TYPES[t.type];
      (kinds[kind] = kinds[kind] || new Set()).add(word);
      if (t.char + t.length > lines[t.line].length) {
        console.log(`${f}:${t.line + 1}: a token past the line's end`);
        failed++;
      }
    }
  }
  // what a reader of examples/01-basics.ella sees
  const expect = [
    ['keyword', 'def'], ['keyword', 'if'], ['keyword', 'else'], ['keyword', 'match'], ['keyword', 'record'],
    ['comment', '# 01 — the basics'], ['function', 'print'], ['number', '1'], ['operator', '+'],
  ];
  for (const [kind, word] of expect) {
    const has = kinds[kind] && [...kinds[kind]].some(w => w.startsWith(word));
    if (!has) { console.log(`no ${kind} token for ${JSON.stringify(word)}`); failed++; }
  }
  console.log(`${files.length} .ella files: ${tokens} semantic tokens, ${folds} folding ranges; ` +
    Object.entries(kinds).map(([k, ws]) => `${k} ${ws.size}`).join(', '));
  process.exit(failed ? 1 : 0);
})();
