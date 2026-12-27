# AI × Energy Stock Screener

[English](README.md) | **한국어**

미국 에너지 기업 8곳의 SEC 공시를 읽어, 어느 기업이 어느 데이터센터 운영사와 전력 계약으로 이어져 있는지 그래프로 만들고, 그 그래프로 지켜볼 종목을 고르는 프로그램입니다.

## 문제

데이터센터 운영사들이 발전 회사나 원자로 개발사와 직접 20년짜리 전력 계약을 맺고 있습니다. 계약은 맺은 회사가 각자 공시하므로, 공시를 하나씩 읽으면 콘스텔레이션, 비스트라, 오클로가 같은 고객과 이어져 있다는 사실이 보이지 않습니다.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/deals-ko-dark.svg">
  <img src="docs/figures/deals-ko-light.svg" width="760" alt="콘스텔레이션은 마이크로소프트, 메타와, 비스트라는 메타, AWS와 20년 전력 계약에 서명했다. 오클로는 메타와 에퀴닉스를 예상 고객으로 적었다. 세 회사가 모두 메타와 이어진다">
</picture>

공시를 그래프 하나에 모으면 공통 고객이 드러납니다. 메타는 8개 기업 가운데 3곳과 이어져 있습니다.

## 종목을 판단하는 방법

두 가지 질문에 따로 점수를 매기고, 두 점수를 더하지 않습니다.

- **관련성(0~5점):** 이 회사가 정말 이 주제에 속하는가. 이름이 확인된 데이터센터 고객에서 최대 2점, 원전·소형 원자로·전력망·전력 장비 같은 사업 분야에서 최대 3점을 줍니다.
- **시점(0~4점):** 지금이 살 만한 때인가. RSI 35 미만, MACD 상승 전환, 볼린저 밴드 하단의 가격, 충분한 거래량에 1점씩 줍니다.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/axes-ko-dark.svg">
  <img src="docs/figures/axes-ko-light.svg" width="760" alt="2026년 7월 16일의 관련성과 시점 점수. OKLO, SMR, CEG는 BUY, VST와 GEV는 WATCH, CCJ, VRT, ETN은 IGNORE. CEG와 CCJ는 합계가 모두 5점">
</picture>

카메코(CCJ)와 콘스텔레이션(CEG)이 그 이유를 보여 줍니다. 두 종목은 합계가 똑같이 5점이라 점수를 더하면 구별할 수 없습니다. 콘스텔레이션은 관련성이 있고 시점도 괜찮아서 BUY입니다. 카메코는 시점만 좋고 이 주제와의 관련이 약해서 IGNORE입니다.

## 모든 관계에 근거 문장을 남깁니다

언어 모델이 하는 일은 *콘스텔레이션 PARTNERS_WITH 메타* 같은 관계를 뽑는 것뿐입니다. 점수와 판정은 [config.yaml](config.yaml)의 규칙이 정합니다. 관계마다 근거 문장, 파일 이름, 확신도를 함께 저장하므로 어떤 점수든 공시의 문장까지 거슬러 올라갈 수 있습니다.

| 관계 | 공시의 문장 | 확신도 |
|---|---|---:|
| 콘스텔레이션 → 메타 | "In June 2025, we signed a 20-year PPA with Meta Platforms, Inc. (Meta) for the output of the Clinton Clean Energy Center…" | 1.0 |
| 콘스텔레이션 → 마이크로소프트 | "In September 2024, we executed a 20-year PPA with Microsoft that will support the restart of Three Mile Island Unit 1…" | 1.0 |
| 오클로 → 메타 | "potentially including prospective customers such as Meta Platforms, Inc." | 0.5 |

문장을 남겨 둔 덕분에 다음 문제들도 찾을 수 있었습니다.

- **태그에서 나온 가짜 관계.** 카메코 공시에서 뽑은 81개 가운데 49개는 문장이 아니라 `ifrs-full:CreditRiskMember` 같은 XBRL 태그에서 나온 것이었습니다. 지금은 그래프에 넣기 전에 걸러 내고 32개만 씁니다.
- **모두가 "the Company".** 공시는 자기 회사를 "the Company"나 "the registrant"라고 부릅니다. 콘스텔레이션은 491개 가운데 258개가 그랬습니다. 그대로 넣으면 8개 회사의 이런 이름이 모두 점 하나로 합쳐지므로, 종목 코드를 붙여 구별합니다.
- **예상 고객도 계약으로 셉니다(아직 고치지 않음).** 오클로의 고객은 예상 고객일 뿐인데, 확신도를 점수에 쓰지 않아서 콘스텔레이션의 서명한 계약과 똑같이 셉니다. 이 둘을 빼면 오클로의 관련성은 5점이 아니라 3점입니다. 판정은 그대로 BUY입니다.

