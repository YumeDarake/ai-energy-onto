"""Stage 1-B: Download SEC EDGAR filing metadata and full text."""

from __future__ import annotations

import html as _html
import json
import logging
import os
import re
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from src import config

load_dotenv()
logger = logging.getLogger(__name__)

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{doc}"
_USER_AGENT_FALLBACK = "ai-energy-onto research@example.com"  # placeholder — SEC will eventually 403 this
_RATE_LIMIT_SEC = 0.11  # SEC fair-use: ≤10 req/s


def _headers() -> dict[str, str]:
    """Build SEC EDGAR request headers with a real contact per SEC's fair-use policy.

    Returns:
        Header dict; ``User-Agent`` comes from ``SEC_USER_AGENT`` in ``.env``,
        falling back to a placeholder that SEC will reject so the missing
        config is obvious rather than silently mislabeled.
    """
    return {"User-Agent": os.getenv("SEC_USER_AGENT", _USER_AGENT_FALLBACK)}

# Form types that count as "annual report" for text selection
_ANNUAL_FORMS = {"10-K", "20-F", "40-F"}

# 10-K section extraction -------------------------------------------------------
# Item numbers we want to extract from 10-K / 40-F filings
_WANT_ITEMS = {"1", "1A", "7"}
# Maps item ID -> output filename suffix
_SECTION_LABEL = {"1": "Item1", "1A": "Item1A", "7": "Item7"}
# Max characters saved per section (~7.5 K tokens).  60 K caused 504 timeouts.
_MAX_CHARS_PER_SECTION = 30_000

# Matches "ITEM 1", "Item 1A", "ITEM 7A" etc. at the start of a line.
# Alternation order matters: "1A" before "1", "7A" before "7"
_ITEM_HEADER = re.compile(
    r"(?:^|\n)\s*ITEM\s+"
    r"(1A|1B|1|7A|7|2|3|4|5|6|8|9A|9|1[0-5])"
    r"[\s.\-]",
    re.MULTILINE | re.IGNORECASE,
)

# Block-level HTML tags whose closing tag should become a newline so that
# Item headers survive whitespace collapsing in 10-K section extraction.
_BLOCK_TAGS = re.compile(
    r"</?\s*(?:p|div|h[1-6]|li|tr|td|th|br|section|article|header|footer)"
    r"(?:\s[^>]*)?>",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Metadata helpers (unchanged from before)
# ---------------------------------------------------------------------------

def _get_cik_map() -> dict[str, str]:
    """Fetch the SEC ticker → zero-padded CIK mapping.

    Returns:
        Dict mapping uppercase ticker to 10-digit zero-padded CIK string.
    """
    resp = requests.get(_TICKERS_URL, headers=_headers(), timeout=15)
    resp.raise_for_status()
    raw: dict[str, dict] = resp.json()
    return {
        entry["ticker"].upper(): str(entry["cik_str"]).zfill(10)
        for entry in raw.values()
    }


def fetch_submissions(cik: str) -> dict | None:
    """Download the submissions JSON for a CIK from EDGAR.

    Args:
        cik: 10-digit zero-padded CIK string.

    Returns:
        Parsed submissions dict, or ``None`` on failure.
    """
    url = _SUBMISSIONS_URL.format(cik=cik)
    try:
        time.sleep(_RATE_LIMIT_SEC)
        resp = requests.get(url, headers=_headers(), timeout=15)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        logger.error("CIK %s: submissions fetch failed — %s", cik, exc)
        return None


def filter_filings(submissions: dict, form_types: list[str]) -> list[dict]:
    """Extract filing metadata rows matching the requested form types.

    Args:
        submissions: Raw EDGAR submissions JSON for a company.
        form_types:  List of SEC form types to keep (e.g. ``["10-K", "8-K"]``).

    Returns:
        List of dicts with keys: accession, form, filed, primaryDocument.
    """
    recent = submissions.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    dates = recent.get("filingDate", [])
    docs = recent.get("primaryDocument", [])

    wanted_set = set(form_types)
    return [
        {"accession": acc, "form": frm, "filed": filed, "primaryDocument": doc}
        for frm, acc, filed, doc in zip(forms, accessions, dates, docs)
        if frm in wanted_set
    ]


def save_filings(ticker: str, filings: list[dict], out_dir: Path) -> Path:
    """Persist filtered filing metadata to JSON.

    Args:
        ticker:  Ticker symbol used as sub-directory name.
        filings: List of filing metadata dicts.
        out_dir: Base EDGAR output directory.

    Returns:
        Path to the written JSON file.
    """
    dest_dir = out_dir / ticker
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / "filings.json"
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(filings, fh, indent=2, ensure_ascii=False)
    logger.info("%s: saved %d filing records → %s", ticker, len(filings), dest)
    return dest


# ---------------------------------------------------------------------------
# Text download helpers (new)
# ---------------------------------------------------------------------------

def _build_doc_url(cik: str, accession: str, primary_doc: str) -> str:
    """Construct the EDGAR Archives URL for a specific filing document.

    Args:
        cik:         10-digit zero-padded CIK.
        accession:   Accession number with dashes (e.g. ``"0001234-24-000001"``).
        primary_doc: Filename of the primary document (e.g. ``"d123456d8k.htm"``).

    Returns:
        Full HTTPS URL to the document.
    """
    cik_int = str(int(cik))  # drop leading zeros for Archives path
    acc_nodash = accession.replace("-", "")
    return _ARCHIVES_URL.format(cik=cik_int, acc_nodash=acc_nodash, doc=primary_doc)


def _strip_html(raw: str) -> str:
    """Remove HTML markup and normalize whitespace.

    Args:
        raw: Raw HTML string.

    Returns:
        Plain-text string with HTML entities decoded and runs of whitespace collapsed.
    """
    # Remove <script> and <style> blocks entirely
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.DOTALL | re.IGNORECASE)
    # Strip remaining tags
    raw = re.sub(r"<[^>]+>", " ", raw)
    # Decode HTML entities (&amp; &nbsp; etc.)
    raw = _html.unescape(raw)
    # Collapse whitespace
    return re.sub(r"\s+", " ", raw).strip()


