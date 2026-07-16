"""Stage 4 (placeholder): Build a Neo4j knowledge graph from extracted entities.

This module will connect to Neo4j, create nodes for tickers/industries/filings,
and wire relationships derived from Stage 3 LLM output.  Implementation deferred
until Stage 4.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)


def run() -> dict[str, Path]:
    """Placeholder — Stage 4 not yet implemented.

    Returns:
        Empty dict until Stage 4 is built.
    """
    logger.info("Stage 4 (graph build) not yet implemented — skipping")
    return {}
