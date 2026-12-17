"""The variables a test passes to a child process (claude, git, python): only what those CLIs
need to run, plus the test's own extras. Never the developer's whole environment, so no key or
token on their machine reaches a spawned CLI. The node twin is test/env.mjs; keep the lists equal."""
import os

PASSED = (
    'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TERM', 'TMPDIR', 'TZ',
    'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
)


def passed_env(extra=None, **kw):
    env = {k: os.environ[k] for k in PASSED if k in os.environ}
    env.update(extra or {})
    env.update(kw)
    return env
