"""Stage 3: Extract knowledge-graph triples from SEC 8-K filings via LLM.

Provider is abstracted behind :class:`LLMProvider` so :class:`GeminiProvider`
can be swapped for :class:`OllamaProvider` (local, no quota) or
:class:`GroqProvider` (free-tier, separate quota from Gemini) without
touching call sites. Only free/local providers are used — Anthropic API is
prohibited.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Protocol, runtime_checkable

from dotenv import load_dotenv
from pydantic import ValidationError

from src import config
from src.extract.schema import ExtractionResult, Triple

load_dotenv()
logger = logging.getLogger(__name__)

# Force UTF-8 on Windows consoles (cp949 default chokes on em-dashes etc.)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

_RATE_LIMIT_SEC = 4.0        # Gemini free tier: ≤15 RPM → 4 s minimum gap between calls
_REQUEST_TIMEOUT_MS = 120_000  # http_options timeout unit is MILLISECONDS; 120 s per call
_MAX_RETRIES = 3             # per-file call retry limit (network errors / 5xx)
_RETRY_SLEEP_SEC = 8.0       # backoff between generic retries
_RATELIMIT_SLEEP_SEC = 65.0  # sleep after HTTP 429 before retry
_CHUNK_CHAR_LIMIT = 12_000   # 10-K sections (~30K chars) still 504'd whole; split into chunks this size
_OLLAMA_NUM_CTX = 8192       # Ollama defaults to 4096 — too small for a 12K-char chunk + JSON output; truncation returns empty content
_GROQ_RATE_LIMIT_SEC = 2.0   # Groq free tier: ≤30 RPM → 2 s minimum gap between calls
_GROQ_REQUEST_TIMEOUT_SEC = 120.0  # groq SDK timeout unit is SECONDS (unlike genai's ms)

_EXTRACTION_PROMPT = """\
You are a financial knowledge-graph extractor. Read the SEC 8-K filing excerpt below and
extract ALL meaningful relationship triples. Be thorough — prefer more triples over fewer.

### Allowed entity types (use EXACTLY these values, nothing else)
Company | Technology | Sector | Catalyst | Counterparty | Location

Location = any geographic place: state, city, country, power market region
           e.g. "Pennsylvania", "Maryland", "PJM Interconnection", "Texas"

### Allowed relation types (use EXACTLY these values)
HAS_CATALYST    – Company has a specific catalyst event (contract, approval, announcement)
BENEFITS_FROM   – Entity benefits from technology, policy, or market trend
SUPPLIES_TO     – One entity supplies products / services to another
PARTNERS_WITH   – Two entities have a formal partnership or agreement
EXPOSED_TO      – Company has risk or opportunity exposure to a sector or entity
OPERATES_IN     – Company operates in a specific sector or geography

### Output — return ONLY this JSON object, no markdown fences, no extra keys:
{{
  "triples": [
    {{
      "subject": "<entity name>",
      "subject_type": "<one of the six entity types>",
      "relation": "<one of the six relation types>",
      "object": "<entity name or concept>",
      "object_type": "<one of the six entity types>",
      "evidence": "<verbatim or near-verbatim sentence from the filing>",
      "source_file": "{source_file}",
      "confidence": <1.0 if explicitly stated, 0.5 if clearly implied>
    }}
  ]
}}

