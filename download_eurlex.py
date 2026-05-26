#!/usr/bin/env python3
"""
EU Law Data Downloader (download_eurlex.py)
============================================

Downloads EU legislation from EUR-Lex using their CELLAR SPARQL endpoint
and REST API. Fetches regulations, directives, and decisions.

Data is saved to data/raw/{document_type}/{celex_id}/
  - metadata.json: document metadata (title, date, type, etc.)
  - text.txt: full text of the legislation

The script is resumable - already downloaded documents are skipped.

Usage:
    python download_eurlex.py [options]
    
    # Download recent regulations (last 5 years)
    python download_eurlex.py --type regulation --years 5
    
    # Download all directives
    python download_eurlex.py --type directive --years 20
    
    # Download everything (regulations, directives, decisions)
    python download_eurlex.py --type all --years 10

Environment:
    EU_LAW_DATA_DIR    Root data directory (default: ./data)
"""

import argparse
import json
import logging
import os
import re
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))

# EUR-Lex SPARQL endpoint (primary)
CELLAR_SPARQL = "https://publications.europa.eu/webapi/rdf/sparql"

# EU Open Data Portal SPARQL (fallback - more reliable)
OPEN_DATA_SPARQL = "https://data.europa.eu/sparql"

# EUR-Lex document base URL
EURLEX_BASE = "https://eur-lex.europa.eu"

# Rate limiting - slow burn mode to avoid WAF blocking
REQUEST_DELAY = 3.0  # seconds between requests (increased for slow burn)
SLOW_BURN_DELAY = 30.0  # seconds delay after WAF block detected
WAF_BACKOFF_MAX = 600  # max backoff (10 minutes) after repeated WAF blocks
MAX_RETRIES = 3
BACKOFF_FACTOR = 2.0
RETRY_STATUSES = [429, 500, 502, 503, 504]
TIMEOUT = (15, 120)  # (connect, read) seconds

# WAF tracking
_waf_consecutive_blocks = 0
_last_waf_time = 0

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("download_eurlex")

# ---------------------------------------------------------------------------
# Graceful shutdown
# ---------------------------------------------------------------------------

_shutdown = False


def _signal_handler(signum, frame):
    global _shutdown
    if _shutdown:
        log.warning("Force quit.")
        sys.exit(1)
    log.info("Shutdown requested — will stop after current download...")
    _shutdown = True


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

