"""Every place that states the version must agree, so plugin users get told about updates."""

import json
import os
import re

import receipts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_plugin_version_matches_package():
    with open(os.path.join(ROOT, ".claude-plugin", "plugin.json")) as fh:
        assert json.load(fh)["version"] == receipts.__version__


def test_pyproject_version_matches_package():
    with open(os.path.join(ROOT, "pyproject.toml")) as fh:
        assert re.search(r'^version = "([^"]+)"', fh.read(), re.M).group(1) == receipts.__version__


def test_changelog_has_this_version():
    with open(os.path.join(ROOT, "CHANGELOG.md")) as fh:
        assert f"## {receipts.__version__} (" in fh.read()
