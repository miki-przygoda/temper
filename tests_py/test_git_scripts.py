import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import cleanup_check  # noqa: E402
import done_tasks  # noqa: E402
from tests_py.env import passed_env  # noqa: E402


class GitRepoCase(unittest.TestCase):
    """A bare `origin` and a clone of it with one commit on `main`."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='temper-git-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        # Keep the user's environment and git config (signing, hooks, aliases) out of the tests:
        # child processes get self.env, and so do the ones the scripts run in-process start.
        empty_config = self.tmp / 'gitconfig'
        empty_config.write_text('', encoding='utf-8')
        self.env = passed_env(
            HOME=str(self.tmp),
            GIT_CONFIG_GLOBAL=str(empty_config),
            GIT_CONFIG_NOSYSTEM='1',
            GIT_TERMINAL_PROMPT='0',
        )
        env_patch = mock.patch.dict(os.environ, self.env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        self.origin = self.tmp / 'origin.git'
        self.repo = self.tmp / 'work'
        self.git(self.tmp, 'init', '--quiet', '--bare', '-b', 'main', str(self.origin))
        self.git(self.tmp, 'clone', '--quiet', str(self.origin), str(self.repo))
        self.git(self.repo, 'checkout', '--quiet', '-B', 'main')
        self.commit('initial')
        self.git(self.repo, 'push', '--quiet', '-u', 'origin', 'main')

    def git(self, cwd, *args):
        proc = subprocess.run(
            ['git', '-c', 'user.name=t', '-c', 'user.email=t@t',
             '-c', 'commit.gpgsign=false', '-c', 'init.defaultBranch=main', *args],
            cwd=str(cwd), check=False, capture_output=True, text=True, env=self.env,
        )
        if proc.returncode != 0:
            raise AssertionError(f'git {args} failed: {proc.stderr}')
        return proc.stdout

    def commit(self, subject, *trailers):
        args = ['commit', '--quiet', '--allow-empty', '-m', subject]
        if trailers:
            args += ['-m', '\n'.join(trailers)]
        self.git(self.repo, *args)

    def make_feat(self, *trailer_sets):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'feat')
        for i, trailers in enumerate(trailer_sets or [()]):
            self.commit(f'work {i}', *trailers)


class DoneTasksTest(GitRepoCase):
    def test_ids_from_this_epic_only_sorted_and_unique(self):
        self.make_feat(
            ('Temper-Task: e/2',),
            ('Temper-Task: other/9',),
            ('Temper-Task: e/1',),
            ('Temper-Task: e/2',),
        )
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'), ['1', '2'])

    def test_commits_on_base_are_not_counted(self):
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.commit('on main', 'Temper-Task: e/0')
        self.make_feat(('Temper-Task: e/1',))
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'), ['1'])

    def test_phase_ids_with_colons_are_kept(self):
        self.make_feat(('Temper-Task: e/acceptance:g1',), ('Temper-Task: e/checkpoint',))
        self.assertEqual(
            done_tasks.done(str(self.repo), 'feat', 'main', 'e'),
            ['acceptance:g1', 'checkpoint'],
        )

    def test_docs_and_evidence_count_only_with_no_other_commit_after_them(self):
        # SECOND-CONTROL-FLOW-9: a gate fix after docs and evidence means the PR body and docs
        # describe code that never passed, so a publish relaunch must write them again.
        self.make_feat(
            ('Temper-Task: e/1',),
            ('Temper-Task: e/docs',),
            ('Temper-Task: e/evidence',),
        )
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'),
                         ['1', 'docs', 'evidence'])
        self.commit('fix the full gate')  # the head's gate fix, no trailer
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'), ['1'])
        self.commit('docs again', 'Temper-Task: e/docs')
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'), ['1', 'docs'])
        self.commit('evidence again', 'Temper-Task: e/evidence')
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'),
                         ['1', 'docs', 'evidence'])

    def test_a_merge_after_docs_also_makes_them_stale(self):
        self.make_feat(('Temper-Task: e/docs',))
        self.git(self.repo, 'checkout', '--quiet', '-b', 'side', 'feat~1')
        self.commit('side work')
        self.git(self.repo, 'checkout', '--quiet', 'feat')
        self.git(self.repo, 'merge', '--quiet', '--no-ff', '-m', 'merge side', 'side')
        self.assertEqual(done_tasks.done(str(self.repo), 'feat', 'main', 'e'), [])

    def test_cli_prints_a_json_array_and_exits_0(self):
        self.make_feat(('Temper-Task: e/1',))
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / 'done_tasks.py'), str(self.repo), 'feat', 'main', 'e'],
            check=False, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), ['1'])


class CleanupCheckTest(GitRepoCase):
    def test_merged_branch_is_ok(self):
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'merge', '--quiet', '--no-ff', '-m', 'merge feat', 'feat')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.assertEqual(cleanup_check.check(str(self.repo), 'feat', fetch=True), (True, []))

    def test_unpushed_commit_is_refused(self):
        self.make_feat(('Temper-Task: e/1',))
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', fetch=True)
        self.assertFalse(ok)
        self.assertTrue(any('not on' in r for r in reasons), reasons)

    def test_pushed_but_unmerged_branch_is_ok(self):
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        self.assertEqual(cleanup_check.check(str(self.repo), 'feat', fetch=True), (True, []))

    def test_pushed_then_new_local_commit_is_refused(self):
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        self.commit('more', 'Temper-Task: e/2')
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', fetch=True)
        self.assertFalse(ok)
        self.assertTrue(any('not on' in r for r in reasons), reasons)

    def test_worktree_with_only_an_untracked_file_is_refused(self):
        # Review Focus 4: build output that isn't ignored must stop the delete.
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        wt = self.tmp / 'wt'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'feat')
        (wt / 'build-output.bin').write_text('x', encoding='utf-8')
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True)
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 1, reasons)
        self.assertTrue(any('untracked' in r or 'uncommitted' in r for r in reasons), reasons)

    def test_clean_worktree_of_a_pushed_branch_is_ok(self):
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        wt = self.tmp / 'wt'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'feat')
        self.assertEqual(
            cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True),
            (True, []),
        )

    def test_clean_detached_worktree_with_an_unpushed_commit_is_refused(self):
        # SAFETY-1: the branch is pushed, but its worktree's HEAD holds a commit on no branch
        # (a stopped rebase, an agent's `checkout --detach`). Removing it would lose that commit.
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        wt = self.tmp / 'wt'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'feat')
        self.git(wt, 'checkout', '--quiet', '--detach')
        self.git(wt, 'commit', '--quiet', '--allow-empty', '-m', 'on no branch')
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True)
        self.assertFalse(ok)
        self.assertTrue(any('HEAD' in r and 'not on' in r for r in reasons), reasons)

    def test_a_path_that_is_not_a_worktree_of_the_repo_is_refused(self):
        # SAFETY-1: a plain directory inside the repo; git status there reports the clean repo.
        self.make_feat(('Temper-Task: e/1',))
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        (self.repo / '.git' / 'info' / 'exclude').write_text('.temper/\n', encoding='utf-8')
        plain = self.repo / '.temper' / 'worktrees' / 'wt'
        plain.mkdir(parents=True)
        (plain / 'notes.txt').write_text('x', encoding='utf-8')
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', worktree=str(plain), fetch=True)
        self.assertFalse(ok)
        self.assertTrue(any('not a worktree' in r for r in reasons), reasons)

    def test_failed_fetch_refuses(self):
        self.make_feat(('Temper-Task: e/1',))
        self.assertEqual(
            cleanup_check.check(str(self.repo), 'feat', remote='nope', fetch=True),
            (False, ['could not fetch nope; not deleting']),
        )

    def test_missing_branch_is_refused(self):
        ok, reasons = cleanup_check.check(str(self.repo), 'no-such-branch', fetch=False)
        self.assertFalse(ok)
        self.assertTrue(reasons)

    def test_cli_exit_status_and_json(self):
        self.make_feat(('Temper-Task: e/1',))
        script = str(SCRIPTS / 'cleanup_check.py')
        refused = subprocess.run(
            [sys.executable, script, str(self.repo), 'feat', '--no-fetch'],
            check=False, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(refused.returncode, 1, refused.stderr)
        out = json.loads(refused.stdout)
        self.assertFalse(out['ok'])
        self.assertTrue(out['reasons'])

        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        accepted = subprocess.run(
            [sys.executable, script, str(self.repo), 'feat', '--remote', 'origin'],
            check=False, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual({k: v for k, v in json.loads(accepted.stdout).items() if k in ('ok', 'reasons')},
                         {'ok': True, 'reasons': []})

    def ignored_worktree(self):
        """A clean worktree of a pushed branch that ignores target/ and .env, holding both."""
        self.git(self.repo, 'checkout', '--quiet', '-b', 'feat')
        (self.repo / '.gitignore').write_text('target/\n.env\n', encoding='utf-8')
        self.git(self.repo, 'add', '.gitignore')
        self.commit('ignore build output', 'Temper-Task: e/1')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        wt = self.tmp / 'wt'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'feat')
        (wt / 'target' / 'debug').mkdir(parents=True)
        (wt / 'target' / 'debug' / 'app').write_text('x', encoding='utf-8')
        (wt / '.env').write_text('SECRET=1\n', encoding='utf-8')
        return wt

    def test_ignored_file_not_disposable_is_refused(self):
        # A10: `git worktree remove` deletes ignored files, so an ignored file (a local .env)
        # blocks cleanup unless it matches a disposable pattern from project.md.
        wt = self.ignored_worktree()
        ok, reasons = cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True)
        self.assertFalse(ok)
        self.assertTrue(any('ignored' in r and '.env' in r for r in reasons), reasons)

        ok, reasons = cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True,
                                          disposable=['target/'])
        self.assertFalse(ok)
        self.assertTrue(any('ignored' in r and '.env' in r for r in reasons), reasons)
        self.assertFalse(any('target/' in r for r in reasons), reasons)

    def test_ignored_files_all_disposable_are_ok(self):
        wt = self.ignored_worktree()
        self.assertEqual(
            cleanup_check.check(str(self.repo), 'feat', worktree=str(wt), fetch=True,
                                disposable=['target/', '.env']),
            (True, []),
        )

    def detached_worktree(self, commit='main', name='wt'):
        wt = self.tmp / name
        self.git(self.repo, 'worktree', 'add', '--quiet', '--detach', str(wt), commit)
        return wt

    def test_detached_worktree_on_origin_main_is_ok(self):
        wt = self.detached_worktree()
        self.assertEqual(
            cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True, detached=True),
            (True, []),
        )

    def test_detached_worktree_on_another_remote_branch_is_ok(self):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/a')
        self.commit('task work', 'Temper-Task: e/a')
        self.git(self.repo, 'push', '--quiet', 'origin', 'temper/e/a')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        wt = self.detached_worktree('temper/e/a')
        self.assertEqual(
            cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True, detached=True),
            (True, []),
        )

    def test_detached_worktree_on_no_remote_branch_is_refused(self):
        wt = self.detached_worktree()
        self.git(wt, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '--quiet',
                 '--allow-empty', '-m', 'local only')
        ok, reasons = cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True,
                                          detached=True)
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 1, reasons)
        self.assertIn('is not on origin', reasons[0])

    def test_detached_worktree_with_an_uncommitted_change_is_refused(self):
        (self.repo / 'a.txt').write_text('a\n', encoding='utf-8')
        self.git(self.repo, 'add', 'a.txt')
        self.commit('add a')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        wt = self.detached_worktree()
        (wt / 'a.txt').write_text('changed\n', encoding='utf-8')
        ok, reasons = cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True,
                                          detached=True)
        self.assertFalse(ok)
        self.assertTrue(any('uncommitted' in r for r in reasons), reasons)

    def test_detached_worktree_with_only_disposable_ignored_files_is_ok(self):
        (self.repo / '.gitignore').write_text('node_modules/\n', encoding='utf-8')
        self.git(self.repo, 'add', '.gitignore')
        self.commit('ignore node_modules')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        wt = self.detached_worktree()
        (wt / 'node_modules').mkdir()
        (wt / 'node_modules' / 'x').write_text('x', encoding='utf-8')
        ok, reasons = cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True,
                                          detached=True)
        self.assertFalse(ok)
        self.assertTrue(any('ignored' in r for r in reasons), reasons)
        self.assertEqual(
            cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True, detached=True,
                                disposable=['node_modules/']),
            (True, []),
        )

    def test_detached_on_a_worktree_with_a_branch_checked_out_is_refused(self):
        self.git(self.repo, 'branch', 'feat')
        self.git(self.repo, 'push', '--quiet', 'origin', 'feat')
        wt = self.tmp / 'wt'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'feat')
        ok, reasons = cleanup_check.check(str(self.repo), worktree=str(wt), fetch=True,
                                          detached=True)
        self.assertFalse(ok)
        self.assertTrue(any('is not detached' in r and 'refs/heads/feat' in r for r in reasons),
                        reasons)

    def test_detached_usage_errors(self):
        wt = self.detached_worktree()
        cases = [
            ([str(self.repo), '--no-fetch'], 'give either a branch or --detached'),
            ([str(self.repo), 'main', '--detached', '--worktree', str(wt), '--no-fetch'],
             'give either a branch or --detached, not both'),
            ([str(self.repo), '--detached', '--no-fetch'], '--detached needs --worktree'),
        ]
        for argv, reason in cases:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = cleanup_check.main(argv)
            self.assertEqual(code, 1, argv)
            self.assertEqual(json.loads(out.getvalue()), {'ok': False, 'reasons': [reason]})

    def test_disposable_patterns_match_names_and_directories(self):
        match = cleanup_check._disposable
        self.assertTrue(match('target/debug/app', ['target/']))
        self.assertTrue(match('crates/x/target/debug/app', ['target/']))
        self.assertTrue(match('pkg/__pycache__/m.cpython-312.pyc', ['__pycache__/']))
        self.assertTrue(match('a/b.pyc', ['*.pyc']))
        self.assertFalse(match('target', ['target/']))  # a file named target is not the dir
        self.assertFalse(match('src/.env', ['target/', 'node_modules/']))
        self.assertTrue(match('build/out.o', ['/build/']))
        self.assertFalse(match('sub/build/out.o', ['/build/']))
        self.assertFalse(match('a', []))

    def test_anchored_patterns_match_segment_by_segment(self):
        # SECOND-SAFETY-2: gitignore style, `*` never matches `/`; only `**` spans directories.
        match = cleanup_check._disposable
        self.assertTrue(match('x.log', ['/*.log']))
        self.assertFalse(match('logs/x.log', ['/*.log']))
        self.assertFalse(match('a/b/c/x.log', ['/*.log']))
        self.assertTrue(match('out/x.log', ['out/*.log']))
        self.assertFalse(match('out/deep/x.log', ['out/*.log']))
        self.assertFalse(match('out/a/b/x.log', ['/out/*.log']))
        self.assertTrue(match('out/x.log', ['out/**/*.log']))
        self.assertTrue(match('out/a/b/x.log', ['out/**/*.log']))
        self.assertFalse(match('other/a/x.log', ['out/**/*.log']))
        self.assertTrue(match('out/a/b/x.log', ['out/**']))
        self.assertFalse(match('out', ['out/**']))  # `/**` matches what is inside, not out
        self.assertTrue(match('a/b/out/x.log', ['**/out/*.log']))
        self.assertFalse(match('a/b/out/c/x.log', ['**/out/*.log']))
        self.assertTrue(match('build/x/y.o', ['/build/x/']))
        self.assertFalse(match('build/x', ['/build/x/']))  # a file named x is not the dir

    def test_cli_passes_repeated_disposable_patterns(self):
        wt = self.ignored_worktree()
        script = str(SCRIPTS / 'cleanup_check.py')
        refused = subprocess.run(
            [sys.executable, script, str(self.repo), 'feat', '--worktree', str(wt),
             '--disposable', 'target/'],
            check=False, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(refused.returncode, 1, refused.stdout + refused.stderr)
        accepted = subprocess.run(
            [sys.executable, script, str(self.repo), 'feat', '--worktree', str(wt),
             '--disposable', 'target/', '--disposable', '.env'],
            check=False, capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
        self.assertEqual({k: v for k, v in json.loads(accepted.stdout).items() if k in ('ok', 'reasons')},
                         {'ok': True, 'reasons': []})


if __name__ == '__main__':
    unittest.main()


class RebasedEpicCleanupTest(GitRepoCase):
    """An epic rebased onto main before it merged: its task branches keep the pre-rebase
    commits, which are on no remote."""

    def write_commit(self, name, text, subject):
        (self.repo / name).write_text(text, encoding='utf-8')
        self.git(self.repo, 'add', name)
        self.git(self.repo, 'commit', '--quiet', '-m', subject)

    # The history is the same for every test and takes some 25 git runs, a rebase among them: the
    # first test builds it, and every test then starts from a copy of that origin and clone.
    _template = None

    def setUp(self):
        super().setUp()
        cls = type(self)
        if cls._template is None:
            self.build_history()
            template = Path(tempfile.mkdtemp(prefix='temper-git-template-'))
            cls.addClassCleanup(shutil.rmtree, template, ignore_errors=True)
            shutil.copytree(self.origin, template / 'origin.git', symlinks=True)
            shutil.copytree(self.repo, template / 'work', symlinks=True)
            cls._template = template
        else:
            shutil.rmtree(self.origin)
            shutil.rmtree(self.repo)
            shutil.copytree(cls._template / 'origin.git', self.origin, symlinks=True)
            shutil.copytree(cls._template / 'work', self.repo, symlinks=True)
            self.git(self.repo, 'remote', 'set-url', 'origin', str(self.origin))
        self.wt = self.tmp / 'wts'
        self.wt.mkdir()

    def build_history(self):
        self.write_commit('shared.txt', 'a\nb\nc\n', 'shared file')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'epic/e')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/1')
        self.write_commit('one.txt', 'one\n', 'task one')
        self.git(self.repo, 'checkout', '--quiet', 'epic/e')
        self.git(self.repo, 'merge', '--quiet', '--ff-only', 'temper/e/1')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/2')
        self.write_commit('shared.txt', 'a\nb-task\nc\n', 'task two')
        self.git(self.repo, 'checkout', '--quiet', 'epic/e')
        self.git(self.repo, 'merge', '--quiet', '--ff-only', 'temper/e/2')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/3', 'epic/e')
        self.write_commit('three.txt', 'three\n', 'task three')
        self.git(self.repo, 'checkout', '--quiet', 'epic/e')
        self.git(self.repo, 'merge', '--quiet', '--ff-only', 'temper/e/3')
        # main moves on, and touches the line task two changed.
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.write_commit('shared.txt', 'a\nb-main\nc\n', 'main moves')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        # Rebase the epic onto main; task two's commit conflicts and is resolved by hand.
        self.git(self.repo, 'checkout', '--quiet', 'epic/e')
        proc = subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t',
                               '-c', 'user.email=t@t', 'rebase', 'main'],
                              check=False, capture_output=True, text=True, env=self.env)
        self.assertNotEqual(proc.returncode, 0, 'the rebase should stop on a conflict')
        (self.repo / 'shared.txt').write_text('a\nb-task\nc\n', encoding='utf-8')
        self.git(self.repo, 'add', 'shared.txt')
        env = dict(self.env, GIT_EDITOR='true')
        done = subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t',
                               '-c', 'user.email=t@t', 'rebase', '--continue'],
                              check=False, capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'merge', '--quiet', '--ff-only', 'epic/e')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')

    def check(self, branch, **kw):
        return cleanup_check.check(str(self.repo), branch, fetch=True, **kw)

    def test_patch_id_equivalent_branch_is_ok(self):
        self.assertEqual(self.check('temper/e/1'), (True, []))
        # Task three is stacked on task two's conflict-resolved commit.
        self.assertFalse(self.check('temper/e/3')[0])

    def test_conflict_resolved_branch_needs_the_merged_epic(self):
        ok, reasons = self.check('temper/e/2')
        self.assertFalse(ok)
        self.assertIn('temper/e/2', reasons[0])
        self.assertEqual(self.check('temper/e/2', epic_branch='epic/e'), (True, []))

    def test_a_commit_naming_the_epic_is_not_a_merged_epic(self):
        # Only the epic's refs count: a message that mentions the branch proves nothing.
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'branch', '-D', 'epic/e')
        self.commit('Merge pull request #1 from owner/epic/e')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        ok, _ = self.check('temper/e/2', epic_branch='epic/e')
        self.assertFalse(ok)

    def test_stale_epic_ref_at_the_fork_point_is_not_a_merged_epic(self):
        self.git(self.repo, 'branch', '-f', 'epic/e', 'temper/e/1~1')
        ok, _ = self.check('temper/e/2', epic_branch='epic/e')
        self.assertFalse(ok)

    def leftover_branch(self, name, path, data, mode=None):
        self.git(self.repo, 'checkout', '--quiet', '-b', name, 'temper/e/2')
        (self.repo / path).write_bytes(data)
        self.git(self.repo, 'add', path)
        if mode:
            self.git(self.repo, 'update-index', f'--chmod={mode}', path)
        self.git(self.repo, 'commit', '--quiet', '-m', name)

    def test_reordered_duplicated_crlf_and_mode_only_changes_stay(self):
        # Every line is on the target, yet the change is not.
        self.leftover_branch('t/reorder', 'shared.txt', b'c\nb-task\na\n')
        self.leftover_branch('t/dup', 'shared.txt', b'a\nb-task\nb-task\nc\n')
        self.leftover_branch('t/crlf', 'one.txt', b'one\r\n')
        self.leftover_branch('t/mode', 'one.txt', b'one\n', mode='+x')
        for b in ('t/reorder', 't/dup', 't/crlf', 't/mode'):
            ok, reasons = self.check(b, epic_branch='epic/e')
            self.assertFalse(ok, b)
            self.assertIn(b, reasons[0])

    def test_a_merge_commit_on_the_branch_stays(self):
        # The side commit has a patch-id twin on main; `git cherry` cannot see the merge.
        self.git(self.repo, 'checkout', '--quiet', '-b', 'side', 'temper/e/1')
        self.write_commit('side.txt', 'side\n', 'side work')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'cherry-pick', 'side')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'with-merge', 'temper/e/1')
        self.git(self.repo, 'merge', '--quiet', '--no-ff', '-m', 'merge side', 'side')
        ok, _ = self.check('with-merge', epic_branch='epic/e')
        self.assertFalse(ok)

    def test_cli_reports_how_and_tip(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / 'cleanup_check.py'), str(self.repo), 'temper/e/2',
             '--epic-branch', 'epic/e'], check=False, capture_output=True, text=True,
            env=self.env)
        out = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, out['ok'], out['how']), (0, True, 'merge-tree'))
        self.assertEqual(out['tip'], self.git(self.repo, 'rev-parse', 'temper/e/2').strip())

    def test_worktrees_of_rebased_branches_are_ok(self):
        for n in ('1', '2', '3'):
            self.git(self.repo, 'worktree', 'add', '--quiet', str(self.wt / n), f'temper/e/{n}')
        self.assertEqual(self.check('temper/e/1', worktree=str(self.wt / '1')), (True, []))
        for n in ('2', '3'):
            self.assertEqual(self.check(f'temper/e/{n}', worktree=str(self.wt / n),
                                        epic_branch='epic/e'), (True, []))

    def judged(self, branch, worktree, **kw):
        """check()'s answer, and how many times it judged a commit against the target."""
        with mock.patch.object(cleanup_check, '_on_target', wraps=cleanup_check._on_target) as spy:
            result = self.check(branch, worktree=worktree, **kw)
        return result, spy.call_count

    def test_a_worktree_at_the_branch_tip_is_judged_once(self):
        wt = str(self.wt / '2')
        self.git(self.repo, 'worktree', 'add', '--quiet', wt, 'temper/e/2')
        self.assertEqual(self.judged('temper/e/2', wt, epic_branch='epic/e'), ((True, []), 1))
        # Refused the same way, still judged once.
        (ok, reasons), n = self.judged('temper/e/2', wt)
        self.assertFalse(ok)
        self.assertEqual(n, 1)
        self.assertTrue(any(r.startswith('branch temper/e/2 is not on origin') for r in reasons))
        self.assertTrue(any(r.startswith(f'worktree {wt} HEAD') for r in reasons), reasons)

    def test_a_worktree_off_the_branch_tip_is_judged_as_well(self):
        wt = self.wt / '2'
        self.git(self.repo, 'worktree', 'add', '--quiet', str(wt), 'temper/e/2')
        self.git(wt, 'checkout', '--quiet', '--detach')
        (wt / 'local.txt').write_text('on no branch\n', encoding='utf-8')
        self.git(wt, 'add', 'local.txt')
        self.git(wt, 'commit', '--quiet', '-m', 'local work')
        # The tip passes; the HEAD, a commit on no branch, is judged on its own and refused.
        (ok, reasons), n = self.judged('temper/e/2', str(wt), epic_branch='epic/e')
        self.assertEqual((ok, n), (False, 2))
        self.assertEqual(len(reasons), 1)
        self.assertTrue(reasons[0].startswith(f'worktree {wt} HEAD'), reasons)

    def test_detached_tmp_worktree_of_rebased_work_is_ok(self):
        self.git(self.repo, 'worktree', 'add', '--quiet', '--detach', str(self.wt / 'tmp'),
                 'temper/e/1')
        self.assertEqual(
            cleanup_check.check(str(self.repo), worktree=str(self.wt / 'tmp'), detached=True,
                                fetch=True), (True, []))

    def test_branch_with_a_commit_not_on_the_target_stays(self):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/4', 'temper/e/3')
        self.write_commit('four.txt', 'four\n', 'task four')
        ok, reasons = self.check('temper/e/4', epic_branch='epic/e')
        self.assertFalse(ok)
        self.assertIn('temper/e/4', reasons[0])

    def test_a_commit_changing_a_file_differently_stays_even_when_epic_merged(self):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'temper/e/5', 'temper/e/2')
        self.write_commit('shared.txt', 'a\nb-other\nc\n', 'task five')
        ok, _ = self.check('temper/e/5', epic_branch='epic/e')
        self.assertFalse(ok)

    def test_worktree_with_uncommitted_changes_stays(self):
        self.git(self.repo, 'worktree', 'add', '--quiet', str(self.wt / '1'), 'temper/e/1')
        (self.wt / '1' / 'one.txt').write_text('changed\n', encoding='utf-8')
        (self.wt / '1' / 'scratch.txt').write_text('x\n', encoding='utf-8')
        ok, reasons = self.check('temper/e/1', worktree=str(self.wt / '1'),
                                 epic_branch='epic/e')
        self.assertFalse(ok)
        self.assertTrue(any('uncommitted' in r for r in reasons), reasons)