def _strip_html_sections(raw: str) -> str:
    """Strip HTML while preserving newlines at block-element boundaries.

    Unlike :func:`_strip_html`, this variant replaces closing block tags
    (``</p>``, ``</div>``, ``<br>``, etc.) with ``\\n`` before stripping
    remaining tags.  The result retains line breaks that mark section
    boundaries, which is required for reliable 10-K Item header detection.

    Args:
        raw: Raw HTML string from a 10-K filing document.

    Returns:
        Plain text with line-boundary newlines preserved and HTML entities
        decoded.  Runs of spaces are collapsed; multiple blank lines are
        reduced to two newlines.
    """
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.DOTALL | re.IGNORECASE)
    raw = _BLOCK_TAGS.sub("\n", raw)          # block closes → newline
    raw = re.sub(r"<[^>]+>", " ", raw)        # remaining tags → space
    raw = _html.unescape(raw)
    raw = re.sub(r"[^\S\n]+", " ", raw)       # collapse spaces (not newlines)
    raw = re.sub(r"\n{3,}", "\n\n", raw)      # max 2 consecutive newlines
    return raw.strip()


def _extract_pdf_text(content: bytes) -> str:
    """Extract plain text from PDF file bytes.

    Args:
        content: Raw PDF file bytes.

    Returns:
        Page texts joined by blank lines. Pages that fail to extract
        (scanned/image-only pages) contribute an empty string.
    """
    from io import BytesIO

    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n\n".join(pages).strip()


def fetch_filing_text(url: str) -> str | None:
    """Download a filing document and return clean plain text.

    HTML documents are stripped of markup. PDF documents (common for
    foreign-filer 6-K exhibits) have their text extracted page by page.
    Plain-text and XML documents are returned with markup stripped.

    Args:
        url: Direct URL to the filing document on sec.gov.

    Returns:
        Cleaned text string, or ``None`` on network / HTTP / parse failure.
    """
    try:
        time.sleep(_RATE_LIMIT_SEC)
        resp = requests.get(url, headers=_headers(), timeout=30)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        if "pdf" in content_type.lower() or url.lower().endswith(".pdf"):
            return _extract_pdf_text(resp.content)
        # HTML, XML, or plain text — strip any markup that may be present
        return _strip_html(resp.text)
    except Exception as exc:
        logger.error("Text fetch failed %s — %s", url, exc)
        return None


