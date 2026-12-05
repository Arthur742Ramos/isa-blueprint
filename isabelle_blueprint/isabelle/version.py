"""Isabelle release identifiers: parse `isabelle version` output and compare pins."""

from __future__ import annotations

import re

# Official releases are ``Isabelle<year>`` with an optional ``-<n>`` point release
# (``Isabelle2025-2``) and an optional ``-RC<n>`` release-candidate suffix.
_RELEASE = r"(\d{4}(?:-\d+)?(?:-RC\d+)?)"
_BARE_PIN_RE = re.compile(rf"^{_RELEASE}$")
_TAGGED_RE = re.compile(rf"Isabelle{_RELEASE}(?![\w-])")


def normalize_isabelle_version(text: str | None) -> str | None:
    """Return the canonical ``Isabelle<release>`` name found in ``text``.

    Accepts a configured pin (``"Isabelle2026"`` or the bare ``"2026"``) as well as
    ``isabelle version`` output (``"Isabelle2026"``, ``"Isabelle2024: April 2024"``).
    Returns ``None`` when ``text`` names no official release, e.g. a repository
    snapshot id, so callers can fall back to a literal comparison.
    """
    if not text:
        return None
    stripped = text.strip()
    bare = _BARE_PIN_RE.match(stripped)
    if bare:
        return f"Isabelle{bare.group(1)}"
    tagged = _TAGGED_RE.search(stripped)
    return f"Isabelle{tagged.group(1)}" if tagged else None


def isabelle_versions_match(expected: str, actual: str) -> bool:
    """Whether a configured ``[isabelle].version`` pin names the installed release.

    Releases compare exactly: ``Isabelle2025`` does not match ``Isabelle2025-2`` and
    ``Isabelle2026-RC1`` does not match ``Isabelle2026``. Pins that name no official
    release fall back to comparing the stripped strings.
    """
    want = normalize_isabelle_version(expected)
    have = normalize_isabelle_version(actual)
    if want is not None and have is not None:
        return want == have
    return expected.strip() == actual.strip()


__all__ = ["isabelle_versions_match", "normalize_isabelle_version"]