# ---------------------------------------------------------------------------
# HTTP Session
# ---------------------------------------------------------------------------


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": "EU-Law-Fairness-Analyzer/1.0 (Research Project)",
        "Accept": "application/json, text/html, text/plain",
    })
    retry = Retry(
        total=MAX_RETRIES,
        backoff_factor=BACKOFF_FACTOR,
        status_forcelist=RETRY_STATUSES,
        allowed_methods=["GET", "POST"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


# ---------------------------------------------------------------------------
# SPARQL Queries
# ---------------------------------------------------------------------------

# Query to find legislation documents - ENACTED only (no proposals/preparatory)
# CELEX codes starting with 3 = binding acts, 5 = preparatory acts
# We filter for 3xxxx to get only enacted legislation
# Exclude corrigenda R(01), R(02), etc. which don't have standalone text
SPARQL_LEGISLATION = """
PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

SELECT DISTINCT ?celex ?title ?date ?type WHERE {{
  ?work cdm:work_is_about_concept_eurovoc ?subject .
  ?work cdm:resource_legal_id_celex ?celex .
  ?work cdm:work_date_document ?date .
  ?work cdm:work_has_resource-type ?typeUri .
  
  OPTIONAL {{ ?work cdm:work_title ?title . FILTER(lang(?title) = "en") }}
  
  # Only enacted legislation (CELEX starting with 3), not proposals (5)
  FILTER(STRSTARTS(?celex, "3"))
  
  # Exclude corrigenda (corrections) - they don't have standalone text
  # Corrigenda have patterns like R(01), R(02), etc.
  FILTER(!REGEX(?celex, "R\\\\(\\\\d+\\\\)$"))
  
  # Filter by document type
  {type_filter}
  
  # Filter by date - not too recent (allow 3 months for publication)
  FILTER(?date >= "{min_date}"^^xsd:date && ?date <= "{max_date}"^^xsd:date)
  
  BIND(REPLACE(STR(?typeUri), ".*resource-type/", "") AS ?type)
}}
ORDER BY DESC(?date)
LIMIT {limit}
OFFSET {offset}
"""

# Document type filters
TYPE_FILTERS = {
    "regulation": 'FILTER(CONTAINS(STR(?typeUri), "REG") || CONTAINS(STR(?celex), "R"))',
    "directive": 'FILTER(CONTAINS(STR(?typeUri), "DIR") || CONTAINS(STR(?celex), "L"))',
    "decision": 'FILTER(CONTAINS(STR(?typeUri), "DEC") || CONTAINS(STR(?celex), "D"))',
    "all": "",  # No filter
}


def query_legislation(
    session: requests.Session,
    doc_type: str = "all",
    years: int = 10,
    limit: int = 1000,
    offset: int = 0,
) -> list[dict]:
    """Query EUR-Lex SPARQL endpoint for legislation documents."""
    
    from datetime import timedelta
    
    min_date = f"{datetime.now().year - years}-01-01"
    # Don't fetch docs from last 3 months (may not be fully published)
    max_date = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
    type_filter = TYPE_FILTERS.get(doc_type, "")
    
    query = SPARQL_LEGISLATION.format(
        type_filter=type_filter,
        min_date=min_date,
        max_date=max_date,
        limit=limit,
        offset=offset,
    )
    
    log.debug(f"SPARQL query:\n{query}")
    
    try:
        resp = session.post(
            CELLAR_SPARQL,
            data={"query": query},
            headers={"Accept": "application/sparql-results+json"},
            timeout=TIMEOUT,
        )
        
        if not resp.ok:
            log.warning(f"SPARQL query failed: {resp.status_code}")
            return []
        
        data = resp.json()
        results = []
        
        for binding in data.get("results", {}).get("bindings", []):
            celex = binding.get("celex", {}).get("value", "")
            title = binding.get("title", {}).get("value", "")
            date = binding.get("date", {}).get("value", "")
            doc_type_val = binding.get("type", {}).get("value", "")
            
            if celex:
                results.append({
                    "celex": celex,
                    "title": title or celex,
                    "date": date,
                    "type": doc_type_val,
                })
        
        return results
        
    except Exception as e:
        log.error(f"SPARQL query error: {e}")
        return []


# ---------------------------------------------------------------------------
# Alternative: Direct scraping of EUR-Lex search results
# ---------------------------------------------------------------------------

def search_eurlex_web(
    session: requests.Session,
    doc_type: str = "regulation",
    years: int = 10,
    page: int = 1,
) -> list[dict]:
    """
    Alternative: scrape EUR-Lex search results page.
    More reliable than SPARQL for getting actual document links.
    Uses the "in force" filter to get only active legislation.
    """
    
    # Map doc types to EUR-Lex search codes
    type_codes = {
        "regulation": "REG",
        "directive": "DIR",
        "decision": "DEC",
    }
    
    min_year = datetime.now().year - years
    max_year = datetime.now().year - 1  # Exclude current year (incomplete)
    
    # EUR-Lex search URL with "in force" filter for substantive legislation
    search_url = (
        f"{EURLEX_BASE}/search.html?"
        f"SUBDOM_INIT=LEGISLATION&"
        f"DTS_SUBDOM=LEGISLATION&"
        f"type=advanced&"
        f"qid=1&"
        f"FM_CODED={type_codes.get(doc_type, 'REG')}&"
        f"DD_YEAR={min_year}&"
        f"DD_YEAR_MAX={max_year}&"
        f"LF_FORCE=true&"  # In force only
        f"sortOne=DD_DATE&"
        f"sortOneOrder=desc&"
        f"page={page}"
    )
    
    try:
        resp = session.get(search_url, timeout=TIMEOUT)
        if not resp.ok:
            log.warning(f"Search failed: {resp.status_code}")
            return []
        
        soup = BeautifulSoup(resp.text, "lxml")
        results = []
        
        # Find search result items
        for item in soup.select(".SearchResult"):
            link = item.select_one("a[href*='legal-content']")
            if not link:
                continue
            
            href = link.get("href", "")
            title = link.get_text(strip=True)
            
            # Extract CELEX from URL
            celex_match = re.search(r"/(\d{5}[A-Z]\d{4})(?:/|$)", href)
            celex = celex_match.group(1) if celex_match else ""
            
            if celex or href:
                results.append({
                    "celex": celex,
                    "title": title,
                    "url": href if href.startswith("http") else f"{EURLEX_BASE}{href}",
                })
        
        return results
        
    except Exception as e:
        log.error(f"Search scraping error: {e}")
        return []


# ---------------------------------------------------------------------------
# Fallback: Generate CELEX candidates when SPARQL is unavailable
# ---------------------------------------------------------------------------

def generate_celex_candidates(
    doc_type: str = "regulation",
    years: int = 10,
    max_number: int = 3000,
) -> list[dict]:
    """
    Generate candidate CELEX IDs to try when SPARQL endpoint is down.
    
    CELEX format: 3{year}{type}{number}
    - 3: prefix for binding acts
    - year: 4 digits  
    - type: R=Regulation, L=Directive, D=Decision
    - number: 4 digits, zero-padded
    
    This generates candidates that may or may not exist - the download
    function will skip 404s gracefully.
    """
    type_codes = {
        "regulation": "R",
        "directive": "L", 
        "decision": "D",
    }
    
    candidates = []
    current_year = datetime.now().year
    
    # Generate for each year, from newest to oldest
    for year_offset in range(years):
        year = current_year - year_offset
        
        # Most legislation numbers are under 3000, start from high numbers
        # (recent legislation tends to have higher numbers)
        for num in range(max_number, 0, -1):
            for dtype, tcode in type_codes.items():
                if doc_type != "all" and dtype != doc_type:
                    continue
                    
                celex = f"3{year}{tcode}{num:04d}"
                candidates.append({
                    "celex": celex,
                    "title": f"[Candidate] {celex}",
                    "date": f"{year}-01-01",
                    "type": dtype,
                    "is_candidate": True,  # Flag that this is a guess
                })
    
    return candidates


# ---------------------------------------------------------------------------
# Document Download
# ---------------------------------------------------------------------------

def _handle_waf_backoff() -> float:
    """Calculate and apply WAF backoff delay. Returns delay used."""
    global _waf_consecutive_blocks, _last_waf_time
    
    current_time = time.time()
    
    # If last WAF was recent (< 5 min), increase consecutive count
    if current_time - _last_waf_time < 300:
        _waf_consecutive_blocks += 1
    else:
        _waf_consecutive_blocks = 1
    
    _last_waf_time = current_time
    
    # Exponential backoff: 30s, 60s, 120s, 240s, 480s, max 600s
    delay = min(SLOW_BURN_DELAY * (2 ** (_waf_consecutive_blocks - 1)), WAF_BACKOFF_MAX)
    
    log.warning(f"WAF block detected (#{_waf_consecutive_blocks}). Waiting {delay:.0f}s...")
    time.sleep(delay)
    
    return delay


def _reset_waf_counter():
    """Reset WAF counter after successful download."""
    global _waf_consecutive_blocks
    _waf_consecutive_blocks = max(0, _waf_consecutive_blocks - 1)


# ---------------------------------------------------------------------------
# Cellar API (alternative - no WAF restrictions)
# ---------------------------------------------------------------------------

CELLAR_BASE = "http://publications.europa.eu/resource/celex"

# Suppress BeautifulSoup XML warning
import warnings
from bs4 import XMLParsedAsHTMLWarning
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)


def download_document_text_cellar(
    session: requests.Session,
    celex: str,
) -> Optional[str]:
    """Download document text using the Cellar API (no WAF issues).
    
    The Cellar API at publications.europa.eu is more lenient than EUR-Lex
    and doesn't have aggressive WAF blocking.
    """
    # Skip corrigenda (corrections) - they don't have standalone text
    if re.search(r"R\(\d+\)$", celex):
        log.debug(f"Skipping corrigendum: {celex}")
        return None
    
    url = f"{CELLAR_BASE}/{celex}"
    
    headers = {
        "Accept": "application/xhtml+xml,text/html",
        "Accept-Language": "eng",
        "User-Agent": "Mozilla/5.0 (compatible; EULawResearch/1.0)",
    }
    
    try:
        resp = session.get(url, timeout=TIMEOUT, headers=headers, allow_redirects=True)
        
        if resp.status_code == 404:
            log.debug(f"Document not found in Cellar: {celex}")
            return None
        
        if not resp.ok:
            log.warning(f"Cellar error for {celex}: {resp.status_code}")
            return None
        
        soup = BeautifulSoup(resp.text, "lxml")
        
        # Cellar returns well-structured XHTML, find the body
        body = soup.find("body")
        if not body:
            log.warning(f"No body in Cellar response for {celex}")
            return None
        
        # Remove scripts, styles, navigation
        for tag in body.find_all(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        
        text = body.get_text(separator="\n", strip=True)
        
        # Basic cleanup
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]+", " ", text)
        
        # Check minimum length
        if len(text.strip()) < 500:
            log.debug(f"Cellar content too short for {celex}: {len(text)} chars")
            return None
        
        return text.strip()
        
    except Exception as e:
        log.error(f"Cellar error for {celex}: {e}")
        return None


def download_document_text(
    session: requests.Session,
    celex: str,
    slow_burn: bool = False,
) -> Optional[str]:
    """Download the full text of a legislation document.
    
    If slow_burn=True, will retry with long delays on WAF blocks.
    """
    global _waf_consecutive_blocks
    
    # Skip corrigenda (corrections) - they don't have standalone text
    # These have suffixes like R(01), R(02), R(03)
    if re.search(r"R\(\d+\)$", celex):
        log.debug(f"Skipping corrigendum: {celex}")
        return None
    
    # EUR-Lex HTML URL for document
    # Format: https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32023R0001
    url = f"{EURLEX_BASE}/legal-content/EN/TXT/HTML/?uri=CELEX:{celex}"
    
    # Better headers to avoid WAF blocking
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Cache-Control": "no-cache",
    }
    
    max_attempts = 10 if slow_burn else 3
    
    try:
        for attempt in range(max_attempts):
            if _shutdown:
                return None
            
            resp = session.get(url, timeout=TIMEOUT, headers=headers)
            
            # Handle WAF challenge (202)
            if resp.status_code == 202:
                if slow_burn:
                    _handle_waf_backoff()
                    continue
                else:
                    log.debug(f"WAF challenge for {celex}, attempt {attempt+1}")
                    time.sleep(2 + attempt * 2)
                    continue
            
            if resp.status_code == 404:
                # Try alternative URL format
                url = f"{EURLEX_BASE}/legal-content/EN/TXT/?uri=CELEX:{celex}"
                resp = session.get(url, timeout=TIMEOUT, headers=headers)
            
            break
        
        if not resp.ok or resp.status_code == 202:
            log.warning(f"Failed to download {celex}: {resp.status_code}")
            return None
        
        # Successful download - reset WAF counter
        _reset_waf_counter()
        
        soup = BeautifulSoup(resp.text, "lxml")
        
        # Extract main content - EUR-Lex uses various containers
        content = soup.select_one("#document1") or soup.select_one(".texte") or soup.select_one(".eli-main-content") or soup.select_one("body")
        
        if not content:
            log.warning(f"No content found for {celex}")
            return None
        
        # Check if this is an error/redirect page
        page_text = content.get_text()
        if "not available" in page_text.lower() or "document not found" in page_text.lower():
            log.debug(f"Document not available: {celex}")
            return None
        
        # Clean up the text
        # Remove scripts and styles
        for tag in content.find_all(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        
        text = content.get_text(separator="\n", strip=True)
        
        # Basic cleanup
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]+", " ", text)
        
        # Check minimum length before returning
        if len(text.strip()) < 500:
            log.debug(f"Content too short for {celex}: {len(text)} chars")
            return None
        
        return text.strip()
        
    except Exception as e:
        log.error(f"Error downloading {celex}: {e}")
        return None


