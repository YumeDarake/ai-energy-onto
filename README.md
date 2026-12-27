# AI × Energy Stock Screener

**English** | [한국어](README.ko.md)

This program reads the SEC filings of eight U.S. energy companies, builds a graph of which of them have power deals with which data-center operators, and uses it to decide which stocks are worth watching.

## The problem

Data-center operators now sign 20-year power contracts directly with utilities and reactor developers. Each contract is disclosed only by the company that signed it, so reading the filings one at a time does not show that Constellation, Vistra and Oklo share a customer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/deals-en-dark.svg">
  <img src="docs/figures/deals-en-light.svg" width="760" alt="Constellation has signed 20-year power contracts with Microsoft and Meta, Vistra with Meta and AWS. Oklo names Meta and Equinix as prospective customers. Meta connects all three companies">
</picture>

Putting the filings into one graph makes the shared customer visible. Meta is connected to three of the eight companies.

## How a stock is judged

Two questions are scored separately and never added up.

- **Relevance (0 to 5):** does the company really belong to this theme? Up to 2 points come from named data-center customers and up to 3 from the areas it works in, such as nuclear, small reactors, the grid or power equipment.
- **Timing (0 to 4):** is this a reasonable moment to buy? One point each for RSI below 35, MACD turning positive, a price at the lower Bollinger band, and enough trading volume.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/axes-en-dark.svg">
  <img src="docs/figures/axes-en-light.svg" width="760" alt="Relevance against timing on 16 July 2026. OKLO, SMR and CEG are BUY, VST and GEV are WATCH, CCJ, VRT and ETN are IGNORE. CEG and CCJ both sum to 5">
</picture>

Cameco (CCJ) and Constellation (CEG) show why. Both have a total of 5, so a single combined score could not tell them apart. Constellation is relevant and the timing is acceptable, so the result is BUY. Cameco only has good timing, and its link to the theme is too weak, so the result is IGNORE.

## Every relation keeps its sentence

The language model does one job: it extracts relations such as *Constellation PARTNERS_WITH Meta Platforms*. Scores and decisions come from the rules in [config.yaml](config.yaml). Each relation is stored with the sentence it came from, the file and a confidence value, so any score can be traced back to the filing.

| Relation | Sentence in the filing | Confidence |
|---|---|---:|
| Constellation → Meta Platforms | "In June 2025, we signed a 20-year PPA with Meta Platforms, Inc. (Meta) for the output of the Clinton Clean Energy Center…" | 1.0 |
| Constellation → Microsoft | "In September 2024, we executed a 20-year PPA with Microsoft that will support the restart of Three Mile Island Unit 1…" | 1.0 |
| Oklo → Meta Platforms | "potentially including prospective customers such as Meta Platforms, Inc." | 0.5 |

Keeping the sentences also made these problems visible:

- **Relations that came from tags.** Of the 81 relations extracted from Cameco's filings, 49 were based on XBRL tags such as `ifrs-full:CreditRiskMember`, not on sentences. They are now removed before the graph is built, which leaves 32.
- **Everyone is "the Company".** Filings refer to their own company as "the Company" or "the registrant". In Constellation's case this applies to 258 of 491 relations. Loaded as they are, these references from all eight companies would have merged into one node, so they now carry the ticker.
- **Prospects count as contracts (not fixed yet).** Oklo's customers are only prospective, but they score the same as Constellation's signed contracts because the confidence value is not used. Without them Oklo's relevance would be 3 instead of 5. The decision would still be BUY.

## Result on 16 July 2026

| Company | Decision | Relevance | Timing | Named customers | Relations |
|---|---|:---:|:---:|---|---:|
| Oklo (OKLO) | BUY | 5 | 2 | Meta, Equinix (prospective) | 335 |
| NuScale (SMR) | BUY | 3 | 3 | | 149 |
| Constellation (CEG) | BUY | 3 | 2 | Meta, Microsoft | 491 |
| Vistra (VST) | WATCH | 5 | 1 | Meta, AWS | 626 |
| GE Vernova (GEV) | WATCH | 3 | 1 | | 664 |
| Cameco (CCJ) | IGNORE | 2 | 3 | | 81 |
| Vertiv (VRT) | IGNORE | 2 | 1 | | 525 |
| Eaton (ETN) | IGNORE | 1 | 1 | | 155 |

The full report and the extracted relations for CEG, OKLO and CCJ are in [examples/](examples/).

## Pipeline

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/flow-en-dark.svg">
  <img src="docs/figures/flow-en-light.svg" width="760" alt="Filings go through a language model into a Neo4j graph and become the relevance score. Prices become indicators and then the timing score. The two meet only at the decision">
</picture>

The free quota of a single model runs out before all eight companies are processed. Extraction therefore sits behind one interface, and the provider (Gemini, Groq or a local model through Ollama) is switched in `config.yaml`. Six companies were processed with Gemini, Cameco with Llama 3.3 70B and Eaton with Llama 3.1 8B. Smaller models return fewer and shallower relations, so the number of relations should not be compared across companies.

## Limits

- The thresholds are set by hand and have not been tested against past returns. There is no backtest.
- The result is a snapshot of one day.
- Only the three latest 8-K or 6-K filings and Items 1, 1A and 7 of the annual report are read.
- The timing rules look at a single day's indicators and are not a trading strategy.

This is a study project. Nothing in this repository is investment advice.

## Running it

You need Python 3.12 or later, a Neo4j instance, and an API key for Gemini or Groq (none for Ollama).

```bash
git clone https://github.com/YumeDarake/ai-energy-onto.git
cd ai-energy-onto
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # API keys, Neo4j address, contact for SEC requests
python main.py
```

- Neo4j can run locally with `docker run -p 7687:7687 -p 7474:7474 neo4j`.
- Choose the model with `llm.provider` in `config.yaml` (`gemini`, `groq` or `ollama`).
- The SEC rejects requests without contact details, so put a real address in `SEC_USER_AGENT`.
- Each stage also runs on its own, for example `python -m src.extract.llm`. This helps when a daily quota runs out halfway.

The tests use mocks and need no keys, network or database: `python -m pytest`.

## How it was built

I designed the structure, with the theme and the timing judged separately. The code was written with Claude Code.

## License

[MIT](LICENSE)
