"""Stage 1-B: Download SEC EDGAR filing metadata and full text."""

from __future__ import annotations

import html as _html
import json
import logging
import re
import time
from pathlib import Path

import requests

from src import config

logger = logging.getLogger(__name__)

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc_nodash}/{doc}"
_HEADERS = {"User-Agent": "ai-energy-onto research@example.com"}
_RATE_LIMIT_SEC = 0.11  # SEC fair-use: ≤10 req/s

# Form types that count as "annual report" for text selection
_ANNUAL_FORMS = {"10-K", "20-F", "40-F"}


# ---------------------------------------------------------------------------
# Metadata helpers (unchanged from before)
# ---------------------------------------------------------------------------

def _get_cik_map() -> dict[str, str]:
    """Fetch the SEC ticker → zero-padded CIK mapping.

    Returns:
        Dict mapping uppercase ticker to 10-digit zero-padded CIK string.
    """
    resp = requests.get(_TICKERS_URL, headers=_HEADERS, timeout=15)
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
        resp = requests.get(url, headers=_HEADERS, timeout=15)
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


def fetch_filing_text(url: str) -> str | None:
    """Download a filing document and return clean plain text.

    HTML documents are stripped of markup. Plain-text and XML documents
    are returned as-is (XML tags are stripped the same way).

    Args:
        url: Direct URL to the filing document on sec.gov.

    Returns:
        Cleaned text string, or ``None`` on network / HTTP failure.
    """
    try:
        time.sleep(_RATE_LIMIT_SEC)
        resp = requests.get(url, headers=_HEADERS, timeout=30)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        raw = resp.text
        if "html" in content_type or url.lower().endswith((".htm", ".html")):
            return _strip_html(raw)
        # XML or plain text — strip any markup that may be present
        return _strip_html(raw)
    except Exception as exc:
        logger.error("Text fetch failed %s — %s", url, exc)
        return None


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


def save_filing_text(ticker: str, filing: dict, text: str, out_dir: Path, max_chars: int) -> Path:
    """Write cleaned filing text to ``data/filings/{ticker}/{form}_{accession}.txt``.

    Args:
        ticker:    Ticker symbol (used as sub-directory name).
        filing:    Metadata dict with ``form`` and ``accession`` keys.
        text:      Cleaned plain text to save.
        out_dir:   Base filings output directory.
        max_chars: Maximum characters to write (text is truncated if longer).

    Returns:
        Path to the written ``.txt`` file.
    """
    ticker_dir = out_dir / ticker
    ticker_dir.mkdir(parents=True, exist_ok=True)
    safe_acc = filing["accession"].replace("/", "_")
    dest = ticker_dir / f"{filing['form']}_{safe_acc}.txt"
    dest.write_text(text[:max_chars], encoding="utf-8")
    return dest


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

            results[ticker] = saved

        except Exception as exc:
            logger.error("%s: text download failed — %s", ticker, exc)

    total = sum(len(v) for v in results.values())
    logger.info("EDGAR text complete: %d files across %d tickers", total, len(results))
    return results


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    subset = sys.argv[1:] or None
    run()
    run_texts(subset)
