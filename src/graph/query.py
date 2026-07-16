"""Stage 5 support: read graph-derived screening factors out of Neo4j.

Only this module touches the Neo4j driver / Cypher for screening purposes —
``src/screen/screener.py`` consumes plain :class:`TickerGraphFactors`
dataclasses so it stays testable and backend-agnostic.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from src import config
from src.graph.builder import connect

logger = logging.getLogger(__name__)


@dataclass
class TickerGraphFactors:
    """Graph-derived discovery-axis factors for one ticker.

    Attributes:
        ticker:                     Ticker symbol.
        hyperscaler_deal_score:     0..hyperscaler_deal_cap — distinct named
                                     hyperscalers linked via a deal relation
                                     (PARTNERS_WITH / SUPPLIES_TO / HAS_CATALYST).
        hyperscaler_deal_names:     Names behind hyperscaler_deal_score.
        named_hyperscaler_mention:  0 or named_hyperscaler_mention_weight —
                                     whitelist hyperscaler named via a non-deal
                                     relation (e.g. OPERATES_IN). Reference-only,
                                     NOT part of graph_score.
        named_hyperscaler_mention_names: Names behind named_hyperscaler_mention.
        cluster_score:              0..cluster_score_cap — distinct thematic
                                     clusters (nuclear/SMR/data-center-AI/grid/
                                     uranium-fuel/power-equipment) this ticker
                                     belongs to alongside its keyword matches.
        cluster_names:              Cluster theme keys behind cluster_score.
    """

    ticker: str
    hyperscaler_deal_score: int = 0
    hyperscaler_deal_names: list[str] = field(default_factory=list)
    named_hyperscaler_mention: float = 0.0
    named_hyperscaler_mention_names: list[str] = field(default_factory=list)
    cluster_score: int = 0
    cluster_names: list[str] = field(default_factory=list)

    @property
    def graph_score(self) -> float:
        """Discovery-axis total: hyperscaler_deal_score + cluster_score."""
        return self.hyperscaler_deal_score + self.cluster_score


def _hyperscaler_factors(session, ticker: str, cfg: dict) -> tuple[int, list[str], float, list[str]]:
    """Compute hyperscaler deal-score and mention-only signal for one ticker.

    Args:
        session: Active Neo4j session.
        ticker:  Ticker symbol.
        cfg:     Full config dict (uses cfg["screen"]).

    Returns:
        (hyperscaler_deal_score, deal_names, mention_weight, mention_only_names)
    """
    s_cfg = cfg["screen"]
    whitelist: list[str] = s_cfg["hyperscaler_whitelist"]
    deal_relations: list[str] = s_cfg["hyperscaler_deal_relations"]
    deal_cap: int = s_cfg["hyperscaler_deal_cap"]
    mention_weight: float = s_cfg["named_hyperscaler_mention_weight"]

    deal_rows = session.run(
        "MATCH (n:Entity)-[r]-(h:Entity) "
        "WHERE r.ticker = $ticker AND type(r) IN $rel_types AND h.name IN $whitelist "
        "RETURN DISTINCT h.name AS name",
        ticker=ticker, rel_types=deal_relations, whitelist=whitelist,
    )
    deal_names = sorted({row["name"] for row in deal_rows})

    mention_rows = session.run(
        "MATCH (n:Entity)-[r]-(h:Entity) "
        "WHERE r.ticker = $ticker AND h.name IN $whitelist "
        "RETURN DISTINCT h.name AS name",
        ticker=ticker, whitelist=whitelist,
    )
    all_mention_names = {row["name"] for row in mention_rows}
    mention_only_names = sorted(all_mention_names - set(deal_names))
    # mention-only (e.g. VRT x Microsoft/AWS/CoreWeave via OPERATES_IN "Cloud/Hyperscale")
    # is often an extraction artifact — the filing likely describes an actual
    # supply relationship, but the LLM only captured market-category membership.
    # Kept out of hyperscaler_deal_score until a deal-type edge is extracted.

    hyperscaler_deal_score = min(len(deal_names), deal_cap)
    mention_score = mention_weight if mention_only_names else 0.0
    return hyperscaler_deal_score, deal_names, mention_score, mention_only_names


def _cluster_factors(session, ticker: str, cfg: dict) -> tuple[int, list[str]]:
    """Compute thematic-cluster membership score for one ticker.

    A ticker belongs to a cluster theme if any Sector/Technology node reached
    via one of its filing-derived edges contains one of that theme's keywords
    (case-insensitive substring match).

    Args:
        session: Active Neo4j session.
        ticker:  Ticker symbol.
        cfg:     Full config dict (uses cfg["screen"]).

    Returns:
        (cluster_score, matched_cluster_theme_names)
    """
    s_cfg = cfg["screen"]
    cluster_keywords: dict[str, list[str]] = s_cfg["cluster_keywords"]
    cluster_cap: int = s_cfg["cluster_score_cap"]

    rows = session.run(
        "MATCH (n:Entity)-[r]-(s:Entity) "
        "WHERE r.ticker = $ticker AND (s:Sector OR s:Technology) "
        "RETURN DISTINCT toLower(s.name) AS name",
        ticker=ticker,
    )
    node_names_lower = {row["name"] for row in rows}

    matched = [
        theme
        for theme, keywords in cluster_keywords.items()
        if any(kw.lower() in name for kw in keywords for name in node_names_lower)
    ]
    cluster_score = min(len(matched), cluster_cap)
    return cluster_score, matched


def run(tickers_subset: list[str] | None = None) -> dict[str, TickerGraphFactors]:
    """Compute graph-derived screening factors for each ticker.

    Args:
        tickers_subset: Tickers to compute; defaults to all configured tickers.

    Returns:
        Mapping of ticker -> TickerGraphFactors. Tickers that fail (Neo4j
        error, no data) are omitted with a logged warning.
    """
    cfg = config.load()
    ticker_list = tickers_subset or config.tickers()

    try:
        driver = connect()
    except Exception as exc:
        logger.error("Neo4j connection failed: %s", exc)
        return {}

    results: dict[str, TickerGraphFactors] = {}
    with driver.session() as session:
        for ticker in ticker_list:
            try:
                deal_score, deal_names, mention_score, mention_names = _hyperscaler_factors(
                    session, ticker, cfg
                )
                cluster_score, cluster_names = _cluster_factors(session, ticker, cfg)
                results[ticker] = TickerGraphFactors(
                    ticker=ticker,
                    hyperscaler_deal_score=deal_score,
                    hyperscaler_deal_names=deal_names,
                    named_hyperscaler_mention=mention_score,
                    named_hyperscaler_mention_names=mention_names,
                    cluster_score=cluster_score,
                    cluster_names=cluster_names,
                )
            except Exception as exc:
                logger.warning("%s: graph factor query failed — %s", ticker, exc)
                continue
    driver.close()
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for t, factors in run().items():
        print(
            f"{t:<5} graph_score={factors.graph_score:.1f}  "
            f"hyperscaler_deal={factors.hyperscaler_deal_score} {factors.hyperscaler_deal_names}  "
            f"mention={factors.named_hyperscaler_mention} {factors.named_hyperscaler_mention_names}  "
            f"cluster={factors.cluster_score} {factors.cluster_names}"
        )
