#!/usr/bin/env python3
"""Stylesheets, under the same rules as the code beside them.

CSS was the hole. Every gate in this library grades ``.py``, ``.ts`` or
``.tsx``, and lefthook's globs match those extensions, so a commit touching only
stylesheets ran **no gate at all** — the hook stage printed "no files for
inspection" and passed. That is not a small omission: the defect that prompted
this gate was 81 declarations naming a custom property nothing defines, each one
silently dropped by the browser, accumulated over the whole life of the files
because nothing was watching.

Five rules, and each exists because the failure it names had already happened
rather than because it sounded prudent:

``undefined-token``
    ``var(--fsBody)`` where the token is ``--fs-body``. CSS has no error for
    this: an unknown custom property with no fallback makes the declaration
    invalid at computed-value time, and it is dropped. No warning, no console
    message — a control simply renders unstyled. Needs ``css_token_source``;
    without it the rule is off and says so, because a rule that cannot name the
    tokens cannot tell a typo from a token the consumer supplies.

``token-duplicate-colour``
    A colour literal equal to a token's value, in either spelling —
    ``rgba(111, 174, 143, .28)`` is ``#6fae8f`` is ``--ac2``. The same colour in
    three notations moves in one place when the theme changes and stays put in
    the other two. Same rule as ``py_string_vocab``'s enum check, one language
    over.

``file-length``
    Only on net growth, like every other size cap here. A cap that fires on any
    touch to an already-long file blocks the cleanup that would shorten it.

``important``
    ``!important`` starts a specificity war with the next author. The one
    honest use is overriding a stylesheet you do not control, so the waiver has
    to *name* that package and the gate checks the claim: the package must
    appear in a ``package.json`` dependency list and must not be one of ours.
    A waiver that cannot be checked is a comment.

    The other honest use needs no waiver: inside ``@media
    (prefers-reduced-motion: …)``, where the reader's own setting has to beat
    every author rule and every inline ``style``, and no selector can.

``orphan``
    A stylesheet nothing imports. Dead CSS reads as live CSS — it is the file
    people edit for an hour before discovering the page never loaded it.

``header-reason``
    A stylesheet under the token-source tree that does not *open* with a
    sentence saying why its styling cannot be expressed in tokens. The rule is
    not "have fewer sheets": it is that each one makes the argument in writing,
    so the next one has to make it before it lands and a reviewer can tell a
    sheet that earns its place from one that was the path of least resistance.
    Scoped to the tree the tokens live in — a consumer's own stylesheet owes no
    answer about our tokens — and off entirely when ``css_token_source`` names
    no directory to scope to.

``dialog-chrome`` (four rules)
    The chrome a dialog shell already supplies, re-declared by a consumer.
    Forty-odd hand-written modals across three repositories each re-invented
    the scrim, the elevation and the entrance, and the measurement is the
    argument: eleven overlays in one of them carry **ten distinct**
    black-alpha scrims between them, no two the same. So:

    1. ``backdrop-filter`` on any rule. The shell owns the blur, and the
       vendor-prefixed spelling counts — it is the one a consumer copies.
    2. A non-``transparent`` background on a block that also sets
       ``position: fixed|absolute`` together with ``inset: 0`` (or all four
       offsets at zero). One block, both declarations: a tooltip in one rule
       and a grid in the next cover nothing between them. The value is read as
       a declaration rather than as a colour, so ``var(--scrim-tint)`` is a
       second scrim exactly as ``rgba(0, 0, 0, .5)`` is.
    3. ``animation`` or ``animation-name`` on a selector naming a dialog —
       ``dialog|modal|overlay|sheet``, case-insensitive. Scoped by the
       selector, not the block, so a rail whose keyframes happen to be called
       ``modal-pop`` is nobody's defect. ``animation: none`` is the
       reduced-motion escape hatch and is never a finding.
    4. A stylesheet containing a dialog-panel selector that does not **open**
       with a header naming what it owns and what the shell supplies. Ten
       words, and a reference to the shell — ``<Dialog>`` or a pointer to
       another stylesheet by name. A word count alone accepts
       ``/* The colours and the spacing for the main view, as of today. */``
       in front of ``.foo-dialog-panel``, and then the convention is a count
       nobody reads. ``overlay`` is deliberately out of *this* rule's scope
       while being in rule 3's: an overlay is the scrim, a panel is the thing
       above it, and a video player's own overlay has no shell to inherit from.

    These four grade **every** ``.css`` in scope, never only the token-source
    tree. In this repository that tree is ``ts/``, which holds every stylesheet
    there is, so a tree-scoped rule would be green by construction in exactly
    the repositories the rules exist for.

    The shell's own sheet is exempt from 1-3 — it legitimately does all three —
    by a ``css-org: dialog-chrome-owner`` marker **in its header**, never by its
    filename: renaming a consumer's sheet to ``dialog.css`` buys it nothing.
    The marker clears those three prohibitions and nothing else, rule 4
    included.

``component-layout``
    ``@media (max-width: …)`` inside a component stylesheet. A published kit has
    no viewport of its own: the same primitive is drawn in a pane that is a
    third of a screen and in one that is 80px tall, so a width media query there
    is answering a question about the browser window while the thing that
    actually changed is the container. ``@container`` asks the right one. The
    reader's own preferences — ``prefers-reduced-motion``, and ``print`` — are
    not layout decisions and are not findings.

Waivers, on the offending line or the line above it::

    color: #6fae8f; /* css-org: allow-colour (matching a screenshot exactly) */
    z-index: 9 !important; /* css-org: allow-important (react-datepicker) */
    inset: 0; /* css-org: allow-dialog-chrome (a meter fill inside its own track) */

The dialog-chrome waiver clears the **block** it is written in, which is the
granularity all three of those prohibitions are stated at — and only that block:
a waived blur four lines above a hand-rolled scrim does not clear the scrim.

Usage:
    css_organization_check.py [staged files...]
    css_organization_check.py --repo PATH --scope worktree|staged|branch
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_GATE_SCRIPTS = Path(__file__).resolve().parent
if str(_GATE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_GATE_SCRIPTS))

from interpreter import require_python  # noqa: E402 - sys.path is set up just above

# Before the imports below, not inside main(): the version this gate needs is
# needed to *import* them, so a check that ran later would never run at all.
require_python()

from gate_cli import guarded  # noqa: E402 - sys.path is set up above
from house_rules import (  # noqa: E402 - deliberately after require_python()
    HouseRules,
    HouseRulesError,
    load_house_rules,
)
from precommit_git_diff import (  # noqa: E402 - same
    DEFAULT_BASE_REF,
    STAGED,
    git_repo_root,
    read_source_text,
    resolve_gate_scope,
)

#: Stylesheets are mostly one declaration per line, so this is deliberately
#: tighter than the 1500 a Python module gets and close to the 1200 for a `.tsx`.
MAX_FILE_LINES = 600

WAIVER_COLOUR = "css-org: allow-colour"
WAIVER_IMPORTANT = "css-org: allow-important"
WAIVER_ORPHAN = "css-org: allow-orphan"
WAIVER_LENGTH = "css-org: allow-length"
WAIVER_DIALOG_CHROME = "css-org: allow-dialog-chrome"

#: Declared in a sheet's header by the one sheet that OWNS the dialog chrome.
#: A marker rather than a filename so renaming a consumer's sheet buys nothing.
CHROME_OWNER_MARKER = "css-org: dialog-chrome-owner"

#: `@lore-eden/…` is ours; so is anything the repo publishes itself. A waiver
#: naming one of these is not "a library we do not control".
_OUR_SCOPES = ("@lore-eden/", "@loregarden/")

_VAR_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(,)?")
_DECL_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:")
_HEX_RE = re.compile(r"#([0-9a-fA-F]{3,8})\b")
_RGB_RE = re.compile(r"\brgba?\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*[,)]")
_IMPORTANT_RE = re.compile(r"!\s*important\b")
_WAIVER_ARG_RE = re.compile(r"css-org: allow-important\s*\(\s*([^)]+?)\s*\)")
#: An at-rule that applies the reader's own preference rather than an author's.
_READER_PREFERENCE_RE = re.compile(r"@media\b[^{]*prefers-reduced-motion", re.I)

#: The prelude of an ``@media`` at-rule: everything from the word to its ``{``.
#:
#: Matched across newlines deliberately. A long query wraps, and
#: ``@media screen and (orientation: landscape) and\n  (min-width: 720px) {``
#: is a viewport query no line-at-a-time scan can see — ``@media`` is on one
#: line and ``(min-width:`` is on the next.
_MEDIA_PRELUDE_RE = re.compile(r"@media\b([^{;]*)", re.I | re.S)

#: A media feature that asks about the viewport's size or shape.
#:
#: Both spellings, because a detector keyed on one reads the other as clean:
#: ``(min-width: 340px)`` is the legacy form and ``(width >= 340px)`` is the
#: range form of the same question. ``device-width`` and ``aspect-ratio`` are in
#: the set because a primitive asking either is asking about the window.
_VIEWPORT_FEATURE_RE = re.compile(
    r"\(\s*(?:min-|max-)?(?:device-)?(?:width|height|aspect-ratio)\s*[:<>=]"
    r"|\(\s*\d[^)]*?[<>]=?\s*(?:device-)?(?:width|height|aspect-ratio)\s*[<>]?=?",
    re.I,
)

#: The smallest number of words that distinguishes a sentence from a label.
#:
#: Ten, because ``/* paneChrome.css */`` is the cheapest way to satisfy "has a
#: comment" and costs one word. Whether the sentence is TRUE stays a reviewer's
#: judgement — this grades neither the writing nor the claim.
MIN_HEADER_WORDS = 10

#: `import './x.css'`, `@import "./x.css"`, `from "./x.css"` — any mention of the
#: file's name in a source file counts. Deliberately loose: this rule is about a
#: stylesheet nothing knows about, and a false negative beats accusing a live
#: file of being dead.
_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)

#: The suffix this gate grades.
CSS_SUFFIX = ".css"

#: Suffixes that can carry a reference to a stylesheet. Named rather than
#: inlined at the one call site: it is a vocabulary, and the orphan rule's
#: accuracy is exactly the question of what is in it.
REFERENCING_SUFFIXES = frozenset(
    {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".html"}
)


@dataclass(frozen=True)
class Finding:
    lineno: int
    message: str


def _strip_comments(text: str) -> str:
    """Comments blanked, newlines kept, so line numbers still line up."""
    return _COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def _header_comment(lines: list[str]) -> str:
    """The prose of the block comment a stylesheet *opens* with, or ``""``.

    "Opens with" is part of every rule that reads this: a sentence a reader
    meets on line 40 is one they meet after they have already decided what the
    file is. So the first thing in the file that is not whitespace has to be the
    comment, and a comment further down is not a header.
    """
    stripped = "\n".join(lines).lstrip()
    if not stripped.startswith("/*"):
        return ""
    body = stripped[2:]
    close = body.find("*/")
    return (body if close == -1 else body[:close]).replace("*", " ")


def normalised_colour(value: str) -> str | None:
    """One spelling for a colour, so two notations of it compare equal.

    ``#6faE8f``, ``#6fae8f`` and ``rgb(111, 174, 143)`` all become ``6fae8f``.
    Alpha is deliberately dropped: ``rgba(111, 174, 143, .28)`` is the token's
    colour at an opacity, which is still the token's colour hard-coded.
    """
    value = value.strip()
    m = _HEX_RE.fullmatch(value)
    if m:
        digits = m.group(1).lower()
        if len(digits) in (3, 4):
            digits = "".join(ch * 2 for ch in digits)
        return digits[:6]
    m = _RGB_RE.match(value)
    if m:
        try:
            parts = [int(p) for p in m.groups()[:3]]
        except ValueError:
            return None
        if any(p > 255 for p in parts):
            return None
        return "".join(f"{p:02x}" for p in parts)
    return None


def load_token_names_and_colours(
    repo: Path | None, rules: HouseRules
) -> tuple[frozenset[str], dict[str, str]]:
    """Custom properties the repo's token source defines, and their colours.

    Two source shapes, because a repo defines its tokens in whichever language
    owns them: a ``.css`` file with ``--name: value`` declarations, or a
    TypeScript/JavaScript module carrying ``css``/``value`` pairs (which is what
    a repo that derives its CSS variables from a typed table has). Anything
    else, and the rule is off rather than guessing.
    """
    if repo is None or not rules.css_token_source:
        return frozenset(), {}
    source = repo / rules.css_token_source
    if not source.is_file():
        raise HouseRulesError(
            f"`css_token_source` names {rules.css_token_source}, which is not a file "
            f"under {repo}; the undefined-token rule cannot run without it"
        )
    text = source.read_text(encoding="utf-8", errors="replace")
    names: set[str] = set()
    colours: dict[str, str] = {}
    if source.suffix == CSS_SUFFIX:
        for m in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;]+);", text):
            names.add(m.group(1))
            norm = normalised_colour(m.group(2))
            if norm:
                colours.setdefault(norm, m.group(1))
    else:
        for m in re.finditer(
            r"css:\s*[\"'](--[A-Za-z0-9_-]+)[\"']\s*,\s*value:\s*[\"']([^\"']*)[\"']", text
        ):
            names.add(m.group(1))
            norm = normalised_colour(m.group(2))
            if norm:
                colours.setdefault(norm, m.group(1))
    if not names:
        raise HouseRulesError(
            f"`css_token_source` {rules.css_token_source} defines no custom properties this "
            "gate could read; a token source it cannot parse is not a token source"
        )
    return frozenset(names), colours


def _waived(lines: list[str], lineno: int, marker: str) -> bool:
    """The waiver on the offending line, or on the line above it.

    Both, because a long declaration is routinely wrapped and the trailing
    comment then sits on a different physical line from the property.
    """
    for index in (lineno - 1, lineno - 2):
        if 0 <= index < len(lines) and marker in lines[index]:
            return True
    return False


def undefined_token_findings(
    lines: list[str], code: list[str], token_names: frozenset[str]
) -> list[Finding]:
    """``var(--x)`` naming a property nothing defines, with no fallback.

    A property the same file declares is fine — component-local variables are a
    normal thing to have. A ``var(--x, fallback)`` is fine too: the fallback is
    what renders, so the declaration is not dropped. It is the bare reference to
    a name nothing defines that disappears.
    """
    local = {m.group(1) for line in code for m in _DECL_RE.finditer(line)}
    findings = []
    for lineno, line in enumerate(code, start=1):
        for m in _VAR_RE.finditer(line):
            name, has_fallback = m.group(1), m.group(2)
            if has_fallback or name in token_names or name in local:
                continue
            findings.append(
                Finding(
                    lineno,
                    f"var({name}) names a custom property nothing defines, so this "
                    f"declaration is dropped at computed-value time",
                )
            )
    return findings


def duplicate_colour_findings(
    lines: list[str], code: list[str], token_colours: dict[str, str]
) -> list[Finding]:
    """A colour literal that is already a token, in any notation."""
    findings = []
    for lineno, line in enumerate(code, start=1):
        if _waived(lines, lineno, WAIVER_COLOUR):
            continue
        seen: set[str] = set()
        for m in (*_HEX_RE.finditer(line), *_RGB_RE.finditer(line)):
            norm = normalised_colour(m.group(0))
            if norm is None or norm in seen:
                continue
            token = token_colours.get(norm)
            if token is None:
                continue
            seen.add(norm)
            findings.append(
                Finding(
                    lineno,
                    f"`{m.group(0)}` is the value of `{token}`; use var({token}) so it "
                    f"follows the theme instead of being frozen here",
                )
            )
    return findings


def reader_preference_lines(code: list[str]) -> frozenset[int]:
    """Line numbers inside an ``@media (prefers-reduced-motion: …)`` block.

    Brace depth over comment-stripped code, so a nested rule counts and a block
    that closes mid-line stops counting there.
    """
    inside: set[int] = set()
    stack: list[bool] = []
    header = ""
    for lineno, line in enumerate(code, start=1):
        for ch in line:
            if ch == "{":
                stack.append(bool(stack and stack[-1]) or bool(_READER_PREFERENCE_RE.search(header)))
                header = ""
            elif ch == "}":
                if stack:
                    stack.pop()
                header = ""
            elif ch == ";":
                header = ""
            else:
                header += ch
            if stack and stack[-1]:
                inside.add(lineno)
        header += "\n"
    return frozenset(inside)


def important_findings(lines: list[str], code: list[str], third_party: frozenset[str]) -> list[Finding]:
    """``!important``, unless the waiver names a package we do not control.

    The claim is checked rather than taken: an unwaived one is a finding, and so
    is a waiver naming something that is not a dependency, or that is ours. A
    waiver nobody verifies is how ``!important`` becomes the house style.

    Inside a reduced-motion block it is no finding at all: there the reader's
    setting must win over every rule and inline style, which is what
    ``!important`` is for.
    """
    findings = []
    preference = reader_preference_lines(code)
    for lineno, line in enumerate(code, start=1):
        if not _IMPORTANT_RE.search(line) or lineno in preference:
            continue
        waiver = None
        for index in (lineno - 1, lineno - 2):
            if 0 <= index < len(lines):
                m = _WAIVER_ARG_RE.search(lines[index])
                if m:
                    waiver = m.group(1)
                    break
        if waiver is None:
            findings.append(
                Finding(
                    lineno,
                    "`!important` starts a specificity war; raise the selector's "
                    f"specificity instead, or waive it as `{WAIVER_IMPORTANT} (<package>)` "
                    "naming the third-party stylesheet being overridden",
                )
            )
            continue
        if any(waiver.startswith(scope) for scope in _OUR_SCOPES):
            findings.append(
                Finding(
                    lineno,
                    f"the `!important` waiver names `{waiver}`, which is ours — fix the "
                    "specificity there rather than overriding it from here",
                )
            )
        elif third_party and waiver not in third_party:
            findings.append(
                Finding(
                    lineno,
                    f"the `!important` waiver names `{waiver}`, which is not a dependency "
                    "of this repo; the exception is for overriding a stylesheet you do "
                    "not control",
                )
            )
    return findings


def third_party_packages(repo: Path | None) -> frozenset[str]:
    """Every dependency named by any ``package.json`` the repo tracks.

    Empty when there is none to read, which turns the waiver's package check
    off rather than failing every waiver in a repo that has no manifest.
    """
    if repo is None:
        return frozenset()
    names: set[str] = set()
    for manifest in repo.rglob("package.json"):
        if "node_modules" in manifest.parts:
            continue
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(raw, dict):  # py-org: allow-isinstance (no Pydantic here by design)
            continue
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            block = raw.get(section)
            if isinstance(block, dict):  # py-org: allow-isinstance — see above
                names.update(block)
    return frozenset(names)


def token_source_tree(repo: Path | None, rules: HouseRules) -> Path | None:
    """The tree the token file lives in, which is what the two rules below scope to.

    The *first* path component of ``css_token_source``: this repository declares
    ``ts/src/tokens/specs.ts``, so the tree is ``ts/`` — the published package
    that owns the tokens. A sheet under ``app/`` is a consumer's own and owes no
    answer about our tokens.

    ``None`` when there is no token source, and ``None`` when the token source
    names no directory at all. A bare ``tokens.ts`` at the repo root would make
    the tree the whole repository, which is not a scope — it is the absence of
    one wearing a scope's clothes, and it would grade every stylesheet in the
    checkout against a tree the gate had to guess.
    """
    if repo is None or not rules.css_token_source:
        return None
    parts = Path(rules.css_token_source).parts
    if len(parts) < 2:
        return None
    return repo / parts[0]


def _under(path: Path, tree: Path) -> bool:
    """``path`` is inside ``tree``, by path components rather than by prefix.

    Components, not ``startswith``: ``/w/repo`` is a string prefix of
    ``/w/repo-vendor/x.css``, which is where a vendored tree sits. Compared
    directly rather than through ``relative_to``, whose ``ValueError`` means
    "not inside" — an answer this rule wants, not a failure, and a handler that
    turns one into the other is indistinguishable from a rule that is off.
    """
    inside = path.resolve().parts
    root = tree.resolve().parts
    return inside[: len(root)] == root


def header_reason_finding(
    path: Path, lines: list[str], *, repo: Path | None, rules: HouseRules
) -> Finding | None:
    """A stylesheet under the token-source tree that states no reason for existing.

    "Opens with" is part of the rule: a reason a reader meets on line 40 is one
    they meet after they have already decided what the file is. So the first
    thing in the file that is not whitespace has to be a comment, and that
    comment has to carry a sentence — ``MIN_HEADER_WORDS`` words, which is the
    cheapest check that separates a sentence from a label without grading the
    writing. Whether the sentence is *true* stays a reviewer's judgement, which
    is the one thing this rule deliberately does not try to decide.
    """
    tree = token_source_tree(repo, rules)
    if tree is None or not _under(path, tree):
        return None

    words = [word for word in _header_comment(lines).split() if word]
    if len(words) >= MIN_HEADER_WORDS:
        return None
    return Finding(
        1,
        "opens with no stated reason: a stylesheet under the token-source tree has to "
        "say, in its header, why this component's styling cannot be expressed in tokens "
        f"(at least {MIN_HEADER_WORDS} words of it). A filename is not a reason",
    )


# ── The dialog chrome a shell already supplies ────────────────────────────────

#: A class selector naming a dialog, for rule 3. All four words, because the
#: forty hand-written overlays spell the same thing every one of these ways.
_DIALOG_SELECTOR_RE = re.compile(r"\.[-\w]*(?:dialog|modal|overlay|sheet)[-\w]*", re.I)

#: A class selector naming a dialog *panel*, for rule 4. ``overlay`` is absent
#: on purpose: it names the scrim rather than the panel, and a video player's
#: own overlay has no shell whose chrome it could be inheriting.
_DIALOG_PANEL_SELECTOR_RE = re.compile(r"\.[-\w]*(?:dialog|modal|sheet)[-\w]*", re.I)

#: ``backdrop-filter`` and ``-webkit-backdrop-filter`` in one pattern: Safari
#: needed the prefix until recently, so it is the spelling a consumer copies,
#: and a rule anchored on the bare property is satisfied by deleting four
#: characters.
_BACKDROP_FILTER_RE = re.compile(r"backdrop-filter\s*:\s*([^;}]+)", re.I)

_POSITION_OVER_RE = re.compile(r"position\s*:\s*(?:fixed|absolute)\b", re.I)

#: ``inset: 0``, the shorthand that means all four. Anchored at the end of the
#: declaration so ``inset: 0 auto`` — which pins two edges, not four — is not it.
_INSET_ZERO_RE = re.compile(r"inset\s*:\s*0(?:px)?\s*(?:;|$)", re.I | re.M)

#: The longhand of the same thing, which is what most hand-written overlays are
#: written in. All four are required; a sticky header pinned on three edges is
#: an app bar, not a scrim.
_SIDE_ZERO_RES = tuple(
    re.compile(rf"\b{side}\s*:\s*0(?:px|%)?\s*(?:;|$)", re.I | re.M)
    for side in ("top", "right", "bottom", "left")
)

_BACKGROUND_RE = re.compile(r"\bbackground(?:-color)?\s*:\s*([^;}]+)", re.I)
_ANIMATION_RE = re.compile(r"\banimation(?:-name)?\s*:\s*([^;}]+)", re.I)

#: A header that points at the shell: the component in angle brackets, or a
#: stylesheet by name. R8 writes the rule as "naming what it owns and what the
#: shell supplies (a pointer to another file counts)", and the pointer is the
#: half a word count cannot see.
_CHROME_POINTER_RE = re.compile(r"<\s*Dialog\s*>|\b[\w-]+\.css\b", re.I)

#: Values that turn a property off rather than on. ``animation: none`` is what
#: a reduced-motion block is made of, and a rule that flagged it would make the
#: accessibility behaviour the motion gate requires unsatisfiable.
_OFF_VALUES = frozenset({"none", "initial", "unset", "revert", "transparent"})


def _is_off(value: str) -> bool:
    """Whether this declaration's value switches the property off."""
    words = value.replace("!important", " ").strip(" ;").split()
    return bool(words) and words[0].lower() in _OFF_VALUES