### Filing text
{text}
"""


# ---------------------------------------------------------------------------
# Provider abstraction — swap GeminiProvider for OllamaProvider etc.
# ---------------------------------------------------------------------------

@runtime_checkable
class LLMProvider(Protocol):
    def extract_raw(self, prompt: str) -> str:
        """Send *prompt* to the model and return a raw JSON string."""
        ...


class GeminiProvider:
    """Google Gemini LLM provider (free-tier, google-genai SDK).

    Features per-call timeout and capped retry with 429-aware backoff.
    """

    def __init__(self, api_key: str, model: str) -> None:
        """Initialise the Gemini client with a hard per-request timeout.

        Args:
            api_key: Gemini API key (from ``GEMINI_API_KEY`` env var).
            model:   Gemini model ID (e.g. ``gemini-2.5-flash``).
        """
        from google import genai
        from google.genai import types

        # http_options timeout unit is MILLISECONDS (not seconds!)
        self._client = genai.Client(
            api_key=api_key,
            http_options={"timeout": _REQUEST_TIMEOUT_MS},
        )
        self._model = model
        self._config = types.GenerateContentConfig(
            response_mime_type="application/json"
        )

    def extract_raw(self, prompt: str) -> str:
        """Call Gemini, retry up to :data:`_MAX_RETRIES` times on failure.

        Sleeps :data:`_RATE_LIMIT_SEC` before every attempt.
        Logs HTTP 429 rate-limit errors explicitly and backs off for
        :data:`_RATELIMIT_SLEEP_SEC` before retrying.

        Args:
            prompt: Full extraction prompt with filing text embedded.

        Returns:
            Raw JSON string from the model.

        Raises:
            Exception: After all retries are exhausted.
        """
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            time.sleep(_RATE_LIMIT_SEC)
            try:
                response = self._client.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=self._config,
                )
                return response.text

            except Exception as exc:
                last_exc = exc
                exc_str = str(exc)
                is_429 = (
                    "429" in exc_str
                    or "quota" in exc_str.lower()
                    or "rate" in exc_str.lower()
                )

                if is_429:
                    logger.warning(
                        "429 rate-limit on attempt %d/%d — sleeping %.0fs: %s",
                        attempt, _MAX_RETRIES, _RATELIMIT_SLEEP_SEC, exc_str[:200],
                    )
                    time.sleep(_RATELIMIT_SLEEP_SEC)
                elif attempt < _MAX_RETRIES:
                    logger.warning(
                        "LLM call attempt %d/%d failed (%s) — retry in %.0fs",
                        attempt, _MAX_RETRIES, exc_str[:120], _RETRY_SLEEP_SEC,
                    )
                    time.sleep(_RETRY_SLEEP_SEC)
                else:
                    logger.error(
                        "LLM call failed after %d attempts: %s", _MAX_RETRIES, exc_str[:200]
                    )

        raise last_exc  # type: ignore[misc]


class OllamaProvider:
    """Local Ollama LLM provider (free, no daily quota).

    No rate limiting or 429 backoff is needed since calls stay on localhost;
    only a generic retry covers transient errors (e.g. model still loading).
    """

    def __init__(self, model: str, host: str | None = None) -> None:
        """Initialise the Ollama client for an already-pulled local model.

        Args:
            model: Ollama model tag (e.g. ``"qwen3.5:9b"``); must be pulled
                   beforehand via ``ollama pull <model>``.
            host:  Ollama server URL; defaults to the client's built-in
                   ``http://localhost:11434``.
        """
        import ollama

        self._client = ollama.Client(host=host) if host else ollama.Client()
        self._model = model

    def extract_raw(self, prompt: str) -> str:
        """Call the local Ollama model, retry up to :data:`_MAX_RETRIES` times.

        Args:
            prompt: Full extraction prompt with filing text embedded.

        Returns:
            Raw JSON string from the model.

        Raises:
            Exception: After all retries are exhausted.
        """
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            try:
                response = self._client.chat(
                    model=self._model,
                    messages=[{"role": "user", "content": prompt}],
                    format="json",
                    think=False,
                    options={"num_ctx": _OLLAMA_NUM_CTX},
                )
                return response["message"]["content"]
            except Exception as exc:
                last_exc = exc
                if attempt < _MAX_RETRIES:
                    logger.warning(
                        "Ollama call attempt %d/%d failed (%s) — retry in %.0fs",
                        attempt, _MAX_RETRIES, str(exc)[:120], _RETRY_SLEEP_SEC,
                    )
                    time.sleep(_RETRY_SLEEP_SEC)
                else:
                    logger.error(
                        "Ollama call failed after %d attempts: %s", _MAX_RETRIES, str(exc)[:200]
                    )

        raise last_exc  # type: ignore[misc]


class GroqProvider:
    """Groq free-tier LLM provider (Llama 3.3 70B, JSON-mode structured output).

    Features per-call timeout and capped retry with 429-aware backoff, same
    pattern as :class:`GeminiProvider`.
    """

    def __init__(self, api_key: str, model: str) -> None:
        """Initialise the Groq client with a hard per-request timeout.

        Args:
            api_key: Groq API key (from ``GROQ_API_KEY`` env var).
            model:   Groq model ID (e.g. ``llama-3.3-70b-versatile``).
        """
        from groq import Groq

        self._client = Groq(api_key=api_key, timeout=_GROQ_REQUEST_TIMEOUT_SEC)
        self._model = model

    def extract_raw(self, prompt: str) -> str:
        """Call Groq, retry up to :data:`_MAX_RETRIES` times on failure.

        Sleeps :data:`_GROQ_RATE_LIMIT_SEC` before every attempt and forces
        JSON-mode structured output via ``response_format``.

        Args:
            prompt: Full extraction prompt with filing text embedded.

        Returns:
            Raw JSON string from the model.

        Raises:
            Exception: After all retries are exhausted.
        """
        last_exc: Exception | None = None
        for attempt in range(1, _MAX_RETRIES + 1):
            time.sleep(_GROQ_RATE_LIMIT_SEC)
            try:
                response = self._client.chat.completions.create(
                    model=self._model,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                )
                return response.choices[0].message.content

            except Exception as exc:
                last_exc = exc
                exc_str = str(exc)
                is_429 = (
                    "429" in exc_str
                    or "quota" in exc_str.lower()
                    or "rate" in exc_str.lower()
                )

                if is_429:
                    logger.warning(
                        "429 rate-limit on attempt %d/%d — sleeping %.0fs: %s",
                        attempt, _MAX_RETRIES, _RATELIMIT_SLEEP_SEC, exc_str[:200],
                    )
                    time.sleep(_RATELIMIT_SLEEP_SEC)
                elif attempt < _MAX_RETRIES:
                    logger.warning(
                        "Groq call attempt %d/%d failed (%s) — retry in %.0fs",
                        attempt, _MAX_RETRIES, exc_str[:120], _RETRY_SLEEP_SEC,
                    )
                    time.sleep(_RETRY_SLEEP_SEC)
                else:
                    logger.error(
                        "Groq call failed after %d attempts: %s", _MAX_RETRIES, exc_str[:200]
                    )

        raise last_exc  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Core extraction helpers
# ---------------------------------------------------------------------------

def _chunk_text(text: str, limit: int = _CHUNK_CHAR_LIMIT) -> list[str]:
    """Split *text* into chunks of at most *limit* chars on paragraph boundaries.

    Paragraphs (separated by blank lines) are packed greedily into chunks so
    each chunk stays under *limit*. A single paragraph longer than *limit* is
    hard-sliced since it can't be split further without losing meaning.

    Args:
        text:  Full section text to split.
        limit: Maximum characters per chunk.

    Returns:
        List of text chunks; a single-element list if *text* already fits.
    """
    if len(text) <= limit:
        return [text]

    paragraphs = text.split("\n\n")
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
        if len(para) <= limit:
            current = para
        else:
            for start in range(0, len(para), limit):
                chunks.append(para[start:start + limit])
            current = ""
    if current:
        chunks.append(current)
    return chunks


def _build_prompt(text: str, source_file: str) -> str:
    """Render the extraction prompt with filing text and source filename.

    Args:
        text:        Plain-text content of the filing.
        source_file: Filename embedded in each triple's ``source_file`` field.

    Returns:
        Formatted prompt string.
    """
    return _EXTRACTION_PROMPT.format(text=text, source_file=source_file)


def _parse_response(raw_json: str, ticker: str, source_file: str) -> ExtractionResult:
    """Parse LLM JSON and validate each triple; discard failures with a warning.

    Args:
        raw_json:    Raw JSON string from the model.
        ticker:      Ticker symbol (stored in result metadata).
        source_file: Source filename (used in log messages).

    Returns:
        :class:`ExtractionResult` with only Pydantic-valid triples.
    """
    try:
        raw = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        logger.error("%s [%s]: JSON decode failed — %s", ticker, source_file, exc)
        return ExtractionResult(ticker=ticker, source_file=source_file, triples=[])

    raw_triples: list[dict] = raw.get("triples", [])
    valid: list[Triple] = []
    for i, t in enumerate(raw_triples):
        t.setdefault("source_file", source_file)
        try:
            valid.append(Triple.model_validate(t))
        except ValidationError as exc:
            first_err = exc.errors()[0]
            logger.warning(
                "%s [%s] triple #%d discarded — field=%r msg=%r",
                ticker, source_file, i, first_err.get("loc"), first_err.get("msg"),
            )

    logger.info(
        "%s [%s]: %d/%d triples passed validation",
        ticker, source_file, len(valid), len(raw_triples),
    )
    return ExtractionResult(ticker=ticker, source_file=source_file, triples=valid)


def _dedup_triples(triples: list[Triple]) -> list[Triple]:
    """Remove exact-match duplicates by (subject, relation, object) key.

    Entity normalization (e.g. "Morgan Stanley" == "MS") is intentionally
    NOT done here — that is Neo4j MERGE's responsibility in Stage 4.

    Args:
        triples: List of validated triples (possibly with duplicates).

    Returns:
        Deduplicated list preserving first-occurrence order.
    """
    seen: set[tuple[str, str, str]] = set()
    result: list[Triple] = []
    for t in triples:
        key = (t.subject, t.relation, t.object)
        if key not in seen:
            seen.add(key)
            result.append(t)
    removed = len(triples) - len(result)
    if removed:
        logger.info("dedup: removed %d duplicate triple(s)", removed)
    return result


def extract_from_file(
    ticker: str,
    filing_path: Path,
    provider: LLMProvider,
) -> ExtractionResult | None:
    """Extract and validate triples from one filing text file.

    Large filings (10-K sections capped at 30K chars still trigger Gemini
    504/503 errors) are split into :data:`_CHUNK_CHAR_LIMIT`-sized chunks
    and extracted independently; triples from all chunks are merged. The
    file is only treated as a failure if every chunk's API call fails.

    Returns ``None`` when every chunk's LLM API call fails (network/timeout),
    so callers can distinguish a genuine API error from a response that
    simply contained zero valid triples.

    Args:
        ticker:       Ticker symbol (e.g. ``"CEG"``).
        filing_path:  Path to a ``.txt`` filing (HTML-stripped plain text).
        provider:     :class:`LLMProvider` instance to invoke.

    Returns:
        Validated :class:`ExtractionResult`, or ``None`` on total API failure.
    """
    text = filing_path.read_text(encoding="utf-8")
    chunks = _chunk_text(text)

    all_triples: list[Triple] = []
    chunk_successes = 0
    for i, chunk in enumerate(chunks, start=1):
        prompt = _build_prompt(chunk, filing_path.name)
        try:
            raw_json = provider.extract_raw(prompt)
        except Exception as exc:
            logger.error(
                "%s [%s] chunk %d/%d: LLM call failed — %s",
                ticker, filing_path.name, i, len(chunks), exc,
            )
            continue
        chunk_successes += 1
        chunk_result = _parse_response(raw_json, ticker, filing_path.name)
        all_triples.extend(chunk_result.triples)

    if chunk_successes == 0:
        return None  # None = API error; caller must NOT save this as "done"
    return ExtractionResult(ticker=ticker, source_file=filing_path.name, triples=all_triples)


# ---------------------------------------------------------------------------
# Stage 3 entry point
# ---------------------------------------------------------------------------

def run(tickers_subset: list[str] | None = None) -> dict[str, Path]:
    """Extract triples from 8-K/6-K/10-K filings for each ticker and save per-ticker JSON.

    Reads ``data/filings/{ticker}/8-K_*.txt`` (``6-K_*.txt``, ``10-K_Item*.txt``,
    ``40-F_Item*.txt``) files, calls Gemini with timeout and retry, validates each
    triple against :class:`Triple`, deduplicates exact (subject, relation, object)
    matches, and writes combined results to ``data/processed/{ticker}.json``.

    Resume is per source file, not per ticker: any filing whose filename already
    appears as a ``source_file`` in the existing JSON is skipped, so re-running
    after adding new filing types (e.g. 10-K sections) to an already-processed
    ticker only extracts the new files and merges them in.

    Args:
        tickers_subset: Tickers to process; defaults to all configured tickers.

    Returns:
        Mapping of ticker → saved JSON path (only tickers with ≥1 triple included).
    """
    cfg = config.load()
    provider_name = cfg.get("llm", {}).get("provider", "gemini")

    provider: LLMProvider
    if provider_name == "ollama":
        ollama_model = cfg["llm"]["ollama_model"]
        ollama_host = cfg["llm"].get("ollama_host")
        logger.info("Using Ollama model: %s", ollama_model)
        provider = OllamaProvider(model=ollama_model, host=ollama_host)
    elif provider_name == "gemini":
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            logger.error("GEMINI_API_KEY not set in .env — Stage 3 skipped")
            return {}
        model = os.getenv("GEMINI_MODEL") or cfg["extract"]["gemini_model"]
        logger.info("Using Gemini model: %s", model)
        provider = GeminiProvider(api_key=api_key, model=model)
    elif provider_name == "groq":
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            logger.error("GROQ_API_KEY not set in .env — Stage 3 skipped")
            return {}
        groq_model = os.getenv("GROQ_MODEL") or cfg["llm"]["groq_model"]
        logger.info("Using Groq model: %s", groq_model)
        provider = GroqProvider(api_key=api_key, model=groq_model)
    else:
        logger.error("Unknown llm.provider %r in config.yaml — Stage 3 skipped", provider_name)
        return {}

    filings_dir: Path = config.path("filings")
    processed_dir: Path = config.path("processed")
    processed_dir.mkdir(parents=True, exist_ok=True)

    ticker_list = tickers_subset or config.tickers()
    results: dict[str, Path] = {}

    for ticker in ticker_list:
        try:
            dest = processed_dir / f"{ticker}.json"
            existing_triples: list[Triple] = []
            covered_files: set[str] = set()
            if dest.exists():
                existing = json.loads(dest.read_text(encoding="utf-8"))
                existing_triples = [Triple.model_validate(t) for t in existing.get("triples", [])]
                covered_files = {t.source_file for t in existing_triples}

            ticker_dir = filings_dir / ticker
            if not ticker_dir.exists():
                logger.warning("%s: filings directory not found — skip", ticker)
                continue

            filing_files = (
                sorted(ticker_dir.glob("8-K_*.txt"))
                + sorted(ticker_dir.glob("6-K_*.txt"))
                + sorted(ticker_dir.glob("10-K_Item*.txt"))
                + sorted(ticker_dir.glob("40-F_Item*.txt"))
            )
            if not filing_files:
                logger.warning("%s: no filing text files found — skip", ticker)
                continue

            pending_files = [fp for fp in filing_files if fp.name not in covered_files]
            if not pending_files:
                print(f"[{ticker}] 이미 처리됨 ({len(existing_triples)}개 트리플) -- 스킵", flush=True)
                logger.info("%s: already processed (%d triples) — skipping", ticker, len(existing_triples))
                results[ticker] = dest
                continue

            total = len(pending_files)
            new_triples: list[Triple] = []
            api_successes = 0  # count files where the LLM actually responded

            for i, fp in enumerate(pending_files, start=1):
                form_type = fp.stem.split("_")[0]
                print(
                    f"[{ticker}] {form_type} {i}/{total} -> {fp.name} 추출 중...",
                    flush=True,
                )
                result = extract_from_file(ticker, fp, provider)
                if result is None:
                    # API failure (network/timeout) — do not count as success
                    print(f"[{ticker}] {form_type} {i}/{total} -> API 오류 (스킵)", flush=True)
                else:
                    api_successes += 1
                    new_triples.extend(result.triples)
                    print(
                        f"[{ticker}] {form_type} {i}/{total} -> 완료 ({len(result.triples)}개 트리플)",
                        flush=True,
                    )

            # Do NOT save if every single new-file API call failed — treat as network
            # failure, not as "processed", so the next run retries the same files.
            if api_successes == 0:
                logger.error(
                    "%s: all %d LLM calls failed — JSON not saved, will retry next run",
                    ticker, total,
                )
                print(f"[{ticker}] FAILED: 모든 API 호출 실패 — 저장 안 함 (다음 실행에서 재시도)\n", flush=True)
                continue

            all_triples = _dedup_triples(existing_triples + new_triples)

            combined = ExtractionResult(
                ticker=ticker,
                source_file=f"{len(filing_files)} filings",
                triples=all_triples,
            )
            dest.write_text(combined.model_dump_json(indent=2), encoding="utf-8")
            logger.info("%s: %d total triples -> %s", ticker, len(all_triples), dest)
            print(f"[{ticker}] DONE: {len(all_triples)}개 트리플 -> {dest.name}\n", flush=True)
            results[ticker] = dest

        except Exception as exc:
            logger.error("%s: extraction failed — %s", ticker, exc)

    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    subset = sys.argv[1:] if sys.argv[1:] else ["CEG"]
    saved = run(tickers_subset=subset)

    for ticker, path in saved.items():
        sep = "=" * 62
        print(f"\n{sep}")
        print(f"  {ticker}  ->  {path}")
        print(sep)
        print(path.read_text(encoding="utf-8"))
