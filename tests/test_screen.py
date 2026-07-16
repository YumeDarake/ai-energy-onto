"""Tests for Stage 5: screener and Stage 6: signal generation."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.screen.screener import score_ticker
from src.decide.signal import build_report, classify_signal

_MOCK_CFG = {
    "screen": {
        "rsi_oversold": 35,
        "rsi_overbought": 70,
        "min_avg_volume": 500_000,
    }
}


def _make_indicators_df(
    rsi: float = 30.0,
    macd_hist_prev: float = -0.1,
    macd_hist_now: float = 0.1,
    close: float = 95.0,
    bb_lower: float = 100.0,
    volume: float = 1_000_000.0,
) -> pd.DataFrame:
    """Build a minimal two-row indicators DataFrame for scoring tests."""
    cols = {
        "RSI_14": [rsi, rsi],
        "MACDh_12_26_9": [macd_hist_prev, macd_hist_now],
        "BBL_20_2.0_2.0": [bb_lower, bb_lower],
        "BBU_20_2.0_2.0": [bb_lower + 20, bb_lower + 20],
        "close": [close, close],
        "volume": [volume, volume],
    }
    return pd.DataFrame(cols, index=pd.date_range("2024-01-01", periods=2, freq="B"))


class TestScoreTicker:
    def test_perfect_score(self):
        df = _make_indicators_df(
            rsi=30, macd_hist_prev=-0.1, macd_hist_now=0.1,
            close=95, bb_lower=100, volume=1_000_000,
        )
        result = score_ticker("CEG", df, _MOCK_CFG)
        assert result is not None
        assert result["score"] == 4

    def test_zero_score(self):
        df = _make_indicators_df(
            rsi=65, macd_hist_prev=0.2, macd_hist_now=0.15,
            close=120, bb_lower=100, volume=100,
        )
        result = score_ticker("CEG", df, _MOCK_CFG)
        assert result is not None
        assert result["score"] == 0

    def test_missing_column_returns_none(self):
        df = _make_indicators_df()
        df = df.drop(columns=["RSI_14"])
        result = score_ticker("CEG", df, _MOCK_CFG)
        assert result is None

    def test_ticker_isolation(self):
        """Failure on one ticker must not raise or abort others."""
        good_df = _make_indicators_df(rsi=30)
        bad_df = _make_indicators_df().drop(columns=["RSI_14"])

        results = []
        for ticker, df in [("CEG", good_df), ("FAIL", bad_df), ("VST", good_df)]:
            results.append(score_ticker(ticker, df, _MOCK_CFG))

        assert results[0] is not None
        assert results[1] is None
        assert results[2] is not None


class TestClassifySignal:
    def test_buy(self):
        assert classify_signal(3) == "BUY"
        assert classify_signal(4) == "BUY"

    def test_watch(self):
        assert classify_signal(2) == "WATCH"

    def test_hold(self):
        assert classify_signal(0) == "HOLD"
        assert classify_signal(1) == "HOLD"


class TestBuildReport:
    def _make_candidates(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"ticker": "CEG", "score": 4, "rsi": 29.5, "close": 95.0, "bb_lower": 98.0,
             "rsi_signal": True, "macd_signal": True, "bb_signal": True, "vol_signal": True},
            {"ticker": "VST", "score": 1, "rsi": 60.0, "close": 110.0, "bb_lower": 98.0,
             "rsi_signal": False, "macd_signal": False, "bb_signal": False, "vol_signal": True},
        ])

    def test_report_contains_ticker(self):
        report = build_report(self._make_candidates())
        assert "CEG" in report
        assert "VST" in report

    def test_report_contains_buy(self):
        report = build_report(self._make_candidates())
        assert "BUY" in report

    def test_report_is_markdown(self):
        report = build_report(self._make_candidates())
        assert report.startswith("#")