@dataclass(frozen=True)
class CssBlock:
    """One ``{ … }`` and the selector in front of it.

    ``declarations`` is the block's *own* text with any nested block removed, so
    an ``@media`` wrapper does not lend its inner rule's ``position`` to a
    sibling's ``inset`` — rule 2 is stated about "a block that also sets", which
    is one block and both declarations.
    """

    selector: str
    start: int
    end: int
    declarations: str


_NESTED_BLOCK_RE = re.compile(r"\{[^{}]*\}", re.S)


def css_blocks(code: list[str]) -> list[CssBlock]:
    """Every rule in a comment-stripped stylesheet, innermost included.

    Brace matching rather than a parser: these rules read three properties and a
    selector, and a CSS grammar here would be a second one to maintain beside
    the browser's — paid for on every commit touching a stylesheet in three
    repositories.
    """
    text = "\n".join(code)
    blocks: list[CssBlock] = []
    stack: list[tuple[str, int, int]] = []
    prelude_at = 0
    for index, char in enumerate(text):
        if char == "{":
            prelude = text[prelude_at:index]
            offset = len(prelude) - len(prelude.lstrip())
            stack.append(
                (prelude.strip(), text.count("\n", 0, prelude_at + offset) + 1, index + 1)
            )
            prelude_at = index + 1
        elif char == "}":
            prelude_at = index + 1
            if not stack:
                continue
            selector, start, body_at = stack.pop()
            body = text[body_at:index]
            previous = None
            while previous != body:
                previous, body = body, _NESTED_BLOCK_RE.sub(" ", body)
            blocks.append(
                CssBlock(
                    selector=selector,
                    start=start,
                    end=text.count("\n", 0, index) + 1,
                    declarations=body,
                )
            )
    return sorted(blocks, key=lambda block: block.start)


