"""Filenames chosen to break `files_for_gate`, rather than to confirm it.

Suffix matching replaced lefthook globs because a glob carries gobwas `**`
semantics the runner would have had to reimplement, and `install_workspace_hooks
.py:63-67` records what reimplementing it cost last time. Suffix matching has no
depth semantics to get wrong — but it has a different family of traps, and every
one of them fails the same way: a file that should have been graded reaches no
gate, the gate prints nothing about it, and the commit passes.

The designed suite asserts two depths and two substring traps. This file is the
mutation matrix: case, dotted names, a suffix appearing in a *directory*
component, double extensions, duplicates, empties, separators, and scale.

`files_for_gate` is a pure function over an already-resolved path list, so every
test here is in-process and costs nothing. No git repository is built, because
the question is not what git reports — it is what the narrowing does with what
git reported.
"""

from __future__ import annotations

import pytest
from cli import files_for_gate
from gate_contract import synthetic_gate
from registry import gate

PY = gate("lore-eden-py-organization")
TS = gate("lore-eden-ts-organization")
CSS = gate("lore-eden-css-organization")
DATA = gate("lore-eden-data-formats")


#: Five suffixes cycled over five thousand paths, a thousand of each. Built at
#: module level because a comprehension in a class body cannot see the class's
#: own names, and because building it once is the point.
_SUFFIX_CYCLE = (".py", ".ts", ".css", ".md", ".json")
BIG_CHANGE_SET = tuple(
    f"pkg{index // 100}/module{index}{_SUFFIX_CYCLE[index % 5]}" for index in range(5000)
)


def selected(entry, *paths) -> tuple[str, ...]:
    return tuple(files_for_gate(entry, paths))


class TestASuffixInTheWrongPartOfThePath:
    """`".py" in path` and `path.split(".")[-1]` both answer these wrongly, and
    both are the shape somebody writes when the real one looks verbose."""

    def test_a_directory_named_with_a_suffix_does_not_pull_its_contents_in(self):
        """`pkg.py/config.json` is a JSON file. A gate handed it would parse a
        path it does not grade, and the data gate would never see it."""
        assert selected(PY, "pkg.py/config.json") == ()
        assert selected(DATA, "pkg.py/config.json") == ("pkg.py/config.json",)

    def test_a_suffix_inside_a_directory_name_is_not_a_file_suffix(self):
        assert selected(CSS, "vendor/theme.css/README") == ()

    def test_a_suffix_in_the_middle_of_a_name_is_not_a_suffix(self):
        for name in ("my.py.backup", "schema.json.tmpl", "theme.css.orig"):
            assert selected(PY, name) == (), name
            assert selected(DATA, name) == (), name

    def test_the_declared_suffix_must_be_the_last_one(self):
        """The other direction of the same rule: `.d.ts` really is TypeScript,
        and a declaration file is exactly where an organization rule applies."""
        assert selected(TS, "types/widget.d.ts") == ("types/widget.d.ts",)

    def test_a_longer_suffix_is_not_shadowed_by_a_shorter_one(self):
        """`.tsx` ends with neither `.ts` nor `x`-anything a naive check would
        split on, but it does *contain* `ts`."""
        assert selected(TS, "widget.tsx") == ("widget.tsx",)
        only_ts = synthetic_gate(suffixes=(".ts",), language="typescript")
        assert selected(only_ts, "widget.tsx") == ()
        assert selected(only_ts, "widget.ts") == ("widget.ts",)


class TestCase:
    """A file committed as `FOO.PY` is the same file to git on a
    case-insensitive checkout, and a different file to `str.endswith`. Whichever
    way the narrowing answers, it must answer the same way for both — a gate
    that grades `foo.py` and silently skips `FOO.PY` reports a pass over
    unexamined code, which is the one outcome this library exists to remove.
    """

    @pytest.mark.parametrize("name", ["FOO.PY", "Foo.Py", "foo.PY"])
    def test_an_uppercased_extension_still_reaches_its_gate(self, name):
        assert selected(PY, name) == (name,)

    def test_a_mixed_case_directory_does_not_change_the_answer(self):
        assert selected(DATA, "Config/Settings.JSON") == ("Config/Settings.JSON",)

    def test_case_folding_does_not_leak_across_suffixes(self):
        """Normalising case must not also normalise anything else: `.PYC` is
        still not Python."""
        assert selected(PY, "foo.PYC") == ()


