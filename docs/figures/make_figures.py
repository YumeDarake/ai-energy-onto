"""Draw the README figures.

    pip install matplotlib
    python docs/figures/make_figures.py --fonts "folder with Pretendard .otf files"

Scores are read from examples/report_2026-07-16.md. Links between companies and data-center operators are the
deal relations listed in that report. Signed or prospective follows the wording of the filings
(CEG and OKLO: examples/*.json, VST: Vistra's Q4 2025 results release).
"""
import argparse
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent
REPORT = OUT.parents[1] / "examples" / "report_2026-07-16.md"
THEME = {
    "light": {"ink": "#191919", "mute": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2", "back": "#ffffff", "accent": "#257de0",
              "model": "#c79200", "fill": "#f4f5f7"},
    "dark": {"ink": "#efefef", "mute": "#9c9c9c", "grid": "#303030", "axis": "#474747", "back": "#0d1117", "accent": "#338ced",
             "model": "#e0b01f", "fill": "#1a1f27"},
}
TEXT = {
    "en": {
        "years": "20 yr", "center": "data centers",
        "signed": "signed 20-year power contract", "prospect": "named as a prospective customer",
        "none": "No deal with a named operator was found for GEV, SMR, CCJ, VRT and ETN.",
        "x": "Timing score", "y": "Relevance score", "sum": "sum of 5",
        "BUY": "BUY", "WATCH": "WATCH", "IGNORE": "IGNORE",
        "rows": (("What", "from filings"), ("When", "from prices")),
        "boxes": (("SEC filings", "10-K, 8-K, 40-F, 6-K"), ("Language model", "extracts relations only"), ("Graph (Neo4j)", "keeps each sentence"),
                  ("Relevance 0–5", "rules in config.yaml"), ("Daily prices", "yfinance, two years"), ("Indicators", "RSI, MACD, bands"),
                  ("Timing 0–4", "one point per signal"), ("Decision", "never added up")),
    },
    "ko": {
        "years": "20년", "center": "데이터센터",
        "signed": "서명한 20년 전력 계약", "prospect": "공시에 '예상 고객'으로 나옴",
        "none": "GEV, SMR, CCJ, VRT, ETN에서는 이름이 확인된 계약을 찾지 못했습니다.",
        "x": "시점 점수", "y": "관련성 점수", "sum": "합계 5점",
        "BUY": "BUY", "WATCH": "WATCH", "IGNORE": "IGNORE",
        "rows": (("무엇을", "공시에서"), ("언제", "가격에서")),
        "boxes": (("SEC 공시", "10-K, 8-K, 40-F, 6-K"), ("언어 모델", "관계만 뽑아냄"), ("그래프(Neo4j)", "근거 문장을 함께 저장"),
                  ("관련성 0~5점", "config.yaml의 규칙"), ("일별 가격", "yfinance, 2년치"), ("기술 지표", "RSI, MACD, 볼린저"),
                  ("시점 점수 0~4점", "신호마다 1점"), ("판정", "두 점수를 더하지 않음")),
    },
}


def scores():
    rows = re.findall(r"^\| ([A-Z]+) \| \*\*(BUY|WATCH|IGNORE)\*\* \| (\d) \| (\d) \|", REPORT.read_text(encoding="utf-8"), re.M)
    assert len(rows) == 8, rows
    return [(ticker, decision, int(graph), int(timing)) for ticker, decision, graph, timing in rows]


def setup(fonts):
    import matplotlib
    matplotlib.use("svg")
    from matplotlib import font_manager
    wanted = []
    for path in sorted(Path(fonts).rglob("*.[ot]tf")) if fonts else ():
        font_manager.fontManager.addfont(str(path))
        wanted.append(font_manager.FontProperties(fname=str(path)).get_name())
    have = {font.name for font in font_manager.fontManager.ttflist}
    family = next(name for name in (*wanted, "Pretendard", "Malgun Gothic", "Noto Sans CJK KR", "Noto Sans CJK JP") if name in have)
    matplotlib.rcParams.update({"font.family": family, "svg.fonttype": "path", "svg.hashsalt": "readme",
                                "axes.unicode_minus": False, "font.size": 10.5})


