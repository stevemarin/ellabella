// Copies what the extension loads from tools/tree-sitter-ella: the parser
// as WebAssembly (built there with the tree-sitter CLI) and its queries.
const { execFileSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const grammar = path.join(__dirname, '..', 'tree-sitter-ella');
execFileSync(path.join(grammar, 'node_modules', '.bin', 'tree-sitter'), ['build', '--wasm', '-o', 'tree-sitter-ella.wasm'], {
  cwd: grammar,
  stdio: 'inherit',
});
fs.copyFileSync(path.join(grammar, 'tree-sitter-ella.wasm'), path.join(__dirname, 'tree-sitter-ella.wasm'));
fs.mkdirSync(path.join(__dirname, 'queries'), { recursive: true });
for (const q of ['highlights.scm', 'folds.scm', 'indents.scm']) {
  fs.copyFileSync(path.join(grammar, 'queries', q), path.join(__dirname, 'queries', q));
}
