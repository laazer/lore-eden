"""A settings store whose every write goes through an authority policy.

:mod:`lore_eden.security.authority` decides; this persists. One flat JSON object
on disk, ``name -> value``, and four operations over it — read, apply, remove,
perform — each of which asks the policy before it does anything.

Three properties are the whole point of the module.

**All or nothing.** A refused :meth:`GuardedSettings.apply` writes *nothing* —
not a partial file, not the permitted subset of the call. Every change is
decided first, and the file is touched only if all of them pass. A build that
validated and wrote each change in turn leaves a token holder a way to land the
half it was allowed, which is how a refusal becomes a rate limit.

**The bytes are deterministic.** ``json.dumps(values, sort_keys=True, indent=2,
ensure_ascii=False) + "\\n"``, UTF-8, written through a temp file and
``os.replace``. Sorted because two of this store's guarantees are stated as byte
equality, and an insertion-ordered build fails them intermittently — the worst
way to fail them. Indented because an operator reads this file.

**A value the policy no longer honours is neither honoured nor dropped.**
:meth:`read` returns one value carrying both halves: the effective mapping, with
every such value removed from it, and the ignored list that says what each one
was and what removes it. A write merges into the *stored* mapping, not the
effective one, so the stale value an operator was just told to remove is still
there when they go to remove it.

``environment`` is a mapping the host passes — the same posture
``lore_eden/environment.py`` takes. Nothing here reads the ambient
environment, so a test can hand it a mapping that disagrees with the real
process and watch the effective value follow the mapping.

:meth:`report` is per holder (``via``), which means the CLI's report at
``Surface.OPERATOR`` legitimately lists fewer lines than a tool call's at
``Surface.TOKEN``. That is correct rather than a bug: staleness is a question
about a holder, and an operator-only value is stale for a token and working for
an operator. The CLI's own help says so, because an operator comparing the two
will otherwise file it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, runtime_checkable

from lore_eden.dot_line import Dot
from lore_eden.security.authority import (
    REMINT_INSTEAD,
    UNCLASSIFIED_LABEL,
    Authority,
    AuthorityPolicy,
    Refusal,
    StaleValue,
    Surface,
    removal_is_permitted,
    render_refusal,
)


@runtime_checkable
class GuardedAction(Protocol):
    """A host-supplied side effect this layer gates.

    The library has no file-writing registration of its own to gate —
    ``mcp/servers/registry.py`` writes to a database through SQLModel — so this
    is a seam rather than a wrapper, the same posture ``capabilities.py`` takes
    for ``is_same_origin``: supplied and tested here, mounted by the host.
    """

    def register(self) -> None:
        """Do the thing. Never called when the policy refused it."""
        ...


#: An empty actions mapping, shared because the default must not be mutable.
_NO_ACTIONS: Mapping[str, GuardedAction] = MappingProxyType({})


class GuardedSettingsRefused(Exception):
    """One or more changes in a call were refused, so none of them happened.

    ``str()`` is the rendered refusals, one per line, from the single renderer —
    which is what makes the message an MCP error carries and the text the CLI
    prints the same text. That makes it contract, not a convenience.
    """

    def __init__(self, refusals: Iterable[Refusal]) -> None:
        super().__init__()
        self.refusals: tuple[Refusal, ...] = tuple(refusals)

    def __str__(self) -> str:
        return "\n".join(render_refusal(refusal) for refusal in self.refusals)


class GuardedSettingsUnreadable(Exception):
    """The store exists and is not a flat JSON object.

    Distinct from an absent store, which is simply an empty one. A file that
    cannot be decoded must not read as "nothing is stored": that would silently
    discard every setting in it on the next write.
    """

    def __init__(self, path: str, error: str) -> None:
        super().__init__(f"{path} is not a readable settings store: {error}")
        self.path = path
        self.error = error


class UnknownGuardedAction(Exception):
    """:meth:`GuardedSettings.perform` was asked for an action no host supplied."""


@dataclass(frozen=True)
class EffectiveSettings:
    """What this host honours, and what it is ignoring.

    One return value for both halves on purpose: a reader that had to ask twice
    is a reader that can honour a value and forget to report it, or report it
    and forget to drop it.
    """

    values: Mapping[str, object]
    ignored: tuple[StaleValue, ...]


class GuardedSettings:
    """The persisted settings surface, gated by an :class:`AuthorityPolicy`."""

    __slots__ = ("path", "policy", "environment", "actions")

    def __init__(
        self,
        path: Path,
        policy: AuthorityPolicy,
        environment: Mapping[str, str],
        actions: Mapping[str, GuardedAction] = _NO_ACTIONS,
    ) -> None:
        self.path = path
        self.policy = policy
        self.environment = environment
        self.actions = actions

    # ---------------------------------------------------------------- reading

    def read(self, *, via: Surface = Surface.TOKEN) -> EffectiveSettings:
        """The effective mapping for one holder, and what was ignored for it.

        ``Surface.TOKEN`` by default, which is the narrower of the two answers:
        a caller that forgot to say who it is gets told about more stale values
        than it needs, never fewer.
        """
        return self._effective(self._stored(), via=via)

    def _stored(self) -> dict[str, object]:
        """The raw stored mapping. An absent store is empty, and is not created."""
        if not self.path.exists():
            return {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise GuardedSettingsUnreadable(str(self.path), str(exc)) from exc
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise GuardedSettingsUnreadable(str(self.path), str(exc)) from exc
        if type(payload) is not dict:
            raise GuardedSettingsUnreadable(
                str(self.path),
                f"the store's top level is a {type(payload).__name__}, not a JSON object",
            )
        return payload

    def _effective(
        self, stored: Mapping[str, object], *, via: Surface
    ) -> EffectiveSettings:
        # ``self.path`` verbatim: the store the host named is the store the
        # printed command names. Resolving it here would print one spelling in
        # the report line's fourth segment and another inside the command, so
        # one line would name two files (UI7, addendum P1).
        ignored = self.policy.stale_values(stored, via=via, store=self.path)
        dropped = {entry.name for entry in ignored}
        values: dict[str, object] = {
            name: value for name, value in stored.items() if name not in dropped
        }
        for name in self.policy.names():
            rule = self.policy.rule_for(name)
            if rule is None or rule.authority is not Authority.ENVIRONMENT_ONLY:
                continue
            if rule.env_var in self.environment:
                values[name] = self.environment[rule.env_var]
        return EffectiveSettings(values=values, ignored=ignored)

    # ---------------------------------------------------------------- writing

    def apply(self, changes: Mapping[str, object], *, via: Surface) -> None:
        """Set every name in ``changes``, or none of them.

        ``current`` comes from the *effective* mapping, so a value the policy
        ignores is not a baseline to tighten from — letting a stale number serve
        as one would be honouring it by another route.
        """
        if not changes:
            return
        stored = self._stored()
        effective = self._effective(stored, via=via)
        refusals: list[Refusal] = []
        for name in sorted(changes):
            decision = (
                self.policy.decide(
                    name, via=via, proposed=changes[name], current=effective.values[name]
                )
                if name in effective.values
                else self.policy.decide(name, via=via, proposed=changes[name])
            )
            if decision.refusal is not None:
                refusals.append(decision.refusal)
        if refusals:
            raise GuardedSettingsRefused(refusals)
        self._write({**stored, **changes})

    def remove(self, names: Iterable[str], *, via: Surface) -> None:
        """Clear stored values. Permitted from every surface, by construction.

        Removal only narrows authority, so :func:`removal_is_permitted` answers
        for every name — including one no rule classifies, which is exactly the
        case a value left by an older vocabulary is. Removing a name that is not
        stored is a no-op rather than an error, and a no-op does not rewrite the
        file: an operator pasting a removal command twice should not change the
        store's mtime, and must not create one that was absent.
        """
        stored = self._stored()
        clearing = {name for name in names if removal_is_permitted(name) and name in stored}
        if not clearing:
            return
        self._write({name: value for name, value in stored.items() if name not in clearing})

    def perform(self, action_name: str, *, via: Surface) -> None:
        """Run a host-supplied action, gated by the same policy.

        On refusal the action is **not invoked** — the criterion is "no file or
        external registration the refused call would have made exists", so the
        gate has to sit in front of the call and not around its result.
        """
        decision = self.policy.decide(action_name, via=via, proposed=True)
        if decision.refusal is not None:
            raise GuardedSettingsRefused((decision.refusal,))
        action = self.actions.get(action_name)
        if action is None:
            raise UnknownGuardedAction(
                f"no guarded action named {action_name!r} was supplied by the host."
            )
        action.register()

    def _write(self, values: Mapping[str, object]) -> None:
        """Whole-file write through a temp file and ``os.replace``.

        The pattern ``capacity/file_store.py`` already uses: a write that starts
        cannot leave a truncated store, and the temp file lives in the store's
        own directory so the replace stays within one filesystem.
        """
        payload = json.dumps(dict(values), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
        temp = self.path.parent / f"{self.path.name}.{os.getpid()}.tmp"
        temp.write_text(payload, encoding="utf-8")
        os.replace(temp, self.path)

    # --------------------------------------------------------------- reporting

    def report(self, *, via: Surface) -> str:
        """Which stored values this host is ignoring, and what removes each.

        One line per ignored value, sorted by capability name, each carrying its
        own removal command. The sort is what makes two runs diffable, which at
        this volume is the only thing an ordering buys — there is no grouping,
        filtering or paging, because the largest settings value in this repo is
        twelve fields.

        **The empty state is not the failure state.** With nothing ignored this
        returns one line naming the store and saying every value is honoured,
        and with no store file one line saying that; never ``""``, because a
        reader cannot tell an empty body from a command that died.

        Per holder — see the module docstring. ``report`` never writes and never
        creates the store.
        """
        effective = self.read(via=via)
        if effective.ignored:
            return "\n".join(self._line(entry) for entry in effective.ignored)
        if self.path.exists():
            return str(Dot(self.path) / "every stored value is honoured")
        return str(
            Dot(self.path) / "no store file" / "nothing is stored and nothing is ignored"
        )

    def _line(self, entry: StaleValue) -> str:
        """One ignored value, one line, from the one renderer (UI1, UI4, UI7).

        The fifth segment is chosen from the *entry*, not from the producer that
        called: a stored value carries the command that clears it, and a grant
        inside a signed scope carries the empty string, for which no
        ``config unset`` exists. Branching on the caller instead would need two
        renderers to say the same two things.
        """
        label = entry.authority.value if entry.authority is not None else UNCLASSIFIED_LABEL
        remedy = entry.removal_command if entry.removal_command else REMINT_INSTEAD
        return str(Dot("!") / entry.name / label / self.path / f"ignored → {remedy}")
