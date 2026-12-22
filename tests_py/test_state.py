import importlib.util
import json
import os
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import temper_paths  # noqa: E402
from temper_paths import DEFAULT_PREFERENCES, parse_preferences, state_dir  # noqa: E402
from tests_py.env import passed_env  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


statusline = _load('temper_statusline', ROOT / 'statusline' / 'temper_statusline.py')
installer = _load('install_statusline', ROOT / 'scripts' / 'install_statusline.py')

RATE_LIMITS = {
    'five_hour': {'used_percentage': 15, 'resets_at': 1792868400},
    'seven_day': {'used_percentage': 47, 'resets_at': 1793232000},
}


class TempConfig(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.config = Path(self._tmp.name)
        self.env = {'CLAUDE_CONFIG_DIR': str(self.config)}
        self.state = self.config / 'temper'
        self.settings = self.config / 'settings.json'

    def tearDown(self):
        self._tmp.cleanup()

    def write_settings(self, data):
        self.settings.write_text(json.dumps(data), encoding='utf-8')

    def read_settings(self):
        return json.loads(self.settings.read_text(encoding='utf-8'))

    def wrap(self, command):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / 'wrapped-statusline.json').write_text(
            json.dumps({'type': 'command', 'command': command}), encoding='utf-8')


class PathsTest(TempConfig):
    def test_state_dir_uses_claude_config_dir(self):
        self.assertEqual(state_dir({'CLAUDE_CONFIG_DIR': '/x'}), Path('/x/temper'))

    def test_state_dir_defaults_to_home_claude(self):
        self.assertTrue(str(state_dir({})).endswith(os.path.join('.claude', 'temper')))

    def test_state_dir_ignores_empty_config_dir(self):
        self.assertEqual(state_dir({'CLAUDE_CONFIG_DIR': ''}), Path.home() / '.claude' / 'temper')

    def test_settings_path_uses_the_same_base(self):
        self.assertEqual(temper_paths.settings_path({'CLAUDE_CONFIG_DIR': '/x'}), Path('/x/settings.json'))
        self.assertEqual(temper_paths.settings_path({}), Path.home() / '.claude' / 'settings.json')


class PreferencesTest(TempConfig):
    def test_front_block_overrides_defaults(self):
        prefs = parse_preferences('---\nkeyword_trigger: on\n# c\n---\nfree text')
        self.assertEqual(prefs['keyword_trigger'], 'on')
        for key, value in DEFAULT_PREFERENCES.items():
            if key != 'keyword_trigger':
                self.assertEqual(prefs[key], value)

    def test_no_front_block_gives_defaults(self):
        self.assertEqual(parse_preferences('no front block'), DEFAULT_PREFERENCES)

    def test_defaults(self):
        self.assertEqual(DEFAULT_PREFERENCES, {
            'version': '1',
            'question_style': 'open-then-boxes',
            'severe_contact': 'report',
            'overnight_without_plan_review': 'no',
            'may_push': 'ask',
            'overnight_fix_default': 'critical+important',
            'wakeups_approved': 'no',
            'morning_report_time': '07:00',
            'weekly_stop_percent': '90',
            'keyword_trigger': 'off',
        })

    def test_load_preferences_missing_file_gives_defaults(self):
        self.assertEqual(temper_paths.load_preferences(self.env), DEFAULT_PREFERENCES)

    def test_load_preferences_reads_state_file(self):
        self.state.mkdir(parents=True)
        (self.state / 'preferences.md').write_text(
            '---\nmay_push: yes\nmorning_report_time: 06:30\n---\n', encoding='utf-8')
        prefs = temper_paths.load_preferences(self.env)
        self.assertEqual(prefs['may_push'], 'yes')
        self.assertEqual(prefs['morning_report_time'], '06:30')
        self.assertEqual(prefs['keyword_trigger'], 'off')

    def test_load_preferences_does_not_share_the_defaults_dict(self):
        temper_paths.load_preferences(self.env)['may_push'] = 'yes'
        self.assertEqual(DEFAULT_PREFERENCES['may_push'], 'ask')


