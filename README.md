# AI × 에너지 미국주 — 투자 후보 발굴 + 매수 타이밍 분석

AI 인프라 수요 확대로 수혜가 예상되는 미국 에너지·원전·전력 섹터 종목의
투자 후보를 자동 발굴하고 매수 타이밍 신호를 생성하는 분석 파이프라인.

## 대상 종목
`CEG` `VST` `GEV` `VRT` `OKLO` `SMR` `CCJ` `ETN`

## 6단계 로드맵

| 단계 | 모듈 | 주요 작업 | 출력물 |
|:----:|------|-----------|--------|
| **1** | `src/ingest/` | yfinance 일봉 수집 / SEC EDGAR 공시 다운로드 | Parquet 가격 파일, 공시 JSON |
| **2** | `src/ta/` | RSI · MACD · 볼린저밴드 계산 | 지표 Parquet |
| **3** | `src/extract/` | LLM으로 공시에서 이벤트·관계 추출 | 구조화 JSON |
| **4** | `src/graph/` | Neo4j 그래프 구축 (종목 ↔ 산업 ↔ 공시) | 그래프 DB |
| **5** | `src/screen/` | 멀티팩터 스크리닝 — 후보 순위 산출 | 순위 CSV |
| **6** | `src/decide/` | 매수 타이밍 신호 생성 + 리포트 | Markdown 리포트 |

## 폴더 구조

```
ai-energy-onto/
├── src/
│   ├── ingest/    # 1단계: 데이터 수집
│   ├── ta/        # 2단계: 기술적 분석
│   ├── extract/   # 3단계: LLM 추출
│   ├── graph/     # 4단계: 그래프 DB
│   ├── screen/    # 5단계: 스크리닝
│   └── decide/    # 6단계: 매수 결정
├── data/          # 로컬 데이터 (gitignore)
├── tests/         # 단계별 테스트
├── config.yaml    # 티커·파라미터 설정
├── requirements.txt
└── .env           # 비밀키 (gitignore)
```

## 시작하기

```bash
python -m venv .venv
.venv\Scripts\activate      # Windows
pip install -r requirements.txt
cp .env.example .env        # API 키 입력
```
