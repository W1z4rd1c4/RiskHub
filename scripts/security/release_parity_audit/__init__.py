"""Release parity audit package.

The identity lane matrix reads the identity-method contract from the backend
(``app.core.production_contract``) so the audit and the renderer share one source.
Put ``backend/`` on ``sys.path`` once, before any module of this package imports it.
"""

import sys
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[3] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# These packages also run directly via PYTHONPATH=scripts/security.
_SCRIPTS_DIR = str(Path(__file__).resolve().parents[2])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
