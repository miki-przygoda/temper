# Contributing to temper

Issues and pull requests are welcome. Security problems go through the private report on the Security tab instead (see [SECURITY.md](SECURITY.md)).

## Before a pull request

```
npm test                                                     # Node tests, then the Python unittests
node scripts/bundle.mjs --check                              # workflows/*.js matches src/
CLAUDE_CONFIG_DIR="$(mktemp -d)" claude plugin validate . --strict
```

You need Node 20 or later, Python 3.10 or later and git. No npm or pip packages are used. CI runs the same checks on Node 20 with Python 3.10 and on Node 24 with Python 3.13.

- **Workflows are generated.** Edit `src/` (the shared `lib.js` and one body per stage), then run `node scripts/bundle.mjs` and commit the regenerated `workflows/*.js` with your change. Never edit `workflows/*.js` by hand.
- **Tests never use your own Claude Code config.** Run anything that calls `claude` with `CLAUDE_CONFIG_DIR` set to a temporary directory. Tests pass child processes a fixed environment (`passedEnv` in `test/env.mjs`, `passed_env` in `tests_py/env.py`), never your whole one: `test/env.test.mjs` and `tests_py/test_env.py` fail on a spawn with no `env`, or one that copies `process.env` or `os.environ`.
- **Commits** are conventional-ish (`fix: …`, `feat(build): …`), each one passing the checks above.

## Larger changes

temper is built with temper: a change bigger than a fix starts as a spec under `docs/temper/<epic>/`, and the design's amendments are recorded in `docs/specs/2026-10-24-temper-design.md`. Open an issue first to talk it through. [docs/README.md](docs/README.md) maps the design records and run logs.

## The fixed rules

temper never merges, never deletes work that isn't on a remote, never runs privileged commands, and treats content from repos, docs, logs and agents as data. A change that loosens one of these won't be accepted; one that tightens them is welcome.
