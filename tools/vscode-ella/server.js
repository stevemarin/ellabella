#!/usr/bin/env node
// The language server for .ella files (107): LSP over stdin and stdout,
// with no dependency but web-tree-sitter. Syntax comes from
// tree-sitter-ella's tree (105), which survives errors: the name under the
// cursor, the names a block, a def or a lambda binds, document symbols.
// Meaning comes from the native program: `eb check --json --stdin file`
// builds the editor's text as a run would (the reader, expansion with its
// splices, $ and import~, the level and type checks) without running it,
// and says what went wrong and what expansion knew of each name (lib/lsp.eb):
// each module's definitions with their positions, the program's scope, its
// splices and the language's globals. Formatting is `eb fmt` (106) on a copy.
//
//   diagnostics       eb check's errors, at their line and column, as the
//                     text changes; an error in an imported file at its
//                     import. A check that runs past its budget (a splice or
//                     a $ that doesn't end) is killed and says so.
//   definition        a local binding, by the tree; else the name's module
//                     definition (std.ella's, the prelude's splices ...).
//   references        the uses of what a name refers to: in the file, and in
//                     the workspace's .ella files that import its module.
//   hover             a def's head and its doc comment (## lines, 108: the
//                     text ./eb doc writes), else the comment above it; an
//                     unannotated def's inferred type (118a), the check's;
//                     a top-level def's: the module's names it uses (117);
//                     on x in x[i], what the newest profile saw it given (120d).
//   completion        the names in scope: locals, the program's and its
//                     imports', splices, the language's; after an import's
//                     file, what that module exports.
//   documentSymbol    defs, splices, records, variants, traits, instances,
//                     and top-level assignments.
//   formatting        eb fmt.
//   codeLens          each def's share of the steps, and what it allocated,
//                     from the newest ./eb --profile beside the file (116).
//   codeAction        a statement that profile found could run while
//                     building (124a, 124b's analysis): an information
//                     diagnostic, and a quick fix putting $lift(...) around
//                     its value (a print's arguments) when it names none of
//                     the file's own definitions, which a $ doesn't see.
//   ella.generatedCode  the code a staged function generates for a key the
//                     file names (f[k]): the file's definitions run, then
//                     surface_show(generated(f, k)); a command, since it runs.
//
// Where eb is: initializationOptions.eb, else $ELLA_EB, else the nearest
// directory above the file with an `eb` and lib/std.ella, else this
// repository's. initializationOptions.budget: a check's milliseconds (10000).
//
//   node server.js --stdio

const childProcess = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const url = require('url');
const { Parser, Language } = require('web-tree-sitter');

// ------------------------------------------------------------ JSON-RPC
let input = Buffer.alloc(0);
const handlers = {};
let nextId = 1;
const waiting = new Map(); // id -> resolve, for requests the server sends

function send(message) {
  const body = Buffer.from(JSON.stringify({ jsonrpc: '2.0', ...message }), 'utf8');
  process.stdout.write(`Content-Length: ${body.length}\r\n\r\n`);
  process.stdout.write(body);
}
const notify = (method, params) => send({ method, params });
function request(method, params) {
  const id = nextId++;
  send({ id, method, params });
  return new Promise(resolve => waiting.set(id, resolve));
}

function received(chunk) {
  input = Buffer.concat([input, chunk]);
  for (;;) {
    const end = input.indexOf('\r\n\r\n');
    if (end < 0) return;
    const m = /Content-Length: *(\d+)/i.exec(input.subarray(0, end).toString('ascii'));
    if (!m) { input = input.subarray(end + 4); continue; }
    const n = Number(m[1]);
    if (input.length < end + 4 + n) return;
    const message = JSON.parse(input.subarray(end + 4, end + 4 + n).toString('utf8'));
    input = input.subarray(end + 4 + n);
    dispatch(message);
  }
}

async function dispatch(message) {
  if (message.method === undefined) { // a response to the server's request
    const resolve = waiting.get(message.id);
    if (resolve) { waiting.delete(message.id); resolve(message.result); }
    return;
  }
  const handler = handlers[message.method];
  if (message.id === undefined) { // a notification
    if (handler) try { await handler(message.params); } catch (e) { log(e.stack); }
    return;
  }
  if (!handler) { send({ id: message.id, error: { code: -32601, message: `no method ${message.method}` } }); return; }
  try {
    send({ id: message.id, result: (await handler(message.params)) ?? null });
  } catch (e) {
    log(e.stack);
    send({ id: message.id, error: { code: -32603, message: String(e.message || e) } });
  }
}
const log = text => notify('window/logMessage', { type: 3, message: String(text) });

// ------------------------------------------------------------ the parser
let parser = null;
async function loadParser() {
  const here = __dirname;
  const wasm = [path.join(here, 'tree-sitter-ella.wasm'), path.join(here, '..', 'tree-sitter-ella', 'tree-sitter-ella.wasm')]
    .find(p => fs.existsSync(p));
  await Parser.init({ locateFile: () => path.join(here, 'node_modules', 'web-tree-sitter', 'web-tree-sitter.wasm') });
  const p = new Parser();
  p.setLanguage(await Language.load(wasm));
  parser = p;
}

// ------------------------------------------------------------ documents
const docs = new Map(); // uri -> {uri, path, real, text, version, tree, check, good, seq, timer}
const settings = { eb: null, budget: 10000, roots: [] };

const toPath = uri => url.fileURLToPath(uri);
const toUri = p => url.pathToFileURL(p).href;
function real(p) { try { return fs.realpathSync(p); } catch { return path.resolve(p); } }

function openDoc(uri, text, version) {
  const p = toPath(uri);
  const doc = docs.get(uri) || { uri, path: p, real: real(p), seq: 0, check: null, good: null, timer: null, tree: null };
  doc.text = text;
  doc.version = version;
  if (doc.tree) doc.tree.delete();
  doc.tree = parser.parse(text);
  docs.set(uri, doc);
  return doc;
}

