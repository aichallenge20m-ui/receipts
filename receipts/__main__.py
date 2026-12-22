"""Allow `python3 -m receipts ...` (used by the Claude Code plugin, which needs no pip install)."""
import sys

from .cli import main

sys.exit(main())