def declares_chrome_owner(lines: list[str]) -> bool:
    """Whether this sheet declares, in its header, that it owns dialog chrome.

    In the header and nowhere else: a marker anywhere in the file would let a
    consumer exempt itself from three rules with a comment beside the
    declaration each one is about, which is the waiver, not the exemption.
    """
    return CHROME_OWNER_MARKER in _header_comment(lines)


def _block_waived(lines: list[str], block: CssBlock) -> bool:
    """The dialog-chrome waiver anywhere in the block it is written in.

    The block rather than the line, because all three prohibitions are stated
    about a block: rule 2's subject is three declarations together, and which
    of them a reader hangs the comment on is not something to be strict about.
    A later block is unaffected, which is the property that tells this apart
    from a file-scoped waiver.
    """
    for index in range(block.start - 1, min(block.end, len(lines))):
        if WAIVER_DIALOG_CHROME in lines[index]:
            return True
    return False


def _declaration_line(code: list[str], block: CssBlock, pattern: re.Pattern[str]) -> int:
    """The line inside ``block`` carrying ``pattern``, for the finding to point at."""
    for lineno in range(block.start, min(block.end, len(code)) + 1):
        if pattern.search(code[lineno - 1]):
            return lineno
    return block.start


def _covers_the_viewport(declarations: str) -> bool:
    """Positioned out of flow and pinned on all four edges."""
    if not _POSITION_OVER_RE.search(declarations):
        return False
    if _INSET_ZERO_RE.search(declarations):
        return True
    return all(side.search(declarations) for side in _SIDE_ZERO_RES)