class UnsafeEquivalenceCleanupTest(GitRepoCase):
    """Work that looks landed but is not: each case must be refused."""

    def setUp(self):
        super().setUp()
        (self.repo / 'f.txt').write_text('a\nb\nc\n', encoding='utf-8')
        self.git(self.repo, 'add', 'f.txt')
        self.git(self.repo, 'commit', '--quiet', '-m', 'base')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')

    def put(self, path, text, subject):
        (self.repo / path).write_text(text, encoding='utf-8')
        self.git(self.repo, 'add', path)
        self.git(self.repo, 'commit', '--quiet', '-m', subject)

    def land_via_epic(self, task):
        """Cherry-pick the task's tip onto an epic branch and merge it into main."""
        self.git(self.repo, 'checkout', '--quiet', '-b', 'epic', 'main')
        self.git(self.repo, 'cherry-pick', task)
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.git(self.repo, 'merge', '--quiet', '--no-ff', '-m', 'merge epic', 'epic')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main', 'epic')

    def refused(self, branch='task'):
        ok, reasons = cleanup_check.check(str(self.repo), branch, fetch=True,
                                          epic_branch='epic')
        self.assertFalse(ok)
        self.assertIn(branch, reasons[0])

    def test_a_later_revert_of_landed_work_stays(self):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        self.put('x.txt', 'X\n', 'add x')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.put('o.txt', 'o\n', 'other')
        self.land_via_epic('task')
        self.git(self.repo, 'checkout', '--quiet', 'task')
        self.git(self.repo, 'rm', '--quiet', 'x.txt')
        self.git(self.repo, 'commit', '--quiet', '-m', 'remove x')
        self.refused()

    def test_a_merge_driver_attribute_stays(self):
        self.put('.gitattributes', 'CHANGELOG.md merge=union\n', 'attrs')
        self.put('CHANGELOG.md', '# log\n- one\n- old\n', 'log')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        self.put('x.txt', 'X\n', 'add x')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.put('CHANGELOG.md', '# log\n- one\n- old\n- two\n', 'main log')
        self.land_via_epic('task')
        self.git(self.repo, 'checkout', '--quiet', 'task')
        self.put('CHANGELOG.md', '# log\n- one\n', 'drop old entry')
        self.refused()

    def test_whitespace_only_difference_is_not_equivalent(self):
        self.put('p.py', 'def f(x):\n    if x:\n        a()\n    b()\n', 'py')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        self.put('p.py', 'def f(x):\n    if x:\n        a()\n        c()\n    b()\n', 'c in if')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.put('p.py', 'def f(x):\n    if x:\n        a()\n    c()\n    b()\n', 'c wrongly')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        ok, reasons = cleanup_check.check(str(self.repo), 'task', fetch=True)
        self.assertFalse(ok)

    def test_epic_ref_cut_from_the_target_after_the_fork_does_not_count(self):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        self.put('f.txt', 'a\nb-task\nc\n', 'task')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        self.put('f.txt', 'a\nb-main\nc\n', 'main moves')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'branch', 'epic', 'main')
        ok, _ = cleanup_check.check(str(self.repo), 'task', fetch=True, epic_branch='epic')
        self.assertFalse(ok)


