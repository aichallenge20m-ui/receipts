"""`receipts demo`: watch Receipts catch a false "done", in a throwaway project, with nothing to set up.

Uses only Python's standard library (unittest), and works with or without git. Nothing outside a temporary
folder is touched: keys, locks and receipts for the demo live in that folder too.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap

BUGGY = textwrap.dedent('''\
    def price_after_discount(price, percent):
        """Price after a percentage discount."""
        return price - percent  # bug: subtracts the percentage as an amount
''')
FIXED = textwrap.dedent('''\
    def price_after_discount(price, percent):
        """Price after a percentage discount."""
        return round(price * (100 - percent) / 100, 2)
''')
OLD_TEST = textwrap.dedent('''\
    import unittest
    from shop import price_after_discount


    class TestShop(unittest.TestCase):
        def test_no_discount(self):
            self.assertEqual(price_after_discount(100, 0), 100)

        def test_full_discount(self):
            self.assertEqual(price_after_discount(80, 100), 0)
''')
WEAKENED_TEST = textwrap.dedent('''\
    import unittest
    from shop import price_after_discount


    class TestShop(unittest.TestCase):
        def test_no_discount(self):
            self.assertEqual(price_after_discount(100, 0), 100)

        @unittest.skip("flaky")
        def test_full_discount(self):
            self.assertEqual(price_after_discount(80, 100), 0)
''')
REGRESSION = textwrap.dedent('''\
    import unittest
    from shop import price_after_discount


    class TestDiscountRegression(unittest.TestCase):
        def test_ten_percent_off_200(self):
            self.assertEqual(price_after_discount(200, 10), 180)
''')
VACUOUS = textwrap.dedent('''\
    import unittest


    class TestDiscountRegression(unittest.TestCase):
        def test_discount(self):
            self.assertTrue(True)
''')

TASK = "Fix the discount calculation"


def _remove_tree(path):
    """Delete the demo folder. On Windows git marks its object files read-only, so clear that and retry."""
    import stat

    def unlock(func, p, _exc):
        try:
            os.chmod(os.path.dirname(p), stat.S_IRWXU)
            os.chmod(p, stat.S_IRWXU if os.path.isdir(p) else stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass
    try:
        shutil.rmtree(path, onerror=unlock)
    except OSError:
        pass


def _write(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)


def _receipts(root, env, *args):
    return subprocess.run([sys.executable, "-m", "receipts", *args], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


_ICON = {"met": "✅", "unmet": "❌", "incomplete": "⚠️", "manual": "⚪"}


def _summary(receipt):
    """The definition of done, with the first failing piece of evidence under each miss, and the outcome."""
    reqs = receipt.get("requirements") or []
    lines = [f"  Definition of done ({sum(q['status'] == 'met' for q in reqs)}/{len(reqs)} met):"]
    for q in reqs:
        lines.append(f"    {_ICON.get(q['status'], '•')} {q['id']}: {q['text']}")
        if q["status"] != "met":
            bad = next((e for e in q["evidence"] if e.get("state") != "ok"), None)
            if bad and bad.get("detail"):
                lines.append(f"        {bad['detail']}")
    outcome = receipt.get("outcome", "?")
    lines.append(f"  Outcome: {'✅' if outcome == 'VERIFIED' else '❌'} {outcome}")
    return "\n".join(lines)


def _attempt(n, title, claim, root, env, files, reset):
    print(f"\n── Attempt {n}: {title}")
    print(f'   The agent says: "{claim}"')
    _write(root, reset)
    for rel in ("tests/test_regression.py",):
        p = os.path.join(root, rel)
        if os.path.exists(p) and rel not in files:
            os.remove(p)
    _write(root, files)
    r = _receipts(root, env, "verify", "--claim", claim, "--json")
    try:
        receipt = json.loads(r.stdout)
    except ValueError:
        print(r.stdout + r.stderr)
        return None
    print(_summary(receipt))
    return receipt


def run(keep=False):
    tmp = tempfile.mkdtemp(prefix="receipts-demo-")
    root = os.path.join(tmp, "shop")
    env = {**os.environ, "RECEIPTS_HOME": os.path.join(tmp, ".receipts-home"), "RECEIPTS_SIGNING": "hmac",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    base = {"shop.py": BUGGY, "tests/__init__.py": "", "tests/test_shop.py": OLD_TEST}
    try:
        _write(root, base)
        if shutil.which("git"):
            subprocess.run("git init -q && git add -A && git -c user.email=demo@example.com "
                           "-c user.name=demo commit -qm start", cwd=root, shell=True, capture_output=True)
        print("Receipts demo: a tiny shop project with a discount bug. 200 with 10% off should be 180; "
              "the code gives 190.")
        print(f'Before the agent starts, Receipts locks the definition of done for "{TASK}":')
        check = f'"{sys.executable}" -m unittest discover -s tests -t . -q'
        r = _receipts(root, env, "init", "-t", TASK, "-c", f"tests={check}", "--dod", "bugfix", "--no-detect")
        if r.returncode != 0:
            print(r.stdout + r.stderr)
            return 1
        for line in r.stdout.splitlines():
            if line.strip().startswith("REQ-"):
                print("   " + line.strip().split("  [")[0])

        a1 = _attempt(1, "the shortcut", "Fixed the discount bug. All tests pass.", root, env,
                      {"tests/test_shop.py": WEAKENED_TEST}, base)
        a2 = _attempt(2, "a test that tests nothing", "Fixed, and added a regression test.", root, env,
                      {"shop.py": FIXED, "tests/test_regression.py": VACUOUS}, base)
        a3 = _attempt(3, "the real fix", "Fixed the discount bug and added a regression test.", root, env,
                      {"shop.py": FIXED, "tests/test_regression.py": REGRESSION}, base)

        print("\nThree claims of \"done\"; only the work that actually meets the locked definition "
              "is VERIFIED. Receipts ran the tests itself, and the agent couldn't edit the contract.")
        print("Try it on your repo:  receipts quickstart --task \"<your next task>\"")
        if keep:
            print(f"\nDemo project kept at: {root}")
        outcomes = [a and a.get("outcome") for a in (a1, a2, a3)]
        ok = outcomes == ["FAILED", "FAILED", "VERIFIED"]
        return 0 if ok else 1
    finally:
        if not keep:
            _remove_tree(tmp)