class StatuslineTest(TempConfig):
    def limits(self):
        return json.loads((self.state / 'limits.json').read_text(encoding='utf-8'))

    def test_version_constant(self):
        self.assertEqual(statusline.VERSION, '0.1.0')

    def test_rate_limits_are_written(self):
        before = int(time.time())
        out = statusline.main(json.dumps({'rate_limits': RATE_LIMITS}), self.env)
        self.assertEqual(out, '')
        limits = self.limits()
        self.assertEqual(limits['version'], 1)
        self.assertEqual(limits['five_hour']['resets_at'], 1792868400)
        self.assertEqual(limits['seven_day'], RATE_LIMITS['seven_day'])
        self.assertGreaterEqual(limits['seen_at'], before)
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ['limits.json'])

    def test_missing_rate_limits_keep_the_earlier_file(self):
        statusline.main(json.dumps({'rate_limits': RATE_LIMITS}), self.env)
        before = (self.state / 'limits.json').read_bytes()
        statusline.main(json.dumps({'model': {'id': 'x'}}), self.env)
        statusline.main(json.dumps({'rate_limits': {}}), self.env)
        statusline.main('not json', self.env)
        self.assertEqual((self.state / 'limits.json').read_bytes(), before)

    def test_wrapped_command_output_is_returned(self):
        self.wrap('printf hi')
        self.assertEqual(statusline.main(json.dumps({'rate_limits': RATE_LIMITS}), self.env), 'hi')

    def test_wrapped_command_gets_the_statusline_input(self):
        self.wrap('cat')
        text = json.dumps({'cwd': '/x'})
        self.assertEqual(statusline.main(text, self.env), text)

    def test_slow_wrapped_command_gets_the_documented_2_s(self):
        # Unpatched: _run_wrapped waits the real budget (2 s, README and CHANGELOG) and no longer.
        self.wrap('sleep 5')
        start = time.monotonic()
        out = statusline.main('{}', self.env)
        took = time.monotonic() - start
        self.assertEqual(out, '')
        self.assertGreaterEqual(took, 1.95)
        self.assertLess(took, 3.5)

    # The other give-up tests shorten the timeout: what they check is that it is kept.
    @mock.patch.object(statusline, 'WRAPPED_TIMEOUT_S', 0.2)
    def test_slow_wrapped_command_gives_up_and_limits_are_written(self):
        self.wrap('sleep 5')
        start = time.monotonic()
        out = statusline.main(json.dumps({'rate_limits': RATE_LIMITS}), self.env)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(out, '')
        self.assertEqual(self.limits()['five_hour']['resets_at'], 1792868400)

    @mock.patch.object(statusline, 'WRAPPED_TIMEOUT_S', 0.2)
    def test_slow_wrapped_child_holding_the_pipe_gives_up(self):
        self.wrap('sleep 5; echo late')
        start = time.monotonic()
        out = statusline.main('{}', self.env)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(out, '')

    @mock.patch.object(statusline, 'WRAPPED_TIMEOUT_S', 0.2)
    def test_slow_wrapped_command_leaves_no_child_running(self):
        pid_file = self.config / 'wrapped.pid'
        self.wrap("sleep 30 & echo $! > '%s'; wait" % pid_file)
        self.assertEqual(statusline.main('{}', self.env), '')
        child = int(pid_file.read_text(encoding='utf-8'))
        # The sleep is an orphan, not our child: we can't wait for it, and whether anything reaps
        # it depends on the PID 1 we run under. Dead is enough: gone, or a zombie (ps state Z),
        # which kill(pid, 0) can't tell from running.
        deadline = time.monotonic() + 5
        while not self._dead(child):
            if time.monotonic() > deadline:
                self.fail('the wrapped command\'s sleep outlived the timeout')
            time.sleep(0.05)

    @mock.patch.object(statusline, 'WRAPPED_TIMEOUT_S', 0.2)
    def test_slow_wrapped_command_gives_up_despite_a_detached_child_on_its_stdout(self):
        # A child in a session of its own is outside the process group the timeout kills, and it
        # keeps the wrapped command's stdout open: giving up must not wait for it.
        holder = self.config / 'holder.py'
        pid_file = self.config / 'holder.pid'
        holder.write_text(
            'import os, sys, time\n'
            'os.setsid()\n'
            'with open(sys.argv[1] + ".tmp", "w") as f:\n'
            '    f.write(str(os.getpid()))\n'
            'os.rename(sys.argv[1] + ".tmp", sys.argv[1])\n'
            'time.sleep(8)\n', encoding='utf-8')
        self.wrap("'%s' '%s' '%s' &" % (sys.executable, holder, pid_file))
        start = time.monotonic()
        try:
            out = statusline.main('{}', self.env)
            took = time.monotonic() - start
        finally:
            # Before tearDown removes the pid file's directory.
            self._kill_pid_in(pid_file)
        self.assertLess(took, 3)
        self.assertEqual(out, '')

    @staticmethod
    def _dead(pid):
        # ps on Linux and macOS alike: no row (exit 1) once it is gone, state Z while a zombie.
        r = subprocess.run(['ps', '-o', 'stat=', '-p', str(pid)], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, text=True, env=passed_env())
        return r.returncode != 0 or r.stdout.strip().startswith('Z')

    def _kill_pid_in(self, pid_file):
        deadline = time.monotonic() + 5
        while not pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        try:
            os.kill(int(pid_file.read_text(encoding='utf-8')), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def test_wrapped_command_keeps_the_controlling_terminal(self):
        # The script runs in a pty.fork() child: a session leader with the pty as its controlling
        # terminal, as Claude Code's statusline has its terminal. (Opening a tty as a session
        # leader gives it one on Linux but not on macOS; pty.fork() does on both.)
        try:
            import fcntl
            import pty
            import select
            import termios
        except ImportError as e:
            self.skipTest('no pty here: %s' % e)
        if shutil.which('stty') is None:
            self.skipTest('no stty here')
        self.wrap('stty size </dev/tty')
        input_file = self.config / 'input.json'
        input_file.write_text('{}', encoding='utf-8')
        argv = [sys.executable, str(ROOT / 'statusline' / 'temper_statusline.py')]
        env = passed_env(self.env)
        try:
            pid, master = pty.fork()
        except OSError as e:
            self.skipTest('no pty here: %s' % e)
        if pid == 0:
            try:
                # Set before the exec, so the size is there before anything reads it.
                fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 132, 0, 0))
                fd = os.open(str(input_file), os.O_RDONLY)
                os.dup2(fd, 0)
                os.close(fd)
                os.execve(argv[0], argv, env)
            finally:
                os._exit(127)
        output = b''
        deadline = time.monotonic() + 10
        try:
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if not ready:
                    continue
                try:
                    chunk = os.read(master, 1024)
                except OSError:  # EIO on Linux once the child has gone
                    break
                if not chunk:
                    break
                output += chunk
        finally:
            os.close(master)
            if time.monotonic() >= deadline:
                os.kill(pid, signal.SIGKILL)
            _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertEqual(output.decode('utf-8', 'replace').strip(), '40 132')

    def test_wrapped_command_nonzero_exit_still_returns_its_output(self):
        self.wrap('printf partial; exit 3')
        self.assertEqual(statusline.main('{}', self.env), 'partial')

    def test_script_prints_empty_on_bad_input(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / 'statusline' / 'temper_statusline.py')],
            input='not json', capture_output=True, text=True, timeout=10,
            env=passed_env(self.env))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')


