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

test('no test spreads process.env into a child process', () => {
  const files = [];
  for (const dir of [HERE, join(HERE, 'acceptance')]) {
    for (const f of readdirSync(dir)) if (f.endsWith('.mjs') && f !== 'env.test.mjs') files.push(join(dir, f));
  }
  const offenders = files.filter((f) => /\.\.\.\s*process\.env\b/.test(readFileSync(f, 'utf8')));
  assert.deepEqual(offenders, []);
});
