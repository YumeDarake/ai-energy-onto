"""Pipeline entry point: run all active stages in sequence."""

from __future__ import annotations

import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

from src.ingest import price, edgar
from src.ta import indicators
from src.extract import llm
from src.graph import builder
from src.screen import screener
from src.decide import signal


def main() -> None:
    """Execute the full 6-stage analysis pipeline."""
    logger = logging.getLogger("pipeline")

    logger.info("=== Stage 1-A: Price Ingest ===")
    price.run()

    logger.info("=== Stage 1-B: EDGAR Ingest ===")
    edgar.run()

    logger.info("=== Stage 2: Technical Analysis ===")
    indicators.run()

    logger.info("=== Stage 3: LLM Extract (placeholder) ===")
    llm.run()

    logger.info("=== Stage 4: Graph Build (placeholder) ===")
    builder.run()

    logger.info("=== Stage 5: Screening ===")
    screener.run()

    logger.info("=== Stage 6: Signal & Report ===")
    report_path = signal.run()
    if report_path:
        logger.info("Pipeline complete. Report: %s", report_path)
    else:
        logger.warning("Pipeline finished but no report was generated.")


if __name__ == "__main__":
    main()