def dialog_chrome_findings(lines: list[str], code: list[str]) -> list[Finding]:
    """Rules 1-3: the blur, the scrim and the entrance a shell already supplies."""
    if declares_chrome_owner(lines):
        return []

    findings: list[Finding] = []
    for block in css_blocks(code):
        if _block_waived(lines, block):
            continue
        declarations = block.declarations

        for match in _BACKDROP_FILTER_RE.finditer(declarations):
            if _is_off(match.group(1)):
                continue
            findings.append(
                Finding(
                    _declaration_line(code, block, _BACKDROP_FILTER_RE),
                    "declares its own `backdrop-filter`; the dialog shell supplies the blur "
                    f"as `backdrop-filter: var(--scrim-backdrop)`. Waive it as "
                    f"`{WAIVER_DIALOG_CHROME} (<why>)` if this is not an overlay",
                )
            )

        background = _BACKGROUND_RE.search(declarations)
        if (
            background is not None
            and not _is_off(background.group(1))
            and _covers_the_viewport(declarations)
        ):
            findings.append(
                Finding(
                    _declaration_line(code, block, _BACKGROUND_RE),
                    f"`{block.selector}` paints a full-viewport background (fixed or absolute "
                    "with `inset: 0`), which is a second scrim competing with the dialog "
                    "shell's one `var(--scrim-tint)`. Tint the shared value with "
                    "`color-mix()` rather than minting another",
                )
            )

        if _DIALOG_SELECTOR_RE.search(block.selector):
            animation = _ANIMATION_RE.search(declarations)
            if animation is not None and not _is_off(animation.group(1)):
                findings.append(
                    Finding(
                        _declaration_line(code, block, _ANIMATION_RE),
                        f"`{block.selector}` animates a dialog the shell already animates — "
                        "the pop-in is `var(--t-slow)` in, `var(--t-med)` out. Forty modals "
                        "each inventing an entrance is what this rule is for",
                    )
                )

    return sorted(findings, key=lambda finding: finding.lineno)


