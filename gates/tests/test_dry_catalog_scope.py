"""What the DRY catalog counts as "existing code" to reuse.

A `pip install .` leaves setuptools' `build/lib/<package>/` beside the source it
was built from — a byte-for-byte copy. Catalogued, it makes every function in the
package a duplicate of itself, so the DRY rule refuses every edit to an installed
package and names a path nobody can reuse. Build output is pruned; real source
that happens to sit in a directory called `build` is not.
"""

from __future__ import annotations

LONG_FUNCTION = '''"""A module whose function is long enough to be keyed."""


def summarize(rows: list[int]) -> dict[str, int]:
    total = 0
    seen = 0
    biggest = 0
    for row in rows:
        total += row
        seen += 1
        if row > biggest:
            biggest = row
    return {"total": total, "seen": seen, "biggest": biggest}
'''


def run(repo):
    return repo.gate("py_organization_check.py", "--repo", str(repo.root), "--scope", "worktree")


def test_setuptools_build_output_is_not_a_reuse_target(flat_repo):
    """The copy `pip install .` leaves behind is not code the source duplicates."""
    flat_repo.write("build/lib/myapp/report.py", LONG_FUNCTION)
    flat_repo.write("myapp/report.py", LONG_FUNCTION)

    result = run(flat_repo)

    assert result.returncode == 0, result.stdout
    assert "duplicates existing code" not in result.stdout


def test_a_real_duplicate_in_real_source_is_still_flagged(flat_repo):
    """The prune must not be a hole: the same two copies, both in source, still fail."""
    flat_repo.write("myapp/original.py", LONG_FUNCTION)
    flat_repo.commit("the original")
    flat_repo.write("myapp/report.py", LONG_FUNCTION)

    result = run(flat_repo)

    assert result.returncode == 1, result.stdout
    assert "duplicates existing code" in result.stdout
    assert "original.py" in result.stdout


def test_a_build_directory_that_is_a_package_is_still_catalogued(flat_repo):
    """`build/` is pruned because it is output, not because of its name. A repo
    whose real source lives there declares it with `__init__.py` and keeps it."""
    flat_repo.write("build/__init__.py", "")
    flat_repo.write("build/report.py", LONG_FUNCTION)
    flat_repo.commit("source that lives in build/")
    flat_repo.write("myapp/report.py", LONG_FUNCTION)

    result = run(flat_repo)

    assert result.returncode == 1, result.stdout
    assert "duplicates existing code" in result.stdout