def canvas(height):
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.6, height / 100))
    fig.patch.set_alpha(0)
    ax.set_position((0, 0, 1, 1))
    ax.set_xlim(-1, 761)
    ax.set_ylim(height, 0)
    ax.axis("off")
    return fig, ax


def save(fig, name):
    import matplotlib.pyplot as plt
    fig.savefig(OUT / f"{name}.svg", transparent=True, metadata={"Date": None})
    plt.close(fig)


def card(ax, c, x, y, width, title, note, edge=None, fill="none", high=58, size=10.5, center=False):
    from matplotlib.patches import FancyBboxPatch
    ax.add_patch(FancyBboxPatch((x, y - high / 2), width, high, boxstyle="round,pad=0,rounding_size=9", linewidth=1.5 if edge else 1,
                                edgecolor=edge or c["axis"], facecolor=fill, zorder=2))
    left, align = (x + width / 2, "center") if center else (x + 14, "left")
    ax.text(left, y - 9, title, color=c["ink"], fontsize=size, fontweight="bold", va="center", ha=align, zorder=3)
    ax.text(left, y + 11, note, color=c["mute"], fontsize=8.8, va="center", ha=align, zorder=3)


def arrow(ax, c, *points):
    xs, ys = zip(*points, strict=True)
    ax.plot(xs[:-1], ys[:-1], color=c["mute"], linewidth=1.1, solid_joinstyle="round", zorder=1)
    ax.annotate("", points[-1], points[-2], arrowprops={"arrowstyle": "-|>,head_length=0.45,head_width=0.2", "color": c["mute"],
                                                        "linewidth": 1.1, "shrinkA": 0, "shrinkB": 1.5}, zorder=1)


def draw_deals(lang, mode):
    """Who sells power to whom. Meta sits in the middle because three of the companies lead to it."""
    c, w = THEME[mode], TEXT[lang]
    fig, ax = canvas(330)
    wide, gap, top, low = 112, 50, 38, 158
    at = [k * (wide + gap) for k in range(5)]
    names = (("Microsoft", None), ("Constellation", "CEG"), ("Meta", None), ("Vistra", "VST"), ("AWS", None))
    for k, (name, ticker) in enumerate(names):
        hub = name == "Meta"
        card(ax, c, at[k], top, wide, name, ticker or w["center"], c["accent"] if hub else None,
             c["accent"] + "17" if hub else "none" if ticker else c["fill"], center=True)
        if k:
            ax.plot((at[k] - gap + 1, at[k] - 1), (top, top), color=c["mute"], linewidth=1.8, zorder=1)
            ax.text(at[k] - gap / 2, top - 11, w["years"], color=c["mute"], fontsize=8.8, ha="center", va="center")
    card(ax, c, at[2], low, wide, "Oklo", "OKLO", center=True)
    card(ax, c, at[3], low, wide, "Equinix", w["center"], fill=c["fill"], center=True)
    dashed = {"color": c["mute"], "linewidth": 1.6, "dashes": (3.2, 2.4), "zorder": 1}
    ax.plot((at[2] + wide / 2,) * 2, (top + 30, low - 30), **dashed)
    ax.plot((at[2] + wide + 1, at[3] - 1), (low, low), **dashed)
    ax.plot((0, 26), (232, 232), color=c["mute"], linewidth=1.8)
    ax.text(36, 232, w["signed"], color=c["mute"], fontsize=9.8, va="center")
    ax.plot((262, 285), (232, 232), **dashed)
    ax.text(298, 232, w["prospect"], color=c["mute"], fontsize=9.8, va="center")
    ax.text(0, 262, w["none"], color=c["mute"], fontsize=9.8, va="center")
    ax.set_ylim(276, 0)
    fig.set_size_inches(7.6, 2.76)
    save(fig, f"deals-{lang}-{mode}")


