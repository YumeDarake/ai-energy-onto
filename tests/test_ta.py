"""Tests for Stage 2: technical indicator computation."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.ta.indicators import compute_indicators, load_price, save_indicators

_MOCK_CFG = {
    "ta": {
        "rsi_period": 14,
        "macd_fast": 12,
        "macd_slow": 26,
        "macd_signal": 9,
        "bbands_period": 20,
        "bbands_std": 2.0,
    }
}


def _make_price_df(n: int = 60) -> pd.DataFrame:
    """Generate a synthetic OHLCV DataFrame with n rows."""
    rng = np.random.default_rng(42)
    closes = 100 + np.cumsum(rng.normal(0, 1, n))
    return pd.DataFrame(
        {
            "open": closes * 0.99,
            "high": closes * 1.01,
            "low": closes * 0.98,
            "close": closes,
            "volume": rng.integers(500_000, 2_000_000, n).astype(float),
        },
        index=pd.date_range("2023-01-01", periods=n, freq="B"),
    )


class TestComputeIndicators:
    def test_rsi_column_present(self):
        df = _make_price_df()
        result = compute_indicators(df.copy(), _MOCK_CFG)
        assert any("RSI" in c for c in result.columns)

    def test_macd_columns_present(self):
        df = _make_price_df()
        result = compute_indicators(df.copy(), _MOCK_CFG)
        assert any("MACD" in c for c in result.columns)

    def test_bbands_columns_present(self):
        df = _make_price_df()
        result = compute_indicators(df.copy(), _MOCK_CFG)
        assert any("BBL" in c for c in result.columns)

    def test_no_nan_after_dropna(self):
        df = _make_price_df(n=80)
        result = compute_indicators(df.copy(), _MOCK_CFG)
        assert not result.isnull().any().any()

    def test_sufficient_rows_remain(self):
        """After dropping NaN warm-up rows there should still be data."""
        df = _make_price_df(n=80)
        result = compute_indicators(df.copy(), _MOCK_CFG)
        assert len(result) > 0


class TestLoadPrice:
    def test_returns_none_for_missing_file(self):
        result = load_price("NOTEXIST", Path("/tmp"))
        assert result is None

    def test_loads_parquet(self):
        df = _make_price_df()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "CEG.parquet"
            df.to_parquet(path)
            result = load_price("CEG", Path(tmp))
        assert result is not None
        assert "close" in result.columns


class TestSaveIndicators:
    def test_writes_parquet(self):
        df = _make_price_df()
        df = compute_indicators(df, _MOCK_CFG)
        with tempfile.TemporaryDirectory() as tmp:
            dest = save_indicators(df, "CEG", Path(tmp))
            assert dest.exists()
            loaded = pd.read_parquet(dest)
        assert len(loaded) == len(df)