def fetch_exhibit_urls(cik: str, accession: str, primary_doc: str, max_exhibits: int) -> list[str]:
    """List exhibit document URLs for an accession, excluding the primary document.

    Foreign private issuers (6-K) often file only a thin cover sheet as the
    primary document, with the substantive press release / MD&A in a
    separate exhibit (e.g. EX-99.1, as HTML or PDF). This walks the
    accession's directory index to find those exhibits.

    Args:
        cik:          10-digit zero-padded CIK.
        accession:    Accession number with dashes.
        primary_doc:  Filename of the primary document, excluded from results.
        max_exhibits: Maximum number of exhibit URLs to return.

    Returns:
        URLs of exhibit documents (.htm/.html/.pdf), excluding the primary
        document, index pages, and non-text assets (images, XML schemas).
    """
    cik_int = str(int(cik))
    acc_nodash = accession.replace("-", "")
    index_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/index.json"
    try:
        time.sleep(_RATE_LIMIT_SEC)
        resp = requests.get(index_url, headers=_headers(), timeout=15)
        resp.raise_for_status()
        items = resp.json().get("directory", {}).get("item", [])
    except Exception as exc:
        logger.warning("Exhibit index fetch failed %s/%s — %s", cik, accession, exc)
        return []

    exhibit_names = [
        item["name"] for item in items
        if item["name"] != primary_doc
        and item["name"].lower().endswith((".htm", ".html", ".pdf"))
        and "index" not in item["name"].lower()
    ][:max_exhibits]
    return [_build_doc_url(cik, accession, name) for name in exhibit_names]


def select_texts_to_fetch(filings: list[dict], n_8k: int = 3) -> list[dict]:
    """Pick the filings whose text will be downloaded.

    Selection: up to ``n_8k`` most-recent 8-K filings (event-driven,
    concise — ideal for catalyst extraction) plus the single most-recent
    annual report (10-K or 20-F).

    Args:
        filings: Metadata list already filtered to allowed form types
                 (sorted newest-first as EDGAR returns them).
        n_8k:    Maximum number of 8-K documents to include.

    Returns:
        Subset of ``filings`` selected for text download.
    """
    eights = [f for f in filings if f["form"] in {"8-K", "6-K"} and f.get("primaryDocument")][:n_8k]
    annual = [f for f in filings if f["form"] in _ANNUAL_FORMS and f.get("primaryDocument")][:1]
    return eights + annual


def save_filing_text(
    ticker: str, filing: dict, text: str, out_dir: Path, max_chars: int, suffix: str = ""
) -> Path:
    """Write cleaned filing text to ``data/filings/{ticker}/{form}_{accession}{suffix}.txt``.

    Args:
        ticker:    Ticker symbol (used as sub-directory name).
        filing:    Metadata dict with ``form`` and ``accession`` keys.
        text:      Cleaned plain text to save.
        out_dir:   Base filings output directory.
        max_chars: Maximum characters to write (text is truncated if longer).
        suffix:    Filename suffix before ``.txt`` (e.g. ``"_ex1"`` for an
                    exhibit document), default "" keeps the primary-doc name.

    Returns:
        Path to the written ``.txt`` file.
    """
    ticker_dir = out_dir / ticker
    ticker_dir.mkdir(parents=True, exist_ok=True)
    safe_acc = filing["accession"].replace("/", "_")
    dest = ticker_dir / f"{filing['form']}_{safe_acc}{suffix}.txt"
    dest.write_text(text[:max_chars], encoding="utf-8")
    return dest


# ---------------------------------------------------------------------------
# 10-K section extraction
# ---------------------------------------------------------------------------

def _extract_10k_sections(text: str) -> dict[str, str]:
    """Split 10-K plain text into Item sections using regex header detection.

    Uses the longest match per item number so that Table-of-Contents one-liners
    are ignored in favour of the actual section bodies.

    Args:
        text: Plain-text content of a stripped 10-K or 40-F document.

    Returns:
        Dict mapping item ID ("1", "1A", "7") to section text, each capped at
        :data:`_MAX_CHARS_PER_SECTION`.  Sections shorter than 500 chars are
        treated as TOC entries and skipped.
    """
    matches = list(_ITEM_HEADER.finditer(text))
    best: dict[str, tuple[str, int]] = {}  # item_id -> (content, original_length)

    for i, m in enumerate(matches):
        item_id = m.group(1)
        if item_id not in _WANT_ITEMS:
            continue
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        content = text[start:end].strip()
        # Skip TOC entries (short) — keep only the longest occurrence per item
        if len(content) >= 500 and (item_id not in best or len(content) > best[item_id][1]):
            best[item_id] = (content[:_MAX_CHARS_PER_SECTION], len(content))

    return {k: v[0] for k, v in best.items()}


# ---------------------------------------------------------------------------
# Public run functions
# ---------------------------------------------------------------------------