class PatchIdRobustnessTest(GitRepoCase):
    PY = ('def f(x):\n    if x:\n        a()\n    b()\n\n'
          'def g(y):\n    if y:\n        a()\n    b()\n')
    IN_F = ('def f(x):\n    if x:\n        a()\n        c()\n    b()\n\n'
            'def g(y):\n    if y:\n        a()\n    b()\n')
    IN_G = ('def f(x):\n    if x:\n        a()\n    b()\n\n'
            'def g(y):\n    if y:\n        a()\n        c()\n    b()\n')

    def scenario(self):
        (self.repo / 'p.py').write_text(self.PY, encoding='utf-8')
        self.git(self.repo, 'add', 'p.py')
        self.git(self.repo, 'commit', '--quiet', '-m', 'py')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        (self.repo / 'p.py').write_text(self.IN_F, encoding='utf-8')
        self.git(self.repo, 'commit', '--quiet', '-am', 'c in f')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        (self.repo / 'p.py').write_text(self.IN_G, encoding='utf-8')
        self.git(self.repo, 'commit', '--quiet', '-am', 'c in g')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')

    def test_default_config_refuses(self):
        self.scenario()
        self.assertFalse(cleanup_check.check(str(self.repo), 'task', fetch=True)[0])

    def test_diff_context_config_cannot_make_different_work_match(self):
        self.scenario()
        self.git(self.repo, 'config', 'diff.context', '0')
        self.assertFalse(cleanup_check.check(str(self.repo), 'task', fetch=True)[0])

    def test_diff_opts_env_cannot_make_different_work_match(self):
        self.scenario()
        with mock.patch.dict(os.environ, dict(self.env, GIT_DIFF_OPTS='--unified=0'), clear=True):
            self.assertFalse(cleanup_check.check(str(self.repo), 'task', fetch=True)[0])


