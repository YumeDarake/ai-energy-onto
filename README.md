# AI × Energy Stock Screener

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.12+-blue.svg)

Ontology-driven discovery and buy-timing pipeline for U.S. AI-infrastructure-adjacent
energy stocks (nuclear, grid, data-center power) — combining SEC filing knowledge graphs
with technical analysis.

## Overview

Hyperscalers are signing multi-decade power purchase agreements directly with utilities
and reactor developers to feed AI data centers. That demand shows up first in SEC filings
— an 8-K announcing a PPA, a 10-K risk factor about grid interconnection — long before it
fully shows up in price action. This project builds a knowledge graph from those filings,
scores each ticker on **whether it belongs in the AI-energy theme at all** (discovery axis)
independently from **whether now is a good entry point** (timing axis), and combines the
two into a plain-language BUY / WATCH / IGNORE report.

It is a portfolio project demonstrating an end-to-end ontology + LLM extraction + graph
database + multi-factor screening pipeline — not a production trading system.

## Architecture

```mermaid
flowchart TD
    subgraph Sources
        YF[yfinance daily OHLCV]
        SEC[SEC EDGAR 10-K / 8-K / 40-F / 6-K]
    end

    YF --> S1[Stage 1 — Ingest]
    SEC --> S1
    S1 --> S2["Stage 2 — Technical Analysis<br/>RSI / MACD / Bollinger Bands"]
    S1 --> S3["Stage 3 — LLM Extraction<br/>Gemini / Groq / Ollama"]
    S3 --> S4["Stage 4 — Knowledge Graph<br/>Neo4j"]
    S2 --> S5["Stage 5 — Screening<br/>graph_score × ta_score"]
    S4 --> S5
    S5 --> S6["Stage 6 — Signal & Report<br/>BUY / WATCH / IGNORE"]
```

| Stage | Module | Responsibility |
|:-----:|--------|-----------------|
| 1 | `src/ingest/` | Daily OHLCV via yfinance; SEC EDGAR filing metadata + full text |
| 2 | `src/ta/` | RSI, MACD, Bollinger Bands via pandas-ta |
| 3 | `src/extract/` | LLM extraction of entity-relationship triples from filing text |
| 4 | `src/graph/` | Load triples into Neo4j (Company/Technology/Sector/Catalyst/Counterparty/Location) |
| 5 | `src/screen/` | Two-axis multi-factor scoring |
| 6 | `src/decide/` | Decision matrix + Markdown report |

## Key Features

**Multi-provider LLM extraction.** Free-tier APIs all cap out fast on 24 filings × 8
tickers. `src/extract/llm.py` abstracts the LLM behind an `LLMProvider` protocol, so
Stage 3 can run against Google Gemini, Groq, or a local Ollama model — switchable via
`config.yaml` (`llm.provider: gemini | groq | ollama`) with no changes to call sites.
Retry, per-provider rate limiting, and JSON-mode structured output are implemented
per provider.

**Knowledge graph, not a keyword match.** Extracted triples (`Company
PARTNERS_WITH Counterparty`, `Company EXPOSED_TO Sector`, etc.) are merged into Neo4j.
Screening queries traverse the graph rather than grep filing text, so a ticker's
thematic relevance is a function of what it's *connected to*, not which words appear
in its own filings.

**Two-axis screening, never summed.** `graph_score` (0–5) answers *does this ticker
belong on the watchlist at all* — named hyperscaler deals (capped contribution) plus
thematic cluster membership (nuclear / SMR / data-center-AI / grid / uranium fuel /
power equipment). `ta_score` (0–4) answers *is now a good entry* — RSI oversold, MACD
histogram turning positive, price near the lower Bollinger band, volume above floor.
The two scores are never added together: a ticker with no thematic footing is IGNORE
regardless of how attractive its chart looks.

## Quickstart

```bash
git clone https://github.com/YumeDarake/ai-energy-onto.git
cd ai-energy-onto
python -m venv .venv
.venv\Scripts\activate          # Windows; use source .venv/bin/activate elsewhere
pip install -r requirements.txt
cp .env.example .env             # fill in API keys (see below)
```

### Detailed setup

1. **Neo4j** — run a local instance (Neo4j Desktop or `docker run -p 7687:7687 -p 7474:7474 neo4j`)
   and set `NEO4J_URI` / `NEO4J_USER` / `NEO4J_PASSWORD` in `.env`.