def download_document_metadata(
    session: requests.Session,
    celex: str,
) -> Optional[dict]:
    """Download metadata for a legislation document."""
    
    # EUR-Lex metadata URL
    url = f"{EURLEX_BASE}/legal-content/EN/ALL/?uri=CELEX:{celex}"
    
    try:
        resp = session.get(url, timeout=TIMEOUT)
        if not resp.ok:
            return None
        
        soup = BeautifulSoup(resp.text, "lxml")
        
        metadata = {
            "celex": celex,
            "downloaded": datetime.now(timezone.utc).isoformat(),
        }
        
        # Extract title
        title_elem = soup.select_one("title") or soup.select_one("h1")
        if title_elem:
            metadata["title"] = title_elem.get_text(strip=True)
        
        # Extract date
        date_elem = soup.select_one(".date-document, [itemprop='datePublished']")
        if date_elem:
            metadata["date"] = date_elem.get_text(strip=True)
        
        # Extract document type from CELEX
        if len(celex) >= 6:
            type_char = celex[5]
            type_map = {"R": "regulation", "L": "directive", "D": "decision"}
            metadata["type"] = type_map.get(type_char, "other")
        
        return metadata
        
    except Exception as e:
        log.debug(f"Metadata fetch error for {celex}: {e}")
        return {"celex": celex, "downloaded": datetime.now(timezone.utc).isoformat()}