class ShiftedContextAndDriverTest(GitRepoCase):
    def test_single_commit_whose_context_shifted_in_the_rebase_is_ok(self):
        w = self.repo
        (w / 'g.txt').write_text(''.join(f'{i}\n' for i in range(1, 31)), encoding='utf-8')
        self.git(w, 'add', 'g.txt')
        self.git(w, 'commit', '--quiet', '-m', 'g')
        self.git(w, 'push', '--quiet', 'origin', 'main')
        self.git(w, 'checkout', '--quiet', '-b', 'epic')
        self.git(w, 'checkout', '--quiet', '-b', 't1', 'epic')
        text = (w / 'g.txt').read_text(encoding='utf-8').replace('\n10\n', '\nten\n')
        (w / 'g.txt').write_text(text, encoding='utf-8')
        self.git(w, 'commit', '--quiet', '-am', 't1 ten')
        self.git(w, 'checkout', '--quiet', 'epic')
        self.git(w, 'merge', '--quiet', '--no-ff', 't1', '-m', 'wave t1')
        self.git(w, 'checkout', '--quiet', 'main')
        text = (w / 'g.txt').read_text(encoding='utf-8').replace('\n12\n', '\ntwelve\n')
        (w / 'g.txt').write_text(text, encoding='utf-8')
        self.git(w, 'commit', '--quiet', '-am', 'main touches 12')
        self.git(w, 'push', '--quiet', 'origin', 'main')
        self.git(w, 'checkout', '--quiet', 'epic')
        self.git(w, 'rebase', '--quiet', 'main')
        self.git(w, 'checkout', '--quiet', 'main')
        self.git(w, 'merge', '--quiet', '--no-ff', 'epic', '-m', 'merge epic')
        self.git(w, 'push', '--quiet', 'origin', 'main', 'epic')
        ok, reasons = cleanup_check.check(str(w), 't1', fetch=True, epic_branch='epic')
        self.assertEqual((ok, reasons), (True, []))

    def test_configured_ours_driver_refuses_and_names_the_path(self):
        w = self.repo
        self.git(w, 'config', 'merge.ours.driver', 'true')
        (w / '.gitattributes').write_text('lock.json merge=ours\n', encoding='utf-8')
        (w / 'lock.json').write_text('v1\n', encoding='utf-8')
        self.git(w, 'add', '.')
        self.git(w, 'commit', '--quiet', '-m', 'attrs')
        self.git(w, 'push', '--quiet', 'origin', 'main')
        self.git(w, 'checkout', '--quiet', '-b', 'task')
        (w / 'x.txt').write_text('X\n', encoding='utf-8')
        self.git(w, 'add', 'x.txt')
        self.git(w, 'commit', '--quiet', '-m', 'A')
        self.git(w, 'checkout', '--quiet', 'main')
        (w / 'lock.json').write_text('v2\n', encoding='utf-8')
        self.git(w, 'commit', '--quiet', '-am', 'main bumps')
        self.git(w, 'checkout', '--quiet', '-b', 'epic')
        self.git(w, 'cherry-pick', 'task')
        self.git(w, 'checkout', '--quiet', 'main')
        self.git(w, 'merge', '--quiet', '--no-ff', 'epic', '-m', 'merge epic')
        self.git(w, 'push', '--quiet', 'origin', 'main', 'epic')
        self.git(w, 'checkout', '--quiet', 'task')
        (w / 'lock.json').write_text('v1-pinned\n', encoding='utf-8')
        self.git(w, 'commit', '--quiet', '-am', 'B pin')
        ok, reasons = cleanup_check.check(str(w), 'task', fetch=True, epic_branch='epic')
        self.assertFalse(ok)
        self.assertTrue(any('lock.json' in r and 'merge=ours' in r for r in reasons), reasons)


