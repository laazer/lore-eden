"""The two package-mode surfaces the suite names and nothing drives.

Both are in R7 of the specification and in the installed block, and neither has
a test anywhere else in this suite:

* **`bootstrap-node`.** R7's constraint is not that it works — it is that it
  *refuses*. `npm ci` deletes any existing `node_modules` before it installs, so
  a `bootstrap-node` that runs it unconditionally wipes a directory the consumer
  may also be using, in a package directory the consumer did not choose. The
  refusal is the behaviour; running npm is the easy part. The destructive half
  is what is asserted here, and it is asserted by checking that a file inside a
  pre-existing `node_modules` is still there afterwards — not by reading the
  message, which would pass against a command that printed a warning and then
  deleted the directory anyway.

* **`--require-version`.** `install_workspace_hooks` writes it into every
  package-mode block, and `test_install_workspace_hooks.py` asserts the flag
  appears in the text. What happens when the pin does not match is the point of
  the flag — "so a consumer on a different pin is told rather than silently
  graded by other rules" — and nothing asserts it. A flag written into every
  consumer's hook whose mismatch path has never run is a flag that is wrong in
  every consumer's hook.

Both are driven over a **copy** of the package directory, so a refusal that
turned out to be a deletion destroys a temporary tree rather than this
checkout's own `node_modules`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Repo
from precommit_git_diff import scrubbed_git_env
from repo_paths import GATES_ROOT, PACKAGE_DIR

#: Read out of the project metadata rather than written here, so the pin in
#: this file cannot be the stale one.
VERSION = re.search(
    r'^version\s*=\s*"([^"]+)"',
    (GATES_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
    re.MULTILINE,
).group(1)

#: A file inside `node_modules` whose survival is the whole assertion. Its name
#: is not special; what matters is that nothing but a deletion removes it.
CANARY = "node_modules/.lore-eden-canary"


@pytest.fixture
def package_copy(tmp_path: Path) -> Path:
    """A throwaway copy of the installed package directory.

    `cli.py` resolves its own package directory from `__file__`, so a copy is a
    faithful stand-in for a `site-packages` install — and the only safe place to
    test a command documented as capable of deleting one.
    """
    destination = tmp_path / "lore_eden_gates"
    shutil.copytree(
        PACKAGE_DIR,
        destination,
        ignore=shutil.ignore_patterns("node_modules", "__pycache__", "*.egg-info"),
    )
    return destination


def invoke(package: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(package / "cli.py"), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(cwd or package.parent),
        env=scrubbed_git_env(),
    )


class TestBootstrapNodeRefusesRatherThanWiping:
    """`npm ci` removes `node_modules` first. That is documented npm behaviour,
    not a risk somebody imagined, and it is why R7 says the command must refuse
    and name the directory."""

    def _with_existing_modules(self, package: Path) -> Path:
        canary = package / CANARY
        canary.parent.mkdir(parents=True, exist_ok=True)
        canary.write_text("installed by somebody else\n", encoding="utf-8")
        return canary

    def test_an_existing_node_modules_is_still_there_afterwards(self, package_copy):
        """The assertion that cannot be satisfied by a warning. A message
        saying "this will overwrite" followed by an overwrite passes any test
        that reads the message."""
        canary = self._with_existing_modules(package_copy)

        invoke(package_copy, "bootstrap-node")

        assert canary.is_file(), "bootstrap-node deleted a node_modules it did not create"
        assert canary.read_text(encoding="utf-8") == "installed by somebody else\n"

    def test_it_refuses_rather_than_reporting_success(self, package_copy):
        self._with_existing_modules(package_copy)
        result = invoke(package_copy, "bootstrap-node")
        assert result.returncode != 0

    def test_the_refusal_names_the_directory_it_will_not_touch(self, package_copy):
        """Which directory is the only thing the reader needs: in package mode
        it is inside `site-packages`, which is not where they would look."""
        self._with_existing_modules(package_copy)
        result = invoke(package_copy, "bootstrap-node")
        assert "node_modules" in result.stdout + result.stderr
        assert str(package_copy) in result.stdout + result.stderr

    def test_the_refusal_is_not_a_traceback(self, package_copy):
        self._with_existing_modules(package_copy)
        result = invoke(package_copy, "bootstrap-node")
        assert "Traceback" not in result.stderr

    def test_it_reaches_the_manifest_that_now_ships_inside_the_package(self, package_copy):
        """§0.3's move, from the command that depends on it: `npm ci` needs a
        lockfile beside the `package.json`, and before this ticket both sat in
        `gates/` where package-data could not reach them."""
        assert (package_copy / "package.json").is_file()
        assert (package_copy / "package-lock.json").is_file()

    def test_it_is_a_real_subcommand_rather_than_an_unknown_one(self, package_copy):
        """Distinguishes the refusal above from argparse rejecting a name
        nobody implemented — both exit non-zero."""
        result = invoke(package_copy, "bootstrap-node", "--help")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "node" in result.stdout.lower()


class TestRequireVersionTellsAConsumerTheyAreOnADifferentPin:
    """The flag every package-mode block carries. Its mismatch path is the only
    reason it is there."""

    MISMATCH = "9999.0.0"

    def _run(self, package: Path, repo: Repo, *args: str) -> subprocess.CompletedProcess:
        return invoke(
            package,
            "run", "--profile", "data", "--surface", "ci",
            "--repo", str(repo.root), "--scope", "staged", "--toolchain", "python3",
            *args,
        )

    @pytest.fixture
    def staged(self, repo: Repo) -> Repo:
        repo.write("config.json", '{"a": 1}\n')
        repo.stage("config.json")
        return repo

    def test_a_mismatched_pin_refuses_with_exit_two(self, package_copy, staged):
        """Not exit 1. The gates did not disagree with the change — they were
        not the gates the consumer pinned."""
        result = self._run(package_copy, staged, "--require-version", self.MISMATCH)
        assert result.returncode == 2, result.stdout + result.stderr

    def test_it_names_both_versions(self, package_copy, staged):
        """One of them alone leaves the reader unable to tell which end to
        change."""
        result = self._run(package_copy, staged, "--require-version", self.MISMATCH)
        assert self.MISMATCH in result.stderr
        assert VERSION in result.stderr

    def test_it_runs_no_gate(self, package_copy, staged):
        """A refusal that graded the change first has already done the thing it
        refused to do."""
        result = self._run(package_copy, staged, "--require-version", self.MISMATCH)
        assert "examined" not in result.stdout

    def test_the_matching_pin_runs_normally(self, package_copy, staged):
        """The control. Without it, "refuse always" passes everything above,
        and every consumer's hook refuses forever."""
        result = self._run(package_copy, staged, "--require-version", VERSION)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "examined" in result.stdout

    def test_the_pin_check_does_not_change_what_the_plan_says(self, package_copy, staged):
        """A plan that printed differently under a satisfied pin would make the
        hook's output and a hand-run `--list` disagree."""
        with_pin = self._run(package_copy, staged, "--require-version", VERSION)
        without = self._run(package_copy, staged)
        strip = str.maketrans("", "", "0123456789.")
        assert with_pin.stdout.translate(strip) == without.stdout.translate(strip)

    @pytest.mark.parametrize("asked", ["", "not-a-version", "0.1", "v0.1.0"])
    def test_a_pin_that_is_not_a_version_refuses_rather_than_comparing_loosely(
        self, package_copy, staged, asked
    ):
        """`0.1` matching `0.1.0` by prefix is how a consumer two releases
        behind reads as current. Anything that is not the version is a
        mismatch, and `v0.1.0` is the spelling a git tag hands over."""
        result = self._run(package_copy, staged, "--require-version", asked)
        assert result.returncode == 2, result.stdout + result.stderr
        assert "examined" not in result.stdout

    def test_the_refusal_ends_at_the_one_recovery_destination(self, package_copy, staged):
        from plan import RECOVERY_DESTINATION

        result = self._run(package_copy, staged, "--require-version", self.MISMATCH)
        assert result.stderr.rstrip().endswith(RECOVERY_DESTINATION)
