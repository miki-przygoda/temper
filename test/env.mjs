// The variables a test passes to a child process (claude, git, python): only what those CLIs
// need to run, plus the test's own `extra`. Never the developer's whole environment, so no key
// or token on their machine reaches a spawned CLI (the plugin directory's scan of v0.4.2).
import { devNull } from 'node:os';

const PASSED = [
  'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TERM', 'TMPDIR', 'TZ',
  'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
];

export function passedEnv(extra = {}) {
  const env = {};
  for (const k of PASSED) if (process.env[k] !== undefined) env[k] = process.env[k];
  return { ...env, ...extra };
}

// passedEnv for a child that runs git: no global or system git config (signing, hooks, aliases,
// templates) and no credential prompt.
export function gitEnv(extra = {}) {
  return passedEnv({ GIT_CONFIG_GLOBAL: devNull, GIT_CONFIG_NOSYSTEM: '1', GIT_TERMINAL_PROMPT: '0', ...extra });
}
