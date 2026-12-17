#!/usr/bin/env python3
"""Is a branch (and its worktree), or a detached worktree, safe to delete? (spec 8)

Branch mode: safe means the work is on the remote: the branch tip is reachable from the
remote's default branch, or equals `<remote>/<branch>`; and the worktree, when given, is a
worktree of the repo whose HEAD is on the remote too and has nothing uncommitted or untracked,
and no ignored file except those matching a disposable pattern (amendment A10: `git worktree
remove` deletes ignored files without asking).

Detached mode (`--detached --worktree P`, for the throwaway worktrees under
`.temper/worktrees/<epic>/tmp/`): the worktree is a worktree of the repo, its HEAD is detached
and reachable from the remote's default branch or any other `<remote>/*` branch, and its status
is clean as above.

A branch or HEAD also counts as on the remote when it was rebased onto the default branch
before it merged, and has no merge commit past it: every commit on it has a patch-id
equivalent there (`git patch-id --verbatim`, so whitespace counts), or, with `--epic-branch`
and the epic merged (its ref, not an ancestor of the commit judged, is on the default branch),
`git merge-tree --write-tree` of each leftover commit and of the whole of it into the default
branch leaves the default branch's tree unchanged, with no merge driver on a changed path. Both
routes need git 2.40+. When accepted by patch-id or merge-tree, the output also carries the
judged `tip` and `how`.

The check deletes nothing. A usage error is exit 1 with a reason, never argparse's exit 2.

CLI: python3 scripts/cleanup_check.py <repo> [<branch>] [--detached] [--worktree P]
                                      [--remote R] [--epic-branch B] [--no-fetch] [--disposable PATTERN]...
Prints {"ok": bool, "reasons": [...]} and exits 0 when ok, 1 when not.
"""
import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys

def _git(repo, *args):
    return subprocess.run(
        ['git', '-C', repo, *args],
        check=False, capture_output=True, text=True,
    )


def _rev(repo, ref):
    """The commit a ref points to, or None when it doesn't exist."""
    proc = _git(repo, 'rev-parse', '--verify', '--quiet', '--end-of-options', f'{ref}^{{commit}}')
    sha = proc.stdout.strip()
    return sha if proc.returncode == 0 and sha else None


def _default_branch(repo, remote):
    """`<remote>/<default>` from the remote's HEAD, else <remote>/main, else <remote>/master."""
    proc = _git(repo, 'symbolic-ref', '--quiet', '--short', f'refs/remotes/{remote}/HEAD')
    name = proc.stdout.strip()
    if proc.returncode == 0 and name and _rev(repo, f'refs/remotes/{name}'):
        return name
    for candidate in ('main', 'master'):
        if _rev(repo, f'refs/remotes/{remote}/{candidate}'):
            return f'{remote}/{candidate}'
    return None


def _match_segments(pat, segs):
    """Does the list of pattern segments match the list of path segments exactly?

    Each segment is matched on its own, so `*`, `?` and `[...]` never match `/`. A `**`
    segment matches zero or more whole segments; a trailing `**` matches one or more
    (gitignore: `out/**` is what is inside out, not out itself).
    """
    if not pat:
        return not segs
    head, rest = pat[0], pat[1:]
    if head == '**':
        if not rest:
            return len(segs) >= 1
        return any(_match_segments(rest, segs[i:]) for i in range(len(segs) + 1))
    return bool(segs) and fnmatch.fnmatchcase(segs[0], head) and _match_segments(rest, segs[1:])


def _disposable(path, patterns):
    """Does an ignored path match one of the `disposable:` patterns from project.md?

    gitignore-style, simplified: a trailing `/` matches a directory only; a pattern with a
    leading or inner `/` is anchored at the worktree root and matched segment by segment, so
    `*` never matches `/` and only `**` spans directories; any other pattern matches one path
    component at any depth. `*`, `?` and `[...]` are fnmatch wildcards.
    """
    parts = path.rstrip('/').split('/')
    for pat in patterns:
        name = pat.strip('/')
        if not name:
            continue
        dir_only = pat.endswith('/')
        # A directory pattern matches the parents of a file, never the file's own name.
        last = len(parts) - 1 if dir_only and not path.endswith('/') else len(parts)
        if pat.startswith('/') or '/' in name:
            segs = name.split('/')
            if any(_match_segments(segs, parts[:i]) for i in range(1, last + 1)):
                return True
        elif any(fnmatch.fnmatchcase(part, name) for part in parts[:last]):
            return True
    return False