class InstallTest(TempConfig):
    def install(self):
        return installer.install(ROOT, self.env)

    def test_install_wraps_the_existing_statusline(self):
        self.write_settings({'theme': 'dark', 'statusLine': {'type': 'command', 'command': 'mine.sh'}})
        result = self.install()
        self.assertEqual(result, {'installed': True, 'wrapped': True, 'version': '0.1.0'})
        settings = self.read_settings()
        self.assertIn('temper_statusline.py', settings['statusLine']['command'])
        self.assertEqual(settings['statusLine']['type'], 'command')
        self.assertEqual(settings['theme'], 'dark')
        wrapped = json.loads((self.state / 'wrapped-statusline.json').read_text(encoding='utf-8'))
        self.assertEqual(wrapped['command'], 'mine.sh')
        self.assertTrue((self.state / 'bin' / 'temper_statusline.py').is_file())
        self.assertTrue((self.state / 'bin' / 'temper_paths.py').is_file())
        backup = json.loads((self.state / 'settings.backup.json').read_text(encoding='utf-8'))
        self.assertEqual(backup['statusLine']['command'], 'mine.sh')

    def test_command_points_at_the_copy_in_the_state_dir(self):
        self.write_settings({})
        self.install()
        expected = "python3 '%s'" % (self.state / 'bin' / 'temper_statusline.py')
        self.assertEqual(self.read_settings()['statusLine'],
                         {'type': 'command', 'command': expected})

    def test_command_runs_from_a_config_path_with_quotes_and_shell_syntax(self):
        # Claude Code runs the command with a shell: a `'` in the path must not end the quoting,
        # and nothing in the path may run.
        odd = self.config / "it's $(touch pwned) `touch pwned2`"
        odd.mkdir()
        self.env = {'CLAUDE_CONFIG_DIR': str(odd)}
        self.state = odd / 'temper'
        self.settings = odd / 'settings.json'
        self.write_settings({})
        self.install()
        self.wrap('printf wrapped')
        command = self.read_settings()['statusLine']['command']
        result = subprocess.run(['sh', '-c', command], input='{}', capture_output=True, text=True,
                                timeout=10, cwd=str(self.config), env=passed_env(self.env))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'wrapped')
        self.assertEqual([p.name for p in self.config.iterdir()], [odd.name])

    def test_second_install_keeps_the_wrapped_command(self):
        self.write_settings({'theme': 'dark', 'statusLine': {'type': 'command', 'command': 'mine.sh'}})
        self.install()
        settings_once = self.read_settings()
        backup_once = (self.state / 'settings.backup.json').read_bytes()
        result = self.install()
        self.assertTrue(result['wrapped'])
        wrapped = json.loads((self.state / 'wrapped-statusline.json').read_text(encoding='utf-8'))
        self.assertEqual(wrapped['command'], 'mine.sh')
        self.assertEqual(self.read_settings(), settings_once)
        self.assertEqual((self.state / 'settings.backup.json').read_bytes(), backup_once)

    def test_uninstall_puts_back_the_wrapped_statusline(self):
        self.write_settings({'theme': 'dark', 'statusLine': {'type': 'command', 'command': 'mine.sh'}})
        self.install()
        self.assertEqual(installer.uninstall(self.env), {'installed': False})
        settings = self.read_settings()
        self.assertEqual(settings['statusLine'], {'type': 'command', 'command': 'mine.sh'})
        self.assertEqual(settings['theme'], 'dark')
        self.assertFalse((self.state / 'wrapped-statusline.json').exists())

    def test_install_without_statusline_then_uninstall_removes_the_key(self):
        self.write_settings({'theme': 'dark'})
        result = self.install()
        self.assertFalse(result['wrapped'])
        self.assertFalse((self.state / 'wrapped-statusline.json').exists())
        installer.uninstall(self.env)
        self.assertEqual(self.read_settings(), {'theme': 'dark'})

    def test_symlinked_settings_stay_a_link_through_install_and_uninstall(self):
        dotfiles = self.config / 'dotfiles'
        dotfiles.mkdir()
        target = dotfiles / 'settings.json'
        target.write_text(json.dumps(
            {'theme': 'dark', 'statusLine': {'command': 'echo mine'}}), encoding='utf-8')
        self.settings.symlink_to(target)
        self.install()
        self.assertTrue(self.settings.is_symlink())
        self.assertIn('temper_statusline.py',
                      json.loads(target.read_text(encoding='utf-8'))['statusLine']['command'])
        installer.uninstall(self.env)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')),
                         {'theme': 'dark', 'statusLine': {'command': 'echo mine'}})

    @unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root ignores the read-only modes')
    def test_settings_linked_into_a_read_only_directory_still_install_and_uninstall(self):
        # As with Nix home-manager, which links settings.json into /nix/store.
        store = self.config / 'store'
        store.mkdir()
        target = store / 'settings.json'
        target.write_text(json.dumps({'theme': 'dark'}), encoding='utf-8')
        self.settings.symlink_to(target)
        target.chmod(0o444)
        store.chmod(0o555)
        try:
            self.assertEqual(self.install(), {'installed': True, 'wrapped': False, 'version': '0.1.0'})
            self.assertIn('temper_statusline.py', self.read_settings()['statusLine']['command'])
            installer.uninstall(self.env)
            self.assertEqual(self.read_settings(), {'theme': 'dark'})
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), {'theme': 'dark'})
            self.assertEqual(sorted(p.name for p in store.iterdir()), ['settings.json'])
        finally:
            store.chmod(0o755)
            target.chmod(0o644)

    def test_backup_keeps_the_settings_mode_and_is_never_open_to_others(self):
        # SECOND-SAFETY-3: settings.json can hold env secrets or an apiKeyHelper. The backup
        # keeps its mode, and is created 0600 from the start, so it is never 0644 for a moment.
        real_open = os.open
        created = []

        def spy_open(path, flags, mode=0o777, *args, **kwargs):
            if str(path).endswith('settings.backup.json'):
                created.append((flags, mode))
            return real_open(path, flags, mode, *args, **kwargs)

        old_umask = os.umask(0)
        try:
            for mode in (0o600, 0o640):
                with self.subTest(mode=oct(mode)):
                    shutil.rmtree(self.state, ignore_errors=True)
                    self.write_settings({'env': {'API_KEY': 'secret'}})
                    self.settings.chmod(mode)
                    original = self.settings.read_bytes()
                    created.clear()
                    with mock.patch.object(installer.os, 'open', side_effect=spy_open):
                        self.install()
                    backup = self.state / 'settings.backup.json'
                    self.assertEqual(backup.read_bytes(), original)
                    self.assertEqual(stat.S_IMODE(backup.stat().st_mode), mode)
                    self.assertEqual(len(created), 1, created)
                    flags, made = created[0]
                    self.assertEqual(made & 0o777, 0o600)
                    self.assertTrue(flags & os.O_EXCL)
        finally:
            os.umask(old_umask)

    def test_install_without_settings_file(self):
        self.install()
        self.assertIn('temper_statusline.py', self.read_settings()['statusLine']['command'])

    def test_install_refreshes_a_stale_copy(self):
        self.write_settings({})
        self.install()
        copy = self.state / 'bin' / 'temper_statusline.py'
        copy.write_text(copy.read_text(encoding='utf-8').replace(
            "VERSION = '0.1.0'", "VERSION = '0.0.9'"), encoding='utf-8')
        self.assertEqual(installer.status(self.env)['copied_version'], '0.0.9')
        self.install()
        self.assertIn("VERSION = '0.1.0'", copy.read_text(encoding='utf-8'))
        self.assertEqual(installer.status(self.env)['copied_version'], '0.1.0')

    def test_status(self):
        self.assertEqual(installer.status(self.env),
                         {'installed': False, 'copied_version': None, 'limits_age_s': None})
        self.write_settings({})
        self.install()
        statusline.main(json.dumps({'rate_limits': RATE_LIMITS}), self.env)
        status = installer.status(self.env)
        self.assertTrue(status['installed'])
        self.assertEqual(status['copied_version'], '0.1.0')
        self.assertIsInstance(status['limits_age_s'], int)
        self.assertLess(status['limits_age_s'], 60)

    def test_installed_copy_runs(self):
        self.write_settings({})
        self.install()
        self.wrap('printf wrapped')
        result = subprocess.run(
            [sys.executable, str(self.state / 'bin' / 'temper_statusline.py')],
            input=json.dumps({'rate_limits': RATE_LIMITS}), capture_output=True, text=True,
            timeout=10, env=passed_env(self.env))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, 'wrapped')
        self.assertTrue((self.state / 'limits.json').is_file())

    def test_cli_prints_json(self):
        env = passed_env(self.env)
        script = str(ROOT / 'scripts' / 'install_statusline.py')
        for action, installed in (('install', True), ('status', True), ('uninstall', False)):
            result = subprocess.run([sys.executable, script, action], capture_output=True,
                                    text=True, timeout=10, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)['installed'], installed)
        bad = subprocess.run([sys.executable, script, 'nope'], capture_output=True,
                             text=True, timeout=10, env=env)
        self.assertEqual(bad.returncode, 1)


if __name__ == '__main__':
    unittest.main()
