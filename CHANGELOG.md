# Changelog

0.2 and 0.3 have their full record in `docs/temper/v0-2/` and `docs/temper/v0-3/` (spec, plan, log and PR body), and the design changes up to 0.3.1 are the amendments (A1 to A34) in `docs/specs/2026-10-24-temper-design.md`. From 0.3.1 on, this file is the record.

## 0.4.5 (22 Dec 2026)

- **A slow wrapped statusline no longer leaves processes behind, and is given up on after 2 s whatever it leaves running.** On a timeout only the `/bin/sh` was killed, so a compound command's children kept running and every slow refresh added more (SECOND-SAFETY-9). The command now runs in a process group of its own, in the caller's session, so it keeps the controlling terminal (`stty size </dev/tty` works). The timeout kills the whole group and then closes the pipes rather than wait on them, so a child that left the group with the command's stdout open no longer holds the statusline past its budget. The group sits in the terminal's background, so `SIGTTOU` is ignored there: a command the shell execs directly that sets terminal modes (uutils `stty size` does) goes ahead as before instead of stopping. That holds for direct exec only: a shell can reset `SIGTTOU` to default in the commands it forks (macOS `/bin/sh` and zsh do), so a compound command that sets terminal modes may stop and wait out the 2 s timeout.
- **The permission-mode warning says `'unknown'` when the hook input has no mode.** An input without the field, or with an empty or non-string one, used to print `'None'`; it now prints `'unknown'`.

## 0.4.4 (17 Dec 2026)