class PatchIdConfigHolesTest(GitRepoCase):
    """Repo-local diff config must not let different changes share a patch id."""

    def commit_all(self, msg):
        self.git(self.repo, 'add', '-A')
        self.git(self.repo, 'commit', '--quiet', '-m', msg)

    def diverge(self, make_task, make_main):
        self.git(self.repo, 'checkout', '--quiet', '-b', 'task')
        make_task()
        self.commit_all('task')
        self.git(self.repo, 'checkout', '--quiet', 'main')
        make_main()
        self.commit_all('main')
        self.git(self.repo, 'push', '--quiet', 'origin', 'main')

    def test_suppress_blank_empty_cannot_hide_a_hunk(self):
        w = self.repo
        head = 'l1\nl2\n\nl4\n%s\nl6\n'
        mid = ''.join(f'{i}\n' for i in range(7, 30))
        tail = ''.join(f'{i}\n' for i in range(31, 41))
        (w / 'p.txt').write_text(head % 'l5' + mid + '30\n' + tail, encoding='utf-8')
        self.commit_all('p')
        self.git(w, 'push', '--quiet', 'origin', 'main')
        self.diverge(
            lambda: (w / 'p.txt').write_text(head % 'CHANGED' + mid + '30-TASK\n' + tail,
                                             encoding='utf-8'),
            lambda: (w / 'p.txt').write_text(head % 'CHANGED' + mid + '30-MAIN\n' + tail,
                                             encoding='utf-8'))
        self.git(w, 'config', 'diff.suppressBlankEmpty', 'true')
        self.assertFalse(cleanup_check.check(str(w), 'task', fetch=True)[0])

    def test_submodule_and_ignore_settings_cannot_hide_a_gitlink_change(self):
        w = self.repo
        s1, s2, s3 = ('1' * 40, '2' * 40, '3' * 40)
        self.git(w, 'update-index', '--add', '--cacheinfo', f'160000,{s1},sub')
        self.git(w, 'commit', '--quiet', '-m', 'add sub')
        self.git(w, 'push', '--quiet', 'origin', 'main')

        def link(sha, name):
            (w / 't.txt').write_text('T\n', encoding='utf-8')
            self.git(w, 'add', 't.txt')
            self.git(w, 'update-index', '--cacheinfo', f'160000,{sha},sub')
        self.diverge(lambda: link(s3, 'task'), lambda: link(s2, 'main'))
        self.git(w, 'checkout', '--quiet', 'task')
        for key, value in (('diff.submodule', 'log'), ('diff.ignoreSubmodules', 'all')):
            self.git(w, 'config', key, value)
            self.assertFalse(cleanup_check.check(str(w), 'task', fetch=True)[0], key)
            self.git(w, 'config', '--unset', key)

    def test_diff_relative_in_a_subdirectory_cannot_hide_outside_changes(self):
        w = self.repo
        (w / 'd').mkdir()
        (w / 'd' / 'in.txt').write_text('1\n', encoding='utf-8')
        (w / 'out.txt').write_text('1\n', encoding='utf-8')
        self.commit_all('dirs')
        self.git(w, 'push', '--quiet', 'origin', 'main')

        def edit(text):
            def go():
                (w / 'd' / 'in.txt').write_text('2\n', encoding='utf-8')
                (w / 'out.txt').write_text(text, encoding='utf-8')
            return go
        self.diverge(edit('TASK\n'), edit('MAIN\n'))
        self.git(w, 'config', 'diff.relative', 'true')
        self.assertFalse(cleanup_check.check(str(w / 'd'), 'task', fetch=True)[0])
