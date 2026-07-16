"""Tests for Stage 1: price and EDGAR ingest modules."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.ingest import edgar, price


# ---------------------------------------------------------------------------
# price.py
# ---------------------------------------------------------------------------

class TestFetchTicker:
    def test_returns_dataframe_on_success(self):
        mock_df = pd.DataFrame(
            {"open": [100.0], "high": [105.0], "low": [99.0], "close": [103.0], "volume": [1_000_000]},
            index=pd.to_datetime(["2024-01-01"]),
        )
        with patch("src.ingest.price.yf.download", return_value=mock_df):
            result = price.fetch_ticker("CEG", "2y", "1d")
        assert result is not None
        assert "close" in result.columns

    def test_returns_none_on_empty_dataframe(self):
        with patch("src.ingest.price.yf.download", return_value=pd.DataFrame()):
            result = price.fetch_ticker("FAKE", "2y", "1d")
        assert result is None

    def test_returns_none_on_exception(self):
        with patch("src.ingest.price.yf.download", side_effect=RuntimeError("network error")):
            result = price.fetch_ticker("CEG", "2y", "1d")
        assert result is None

    def test_other_tickers_unaffected_when_one_fails(self):
        """Ticker-level isolation: one failure must not prevent others from running."""
        good_df = pd.DataFrame(
            {"open": [10.0], "high": [11.0], "low": [9.0], "close": [10.5], "volume": [500_000]},
            index=pd.to_datetime(["2024-01-01"]),
        )

        def side_effect(ticker, **_):
            if ticker == "FAIL":
                raise ValueError("simulated failure")
            return good_df

        with patch("src.ingest.price.yf.download", side_effect=side_effect):
            results = [price.fetch_ticker(t, "2y", "1d") for t in ["CEG", "FAIL", "VST"]]

        assert results[0] is not None
        assert results[1] is None
        assert results[2] is not None


class TestSaveTicker:
    def test_writes_parquet(self):
        df = pd.DataFrame(
            {"close": [100.0]},
            index=pd.to_datetime(["2024-01-01"]),
        )
        with tempfile.TemporaryDirectory() as tmp:
            dest = price.save_ticker(df, "CEG", Path(tmp))
        assert dest.suffix == ".parquet"


# ---------------------------------------------------------------------------
# edgar.py
# ---------------------------------------------------------------------------

class TestFilterFilings:
    def _make_submissions(self, forms: list[str]) -> dict:
        n = len(forms)
        return {
            "filings": {
                "recent": {
                    "form": forms,
                    "accessionNumber": [f"0001234-24-{i:06d}" for i in range(n)],
                    "filingDate": ["2024-01-01"] * n,
                    "primaryDocument": [f"doc{i}.htm" for i in range(n)],
                }
            }
        }

    def test_filters_to_requested_forms(self):
        subs = self._make_submissions(["10-K", "8-K", "DEF 14A", "10-Q"])
        result = edgar.filter_filings(subs, ["10-K", "10-Q"])
        assert len(result) == 2
        assert all(r["form"] in {"10-K", "10-Q"} for r in result)

    def test_returns_empty_when_no_match(self):
        subs = self._make_submissions(["DEF 14A"])
        result = edgar.filter_filings(subs, ["10-K"])
        assert result == []


class TestSaveFilings:
    def test_writes_json(self):
        filings = [{"accession": "0001-24-000001", "form": "10-K", "filed": "2024-01-01", "primaryDocument": "a.htm"}]
        with tempfile.TemporaryDirectory() as tmp:
            dest = edgar.save_filings("CEG", filings, Path(tmp))
            assert dest.exists()
            loaded = json.loads(dest.read_text())
        assert loaded == filings