def _worktree_of(repo, worktree):
    """Is the path a worktree of <repo> itself?

    Inside a plain directory, git status reports the enclosing repo, and a worktree of another
    repo says nothing about <repo>'s work.
    """
    top = _git(worktree, 'rev-parse', '--show-toplevel')
    common = _git(worktree, 'rev-parse', '--git-common-dir')
    repo_common = _git(repo, 'rev-parse', '--git-common-dir')
    return not (any(p.returncode != 0 for p in (top, common, repo_common))
                or os.path.realpath(top.stdout.strip()) != os.path.realpath(worktree)
                or os.path.realpath(os.path.join(worktree, common.stdout.strip()))
                != os.path.realpath(os.path.join(repo, repo_common.stdout.strip())))


def _status_reasons(worktree, disposable):
    """Reasons from the worktree's status: uncommitted, untracked or non-disposable ignored."""
    proc = _git(worktree, 'status', '--porcelain', '-z', '--ignored', '--untracked-files=all')
    if proc.returncode != 0:
        return [f'could not read the status of worktree {worktree}']
    reasons = []
    changed = untracked = 0
    ignored = []
    entries = iter(proc.stdout.split('\0'))
    for entry in entries:
        if not entry.strip():
            continue
        code, path = entry[:2], entry[3:]
        if code == '??':
            untracked += 1
        elif code == '!!':
            if not _disposable(path, disposable):
                ignored.append(path)
        else:
            changed += 1
            if code[0] in 'RC':
                next(entries, None)  # a rename's or copy's source path
    if changed or untracked:
        reasons.append(
            f'worktree {worktree} has {changed} uncommitted and '
            f'{untracked} untracked file(s)'
        )
    if ignored:
        shown = ', '.join(ignored[:5]) + (', ...' if len(ignored) > 5 else '')
        reasons.append(
            f'worktree {worktree} has {len(ignored)} ignored file(s) that match no '
            f'disposable pattern: {shown}'
        )
    return reasons


def _remote_branches(repo, remote):
    """Every `refs/remotes/<remote>/*` ref except `<remote>/HEAD`."""
    proc = _git(repo, 'for-each-ref', '--format=%(refname)', f'refs/remotes/{remote}/')
    if proc.returncode != 0:
        return []
    return [ref for ref in proc.stdout.splitlines()
            if ref and ref != f'refs/remotes/{remote}/HEAD']


_GIT_VERSION = {}


def _git_version(repo):
    """git's (major, minor), or (0, 0) when it can't be read. Asked once per repo and process;
    a failure is not remembered."""
    if repo not in _GIT_VERSION:
        m = re.search(r'(\d+)\.(\d+)', _git(repo, '--version').stdout)
        if not m:
            return (0, 0)
        _GIT_VERSION[repo] = (int(m.group(1)), int(m.group(2)))
    return _GIT_VERSION[repo]


