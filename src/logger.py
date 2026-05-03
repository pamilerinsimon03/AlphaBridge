"""
Centralized logging for AlphaBridge.

Usage in any module:
    from src.logger import get_logger
    log = get_logger(__name__)
    log.info("Pipeline started")

Logs are written to both the console (INFO+) and a rotating file (DEBUG+).
"""

import logging
from logging.handlers import RotatingFileHandler
from src.config import LOG_DIR

_CONFIGURED = False


def _setup_root() -> None:
    """Configure the root AlphaBridge logger once."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    root = logging.getLogger("alphabridge")
    root.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)-7s] %(name)-28s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # ── Console handler (INFO and above) ──
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    console.setFormatter(fmt)
    root.addHandler(console)

    # ── Rotating file handler (DEBUG and above, 5 MB × 3 backups) ──
    log_file = LOG_DIR / "alphabridge.log"
    try:
        file_h = RotatingFileHandler(
            str(log_file), maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_h.setLevel(logging.DEBUG)
        file_h.setFormatter(fmt)
        root.addHandler(file_h)
    except OSError as exc:
        root.warning("File logging disabled: %s", exc)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the 'alphabridge' namespace."""
    _setup_root()
    return logging.getLogger(f"alphabridge.{name}")