# ---------------------------------------------------------------------------
# Sentinel / Progress Tracking
# ---------------------------------------------------------------------------

def read_download_progress(data_dir: Path) -> set:
    """Read set of already downloaded CELEX IDs.
    
    Combines:
    1. Progress file (download_progress.json)
    2. Actual filesystem scan (existing text.txt files)
    """
    downloaded = set()
    
    # Read from progress file
    sentinel = data_dir / "raw" / "_download_progress.json"
    if sentinel.exists():
        try:
            data = json.loads(sentinel.read_text())
            downloaded.update(data.get("downloaded", []))
        except (json.JSONDecodeError, OSError):
            pass
    
    # Scan filesystem for existing downloads
    raw_dir = data_dir / "raw"
    for type_dir in raw_dir.iterdir():
        if not type_dir.is_dir() or type_dir.name.startswith("_"):
            continue
        for doc_dir in type_dir.iterdir():
            if doc_dir.is_dir() and (doc_dir / "text.txt").exists():
                downloaded.add(doc_dir.name)
    
    return downloaded


def save_download_progress(data_dir: Path, downloaded: set):
    """Save download progress to sentinel file."""
    sentinel = data_dir / "raw" / "_download_progress.json"
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    
    tmp = sentinel.with_suffix(".tmp")
    tmp.write_text(json.dumps({
        "downloaded": sorted(downloaded),
        "updated": datetime.now(timezone.utc).isoformat(),
        "count": len(downloaded),
    }, indent=2))
    tmp.replace(sentinel)


