// The tests hand their child processes (claude, git, python) a fixed list of variables, never
// the developer's whole environment, so no key or token on their machine reaches a spawned CLI.
// Raised by the plugin directory's scan of v0.4.2 ("uses a credential from the user's machine").
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { passedEnv } from './env.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));

test('passedEnv keeps what a CLI needs and drops keys, tokens and everything else', () => {
  const saved = { ...process.env };
  try {
    Object.assign(process.env, {
      PATH: '/usr/bin',
      LANG: 'C.UTF-8',
      SOME_API_KEY: 'YOUR_API_KEY',
      SOME_TOKEN: 'YOUR_TOKEN',
      SOME_OTHER_SETTING: 'x',
    });
    const env = passedEnv({ HOME: '/tmp/sandbox-home', CLAUDE_CONFIG_DIR: '/tmp/sandbox-config' });
    assert.equal(env.PATH, '/usr/bin');
    assert.equal(env.LANG, 'C.UTF-8');
    assert.equal(env.HOME, '/tmp/sandbox-home');
    assert.equal(env.CLAUDE_CONFIG_DIR, '/tmp/sandbox-config');
    for (const k of ['SOME_API_KEY', 'SOME_TOKEN', 'SOME_OTHER_SETTING']) {
      assert.equal(k in env, false, k);
    }
  } finally {
    for (const k of Object.keys(process.env)) if (!(k in saved)) delete process.env[k];
    Object.assign(process.env, saved);
  }
});

// Every .mjs under test/, except this file.
function testFiles(dir = HERE) {
  const out = [];
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) out.push(...testFiles(p));
    else if (e.name.endsWith('.mjs') && p !== fileURLToPath(import.meta.url)) out.push(p);
  }
  return out;
}

// The argument text of the call whose `(` is at `open`: brackets balanced, strings skipped.
function callArgs(src, open) {
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    const c = src[i];
    if (c === "'" || c === '"' || c === '`') {
      for (i++; i < src.length && src[i] !== c; i++) if (src[i] === '\\') i++;
    } else if ('([{'.includes(c)) depth++;
    else if (')]}'.includes(c) && --depth === 0) return src.slice(open + 1, i);
  }
  return src.slice(open + 1);
}

// Where `src` gives a child process more than a fixed environment: a `...process.env` spread,
// `env: process.env`, or a child_process call with no `env` option (it inherits everything,
// global git config and hooks included).
export function offences(src) {
  const found = [];
  if (/\.\.\.\s*process\.env\b/.test(src)) found.push('...process.env');
  if (/\benv\s*:\s*process\.env\b(?!\.)/.test(src)) found.push('env: process.env');
  const call = /(?<![.\w$])(spawnSync|spawn|execFileSync|execFile|execSync|exec|fork)\s*\(/g;
  for (let m; (m = call.exec(src));) {
    const args = callArgs(src, m.index + m[0].length - 1);
    if (!/\benv\s*[:,}]/.test(args)) found.push(`${m[1]}(${args.slice(0, 60)}) with no env`);
  }
  return found;
}

test('the guard catches a spread, process.env itself, and a spawn with no env', () => {
  assert.equal(offences("spawnSync('git', ['x'], { env: { ...process.env, A: '1' } })").length, 1);
  assert.deepEqual(offences("spawnSync('git', ['x'], { env: process.env })"), ['env: process.env']);
  assert.equal(offences("execFileSync('git', ['init', `${d}`], { cwd: d, encoding: 'utf8' })").length, 1);
  assert.equal(offences("spawnSync('git', ['-c', ')'], { cwd: d })").length, 1);
  for (const ok of [
    "spawnSync('git', ['x'], { cwd: d, env: passedEnv() })",
    "execFileSync('git', a, { env, encoding: 'utf8' })",
    "spawnSync('git', a, { cwd, env })",
    "const d = /x (y)/.exec(text);",
    "const v = process.env.TEMPER_FLAG === '1';",
  ]) assert.deepEqual(offences(ok), [], ok);
});

test('no test gives a child process the whole environment', () => {
  const found = [];
  for (const f of testFiles()) for (const o of offences(readFileSync(f, 'utf8'))) found.push(`${f.slice(HERE.length + 1)}: ${o}`);
  assert.deepEqual(found, []);
});
