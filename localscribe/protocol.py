"""Worker <-> GUI protocol constants. Kept free of Qt/Torch imports on purpose."""
from __future__ import annotations

EVENT_PREFIX = "LOCALSCRIBE_EVENT "
# Exit code used when the worker stops because the user requested cancellation.
CANCELLED_EXIT_CODE = 3