class TestDegenerateNames:
    @pytest.mark.parametrize("name", ["", ".", "..", "/", "a/"])
    def test_a_path_that_names_no_file_reaches_no_gate(self, name):
        """And does not raise. These arrive from a hand-written `--base`, a
        config file, or a caller that trimmed a list badly."""
        assert selected(PY, name) == ()
        assert selected(DATA, name) == ()

    def test_a_dotfile_with_no_extension_reaches_no_gate(self):
        for name in (".gitignore", ".lore-eden-gates", "Makefile", "LICENSE"):
            assert selected(PY, name) == (), name
            assert selected(DATA, name) == (), name

    def test_a_dotfile_that_does_carry_a_declared_suffix_still_reaches_it(self):
        """`.eslintrc.json` is a config file and the data gate's whole subject."""
        assert selected(DATA, ".eslintrc.json") == (".eslintrc.json",)

    def test_a_trailing_dot_is_not_an_empty_suffix(self):
        assert selected(PY, "foo.") == ()

    def test_a_name_that_is_nothing_but_the_suffix_is_handled_consistently(self):
        """`.py` as a whole filename: `Path(".py").suffix` is empty and
        `"...".endswith(".py")` is true, so the two obvious implementations
        disagree. Either answer is defensible; disagreeing with itself between
        the classifier and the runner is not, which is what this pins."""
        from classify_changes import classify

        reaches_gate = selected(PY, ".py") == (".py",)
        classified_as_python = classify([".py"]).profile == "py"
        assert reaches_gate == classified_as_python


class TestPathsWithCharactersAShellWouldMind:
    """The runner passes these to a gate as argv, not through a shell, and the
    narrowing must not be the place they get split."""

    @pytest.mark.parametrize(
        "name",
        [
            "my dir/my file.py",
            "a'quote.py",
            'a"doublequote.py',
            "a;semicolon.py",
            "a$dollar.py",
            "a\tb.py",
            "naïve/café.py",
            "emoji/🙂.py",
        ],
    )
    def test_it_is_selected_whole_and_unaltered(self, name):
        assert selected(PY, name) == (name,)

    def test_a_newline_in_a_path_does_not_become_two_paths(self):
        """Git can report one with `core.quotePath` off. Splitting it is how a
        single file becomes two half-paths that reach no gate."""
        name = "weird\nname.py"
        assert selected(PY, name) == (name,)

    def test_an_absolute_path_is_matched_by_its_suffix_like_any_other(self):
        """`resolve_scope` returns repo-relative paths, so this is the caller
        that bypassed it — and silently grading nothing is worse than grading
        an absolute path."""
        assert selected(PY, "/tmp/elsewhere/foo.py") == ("/tmp/elsewhere/foo.py",)


class TestTheShapeOfTheResult:
    def test_an_empty_change_set_narrows_to_nothing_for_every_gate(self):
        for entry in (PY, TS, CSS, DATA):
            assert selected(entry) == (), entry.key

    def test_a_duplicated_path_is_not_handed_over_twice(self):
        """A gate given the same file twice reports every finding in it twice,
        and the second copy reads as a second problem."""
        assert selected(PY, "foo.py", "foo.py") == ("foo.py",)

    def test_duplicates_are_collapsed_without_disturbing_the_order(self):
        assert selected(PY, "b.py", "a.py", "b.py") == ("b.py", "a.py")

    def test_the_result_cannot_be_edited_by_the_gate_that_receives_it(self):
        """The same resolved list reaches thirteen gates in sequence. A gate
        handed a mutable sequence can shorten the next gate's input, and the
        next gate reports a pass over the files it never got."""
        result = files_for_gate(PY, ("foo.py",))
        assert not hasattr(result, "append")
        assert not hasattr(result, "__setitem__")

    def test_narrowing_the_same_list_twice_gives_the_same_answer(self):
        paths = ("foo.py", "a/b/foo.py", "styles.css")
        assert selected(PY, *paths) == selected(PY, *paths)

    def test_it_accepts_any_iterable_of_paths_not_only_a_list(self):
        """`resolve_scope` returns a tuple, a test passes a tuple, and a caller
        reading a file passes a generator."""
        paths = ("foo.py", "notes.md")
        assert tuple(files_for_gate(PY, iter(paths))) == ("foo.py",)


class TestScale:
    """A commit of a few thousand files is what made lefthook chunk its list in
    the first place. The narrowing now runs over the whole set in one pass, so
    it has to be linear rather than quadratic — a per-gate rescan of a 5000-path
    list thirteen times is the regression that turns one hook into a wait."""

    PATHS = BIG_CHANGE_SET

    def test_every_python_file_in_a_five_thousand_file_change_is_selected(self):
        chosen = selected(PY, *self.PATHS)
        assert len(chosen) == 1000
        assert all(name.endswith(".py") for name in chosen)

    def test_nothing_that_is_not_python_sneaks_in(self):
        chosen = set(selected(PY, *self.PATHS))
        assert chosen.isdisjoint(name for name in self.PATHS if not name.endswith(".py"))

    def test_the_four_data_suffixes_do_not_multiply_the_result(self):
        """One entry per matching file, not one per declared suffix it could
        have matched."""
        chosen = selected(DATA, *self.PATHS)
        assert len(chosen) == len(set(chosen)) == 1000
