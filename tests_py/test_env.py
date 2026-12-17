"""The Python tests hand their child processes a fixed list of variables, never the developer's
whole environment, so no key, token or global git config on their machine reaches a spawned CLI.
The node side's guard is test/env.test.mjs."""
import ast
import os
import unittest
from pathlib import Path
from unittest import mock

from tests_py.env import passed_env

HERE = Path(__file__).resolve().parent
SPAWNS = {'run', 'Popen', 'call', 'check_call', 'check_output', 'getoutput', 'getstatusoutput'}


def _is_environ(node):
    return (isinstance(node, ast.Attribute) and node.attr == 'environ'
            and isinstance(node.value, ast.Name) and node.value.id == 'os')


def _is_patch_dict(func):
    # mock.patch.dict(...) or patch.dict(...)
    return isinstance(func, ast.Attribute) and func.attr == 'dict' and (
        (isinstance(func.value, ast.Attribute) and func.value.attr == 'patch')
        or (isinstance(func.value, ast.Name) and func.value.id == 'patch'))


def offences(source, name='<test>'):
    """Where `source` gives a child process more than a fixed environment: a subprocess call with
    no `env=`, a copy of `os.environ` (`**os.environ`, `dict(os.environ)`, `.items()`, `.copy()`,
    `env=os.environ`), or `os.environ` patched without `clear=True`, which a script run in-process
    then hands to its own children."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            kws = {k.arg: k.value for k in node.keywords}
            if (isinstance(func, ast.Attribute) and func.attr in SPAWNS
                    and isinstance(func.value, ast.Name) and func.value.id == 'subprocess'):
                if 'env' not in kws:
                    found.append('%s:%d subprocess.%s with no env=' % (name, node.lineno, func.attr))
                elif _is_environ(kws['env']):
                    found.append('%s:%d env=os.environ' % (name, node.lineno))
            if isinstance(func, ast.Name) and func.id == 'dict' and node.args and _is_environ(node.args[0]):
                found.append('%s:%d dict(os.environ)' % (name, node.lineno))
            if (isinstance(func, ast.Attribute) and func.attr in ('items', 'copy', 'keys', 'values')
                    and _is_environ(func.value)):
                found.append('%s:%d os.environ.%s()' % (name, node.lineno, func.attr))
            if _is_patch_dict(func) and node.args and _is_environ(node.args[0]):
                clear = kws.get('clear')
                if not (isinstance(clear, ast.Constant) and clear.value is True):
                    found.append('%s:%d os.environ patched without clear=True' % (name, node.lineno))
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is None and _is_environ(value):
                    found.append('%s:%d **os.environ' % (name, node.lineno))
    return found


class PassedEnvTest(unittest.TestCase):
    def test_keeps_what_a_cli_needs_and_drops_keys_tokens_and_everything_else(self):
        with mock.patch.dict(os.environ, {
            'PATH': '/usr/bin', 'LANG': 'C.UTF-8', 'SOME_API_KEY': 'YOUR_API_KEY',
            'SOME_TOKEN': 'YOUR_TOKEN', 'SOME_OTHER_SETTING': 'x',
        }):
            env = passed_env(HOME='/tmp/sandbox-home', CLAUDE_CONFIG_DIR='/tmp/sandbox-config')
        self.assertEqual(env['PATH'], '/usr/bin')
        self.assertEqual(env['LANG'], 'C.UTF-8')
        self.assertEqual(env['HOME'], '/tmp/sandbox-home')
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], '/tmp/sandbox-config')
        for k in ('SOME_API_KEY', 'SOME_TOKEN', 'SOME_OTHER_SETTING'):
            self.assertNotIn(k, env)

    def test_matches_the_node_list(self):
        node = (HERE.parent / 'test' / 'env.mjs').read_text(encoding='utf-8')
        from tests_py import env as env_module
        for k in env_module.PASSED:
            self.assertIn("'%s'" % k, node, k)


class GuardTest(unittest.TestCase):
    def test_the_guard_catches_each_form(self):
        cases = {
            'subprocess.run(["git"])': 'with no env=',
            'subprocess.run(["git"], env=os.environ)': 'env=os.environ',
            'subprocess.run(["git"], env={**os.environ, "A": "1"})': '**os.environ',
            'subprocess.run(["git"], env=dict(os.environ, A="1"))': 'dict(os.environ)',
            'e = {k: v for k, v in os.environ.items()}': 'os.environ.items()',
            'e = os.environ.copy()': 'os.environ.copy()',
            'mock.patch.dict(os.environ, {"A": "1"})': 'without clear=True',
        }
        for source, what in cases.items():
            found = offences(source)
            self.assertEqual(len(found), 1, (source, found))
            self.assertIn(what, found[0], source)
        for source in ('subprocess.run(["git"], env=self.env)',
                       'subprocess.run(["git"], env=passed_env(A="1"))',
                       'p = os.environ.get("PATH")',
                       'mock.patch.dict(os.environ, passed_env(), clear=True)'):
            self.assertEqual(offences(source), [], source)

    def test_no_test_gives_a_child_process_the_whole_environment(self):
        found = []
        for path in sorted(HERE.rglob('*.py')):
            if path.name == 'test_env.py':
                continue
            found += offences(path.read_text(encoding='utf-8'), str(path.relative_to(HERE.parent)))
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
