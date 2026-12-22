"""temper's statusline: records the usage limits, then shows the user's own statusline.

Claude Code runs this with the statusline JSON on stdin. When the input holds
``rate_limits`` with a five-hour or seven-day value, they are written to
``<state>/limits.json``; otherwise the earlier file is left alone. If the user had a statusline before temper, its
command (saved in ``<state>/wrapped-statusline.json``) gets the same input and
its output is printed. It is given up on after 2 seconds. Nothing here ever
fails loudly: on any error the script prints nothing and exits 0.
"""

import json
import os
import sys
import time

VERSION = '0.1.0'

WRAPPED_TIMEOUT_S = 2

_here = os.path.dirname(os.path.abspath(__file__))
# In <state>/bin/ the copy of temper_paths sits next to this file; in the plugin
# checkout it is in ../scripts/.
for _path in (os.path.join(os.path.dirname(_here), 'scripts'), _here):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import temper_paths  # noqa: E402


def _write_limits(state, rate_limits):
    state.mkdir(parents=True, exist_ok=True)
    data = {
        'version': 1,
        'seen_at': int(time.time()),
        'five_hour': rate_limits.get('five_hour'),
        'seven_day': rate_limits.get('seven_day'),
    }
    temper_paths.write_atomic(state / 'limits.json', json.dumps(data))


def _record_limits(stdin_text, state):
    try:
        payload = json.loads(stdin_text)
        rate_limits = payload.get('rate_limits') if isinstance(payload, dict) else None
        if isinstance(rate_limits, dict) and (
                rate_limits.get('five_hour') is not None
                or rate_limits.get('seven_day') is not None):
            _write_limits(state, rate_limits)
    except Exception:
        pass


def _run_wrapped(command, stdin_text):
    # Imported here: a refresh with no wrapped command never needs them, and they take milliseconds to load.
    import signal
    import subprocess

    # Its own process group, so a timeout ends the command's children too, not only the shell:
    # otherwise every slow refresh leaves them running. A group, not a session: a new session
    # would lose the controlling terminal that commands like `stty size </dev/tty` read. The
    # group is in the terminal's background, where setting its modes or writing to it would stop
    # the command with SIGTTOU (uutils `stty size` does both) until the timeout. SIGTTOU is
    # ignored here, which holds for a command the shell execs directly: it goes ahead as it did
    # in the caller's own group. A shell resets SIGTTOU to default in the commands it forks
    # (macOS /bin/sh and zsh do), so a compound command that sets terminal modes may still stop
    # and wait out the timeout.
    group = {}
    if hasattr(os, 'setpgrp'):
        def _own_group():
            os.setpgrp()
            signal.signal(signal.SIGTTOU, signal.SIG_IGN)
        group = {'preexec_fn': _own_group}
    try:
        proc = subprocess.Popen(command, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, **group)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ''
    try:
        out, _err = proc.communicate(stdin_text, timeout=WRAPPED_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        try:
            if group and hasattr(os, 'killpg'):
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except OSError:
            pass
        # Never wait for the pipes: a child that left the group (setsid, a daemon) may hold them
        # open for as long as it likes. The shell itself was killed, so reaping it is quick.
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if pipe is not None:
                    pipe.close()
            except Exception:
                pass
        try:
            proc.wait(timeout=0.5)
        except Exception:
            pass
        return ''
    return out or ''


def main(stdin_text, env):
    """The text to print for this statusline input."""
    try:
        state = temper_paths.state_dir(env)
    except Exception:
        return ''
    _record_limits(stdin_text, state)
    try:
        wrapped_path = state / 'wrapped-statusline.json'
        if not wrapped_path.is_file():
            return ''
        wrapped = json.loads(wrapped_path.read_text(encoding='utf-8'))
        command = wrapped.get('command') if isinstance(wrapped, dict) else None
        if not isinstance(command, str) or not command:
            return ''
        return _run_wrapped(command, stdin_text)
    except Exception:
        return ''


if __name__ == '__main__':
    try:
        out = main(sys.stdin.read(), os.environ)
    except Exception:
        out = ''
    try:
        sys.stdout.write(out)
        sys.stdout.flush()
    except Exception:
        pass
    sys.exit(0)
