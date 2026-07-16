"""Tests for Stage 5: screener + graph factors, and Stage 6: report rendering."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from src.decide.signal import build_report
from src.graph.query import _cluster_factors, _hyperscaler_factors, run as run_graph_factors
from src.screen.screener import decide, score_ta

_MOCK_SCREEN_CFG = {
    "screen": {
        "rsi_oversold": 35,
        "rsi_overbought": 70,
        "min_avg_volume": 500_000,
        "hyperscaler_whitelist": ["Microsoft", "Meta Platforms", "Amazon Web Services"],
        "hyperscaler_deal_relations": ["PARTNERS_WITH", "SUPPLIES_TO", "HAS_CATALYST"],
        "hyperscaler_deal_cap": 2,
        "named_hyperscaler_mention_weight": 0.3,
        "cluster_keywords": {
            "nuclear": ["nuclear"],
            "smr": ["small modular reactor", "smr"],
            "datacenter_ai": ["artificial intelligence", "data center", "hyperscale"],
        },
        "cluster_score_cap": 3,
        "graph_score_buy_threshold": 3,
        "ta_score_buy_threshold": 2,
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


class TestScoreTa:
    def test_perfect_score(self):
        df = _make_indicators_df(
            rsi=30, macd_hist_prev=-0.1, macd_hist_now=0.1,
            close=95, bb_lower=100, volume=1_000_000,
        )
        result = score_ta("CEG", df, _MOCK_SCREEN_CFG)
        assert result is not None
        assert result["ta_score"] == 4

    def test_zero_score(self):
        df = _make_indicators_df(
            rsi=65, macd_hist_prev=0.2, macd_hist_now=0.15,
            close=120, bb_lower=100, volume=100,
        )
        result = score_ta("CEG", df, _MOCK_SCREEN_CFG)
        assert result is not None
        assert result["ta_score"] == 0

    def test_missing_column_returns_none(self):
        df = _make_indicators_df()
        df = df.drop(columns=["RSI_14"])
        result = score_ta("CEG", df, _MOCK_SCREEN_CFG)
        assert result is None

    def test_ticker_isolation(self):
        """Failure on one ticker must not raise or abort others."""
        good_df = _make_indicators_df(rsi=30)
        bad_df = _make_indicators_df().drop(columns=["RSI_14"])

        results = []
        for ticker, df in [("CEG", good_df), ("FAIL", bad_df), ("VST", good_df)]:
            results.append(score_ta(ticker, df, _MOCK_SCREEN_CFG))

        assert results[0] is not None
        assert results[1] is None
        assert results[2] is not None


class TestDecide:
    def test_buy_needs_both_axes_high(self):
        assert decide(graph_score=5, ta_score=3, cfg=_MOCK_SCREEN_CFG) == "BUY"

    def test_watch_when_graph_high_ta_low(self):
        assert decide(graph_score=3, ta_score=1, cfg=_MOCK_SCREEN_CFG) == "WATCH"

    def test_ignore_when_graph_low_even_if_ta_high(self):
        """Strong TA setup on a thematically weak ticker is still IGNORE."""
        assert decide(graph_score=1, ta_score=4, cfg=_MOCK_SCREEN_CFG) == "IGNORE"

    def test_boundary_graph_score_equals_threshold(self):
        assert decide(graph_score=3, ta_score=2, cfg=_MOCK_SCREEN_CFG) == "BUY"


class _FakeSession:
    """Stub Neo4j session — dispatches on distinguishing substrings in the Cypher text."""

    def __init__(self, deal_names: list[str], all_mention_names: list[str], sector_tech_names: list[str]):
        self._deal_names = deal_names
        self._all_mention_names = all_mention_names
        self._sector_tech_names = sector_tech_names

    def run(self, query: str, **kwargs):
        if "type(r) IN $rel_types" in query:
            return [{"name": n} for n in self._deal_names]
        if "h.name IN $whitelist" in query:
            return [{"name": n} for n in self._all_mention_names]
        if "s:Sector OR s:Technology" in query:
            return [{"name": n} for n in self._sector_tech_names]
        raise AssertionError(f"unexpected query in fake session: {query}")


class TestHyperscalerFactors:
    def test_deal_relation_scores_and_excludes_mention_only(self):
        session = _FakeSession(
            deal_names=["Meta Platforms", "Microsoft"],
            all_mention_names=["Meta Platforms", "Microsoft", "Amazon Web Services"],
            sector_tech_names=[],
        )
        deal_score, deal_names, mention_score, mention_names = _hyperscaler_factors(
            session, "CEG", _MOCK_SCREEN_CFG
        )
        assert deal_score == 2
        assert deal_names == ["Meta Platforms", "Microsoft"]
        assert mention_score == 0.3
        assert mention_names == ["Amazon Web Services"]

    def test_deal_score_capped(self):
        session = _FakeSession(
            deal_names=["Meta Platforms", "Microsoft", "Amazon Web Services"],
            all_mention_names=["Meta Platforms", "Microsoft", "Amazon Web Services"],
            sector_tech_names=[],
        )
        deal_score, _, mention_score, _ = _hyperscaler_factors(session, "VST", _MOCK_SCREEN_CFG)
        assert deal_score == 2  # capped at hyperscaler_deal_cap
        assert mention_score == 0.0  # nothing left outside the deal set

    def test_no_hyperscaler_connection(self):
        session = _FakeSession(deal_names=[], all_mention_names=[], sector_tech_names=[])
        deal_score, deal_names, mention_score, mention_names = _hyperscaler_factors(
            session, "ETN", _MOCK_SCREEN_CFG
        )
        assert deal_score == 0
        assert deal_names == []
        assert mention_score == 0.0
        assert mention_names == []


class TestClusterFactors:
    def test_matches_multiple_clusters(self):
        session = _FakeSession(
            deal_names=[], all_mention_names=[],
            sector_tech_names=["nuclear power", "small modular reactor", "data center"],
        )
        cluster_score, matched = _cluster_factors(session, "OKLO", _MOCK_SCREEN_CFG)
        assert cluster_score == 3
        assert set(matched) == {"nuclear", "smr", "datacenter_ai"}

    def test_cluster_score_capped(self):
        session = _FakeSession(
            deal_names=[], all_mention_names=[],
            sector_tech_names=["nuclear", "smr", "artificial intelligence", "hyperscale"],
        )
        cluster_score, matched = _cluster_factors(session, "VST", _MOCK_SCREEN_CFG)
        assert cluster_score == 3  # capped even though 3 themes matched via 4 keywords
        assert len(matched) == 3

    def test_no_matching_sector(self):
        session = _FakeSession(deal_names=[], all_mention_names=[], sector_tech_names=["retail energy"])
        cluster_score, matched = _cluster_factors(session, "CCJ", _MOCK_SCREEN_CFG)
        assert cluster_score == 0
        assert matched == []


class TestGraphFactorsTickerIsolation:
    def test_one_ticker_failure_does_not_abort_others(self):
        """A Neo4j error on one ticker must be logged and skipped, not raised."""

        class _RaisingSession(_FakeSession):
            def run(self, query: str, **kwargs):
                if kwargs.get("ticker") == "FAIL":
                    raise RuntimeError("boom")
                return super().run(query, **kwargs)

        class _FakeDriver:
            def session(self):
                return self

            def __enter__(self):
                return _RaisingSession(
                    deal_names=["Meta Platforms"],
                    all_mention_names=["Meta Platforms"],
                    sector_tech_names=["nuclear"],
                )

            def __exit__(self, *args):
                return False

            def close(self):
                pass

        cfg = dict(_MOCK_SCREEN_CFG)
        with patch("src.graph.query.config.load", return_value=cfg), \
             patch("src.graph.query.connect", return_value=_FakeDriver()):
            results = run_graph_factors(tickers_subset=["CEG", "FAIL", "VST"])

        assert "CEG" in results
        assert "VST" in results
        assert "FAIL" not in results


class TestBuildReport:
    def _make_candidates(self) -> pd.DataFrame:
        return pd.DataFrame([
            {
                "ticker": "VST", "decision": "WATCH", "provisional": False,
                "graph_score": 5, "ta_score": 1,
                "hyperscaler_deal_names": "Amazon Web Services, Meta Platforms",
                "cluster_names": "nuclear, datacenter_ai",
                "rsi_signal": False, "macd_signal": False, "bb_signal": False, "vol_signal": True,
                "extract_model": "gemini-2.5-flash", "n_triples": 626,
            },
            {
                "ticker": "ETN", "decision": "IGNORE", "provisional": True,
                "graph_score": 1, "ta_score": 1,
                "hyperscaler_deal_names": "",
                "cluster_names": "datacenter_ai",
                "rsi_signal": False, "macd_signal": False, "bb_signal": False, "vol_signal": True,
                "extract_model": "gemini-2.5-flash-lite", "n_triples": 97,
            },
        ])

    def test_report_contains_ticker_and_decision(self):
        report = build_report(self._make_candidates())
        assert "VST" in report
        assert "WATCH" in report
        assert "IGNORE" in report

    def test_report_is_markdown(self):
        report = build_report(self._make_candidates())
        assert report.startswith("#")

    def test_report_flags_provisional_tickers(self):
        report = build_report(self._make_candidates())
        assert "잠정" in report
        assert "ETN" in report.split("⚠ 잠정 판정 종목(flash-lite, 저품질 우려):")[1].splitlines()[0]

    def test_report_flags_empty_graph_data_separately(self):
        candidates = self._make_candidates()
        candidates.loc[candidates["ticker"] == "ETN", "n_triples"] = 0
        report = build_report(candidates)
        assert "그래프 데이터 없음(재추출 대기)" in report
        assert "ETN" in report.split("그래프 데이터 없음(재추출 대기):")[1].splitlines()[0]

    def test_report_shows_evidence(self):
        report = build_report(self._make_candidates())
        assert "Meta Platforms" in report
        assert "nuclear" in report
