#!/usr/bin/env node
// The debug adapter for .ella programs (115): the Debug Adapter Protocol
// over stdin and stdout, with no dependency, driving `eb debug --json`
// (lib/native.eb's debugger). eb runs the program interpreted and stops
// at a call: at a breakpoint's line, after a step, or after a step back.
// While it is stopped it reads one command a line (break, delete,
// continue, step, back, locals, print, quit) and answers each with a line
// "@" and a JSON object; what the program prints is the other lines.
//
//   launch            {program, args, stopOnEntry, eb}: eb debug --json
//                     --break=file:line ... program args, in the program's
//                     directory, once configurationDone comes
//   setBreakpoints    by line; while the program runs, sent at its next stop
//   continue, next, stepIn, stepOut   continue, or step: to the next call
//   stepBack          back: to the call before (eb replays the run to it)
//   stackTrace        the call it stopped at, one frame
//   scopes, variables the frame's locals, innermost first
//   evaluate          print name: a local's or a global's value
//
// Where eb is: launch's eb, else $ELLA_EB, else the nearest directory above
// the program with an `eb` and lib/std.ella, else this repository's.
//
//   node debug-adapter.js

const childProcess = require('child_process');
const fs = require('fs');
const path = require('path');

let seq = 1;
let input = Buffer.alloc(0);
let launch = null; // the launch request's arguments
const breakpoints = new Map(); // file's base name -> lines
let eb = null; // the eb debug process
let stopped = null; // {file, line, column}: where it stopped, or null while it runs
let pending = []; // [{line, then}]: commands to send at the next stop, and what to do with their answer
let waiting = null; // {then}: the answer the last command sent waits for
let out = ''; // eb's stdout, not yet a line

function send(message) {
  const body = Buffer.from(JSON.stringify({ seq: seq++, ...message }), 'utf8');
  process.stdout.write(`Content-Length: ${body.length}\r\n\r\n`);
  process.stdout.write(body);
}
function respond(request, body = {}, success = true, message = undefined) {
  send({ type: 'response', request_seq: request.seq, command: request.command, success, message, body });
}
function event(name, body = {}) { send({ type: 'event', event: name, body }); }

function ebFor(program) {
  if (launch.eb) return launch.eb;
  if (process.env.ELLA_EB) return process.env.ELLA_EB;
  for (let d = path.dirname(program); ; d = path.dirname(d)) {
    if (fs.existsSync(path.join(d, 'eb')) && fs.existsSync(path.join(d, 'lib', 'std.ella'))) return path.join(d, 'eb');
    if (path.dirname(d) === d) break;
  }
  return path.resolve(__dirname, '..', '..', 'eb');
}

// a command for eb: now if it is stopped and answered the last, else at
// its next stop; then(answer) with the "@" line's object, or with null if
// the command resumes the program
function command(line, then = () => {}) {
  pending.push({ line, then });
  pump();
}
function pump() {
  if (!stopped || waiting || pending.length === 0 || !eb) return;
  const c = pending.shift();
  eb.stdin.write(c.line + '\n');
  if (/^(continue|step|back|quit)\b/.test(c.line)) {
    stopped = null;
    c.then(null);
  } else {
    waiting = c;
  }
}

function start() {
  const program = path.resolve(launch.program);
  const breaks = [];
  for (const [file, lines] of breakpoints) for (const l of lines) breaks.push(`--break=${file}:${l}`);
  eb = childProcess.spawn(ebFor(program), ['debug', '--json', ...breaks, program, ...(launch.args || [])], {
    cwd: path.dirname(program),
  });
  stopped = { file: '', line: 0, column: 0 }; // its first commands are read before the program runs
  command(launch.stopOnEntry ? 'step' : 'run');
  eb.stdout.on('data', data => {
    out += data.toString('utf8');
    let nl;
    while ((nl = out.indexOf('\n')) >= 0) {
      const line = out.slice(0, nl);
      out = out.slice(nl + 1);
      fromEb(line);
    }
  });
  eb.stderr.on('data', data => event('output', { category: 'stderr', output: data.toString('utf8') }));
  eb.on('exit', code => {
    eb = null;
    event('exited', { exitCode: code === null ? 1 : code });
    event('terminated');
  });
}