def dialog_panel_header_finding(
    path: Path, lines: list[str], code: list[str]
) -> Finding | None:
    """Rule 4: a dialog-panel stylesheet that does not say what it owns.

    Unscoped by tree and unscoped by filename, because its subjects are the
    consumer repositories' sheets rather than this one's. ``path`` is taken for
    the message only — the rule answers from the sheet's own text, which is what
    lets the shell's exemption be a marker in the file rather than a lookup.
    """
    if not any(
        _DIALOG_PANEL_SELECTOR_RE.search(block.selector) for block in css_blocks(code)
    ):
        return None

    prose = _header_comment(lines)
    words = [word for word in prose.split() if word]
    if len(words) >= MIN_HEADER_WORDS and _CHROME_POINTER_RE.search(prose):
        return None
    return Finding(
        1,
        f"{path.name} styles a dialog panel and does not open with a header naming what it "
        "owns and what the shell supplies. One line is enough, and a pointer counts: "
        "`/* Layout only - the scrim material comes from the shared <Dialog> backdrop. See "
        f"dialog.css. */` ({MIN_HEADER_WORDS} words, and a reference to the shell or its "
        "sheet)",
    )


def component_layout_findings(code: list[str]) -> list[Finding]:
    """``@media`` keyed on the viewport's size, inside a component stylesheet.

    A published kit has no viewport of its own, so a width query here is
    answering a question about the browser window while the thing that actually
    changed is the container the primitive was drawn in. ``@container`` asks the
    right one.

    One finding per at-rule rather than per feature: a reader fixing it rewrites
    the whole query. The reader's own preferences are not layout decisions —
    every ``@media`` under this repository's own ``ts/src`` is
    ``prefers-reduced-motion: reduce``, and a detector that flagged those would
    make the rule unsatisfiable without deleting the accessibility behaviour the
    motion gate requires.
    """
    text = "\n".join(code)
    findings = []
    for match in _MEDIA_PRELUDE_RE.finditer(text):
        if not _VIEWPORT_FEATURE_RE.search(match.group(1)):
            continue
        lineno = text.count("\n", 0, match.start()) + 1
        query = " ".join(match.group(0).split())
        findings.append(
            Finding(
                lineno,
                f"`{query}` keys a primitive's layout on the viewport. A pane can be a "
                "third of a screen or eighty pixels tall and the same primitive is drawn "
                "in both — write it as `@container` against the container's own size",
            )
        )
    return findings