def run() -> dict[str, Path]:
    """Fetch and save EDGAR filing metadata for all configured tickers.

    Returns:
        Mapping of ticker → saved JSON path for successful fetches.
    """
    cfg = config.load()
    form_types: list[str] = cfg["ingest"]["edgar_form_types"]
    out_dir: Path = config.path("raw_edgar")

    try:
        cik_map = _get_cik_map()
    except Exception as exc:
        logger.error("Failed to load SEC CIK map: %s", exc)
        return {}

    results: dict[str, Path] = {}
    for ticker in config.tickers():
        cik = cik_map.get(ticker.upper())
        if not cik:
            logger.warning("%s: CIK not found in SEC ticker map", ticker)
            continue

        submissions = fetch_submissions(cik)
        if submissions is None:
            continue

        filings = filter_filings(submissions, form_types)
        if not filings:
            logger.warning("%s: no filings found for forms %s", ticker, form_types)
            continue

        results[ticker] = save_filings(ticker, filings, out_dir)

    logger.info("EDGAR metadata complete: %d/%d succeeded", len(results), len(config.tickers()))
    return results


def run_texts(tickers_subset: list[str] | None = None) -> dict[str, list[Path]]:
    """Download actual filing text for configured (or specified) tickers.

    Reads previously saved metadata from ``data/raw/edgar/{ticker}/filings.json``
    and downloads the body text of selected filings to ``data/filings/{ticker}/``.

    Args:
        tickers_subset: Optional list of tickers to process; defaults to all
                        configured tickers.

    Returns:
        Mapping of ticker → list of saved ``.txt`` paths.
    """
    cfg = config.load()
    ticker_list: list[str] = tickers_subset or config.tickers()
    n_8k: int = cfg["ingest"].get("edgar_text_8k_count", 3)
    max_chars: int = cfg["ingest"].get("edgar_text_max_chars", 200_000)
    exhibit_forms: set[str] = set(cfg["ingest"].get("edgar_exhibit_form_types", []))
    max_exhibits: int = cfg["ingest"].get("edgar_exhibit_max_per_filing", 2)
    edgar_dir: Path = config.path("raw_edgar")
    filings_dir: Path = config.path("filings")

    try:
        cik_map = _get_cik_map()
    except Exception as exc:
        logger.error("Failed to load SEC CIK map: %s", exc)
        return {}

    results: dict[str, list[Path]] = {}
    for ticker in ticker_list:
        try:
            cik = cik_map.get(ticker.upper())
            if not cik:
                logger.warning("%s: CIK not found", ticker)
                continue

            meta_file = edgar_dir / ticker / "filings.json"
            if not meta_file.exists():
                logger.warning("%s: metadata missing — run edgar.run() first", ticker)
                continue

            with open(meta_file, encoding="utf-8") as fh:
                all_filings: list[dict] = json.load(fh)

            to_fetch = select_texts_to_fetch(all_filings, n_8k=n_8k)
            if not to_fetch:
                logger.warning("%s: no 8-K or annual filings available", ticker)
                continue

            saved: list[Path] = []
            for filing in to_fetch:
                url = _build_doc_url(cik, filing["accession"], filing["primaryDocument"])
                text = fetch_filing_text(url)
                if text:
                    dest = save_filing_text(ticker, filing, text, filings_dir, max_chars)
                    saved.append(dest)
                    logger.info(
                        "%s [%s %s]: %d chars → %s",
                        ticker, filing["form"], filing["filed"], min(len(text), max_chars), dest.name,
                    )

                if filing["form"] not in exhibit_forms:
                    continue
                exhibit_urls = fetch_exhibit_urls(
                    cik, filing["accession"], filing["primaryDocument"], max_exhibits
                )
                for i, ex_url in enumerate(exhibit_urls, start=1):
                    try:
                        ex_text = fetch_filing_text(ex_url)
                        if not ex_text:
                            continue
                        ex_dest = save_filing_text(
                            ticker, filing, ex_text, filings_dir, max_chars, suffix=f"_ex{i}"
                        )
                        saved.append(ex_dest)
                        logger.info(
                            "%s [%s %s]: exhibit %d, %d chars → %s",
                            ticker, filing["form"], filing["filed"],
                            i, min(len(ex_text), max_chars), ex_dest.name,
                        )
                    except Exception as exc:
                        logger.warning(
                            "%s [%s %s]: exhibit %d fetch failed — %s",
                            ticker, filing["form"], filing["filed"], i, exc,
                        )

            results[ticker] = saved

        except Exception as exc:
            logger.error("%s: text download failed — %s", ticker, exc)

    total = sum(len(v) for v in results.values())
    logger.info("EDGAR text complete: %d files across %d tickers", total, len(results))
    return results


