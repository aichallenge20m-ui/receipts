"""v0.14: `receipts demo`, unittest proof support, vacuous unittest assertions (DU-01..DU-05)."""

import os
import subprocess
import sys

import pytest

from receipts import runners
from receipts import testengine as te

PY = sys.executable


def kinds(src):
    return [k for k, _, _ in te.scan("tests/test_a.py", src)["issues"]]


# DU-01: the demo ends FAILED, FAILED, VERIFIED, exits 0 and leaves nothing behind
def test_du01_demo(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    home = tmp_path / "realhome"
    env = {**os.environ, "TMPDIR": str(tmp_path), "RECEIPTS_HOME": str(home),
           "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    r = subprocess.run([PY, "-m", "receipts", "demo"], cwd=tmp_path, env=env, capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert out.count("Outcome: ❌ FAILED") == 2 and out.count("Outcome: ✅ VERIFIED") == 1
    assert "only asserts something that is always true" in out
    assert "already pass on the original code" in out
    assert "edited or deleted: tests/test_shop.py" in out
    assert not home.exists()  # the demo never touches the user's receipts home
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("receipts-demo-")]


def test_du01_demo_keep(tmp_path):
    env = {**os.environ, "TMPDIR": str(tmp_path),
           "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    r = subprocess.run([PY, "-m", "receipts", "demo", "--keep"], cwd=tmp_path, env=env, capture_output=True,
                       text=True, encoding="utf-8")
    assert r.returncode == 0 and "Demo project kept at:" in r.stdout
    assert [p for p in tmp_path.iterdir() if p.name.startswith("receipts-demo-")]


# DU-02: vacuous unittest assertions
@pytest.mark.parametrize("line", ["self.assertTrue(True)", "self.assertTrue(1)", "self.assertFalse(False)",
                                  "self.assertFalse(0)", "self.assertEqual(1, 1)", "self.assertEqual('a', 'a')",
                                  "self.assertIs(None, None)", "self.assertIsNone(None)", "self.assertIsNotNone(3)",
                                  "x = 1\n        self.assertEqual(x, x)", "self.assertAlmostEqual(2.0, 2.0)",
                                  "self.assert_(True)"])
def test_du02_vacuous_unittest(line):
    src = f"import unittest\nclass TestA(unittest.TestCase):\n    def test_x(self):\n        {line}\n"
    assert "vacuous" in kinds(src)


@pytest.mark.parametrize("line", ["self.assertTrue(ok())", "self.assertEqual(add(2, 3), 5)",
                                  "self.assertEqual(f(), f())", "self.assertFalse(True)", "self.assertTrue(False)",
                                  "self.assertIsNone(3)", "self.assertIsNotNone(None)", "self.assertEqual(1, 2)",
                                  "self.assertTrue(True, msg='x')"])
def test_du02_real_or_failing_assertions_are_not_vacuous(line):
    src = f"import unittest\nclass TestA(unittest.TestCase):\n    def test_x(self):\n        {line}\n"
    assert "vacuous" not in kinds(src)


def test_du02_one_real_assertion_is_enough():
    src = ("import unittest\nclass TestA(unittest.TestCase):\n    def test_x(self):\n"
           "        self.assertTrue(True)\n        self.assertEqual(add(1, 1), 2)\n")
    assert "vacuous" not in kinds(src)


# DU-03: which unittest commands get the proof
@pytest.mark.parametrize("cmd", ["python3 -m unittest", "python -m unittest -q", "python3 -m unittest discover",
                                 "python3 -m unittest discover -s tests -t . -q", "python3 -m unittest discover -p 'test*.py' -b",
                                 f"{PY} -m unittest discover -s tests"])
def test_du03_plain_unittest_matches(cmd):
    assert runners.for_command(cmd, ".") is runners.Unittest


@pytest.mark.parametrize("cmd", ["python3 -m unittest tests.test_a", "python3 -m unittest -k fast",
                                 "python3 -m unittest -kfast", "python3 -m unittest discover -t src",
                                 "python3 -m unittest discover -s", "node -m unittest", "python3 -m unittest; rm x"])
def test_du03_filtered_or_odd_unittest_refused(cmd):
    assert runners.for_command(cmd, ".") is None


def test_du03_baseline_command_and_no_fail_fast():
    assert runners.Unittest.baseline_command("python3 -m unittest discover -s tests -t . -q -b",
                                             ["tests/test_reg.py", "tests/sub/test_b.py"], ".") == \
        "python3 -m unittest -q -b tests.test_reg tests.sub.test_b"
    assert runners.Unittest.affected(".", ["a.py"], ["a.py"])[0] is None
    assert runners.Unittest.is_test("tests/test_reg.py") and runners.Unittest.is_test("pkg/reg_test.py")
    assert not runners.Unittest.is_test("tests/helpers.py")


# DU-04: reading a unittest run on the original code
@pytest.mark.parametrize("code,out,state", [
    (1, "F\n===\nFAIL: test_reg\n---\nRan 1 test\n\nFAILED (failures=1)", "ok"),
    (1, "E\nERROR: test_reg\nAssertionError\nRan 1 test\n\nFAILED (errors=1)", "ok"),
    (0, "Ran 1 test\n\nOK", "fail"),
    (1, "ImportError: Failed to import test module: tests.test_reg\nFAILED (errors=1)", "missing"),
    (1, "ImportError: cannot import name 'sum' from 'shop'\nFAILED (errors=1)", "missing"),
    (5, "Ran 0 tests\n\nNO TESTS RAN", "missing"),
    (0, "Ran 0 tests\n\nOK", "missing"),
    (2, "usage: python -m unittest", "missing"),
])
def test_du04_classify(code, out, state):
    assert runners.Unittest.classify(code, out, ["tests/test_reg.py"])[0] == state


# DU-05: Git's Windows line-ending setting (core.autocrlf) doesn't break original-code checks
def test_du05_autocrlf_originals_are_recovered(tmp_path, monkeypatch):
    from receipts import verify as vmod
    proj = tmp_path / "crlf"
    (proj / "tests").mkdir(parents=True)
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    (proj / "pyproject.toml").write_text("[project]\nname='x'\n")
    (proj / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (proj / "tests" / "test_calc.py").write_text("from calc import add\n\ndef test_zero():\n    assert add(1, 0) == 1\n")
    sh = lambda c: subprocess.run(c, cwd=proj, shell=True, capture_output=True, text=True, encoding="utf-8")
    sh("git init -q && git config core.autocrlf true && git add -A && "
       "git -c user.email=a@b -c user.name=a commit -qm init && rm calc.py && git checkout -q -- calc.py")
    assert (proj / "calc.py").read_bytes().endswith(b"\r\n")  # on disk as a Windows checkout would be
    r = sh(f'{PY} -m receipts init -t "Fix add" -c "tests={PY} -m pytest -q" --no-detect --dod bugfix')
    assert r.returncode == 0, r.stderr
    (proj / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (proj / "tests" / "test_reg.py").write_text("from calc import add\n\ndef test_reg():\n    assert add(2, 3) == 5\n")
    rec = vmod.verify(str(proj), sign=False)
    assert rec["outcome"] == "VERIFIED", [q for q in rec["requirements"] if q["status"] != "met"]


def test_du05_checkpoint_restore_from_git_with_autocrlf(tmp_path, monkeypatch):
    from receipts import checkpoint as cpm
    proj = tmp_path / "crlf2"
    proj.mkdir()
    monkeypatch.setenv("RECEIPTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RECEIPTS_SIGNING", "hmac")
    (proj / "calc.py").write_text("X = 1\n")
    sh = lambda c: subprocess.run(c, cwd=proj, shell=True, capture_output=True, text=True, encoding="utf-8")
    sh("git init -q && git config core.autocrlf true && git add -A && "
       "git -c user.email=a@b -c user.name=a commit -qm init && rm calc.py && git checkout -q -- calc.py")
    assert sh(f'{PY} -m receipts init -t "Tidy" -c "t={PY} -c pass" --no-detect').returncode == 0
    cp = cpm.create(str(proj))  # nothing changed: the original is only in git
    (proj / "calc.py").write_text("X = 2\n")
    cpm.restore(str(proj), cpm.get(str(proj), cp["id"]))
    assert (proj / "calc.py").read_bytes() == b"X = 1\r\n"


def test_du01_demo_exit_code_reflects_outcomes(monkeypatch, capsys):
    from receipts import demo
    monkeypatch.setattr(demo, "_attempt", lambda *a, **k: {"outcome": "VERIFIED", "requirements": []})
    assert demo.run() == 1  # a demo where the fake "done" got through must not report success


# DU-06: commands Receipts builds are quoted for the shell that runs them
def test_du06_quote_for_cmd_and_sh():
    from receipts.runners import quote
    assert quote("tests/test_a.py", windows=True) == "tests/test_a.py"
    assert quote("^(TestA|TestB)$", windows=True) == '"^(TestA|TestB)$"'
    assert quote(r"C:\Program Files\py.exe", windows=True) == '"C:\\Program Files\\py.exe"'
    assert quote("", windows=True) == '""'
    assert quote("^(TestA|TestB)$", windows=False) == "'^(TestA|TestB)$'"
    assert quote("plain", windows=False) == "plain"


# DU-07: piped output in a legacy code page (Windows CI, agent hooks) doesn't crash on ✅/❌
def test_du07_legacy_code_page_output(tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "TMPDIR": str(tmp_path),
           "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    r = subprocess.run([PY, "-m", "receipts", "demo"], cwd=tmp_path, env=env, capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-800:]
    assert "✅ VERIFIED".encode("utf-8") in r.stdout


def test_du01_demo_removes_read_only_files(tmp_path):
    import stat
    from receipts import demo
    d = tmp_path / "x" / ".git" / "objects"
    d.mkdir(parents=True)
    f = d / "blob"
    f.write_text("x")
    os.chmod(f, stat.S_IREAD)  # as git leaves its objects on Windows
    demo._remove_tree(str(tmp_path / "x"))
    assert not (tmp_path / "x").exists()
