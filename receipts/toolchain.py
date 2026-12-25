"""Were the test tools themselves changed during the task? (v0.15)

A pass means nothing if pytest or Jest was edited to always succeed. At `init`, Receipts fingerprints the test
runners the checks use; at `verify`, it compares. Only the runners are covered (pytest, unittest, Jest, Vitest
and the command that starts them), not every installed package, and only files that were there at `init`.
"""

import glob
import hashlib
import os
import shlex
import shutil
import subprocess
import tempfile

_FIND = ("import importlib.util as u, os, sys\n"
         "for m in sys.argv[1:]:\n"
         "    s = u.find_spec(m)\n"
         "    if s and s.origin: print(os.path.dirname(s.origin) if s.submodule_search_locations else s.origin)\n")
_JS_RUNNERS = ("jest", "jest-*", "@jest/*", "vitest", "@vitest/*")
_CODE = (".py", ".js", ".mjs", ".cjs", ".json", ".node")


def _hash_path(path):
    """One hash for a file, or for the code files under a folder (not caches). None if it's gone."""
    h = hashlib.sha256()
    if os.path.isfile(path):
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    if not os.path.isdir(path):
        return None
    for d, dirs, files in os.walk(path):
        dirs[:] = sorted(x for x in dirs if x not in ("__pycache__", "node_modules"))
        for f in sorted(files):
            if f.endswith(_CODE):
                p = os.path.join(d, f)
                h.update(os.path.relpath(p, path).replace(os.sep, "/").encode() + b"\0")
                with open(p, "rb") as fh:
                    h.update(hashlib.sha256(fh.read()).digest())
    return h.hexdigest()


def _python_tools(exe):
    try:
        with tempfile.TemporaryDirectory() as neutral:  # not the repo: a local pytest.py must not be found
            env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
            out = subprocess.run([exe, "-c", _FIND, "pytest", "_pytest", "pluggy", "unittest"], cwd=neutral, env=env,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        return [p.strip() for p in out.stdout.splitlines() if p.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def _shebang_python(path):
    try:
        with open(path, "rb") as fh:
            first = fh.readline(300).decode("utf-8", "replace").strip()
    except OSError:
        return None
    if first.startswith("#!") and "python" in first:
        parts = first[2:].split()
        return shutil.which(parts[-1]) if parts[0].endswith("/env") else parts[0]
    return None


def tools(root, checks):
    """Paths of the test tools the checks use."""
    out, node = set(), False
    for c in checks:
        try:
            toks = shlex.split(c["run"], posix=os.name != "nt")
        except ValueError:
            continue
        for t in toks[:6]:
            t = t.strip('"')
            name = os.path.basename(t).lower()
            name = name[:-4] if name.endswith(".exe") else name
            if name in ("npm", "npx", "node", "yarn", "pnpm", "jest", "vitest", "bun"):
                node = True
            elif name.startswith("python") or name in ("pytest", "py.test"):
                local = os.path.join(root, t)
                exe = local if os.sep in t.replace("/", os.sep) and os.path.exists(local) else shutil.which(t)
                if not exe:
                    continue
                if name.startswith("python"):
                    out.update(_python_tools(exe))
                else:
                    out.add(exe)
                    py = _shebang_python(exe)
                    if py:
                        out.update(_python_tools(py))
    if node:
        base = os.path.join(root, "node_modules")
        for pat in _JS_RUNNERS:
            out.update(glob.glob(os.path.join(base, *pat.split("/"))))
        for b in ("jest", "vitest"):
            p = os.path.join(base, ".bin", b)
            if os.path.exists(p):
                out.add(p)
    return sorted(out)


def record(root, checks):
    out = {}
    for p in tools(root, checks):
        try:
            digest = _hash_path(p)
        except OSError:
            continue
        if digest:
            out[p] = digest
    return out


def changed(recorded):
    """Recorded tools whose files are different now. A tool that is gone will fail to run by itself."""
    out = []
    for p, digest in (recorded or {}).items():
        try:
            now = _hash_path(p)
        except OSError:
            continue
        if now is not None and now != digest:
            out.append(p)
    return sorted(out)