- **The statusline works from a config path with a `'` in it.** `install_statusline.py` wrote `python3 '<path>'` with the path unescaped, so a quote in it gave a command the shell couldn't parse (and the rest of the path was read as shell). Each `'` is now escaped as `shlex.quote` does; any other path gives the same command as before.
- **Every test now hands child processes the fixed environment, as 0.4.3 said.** 0.4.3 fixed three acceptance tests, but other Python tests still copied `os.environ` into their children and other node tests spawned with no `env` at all, so they inherited everything, global git config and hooks included. Every test now passes the fixed list (`test/env.mjs`, and `tests_py/env.py` for Python), with git's global and system config switched off where git runs. `test/env.test.mjs` now also refuses a spawn with no `env` and `env: process.env`, and `tests_py/test_env.py` refuses a subprocess call with no `env=`, a copy of `os.environ`, and `os.environ` patched without `clear=True`.
- **Cleanup does less work, with the same answers.** It judged a branch twice when its worktree sat at the branch's tip, which is the usual case. The README and the script's notes now name the rebased-branch routes it has accepted since 0.4.2, and the git version they need (2.40).
- **The icon is back**, with a contributing guide, issue and pull request templates and a map of the docs (#20).

## 0.4.3 (3 Dec 2026)

- **Tests no longer hand child processes the whole environment.** Three acceptance tests started `claude`, `git` and `python` with the developer's full environment, so any key or token in it reached them. They now pass a fixed list (`test/env.mjs`) plus their own sandbox `HOME` and config dir, and `test/env.test.mjs` refuses any test that spreads `process.env` into a child process. Raised by the plugin directory's scan of v0.4.2; nothing secret was in the repo.
- **No icon.** `.claude-plugin/icon.png` and the `icon` field are gone: the directory holds a version that refers to an image from an organisation that isn't Verified (#18).

## 0.4.2 (1 Dec 2026)

- **Cleanup recognises the task branches of an epic that was rebased before it merged.** Their commits are on the default branch under new shas, so "an ancestor of the default branch" never held and every one was refused. `cleanup_check.py` now also accepts a branch with no merge commit whose every commit has a whitespace-exact patch-id twin on the default branch (`how: patch-id`), or, once the epic's own ref is merged, whose every leftover commit and whole tip apply to the default branch as a no-op under `git merge-tree --write-tree` with no merge driver on a changed path (`how: merge-tree`). Both need git 2.40+; every error refuses. The patches are built with every diff setting that could change them pinned. The skill never uses `-D`: for such a branch it offers the user `git update-ref -d refs/heads/<branch> <tip>`, which refuses if the branch moved, and an earlier "clean everything up" does not count as their answer. The git-safety scanner now strips only the `check-attr … 'merge'` argument run, so a real merge on the same line is still caught (#16).

## 0.4.1 (29 Nov 2026)

- **The baseline tip is never read from free text.** The build's baseline step reports the commit it gated, and a baseline agent that put prose in that field made the workflow block with `tip-mismatch`, costing a relaunch each time. The reported tip now counts only as a full sha (trimmed, lowercased; 40 or 64 hex). Anything else is treated as no tip reported and ignored, and the agent's own git comparison and gate result decide. A full sha that differs from the launch's tip still blocks as `tip-mismatch`. The prompt asks for the sha alone (#14).

## 0.4.0 (6 Nov 2026)

Every addition is opt-in. With none of the new fields, every prompt and schema is byte-identical to the previous commit's, so runs in flight keep their resume caches. One thing changes with no field: blocked entries gain `cause`. Upgrade between runs.

- **`task_checks`.** `each` (the default) or `none`: `none` skips the per-task checker and leaves review to stage 4's sweep.
- **`stop_after`.** `wave:<n>`, `waves`, `checkpoint`, `behaviour-spec` or `acceptance` returns status `stopped` there, with `{at, done_now, commits, flaky_reruns}`. Prompts don't change, so a later launch replays.
- **`gate_slots` in the build.** A wave runs in chunks of that size, with one merge per wave. Without it, a wave runs whole.
- **`scripts/run_script.py`.** A stage's bundle with its args inlined, for args over 32 KB. The run skill launches it with `scriptPath`.
- **Block causes.** Blocked entries carry `cause` where temper knows it: `nothing`, `merge-conflict`, `gate-after-merge`, `base-red`, `tip-mismatch`, `owns-refused` and `owns`. `impl_cause: true` adds an optional cause enum to the implementer's schema. `scripts/blocks_report.py <specs_dir>` counts them per epic and week, with the relaunches.
- **`baseline: launch`.** With `tip`, `gates.baseline` and `baseline_attempt`: an agent checks the epic branch's tip once per launch, before the first wave with pending tasks. A red tip blocks before any implementer starts. Its log goes to `<epic>.baseline.log`, outside its throwaway worktree, and untracked output left in that worktree doesn't stop the next launch.
- **`owns_widen: {max, protected}`.** An implementer may ask for up to `max` (at most 3) paths outside its owns, once per task, and not for a protected path or one a same-wave task owns or widened. The grant is logged and reported as `owns_widened`. The workflow checks a path's text; a symlink is checked by the implementer on disk, on every launch and retry, and by the merge agent in git's trees, and a write through a symlink git doesn't track is seen only by the implementer's check. The merge agent also refuses a widened path that is a directory, and any file outside the planned owns that isn't exactly a widened path or that matches a protected glob. A grant later refused at a symlink comes back with `refused: true`: it stays in `owns_widened`, so the task can't ask twice, and out of `owns`.

## 0.3.1 (29 Oct 2026)

- **One-step install.** `claude plugin install temper@temper` now installs superpowers with it (A34).
- **Directory listing details.** `plugin.json` has a homepage, repository, licence, keywords and an icon.
- **Docs for newcomers.** The README has a new opening: why temper exists, how it works, who it's for, what it costs, and a quick start. This changelog and a security policy are new.
- **Private details removed.** The early notes and design docs no longer name the private project temper was first run on.

## 0.3.0 (29 Oct 2026)

- Phases can return blocked with a reason, and nothing runs after a blocked phase.
- The checkpoint commits only on a green gate. An `attempt` counter makes resumed checkpoints and publishes run live instead of being replayed.
- Throwaway worktrees are named under `.temper/worktrees/<epic>/tmp/`. An agent reuses one only when it is its own clean worktree, and `/temper:cleanup` removes them.
- A regression counts only when it reproduces on the branch tip.
- Stale private host refs are pruned.
- Plans make each task own the tests its change breaks.
- Python 3.10 or later is required.

## 0.2.0 (28 Oct 2026)

- Agents check that their commits reach their branch, and only hex shas are reported.
- A project build rule reaches every prompt.
- One-sweep mode, with a regression check per fix in every fix wave.
- Selected minor findings are fixed.
- Gate slots, and quick-gate reruns of known flaky tests.

## 0.1.0 (24 Oct 2026)

- The first version: stages `ground`, `plan` and `run` (build, stabilise and publish), plus `setup` and `cleanup`.
- An optional ssh build host.
- Resume from `Temper-Task` commit trailers.
