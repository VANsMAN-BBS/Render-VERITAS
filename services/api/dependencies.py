"""Re-export the service container and auth dependency for the local API."""

from __future__ import annotations

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from translation_audit.api.dependencies import (  # noqa: E402,F401
    ServiceContainer,
    get_container,
    require_token,
)

__all__ = ["ServiceContainer", "get_container", "require_token"]
