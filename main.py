"""
AlphaBridge — Master Orchestrator

Usage:
    python main.py                   # full pipeline (ingest → evaluate → deliver)
    python main.py --mode daily      # ingest + evaluate only
    python main.py --mode weekly     # deliver only
    python main.py --mode ingest     # scrapers only
    python main.py --mode evaluate   # intelligence engine only
    python main.py --mode deliver    # delivery bridge only
    python main.py --dry-run         # print what would run without executing
"""

import argparse
import sys
import time

from src.config import BASE_DIR, DELIVERY_CADENCE, WEB_SEARCH_ENABLED, GEMINI_GROUNDING_ENABLED
from src.database import init_db
from src.logger import get_logger

log = get_logger("main")


def _run_ingest() -> None:
    log.info("Phase 1 — Ingestion (Scrapers)")
    from src.scrapers import run_scrapers
    count = run_scrapers()
    log.info("Ingestion complete: %d new items.", count)


def _run_evaluate() -> None:
    log.info("Phase 2 — Evaluation (Intelligence Engine)")
    from src.intelligence_engine import process_fresh_opportunities
    process_fresh_opportunities()
    log.info("Evaluation complete.")


def _run_deliver() -> None:
    log.info("Phase 3 — Delivery (Delivery Bridge)")
    from src.delivery_bridge import deliver_opportunities
    deliver_opportunities()
    log.info("Delivery complete.")


# ── Mode definitions ──────────────────────────────────────────────────

MODES = {
    "full":     [_run_ingest, _run_evaluate, _run_deliver],
    "daily":    [_run_ingest, _run_evaluate],
    "weekly":   [_run_deliver],
    "ingest":   [_run_ingest],
    "evaluate": [_run_evaluate],
    "deliver":  [_run_deliver],
}


def run_pipeline(mode: str = "full", dry_run: bool = False) -> None:
    """Execute the AlphaBridge pipeline in the requested mode."""
    phases = MODES.get(mode)
    if phases is None:
        log.error("Unknown mode: %s (valid: %s)", mode, ", ".join(MODES))
        sys.exit(1)

    phase_names = [fn.__doc__ or fn.__name__ for fn in phases]

    log.info("═══ AlphaBridge Pipeline [mode=%s] ═══", mode)
    log.info("Phases: %s", " → ".join(phase_names))
    log.info(
        "Web features: DDG Discovery=%s, Gemini Grounding=%s",
        "ON" if WEB_SEARCH_ENABLED else "OFF",
        "ON" if GEMINI_GROUNDING_ENABLED else "OFF",
    )

    if dry_run:
        log.info("DRY RUN — no phases will execute.")
        for name in phase_names:
            log.info("  [skip] %s", name)
        return

    # Ensure DB is ready
    init_db()

    start = time.perf_counter()
    for phase_fn in phases:
        try:
            phase_fn()
        except KeyboardInterrupt:
            log.warning("Pipeline interrupted by user.")
            sys.exit(130)
        except Exception as exc:
            log.error("Phase failed: %s — continuing to next phase.", exc, exc_info=True)

    elapsed = time.perf_counter() - start
    log.info("═══ Pipeline finished in %.1f seconds. ═══", elapsed)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="alphabridge",
        description="AlphaBridge OSINT Pipeline",
    )
    parser.add_argument(
        "--mode",
        choices=list(MODES.keys()),
        default="full",
        help="Pipeline mode (default: full)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would run without executing",
    )
    args = parser.parse_args()
    run_pipeline(mode=args.mode, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
