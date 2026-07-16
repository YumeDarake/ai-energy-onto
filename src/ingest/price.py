"""Stage 1-A: Download daily OHLCV price data via yfinance."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import yfinance as yf

from src import config

logger = logging.getLogger(__name__)


def fetch_ticker(ticker: str, period: str, interval: str) -> pd.DataFrame | None:
    """Download OHLCV data for a single ticker.

    Args:
        ticker:   Ticker symbol (e.g. ``"CEG"``).
        period:   yfinance period string (e.g. ``"2y"``).
        interval: yfinance interval string (e.g. ``"1d"``).

    Returns:
        DataFrame with DatetimeIndex and OHLCV columns, or ``None`` on failure.
    """
    try:
        df: pd.DataFrame = yf.download(
            ticker,
            period=period,
            interval=interval,
            auto_adjust=True,
            progress=False,
        )
        if df.empty:
            logger.warning("%s: yfinance returned empty data", ticker)
            return None
        df.index = pd.to_datetime(df.index)
        # yfinance ≥0.2 returns MultiIndex columns ('Close', 'CEG') for single tickers
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [col[0].lower() for col in df.columns]
        else:
            df.columns = [c.lower() for c in df.columns]
        return df
    except Exception as exc:
        logger.error("%s: price download failed — %s", ticker, exc)
        return None


def save_ticker(df: pd.DataFrame, ticker: str, out_dir: Path) -> Path:
    """Persist a price DataFrame to Parquet.

    Args:
        df:      Price DataFrame to save.
        ticker:  Ticker symbol used as filename stem.
        out_dir: Directory in which to write the file.

    Returns:
        Path to the written Parquet file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{ticker}.parquet"
    df.to_parquet(dest, engine="pyarrow")
    logger.info("%s: saved %d rows → %s", ticker, len(df), dest)
    return dest


def run() -> dict[str, Path]:
    """Fetch and save price data for all configured tickers.

    Returns:
        Mapping of ticker → saved Parquet path for successful downloads.
    """
    cfg = config.load()
    period: str = cfg["ingest"]["price_period"]
    interval: str = cfg["ingest"]["price_interval"]
    out_dir: Path = config.path("raw_price")

    results: dict[str, Path] = {}
    for ticker in config.tickers():
        df = fetch_ticker(ticker, period, interval)
        if df is not None:
            results[ticker] = save_ticker(df, ticker, out_dir)

    logger.info("price ingest complete: %d/%d succeeded", len(results), len(config.tickers()))
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