def draw_axes(lang, mode):
    """Relevance against timing. The dashed diagonal joins the points whose sum is 5."""
    c, w = THEME[mode], TEXT[lang]
    fig, ax = canvas(400)
    left, right, bottom, top = 92, 740, 340, 26
    x = lambda v: left + 40 + v * (right - left - 80) / 4
    y = lambda v: bottom - 22 - v * (bottom - top - 44) / 5
    cut_x, cut_y = (x(1) + x(2)) / 2, (y(2) + y(3)) / 2
    ax.fill_between((cut_x, right), top, cut_y, color=c["accent"], alpha=0.09, linewidth=0, zorder=0)
    for k in range(5):
        ax.text(x(k), bottom + 16, str(k), color=c["mute"], ha="center", va="center", fontsize=10)
    for k in range(6):
        ax.text(left - 14, y(k), str(k), color=c["mute"], ha="right", va="center", fontsize=10)
        ax.plot((left, right), (y(k),) * 2, color=c["grid"], linewidth=0.8, zorder=0.5)
    ax.plot((left, right), (cut_y, cut_y), color=c["axis"], linewidth=1.4, zorder=1)
    ax.plot((cut_x, cut_x), (top, cut_y), color=c["axis"], linewidth=1.4, zorder=1)
    ax.plot((x(0), x(4)), (y(5), y(1)), color=c["mute"], linewidth=1.2, dashes=(4, 3), zorder=1)
    ax.text(x(4) + 6, y(1) + 17, w["sum"], color=c["mute"], fontsize=9.5, ha="right", va="center")
    ax.text(right - 14, y(4.5), w["BUY"], color=c["accent"], fontsize=11, fontweight="bold", ha="right", va="center")
    ax.text(left + 12, y(4.5), w["WATCH"], color=c["mute"], fontsize=11, fontweight="bold", va="center")
    ax.text(left + 12, y(0.5), w["IGNORE"], color=c["mute"], fontsize=11, fontweight="bold", va="center")
    for ticker, decision, graph, timing in scores():
        buy, on_line = decision == "BUY", graph + timing == 5
        ax.plot(x(timing), y(graph), "o", markersize=10, color=c["accent"] if buy else c["mute"], markeredgecolor=c["back"],
                markeredgewidth=1.8, zorder=3)
        ax.text(x(timing) + 14, y(graph) - 11, ticker, color=c["ink"] if buy or on_line else c["mute"], fontsize=11.5,
                fontweight="bold" if buy or on_line else "normal", va="center", zorder=3)
    ax.text((left + right) / 2, bottom + 42, w["x"], color=c["mute"], fontsize=10, ha="center", va="center")
    ax.text(26, (top + bottom) / 2, w["y"], color=c["mute"], fontsize=10, ha="center", va="center", rotation=90)
    save(fig, f"axes-{lang}-{mode}")


def draw_flow(lang, mode):
    """Two independent paths that meet only at the decision."""
    c, w = THEME[mode], TEXT[lang]
    fig, ax = canvas(232)
    rows, wide, at = (38, 158), (142, 142, 156), (78, 246, 414)
    for (what, how), row in zip(w["rows"], rows, strict=True):
        ax.text(0, row - 9, what, color=c["ink"], fontsize=10.5, fontweight="bold", va="center")
        ax.text(0, row + 11, how, color=c["mute"], fontsize=9.2, va="center")
    boxes = w["boxes"]
    first = [(boxes[0], None), (boxes[1], c["model"]), (boxes[2], None)]
    second = [(boxes[4], None), (boxes[5], None), (boxes[6], c["accent"])]
    for row, line in zip(rows, (first, second), strict=True):
        for k, ((title, note), color) in enumerate(line):
            card(ax, c, at[k], row, wide[k], title, note, color, color + "17" if color else "none", size=10.2)
            if k:
                arrow(ax, c, (at[k - 1] + wide[k - 1] + 1, row), (at[k] - 1, row))
    card(ax, c, 614, rows[0], 146, *boxes[3], c["accent"], c["accent"] + "17", size=10.2)
    arrow(ax, c, (571, rows[0]), (613, rows[0]))
    card(ax, c, 614, rows[1], 146, *boxes[7], size=10.2)
    arrow(ax, c, (571, rows[1]), (613, rows[1]))
    arrow(ax, c, (687, rows[0] + 29), (687, rows[1] - 29))
    ax.set_ylim(196, 0)
    fig.set_size_inches(7.6, 1.96)
    save(fig, f"flow-{lang}-{mode}")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--fonts", help="folder with .ttf or .otf files")
    setup(args.parse_args().fonts)
    for lang in TEXT:
        for mode in THEME:
            draw_deals(lang, mode)
            draw_axes(lang, mode)
            draw_flow(lang, mode)


if __name__ == "__main__":
    main()
