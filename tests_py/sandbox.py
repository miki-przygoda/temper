"""Shared test scaffolding: a throwaway git sandbox (temporary HOME, CLAUDE_CONFIG_DIR and git
config, with helpers to build repos), a stub ssh that runs the remote command locally, and a copy
of the plugin as Claude Code caches it."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def copy_plugin(dest):
    """Copy the plugin to `dest` without its git data, tests and caches."""
    shutil.copytree(str(ROOT), str(dest), ignore=shutil.ignore_patterns(
        '.git', 'node_modules', '__pycache__', 'test', 'tests_py'))


def stub_ssh(tmp, env, log=None):
    """A stand-in for ssh in `tmp`/bin: it drops the options, records the host in `log` (when
    given) and runs the command locally. Returns `env` with the stub first on PATH."""
    bin_dir = Path(tmp) / 'bin'
    bin_dir.mkdir()
    record = f'echo "$1" >> \'{log}\'\n' if log else ''
    stub = bin_dir / 'ssh'
    stub.write_text(
        '#!/bin/sh\n'
        'while [ $# -gt 1 ]; do\n'
        '  case "$1" in\n'
        '    -G) exit 0 ;;\n'
        '    -o|-p|-l|-i) shift 2 ;;\n'
        '    -*) shift ;;\n'
        '    *) break ;;\n'
        '  esac\n'
        'done\n'
        + record +
        'shift\n'
        'exec sh -c "$*"\n',
        encoding='utf-8')
    stub.chmod(0o755)
    return dict(env, PATH=f'{bin_dir}:{env["PATH"]}')


class GitSandbox(unittest.TestCase):
    """Temporary HOME, CLAUDE_CONFIG_DIR and git config, with helpers to build repos."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        home = self.tmp / 'home'
        home.mkdir()
        (home / '.gitconfig').write_text('', encoding='utf-8')
        (self.tmp / 'claude').mkdir()
        self.env = {
            'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
            'HOME': str(home),
            'CLAUDE_CONFIG_DIR': str(self.tmp / 'claude'),
            'GIT_CONFIG_NOSYSTEM': '1',
            'GIT_CONFIG_GLOBAL': str(home / '.gitconfig'),
            'GIT_TERMINAL_PROMPT': '0',
            'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid',
            'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid',
            'LC_ALL': 'C',
        }
        self.n = 0

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, cwd, *args, check=True):
        proc = subprocess.run(['git', '-C', str(cwd), *args], env=self.env,
                              capture_output=True, text=True, check=False)
        if check and proc.returncode != 0:
            raise AssertionError(f'git {args} failed: {proc.stderr}')
        return proc.stdout.strip()

    def commit(self, repo, message, name=None):
        self.n += 1
        name = name or f'f{self.n}.txt'
        path = Path(repo) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'{self.n}\n', encoding='utf-8')
        self.git(repo, 'add', name)
        self.git(repo, 'commit', '-q', '--no-gpg-sign', '-m', message)
        return self.git(repo, 'rev-parse', 'HEAD')

    # remote() builds the same three repos for most tests: the first build is kept per class (and
    # per default branch and commit count, which name its file) and later calls copy it.
    _remotes = None

    def remote(self, default='main'):
        """A bare origin whose default branch is `default`, and the user's clone of it."""
        cls = type(self)
        if cls._remotes is None:
            cls._remotes = {}
        key = (default, self.n)
        names = ('origin.git', 'seed', 'repo')
        if key in cls._remotes:
            for name in names:
                shutil.copytree(cls._remotes[key] / name, self.tmp / name, symlinks=True)
            self.n += 1
            for name in ('seed', 'repo'):
                self.git(self.tmp / name, 'remote', 'set-url', 'origin', str(self.tmp / 'origin.git'))
            return self.tmp / 'repo', self.tmp / 'origin.git'
        repo, origin = self._build_remote(default)
        template = Path(tempfile.mkdtemp(prefix='temper-remote-'))
        cls.addClassCleanup(shutil.rmtree, template, ignore_errors=True)
        for name in names:
            shutil.copytree(self.tmp / name, template / name, symlinks=True)
        cls._remotes[key] = template
        return repo, origin

    def _build_remote(self, default):
        origin = self.tmp / 'origin.git'
        seed = self.tmp / 'seed'
        self.git(self.tmp, 'init', '-q', '--bare', '-b', default, str(origin))
        self.git(self.tmp, 'init', '-q', '-b', default, str(seed))
        self.commit(seed, 'init')
        self.git(seed, 'remote', 'add', 'origin', str(origin))
        self.git(seed, 'push', '-q', 'origin', default)
        repo = self.tmp / 'repo'
        self.git(self.tmp, 'clone', '-q', str(origin), str(repo))
        return repo, origin
