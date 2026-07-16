# AI × 에너지 미국주 — 투자 후보 발굴 + 매수 타이밍 분석

## 목적
미국 AI·에너지 섹터 종목(원전·전력·데이터센터 인프라)의 투자 후보를 자동으로 발굴하고,
기술적 분석·공시 정보·그래프 관계를 결합하여 최적 매수 타이밍을 제시한다.

## 기술 스택
| 역할 | 라이브러리 / 도구 |
|------|-----------------|
| 주가 데이터 | yfinance |
| 공시 데이터 | SEC EDGAR REST API |
| 기술적 분석 | pandas-ta |
| 데이터 저장 | pandas + pyarrow (Parquet) |
| 설정 | PyYAML (config.yaml) |
| 비밀키 관리 | python-dotenv (.env) |
| 그래프 DB | Neo4j *(4단계 이후)* |
| LLM 추출 | Google Gemini API (무료, gemini-2.5-flash) |

## 6단계 로드맵
| 단계 | 모듈 | 내용 |
|------|------|------|
| 1 | `src/ingest/` | yfinance 가격·거래량 수집, SEC EDGAR 공시 수집 |
| 2 | `src/ta/` | RSI·MACD·볼린저밴드 등 기술지표 계산 |
| 3 | `src/extract/` | LLM으로 공시 텍스트에서 관계·이벤트 추출 |
| 4 | `src/graph/` | Neo4j 종목·산업·공시 그래프 구축 |
| 5 | `src/screen/` | 멀티팩터 스크리닝 — 후보 종목 순위 산출 |
| 6 | `src/decide/` | 매수 타이밍 신호 생성 및 리포트 출력 |

## 작업 규칙 (Claude Code 준수 사항)

### 코드 품질
- 모든 함수에 **타입 힌트** + **한 줄 이상의 docstring** 필수
- 모듈 레벨 상수는 `config.yaml`에서 로드, 하드코딩 금지

### 에러 격리
- 외부 API 호출(yfinance, EDGAR, Neo4j, LLM)은 **티커 단위로 try/except** 래핑
- 한 티커 실패 시 로그 기록 후 나머지 티커 계속 진행 (`continue` 패턴)

### 파일 작성 규칙
- **한 번에 파일 하나씩만** 작성하고, 작성 후 반드시 멈춰 사용자 확인을 받는다
- 확인 없이 다음 파일로 넘어가지 않는다

### LLM 제공자 원칙
- **추출 LLM은 무료 Gemini API(GEMINI_API_KEY)만 사용**
- Anthropic API(`anthropic` 패키지, `ANTHROPIC_API_KEY`) 사용 금지 — 별도 종량 과금이 발생함

### 보안
- API 키·DB 자격증명은 반드시 `.env`에만 보관
- `.env`는 절대 git 커밋 금지 (`.gitignore` 확인)
- 코드에 비밀값 리터럴 삽입 금지

### 테스트
- 각 단계 완료 시 `tests/` 아래 대응 테스트 파일 작성
- 외부 의존성은 `unittest.mock`으로 격리