def orphan_finding(path: Path, repo: Path | None, lines: list[str]) -> Finding | None:
    """A stylesheet no source file mentions.

    Matched on the file's name rather than a resolved import path, because
    bundlers, aliases and CSS ``@import`` all spell the reference differently
    and this rule is about a file nothing knows about at all. Loose on purpose:
    calling a live stylesheet dead is worse than missing one.
    """
    if repo is None or _waived(lines, 1, WAIVER_ORPHAN):
        return None
    needle = path.name
    for candidate in repo.rglob("*"):
        if not candidate.is_file() or candidate == path:
            continue
        if "node_modules" in candidate.parts or ".git" in candidate.parts:
            continue
        if candidate.suffix not in REFERENCING_SUFFIXES:
            continue
        try:
            if needle in candidate.read_text(encoding="utf-8", errors="replace"):
                return None
        except OSError:
            continue
    return Finding(
        1,
        f"nothing imports {needle}; a stylesheet nothing loads reads exactly like one "
        "that works",
    )


def check_file(
    path: Path,
    *,
    content: str,
    touched_lines: set[int] | None,
    net_growing: bool,
    repo: Path | None,
    token_names: frozenset[str],
    token_colours: dict[str, str],
    third_party: frozenset[str],
    rules: HouseRules | None = None,
) -> list[str]:
    """Every rule against one stylesheet, scoped to the lines this change touched.

    ``rules`` is optional and loaded on demand: the two tree-scoped rules need
    the declared ``css_token_source`` and the caller in this module already has
    it, so passing it saves a read per file without making the parameter
    something every caller has to know about.
    """
    lines = content.splitlines()
    code = _strip_comments(content).splitlines()
    if rules is None and repo is not None:
        rules = load_house_rules(repo)

    findings: list[Finding] = []
    if token_names:
        findings.extend(undefined_token_findings(lines, code, token_names))
    if token_colours:
        findings.extend(duplicate_colour_findings(lines, code, token_colours))
    findings.extend(important_findings(lines, code, third_party))
    # Every `.css` in scope, never only the token-source tree: in this
    # repository that tree holds every stylesheet there is, so a tree-scoped
    # chrome rule would be green by construction in exactly the repositories
    # these four exist for.
    findings.extend(dialog_chrome_findings(lines, code))
    tree = None if rules is None else token_source_tree(repo, rules)
    if tree is not None and _under(path, tree):
        findings.extend(component_layout_findings(code))

    scoped = [
        f for f in findings if touched_lines is None or f.lineno in touched_lines
    ]

    # Two whole-file properties. Neither belongs to a line the change touched,
    # so both are reported for any file in scope — but the length cap still
    # waits for net growth, or a commit that deletes 40 lines from a long file
    # is blocked by the length it just reduced.
    if len(lines) > MAX_FILE_LINES and net_growing and not _waived(lines, 1, WAIVER_LENGTH):
        scoped.append(
            Finding(
                len(lines),
                f"{len(lines)} lines (max {MAX_FILE_LINES}); split it by component "
                "rather than growing one sheet the whole app edits",
            )
        )
    orphan = orphan_finding(path, repo, lines)
    if orphan is not None:
        scoped.append(orphan)
    # Whole-file as well, and not diff-scoped: "opens with a reason" is a
    # property of the file, and a change that adds a rule to a header-less sheet
    # touches no line the header would have been on.
    header = None if rules is None else header_reason_finding(path, lines, repo=repo, rules=rules)
    if header is not None:
        scoped.append(header)
    # Whole-file for the same reason, and tree-unscoped for the chrome rules':
    # a change that adds a rule to a header-less dialog sheet touches no line
    # the header would have been on.
    panel_header = dialog_panel_header_finding(path, lines, code)
    if panel_header is not None:
        scoped.append(panel_header)

    return [f"{path}:{f.lineno}: {f.message}" for f in sorted(scoped, key=lambda f: f.lineno)]