2. **LLM provider** — pick one in `config.yaml` under `llm.provider`:
   - `gemini` — free tier, needs `GEMINI_API_KEY` ([aistudio.google.com](https://aistudio.google.com/apikey))
   - `groq` — free tier, needs `GROQ_API_KEY` ([console.groq.com](https://console.groq.com/keys))
   - `ollama` — fully local, no API key, needs `ollama pull <model>` first
3. **SEC EDGAR** — set `SEC_USER_AGENT` in `.env` to a real contact string
   (SEC's fair-use policy requires it; requests without one get rejected).
4. **Run the pipeline** stage by stage:
   ```bash
   python -m src.ingest.price
   python -m src.ingest.edgar
   python -m src.ta.indicators
   python -m src.extract.llm            # Stage 3 — rerun per ticker as quota allows
   python -m src.graph.builder
   python -m src.screen.screener
   python -m src.decide.signal
   ```
   `python main.py` runs all of the stages in one go.

### Tests

The tests use mocks, so they need no API keys, network access or Neo4j instance.

```bash
python -m pytest
```

## Example Result: the Meta Platforms hub

The whole point of the graph over per-ticker analysis is catching connections that
don't show up if you only ever read one filing at a time. Querying the loaded graph for
everything linked to `Meta Platforms` surfaces three of this project's eight tickers,
each through a materially different relationship:

| Ticker | Relation | Evidence (from filing text) |
|--------|----------|------------------------------|
| CEG | `PARTNERS_WITH` | "In June 2025, we signed a 20-year PPA with Meta Platforms, Inc. (Meta) for the output of the Clinton [nuclear plant]..." |
| VST | `PARTNERS_WITH` | "...we had entered into 20-year PPAs with Meta Platforms, Inc. (Meta)..." |
| OKLO | `PARTNERS_WITH` | "...potentially including prospective customers such as Meta Platforms, Inc." |

None of these three tickers mention each other. The shared exposure only becomes visible
by traversing the graph through the counterparty node — which is exactly the
`hyperscaler_deal_score` factor in Stage 5.

### Latest screening report (2026-07-16)

| Ticker | Decision | graph | ta | Extract model | Triples |
|--------|:--------:|:-----:|:--:|----------------|:-------:|
| OKLO | **BUY** | 5 | 2 | gemini-2.5-flash | 335 |
| SMR | **BUY** | 3 | 3 | gemini-2.5-flash-lite | 149 |
| CEG | **BUY** | 3 | 2 | gemini-2.5-flash | 491 |
| VST | WATCH | 5 | 1 | gemini-2.5-flash | 626 |
| GEV | WATCH | 3 | 1 | gemini-2.5-flash | 664 |
| CCJ | IGNORE | 2 | 3 | groq-llama-3.3-70b-versatile | 81 |
| VRT | IGNORE | 2 | 1 | gemini-2.5-flash | 525 |
| ETN | IGNORE | 1 | 1 | groq-llama-3.1-8b-instant | 155 |

Full report and three representative extraction outputs (CEG, OKLO, CCJ) are in
[`examples/`](examples/).

## Local vs. Cloud LLM Providers

Numbers below are what this project actually observed running Stage 3 against all
three providers — not a formal benchmark suite, but real free-tier limits hit in
practice.

| Provider | Model used | Quota (free tier) | Setup | Observed in this project |
|----------|-----------|--------------------|-------|---------------------------|
| Gemini (cloud) | gemini-2.5-flash / flash-lite | ~20 requests/day per model | API key only | Primary provider for 6/8 tickers (149–664 triples each); best overall extraction quality |
| Groq (cloud) | llama-3.3-70b-versatile | 100K tokens/day per model | API key only | Extracted CCJ; hit the daily token cap mid-run on the largest filing section (81 triples saved, one section partially covered) |
| Groq (cloud) | llama-3.1-8b-instant | Separate token bucket from 70B | API key only | Extracted ETN fully in one run (155 triples) once the 70B bucket was exhausted |
| Ollama (local) | e.g. qwen3.5:9b | None — bounded only by local hardware | Requires `ollama pull` + local compute | Implemented and smoke-tested; not used for a full production run in this repo |

The practical takeaway: free cloud tiers are quota-limited per model, not per ticker or
per project, so spreading extraction across two or three provider/model combinations is
what actually got all 8 tickers processed — a local model is the fallback with no ceiling
at all, at the cost of running your own hardware.

## Limitations

- Screening thresholds (`graph_score_buy_threshold`, `ta_score_buy_threshold`, cluster
  keyword lists) are hand-set heuristics, not validated against historical returns —
  there is no backtest in this pipeline.
- Relation types do not separate signed deals from prospective ones, and the extractor's
  confidence value is not used in scoring. OKLO's links to Meta and Equinix come from a
  sentence about *prospective* customers (confidence 0.5) but count the same as CEG's
  signed 20-year PPA (confidence 1.0). Without those two links OKLO's `graph_score`
  would be 3 instead of 5; its decision would stay BUY.
- Extraction quality varies by model: flash-lite and 8B-class models produce fewer,
  shallower triples than the 70B/flash-tier models on the same filing.
- TA signals are single-bar technical rules (RSI/MACD/Bollinger/volume), not a trading
  strategy.
- Filing coverage is limited to the most recent 8-K/6-K filings plus 10-K/40-F Item 1,
  1A, and 7 — not the full filing history.

**This project is for educational and portfolio purposes only. Nothing in this
repository, its output reports, or its README constitutes investment advice.**

## Tech Stack

| Role | Library |
|------|---------|
| Price data | yfinance |
| Filings | SEC EDGAR REST API |
| Technical analysis | pandas-ta |
| Storage | pandas + pyarrow (Parquet) |
| Config | PyYAML |
| Secrets | python-dotenv |
| Graph database | Neo4j |
| LLM extraction | Google Gemini, Groq, Ollama |

## License

[MIT](LICENSE)
