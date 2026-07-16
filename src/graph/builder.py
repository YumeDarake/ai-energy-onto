"""Stage 4: Build a Neo4j knowledge-graph from Stage 3 extraction results.

Reads data/processed/{ticker}.json files produced by Stage 3, normalises
entity names, and MERGE-loads nodes + relationships into Neo4j.

Idempotency guarantee: every write uses MERGE, so running the module
multiple times produces the same graph without duplicates.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

from src import config

# Resolve .env relative to this file's project root so the module works
# regardless of the working directory it is invoked from.
load_dotenv(Path(__file__).resolve().parents[2] / ".env")
from src.extract.schema import ExtractionResult, Triple

logger = logging.getLogger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------------------
# Entity-name normalisation
# ---------------------------------------------------------------------------

_PARENS = re.compile(r"\s*\([^)]*\)")   # "(USA)", "(formerly …)"

# Longer / more-specific patterns must come first so they are consumed
# before the shorter ones strip part of the suffix.
_SUFFIX_PATTERNS: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r",?\s+&\s+co\.?,?\s+llc\b",        # & Co. LLC  / & Co., LLC
        r",?\s+&\s+co\.?\b",                 # & Co.  / & Co
        r",?\s+national\s+association\b",    # National Association
        r",?\s+l\.l\.p\.\b",                 # L.L.P.
        r",?\s+l\.l\.c\.\b",                 # L.L.C.
        r",?\s+l\.p\.\b",                    # L.P.
        r",?\s+llp\b",                       # LLP
        r",?\s+llc\b",                       # LLC
        r",?\s+lp\b",                        # LP
        r",?\s+incorporated\b",              # Incorporated
        r",?\s+corporation\b",               # Corporation
        r",?\s+inc\.?\b",                    # Inc. / Inc
        r",?\s+corp\.?\b",                   # Corp. / Corp
        r",?\s+ltd\.?\b",                    # Ltd. / Ltd
        r",?\s+limited\b",                   # Limited
        r",?\s+plc\b",                       # PLC
    ]
]


# Generic self-reference terms filings use for "this company" — without a
# ticker suffix these collapse into one shared node across unrelated tickers.
_SELF_REFERENCE_TERMS = frozenset(
    ["company", "the company", "registrant", "reporting company"]
)

# Raw XBRL tag reference, e.g. "ifrs-full:ConstructionInProgressMember" or
# "ccj:UraniumMember" — namespace (lowercase, hyphens ok) glued directly to a
# CamelCase token with NO space around the colon. Real prose like
# "(TSX: CCO; NYSE: CCJ)" has a space after the colon and does not match.
_XBRL_TAG_PATTERN = re.compile(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)*:[A-Z][A-Za-z0-9]*\b")


def _is_xbrl_noise(evidence: str) -> bool:
    """Return True if *evidence* is a raw XBRL tag reference, not filing prose.

    iXBRL-tagged 10-K/40-F sections leave literal tag references (e.g.
    "ifrs-full:LandAndBuildingsMember") in the extracted text; an LLM
    sometimes turns these into fake "entities" (a balance-sheet line item
    treated as a Sector/Company). Such triples are dropped before graph load.

    Args:
        evidence: A triple's ``evidence`` field.

    Returns:
        True if the evidence text contains an XBRL-shaped tag reference.
    """
    return bool(_XBRL_TAG_PATTERN.search(evidence))


def _canonical(name: str, ticker: str | None = None) -> str:
    """Return a normalised entity name for use as Neo4j MERGE key.

    Steps applied in order:
    1. ALL-CAPS -> Title Case (e.g. "VISTRA CORP." -> "Vistra Corp.")
    2. Remove parenthetical qualifiers: "(USA)", "(formerly …)"
    3. Remove leading "The " / "the "
    4. Iteratively strip trailing legal-entity suffixes until stable
    5. Disambiguate generic self-reference terms ("Company", "Registrant", …)
       with a ticker suffix so filings from different tickers don't collapse
       into one shared node.

    The original name is preserved separately as a node property.

    Args:
        name:   Raw entity name from an extracted triple.
        ticker: Source ticker, used to disambiguate self-reference terms.

    Returns:
        Normalised canonical name string.
    """
    s = name.strip()
    # isupper() ignores non-alpha chars, so "VISTRA CORP." returns True
    if s.isupper():
        s = s.title()
    s = _PARENS.sub("", s).strip()
    s = re.sub(r"^[Tt]he\s+", "", s).strip()
    # Iteratively strip until no pattern matches
    changed = True
    while changed:
        changed = False
        for pat in _SUFFIX_PATTERNS:
            new_s = pat.sub("", s).strip().rstrip(".,").strip()
            if new_s != s:
                s = new_s
                changed = True
                break
    if ticker and s.lower() in _SELF_REFERENCE_TERMS:
        s = f"{s} ({ticker})"
    return s


# ---------------------------------------------------------------------------
# Neo4j helpers
# ---------------------------------------------------------------------------

# Entity types from schema — used to validate dynamic label injection
_VALID_LABELS = frozenset(
    ["Company", "Technology", "Sector", "Catalyst", "Counterparty", "Location"]
)

# Relation types — validated before string-formatting into Cypher
_VALID_RELATIONS = frozenset(
    ["HAS_CATALYST", "BENEFITS_FROM", "SUPPLIES_TO",
     "PARTNERS_WITH", "EXPOSED_TO", "OPERATES_IN"]
)


def _setup_schema(session) -> None:
    """Create uniqueness constraint on Entity.name (idempotent)."""
    session.run(
        "CREATE CONSTRAINT entity_name IF NOT EXISTS "
        "FOR (n:Entity) REQUIRE n.name IS UNIQUE"
    )
    logger.info("Schema constraint ensured: Entity.name UNIQUE")


def _merge_entity(tx, canonical: str, raw: str, label: str) -> None:
    """MERGE an Entity node, then attach the type label.

    Args:
        tx:        Active write transaction.
        canonical: Normalised entity name (MERGE key).
        raw:       Original name — appended to raw_names list if not present.
        label:     EntityType string (Company, Location, …).
    """
    assert label in _VALID_LABELS, f"Unexpected entity label: {label!r}"

    tx.run(
        "MERGE (n:Entity {name: $name}) "
        "ON CREATE SET n.raw_names = [$raw] "
        "ON MATCH SET n.raw_names = "
        "  CASE WHEN $raw IN coalesce(n.raw_names, []) "
        "  THEN n.raw_names "
        "  ELSE coalesce(n.raw_names, []) + [$raw] END",
        name=canonical,
        raw=raw,
    )
    # Label string comes from Pydantic Literal — safe to interpolate
    tx.run(f"MATCH (n:Entity {{name: $name}}) SET n:{label}", name=canonical)


def _merge_relation(tx, triple: Triple, ticker: str) -> None:
    """MERGE a directed relationship between two Entity nodes.

    Both subject and object must already exist (call _merge_entity first).
    Edge properties (evidence, confidence, source_file, ticker) are set
    on CREATE only to avoid overwriting richer data from a later run.

    Args:
        tx:     Active write transaction.
        triple: Validated Triple from Stage 3.
        ticker: Source ticker symbol.
    """
    rel = triple.relation
    assert rel in _VALID_RELATIONS, f"Unexpected relation type: {rel!r}"

    s_name = _canonical(triple.subject, ticker)
    o_name = _canonical(triple.object, ticker)
    # Relation type is validated — safe to interpolate
    tx.run(
        f"MATCH (s:Entity {{name: $s}}) "
        f"MATCH (o:Entity {{name: $o}}) "
        f"MERGE (s)-[r:{rel}]->(o) "
        "ON CREATE SET "
        "  r.evidence    = $evidence, "
        "  r.confidence  = $confidence, "
        "  r.source_file = $source_file, "
        "  r.ticker      = $ticker",
        s=s_name,
        o=o_name,
        evidence=triple.evidence,
        confidence=triple.confidence,
        source_file=triple.source_file,
        ticker=ticker,
    )


# ---------------------------------------------------------------------------
# Per-ticker loader
# ---------------------------------------------------------------------------

def _load_ticker(session, ticker: str, triples: list[Triple]) -> None:
    """Write all triples for one ticker into Neo4j via a single transaction.

    Args:
        session: Active Neo4j session.
        ticker:  Ticker symbol.
        triples: Validated triples from Stage 3 JSON.
    """
    with session.begin_transaction() as tx:
        for triple in triples:
            _merge_entity(tx, _canonical(triple.subject, ticker), triple.subject, triple.subject_type)
            _merge_entity(tx, _canonical(triple.object, ticker),  triple.object,  triple.object_type)
        tx.commit()

    with session.begin_transaction() as tx:
        for triple in triples:
            try:
                _merge_relation(tx, triple, ticker)
            except Exception as exc:
                logger.warning("%s: relation merge failed — %s", ticker, exc)
        tx.commit()

    logger.info("%s: merged %d triples", ticker, len(triples))


# ---------------------------------------------------------------------------
# Stage 4 entry point
# ---------------------------------------------------------------------------

def connect():
    """Return an authenticated Neo4j Driver, or raise on failure.

    Returns:
        neo4j.GraphDatabase.Driver instance.

    Raises:
        RuntimeError: If env vars are missing.
        neo4j.exceptions.ServiceUnavailable: If DB not reachable.
    """
    from neo4j import GraphDatabase

    uri  = os.getenv("NEO4J_URI",      "bolt://localhost:7687")
    user = os.getenv("NEO4J_USER",     "neo4j")
    pwd  = os.getenv("NEO4J_PASSWORD", "")
    if not pwd:
        raise RuntimeError("NEO4J_PASSWORD not set in .env")
    driver = GraphDatabase.driver(uri, auth=(user, pwd))
    driver.verify_connectivity()
    return driver


def run(tickers_subset: list[str] | None = None) -> dict[str, int]:
    """Load all processed tickers into Neo4j and return triple counts.

    Reads ``data/processed/{ticker}.json``, normalises entity names, and
    MERGE-loads nodes + relationships.  Running multiple times is safe —
    all writes are idempotent MERGE operations.

    Args:
        tickers_subset: Tickers to load; defaults to all configured tickers.

    Returns:
        Mapping of ticker -> number of triples loaded.
    """
    try:
        driver = connect()
    except Exception as exc:
        logger.error("Neo4j connection failed: %s", exc)
        print(f"[Neo4j] 접속 실패: {exc}", flush=True)
        return {}

    processed_dir: Path = config.path("processed")
    ticker_list = tickers_subset or config.tickers()
    counts: dict[str, int] = {}

    with driver.session() as session:
        _setup_schema(session)

        for ticker in ticker_list:
            dest = processed_dir / f"{ticker}.json"
            if not dest.exists():
                logger.warning("%s: %s not found — skip", ticker, dest)
                print(f"[{ticker}] processed JSON 없음 — 스킵", flush=True)
                continue
            try:
                data = json.loads(dest.read_text(encoding="utf-8"))
                result = ExtractionResult.model_validate(data)
                if not result.triples:
                    logger.warning("%s: 0 triples — skip", ticker)
                    print(f"[{ticker}] 0개 트리플 — 스킵", flush=True)
                    continue

                triples = [t for t in result.triples if not _is_xbrl_noise(t.evidence)]
                n_filtered = len(result.triples) - len(triples)
                if n_filtered:
                    logger.info(
                        "%s: filtered %d XBRL-tag noise triple(s) out of %d",
                        ticker, n_filtered, len(result.triples),
                    )
                    print(f"[{ticker}] XBRL 태그 노이즈 {n_filtered}개 필터링", flush=True)

                print(
                    f"[{ticker}] {len(triples)}개 트리플 -> Neo4j 적재 중...",
                    flush=True,
                )
                _load_ticker(session, ticker, triples)
                counts[ticker] = len(triples)
                print(f"[{ticker}] DONE\n", flush=True)
            except Exception as exc:
                logger.error("%s: load failed — %s", ticker, exc)
                print(f"[{ticker}] FAILED: {exc}\n", flush=True)

    driver.close()
    return counts


def summary(driver) -> None:
    """Print node/relationship counts and top shared Counterparties.

    Args:
        driver: Active Neo4j Driver instance.
    """
    with driver.session() as session:
        node_count = session.run("MATCH (n:Entity) RETURN count(n) AS n").single()["n"]
        rel_count  = session.run("MATCH ()-[r]->()  RETURN count(r) AS r").single()["r"]

        print(f"\n{'='*60}")
        print(f"  노드 수: {node_count:,}   관계 수: {rel_count:,}")
        print(f"{'='*60}\n")

        print("[ 2개 이상 종목이 공유하는 Counterparty Top 10 ]")
        rows = session.run(
            "MATCH (t:Company)-[r]->(c) "
            "WHERE r.ticker IS NOT NULL "
            "WITH c, collect(DISTINCT r.ticker) AS tickers "
            "WHERE size(tickers) >= 2 "
            "RETURN c.name AS entity, labels(c) AS types, "
            "       size(tickers) AS n_tickers, tickers "
            "ORDER BY n_tickers DESC "
            "LIMIT 10"
        )
        for i, row in enumerate(rows, 1):
            print(
                f"  {i:2}. {row['entity']:<40} "
                f"({', '.join(row['tickers'])}) "
                f"— {row['n_tickers']} 종목"
            )
        print()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    subset = sys.argv[1:] if sys.argv[1:] else None

    saved = run(tickers_subset=subset)

    if saved:
        try:
            driver = connect()
            summary(driver)
            driver.close()
        except Exception as exc:
            logger.error("Summary query failed: %s", exc)