def css_files_in_scope(
    repo: Path | None, candidates: Sequence[Path], discovered: bool
) -> list[Path]:
    """``.css`` this gate grades. A discovered list is not narrowed further: a
    stylesheet is a stylesheet wherever it sits, and there is no equivalent of a
    source root that would exclude one honestly."""
    return [path for path in candidates if path.suffix == CSS_SUFFIX]


@dataclass(frozen=True)
class Invocation:
    files: list[Path]
    repo: Path | None
    diff_scope: str
    base_ref: str
    label: str


def parse_argv(argv: list[str]) -> Invocation:
    files: list[Path] = []
    repo_arg: str | None = None
    diff_scope = STAGED
    base_ref = DEFAULT_BASE_REF
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--repo" and index + 1 < len(argv):
            repo_arg, index = argv[index + 1], index + 2
        elif arg == "--scope" and index + 1 < len(argv):
            diff_scope, index = argv[index + 1], index + 2
        elif arg == "--base" and index + 1 < len(argv):
            base_ref, index = argv[index + 1], index + 2
        else:
            if arg.endswith(CSS_SUFFIX):
                files.append(Path(arg))
            index += 1
    repo = Path(repo_arg).resolve() if repo_arg else git_repo_root()
    label = "pre-commit" if diff_scope == STAGED and repo_arg is None else "gate"
    return Invocation(files, repo, diff_scope, base_ref, label)