def run_10k_sections(tickers_subset: list[str] | None = None) -> dict[str, list[Path]]:
    """Download full 10-K/40-F text and save Item 1 / 1A / 7 as separate files.

    Re-downloads the primary document without the 200 K char cap used by
    :func:`run_texts`, so that MD&A (Item 7) — which appears late in the
    document — is always captured.  Each section is capped at
    :data:`_MAX_CHARS_PER_SECTION` characters before saving.

    When section parsing fails (e.g. unusual 40-F structure), the function
    falls back to writing a truncated full-text file for that section slot.

    Output filename pattern: ``data/filings/{ticker}/{form}_Item{N}.txt``

    Args:
        tickers_subset: Tickers to process; defaults to all configured tickers.

    Returns:
        Mapping of ticker -> list of saved section file paths.
    """
    import sys as _sys
    if hasattr(_sys.stdout, "reconfigure"):
        _sys.stdout.reconfigure(encoding="utf-8")

    edgar_dir: Path = config.path("raw_edgar")
    filings_dir: Path = config.path("filings")
    ticker_list = tickers_subset or config.tickers()
    results: dict[str, list[Path]] = {}

    try:
        cik_map = _get_cik_map()
    except Exception as exc:
        logger.error("Failed to load SEC CIK map: %s", exc)
        return {}

    for ticker in ticker_list:
        try:
            cik = cik_map.get(ticker.upper())
            if not cik:
                logger.warning("%s: CIK not found", ticker)
                continue

            meta_file = edgar_dir / ticker / "filings.json"
            if not meta_file.exists():
                logger.warning("%s: filings metadata missing — run edgar.run() first", ticker)
                continue

            with open(meta_file, encoding="utf-8") as fh:
                all_filings: list[dict] = json.load(fh)

            annual = [
                f for f in all_filings
                if f["form"] in _ANNUAL_FORMS and f.get("primaryDocument")
            ][:1]
            if not annual:
                logger.warning("%s: no 10-K/40-F filing found", ticker)
                continue

            filing = annual[0]
            form_type = filing["form"]
            url = _build_doc_url(cik, filing["accession"], filing["primaryDocument"])

            print(f"[{ticker}] {form_type} ({filing['filed']}) 다운로드 중...", flush=True)
            # Use section-aware stripper so Item headers survive whitespace collapse
            try:
                import time as _time
                _time.sleep(_RATE_LIMIT_SEC)
                _resp = __import__("requests").get(url, headers=_headers(), timeout=60)
                _resp.raise_for_status()
                text = _strip_html_sections(_resp.text)
            except Exception as _exc:
                logger.error("%s: 10-K download failed — %s", ticker, _exc)
                text = None
            if not text:
                logger.error("%s: 10-K download failed", ticker)
                print(f"[{ticker}] 다운로드 실패\n", flush=True)
                continue

            print(f"[{ticker}] {len(text):,}자 수신 -> 섹션 파싱 중...", flush=True)
            sections = _extract_10k_sections(text)

            ticker_dir = filings_dir / ticker
            ticker_dir.mkdir(parents=True, exist_ok=True)
            saved: list[Path] = []

            for item_id, label in _SECTION_LABEL.items():
                dest = ticker_dir / f"{form_type}_{label}.txt"
                if item_id in sections:
                    dest.write_text(sections[item_id], encoding="utf-8")
                    saved.append(dest)
                    logger.info(
                        "%s [%s]: %d chars -> %s",
                        ticker, label, len(sections[item_id]), dest.name,
                    )
                    print(
                        f"  [{ticker}] {label}: {len(sections[item_id]):,}자 -> {dest.name}",
                        flush=True,
                    )
                else:
                    logger.warning("%s: %s section not found — saving truncated full text", ticker, label)
                    dest.write_text(text[:_MAX_CHARS_PER_SECTION], encoding="utf-8")
                    saved.append(dest)
                    print(
                        f"  [{ticker}] {label}: 섹션 미검출 -> 전문 {_MAX_CHARS_PER_SECTION:,}자 저장",
                        flush=True,
                    )

            results[ticker] = saved
            print(f"[{ticker}] {len(saved)}/3 섹션 저장\n", flush=True)

        except Exception as exc:
            logger.error("%s: 10-K section extraction failed — %s", ticker, exc)
            print(f"[{ticker}] FAILED: {exc}\n", flush=True)

    return results


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    subset = sys.argv[1:] or None
    run()
    run_texts(subset)
    run_10k_sections(subset)
