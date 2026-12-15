"""Importable prod-readiness audit planning helpers."""

import sys
from pathlib import Path

# These packages also run directly via PYTHONPATH=scripts/security.
_SCRIPTS_DIR = str(Path(__file__).resolve().parents[2])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
