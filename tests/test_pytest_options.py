"""Pytest commands with harmless option values still count as plain pytest; a dropped proof is explained."""

import os
import subprocess
import sys

import pytest

from receipts import dod, smart

PY = sys.executable


@pytest.mark.parametrize("cmd", [
    "python3 -m pytest -q -p no:cacheprovider",
    "pytest -q -c pytest.ini",
    "pytest -q -o addopts= -W error",
    "pytest -n 4 --rootdir . -q",
    "pytest --tb short -q",
])
def test_option_values_are_fine(cmd):
    assert smart.can_fail_fast(cmd)


@pytest.mark.parametrize("cmd", ["pytest tests/unit", "pytest -q -p no:cacheprovider tests/", "pytest -k fast"])
def test_paths_and_filters_still_excluded(cmd):
    assert not smart.can_fail_fast(cmd)


def test_bugfix_template_keeps_proof_with_option_values(tmp_path):
    (tmp_path / "pyproject.toml").write_text("")
    checks = [{"name": "tests", "run": "python3 -m pytest -q -p no:cacheprovider"}]
    reqs, _ = dod.build("Fix x", str(tmp_path), ["tests"], template_name="bugfix", checks=checks)
    assert any(e["type"] == "fails_on_baseline" for r in reqs for e in r["evidence"])


def test_init_explains_a_dropped_proof(tmp_path, monkeypatch):
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "h"))
    monkeypatch.setenv("PYTHONPATH", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    proj = tmp_path / "p"
    proj.mkdir()
    (proj / "pyproject.toml").write_text("")
    subprocess.run("git init -q", cwd=proj, shell=True, check=True)
    out = subprocess.run(f'{PY} -m receipts init -t "Fix x" -c "tests=pytest tests/unit" --no-detect --dod bugfix',
                         cwd=proj, shell=True, capture_output=True, text=True, encoding="utf-8").stdout
    assert "fails on the original code" in out and "not added" in out and "plain pytest" in out