def _patch_ids(repo, rev_args):
    """{whitespace-exact patch id: commit} of the non-merge commits in a revision range, or
    None when git fails. `git cherry` ignores whitespace, which is not safe in Python or a
    Makefile, so this uses `git patch-id --verbatim` (git 2.40+)."""
    # Fixed context and no external diff: diff.context, GIT_DIFF_OPTS and GIT_EXTERNAL_DIFF
    # would otherwise change what a patch id covers (with no context, the same lines added
    # in two different functions match).
    env = {k: v for k, v in os.environ.items()
           if k not in ('GIT_DIFF_OPTS', 'GIT_EXTERNAL_DIFF')}
    log = subprocess.run(
        ['git', '-C', repo, '-c', 'diff.noprefix=false', '-c', 'diff.mnemonicPrefix=false',
         '-c', 'diff.suppressBlankEmpty=false',
         'log', '-p', '-U3', '--full-index', '--no-merges', '--no-color', '--no-ext-diff',
         '--no-textconv', '--no-renames', '--no-relative', '--submodule=short',
         '--ignore-submodules=none', '--no-show-signature', '--format=commit %H', *rev_args],
        check=False, capture_output=True, text=True, env=env)
    if log.returncode != 0:
        return None
    proc = subprocess.run(['git', '-C', repo, 'patch-id', '--verbatim'], input=log.stdout,
                          check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    ids = {}
    for ln in proc.stdout.splitlines():
        parts = ln.split()
        if len(parts) == 2:
            ids[parts[0]] = parts[1]
    return ids


def _unmatched(repo, head, target_ref, listed=None):
    """Non-merge commits on <head> with no whitespace-exact patch-id equivalent on the target
    (commits since their merge base), or None when git fails. A commit with an empty diff has
    no id and counts as unmatched. A rebase rewrites commits but keeps their patch ids.
    `listed`, when given, is `rev-list --no-merges <target>..<head>` already run."""
    mb = _git(repo, 'merge-base', target_ref, head)
    if mb.returncode != 0:
        return None
    base = mb.stdout.strip()
    mine = _patch_ids(repo, [f'{target_ref}..{head}'])
    theirs = _patch_ids(repo, [f'{base}..{target_ref}'])
    if mine is None or theirs is None:
        return None
    if listed is None:
        listed = _git(repo, 'rev-list', '--no-merges', f'{target_ref}..{head}')
    if listed.returncode != 0:
        return None
    have = {c for pid, c in mine.items() if pid in theirs}
    return [c for c in listed.stdout.split() if c not in have]


def _merge_attr_reasons(repo, head, commits):
    """Paths changed on <head> (or by <commits>) that a `merge` attribute covers: a merge
    driver (`union`, `ours`, a configured one) can discard a side's changes, so a no-op merge
    proves nothing there. Returns [(path, attribute value)]; None when git fails."""
    paths = set()
    for c in commits:
        proc = _git(repo, 'diff-tree', '-r', '--no-renames', '--root', '--name-only', '-z',
                    '--no-commit-id', c)
        if proc.returncode != 0:
            return None
        paths.update(x for x in proc.stdout.split('\0') if x)
    if not paths:
        return []
    covered = []
    for source in ([], ['--source', head]):
        proc = subprocess.run(['git', '-C', repo, 'check-attr', *source, '-z', '--stdin', 'merge'],
                              input='\0'.join(sorted(paths)) + '\0', check=False,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            return None
        toks = proc.stdout.split('\0')
        for i in range(0, len(toks) - 2, 3):
            if toks[i + 2] != 'unspecified':
                covered.append((toks[i], toks[i + 2]))
    return sorted(set(covered))


def _paths_of(repo, commits):
    paths = set()
    for c in commits:
        proc = _git(repo, 'diff-tree', '-r', '--no-renames', '--root', '--name-only', '-z',
                    '--no-commit-id', c)
        if proc.returncode != 0:
            return None
        paths.update(x for x in proc.stdout.split('\0') if x)
    return paths


def _epic_merged(repo, epic_branch, remote, target_ref, head):
    """Is the epic itself on the target? Only its refs count (local or remote): the tip is an
    ancestor of the target or patch-id equivalent to it; is not an ancestor of the commit being
    judged (a stale ref at the fork point proves nothing); and its own commits (beyond its
    merge base with the work) touch a path the judged commits touch, so a ref with no work of
    its own never counts. Commit messages are never read."""
    if not epic_branch:
        return False
    judged = _git(repo, 'rev-list', '--no-merges', f'{target_ref}..{head}').stdout.split()
    mine = _paths_of(repo, judged)
    for ref in (f'refs/remotes/{remote}/{epic_branch}', f'refs/heads/{epic_branch}'):
        tip = _rev(repo, ref)
        if tip is None:
            continue
        if _git(repo, 'merge-base', '--is-ancestor', tip, head).returncode == 0:
            continue
        mb = _git(repo, 'merge-base', head, tip).stdout.strip()
        if not mb:
            continue
        own = _git(repo, 'rev-list', '--no-merges', f'{mb}..{tip}').stdout.split()
        theirs = _paths_of(repo, own)
        if not mine or not theirs or not (mine & theirs):
            continue
        if _git(repo, 'merge-base', '--is-ancestor', tip, target_ref).returncode == 0:
            return True
        if _unmatched(repo, tip, target_ref) == []:
            return True
    return False


def _tree_of(repo, ref):
    return _git(repo, 'rev-parse', f'{ref}^{{tree}}').stdout.strip()


def _noop_merge(repo, target_ref, head, base=None):
    """Does git's own 3-way merge of <head> into the target (with `base` as merge base when
    given: a cherry-pick of one commit) leave the target's tree as it is? True only on exit 0
    and a printed tree equal to the target's, mode changes, line endings and ordering included."""
    args = ['merge-tree', '--write-tree']
    if base:
        args.append(f'--merge-base={base}')
    proc = _git(repo, *args, target_ref, head)
    if proc.returncode != 0 or not proc.stdout.strip():
        return False
    return proc.stdout.split('\n', 1)[0].strip() == _tree_of(repo, target_ref)


def _on_target(repo, head, remote, default, epic_merged, why=None):
    """(ok, how) for a commit that may have been rebased onto the target before it merged.

    Needs git 2.40+ for everything but (a). Accepted when (a) it is an ancestor of the target
    ('ancestor'); or, with no merge commit between the target and it, (b) every commit on it
    has a whitespace-exact patch-id equivalent on the target ('patch-id'); or (c) the epic is
    merged, and every commit left over by (b), typically one whose conflicts were resolved in
    a rebase, applies to the target as a no-op under git's own merge, and so does the whole of
    it ('merge-tree'). Route (c) is refused where a `merge` attribute (a merge driver) covers
    a changed path. Anything else is not on the target.
    """
    if default is None or head is None:
        return (False, None)
    target_ref = f'refs/remotes/{default}'
    if _git(repo, 'merge-base', '--is-ancestor', head, target_ref).returncode == 0:
        return (True, 'ancestor')
    if _git_version(repo) < (2, 40):
        return (False, None)
    merges = _git(repo, 'rev-list', '--merges', f'{target_ref}..{head}')
    if merges.returncode != 0 or merges.stdout.strip():
        return (False, None)  # patch ids cannot see merge commits
    listed = _git(repo, 'rev-list', '--no-merges', f'{target_ref}..{head}')
    left = _unmatched(repo, head, target_ref, listed)
    if left is None:
        return (False, None)
    if not left:
        return (True, 'patch-id')
    if not epic_merged(target_ref, head):
        return (False, None)
    allc = listed.stdout.split()
    covered = _merge_attr_reasons(repo, head, allc)
    if covered != []:
        if covered and why is not None:
            shown = ', '.join(f'{p} (merge={v})' for p, v in covered[:5])
            why.append(f'a merge driver covers {shown}: a merge cannot show the work is on '
                       f'the target')
        return (False, None)
    for c in left:
        base = _git(repo, 'rev-parse', '--verify', '--quiet', f'{c}^')
        if base.returncode != 0 or not _noop_merge(repo, target_ref, c, base.stdout.strip()):
            return (False, None)
    if _noop_merge(repo, target_ref, head):
        return (True, 'merge-tree')
    return (False, None)


def _check_branch(repo, branch, worktree, remote, disposable, epic_branch=None, info=None):
    reasons = []
    epic_merged_for = lambda target_ref, head: _epic_merged(repo, epic_branch, remote, target_ref, head)  # noqa: E731

    tip = _rev(repo, f'refs/heads/{branch}')
    default = _default_branch(repo, remote)
    remote_tip = _rev(repo, f'refs/remotes/{remote}/{branch}')
    merged = None
    if tip is None:
        reasons.append(f'branch {branch} not found in {repo}')
    else:
        why = []
        merged, how = _on_target(repo, tip, remote, default, epic_merged_for, why)
        if info is not None and how in ('patch-id', 'merge-tree'):
            info.update(tip=tip, how=how)
        pushed = remote_tip == tip
        if not (merged or pushed):
            reasons += [f'branch {branch}: {w}' for w in why]
            where = default if default is not None else f'{remote} (no default branch found)'
            reasons.append(
                f'branch {branch} is not on {remote}: its tip {tip[:12]} is not reachable '
                f'from {where}, does not equal {remote}/{branch}, and not every commit on it '
                f'has an equivalent on the target (by patch id, or by content once the epic '
                f'is merged)'
            )

    if worktree is not None:
        if not _worktree_of(repo, worktree):
            reasons.append(f'{worktree} is not a worktree of {repo}; not deleting')
        else:
            # The worktree's HEAD must be on the remote too: a detached HEAD (a stopped rebase,
            # a `checkout --detach`) can hold commits that are on no branch.
            head = _rev(worktree, 'HEAD')
            refs = []
            if remote_tip:
                refs.append(f'refs/remotes/{remote}/{branch}')
            # The usual case, HEAD at the branch tip: the tip was judged just above.
            head_merged = merged if head is not None and head == tip else None
            if head_merged is None and head is not None:
                head_merged = _on_target(repo, head, remote, default, epic_merged_for)[0]
            if head is None or not (
                    head_merged
                    or any(_git(repo, 'merge-base', '--is-ancestor', head, ref).returncode == 0
                           for ref in refs)):
                shown = head[:12] if head else '(none)'
                reasons.append(
                    f'worktree {worktree} HEAD {shown} is not on {remote}: it is not reachable '
                    f'from {default or "its default branch"} or {remote}/{branch}, and the work on it '
                    f'has no patch-id or merge-tree equivalent on the default branch'
                )
            reasons += _status_reasons(worktree, disposable)

    return reasons


def _check_detached(repo, worktree, remote, disposable, epic_branch=None, info=None):
    if not _worktree_of(repo, worktree):
        return [f'{worktree} is not a worktree of {repo}; not deleting']
    reasons = []
    sym = _git(worktree, 'symbolic-ref', '-q', 'HEAD')
    if sym.returncode == 0:
        ref = sym.stdout.strip()
        reasons.append(f'worktree {worktree} is not detached: it has {ref} checked out')
    head = _rev(worktree, 'HEAD')
    default = _default_branch(repo, remote)
    refs = [f'refs/remotes/{default}'] if default is not None else []
    refs += [ref for ref in _remote_branches(repo, remote) if ref not in refs]
    epic_merged_for = lambda target_ref, head: _epic_merged(repo, epic_branch, remote, target_ref, head)  # noqa: E731
    why = []
    on_target = _on_target(repo, head, remote, default, epic_merged_for, why)
    if info is not None and on_target[1] in ('patch-id', 'merge-tree'):
        info.update(tip=head, how=on_target[1])
    if head is None or not (
            any(_git(repo, 'merge-base', '--is-ancestor', head, ref).returncode == 0
                for ref in refs)
            or on_target[0]):
        shown = head[:12] if head else '(none)'
        reasons.append(
            f'worktree {worktree} HEAD {shown} is not on {remote}: it is not reachable '
            f'from any {remote} branch, and not every commit on it has an equivalent on the '
            f'target (by patch id, or by content once the epic is merged)'
        )
        reasons += [f'worktree {worktree}: {w}' for w in why]
    return reasons + _status_reasons(worktree, disposable)


def _usage_error(branch, worktree, detached):
    """The usage reason, or None when the arguments are a valid combination."""
    if detached and branch is not None:
        return 'give either a branch or --detached, not both'
    if not detached and branch is None:
        return 'give either a branch or --detached'
    if detached and worktree is None:
        return '--detached needs --worktree'
    return None


def check(repo: str, branch=None, worktree=None, remote: str = 'origin', fetch: bool = True,
          disposable=(), detached: bool = False, epic_branch=None, info=None):
    """Return (ok, reasons). Every failed condition adds one reason. Deletes nothing."""
    usage = _usage_error(branch, worktree, detached)
    if usage is not None:
        return (False, [usage])

    if fetch:
        # --prune: a remote branch deleted unmerged must not leave a stale tracking ref
        # that still equals the local tip (spec 8: never delete work not on the remote).
        proc = _git(repo, 'fetch', '--quiet', '--prune', '--end-of-options', remote)
        if proc.returncode != 0:
            return (False, [f'could not fetch {remote}; not deleting'])

    if detached:
        reasons = _check_detached(repo, worktree, remote, disposable, epic_branch, info)
    else:
        reasons = _check_branch(repo, branch, worktree, remote, disposable, epic_branch, info)
    return (not reasons, reasons)


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise _UsageError(message)


def main(argv=None) -> int:
    parser = _Parser(description='Is a branch and its worktree, or a detached worktree, '
                                 'safe to delete?')
    parser.add_argument('repo')
    parser.add_argument('branch', nargs='?', default=None)
    parser.add_argument('--detached', action='store_true',
                        help='check the detached worktree given by --worktree; no branch')
    parser.add_argument('--worktree', default=None)
    parser.add_argument('--remote', default='origin')
    parser.add_argument('--no-fetch', dest='fetch', action='store_false')
    parser.add_argument('--disposable', action='append', default=[], metavar='PATTERN',
                        help='an ignored-file pattern safe to delete with the worktree '
                             '(repeatable; from the disposable line of .temper/project.md)')
    parser.add_argument('--epic-branch', default=None, metavar='BRANCH',
                        help="the epic's branch; lets a task branch rebased onto the target "
                             'count as merged by content once the epic is merged')
    try:
        opts = parser.parse_args(argv)
    except _UsageError as exc:
        print(json.dumps({'ok': False, 'reasons': [f'usage: {exc}']}))
        return 1
    try:
        info = {}
        ok, reasons = check(opts.repo, opts.branch, worktree=opts.worktree,
                            remote=opts.remote, fetch=opts.fetch,
                            disposable=opts.disposable, detached=opts.detached,
                            epic_branch=opts.epic_branch, info=info)
    except Exception as exc:  # any surprise means "not safe"
        info = {}
        ok, reasons = False, [f'cleanup check failed: {exc}; not deleting']
    print(json.dumps({'ok': ok, 'reasons': reasons, **info}))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
