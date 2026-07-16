"""Stage 5: Multi-factor screening to rank investment candidates."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

from src import config

logger = logging.getLogger(__name__)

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


def score_ticker(ticker: str, df: pd.DataFrame, cfg: dict) -> dict | None:
    """Compute a screening score for the most recent bar of a ticker.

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
        Dict with ticker, score (0-4), and individual signal flags, or ``None``
        if required columns are missing.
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

    score = sum([rsi_signal, macd_signal, bb_signal, vol_signal])

    return {
        "ticker": ticker,
        "score": score,
        "rsi": round(float(latest[_RSI_COL]), 2),
        "rsi_signal": rsi_signal,
        "macd_hist": round(float(latest[_MACD_HIST_COL]), 4),
        "macd_signal": macd_signal,
        "close": round(float(latest["close"]), 2),
        "bb_lower": round(float(latest[_BB_LOWER_COL]), 2),
        "bb_signal": bb_signal,
        "vol_signal": vol_signal,
    }


def run() -> Path | None:
    """Screen all tickers and save a ranked candidate CSV.

    Returns:
        Path to the output CSV, or ``None`` if no tickers could be scored.
    """
    cfg = config.load()
    processed_dir: Path = config.path("processed")
    reports_dir: Path = config.path("reports")

    rows: list[dict] = []
    for ticker in config.tickers():
        try:
            df = load_indicators(ticker, processed_dir)
            if df is None:
                continue
            result = score_ticker(ticker, df, cfg)
            if result is not None:
                rows.append(result)
        except Exception as exc:
            logger.error("%s: screening failed — %s", ticker, exc)

    if not rows:
        logger.warning("No tickers could be scored — check Stage 2 output")
        return None

    candidates = pd.DataFrame(rows).sort_values("score", ascending=False)
    dest = reports_dir / "candidates.csv"
    candidates.to_csv(dest, index=False)
    logger.info("Screening complete: %d candidates → %s", len(candidates), dest)
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
