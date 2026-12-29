"""The committed script an installed block calls lore-eden through.

The block is committed and other people clone it, so it cannot name this
checkout's path. It runs ``.lefthook/scripts/lore-eden.sh``, a copy of
``gates/scripts/workspace-lore-eden.sh``, which finds lore-eden on the machine it
runs on. The copy holds only that lookup; the gates stay here.

Installing also records this checkout in the clone's git config
(``lore-eden.root``): per machine, shared by every worktree of the clone, never
committed. With it recorded, a lore-eden that later moves makes the hook refuse
instead of reading as a machine that never had one.

Stdlib only, like the installer that imports it.
"""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from precommit_git_diff import scrubbed_git_env  # noqa: E402 - path set above

LAUNCHER = ".lefthook/scripts/lore-eden.sh"
CONFIG_KEY = "lore-eden.root"

_TEMPLATE = "workspace-lore-eden.sh"
#: The line that makes a file at LAUNCHER ours to overwrite.
_MANAGED_LINE = "# lore-eden launcher (managed)"
_EXECUTABLE = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH


class LauncherRefused(RuntimeError):
    """The launcher cannot be written here, and why."""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=scrubbed_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _primary_checkout(repo: Path) -> Path | None:
    """The checkout every linked worktree of ``repo`` shares, or None outside git."""
    common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common.stdout.strip()).parent if common.returncode == 0 else None


def _is_current(target: Path, template: str) -> bool:
    if not target.exists() and not target.is_symlink():
        return False
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as exc:
        raise LauncherRefused(f"cannot read {target}: {exc}") from exc
    if not any(line.startswith(_MANAGED_LINE) for line in lines):
        raise LauncherRefused(
            f"{target} exists and is not lore-eden's launcher; rename it, then install again"
        )
    return lines == template.splitlines()


def _write(repo: Path, target: Path, template: str) -> None:
    if _git(repo, "check-ignore", "-q", LAUNCHER).returncode == 0:
        raise LauncherRefused(
            f"{repo} ignores {LAUNCHER}, so its hooks would name a script nobody else "
            "gets; un-ignore it, then install again"
        )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(template)
        # The hook runs it with bash, but a repository may hold its hook scripts
        # to being executable. This one's own suite does.
        target.chmod(target.stat().st_mode | _EXECUTABLE)
    except OSError as exc:
        raise LauncherRefused(f"cannot write {target}: {exc}") from exc


def sync_launcher(repo: Path, gates_root: Path, *, check: bool) -> list[str]:
    """Write the launcher and record where lore-eden is; what was stale.

    With ``check``, only report. Call it before writing a block that runs the
    launcher, so a block never names a script that is not there.
    """
    source = gates_root.resolve().parent / "scripts" / _TEMPLATE
    try:
        template = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise LauncherRefused(
            f"cannot read {source}: {exc}. Path mode installs from a lore-eden "
            "checkout; without one, use --mode package"
        ) from exc

    checkout = source.parents[2]
    # A linked worktree is deleted once its branch lands, and every hook that
    # recorded it would refuse from then on.
    lore_eden = _primary_checkout(checkout) or checkout
    target = repo / LAUNCHER
    stale = []
    if not _is_current(target, template):
        stale.append(LAUNCHER)
        if not check:
            _write(repo, target, template)

    primary = _primary_checkout(repo)
    if primary is None:
        print(f"note: {repo} is not a git repository; {CONFIG_KEY} not recorded", file=sys.stderr)
        return stale
    recorded = _git(repo, "config", "--type=path", "--get", CONFIG_KEY).stdout.strip()
    found = Path(recorded) if recorded else primary.parent / "lore-eden"
    if found.resolve() != lore_eden.resolve():
        stale.append(f"git config {CONFIG_KEY}")
    if not check:
        result = _git(repo, "config", "--local", CONFIG_KEY, str(lore_eden))
        if result.returncode != 0:
            raise LauncherRefused(
                f"could not record {CONFIG_KEY} in {repo}: {result.stderr.strip()}"
            )
    return stale
