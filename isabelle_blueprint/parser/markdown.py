"""Parse a Markdown blueprint document into a :class:`BlueprintProject`.

Block syntax
------------

The lightest node is just an opener, a body, and a closing ``:::``::

    ::: lemma {#add-comm}
    Addition on ``nat`` is commutative.
    :::

Metadata is optional. When you do want it, three equivalent styles are
accepted; pick whichever reads best:

1. *Inline metadata* — a run of ``key: value`` lines straight after the
   opener, ended by a blank line::

       ::: theorem {#pythagoras}
       title: Pythagoras' theorem
       isabelle: Pythagoras.pythagoras_thm

       The statement is ...

2. *YAML frontmatter* — fenced by ``---`` lines (handy when the body itself
   starts with prose that looks like ``key: value``)::

       ::: theorem {#pythagoras}
       ---
       title: Pythagoras' theorem
       isabelle: Pythagoras.pythagoras_thm
       ---
       The statement is ...
       :::

3. *Legacy header* — the classic form where a ``:::`` line closes the metadata
   header before the body. Still fully supported::

       ::: theorem {#pythagoras}
       title: Pythagoras' theorem
       :::
       The statement is ...
       :::

Code fences (``` ``` `` and ``~~~``) inside the body are respected so that
``:::`` lines appearing inside example code are not treated as directives.

Body parsing is intentionally lightweight: a Markdown heading of the form
``## Proof`` (or ``### Proof``) splits the body into ``statement`` and
``informal_proof``. Otherwise the entire body is stored as ``statement``.

When ``title`` is omitted it is derived from the node id (``add-comm`` becomes
``Add comm``); when ``status`` is omitted a node with a real body is treated as
``written`` rather than ``stub``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

from isabelle_blueprint.errors import ParseError
from isabelle_blueprint.model.node import BlueprintNode, IsabelleRef, NodeKind, NodeStatus
from isabelle_blueprint.model.project import BlueprintProject
from isabelle_blueprint.model.status import (
    AgentStatus,
    BlueprintStatus,
    FormalStatus,
    coerce_status,
    resolve_status_shorthand,
)

# ---------------------------------------------------------------------------
# Regex helpers
# ---------------------------------------------------------------------------

# Opening directive:
#   ::: theorem {#thm-id}
#   ::: {.theorem #thm-id}
#   ::: lemma{#lem-id}
_DIRECTIVE_OPEN = re.compile(
    r"""^
    :::                              # fence
    \s*
    (?:
        (?P<kind1>[A-Za-z][\w-]*)    # kind directly after :::
        \s*
        (?:\{\s*\#(?P<id1>[\w.\-/:]+)\s*\})?
    |
        \{\s*
        (?:\.(?P<kind2>[A-Za-z][\w-]*)\s*)?
        (?:\#(?P<id2>[\w.\-/:]+)\s*)?
        \}
    )
    \s*$
    """,
    re.VERBOSE,
)

_DIRECTIVE_CLOSE = re.compile(r"^:::\s*$")

# A ``---`` line on its own opens/closes a YAML frontmatter header.
_FRONTMATTER_FENCE = re.compile(r"^---\s*$")

# A single ``key:`` token at the start of a line — used as the heuristic to
# decide whether the first line after an opener begins an inline-metadata run.
_META_KEY_RE = re.compile(r"^\s*[A-Za-z_][\w-]*\s*:")

_FENCE_RE = re.compile(r"^(?P<marker>```+|~~~+)")
_PROOF_HEADING_RE = re.compile(
    r"^(#{2,4})\s+(?:proof|formal proof|isabelle proof)\s*$", re.IGNORECASE
)


def _looks_like_meta(line: str) -> bool:
    """Return ``True`` if ``line`` looks like an inline-metadata ``key:`` line."""
    return bool(_META_KEY_RE.match(line))


# ---------------------------------------------------------------------------
# Internal representation while scanning
# ---------------------------------------------------------------------------


@dataclass
class _RawBlock:
    kind_hint: str | None  # kind from the opening line, if given
    id_hint: str | None
    metadata_lines: list[str]
    body_lines: list[str]
    source_file: str
    source_line: int  # 1-based line of the opening directive


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_blueprint_file(path: Path | str, *, project_name: str | None = None) -> BlueprintProject:
    """Parse a single blueprint Markdown file."""
    p = Path(path)
    # utf-8-sig strips a leading BOM if present; otherwise behaves like utf-8.
    # Without this, a BOM before the first "^:::" directive defeats the anchored
    # regex and the first node is silently dropped.
    text = p.read_text(encoding="utf-8-sig")
    name = project_name or p.stem
    return parse_blueprint_text(text, source=str(p), project_name=name)


def parse_blueprint(
    paths: Iterable[Path | str], *, project_name: str = "blueprint"
) -> BlueprintProject:
    """Parse one or more Markdown files into a single project."""
    nodes: list[BlueprintNode] = []
    sources: list[str] = []
    for path in paths:
        sub = parse_blueprint_file(path, project_name=project_name)
        nodes.extend(sub.nodes)
        sources.extend(sub.source_files)
    return BlueprintProject.from_nodes(project_name, nodes, sources)


def parse_blueprint_text(
    text: str, *, source: str = "<text>", project_name: str = "blueprint"
) -> BlueprintProject:
    """Parse a blueprint Markdown string."""
    blocks = _scan_blocks(text, source=source)
    nodes = [_block_to_node(b) for b in blocks]
    return BlueprintProject.from_nodes(project_name, nodes, sources=[source])


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------


def _scan_blocks(text: str, *, source: str) -> list[_RawBlock]:
    """Scan ``text`` for ``:::`` blocks.

    State machine:
      OUTSIDE      -- looking for an opening directive line.
      HEADER       -- first line after the opener; decides which metadata
                      style (if any) the node uses.
      META         -- collecting inline ``key: value`` metadata; ends at the
                      first blank line or a ``:::`` (legacy header close).
      FRONTMATTER  -- collecting ``---`` fenced YAML metadata; ends at ``---``.
      BODY         -- collecting body; ends at the next ``:::`` (respecting
                      code fences).
    """
    blocks: list[_RawBlock] = []
    current: _RawBlock | None = None
    state = "OUTSIDE"
    fence_marker: str | None = None  # the current code-fence marker, if any

    def feed_body(line: str) -> None:
        """Handle one body line: track code fences and the closing ``:::``."""
        nonlocal fence_marker, current, state
        assert current is not None
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group("marker")
            if fence_marker is None:
                fence_marker = marker[0]  # `` or ~
            elif line.lstrip().startswith(fence_marker):
                fence_marker = None
            current.body_lines.append(line)
            return
        if fence_marker is None and _DIRECTIVE_CLOSE.match(line):
            blocks.append(current)
            current = None
            state = "OUTSIDE"
            return
        current.body_lines.append(line)

    lines = text.splitlines()
    for idx, raw_line in enumerate(lines, start=1):
        line = raw_line.rstrip("\n")

        if state == "OUTSIDE":
            opener = _DIRECTIVE_OPEN.match(line)
            if opener:
                kind = opener.group("kind1") or opener.group("kind2")
                node_id = opener.group("id1") or opener.group("id2")
                current = _RawBlock(
                    kind_hint=kind,
                    id_hint=node_id,
                    metadata_lines=[],
                    body_lines=[],
                    source_file=source,
                    source_line=idx,
                )
                fence_marker = None
                state = "HEADER"
            # else: ignore preamble lines.
            continue

        assert current is not None

        if state == "HEADER":
            if _FRONTMATTER_FENCE.match(line):
                state = "FRONTMATTER"
                continue
            if _DIRECTIVE_OPEN.match(line):
                raise ParseError(
                    "encountered new ':::' directive before the block body",
                    source=source,
                    line=idx,
                )
            if _DIRECTIVE_CLOSE.match(line):
                # Legacy empty-metadata header close.
                state = "BODY"
                continue
            if not line.strip():
                # Blank line right after the opener: no metadata, start body.
                state = "BODY"
                continue
            if _looks_like_meta(line):
                current.metadata_lines.append(line)
                state = "META"
                continue
            # First body line is prose/fence: no metadata at all.
            state = "BODY"
            feed_body(line)
            continue

        if state == "META":
            if _DIRECTIVE_CLOSE.match(line):
                # Legacy header terminator.
                state = "BODY"
                continue
            if not line.strip():
                # Inline-metadata separator: consume the blank line, start body.
                state = "BODY"
                continue
            if _DIRECTIVE_OPEN.match(line):
                raise ParseError(
                    "encountered new ':::' directive before metadata was closed",
                    source=source,
                    line=idx,
                )
            current.metadata_lines.append(line)
            continue

        if state == "FRONTMATTER":
            if _FRONTMATTER_FENCE.match(line):
                state = "BODY"
                continue
            if _DIRECTIVE_OPEN.match(line):
                raise ParseError(
                    "encountered new ':::' directive inside '---' frontmatter",
                    source=source,
                    line=idx,
                )
            current.metadata_lines.append(line)
            continue

        if state == "BODY":
            feed_body(line)
            continue

    if state != "OUTSIDE":
        assert current is not None
        raise ParseError(
            "unterminated ':::' block (missing closing ':::')",
            source=source,
            line=current.source_line,
        )

    return blocks


# ---------------------------------------------------------------------------
# Block -> Node
# ---------------------------------------------------------------------------


def _humanize_id(node_id: str) -> str:
    """Derive a human-readable title from a node id.

    ``add-comm`` -> ``Add comm``; ``thm:pythagoras`` -> ``Pythagoras``.
    """
    tail = node_id.split(":")[-1].replace("-", " ").replace("_", " ").strip()
    if not tail:
        return node_id
    return tail[:1].upper() + tail[1:]


def _block_to_node(block: _RawBlock) -> BlueprintNode:
    metadata = _parse_metadata(
        "\n".join(block.metadata_lines), block.source_file, block.source_line
    )
    node_id = metadata.pop("id", None) or block.id_hint
    if not node_id:
        raise ParseError(
            "blueprint node is missing an id (use '::: kind {#id}' or 'id: ...')",
            source=block.source_file,
            line=block.source_line,
        )
    kind_value = metadata.pop("kind", None) or block.kind_hint or "other"
    kind = NodeKind.parse(str(kind_value))

    title_raw = metadata.pop("title", None)
    title = str(title_raw) if title_raw is not None else _humanize_id(str(node_id))
    goal_raw = metadata.pop("goal", None)
    goal = str(goal_raw).strip() if goal_raw is not None and str(goal_raw).strip() else None
    uses_raw = metadata.pop("uses", []) or []
    if isinstance(uses_raw, str):
        uses = [u.strip() for u in re.split(r"[,\s]+", uses_raw) if u.strip()]
    else:
        uses = [str(u).strip() for u in uses_raw if str(u).strip()]

    tags_raw = metadata.pop("tags", []) or []
    if isinstance(tags_raw, str):
        tags = [t.strip() for t in re.split(r"[,]+", tags_raw) if t.strip()]
    else:
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]

    isabelle_ref = _parse_isabelle_ref(metadata)
    effort = _parse_effort(metadata, block.source_file, block.source_line)
    had_status = "status" in metadata
    status = _parse_status(metadata, block.source_file, block.source_line)

    statement, informal_proof = _split_body(block.body_lines)

    # Authoring convenience: a node with a real body but no explicit status is
    # treated as "written" rather than the bare "stub" placeholder default.
    if not had_status and statement.strip():
        status.blueprint = BlueprintStatus.WRITTEN

    return BlueprintNode(
        id=str(node_id),
        kind=kind,
        title=title,
        statement=statement,
        informal_proof=informal_proof,
        goal=goal,
        uses=uses,
        isabelle=isabelle_ref,
        status=status,
        tags=tags,
        effort=effort,
        source_file=block.source_file,
        source_line=block.source_line,
        raw_metadata=metadata,
    )


def _parse_metadata(text: str, source: str, line: int) -> dict:
    if not text.strip():
        return {}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ParseError(f"invalid YAML metadata: {exc}", source=source, line=line) from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ParseError(
            f"expected YAML mapping in metadata, got {type(data).__name__}",
            source=source,
            line=line,
        )
    return data


def _parse_effort(metadata: dict, source: str | None, line: int | None) -> int | None:
    """Read an optional ``effort`` weight, validating it is a positive integer.

    ``effort`` is a story-point-style estimate used by effort-weighted progress
    reports. ``bool`` is rejected explicitly: YAML parses ``true``/``false`` as
    booleans and ``bool`` is a subclass of ``int``, so without this guard
    ``effort: true`` would silently be accepted as ``1``.
    """
    if "effort" not in metadata:
        return None
    raw = metadata.pop("effort")
    if raw is None:
        return None
    if isinstance(raw, bool):
        raise ParseError(
            f"'effort' must be a positive integer, got boolean {raw!r}",
            source=source,
            line=line,
        )
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            value = int(raw.strip())
        except ValueError:
            raise ParseError(
                f"'effort' must be a positive integer, got {raw!r}",
                source=source,
                line=line,
            ) from None
    else:
        raise ParseError(
            f"'effort' must be a positive integer, got {type(raw).__name__}",
            source=source,
            line=line,
        )
    if value < 1:
        raise ParseError(
            f"'effort' must be a positive integer (>= 1), got {value}",
            source=source,
            line=line,
        )
    return value


def _parse_isabelle_ref(metadata: dict) -> IsabelleRef:
    raw = metadata.pop("isabelle", None)
    if raw is None:
        return IsabelleRef()
    if isinstance(raw, str):
        return IsabelleRef(fact=raw.strip())
    if isinstance(raw, dict):
        return IsabelleRef(
            fact=raw.get("fact"),
            theory=raw.get("theory"),
            session=raw.get("session"),
        )
    raise ParseError(f"unsupported 'isabelle:' value of type {type(raw).__name__}")


def _parse_status(metadata: dict, source: str | None = None, line: int | None = None) -> NodeStatus:
    raw = metadata.pop("status", None)
    status = NodeStatus()
    if raw is None:
        return status
    if isinstance(raw, str):
        # Single-token shorthand: the token selects its own axis. Unknown
        # tokens are an error (as in the mapping form) rather than being
        # silently dropped, which used to leave the node at stub/missing.
        try:
            axis, member = resolve_status_shorthand(raw)
        except ValueError as exc:
            raise ParseError(str(exc), source=source, line=line) from None
        setattr(status, axis, member)
        return status
    if not isinstance(raw, dict):
        raise ParseError(
            f"unsupported 'status:' value of type {type(raw).__name__}",
            source=source,
            line=line,
        )
    try:
        if "blueprint" in raw:
            status.blueprint = coerce_status(BlueprintStatus, raw["blueprint"])
        if "formal" in raw:
            status.formal = coerce_status(FormalStatus, raw["formal"])
        if "agent" in raw:
            status.agent = coerce_status(AgentStatus, raw["agent"])
    except ValueError as exc:
        raise ParseError(str(exc), source=source, line=line) from exc
    return status


def _split_body(body_lines: list[str]) -> tuple[str, str]:
    """Return ``(statement, informal_proof)`` from the body lines.

    Splits on a markdown heading like ``## Proof`` if present, otherwise the
    entire body is treated as the statement.
    """
    proof_idx: int | None = None
    in_fence = False
    fence_marker: str | None = None
    for i, line in enumerate(body_lines):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group("marker")
            if fence_marker is None:
                fence_marker = marker[0]
                in_fence = True
            elif line.lstrip().startswith(fence_marker):
                fence_marker = None
                in_fence = False
            continue
        if in_fence:
            continue
        if _PROOF_HEADING_RE.match(line.strip()):
            proof_idx = i
            break

    if proof_idx is None:
        return _trim("\n".join(body_lines)), ""
    statement = _trim("\n".join(body_lines[:proof_idx]))
    proof_body = body_lines[proof_idx + 1 :]
    informal_proof = _trim("\n".join(proof_body))
    return statement, informal_proof


def _trim(s: str) -> str:
    return s.strip("\n").rstrip()
