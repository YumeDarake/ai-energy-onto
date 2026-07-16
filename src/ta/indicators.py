"""Stage 2: Compute technical indicators (RSI, MACD, Bollinger Bands) via pandas-ta."""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd
import pandas_ta as ta

from src import config

logger = logging.getLogger(__name__)


def load_price(ticker: str, price_dir: Path) -> pd.DataFrame | None:
    """Load raw price Parquet for a single ticker.

    Args:
        ticker:    Ticker symbol.
        price_dir: Directory containing ``{ticker}.parquet`` files.

    Returns:
        OHLCV DataFrame, or ``None`` if the file does not exist.
    """
    src = price_dir / f"{ticker}.parquet"
    if not src.exists():
        logger.warning("%s: price file not found at %s", ticker, src)
        return None
    return pd.read_parquet(src, engine="pyarrow")


def compute_indicators(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Add RSI, MACD, and Bollinger Band columns to a price DataFrame.

    Args:
        df:  OHLCV DataFrame with a ``close`` column.
        cfg: ``ta`` section of config.yaml.

    Returns:
        Original DataFrame extended with indicator columns.
    """
    ta_cfg = cfg["ta"]

    df.ta.rsi(length=ta_cfg["rsi_period"], append=True)
    df.ta.macd(
        fast=ta_cfg["macd_fast"],
        slow=ta_cfg["macd_slow"],
        signal=ta_cfg["macd_signal"],
        append=True,
    )
    df.ta.bbands(
        length=ta_cfg["bbands_period"],
        std=ta_cfg["bbands_std"],
        append=True,
    )

    df.dropna(inplace=True)
    return df


def save_indicators(df: pd.DataFrame, ticker: str, out_dir: Path) -> Path:
    """Persist indicator DataFrame to Parquet.

    Args:
        df:      DataFrame with price + indicator columns.
        ticker:  Ticker symbol used as filename stem.
        out_dir: Output directory.

    Returns:
        Path to the written Parquet file.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{ticker}_indicators.parquet"
    df.to_parquet(dest, engine="pyarrow")
    logger.info("%s: saved indicators (%d rows, %d cols) → %s", ticker, len(df), len(df.columns), dest)
    return dest


def run() -> dict[str, Path]:
    """Compute and save technical indicators for all configured tickers.

    Returns:
        Mapping of ticker → saved Parquet path for successful computations.
    """
    cfg = config.load()
    price_dir: Path = config.path("raw_price")
    out_dir: Path = config.path("processed")

    results: dict[str, Path] = {}
    for ticker in config.tickers():
        try:
            df = load_price(ticker, price_dir)
            if df is None:
                continue
            df = compute_indicators(df, cfg)
            results[ticker] = save_indicators(df, ticker, out_dir)
        except Exception as exc:
            logger.error("%s: indicator computation failed — %s", ticker, exc)

    logger.info("TA complete: %d/%d succeeded", len(results), len(config.tickers()))
    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