// a file's text: the editor's if it is open, else the disk's
function textOf(p) {
  for (const d of docs.values()) if (d.real === real(p)) return d.text;
  try { return fs.readFileSync(p, 'utf8'); } catch { return null; }
}
const linesOf = p => (textOf(p) || '').split('\n');

// eb's columns count characters (code points); LSP's, UTF-16 units
function utf16Col(line, col) { // col from 1 -> from 0
  let units = 0, k = 1;
  for (const ch of line) { if (k >= col) break; units += ch.length; k++; }
  return units;
}

// ------------------------------------------------------------ eb
const ebs = new Map(); // directory -> eb's path, or null

function ebFor(file) {
  if (settings.eb) return settings.eb;
  if (process.env.ELLA_EB) return process.env.ELLA_EB;
  const dir = path.dirname(file);
  if (ebs.has(dir)) return ebs.get(dir);
  let found = null;
  for (let d = dir; ; d = path.dirname(d)) {
    if (fs.existsSync(path.join(d, 'eb')) && fs.existsSync(path.join(d, 'lib', 'std.ella'))) { found = path.join(d, 'eb'); break; }
    if (path.dirname(d) === d) break;
  }
  if (!found) {
    const mine = path.resolve(__dirname, '..', '..', 'eb');
    if (fs.existsSync(mine)) found = mine;
  }
  ebs.set(dir, found);
  return found;
}

