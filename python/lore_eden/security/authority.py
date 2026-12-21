"""Authority-classified capability scope — the policy, and nothing but the policy.

``capabilities.py`` answers *may this holder do the thing called X*: its scope is
a flat tuple of opaque action names, and membership is the whole check. That
cannot express the question this module exists for — *who is allowed to be the
one writing X, and in which direction*. A capability whose only legitimate
writer is the hosting process's environment is not an ordinary one, and a
numeric brake a holder may tighten is not a brake it may release.

So this is a layer *beside* the token, not inside it. A host composes:
``verify_capability(...)`` establishes the credential, then
:meth:`AuthorityPolicy.decide` authorises the change. Nothing here is carried in
a signed payload — a class baked into a minted token is one that cannot be
tightened later, which is the situation :func:`stale_values` and
:func:`ignored_grants` exist to handle.

Value-in, value-out. Nothing in this module reads the ambient environment, runs
a subprocess or touches the filesystem; the one raising path is construction.
Every hostile ``name``, ``proposed`` or ``current`` becomes a refused
:class:`Decision`, because a policy that raises at a surface is a surface that
has to decide what raising means.

**The catalogue is host-declared.** This library ships no classification of its
own settings: deciding that a host's concurrency cap is operator-only is the
host's call, not a library's. A host that declares nothing has classified
nothing, so every name is ``UNCLASSIFIED`` and refused on every surface — an
empty policy permits no writes rather than all of them.

**``Surface.OPERATOR`` is set by the entry point, not carried in a credential.**
The CLI runs at ``OPERATOR`` because it is the CLI; a tool call runs at ``TOKEN``
because it is a tool call. A host that runs the CLI as a service has given that
service operator authority by running it. There is no operator authentication
here.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from lore_eden.dot_line import Dot


class Surface(str, Enum):
    """Who is attempting the write.

    ``ENVIRONMENT`` is never the surface of a *call*: it is the class of writer
    that writes through the hosting process's environment mapping, and it
    appears as the ``via`` a host passes when it is computing an
    environment-sourced value.
    """

    ENVIRONMENT = "environment"
    OPERATOR = "operator"
    TOKEN = "token"


class Authority(str, Enum):
    """How a capability is classified, in the order the criteria name them.

    ``ENVIRONMENT_ONLY`` is refused on every in-process surface, the local CLI
    included. ``OPERATOR_ONLY`` is refused to a token and permitted to an
    operator. ``PARAMETER`` is accepted from both — the class that stops this
    layer being read as "the tool surface is read-only". The posture is per
    capability, not per surface.
    """

    ENVIRONMENT_ONLY = "environment_only"
    OPERATOR_ONLY = "operator_only"
    PARAMETER = "parameter"


class Restriction(str, Enum):
    """Which way a numeric capability tightens, **declared** and never inferred.

    A timeout, a concurrency cap and a memory footprint tighten downward; a rate
    brake — a minimum pace in milliseconds, a backoff floor — tightens upward.
    The same word "limit" goes both ways, which is why this is a field on a rule
    and not a guess from a name.

    Deliberately not ``lore_eden.capacity.records.LimitKind``: that answers *what
    kind of thing is capped* and encodes no direction at all, so reading one out
    of it would be reading a property it does not carry.
    """

    LOWER_IS_TIGHTER = "lower_is_tighter"
    HIGHER_IS_TIGHTER = "higher_is_tighter"


class RefusalReason(str, Enum):
    """Why a decision refused — a vocabulary, so a test asserts on it.

    The alternative is a substring of a rendered sentence, which makes every
    reworded message a test failure and every reason a surface forgot to handle
    invisible.
    """

    UNCLASSIFIED = "unclassified"
    ENVIRONMENT_ONLY = "environment_only"
    OPERATOR_ONLY = "operator_only"
    LOOSENS = "loosens"
    NO_CURRENT_VALUE = "no_current_value"
    NOT_A_NUMBER = "not_a_number"


class _Absent:
    """The "no current value at all" sentinel.

    A private class rather than ``None``, because ``None`` is a value a
    hand-edited JSON store really does hold for a number somebody deleted, and
    the two cases refuse for different reasons: nothing stored names the
    operator who must set the first value, while a stored ``null`` names the
    shape of the value.
    """

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return "<absent>"


_ABSENT = _Absent()

#: The module prefix of the removal command a report line hands an operator.
#: The store goes between this and the ``config`` group, because ``--store`` is
#: declared on the top-level parser and that is the only ordering argparse
#: accepts — a line that does not parse is a line that exits 2 in the hands of
#: the person following it (UI7).
_REMOVAL = "python -m lore_eden.security"

#: The fifth segment of a report line for a grant inside a signed token's
#: scope. No ``config unset`` reaches one: unsetting a settings key of the same
#: name clears a different thing, or nothing. So the line says what does work
#: rather than printing a command that cannot (UI7, addendum P2).
REMINT_INSTEAD = "the token must be re-minted without this action"

#: The third segment of a report line for a name no rule classifies. Never
#: ``None`` and never empty: a blank segment is dropped by ``Dot``, and a line
#: with a column missing reads as a formatting bug rather than as a fact.
UNCLASSIFIED_LABEL = "unclassified"


def _is_number(value: object) -> bool:
    """A real number, by ``type`` rather than by ``isinstance``.

    ``bool`` is excluded by construction: ``type(True) is bool``, so no special
    case is needed and ``True`` cannot pass a direction gate on the strength of
    ``True < 30``. ``isinstance`` is also what the ``py_defensive_normalization``
    gate rejects for these types.
    """
    return type(value) is int or type(value) is float


@dataclass(frozen=True)
class CapabilityRule:
    """One capability a host has classified.

    ``restriction`` is set only for a numeric capability a token may tighten;
    ``env_var`` only for an ``ENVIRONMENT_ONLY`` one, where it is the single
    channel a refusal can name. ``remedy`` is free host text appended verbatim
    to a refusal when it is non-blank.
    """

    name: str
    _: dataclasses.KW_ONLY
    authority: Authority
    restriction: Restriction | None = None
    env_var: str = ""
    remedy: str = ""

    def __post_init__(self) -> None:
        if type(self.name) is not str or not self.name.strip():
            raise ValueError(f"a rule's name must be a non-empty string; got {self.name!r}.")
        environment_only = self.authority is Authority.ENVIRONMENT_ONLY
        if environment_only and not self.env_var.strip():
            raise ValueError(
                f"{self.name}: an environment-only rule needs an env_var; without one its "
                "refusal names no legitimate channel at all."
            )
        if self.env_var and not environment_only:
            raise ValueError(
                f"{self.name}: env_var belongs to an environment-only rule; on a "
                f"{self.authority.value} rule it reads as gated and is not."
            )
        if self.restriction is not None and self.authority is not Authority.PARAMETER:
            raise ValueError(
                f"{self.name}: a restriction is only reachable for a parameter; on a "
                f"{self.authority.value} rule the direction gate never runs."
            )


@dataclass(frozen=True)
class Refusal:
    """Why one write was refused — a **value**, not a frozen message.

    The surfaces render it (:func:`render_refusal`); it carries no rendered
    sentence of its own. A refusal that stored its sentence at construction
    would make two surfaces trivially agree while losing the thing that makes
    them agree for a reason.
    """

    capability: str
    surface: Surface
    authority: Authority | None
    reason: RefusalReason
    restriction: Restriction | None
    current: object
    proposed: object
    env_var: str
    remedy: str


@dataclass(frozen=True)
class Decision:
    """The answer to one write. ``refusal`` is ``None`` exactly when permitted."""

    permitted: bool
    refusal: Refusal | None = None


@dataclass(frozen=True)
class StaleValue:
    """A stored value or a granted action this policy no longer honours.

    Reported rather than silently dropped, and reported *with* the command that
    removes it — an operator told a value is being ignored and not told what
    clears it has been handed a fact, not a fix.
    """

    name: str
    authority: Authority | None
    removal_command: str


def _loosens_clause(refusal: Refusal) -> tuple[str, ...]:
    """The current number, the proposed number, and which way is tighter."""
    sense = refusal.restriction.value.split("_")[0] if refusal.restriction is not None else ""
    return (
        f"current={refusal.current}",
        f"proposed={refusal.proposed}",
        f"{sense} is tighter",
    )


#: One clause per reason, naming the one channel that may write the capability.
#: A reason added without an entry here renders without its channel, which is
#: why every member is exercised by a test.
_CHANNEL_CLAUSES: dict[RefusalReason, Callable[[Refusal], tuple[str, ...]]] = {
    RefusalReason.UNCLASSIFIED: lambda refusal: (
        "this host's catalogue does not classify it; no surface may set it",
    ),
    RefusalReason.ENVIRONMENT_ONLY: lambda refusal: (
        f"only {refusal.env_var} in the hosting process's environment may set it",
    ),
    RefusalReason.OPERATOR_ONLY: lambda refusal: (
        "only an operator running python -m lore_eden.security config may set it",
    ),
    RefusalReason.LOOSENS: _loosens_clause,
    RefusalReason.NO_CURRENT_VALUE: lambda refusal: (
        "no current value to tighten from; an operator must set the first value",
    ),
    RefusalReason.NOT_A_NUMBER: lambda refusal: (
        f"a direction-gated capability takes a number; got {refusal.proposed!r}",
    ),
}


def render_refusal(refusal: Refusal) -> str:
    """The one rendering of a refusal, for every surface there is.

    Both the CLI's stderr and the MCP error's message come from here. Two
    renderings of the same value drift — a different word, a dropped segment,
    an operator reading one surface and acting on the other — and a single
    function is the mechanism that makes that impossible rather than discouraged.

    Composed with :class:`~lore_eden.dot_line.Dot`, which drops empty segments:
    that is also exactly the behaviour an optional ``remedy`` wants, so there is
    no conditional at the call site.
    """
    clause = _CHANNEL_CLAUSES.get(refusal.reason)
    line = Dot("refused") / refusal.capability / f"from {refusal.surface.value}"
    line = line / (refusal.authority.value if refusal.authority is not None else "")
    for segment in clause(refusal) if clause is not None else ():
        line = line / segment
    return str(line / refusal.remedy)


def removal_is_permitted(name: str) -> bool:
    """Always ``True``, for every name, including one no rule classifies.

    Removing a stored value only ever narrows authority, so there is no surface
    from which it needs to be refused — and refusing it is how a value the
    policy has stopped honouring becomes a value nobody can clear. A named
    function rather than a branch inside a surface, so each surface can be
    tested for the asymmetry on its own.
    """
    return True


def removal_command(name: str, *, store: Path) -> str:
    """The exact command that clears one stored value, composed to run as printed.

    The store is required rather than defaulted, and arrives at the call: this
    module is pure policy and knows no path. A defaulted store is a line that
    runs and clears a file the host never opened, which is worse than a line
    that does not run at all.

    The path is the host's own spelling — bare ``str(store)``, with no quoting,
    no ``~`` collapsing and no normalization. Rewriting it would print one
    store in the line's own fourth segment and another inside the command
    (UI7, addendum P1).
    """
    return f"{_REMOVAL} --store {store} config unset {name}"


#: The reasons that make a *stored* value stale. A direction refusal is not
#: staleness: a stored number a token could not now lower is still a
#: legitimately stored number, and treating it as stale would drop a working
#: setting out of the effective mapping.
_AUTHORITY_REASONS: frozenset[RefusalReason] = frozenset(
    {
        RefusalReason.UNCLASSIFIED,
        RefusalReason.ENVIRONMENT_ONLY,
        RefusalReason.OPERATOR_ONLY,
    }
)


class AuthorityPolicy:
    """A host's catalogue of classified capabilities, and the decisions over it.

    Indexed by name at construction. A duplicate name is refused rather than
    last-wins: a silently replaced rule means the capability a host classified
    is governed by a line it did not write.
    """

    __slots__ = ("_rules",)

    def __init__(self, rules: Iterable[CapabilityRule]) -> None:
        indexed: dict[str, CapabilityRule] = {}
        for rule in rules:
            if rule.name in indexed:
                raise ValueError(
                    f"{rule.name} is classified twice; a duplicate rule is refused rather "
                    "than silently replacing the one before it."
                )
            indexed[rule.name] = rule
        self._rules = indexed

    def rule_for(self, name: object) -> CapabilityRule | None:
        """The rule classifying ``name``, or ``None`` — "not classified", not an error."""
        if type(name) is not str:
            return None
        return self._rules.get(name)

    def names(self) -> tuple[str, ...]:
        """Every classified name, sorted."""
        return tuple(sorted(self._rules))

    def decide(
        self,
        name: object,
        *,
        via: Surface,
        proposed: object,
        current: object = _ABSENT,
    ) -> Decision:
        """Whether ``via`` may set ``name`` to ``proposed``.

        **The order of checks is fixed and part of the contract**, because which
        reason a refusal carries depends on it — the same discipline
        ``verify_capability`` states for its own order:

        1. a name no rule classifies is refused on *every* surface;
        2. an ``ENVIRONMENT_ONLY`` capability is refused unless the writer is
           the environment — the CLI included;
        3. an ``OPERATOR_ONLY`` capability is refused to a token;
        4. a ``PARAMETER`` carrying a ``restriction``, written from a token, is
           decided on the direction of the change;
        5. otherwise permitted.
        """
        rule = self.rule_for(name)
        if rule is None:
            return self._refused(
                None,
                name=name,
                via=via,
                reason=RefusalReason.UNCLASSIFIED,
                proposed=proposed,
                current=current,
            )
        if rule.authority is Authority.ENVIRONMENT_ONLY and via is not Surface.ENVIRONMENT:
            return self._refused(
                rule,
                name=rule.name,
                via=via,
                reason=RefusalReason.ENVIRONMENT_ONLY,
                proposed=proposed,
                current=current,
            )
        if rule.authority is Authority.OPERATOR_ONLY and via is Surface.TOKEN:
            return self._refused(
                rule,
                name=rule.name,
                via=via,
                reason=RefusalReason.OPERATOR_ONLY,
                proposed=proposed,
                current=current,
            )
        if rule.restriction is None or via is not Surface.TOKEN:
            return Decision(permitted=True)
        return self._directed(rule, via=via, proposed=proposed, current=current)

    def _directed(
        self, rule: CapabilityRule, *, via: Surface, proposed: object, current: object
    ) -> Decision:
        """The direction gate, in the order its own table is written.

        Absent before non-numeric, and non-numeric before the equality
        shortcut. The first order makes the refusal name the remedy that
        resolves it; the second stops a token writing ``"30"`` over a stored
        ``"30"`` forever on the strength of the two being equal.
        """
        reason: RefusalReason | None = None
        if current is _ABSENT:
            reason = RefusalReason.NO_CURRENT_VALUE
        elif not _is_number(proposed) or not _is_number(current):
            reason = RefusalReason.NOT_A_NUMBER
        elif proposed != current:
            tighter = (
                proposed < current
                if rule.restriction is Restriction.LOWER_IS_TIGHTER
                else proposed > current
            )
            reason = None if tighter else RefusalReason.LOOSENS
        if reason is None:
            return Decision(permitted=True)
        return self._refused(
            rule, name=rule.name, via=via, reason=reason, proposed=proposed, current=current
        )

    def _refused(
        self,
        rule: CapabilityRule | None,
        *,
        name: object,
        via: Surface,
        reason: RefusalReason,
        proposed: object,
        current: object,
    ) -> Decision:
        """One refused :class:`Decision`, with the sentinel kept out of the value."""
        return Decision(
            permitted=False,
            refusal=Refusal(
                capability=name if type(name) is str else repr(name),
                surface=via,
                authority=rule.authority if rule is not None else None,
                reason=reason,
                restriction=rule.restriction if rule is not None else None,
                current=None if current is _ABSENT else current,
                proposed=proposed,
                env_var=rule.env_var if rule is not None else "",
                remedy=rule.remedy if rule is not None else "",
            ),
        )

    def stale_values(
        self, stored: Mapping[str, object], *, via: Surface, store: Path
    ) -> tuple[StaleValue, ...]:
        """Stored values this policy no longer permits **this holder** to have set.

        Staleness is asked of :meth:`decide` — the same question a write asks —
        rather than of a second, parallel rule set that could answer differently.
        A stored value is stale when writing it back where it already is would
        be refused for an *authority* reason; a direction refusal is not
        staleness.

        Per holder, deliberately: the same store yields fewer lines at
        ``OPERATOR`` than at ``TOKEN``, which is what "no longer permits for
        that holder" means and why the two surfaces legitimately disagree.

        ``store`` is threaded into the one :func:`removal_command`, so the MCP
        result's ``content`` and the CLI's stderr print the same command for
        the same stored value and each host's line names its own file.
        """
        entries: list[StaleValue] = []
        for name in sorted(stored):
            value = stored[name]
            decision = self.decide(name, via=via, proposed=value, current=value)
            refusal = decision.refusal
            if refusal is None or refusal.reason not in _AUTHORITY_REASONS:
                continue
            entries.append(
                StaleValue(
                    name=name,
                    authority=refusal.authority,
                    removal_command=removal_command(name, store=store),
                )
            )
        return tuple(entries)

    def ignored_grants(
        self, scope: Iterable[str], *, via: Surface
    ) -> tuple[StaleValue, ...]:
        """Actions in a verified token's scope this policy has since withdrawn.

        The token-side half of the same question. A grant minted under an older
        vocabulary — an action the policy now classifies as environment-only,
        or as operator-only for this holder — is neither honoured nor silently
        dropped. Without this, a config file satisfies the criterion and a
        token's own scope still carries a grant the policy withdrew.

        Classification, not "would a write of it be refused": a token's scope is
        full of ordinary action names no settings catalogue classifies, and
        reporting every one of them as withdrawn would bury the one that is.
        The ``Iterable`` is read exactly once, because a host composing a
        generator is within the signature.

        No store, and no command: a grant lives inside a signed scope, where no
        ``config unset`` reaches it. Each entry carries ``removal_command=""``
        and the renderer says :data:`REMINT_INSTEAD` instead. The absent
        argument is the same statement as the empty string — a producer with a
        store in hand would compose a line that lies (UI7, addendum P2).
        """
        entries: list[StaleValue] = []
        for name in sorted(set(scope)):
            rule = self.rule_for(name)
            if rule is None:
                continue
            withdrawn = rule.authority is Authority.ENVIRONMENT_ONLY or (
                rule.authority is Authority.OPERATOR_ONLY and via is Surface.TOKEN
            )
            if not withdrawn:
                continue
            entries.append(
                StaleValue(
                    name=name,
                    authority=rule.authority,
                    removal_command="",
                )
            )
        return tuple(entries)