# ---------------------------------------------------------------------------
# Main Download Logic
# ---------------------------------------------------------------------------

def download_all(
    doc_type: str = "regulation",
    years: int = 10,
    max_docs: int = 0,  # 0 = unlimited
    dry_run: bool = False,
    slow_burn: bool = False,
    cellar_only: bool = False,
    fast: bool = False,
):
    """Main download function.
    
    If slow_burn=True, will retry with long delays when WAF blocks occur,
    allowing downloads to complete over hours/days.
    
    If cellar_only=True, will only use Cellar API (faster, no WAF issues).
    
    If fast=True, uses 0.5s delay between requests (use with cellar_only).
    """
    global REQUEST_DELAY
    
    if fast:
        REQUEST_DELAY = 0.5
    
    raw_dir = DATA_DIR / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    
    session = build_session()
    downloaded = read_download_progress(DATA_DIR)
    
    log.info("=" * 60)
    log.info("EU Law Downloader")
    log.info(f"  Document type: {doc_type}")
    log.info(f"  Years back:    {years}")
    log.info(f"  Max docs:      {max_docs if max_docs > 0 else 'unlimited'}")
    log.info(f"  Already done:  {len(downloaded)}")
    log.info(f"  Data dir:      {DATA_DIR.resolve()}")
    log.info(f"  Dry run:       {dry_run}")
    log.info(f"  Slow burn:     {slow_burn}")
    log.info(f"  Cellar only:   {cellar_only}")
    log.info(f"  Fast mode:     {fast} ({REQUEST_DELAY}s delay)")
    if slow_burn:
        log.info(f"    (Will retry WAF blocks with delays up to {WAF_BACKOFF_MAX}s)")
    log.info("=" * 60)
    
    # Check for cached document list
    doc_list_cache = DATA_DIR / "raw" / "_document_list.json"
    all_docs = []
    
    if doc_list_cache.exists():
        try:
            cache_data = json.loads(doc_list_cache.read_text())
            all_docs = cache_data.get("documents", [])
            cache_type = cache_data.get("doc_type", "")
            cache_years = cache_data.get("years", 0)
            
            if cache_type == doc_type and cache_years >= years and all_docs:
                log.info(f"Using cached document list ({len(all_docs)} documents)")
            else:
                all_docs = []  # Cache mismatch, refetch
        except (json.JSONDecodeError, OSError):
            pass
    
    # Get list of documents - query year by year to avoid 10k SPARQL limit
    if not all_docs:
        log.info("Querying EUR-Lex for documents (year by year to avoid limits)...")
        log.info("  (This may take a while, results will be cached for future runs)")
        
        current_year = datetime.now().year
        sparql_failures = 0
        max_sparql_failures = 5 if not slow_burn else 20
        
        # Query each year separately to bypass the 10k limit
        for year_offset in range(years):
            if _shutdown:
                break
            
            target_year = current_year - year_offset
            year_min = f"{target_year}-01-01"
            year_max = f"{target_year}-12-31"
            
            log.info(f"  Querying year {target_year}...")
            
            offset = 0
            batch_size = 500
            year_docs = []
            
            while True:
                if _shutdown:
                    break
                
                # Query this specific year
                from datetime import timedelta
                query_max_date = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
                
                # Build year-specific query
                type_filter = TYPE_FILTERS.get(doc_type, "")
                query = SPARQL_LEGISLATION.format(
                    type_filter=type_filter,
                    min_date=year_min,
                    max_date=min(year_max, query_max_date),
                    limit=batch_size,
                    offset=offset,
                )
                
                try:
                    # Slow burn retry for SPARQL
                    for sparql_attempt in range(3 if not slow_burn else 10):
                        if _shutdown:
                            break
                        
                        resp = session.post(
                            CELLAR_SPARQL,
                            data={"query": query},
                            headers={"Accept": "application/sparql-results+json"},
                            timeout=TIMEOUT,
                        )
                        
                        if resp.ok:
                            break
                        
                        # Retry on 502/5xx errors
                        if resp.status_code in [502, 503, 504, 500]:
                            if slow_burn:
                                delay = SLOW_BURN_DELAY * (2 ** sparql_attempt)
                                delay = min(delay, WAF_BACKOFF_MAX)
                                log.warning(f"    SPARQL error {resp.status_code}, waiting {delay:.0f}s...")
                                time.sleep(delay)
                            else:
                                time.sleep(5)
                        else:
                            break
                    
                    if not resp.ok:
                        log.warning(f"    Query failed for {target_year}: {resp.status_code}")
                        sparql_failures += 1
                        if sparql_failures >= max_sparql_failures:
                            log.error(f"    Too many SPARQL failures ({sparql_failures}), stopping query")
                            break
                        break
                    
                    data = resp.json()
                    batch = []
                    
                    for binding in data.get("results", {}).get("bindings", []):
                        celex = binding.get("celex", {}).get("value", "")
                        title = binding.get("title", {}).get("value", "")
                        date = binding.get("date", {}).get("value", "")
                        doc_type_val = binding.get("type", {}).get("value", "")
                        
                        if celex:
                            batch.append({
                                "celex": celex,
                                "title": title or celex,
                                "date": date,
                                "type": doc_type_val,
                            })
                    
                    if not batch:
                        break
                    
                    year_docs.extend(batch)
                    offset += len(batch)
                    sparql_failures = 0  # Reset on success
                    
                    if len(batch) < batch_size:
                        break
                    
                    time.sleep(0.5)
                
                except Exception as e:
                    log.warning(f"    Error querying {target_year}: {e}")
                    sparql_failures += 1
                    if sparql_failures >= max_sparql_failures:
                        break
                    if slow_burn:
                        time.sleep(SLOW_BURN_DELAY)
                    continue  # Try next batch
        
            log.info(f"    Found {len(year_docs)} documents for {target_year}")
            all_docs.extend(year_docs)
            
            if max_docs > 0 and len(all_docs) >= max_docs:
                all_docs = all_docs[:max_docs]
                break
            
            time.sleep(REQUEST_DELAY)
    
    # Cache the document list for future runs
    if all_docs:
        log.info(f"Caching document list ({len(all_docs)} documents)...")
        doc_list_cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = doc_list_cache.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "documents": all_docs,
            "doc_type": doc_type,
            "years": years,
            "cached": datetime.now(timezone.utc).isoformat(),
        }, indent=2))
        tmp.replace(doc_list_cache)
    
    # If SPARQL failed completely, fall back to candidate generation
    if not all_docs and slow_burn:
        log.warning("SPARQL endpoint unavailable. Falling back to CELEX candidate generation.")
        log.info("  This will try possible CELEX IDs and skip 404s gracefully.")
        log.info("  Generating candidates (this may take a while to scan)...")
        
        # Generate fewer candidates per year in slow burn mode
        all_docs = generate_celex_candidates(
            doc_type=doc_type,
            years=years,
            max_number=500,  # Try up to regulation 500 per year
        )
        log.info(f"  Generated {len(all_docs)} candidate CELEX IDs to try")
    
    log.info(f"Total documents to process: {len(all_docs)}")
    
    # Filter out already downloaded
    pending = [d for d in all_docs if d["celex"] not in downloaded]
    log.info(f"New documents to download: {len(pending)}")
    
    if dry_run:
        log.info("[DRY RUN] Would download the following documents:")
        for doc in pending[:20]:
            log.info(f"  - {doc['celex']}: {doc.get('title', 'N/A')[:60]}")
        if len(pending) > 20:
            log.info(f"  ... and {len(pending) - 20} more")
        return
    
    # Download documents
    stats = {"downloaded": 0, "failed": 0, "skipped": 0}
    
    for idx, doc in enumerate(pending, 1):
        if _shutdown:
            break
        
        celex = doc["celex"]
        log.info(f"[{idx}/{len(pending)}] Downloading {celex}...")
        
        # Determine document type from CELEX
        if len(celex) >= 6:
            type_char = celex[5]
            subdir = {"R": "regulation", "L": "directive", "D": "decision"}.get(type_char, "other")
        else:
            subdir = "other"
        
        doc_dir = raw_dir / subdir / celex
        
        if (doc_dir / "text.txt").exists():
            log.info(f"  Already exists, skipping")
            downloaded.add(celex)
            stats["skipped"] += 1
            continue
        
        # Download text - try Cellar API first (no WAF issues), then EUR-Lex
        text = download_document_text_cellar(session, celex)
        
        if not text and not cellar_only:
            # Fall back to EUR-Lex if Cellar fails (unless cellar_only mode)
            text = download_document_text(session, celex, slow_burn=slow_burn)
        
        if not text:
            # In candidate mode, 404s are expected - don't treat as failure
            is_candidate = doc.get("is_candidate", False)
            if is_candidate:
                log.debug(f"  Candidate {celex} not found (expected)")
                stats["skipped"] += 1
            else:
                log.warning(f"  Failed to download text")
                stats["failed"] += 1
                # In slow burn mode, use longer delay after failure
                delay = SLOW_BURN_DELAY if slow_burn else REQUEST_DELAY
                time.sleep(delay)
            continue
        
        # Skip very short documents (marginal impact)
        # 10,000 chars minimum = ~2,500 words = substantive legislation
        if len(text) < 10000:
            log.info(f"  Skipping short document ({len(text)} chars)")
            stats["skipped"] += 1
            downloaded.add(celex)  # Mark as done so we don't retry
            save_download_progress(DATA_DIR, downloaded)
            time.sleep(REQUEST_DELAY)
            continue
        
        # Get metadata
        metadata = download_document_metadata(session, celex)
        if not metadata:
            metadata = {"celex": celex}
        
        # Merge with discovered metadata
        metadata.update({
            "celex": celex,
            "title": doc.get("title") or metadata.get("title", celex),
            "date": doc.get("date") or metadata.get("date", ""),
            "type": doc.get("type") or metadata.get("type", subdir),
            "downloaded": datetime.now(timezone.utc).isoformat(),
            "text_length": len(text),
        })
        
        # Save atomically
        doc_dir.mkdir(parents=True, exist_ok=True)
        
        tmp_text = doc_dir / "text.txt.tmp"
        tmp_text.write_text(text, encoding="utf-8")
        tmp_text.replace(doc_dir / "text.txt")
        
        tmp_meta = doc_dir / "metadata.json.tmp"
        tmp_meta.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        tmp_meta.replace(doc_dir / "metadata.json")
        
        # Update progress
        downloaded.add(celex)
        save_download_progress(DATA_DIR, downloaded)
        
        stats["downloaded"] += 1
        log.info(f"  Saved ({len(text):,} chars)")
        
        time.sleep(REQUEST_DELAY)
    
    # Final summary
    log.info("=" * 60)
    log.info("Download complete.")
    log.info(f"  Downloaded: {stats['downloaded']}")
    log.info(f"  Skipped:    {stats['skipped']}")
    log.info(f"  Failed:     {stats['failed']}")
    log.info(f"  Total:      {len(downloaded)}")
    log.info("=" * 60)
    
    if _shutdown:
        log.info("Stopped early. Re-run to resume.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="Download EU legislation from EUR-Lex",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Slow Burn Mode:
  Use --slow-burn for long-running downloads that can survive WAF blocks.
  When blocked, the script will wait with exponential backoff (30s, 60s, 
  120s, up to 10 minutes) and retry automatically. This allows downloads
  to complete over hours or days.
  
Examples:
  # Quick download (may fail on WAF)
  python download_eurlex.py --type regulation --years 5
  
  # Slow burn mode for reliable completion
  python download_eurlex.py --type regulation --years 10 --slow-burn
  
  # Resume interrupted download (just re-run same command)
  python download_eurlex.py --type regulation --years 10 --slow-burn
        """,
    )
    
    parser.add_argument(
        "--type", "-t",
        choices=["regulation", "directive", "decision", "all"],
        default="regulation",
        help="Document type to download (default: regulation)",
    )
    parser.add_argument(
        "--years", "-y",
        type=int,
        default=10,
        help="How many years back to search (default: 10)",
    )
    parser.add_argument(
        "--max-docs", "-m",
        type=int,
        default=0,
        help="Maximum documents to download (0=unlimited, default: 0)",
    )
    parser.add_argument(
        "--data-dir", "-d",
        type=Path,
        default=DATA_DIR,
        help=f"Data directory (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--slow-burn", "-s",
        action="store_true",
        help="Enable slow burn mode: retry WAF blocks with long delays (up to 10 min)",
    )
    parser.add_argument(
        "--cellar-only", "-c",
        action="store_true",
        help="Use Cellar API only (faster, no WAF issues, but may miss some docs)",
    )
    parser.add_argument(
        "--fast",
        action="store_true",
        help="Fast mode: 0.5s delay between requests (use with --cellar-only)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be downloaded without actually downloading",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    
    args = parser.parse_args()
    
    DATA_DIR = args.data_dir
    
    if args.verbose:
        log.setLevel(logging.DEBUG)
    
    download_all(
        doc_type=args.type,
        years=args.years,
        max_docs=args.max_docs,
        dry_run=args.dry_run,
        slow_burn=args.slow_burn,
        cellar_only=args.cellar_only,
        fast=args.fast,
    )


if __name__ == "__main__":
    main()