## 2026년 7월 16일 결과

| 기업 | 판정 | 관련성 | 시점 | 이름이 확인된 고객 | 뽑은 관계 |
|---|---|:---:|:---:|---|---:|
| 오클로(OKLO) | BUY | 5 | 2 | 메타, 에퀴닉스(예상) | 335 |
| 뉴스케일(SMR) | BUY | 3 | 3 | | 149 |
| 콘스텔레이션(CEG) | BUY | 3 | 2 | 메타, 마이크로소프트 | 491 |
| 비스트라(VST) | WATCH | 5 | 1 | 메타, AWS | 626 |
| GE 버노바(GEV) | WATCH | 3 | 1 | | 664 |
| 카메코(CCJ) | IGNORE | 2 | 3 | | 81 |
| 버티브(VRT) | IGNORE | 2 | 1 | | 525 |
| 이튼(ETN) | IGNORE | 1 | 1 | | 155 |

전체 보고서와 CEG, OKLO, CCJ에서 뽑은 관계는 [examples/](examples/)에 있습니다.

## 처리 과정

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/flow-ko-dark.svg">
  <img src="docs/figures/flow-ko-light.svg" width="760" alt="공시는 언어 모델을 거쳐 Neo4j 그래프가 되고 관련성 점수가 된다. 가격은 기술 지표를 거쳐 시점 점수가 된다. 두 점수는 판정에서만 만난다">
</picture>

모델 하나의 무료 사용량으로는 8개 기업을 끝까지 처리할 수 없습니다. 그래서 추출 부분을 인터페이스 하나로 묶고, `config.yaml`에서 Gemini, Groq, 로컬 모델(Ollama)을 바꿔 쓰게 했습니다. 6개 기업은 Gemini, 카메코는 Llama 3.3 70B, 이튼은 Llama 3.1 8B로 처리했습니다. 작은 모델일수록 관계를 적고 얕게 뽑으므로, 기업끼리 관계의 개수를 비교하면 안 됩니다.

## 한계

- 기준값은 손으로 정했고 과거 수익률로 검증하지 않았습니다. 백테스트가 없습니다.
- 결과는 하루의 판정입니다.
- 최근 8-K 또는 6-K 3건과 연간 보고서의 Item 1, 1A, 7만 읽습니다.
- 시점 규칙은 하루치 지표만 보며 매매 전략이 아닙니다.

공부하려고 만든 프로젝트이며, 이 저장소의 어떤 내용도 투자 조언이 아닙니다.

## 실행

Python 3.12 이상, Neo4j, 그리고 Gemini나 Groq의 API 키가 필요합니다. Ollama를 쓰면 키가 없어도 됩니다.

```bash
git clone https://github.com/YumeDarake/ai-energy-onto.git
cd ai-energy-onto
python -m venv .venv
source .venv/bin/activate       # Windows는 .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # API 키, Neo4j 주소, SEC 요청에 넣을 연락처
python main.py
```

- Neo4j는 `docker run -p 7687:7687 -p 7474:7474 neo4j`로 띄울 수 있습니다.
- 모델은 `config.yaml`의 `llm.provider`에서 고릅니다(`gemini`, `groq`, `ollama`).
- SEC는 연락처가 없는 요청을 거절하므로 `SEC_USER_AGENT`에 실제 주소를 적습니다.
- `python -m src.extract.llm`처럼 단계마다 따로 실행할 수도 있습니다. 하루 사용량이 중간에 끝났을 때 편합니다.

테스트는 키, 네트워크, 데이터베이스 없이 `python -m pytest`로 실행됩니다.

## 만든 방식

테마와 시점을 나눠 판단하는 구조는 제가 설계했습니다. 코드는 Claude Code로 작성했습니다.

## 라이선스

[MIT](LICENSE)
