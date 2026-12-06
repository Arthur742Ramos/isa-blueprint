"""Status enums used to describe blueprint nodes from three perspectives.

The roadmap (sections 4 and 12) is explicit that a single ``done``/``not done``
status is too coarse. Each node carries three independent dimensions:

* :class:`BlueprintStatus` - quality of the *informal* writeup.
* :class:`FormalStatus`    - state of the formal Isabelle artefact.
* :class:`AgentStatus`     - whether an AI/human agent can pick the node up next.

A separate :class:`FormalStatus.PROVED` value is reserved for facts that are
known to exist *and* show no detected ``sorry``/oracle taint; mere existence
maps to :class:`FormalStatus.FOUND` per the README disclaimer
"fact exists != proof trusted" (roadmap section 12).
"""

from __future__ import annotations

from enum import StrEnum
from typing import TypeVar


class BlueprintStatus(StrEnum):
    """How polished the informal blueprint text is."""

    STUB = "stub"
    WRITTEN = "written"
    REVIEWED = "reviewed"


class FormalStatus(StrEnum):
    """State of the corresponding Isabelle fact."""

    MISSING = "missing"  # No isabelle ref assigned.
    NAMED = "named"  # Ref assigned but never checked.
    NOT_FOUND = "not_found"  # Checker could not resolve the ref.
    FOUND = "found"  # Fact exists in Isabelle.
    PROVED = "proved"  # Fact exists, no detected sorry/oracle.
    TAINTED = "tainted"  # Fact exists but appears to rely on sorry/oracle.
    STALE = "stale"  # Dependencies changed since the last successful check.
    BROKEN = "broken"  # Isabelle build failed.
    FAILED_CHECK = "failed_check"  # Generic check failure (kept for forward compat).


class AgentStatus(StrEnum):
    """Whether an autonomous or human agent should attempt this node next."""

    BLOCKED = "blocked"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    ATTEMPTED = "attempted"
    SOLVED = "solved"
    NEEDS_HUMAN = "needs_human"


# Mapping from status -> color used for graph nodes and badges
# (see roadmap section 7).
# Templates look these up by the enum's string value (e.g. ``node.status.formal.value``)
# so we key the table by those same strings rather than by enum members.
STATUS_COLORS: dict[str, str] = {
    FormalStatus.MISSING.value: "#9ca3af",  # gray - only blueprint text exists
    FormalStatus.NAMED.value: "#f59e0b",  # orange - fact name assigned, unchecked
    FormalStatus.NOT_FOUND.value: "#ef4444",  # red - fact name assigned but not found
    FormalStatus.FOUND.value: "#3b82f6",  # blue - exists, dependencies may be incomplete
    FormalStatus.PROVED.value: "#10b981",  # green - exists and trusted
    FormalStatus.TAINTED.value: "#a855f7",  # purple - sorry/oracle suspected
    FormalStatus.STALE.value: "#fbbf24",  # amber - dependencies changed
    FormalStatus.BROKEN.value: "#dc2626",  # dark red - build failure
    FormalStatus.FAILED_CHECK.value: "#dc2626",
}


# Formal statuses that count as "complete" work: the fact exists and either
# has not yet been checked for taint (``found``) or is fully trusted
# (``proved``). Shared by every report that needs to ask "is this node done?"
# so the definition lives in one place instead of being redefined per module.
COMPLETE_FORMAL_STATUSES: frozenset[FormalStatus] = frozenset(
    {FormalStatus.FOUND, FormalStatus.PROVED}
)


_StatusEnumT = TypeVar("_StatusEnumT", BlueprintStatus, FormalStatus, AgentStatus)

_AXIS_NAMES: dict[type, str] = {
    BlueprintStatus: "blueprint",
    FormalStatus: "formal",
    AgentStatus: "agent",
}


def coerce_status(enum_cls: type[_StatusEnumT], value: object) -> _StatusEnumT:
    """Coerce a raw token to a status enum member.

    Tokens are normalised (stripped + lower-cased) before lookup. An
    unrecognised token raises :class:`ValueError` whose message lists the valid
    values, so the Markdown/LaTeX parsers can surface a clean
    :class:`~isabelle_blueprint.errors.ParseError` instead of leaking a bare
    enum ``ValueError`` (and its traceback) to the CLI/MCP boundary.
    """
    token = str(value).strip().lower()
    try:
        return enum_cls(token)
    except ValueError:
        axis = _AXIS_NAMES.get(enum_cls, enum_cls.__name__)
        valid = ", ".join(member.value for member in enum_cls)
        raise ValueError(f"invalid {axis} status {token!r}; expected one of: {valid}") from None


# Legacy aliases accepted by the single-token status shorthand
# (``status: planned`` in Markdown, ``\status{planned}`` in LaTeX).
_SHORTHAND_ALIASES: dict[str, BlueprintStatus] = {"planned": BlueprintStatus.WRITTEN}


def resolve_status_shorthand(value: object) -> tuple[str, StrEnum]:
    """Resolve a single-token status shorthand to ``(axis, member)``.

    The shorthand (``status: proved``) names one value on exactly one axis.
    The three axes have disjoint value sets, so every member of every axis is
    accepted, plus the legacy ``planned`` alias. Tokens are normalised like
    :func:`coerce_status`. An unrecognised token raises :class:`ValueError`
    listing every accepted token, so a typo such as ``status: proven`` is
    reported instead of being silently dropped.
    """
    token = str(value).strip().lower()
    if token in _SHORTHAND_ALIASES:
        return "blueprint", _SHORTHAND_ALIASES[token]
    for enum_cls in (BlueprintStatus, FormalStatus, AgentStatus):
        if token in enum_cls._value2member_map_:
            return _AXIS_NAMES[enum_cls], enum_cls(token)
    valid = ", ".join(
        sorted(
            {m.value for cls in (BlueprintStatus, FormalStatus, AgentStatus) for m in cls}
            | set(_SHORTHAND_ALIASES)
        )
    )
    raise ValueError(f"invalid status {token!r}; expected one of: {valid}")
