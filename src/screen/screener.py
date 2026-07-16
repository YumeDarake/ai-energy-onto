"""Stage 5: Multi-factor screening — discovery axis (graph) x timing axis (TA).

Two independent axes are scored and never summed into one ranking number:
  - graph_score (0-5): does the ticker belong on the watchlist at all (WHAT)
  - ta_score    (0-4): is now a good entry point (WHEN)

A 2-axis decision matrix turns those into BUY / WATCH / IGNORE. See
``decide()`` for the exact cutoffs (config-driven, no hardcoding).
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pandas as pd

from src import config
from src.graph.query import TickerGraphFactors
from src.graph.query import run as run_graph_factors

logger = logging.getLogger(__name__)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# Column names emitted by pandas-ta (default naming)
_RSI_COL = "RSI_14"
_MACD_HIST_COL = "MACDh_12_26_9"
_BB_LOWER_COL = "BBL_20_2.0_2.0"
_BB_UPPER_COL = "BBU_20_2.0_2.0"


def load_indicators(ticker: str, processed_dir: Path) -> pd.DataFrame | None:
    """Load the indicators Parquet for a single ticker.

    Args:
        ticker:        Ticker symbol.
        processed_dir: Directory containing ``{ticker}_indicators.parquet`` files.

    Returns:
        Indicators DataFrame (latest row used for screening), or ``None`` if missing.
    """
    src = processed_dir / f"{ticker}_indicators.parquet"
    if not src.exists():
        logger.warning("%s: indicators file not found — run Stage 2 first", ticker)
        return None
    return pd.read_parquet(src, engine="pyarrow")


def score_ta(ticker: str, df: pd.DataFrame, cfg: dict) -> dict | None:
    """Compute the timing-axis TA score (0-4) for the most recent bar.

    Scoring rules (each rule contributes +1 point):
    - RSI below oversold threshold  → potential upside
    - MACD histogram turning positive (latest > 0 and previous ≤ 0)
    - Close price near or below Bollinger lower band (close ≤ BB_lower × 1.01)
    - Average volume exceeds minimum threshold

    Args:
        ticker: Ticker symbol.
        df:     Full indicators DataFrame (at least 2 rows needed).
        cfg:    Full config dict.

    Returns:
        Dict with ta_score and individual signal flags, or ``None`` if
        required columns / rows are missing.
    """
    s_cfg = cfg["screen"]
    required = [_RSI_COL, _MACD_HIST_COL, _BB_LOWER_COL, "close", "volume"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        logger.warning("%s: missing columns %s — skipping", ticker, missing)
        return None
    if len(df) < 2:
        logger.warning("%s: not enough rows for scoring", ticker)
        return None

    latest = df.iloc[-1]
    prev = df.iloc[-2]

    rsi_signal = float(latest[_RSI_COL]) < s_cfg["rsi_oversold"]
    macd_signal = float(latest[_MACD_HIST_COL]) > 0 and float(prev[_MACD_HIST_COL]) <= 0
    bb_signal = float(latest["close"]) <= float(latest[_BB_LOWER_COL]) * 1.01
    vol_signal = df["volume"].tail(20).mean() >= s_cfg["min_avg_volume"]

    ta_score = sum([rsi_signal, macd_signal, bb_signal, vol_signal])

    return {
        "ta_score": ta_score,
        "rsi": round(float(latest[_RSI_COL]), 2),
        "rsi_signal": rsi_signal,
        "macd_hist": round(float(latest[_MACD_HIST_COL]), 4),
        "macd_signal": macd_signal,
        "close": round(float(latest["close"]), 2),
        "bb_lower": round(float(latest[_BB_LOWER_COL]), 2),
        "bb_signal": bb_signal,
        "vol_signal": vol_signal,
    }


def load_triple_count(ticker: str, processed_dir: Path) -> int:
    """Return the number of Stage-3 extracted triples for a ticker.

    Args:
        ticker:        Ticker symbol.
        processed_dir: Directory containing ``{ticker}.json`` extraction results.

    Returns:
        Triple count, or 0 if the file is missing/unreadable.
    """
    src = processed_dir / f"{ticker}.json"
    if not src.exists():
        return 0
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
        return len(data.get("triples", []))
    except Exception as exc:
        logger.warning("%s: failed to read triple count — %s", ticker, exc)
        return 0


def decide(graph_score: float, ta_score: int, cfg: dict) -> str:
    """Apply the 2-axis decision matrix.

    graph_score answers WHAT (does this belong on the watchlist at all),
    ta_score answers WHEN (is now a good entry). They are never summed —
    a strong TA setup on a ticker with no thematic/graph backing is still
    IGNORE, because the timing question doesn't matter without a "why".

    Args:
        graph_score: Discovery-axis score (0-5) from src.graph.query.
        ta_score:    Timing-axis score (0-4) from score_ta.
        cfg:         Full config dict (uses cfg["screen"] thresholds).

    Returns:
        One of ``"BUY"``, ``"WATCH"``, ``"IGNORE"``.
    """
    s_cfg = cfg["screen"]
    if graph_score < s_cfg["graph_score_buy_threshold"]:
        return "IGNORE"
    if ta_score >= s_cfg["ta_score_buy_threshold"]:
        return "BUY"
    return "WATCH"


def run() -> Path | None:
    """Screen all tickers on both axes and save a ranked candidate CSV.

    Returns:
        Path to the output CSV, or ``None`` if no tickers could be scored.
    """
    cfg = config.load()
    processed_dir: Path = config.path("processed")
    reports_dir: Path = config.path("reports")
    model_by_ticker: dict[str, str] = cfg["extract"]["model_by_ticker"]

    graph_factors: dict[str, TickerGraphFactors] = run_graph_factors()

    rows: list[dict] = []
    for ticker in config.tickers():
        try:
            gf = graph_factors.get(ticker)
            if gf is None:
                logger.warning("%s: no graph factors — skipping (run Stage 4 first)", ticker)
                continue

            df = load_indicators(ticker, processed_dir)
            ta = score_ta(ticker, df, cfg) if df is not None else None
            ta_score = ta["ta_score"] if ta is not None else 0

            extract_model = model_by_ticker.get(ticker, "unknown")
            confirmed_lite: list[str] = cfg["extract"].get("confirmed_lite_tickers", [])
            provisional = extract_model.endswith("lite") and ticker not in confirmed_lite

            rows.append({
                "ticker": ticker,
                "decision": decide(gf.graph_score, ta_score, cfg),
                "provisional": provisional,
                "graph_score": gf.graph_score,
                "hyperscaler_deal_score": gf.hyperscaler_deal_score,
                "hyperscaler_deal_names": ", ".join(gf.hyperscaler_deal_names),
                "named_hyperscaler_mention": gf.named_hyperscaler_mention,
                "named_hyperscaler_mention_names": ", ".join(gf.named_hyperscaler_mention_names),
                "cluster_score": gf.cluster_score,
                "cluster_names": ", ".join(gf.cluster_names),
                "ta_score": ta_score,
                "rsi": ta["rsi"] if ta else None,
                "rsi_signal": ta["rsi_signal"] if ta else None,
                "macd_signal": ta["macd_signal"] if ta else None,
                "bb_signal": ta["bb_signal"] if ta else None,
                "vol_signal": ta["vol_signal"] if ta else None,
                "total_score_ref": gf.graph_score + ta_score,
                "extract_model": extract_model,
                "n_triples": load_triple_count(ticker, processed_dir),
            })
        except Exception as exc:
            logger.error("%s: screening failed — %s", ticker, exc)
            continue

    if not rows:
        logger.warning("No tickers could be scored — check Stage 2/4 output")
        return None

    decision_order = {"BUY": 0, "WATCH": 1, "IGNORE": 2}
    candidates = pd.DataFrame(rows)
    candidates["_order"] = candidates["decision"].map(decision_order)
    candidates = candidates.sort_values(
        ["_order", "graph_score", "ta_score"], ascending=[True, False, False]
    ).drop(columns="_order")

    dest = reports_dir / "candidates.csv"
    candidates.to_csv(dest, index=False)
    logger.info("Screening complete: %d candidates → %s", len(candidates), dest)
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