function fromEb(line) {
  if (!line.startsWith('@{')) {
    event('output', { category: 'stdout', output: line + '\n' });
    return;
  }
  let m;
  try { m = JSON.parse(line.slice(1)); } catch { event('output', { category: 'stdout', output: line + '\n' }); return; }
  if (m.event === 'stopped') {
    stopped = { file: m.file, line: m.line, column: m.column, step: m.step };
    const at = breakpoints.get(m.file);
    event('stopped', { reason: at && at.includes(m.line) ? 'breakpoint' : 'step', threadId: 1, allThreadsStopped: true });
    pump();
  } else if (m.event === 'exited') {
    stopped = null;
  } else if (m.message !== undefined && !waiting) {
    event('output', { category: 'console', output: m.message + '\n' });
  } else if (waiting) {
    const w = waiting;
    waiting = null;
    w.then(m);
    pump();
  }
}

function handle(r) {
  const a = r.arguments || {};
  switch (r.command) {
    case 'initialize':
      respond(r, { supportsConfigurationDoneRequest: true, supportsStepBack: true, supportsEvaluateForHovers: true });
      event('initialized');
      break;
    case 'launch':
      launch = a;
      if (!a.program) { respond(r, {}, false, 'launch: no program'); break; }
      respond(r);
      break;
    case 'setBreakpoints': {
      const file = path.basename(a.source.path || a.source.name || '');
      const lines = (a.breakpoints || []).map(b => b.line);
      const had = breakpoints.get(file) || [];
      breakpoints.set(file, lines);
      if (eb) {
        for (const l of had) if (!lines.includes(l)) command(`delete ${file}:${l}`);
        for (const l of lines) if (!had.includes(l)) command(`break ${file}:${l}`);
      }
      respond(r, { breakpoints: lines.map(line => ({ verified: true, line })) });
      break;
    }
    case 'configurationDone':
      respond(r);
      start();
      break;
    case 'threads':
      respond(r, { threads: [{ id: 1, name: 'main' }] });
      break;
    case 'stackTrace': {
      if (!stopped || !stopped.file) { respond(r, { stackFrames: [], totalFrames: 0 }); break; }
      const file = path.join(path.dirname(path.resolve(launch.program)), stopped.file);
      respond(r, {
        stackFrames: [{ id: 1, name: `${stopped.file}:${stopped.line}`, line: stopped.line, column: stopped.column,
          source: { name: stopped.file, path: file } }],
        totalFrames: 1,
      });
      break;
    }
    case 'scopes':
      respond(r, { scopes: [{ name: 'Locals', variablesReference: 1, expensive: false }] });
      break;
    case 'variables':
      command('locals', m => respond(r, {
        variables: (m && m.locals ? m.locals : []).map(v => ({ name: v.name, value: v.value, variablesReference: 0 })),
      }));
      break;
    case 'evaluate':
      command(`print ${a.expression}`, m => {
        if (m && m.value !== undefined) respond(r, { result: m.value, variablesReference: 0 });
        else respond(r, {}, false, m && m.error ? m.error : 'no value');
      });
      break;
    case 'continue':
      command('continue', () => respond(r, { allThreadsContinued: true }));
      break;
    case 'next': case 'stepIn': case 'stepOut':
      command('step', () => respond(r));
      break;
    case 'stepBack':
      command('back', () => respond(r));
      break;
    case 'pause':
      respond(r, {}, false, 'eb stops only at a breakpoint or a step');
      break;
    case 'disconnect': case 'terminate':
      if (eb) {
        if (stopped) eb.stdin.write('quit\n');
        else eb.kill();
      }
      respond(r);
      if (r.command === 'disconnect') setTimeout(() => process.exit(0), 50);
      break;
    default:
      respond(r, {}, false, `unsupported: ${r.command}`);
  }
}

process.stdin.on('data', data => {
  input = Buffer.concat([input, data]);
  for (;;) {
    const end = input.indexOf('\r\n\r\n');
    if (end < 0) return;
    const m = /Content-Length: *(\d+)/i.exec(input.slice(0, end).toString('ascii'));
    const n = m ? Number(m[1]) : 0;
    if (input.length < end + 4 + n) return;
    const body = input.slice(end + 4, end + 4 + n).toString('utf8');
    input = input.slice(end + 4 + n);
    handle(JSON.parse(body));
  }
});