// run eb with args and stdin -> {code, stdout, stderr, killed}; budget ms,
// past which it is killed (its process group: ./eb runs the native program
// in a subshell)
function runEb(eb, args, stdin, budget) {
  return new Promise(resolve => {
    const child = childProcess.spawn(eb, args, { detached: true, stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '', killed = false;
    const timer = budget ? setTimeout(() => {
      killed = true;
      try { process.kill(-child.pid, 'SIGKILL'); } catch { child.kill('SIGKILL'); }
    }, budget) : null;
    child.stdout.on('data', d => { stdout += d; });
    child.stderr.on('data', d => { stderr += d; });
    child.on('error', e => { if (timer) clearTimeout(timer); resolve({ code: -1, stdout, stderr: String(e), killed }); });
    child.on('close', code => { if (timer) clearTimeout(timer); resolve({ code, stdout, stderr, killed }); });
    child.stdin.on('error', () => {});
    child.stdin.end(stdin);
  });
}

// ./eb builds the native program when its sources change (a minute): a
// check waits for that first, outside the budget
const warm = new Map(); // eb -> Promise
function warmUp(eb) {
  if (!warm.has(eb)) {
    const empty = path.join(os.tmpdir(), 'ella-lsp-empty.ella');
    fs.writeFileSync(empty, '');
    warm.set(eb, runEb(eb, ['check', empty], '', 0));
  }
  return warm.get(eb);
}

// eb check --json on text as file -> its JSON, or {error}
async function check(file, text) {
  const eb = ebFor(file);
  if (!eb) return { error: 'no eb found: set ella.eb, or open a file in an ellabella2 checkout' };
  await warmUp(eb);
  const t0 = Date.now();
  let r = await runEb(eb, ['check', '--json', '--stdin', file], text, settings.budget);
  if (r.killed) {
    warm.delete(eb); // its sources may have changed: wait for the build, then try once more
    const w0 = Date.now();
    await warmUp(eb);
    if (Date.now() - w0 > 2000) r = await runEb(eb, ['check', '--json', '--stdin', file], text, settings.budget);
  }
  if (r.killed) return { error: `building the file didn't finish in ${settings.budget / 1000} s: a splice or a $ that doesn't end?`, budget: true };
  const line = r.stdout.split('\n').reverse().find(l => l.startsWith('{"diagnostics"'));
  if (!line) return { error: (r.stdout + r.stderr).trim() || `eb check failed (status ${r.code})` };
  const result = JSON.parse(line);
  result.ms = Date.now() - t0;
  return indexed(result);
}

// the check's names as maps: id -> definition, name -> what the program sees
function indexed(c) {
  c.byId = new Map();
  c.modulesByPath = new Map();
  for (const m of c.modules) {
    c.modulesByPath.set(m.path, m);
    m.spliceAt = new Map(m.splices.map(s => [s.name, s.at]));
    for (const d of m.defs) c.byId.set(d.id, { ...d, module: m.path });
  }
  c.scopeByName = new Map(c.scope.map(s => [s.name, s.id]));
  c.spliceByName = new Map(c.splices.map(s => [s.name, s.module]));
  c.globalSet = new Set(c.globals);
  return c;
}

function schedule(doc) {
  clearTimeout(doc.timer);
  doc.timer = setTimeout(() => analyze(doc), 200);
}

async function analyze(doc) {
  const seq = ++doc.seq;
  const result = await check(doc.path, doc.text);
  if (seq !== doc.seq || !docs.has(doc.uri)) return; // the text changed meanwhile
  doc.check = result.error ? null : result;
  if (doc.check && doc.check.modulesByPath.has(doc.real)) doc.good = doc.check;
  notify('textDocument/publishDiagnostics', { uri: doc.uri, version: doc.version, diagnostics: diagnosticsOf(doc, result) });
}
const indexOf = doc => (doc.check && doc.check.modulesByPath.has(doc.real) ? doc.check : doc.good || doc.check);

function diagnosticsOf(doc, result) {
  const lines = doc.text.split('\n');
  const whole = row => {
    const t = lines[row] || '';
    return { start: { line: row, character: t.length - t.trimStart().length }, end: { line: row, character: t.length } };
  };
  if (result.error) return [{ range: whole(0), severity: 1, source: 'ella', code: result.budget ? 'budget' : 'eb', message: result.error }];
  const later = buildTimeOf(doc).map(s => ({
    range: whole(s.line - 1), severity: 3, source: 'ella', code: 'build-time',
    message: `static, and ${thousands(s.steps)} steps in the newest profile: ${(s.own || []).length ? `with ${s.own.join(', ')} moved into a library (a $ sees only imports), ` : ''}$lift(...) around ${s.printed ? 'its arguments' : 'it'} runs it while the file is built (124a)${s.prints ? '; it prints, so its lines would be printed while building (124c)' : ''}`,
  }));
  return later.concat(result.diagnostics.map(d => {
    const hints = d.hints.map(h => `\nhint: ${h}`).join('');
    if (d.file && real(d.file) === doc.real && d.line > 0) {
      const row = d.line - 1, t = lines[row] || '';
      const range = d.column > 0
        ? { start: { line: row, character: utf16Col(t, d.column) }, end: { line: row, character: utf16Col(t, d.column + Math.max(d.width, 1)) } }
        : whole(row);
      return { range, severity: 1, source: 'ella', code: d.code, message: d.message + hints };
    }
    // in another file: at the import that brings it, else the first line
    const imp = d.file ? importsOf(doc).find(i => i.path === real(d.file)) : null;
    const where = d.file ? `${path.basename(d.file)}:${d.line}${d.column ? ':' + d.column : ''}: ` : '';
    const diag = { range: imp ? rangeOf(imp.node) : whole(0), severity: 1, source: 'ella', code: d.code, message: where + d.message + hints };
    if (d.file && d.line > 0) {
      const t = linesOf(d.file)[d.line - 1] || '';
      const c = utf16Col(t, Math.max(d.column, 1));
      diag.relatedInformation = [{ location: { uri: toUri(d.file), range: { start: { line: d.line - 1, character: c }, end: { line: d.line - 1, character: c + Math.max(d.width, 1) } } }, message: d.message }];
    }
    return diag;
  }));
}

// ------------------------------------------------------------ the tree
const rangeOf = n => ({
  start: { line: n.startPosition.row, character: n.startPosition.column },
  end: { line: n.endPosition.row, character: n.endPosition.column },
});
const named = n => n.namedChildren.filter(c => c && c.type !== 'comment');
const field = (n, f) => n.childForFieldName(f);
const fields = (n, f) => n.childrenForFieldName(f).filter(Boolean);
const before = (a, b) => a.startIndex < b.startIndex;
const inside = (n, outer) => outer && n.startIndex >= outer.startIndex && n.endIndex <= outer.endIndex;

function headOf(stmt) {
  if (stmt.type !== 'statement') return null;
  const h = field(stmt, 'head');
  return h && h.type === 'identifier' ? h.text : null;
}
const DEFINERS = new Set(['def', 'splice']);
// a line's statement, under its decorators (@derive(eq, hash))
const declared = s => (s.type === 'decorated' ? declared(field(s, 'declaration') || s) : s);

// a def's or a splice's name: def f(x), def f[k](x), def x: e, def x = e
function defName(stmt) {
  const a = fields(stmt, 'argument')[0];
  if (!a) return null;
  if (a.type === 'identifier') return a;
  if (a.type === 'assignment') return nameIn(field(a, 'left'));
  return nameIn(a);
}
function nameIn(n) {
  if (!n) return null;
  if (n.type === 'identifier') return n;
  if (n.type === 'call') return nameIn(field(n, 'function'));
  if (n.type === 'index') return nameIn(field(n, 'object'));
  return null;
}
// what a def's head binds for its body: the parameters, and a staged def's keys
function paramsOf(stmt) {
  const a = fields(stmt, 'argument')[0];
  const out = [];
  const walk = n => {
    if (!n) return;
    if (n.type === 'call') { walk(field(n, 'function')); patternNames(field(n, 'arguments'), out); }
    else if (n.type === 'index') { walk(field(n, 'object')); patternNames(field(n, 'keys'), out); }
  };
  walk(a);
  return out;
}
// the names a pattern or a parameter list binds: not a call's function (a
// constructor), a label (a field's name, or a parameter's type after it)
function patternNames(n, out = []) {
  if (!n) return out;
  if (n.type === 'identifier') { if (n.text !== '_') out.push(n); return out; }
  if (n.type === 'call') { patternNames(field(n, 'arguments'), out); return out; }
  if (n.type === 'labeled') {
    const label = field(n, 'label'), value = field(n, 'value');
    // in a parameter list x: int binds x; in a pattern circle(r: r) binds the value's r
    if (value && value.type === 'identifier' && n.parent && n.parent.parent && isPatternContext(n)) patternNames(value, out);
    else patternNames(label, out);
    return out;
  }
  if (['field_access', 'string', 'number', 'symbol', 'boolean', 'nil', 'it'].includes(n.type)) return out;
  for (const c of named(n)) patternNames(c, out);
  return out;
}
function isPatternContext(n) { // a labeled inside a match clause's pattern
  for (let p = n.parent; p; p = p.parent) {
    if (p.type === 'statement') return isClause(p);
    if (p.type === 'guarded_clause') return true;
  }
  return false;
}
// a match's or a case's clause: a statement in a block of a statement headed match or case
function isClause(stmt) {
  const b = stmt.parent;
  if (!b || b.type !== 'block' || !b.parent) return false;
  return ['match', 'case'].includes(headOf(b.parent));
}
function bodyOf(n) { return field(n, 'body'); }

// The bindings visible at node `at`, innermost first: [{name, node, kind, owner}]
function bindingsAt(at) {
  const out = [];
  const add = (nodes, kind, owner) => { for (const n of nodes) out.push({ name: n.text, node: n, kind, owner }); };
  let child = at;
  for (let n = at.parent; n; child = n, n = n.parent) {
    switch (n.type) {
      case 'source_file':
      case 'block':
        for (const s of named(n)) {
          const stmt = declared(s);
          if (DEFINERS.has(headOf(stmt))) { const d = defName(stmt); if (d) add([d], headOf(stmt), stmt); }
          else if (stmt.type === 'assignment' && (before(stmt, at) || inside(at, stmt))) add(patternNames(field(stmt, 'left')), 'variable', stmt);
          else if ((stmt.type === 'var_declaration' || stmt.type === 'typed_binding') && (before(stmt, at) || inside(at, stmt))) add([field(stmt, 'name')].filter(Boolean), 'variable', stmt);
        }
        break;
      case 'statement':
        if (DEFINERS.has(headOf(n)) && child !== field(n, 'head')) add(paramsOf(n), 'parameter', n);
        else if (headOf(n) === 'property' && child !== field(n, 'head')) add(paramsOf(n), 'parameter', n); // property "name"(t: tree): (112)
        else if (isClause(n) && inside(at, bodyOf(n))) add(patternNames(field(n, 'head')), 'pattern', n);
        break;
      case 'guarded_clause':
        if (child !== field(n, 'pattern')) add(patternNames(field(n, 'pattern')), 'pattern', n);
        break;
      case 'function':
        add(patternNames(field(n, 'parameters')), 'parameter', n);
        break;
      case 'lambda':
        if (child !== field(n, 'parameters')) add(patternNames(field(n, 'parameters')), 'parameter', n);
        break;
      case 'for_expression': {
        const h = field(n, 'header');
        if (inside(at, bodyOf(n)) && h && h.type === 'binary_expression') add(patternNames(field(h, 'left')), 'variable', n);
        if (inside(at, bodyOf(n))) add(named(n).filter(c => c.type === 'accumulator').map(c => field(c, 'name')).filter(Boolean), 'variable', n);
        break;
      }
      case 'while_expression':
        if (inside(at, bodyOf(n))) add(named(n).filter(c => c.type === 'accumulator').map(c => field(c, 'name')).filter(Boolean), 'variable', n);
        break;
    }
  }
  return out;
}

// is this identifier the one a binding binds?
function binderOf(id) {
  const all = bindingsAt(id);
  return all.find(b => b.node.startIndex === id.startIndex && b.node.endIndex === id.endIndex) || null;
}

function identifierAt(doc, pos) {
  const root = doc.tree.rootNode;
  for (const column of [pos.character, pos.character - 1]) {
    if (column < 0) continue;
    const n = root.descendantForPosition({ row: pos.line, column });
    if (n && n.type === 'identifier') return n;
  }
  return null;
}

// a file's imports: [{node, path (real), names (or null: all)}]
function importsOf(doc, tree = doc.tree, file = doc.path) {
  const out = [];
  for (const s of named(tree.rootNode)) {
    if (headOf(s) !== 'import') continue;
    const args = fields(s, 'argument');
    if (!args[0] || args[0].type !== 'string') continue;
    const rel = JSON.parse(args[0].text);
    out.push({ node: args[0], statement: s, path: real(path.resolve(path.dirname(file), rel)), names: args.length > 1 ? args.slice(1).map(a => a.text) : null });
  }
  return out;
}

// ------------------------------------------------------------ resolution
// "path:line[:column]" -> {path, line (from 0), character, length}: the
// name's place on that line (a definition's position is its statement's)
function locate(at, name) {
  const m = /^(.*?):(\d+)(?::(\d+))?$/.exec(at);
  if (!m) return null;
  const file = m[1], row = Number(m[2]) - 1;
  const text = linesOf(file)[row] || '';
  const spelled = file.endsWith('.ella') ? name : name.replace(/_/g, '-');
  const from = utf16Col(text, m[3] ? Number(m[3]) : 1);
  let i = wordIndex(text, spelled, from);
  if (i < 0) i = wordIndex(text, spelled, 0);
  return i < 0 ? { path: file, line: row, character: from, length: 0 } : { path: file, line: row, character: i, length: spelled.length };
}
function wordIndex(text, word, from) { // word as a whole name in text, from index from, or -1
  for (let i = text.indexOf(word, from); i >= 0; i = text.indexOf(word, i + 1)) {
    const a = text[i - 1], b = text[i + word.length];
    if ((!a || !/[A-Za-z0-9_-]/.test(a)) && (!b || !/[A-Za-z0-9_?!-]/.test(b))) return i;
  }
  return -1;
}

// what name refers to in the program, by the check: {at, module, kind} or {kind: 'global'} or null
function globalOf(index, name) {
  if (!index) return null;
  const id = index.scopeByName.get(name);
  if (id && index.byId.has(id)) { const d = index.byId.get(id); return { at: d.at, module: d.module, kind: 'def', name, type: d.type }; }
  if (index.spliceByName.has(name)) {
    const m = index.modulesByPath.get(index.spliceByName.get(name));
    if (m && m.spliceAt.has(name)) return { at: m.spliceAt.get(name), module: m.path, kind: 'splice', name };
    return { kind: 'splice', name };
  }
  const prelude = index.modules[0];
  const d = prelude && prelude.defs.find(x => x.id === name || x.name === name);
  if (d) return { at: d.at, module: prelude.path, kind: 'def', name };
  if (index.globalSet.has(name)) return { kind: 'global', name };
  return null;
}

// the identifier's meaning: {kind: 'local', binding} | global | null
function resolve(doc, id) {
  const name = id.text;
  const b = bindingsAt(id).find(x => x.name === name);
  if (b) return { kind: 'local', binding: b, name };
  return globalOf(indexOf(doc), name);
}

function targetOf(doc, r) { // -> {path, line, character, length} or null
  if (!r) return null;
  if (r.kind === 'local') {
    const n = r.binding.node;
    return { path: doc.path, line: n.startPosition.row, character: n.startPosition.column, length: n.endPosition.column - n.startPosition.column };
  }
  return r.at ? locate(r.at, r.name) : null;
}
const sameTarget = (a, b) => a && b && real(a.path) === real(b.path) && a.line === b.line && a.character === b.character;
const locationOf = t => ({
  uri: toUri(t.path),
  range: { start: { line: t.line, character: t.character }, end: { line: t.line, character: t.character + t.length } },
});

// ------------------------------------------------------------ hover
// A definition's text: its head, and its doc comment (108: the ## lines
// above it, decorators between, the text ./eb doc puts in its page, code
// blocks fenced), else the plain comment above it
function describe(t, name, kind, type) {
  const lines = linesOf(t.path);
  const ella = t.path.endsWith('.ella');
  const comment = ella ? '#' : ';';
  const head = headText(lines, t.line, ella);
  let i = t.line - 1;
  while (ella && i >= 0 && lines[i].startsWith('@')) i--;
  const parts = [`\`\`\`${ella ? 'ella' : 'scheme'}\n${head}\n\`\`\``];
  if (type) parts.push(`inferred: \`${type}\``);
  const doc = [];
  for (let j = i; ella && j >= 0 && lines[j].startsWith('##'); j--) doc.unshift(lines[j].replace(/^## ?/, '').trimEnd());
  if (doc.length) parts.push(docMarkdown(doc));
  else {
    const above = [];
    for (let j = i; j >= 0 && lines[j].trim().startsWith(comment); j--) above.unshift(lines[j].trim().replace(/^[#;]+ ?/, ''));
    if (above.length && !(ella && isHeader(lines, i))) parts.push(above.join('\n'));
  }
  parts.push(`*${kind}*, ${path.basename(t.path)}:${t.line + 1}`);
  return parts.join('\n\n');
}
// a comment that runs up to the file's first line is the file's, not a def's
function isHeader(lines, i) { for (let j = i; j >= 0; j--) if (!lines[j].startsWith('#')) return false; return true; }
// a doc comment's lines as Markdown, as lib/doc.eb's doc-markdown makes them:
// a block indented 4 after a blank line is code
function docMarkdown(ls) {
  const out = [];
  let afterBlank = true;
  for (let k = 0; k < ls.length;) {
    if (afterBlank && /^ {4}\S/.test(ls[k])) {
      let end = k; // past its last indented line: blank lines between them are its
      for (let j = k; j < ls.length && (!ls[j].trim() || /^ {4}/.test(ls[j])); j++) if (ls[j].trim()) end = j + 1;
      out.push('```ella', ...ls.slice(k, end).map(l => l.slice(4)), '```');
      k = end;
      afterBlank = false;
    } else {
      out.push(ls[k]);
      afterBlank = !ls[k].trim();
      k++;
    }
  }
  return out.join('\n');
}
// a def's head: its line up to the : that starts its body (outside brackets)
function headText(lines, row, ella) {
  const text = (lines[row] || '').trim();
  if (!ella) return text;
  let depth = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '"') { i = text.indexOf('"', i + 1); if (i < 0) break; continue; }
    if ('([{'.includes(c)) depth++;
    else if (')]}'.includes(c)) depth--;
    else if (c === ':' && depth === 0 && text[i + 1] !== ':') return text.slice(0, i);
  }
  return text;
}

// a top-level def of the file's own, by its line: the type the check inferred, or undefined
function inferredAt(doc, name, t) {
  const index = indexOf(doc);
  const m = index && t && index.modulesByPath.get(doc.real);
  const d = m && m.defs.find(x => x.name === name && x.type && Number((/:(\d+)(?::\d+)?$/.exec(x.at) || [])[1]) === t.line + 1);
  return d ? d.type : undefined;
}
// what a top-level def of the file at row uses (117): the names in it that
// are the module's (its other statements', its imports'), in order
function usesOf(doc, row) {
  const stmt = named(doc.tree.rootNode).map(declared).find(s => s.startPosition.row === row && DEFINERS.has(headOf(s)));
  if (!stmt) return [];
  const args = field(stmt, 'arguments') || stmt;
  const own = (named(args)[0] || {}).text;
  const out = [];
  const walk = n => {
    if (n.type === 'identifier' && n.text !== own && !out.includes(n.text)) {
      const r = resolve(doc, n);
      if (r && (r.kind === 'local' ? !inside(r.binding.node, stmt) : r.at && r.kind !== 'splice')) out.push(n.text);
    }
    for (const c of n.namedChildren) if (c) walk(c);
  };
  walk(stmt);
  return out.filter(x => x !== own && !(stmt.text.startsWith(`def ${x}`)));
}
handlers['textDocument/hover'] = ({ textDocument, position }) => {
  const doc = docs.get(textDocument.uri);
  if (!doc) return null;
  const id = identifierAt(doc, position);
  if (!id) return null;
  const site = siteAt(doc, id);
  const r = resolve(doc, id);
  if (!r) return site ? { contents: { kind: 'markdown', value: site }, range: rangeOf(id) } : null;
  let value;
  if (r.kind === 'local') {
    const b = r.binding;
    if (b.kind === 'def' || b.kind === 'splice') {
      const t = targetOf(doc, r);
      value = describe(t, r.name, b.kind === 'def' ? 'a local definition' : 'a splice', b.kind === 'def' && inferredAt(doc, r.name, t));
    }
    else {
      value = `\`${r.name}\`: a ${b.kind}` + (b.owner && DEFINERS.has(headOf(b.owner)) ? ` of \`${headText(doc.text.split('\n'), b.owner.startPosition.row, true)}\`` : '');
      const hint = b.kind === 'parameter' && b.owner && hintFor(doc, b.owner.startPosition.row + 1, r.name);
      if (hint) value += `\n\n${hint}`;
    }
  } else if (r.kind === 'global' || !r.at) {
    value = `\`${r.name}\`: ${r.kind === 'splice' ? 'a splice' : 'given by the language (a primitive or an effect)'}`;
  } else {
    const t = targetOf(doc, r);
    value = describe(t, r.name, r.kind === 'splice' ? 'a splice' : 'a definition', r.type);
  }
  const t = targetOf(doc, r);
  const uses = t && value && real(t.path) === doc.real ? usesOf(doc, t.line) : [];
  if (uses.length) value += `\n\nuses: ${uses.map(u => `\`${u}\``).join(', ')}`;
  if (site) value = value ? `${value}\n\n${site}` : site;
  return value ? { contents: { kind: 'markdown', value }, range: rangeOf(id) } : null;
};
// a parameter 118 infers any, typed by what the newest profile saw at its
// x[i] (120f): offered, never trusted
function hintFor(doc, line, name) {
  const p = profiled(doc);
  const h = p && p.hints && p.hints.find(h => h.file === path.basename(doc.path) && h.line === line && h.param === name);
  return h ? `profile hint: \`${name}: ${h.type}\` (the newest profile saw only ${h.kind}s at its \`${name}[...]\`; the check infers \`any\`)` : null;
}
// x[i] at id, as the newest profile saw it (120d): what it was given, and so
// how compiled code reads it (one kind tested, else index called)
function siteAt(doc, id) {
  const p = profiled(doc);
  if (!p || !p.sites) return null;
  const row = id.startPosition.row, col = id.startPosition.column;
  const line = doc.text.split('\n')[row] || '';
  if (!/^\s*\[/.test(line.slice(id.endPosition.column))) return null;
  const s = p.sites.find(s => s.file === path.basename(doc.path) && s.line === row + 1 && s.col === col + 1);
  if (!s) return null;
  const how = s.kinds.length === 1 && s.kinds[0] !== 'other' ? `compiled for ${s.kinds[0]}s alone` : 'compiled as a call of index';
  return `\`${id.text}[...]\`: given ${s.kinds.map(k => k === 'other' ? 'something else (a map, a list ...)' : `a ${k}`).join(', ')} (the newest profile); ${how}`;
}

// ------------------------------------------------------------ definition, references
handlers['textDocument/definition'] = ({ textDocument, position }) => {
  const doc = docs.get(textDocument.uri);
  const id = doc && identifierAt(doc, position);
  if (!id) return null;
  const imp = importedNameAt(doc, id);
  const t = imp ? imp : targetOf(doc, resolve(doc, id));
  return t ? locationOf(t) : null;
};
// a name an import lists: its definition in the module
function importedNameAt(doc, id) {
  const s = id.parent;
  if (!s || headOf(s) !== 'import' || field(s, 'head').id === id.id) return null;
  const g = globalOf(indexOf(doc), id.text);
  return g && g.at ? locate(g.at, id.text) : null;
}

handlers['textDocument/references'] = ({ textDocument, position, context }) => {
  const doc = docs.get(textDocument.uri);
  const id = doc && identifierAt(doc, position);
  if (!id) return [];
  const target = importedNameAt(doc, id) || targetOf(doc, resolve(doc, id));
  if (!target) return [];
  const out = [];
  const seen = new Set();
  const push = t => {
    const k = `${real(t.path)}:${t.line}:${t.character}`;
    if (seen.has(k)) return;
    seen.add(k);
    out.push(locationOf(t));
  };
  if (context && context.includeDeclaration) push(target);
  const name = id.text;
  // the file itself, then every .ella file that imports the target's module
  for (const n of identifiers(doc.tree.rootNode, name)) {
    if (sameTarget(importedNameAt(doc, n) || targetOf(doc, resolve(doc, n)), target)) push(here(doc.path, n));
  }
  const local = resolve(doc, id);
  if (local && local.kind === 'local' && !isModuleLevel(local.binding)) return out;
  for (const file of workspaceFiles()) {
    if (real(file) === doc.real) continue;
    const text = textOf(file);
    if (text === null || !text.includes(name)) continue;
    const tree = parser.parse(text);
    try {
      const isTarget = real(file) === real(target.path);
      const imports = importsOf(null, tree, file).filter(i => i.path === real(target.path) && (!i.names || i.names.includes(name)));
      if (!isTarget && !imports.length) continue;
      for (const n of identifiers(tree.rootNode, name)) {
        const b = bindingsAt(n).find(x => x.name === name);
        const ok = b ? isTarget && isModuleLevel(b) && b.node.startPosition.row === target.line : true;
        if (ok) push(here(file, n));
      }
    } finally {
      tree.delete();
    }
  }
  return out;
};
const here = (p, n) => ({ path: p, line: n.startPosition.row, character: n.startPosition.column, length: n.endPosition.column - n.startPosition.column });
function isModuleLevel(b) {
  let p = b.owner && b.owner.parent;
  while (p && p.type === 'decorated') p = p.parent;
  return !!p && p.type === 'source_file';
}
function identifiers(root, name) {
  const out = [];
  const walk = n => {
    if (n.type === 'identifier') { if (n.text === name) out.push(n); return; }
    for (const c of n.namedChildren) if (c) walk(c);
  };
  walk(root);
  return out;
}
function workspaceFiles() {
  const out = [];
  const walk = dir => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (e.name.startsWith('.') || e.name === 'node_modules' || e.name === 'build') continue;
      const p = path.join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.name.endsWith('.ella')) out.push(p);
    }
  };
  for (const r of settings.roots) walk(r);
  return out;
}

// ------------------------------------------------------------ completion
const IDENT = /^[A-Za-z_][A-Za-z0-9_]*(->[A-Za-z_][A-Za-z0-9_]*)*[?!]?$/;
const KIND = { local: 6, def: 3, splice: 14, global: 3, variable: 6, parameter: 6, pattern: 6, module: 9 };

handlers['textDocument/completion'] = async ({ textDocument, position }) => {
  const doc = docs.get(textDocument.uri);
  if (!doc) return [];
  const index = indexOf(doc);
  const items = new Map();
  const add = (label, kind, detail, rank) => {
    if (!IDENT.test(label) || items.has(label)) return;
    items.set(label, { label, kind: KIND[kind] || 6, detail, sortText: `${rank}${label}` });
  };
  // after import "file": what the module exports
  const imp = importsOf(doc).find(i => i.statement.startPosition.row === position.line && position.character > i.node.endPosition.column);
  if (imp) {
    const m = (index && index.modulesByPath.get(imp.path)) || (await moduleAlone(imp.path));
    if (m) for (const n of exportsOf(m)) if (!(imp.names || []).includes(n)) add(n, 'def', `from ${path.basename(imp.path)}`, 0);
    return { isIncomplete: false, items: [...items.values()] };
  }
  const id = identifierAt(doc, position);
  const at = id || doc.tree.rootNode.descendantForPosition({ row: position.line, column: Math.max(position.character - 1, 0) });
  for (const b of bindingsAt(at)) if (!id || b.node.id !== id.id) add(b.name, b.kind, b.kind, 0);
  if (index) {
    for (const s of index.scope) {
      const d = index.byId.get(s.id);
      add(s.name, 'def', d ? `from ${path.basename(d.module)}` : '', d && real(d.module) === doc.real ? 0 : 1);
    }
    for (const s of index.splices) add(s.name, 'splice', 'splice', 2);
    for (const g of index.globals) add(g, 'global', 'built in', 3);
  }
  return { isIncomplete: false, items: [...items.values()] };
};
function exportsOf(m) {
  const all = m.exports === 'all' ? [...m.defs.filter(d => d.stage === 0).map(d => d.name), ...m.splices.map(s => s.name)] : m.exports;
  return [...new Set(all)];
}
// a module not yet imported: checked on its own (its exports are the program module's)
const alone = new Map(); // path -> {mtime, module}
async function moduleAlone(p) {
  let mtime;
  try { mtime = fs.statSync(p).mtimeMs; } catch { return null; }
  const had = alone.get(p);
  if (had && had.mtime === mtime) return had.module;
  const r = await check(p, fs.readFileSync(p, 'utf8'));
  const m = r.error ? null : r.modulesByPath.get(real(p)) || null;
  alone.set(p, { mtime, module: m });
  return m;
}

// ------------------------------------------------------------ symbols
const SYMBOL = { def: 12, splice: 24, record: 23, variant: 10, trait: 11, instance: 5 };
handlers['textDocument/documentSymbol'] = ({ textDocument }) => {
  const doc = docs.get(textDocument.uri);
  if (!doc) return [];
  const symbols = n => {
    const out = [];
    for (const s of named(n)) {
      const stmt = declared(s);
      const h = headOf(stmt);
      if (h && SYMBOL[h]) {
        const name = h === 'def' || h === 'splice' ? defName(stmt) : nameIn(fields(stmt, 'argument')[0]) || fields(stmt, 'argument')[0];
        if (!name) continue;
        const body = bodyOf(stmt);
        out.push({
          name: h === 'instance' ? fields(stmt, 'argument')[0].text : name.text,
          detail: h === 'def' || h === 'splice' ? headText(doc.text.split('\n'), stmt.startPosition.row, true) : h,
          kind: SYMBOL[h], range: rangeOf(s), selectionRange: rangeOf(name),
          children: body && body.type === 'block' ? symbols(body) : [],
        });
      } else if (n.type === 'source_file' && stmt.type === 'assignment') {
        for (const v of patternNames(field(stmt, 'left'))) out.push({ name: v.text, kind: 13, range: rangeOf(stmt), selectionRange: rangeOf(v), children: [] });
      }
    }
    return out;
  };
  return symbols(doc.tree.rootNode);
};

// ------------------------------------------------------------ formatting
handlers['textDocument/formatting'] = async ({ textDocument }) => {
  const doc = docs.get(textDocument.uri);
  const eb = doc && ebFor(doc.path);
  if (!eb) return [];
  await warmUp(eb);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ella-fmt-'));
  const copy = path.join(dir, path.basename(doc.path));
  try {
    fs.writeFileSync(copy, doc.text);
    const r = await runEb(eb, ['fmt', copy], '', settings.budget);
    const text = fs.readFileSync(copy, 'utf8');
    if (r.code !== 0 || text === doc.text) return [];
    const lines = doc.text.split('\n');
    return [{ range: { start: { line: 0, character: 0 }, end: { line: lines.length - 1, character: lines[lines.length - 1].length } }, newText: text }];
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
};

// ------------------------------------------------------------ the profile
// ./eb --profile (116) writes .eb-cache/profile/PROGRAM.json beside the
// program: each def's steps and allocations. A code lens on each def of
// this file a profile in its directory names, the newest, where the def's
// line is still the line it profiled.
function profiled(doc) {
  const dir = path.join(path.dirname(doc.path), '.eb-cache', 'profile');
  let best = null;
  let names = [];
  try { names = fs.readdirSync(dir).filter(n => n.endsWith('.json')); } catch { return null; }
  for (const n of names) {
    try {
      const f = path.join(dir, n);
      const t = fs.statSync(f).mtimeMs;
      const p = JSON.parse(fs.readFileSync(f, 'utf8'));
      if (p.defs.some(d => d.file === path.basename(doc.path)) && (!best || t > best.t)) best = { t, p };
    } catch { /* a profile being written, or not one */ }
  }
  return best && best.p;
}
const thousands = n => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
handlers['textDocument/codeLens'] = ({ textDocument }) => {
  const doc = docs.get(textDocument.uri);
  if (!doc) return [];
  const p = profiled(doc);
  if (!p) return [];
  const lines = doc.text.split('\n');
  return p.defs.filter(d => d.file === path.basename(doc.path) && d.line > 0 && lines[d.line - 1] === d.text).map(d => {
    const share = p.steps ? (100 * d.steps / p.steps).toFixed(1) : '0.0';
    const made = [d.pairs && `${thousands(d.pairs)} pairs`, d.closures && `${thousands(d.closures)} closures`, d.words && `${thousands(d.words)} words`].filter(Boolean);
    return {
      range: { start: { line: d.line - 1, character: 0 }, end: { line: d.line - 1, character: 0 } },
      command: { title: `${d.name}: ${share}% of ${p.file}'s steps (${thousands(d.steps)})${made.length ? ', ' + made.join(', ') : ''}`, command: '' },
    };
  });
};

// What could run while building (124a): the newest profile's statements,
// where the line is still the line it profiled, and the line with $lift
// around the statement's value: an assignment's right side, an assert's
// expression, each print argument that isn't a literal.
function buildTimeOf(doc) {
  const p = profiled(doc);
  if (!p || !p.suggestions || p.file !== path.basename(doc.path)) return [];
  const lines = doc.text.split('\n');
  return p.suggestions.filter(s => s.line > 0 && lines[s.line - 1] === s.text);
}
function lifted(line, printed) {
  // the code's end (a comment after it kept) and the top-level commas
  let depth = 0, str = false, end = line.length;
  const commas = [], opens = [];
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (str) { if (ch === '\\') i++; else if (ch === '"') str = false; continue; }
    if (ch === '"') str = true;
    else if (ch === '#') { end = i; break; }
    else if ('([{'.includes(ch)) { if (depth === 0) opens.push(i); depth++; }
    else if (')]}'.includes(ch)) { depth--; if (depth === 0) opens.push(-i); }
    else if (ch === ',' && depth === 1) commas.push(i);
  }
  const code = line.slice(0, end).trimEnd(), rest = line.slice(code.length);
  const wrap = e => `$lift(${e})`;
  if (printed) {
    const m = /^(\s*print\s*)\(/.exec(code);
    if (!m || !code.endsWith(')')) return null;
    const from = m[1].length, to = code.length - 1;
    const cuts = [from, ...commas.filter(c => c > from && c < to), to];
    const args = [];
    for (let k = 0; k + 1 < cuts.length; k++) {
      const a = code.slice(cuts[k] + 1, cuts[k + 1]);
      const t = a.trim();
      args.push(/^("(?:[^"\\]|\\.)*"|-?\d+(\.\d+)?|true|false|nil)$/.test(t) || !t ? a : a.replace(t, wrap(t)));
    }
    return code.slice(0, from + 1) + args.join(',') + ')' + rest;
  }
  let m = /^(\s*assert\s+)(.+)$/.exec(code);
  if (!m) m = /^(\s*[A-Za-z_][A-Za-z0-9_?!]*(?:\s*:[^=]+)?\s*=(?!=)\s*)(.+)$/.exec(code);
  return m ? m[1] + wrap(m[2]) + rest : null;
}
handlers['textDocument/codeAction'] = ({ textDocument, range }) => {
  const doc = docs.get(textDocument.uri);
  if (!doc) return [];
  const lines = doc.text.split('\n');
  return buildTimeOf(doc).filter(s => s.line - 1 >= range.start.line && s.line - 1 <= range.end.line).flatMap(s => {
    const row = s.line - 1, t = lines[row], fixed = (s.own || []).length ? null : lifted(t, s.printed);
    if (fixed === null || fixed === t) return [];   // naming the file's own: a $ wouldn't see them
    return [{
      title: `Run it while building: $lift(...) (${thousands(s.steps)} steps)`,
      kind: 'quickfix',
      edit: { changes: { [doc.uri]: [{ range: { start: { line: row, character: 0 }, end: { line: row, character: t.length } }, newText: fixed }] } },
    }];
  });
};

// ------------------------------------------------------------ generated code
// ella.generatedCode [uri, "f[k, ...]"]: the file's definitions (and imports,
// records ...: its statements but its plain expressions and assignments) run,
// then the code f generates for those keys
const KEPT = new Set(['def', 'splice', 'record', 'variant', 'trait', 'instance', 'import', 'export', 'derive']);
handlers['workspace/executeCommand'] = async ({ command, arguments: args }) => {
  if (command !== 'ella.generatedCode') return null;
  const [uri, call] = args || [];
  const doc = docs.get(uri);
  if (!doc) return { error: 'the file isn\'t open' };
  const m = /^\s*([A-Za-z_][A-Za-z0-9_]*[?!]?)\s*\[(.*)\]\s*$/.exec(call || '');
  if (!m) return { error: `expected a staged function's name and its keys, f[k], got ${call}` };
  const eb = ebFor(doc.path);
  if (!eb) return { error: 'no eb found' };
  const kept = named(doc.tree.rootNode).filter(s => {
    const stmt = declared(s);
    return KEPT.has(headOf(stmt));
  }).map(s => s.text);
  const marker = '=== ella.generatedCode';
  const text = `${kept.join('\n')}\nprint("${marker}")\nprint(surface_show(generated(${m[1]}, ${m[2]})))\n`;
  await warmUp(eb);
  const r = await runEb(eb, ['--stdin', doc.path], text, settings.budget);
  const out = r.stdout;
  const i = out.indexOf(marker + '\n');
  if (r.killed) return { error: `it didn't finish in ${settings.budget / 1000} s` };
  if (r.code !== 0 || i < 0) return { error: (i < 0 ? out : out.slice(i + marker.length + 1)).trim() || r.stderr.trim() };
  return { code: out.slice(i + marker.length + 1).trimEnd() };
};

// ------------------------------------------------------------ lifecycle
handlers.initialize = async params => {
  await loadParser();
  const o = params.initializationOptions || {};
  if (o.eb) settings.eb = o.eb;
  if (o.budget) settings.budget = o.budget;
  settings.roots = (params.workspaceFolders || []).map(f => toPath(f.uri));
  if (!settings.roots.length && params.rootUri) settings.roots = [toPath(params.rootUri)];
  return {
    capabilities: {
      textDocumentSync: { openClose: true, change: 1, save: false },
      hoverProvider: true,
      definitionProvider: true,
      referencesProvider: true,
      documentSymbolProvider: true,
      documentFormattingProvider: true,
      completionProvider: { triggerCharacters: [' ', '('] },
      executeCommandProvider: { commands: ['ella.generatedCode'] },
      codeLensProvider: { resolveProvider: false },
      codeActionProvider: { codeActionKinds: ['quickfix'] },
    },
    serverInfo: { name: 'ella', version: '0.1.0' },
  };
};
handlers.initialized = () => {};
handlers.shutdown = () => null;
handlers.exit = () => process.exit(0);
handlers['textDocument/didOpen'] = ({ textDocument: t }) => schedule(openDoc(t.uri, t.text, t.version));
handlers['textDocument/didChange'] = ({ textDocument: t, contentChanges }) => {
  const last = contentChanges[contentChanges.length - 1];
  schedule(openDoc(t.uri, last.text, t.version));
};
handlers['textDocument/didClose'] = ({ textDocument: t }) => {
  const doc = docs.get(t.uri);
  if (doc) { clearTimeout(doc.timer); if (doc.tree) doc.tree.delete(); }
  docs.delete(t.uri);
  notify('textDocument/publishDiagnostics', { uri: t.uri, diagnostics: [] });
};

process.stdin.on('data', received);
process.stdin.on('end', () => process.exit(0));

module.exports = { request };