def main(argv: list[str]) -> int:
    invocation = parse_argv(argv)
    return guarded(invocation.label, lambda: _check(invocation))


def _check(invocation: Invocation) -> int:
    run = resolve_gate_scope(
        label=invocation.label,
        repo=invocation.repo,
        diff_scope=invocation.diff_scope,
        base_ref=invocation.base_ref,
        explicit_files=invocation.files,
        select=css_files_in_scope,
    )
    rules = load_house_rules(run.repo)
    token_names, token_colours = load_token_names_and_colours(run.repo, rules)
    if not token_names:
        # Said on every run, in both invocation forms. A rule that is off and
        # silent is indistinguishable from a rule that found nothing — which is
        # the defect this library exists to refuse.
        print(
            f"{invocation.label}: token rules are off — set `css_token_source` in "
            ".lore-eden-gates.json to the file defining this repo's custom properties."
        )
    if not run.files:
        return 0

    third_party = third_party_packages(run.repo)
    failures: list[str] = []
    for path in run.files:
        failures.extend(
            check_file(
                path,
                content=read_source_text(path, repo=run.repo),
                touched_lines=run.touched_lines(path),
                net_growing=run.net_growing(path),
                repo=run.repo,
                token_names=token_names,
                token_colours=token_colours,
                third_party=third_party,
                rules=rules,
            )
        )

    if not failures:
        print(f"{invocation.label}: CSS organization checks passed.")
        return 0

    print(f"{invocation.label}: CSS organization check failed:")
    for failure in failures:
        print(f" - {failure}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
