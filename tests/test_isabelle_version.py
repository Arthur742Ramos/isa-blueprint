"""Isabelle release pins compare exactly across `compat` and `doctor`."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from isabelle_blueprint import doctor as doctor_module
from isabelle_blueprint.config import load_config
from isabelle_blueprint.doctor import _check_isabelle
from isabelle_blueprint.isabelle.compat import check_compatibility
from isabelle_blueprint.isabelle.version import (
    isabelle_versions_match,
    normalize_isabelle_version,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Isabelle2026", "Isabelle2026"),
        ("  Isabelle2026\n", "Isabelle2026"),
        ("2026", "Isabelle2026"),
        ("2025-2", "Isabelle2025-2"),
        ("Isabelle2025-2", "Isabelle2025-2"),
        ("Isabelle2024: April 2024", "Isabelle2024"),
        ("Isabelle2026-RC1", "Isabelle2026-RC1"),
        ("Isabelle/a1b2c3d4e5f6", None),
        ("Isabelle2026x", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_isabelle_version(text, expected) -> None:
    assert normalize_isabelle_version(text) == expected


@pytest.mark.parametrize(
    ("pin", "actual", "matches"),
    [
        ("Isabelle2026", "Isabelle2026", True),
        ("2026", "Isabelle2026", True),
        ("Isabelle2026", "Isabelle2026: October 2026", True),
        ("Isabelle2025-2", "Isabelle2026", False),
        ("Isabelle2025", "Isabelle2025-2", False),
        ("2026", "Isabelle2025-2", False),
        ("Isabelle2026", "Isabelle2026-RC1", False),
        ("Isabelle/a1b2c3d4e5f6", "Isabelle/a1b2c3d4e5f6", True),
        ("Isabelle/a1b2c3d4e5f6", "Isabelle2026", False),
    ],
)
def test_isabelle_versions_match(pin, actual, matches) -> None:
    assert isabelle_versions_match(pin, actual) is matches


def _project(tmp_path: Path, version: str) -> Path:
    (tmp_path / "ROOT").write_text('session "Demo" = "HOL" +\n', encoding="utf-8")
    (tmp_path / "isabelle-blueprint.toml").write_text(
        f'[isabelle]\nsession = "Demo"\nversion = "{version}"\n', encoding="utf-8"
    )
    return tmp_path


def _fake_isabelle(monkeypatch, module, stdout: str) -> None:
    monkeypatch.setattr(module.shutil, "which", lambda _exe: "/fake/isabelle")
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(
            ["isabelle", "version"], 0, stdout=stdout, stderr=""
        ),
    )


def test_compat_accepts_bare_year_pin(tmp_path: Path, monkeypatch) -> None:
    from isabelle_blueprint.isabelle import compat as compat_module

    _fake_isabelle(monkeypatch, compat_module, "Isabelle2026\n")
    report = check_compatibility(load_config(_project(tmp_path, "2026")))
    assert report.ok, report.issues
    assert report.actual_isabelle_version == "Isabelle2026"


def test_compat_stale_pin_names_the_installed_release(tmp_path: Path, monkeypatch) -> None:
    from isabelle_blueprint.isabelle import compat as compat_module

    _fake_isabelle(monkeypatch, compat_module, "Isabelle2026\n")
    report = check_compatibility(load_config(_project(tmp_path, "Isabelle2025-2")))
    [issue] = [i for i in report.issues if i.code == "isabelle-version-mismatch"]
    assert issue.message == (
        "Expected Isabelle Isabelle2025-2, found Isabelle2026; "
        "if this installation is intended, set [isabelle].version = 'Isabelle2026'"
    )


def test_compat_mismatch_without_release_has_no_hint(tmp_path: Path, monkeypatch) -> None:
    from isabelle_blueprint.isabelle import compat as compat_module

    _fake_isabelle(monkeypatch, compat_module, "Isabelle/a1b2c3d4e5f6\n")
    report = check_compatibility(load_config(_project(tmp_path, "Isabelle2026")))
    [issue] = [i for i in report.issues if i.code == "isabelle-version-mismatch"]
    assert issue.message == "Expected Isabelle Isabelle2026, found Isabelle/a1b2c3d4e5f6"


def test_doctor_does_not_accept_a_release_prefix(tmp_path: Path, monkeypatch) -> None:
    _fake_isabelle(monkeypatch, doctor_module, "Isabelle2025-2\n")
    check = _check_isabelle(
        load_config(_project(tmp_path, "Isabelle2025")), isabelle_executable=None
    )
    assert check.status == "warning"
    assert "Expected 'Isabelle2025'" in check.message


def test_doctor_and_compat_agree_on_bare_year_pin(tmp_path: Path, monkeypatch) -> None:
    from isabelle_blueprint.isabelle import compat as compat_module

    project = _project(tmp_path, "2026")
    _fake_isabelle(monkeypatch, doctor_module, "Isabelle2026\n")
    _fake_isabelle(monkeypatch, compat_module, "Isabelle2026\n")
    config = load_config(project)
    assert _check_isabelle(config, isabelle_executable=None).status == "ok"
    assert check_compatibility(config).ok
