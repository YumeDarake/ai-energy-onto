"""Stage 6: Render the Stage-5 screening decision into a Markdown report.

All BUY/WATCH/IGNORE judgment happens in ``src.screen.screener`` (2-axis
graph_score x ta_score matrix). This module does no scoring of its own —
it only reads the ``decision`` column screener already computed and
explains *why* each ticker landed there.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
import logging

import pandas as pd

from src import config

logger = logging.getLogger(__name__)

_DECISION_ORDER = {"BUY": 0, "WATCH": 1, "IGNORE": 2}


def _evidence_text(row: pd.Series) -> str:
    """Build a short evidence string explaining a ticker's decision.

    Args:
        row: One row of the candidates DataFrame.

    Returns:
        Semicolon-joined evidence covering hyperscaler deals, thematic
        clusters, and which TA sub-signals fired.
    """
    parts: list[str] = []

    deal_names = row.get("hyperscaler_deal_names")
    if isinstance(deal_names, str) and deal_names:
        parts.append(f"하이퍼스케일러: {deal_names}")

    cluster_names = row.get("cluster_names")
    if isinstance(cluster_names, str) and cluster_names:
        parts.append(f"클러스터: {cluster_names}")

    ta_flags = []
    if row.get("rsi_signal"):
        ta_flags.append("RSI↓")
    if row.get("macd_signal"):
        ta_flags.append("MACD↑")
    if row.get("bb_signal"):
        ta_flags.append("BB↓")
    if row.get("vol_signal"):
        ta_flags.append("Vol✓")
    if ta_flags:
        parts.append(f"TA: {', '.join(ta_flags)}")

    return "; ".join(parts) if parts else "—"


def build_report(candidates: pd.DataFrame) -> str:
    """Render a Markdown report from the Stage-5 candidates DataFrame.

    Args:
        candidates: DataFrame produced by Stage 5 — must include ``ticker``,
                    ``decision``, ``graph_score``, ``ta_score``,
                    ``extract_model``, ``n_triples``, ``provisional``.

    Returns:
        Markdown-formatted report string.
    """
    today = date.today().isoformat()
    lines: list[str] = [
        "# AI × Energy — 스크리닝 리포트",
        f"**생성일:** {today}  ",
        f"**대상 종목:** {', '.join(config.tickers())}",
        "",
        "판정은 2축 매트릭스로 결정됩니다: **graph_score**(발굴 축, 이 종목이 테마에 "
        "속하는가)와 **ta_score**(타이밍 축, 지금이 진입 시점인가)를 합산하지 않고 "
        "그대로 봅니다 — graph_score가 낮으면 TA가 아무리 좋아도 IGNORE.",
        "",
        "## 판정 요약",
        "",
        "| 티커 | 판정 | graph | ta | 근거 | 추출모델 | 트리플수 |",
        "|------|------|:---:|:--:|------|----------|:---:|",
    ]

    candidates = candidates.copy()
    candidates["_order"] = candidates["decision"].map(_DECISION_ORDER)
    candidates = candidates.sort_values(
        ["_order", "graph_score", "ta_score"], ascending=[True, False, False]
    )

    for _, row in candidates.iterrows():
        model_label = str(row["extract_model"])
        if bool(row.get("provisional")):
            model_label += " (잠정)"
        lines.append(
            f"| {row['ticker']} "
            f"| **{row['decision']}** "
            f"| {row['graph_score']:.0f} "
            f"| {row['ta_score']:.0f} "
            f"| {_evidence_text(row)} "
            f"| {model_label} "
            f"| {int(row['n_triples'])} |"
        )

    buy_tickers = candidates[candidates["decision"] == "BUY"]["ticker"].tolist()
    watch_tickers = candidates[candidates["decision"] == "WATCH"]["ticker"].tolist()
    provisional = candidates[candidates["provisional"]]
    empty_tickers = provisional[provisional["n_triples"] == 0]["ticker"].tolist()
    sparse_tickers = provisional[provisional["n_triples"] > 0]["ticker"].tolist()

    lines += [
        "",
        "## 판정 기준",
        "- **BUY**   : graph_score ≥ 기준 & ta_score ≥ 기준 (테마 소속 + 진입 타이밍 모두 충족)",
        "- **WATCH** : graph_score ≥ 기준이지만 ta_score 미달 (테마는 맞지만 아직 진입 시점 아님)",
        "- **IGNORE**: graph_score 미달 (테마 소속 자체가 약함 — TA와 무관하게 후순위)",
        "",
    ]
    if buy_tickers:
        lines.append(f"## 매수 후보: {', '.join(buy_tickers)}")
    else:
        lines.append(f"## 매수 후보: 현재 없음 (WATCH 모니터링: {', '.join(watch_tickers) or '없음'})")

    if empty_tickers:
        lines += [
            "",
            f"## ⚠ 그래프 데이터 없음(재추출 대기): {', '.join(empty_tickers)}",
            "트리플 0개 — graph_score=0/IGNORE는 \"테마 확인됨: 약함\"이 아니라 "
            "\"아직 확인 안 됨\"입니다. flash 재추출 전까지 이 종목들의 판정은 무의미합니다.",
        ]
    if sparse_tickers:
        lines += [
            "",
            f"## ⚠ 잠정 판정 종목(flash-lite, 저품질 우려): {', '.join(sparse_tickers)}",
            "낮은 graph_score가 \"진짜 테마 약함\"인지 \"추출 누락\"인지 "
            "재추출 전까지는 확정할 수 없습니다.",
        ]

    return "\n".join(lines) + "\n"


def run() -> Path | None:
    """Load Stage-5 candidates and write a Markdown decision report.

    Returns:
        Path to the written report, or ``None`` if the candidates file is missing.
    """
    reports_dir: Path = config.path("reports")
    candidates_csv = reports_dir / "candidates.csv"

    if not candidates_csv.exists():
        logger.error("candidates.csv not found — run Stage 5 first")
        return None

    try:
        candidates = pd.read_csv(candidates_csv)
    except Exception as exc:
        logger.error("Failed to load candidates.csv: %s", exc)
        return None

    report_md = build_report(candidates)

    today = date.today().isoformat()
    dest = reports_dir / f"report_{today}.md"
    dest.write_text(report_md, encoding="utf-8")
    logger.info("Report written -> %s", dest)
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
