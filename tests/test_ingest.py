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


class TestSaveFilingText:
    def test_default_suffix_matches_legacy_filename(self):
        filing = {"accession": "0001234-26-000099", "form": "6-K"}
        with tempfile.TemporaryDirectory() as tmp:
            dest = edgar.save_filing_text("CCJ", filing, "body text", Path(tmp), max_chars=1000)
        assert dest.name == "6-K_0001234-26-000099.txt"

    def test_exhibit_suffix_produces_distinct_filename(self):
        filing = {"accession": "0001234-26-000099", "form": "6-K"}
        with tempfile.TemporaryDirectory() as tmp:
            dest = edgar.save_filing_text(
                "CCJ", filing, "exhibit text", Path(tmp), max_chars=1000, suffix="_ex1"
            )
        assert dest.name == "6-K_0001234-26-000099_ex1.txt"


class TestFetchExhibitUrls:
    def _mock_index_response(self, names: list[str]) -> MagicMock:
        resp = MagicMock()
        resp.json.return_value = {"directory": {"item": [{"name": n} for n in names]}}
        resp.raise_for_status.return_value = None
        return resp

    def test_excludes_primary_doc_and_index_and_images(self):
        names = [
            "0001234-26-000099-index.html",
            "0001234-26-000099.txt",
            "d123d6k.htm",          # primary doc — excluded
            "d123dex991.htm",       # real exhibit — kept
            "g123chart.jpg",        # image — excluded
        ]
        with patch("src.ingest.edgar.requests.get", return_value=self._mock_index_response(names)):
            urls = edgar.fetch_exhibit_urls("0001009001", "0001234-26-000099", "d123d6k.htm", max_exhibits=5)
        assert len(urls) == 1
        assert urls[0].endswith("d123dex991.htm")

    def test_finds_pdf_exhibit(self):
        names = ["d123d6k.htm", "d123dex991.pdf"]
        with patch("src.ingest.edgar.requests.get", return_value=self._mock_index_response(names)):
            urls = edgar.fetch_exhibit_urls("0001009001", "0001234-26-000099", "d123d6k.htm", max_exhibits=5)
        assert urls[0].endswith(".pdf")

    def test_respects_max_exhibits_cap(self):
        names = ["d123d6k.htm", "a-ex1.htm", "b-ex2.htm", "c-ex3.htm"]
        with patch("src.ingest.edgar.requests.get", return_value=self._mock_index_response(names)):
            urls = edgar.fetch_exhibit_urls("0001009001", "0001234-26-000099", "d123d6k.htm", max_exhibits=2)
        assert len(urls) == 2

    def test_returns_empty_list_on_fetch_failure(self):
        with patch("src.ingest.edgar.requests.get", side_effect=RuntimeError("network error")):
            urls = edgar.fetch_exhibit_urls("0001009001", "0001234-26-000099", "d123d6k.htm", max_exhibits=5)
        assert urls == []


class TestFetchFilingTextPdf:
    def test_pdf_content_type_routes_to_pdf_extraction(self):
        resp = MagicMock()
        resp.headers = {"content-type": "application/pdf"}
        resp.content = b"%PDF-fake-bytes"
        resp.raise_for_status.return_value = None
        with patch("src.ingest.edgar.requests.get", return_value=resp), \
             patch("src.ingest.edgar._extract_pdf_text", return_value="extracted pdf text") as mock_extract:
            result = edgar.fetch_filing_text("https://sec.gov/fake/ex991.pdf")
        mock_extract.assert_called_once_with(b"%PDF-fake-bytes")
        assert result == "extracted pdf text"

    def test_pdf_url_suffix_routes_to_pdf_extraction_even_without_content_type(self):
        resp = MagicMock()
        resp.headers = {"content-type": ""}
        resp.content = b"%PDF-fake-bytes"
        resp.raise_for_status.return_value = None
        with patch("src.ingest.edgar.requests.get", return_value=resp), \
             patch("src.ingest.edgar._extract_pdf_text", return_value="extracted pdf text") as mock_extract:
            result = edgar.fetch_filing_text("https://sec.gov/fake/EX991.PDF")
        mock_extract.assert_called_once()
        assert result == "extracted pdf text"

    def test_html_still_stripped_not_routed_to_pdf(self):
        resp = MagicMock()
        resp.headers = {"content-type": "text/html"}
        resp.text = "<p>Hello <b>world</b></p>"
        resp.raise_for_status.return_value = None
        with patch("src.ingest.edgar.requests.get", return_value=resp):
            result = edgar.fetch_filing_text("https://sec.gov/fake/doc.htm")
        assert result == "Hello world"
