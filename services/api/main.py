"""Thin launcher for the local FastAPI service.

The real application and routes live in the installable
``translation_audit.api`` package. This wrapper keeps the requested
``services/api/`` layout without duplicating product code.
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from translation_audit.api.main import main  # noqa: E402

if __name__ == "__main__":
    main()
