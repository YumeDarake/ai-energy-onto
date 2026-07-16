"""Stage 6: Generate buy-timing signals and write a Markdown report."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import pandas as pd

from src import config

logger = logging.getLogger(__name__)

_MIN_SCORE_BUY = 3   # minimum screening score to emit a BUY signal
_MIN_SCORE_WATCH = 2  # minimum score to emit a WATCH signal


def classify_signal(score: int) -> str:
    """Map a numeric screening score to a trading signal label.

    Args:
        score: Integer score from Stage 5 screener (0–4).

    Returns:
        One of ``"BUY"``, ``"WATCH"``, or ``"HOLD"``.
    """
    if score >= _MIN_SCORE_BUY:
        return "BUY"
    if score >= _MIN_SCORE_WATCH:
        return "WATCH"
    return "HOLD"


def build_report(candidates: pd.DataFrame) -> str:
    """Render a Markdown report from the screened candidates DataFrame.

    Args:
        candidates: DataFrame produced by Stage 5 (must include ``ticker``,
                    ``score``, ``rsi``, ``close``, and signal flag columns).

    Returns:
        Markdown-formatted report string.
    """
    today = date.today().isoformat()
    lines: list[str] = [
        f"# AI × Energy — 매수 타이밍 리포트",
        f"**생성일:** {today}  ",
        f"**대상 종목:** {', '.join(config.tickers())}",
        "",
        "## 신호 요약",
        "",
        "| 티커 | 신호 | 점수 | RSI | 종가 | BB하단 | RSI↓ | MACD↑ | BB↓ | Vol✓ |",
        "|------|------|:----:|----:|-----:|------:|:----:|:-----:|:---:|:----:|",
    ]

    candidates = candidates.copy()
    candidates["signal"] = candidates["score"].apply(classify_signal)
    candidates = candidates.sort_values(["signal", "score"], ascending=[True, False])

    signal_order = {"BUY": 0, "WATCH": 1, "HOLD": 2}
    candidates["_order"] = candidates["signal"].map(signal_order)
    candidates = candidates.sort_values(["_order", "score"], ascending=[True, False])

    for _, row in candidates.iterrows():
        flag = lambda v: "✅" if v else "—"  # noqa: E731
        lines.append(
            f"| {row['ticker']} "
            f"| **{row['signal']}** "
            f"| {int(row['score'])} "
            f"| {row['rsi']:.1f} "
            f"| {row['close']:.2f} "
            f"| {row.get('bb_lower', 0):.2f} "
            f"| {flag(row['rsi_signal'])} "
            f"| {flag(row['macd_signal'])} "
            f"| {flag(row['bb_signal'])} "
            f"| {flag(row['vol_signal'])} |"
        )

    buy_tickers = candidates[candidates["signal"] == "BUY"]["ticker"].tolist()
    lines += [
        "",
        "## 스코어 기준",
        f"- **BUY** : 4개 조건 중 {_MIN_SCORE_BUY}개 이상 충족",
        f"- **WATCH**: {_MIN_SCORE_WATCH}개 충족 (추가 확인 권장)",
        "- **HOLD** : 조건 미달",
        "",
    ]
    if buy_tickers:
        lines.append(f"## 매수 후보: {', '.join(buy_tickers)}")
    else:
        lines.append("## 매수 후보: 현재 없음 (WATCH 종목 모니터링 권장)")

    return "\n".join(lines) + "\n"


def run() -> Path | None:
    """Load Stage-5 candidates, classify signals, and write a Markdown report.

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
    logger.info("Report written → %s", dest)
    return dest


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run()
