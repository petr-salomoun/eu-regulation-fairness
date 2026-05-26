#!/usr/bin/env python3
"""
EU Law Parser and Paragraph Extractor (parse_law.py)
=====================================================

Parses downloaded EU legislation and extracts individual paragraphs
(articles, recitals, definitions) for LLM analysis.

Each document is split into analyzable units with context:
- Article paragraphs
- Recital paragraphs  
- Definition sections
- Annexes

Output: data/parsed/{doc_type}/{celex}/paragraphs.json
  - List of paragraph objects with ref, text, type, context

The script is resumable - already parsed documents are skipped.

Usage:
    python parse_law.py [options]
    
    # Parse all downloaded documents
    python parse_law.py
    
    # Parse only regulations
    python parse_law.py --type regulation
    
    # Force re-parse
    python parse_law.py --force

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
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))

# Minimum paragraph length to include (chars)
MIN_PARAGRAPH_CHARS = 50

# Maximum paragraph length (longer ones are split)
MAX_PARAGRAPH_CHARS = 4000

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("parse_law")

# ---------------------------------------------------------------------------
# Graceful shutdown
# ---------------------------------------------------------------------------

_shutdown = False


def _signal_handler(signum, frame):
    global _shutdown
    if _shutdown:
        log.warning("Force quit.")
        sys.exit(1)
    log.info("Shutdown requested...")
    _shutdown = True


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

# ---------------------------------------------------------------------------
# Paragraph Extraction Patterns
# ---------------------------------------------------------------------------

# Pattern for article headers
ARTICLE_PATTERN = re.compile(
    r"^(?:Article|Art\.?)\s*(\d+[a-z]?)\s*(?:\n|\s*[-–—]\s*|\s*$)",
    re.IGNORECASE | re.MULTILINE
)

# Pattern for numbered paragraphs within articles
PARAGRAPH_NUM_PATTERN = re.compile(
    r"^\s*(\d+)\.\s+",
    re.MULTILINE
)

# Pattern for recitals (WHEREAs)
RECITAL_PATTERN = re.compile(
    r"^\s*\((\d+)\)\s+",
    re.MULTILINE
)

# Pattern for chapter/section headers
CHAPTER_PATTERN = re.compile(
    r"^(?:CHAPTER|SECTION|TITLE|PART)\s+([IVXLCDM\d]+)\s*(?:\n|[-–—])",
    re.IGNORECASE | re.MULTILINE
)

# Pattern for definition lists
DEFINITION_PATTERN = re.compile(
    r"['\"]([^'\"]+)['\"](?:\s+or\s+['\"][^'\"]+['\"])?\s+means",
    re.IGNORECASE
)


# ---------------------------------------------------------------------------
# Parsing Functions
# ---------------------------------------------------------------------------

def extract_preamble_recitals(text: str) -> list[dict]:
    """Extract WHEREAS/recital paragraphs from preamble."""
    paragraphs = []
    
    # Find preamble section (before first article)
    article_match = ARTICLE_PATTERN.search(text)
    preamble_end = article_match.start() if article_match else len(text)
    preamble = text[:preamble_end]
    
    # Look for numbered recitals: (1) ... (2) ...
    recital_matches = list(RECITAL_PATTERN.finditer(preamble))
    
    for i, match in enumerate(recital_matches):
        recital_num = match.group(1)
        start = match.end()
        
        # End is the start of next recital or end of preamble
        end = recital_matches[i + 1].start() if i + 1 < len(recital_matches) else preamble_end
        
        recital_text = preamble[start:end].strip()
        
        # Clean up
        recital_text = re.sub(r"\s+", " ", recital_text)
        
        if len(recital_text) >= MIN_PARAGRAPH_CHARS:
            paragraphs.append({
                "ref": f"recital-{recital_num}",
                "type": "recital",
                "text": recital_text,
                "context": f"Recital ({recital_num})",
            })
    
    return paragraphs


def extract_articles(text: str) -> list[dict]:
    """Extract article paragraphs from the main body."""
    paragraphs = []
    
    # Find all article starts
    article_matches = list(ARTICLE_PATTERN.finditer(text))
    
    for i, match in enumerate(article_matches):
        article_num = match.group(1)
        start = match.end()
        
        # End is the start of next article or end of text
        end = article_matches[i + 1].start() if i + 1 < len(article_matches) else len(text)
        
        article_text = text[start:end].strip()
        
        # Try to extract article title (often on same line or next line)
        title_match = re.match(r"^([^\n]+?)(?:\n|$)", article_text)
        article_title = title_match.group(1).strip() if title_match else ""
        
        # Check for numbered paragraphs within article
        para_matches = list(PARAGRAPH_NUM_PATTERN.finditer(article_text))
        
        if para_matches:
            # Split into sub-paragraphs
            for j, para_match in enumerate(para_matches):
                para_num = para_match.group(1)
                para_start = para_match.end()
                para_end = para_matches[j + 1].start() if j + 1 < len(para_matches) else len(article_text)
                
                para_text = article_text[para_start:para_end].strip()
                para_text = re.sub(r"\s+", " ", para_text)
                
                if len(para_text) >= MIN_PARAGRAPH_CHARS:
                    # Split if too long
                    chunks = split_long_text(para_text, MAX_PARAGRAPH_CHARS)
                    
                    for k, chunk in enumerate(chunks):
                        ref = f"art-{article_num}-{para_num}"
                        if len(chunks) > 1:
                            ref += f"-{k+1}"
                        
                        paragraphs.append({
                            "ref": ref,
                            "type": "article",
                            "article": article_num,
                            "paragraph": para_num,
                            "text": chunk,
                            "context": f"Article {article_num}" + (f" - {article_title}" if article_title else ""),
                        })
        else:
            # No numbered paragraphs - treat whole article as one unit
            article_text = re.sub(r"\s+", " ", article_text)
            
            if len(article_text) >= MIN_PARAGRAPH_CHARS:
                chunks = split_long_text(article_text, MAX_PARAGRAPH_CHARS)
                
                for k, chunk in enumerate(chunks):
                    ref = f"art-{article_num}"
                    if len(chunks) > 1:
                        ref += f"-{k+1}"
                    
                    paragraphs.append({
                        "ref": ref,
                        "type": "article",
                        "article": article_num,
                        "text": chunk,
                        "context": f"Article {article_num}" + (f" - {article_title}" if article_title else ""),
                    })
    
    return paragraphs


def extract_definitions(text: str) -> list[dict]:
    """Extract definition sections."""
    paragraphs = []
    
    # Find definitions article (usually Article 2 or 3)
    def_match = re.search(
        r"(?:Article|Art\.?)\s*(?:2|3)\s*.*?(?:Definitions|definitions)",
        text,
        re.IGNORECASE | re.DOTALL
    )
    
    if not def_match:
        return paragraphs
    
    # Find the definitions section
    start = def_match.end()
    next_article = ARTICLE_PATTERN.search(text, start)
    end = next_article.start() if next_article else len(text)
    
    def_section = text[start:end]
    
    # Look for definition patterns
    for match in DEFINITION_PATTERN.finditer(def_section):
        term = match.group(1)
        
        # Extract the full definition (until next definition or paragraph break)
        def_start = match.start()
        
        # Look for end of this definition
        next_def = DEFINITION_PATTERN.search(def_section, match.end())
        para_break = def_section.find("\n\n", match.end())
        
        if next_def and (para_break == -1 or next_def.start() < para_break):
            def_end = next_def.start()
        elif para_break != -1:
            def_end = para_break
        else:
            def_end = len(def_section)
        
        def_text = def_section[def_start:def_end].strip()
        def_text = re.sub(r"\s+", " ", def_text)
        
        if len(def_text) >= MIN_PARAGRAPH_CHARS:
            # Sanitize term for ref
            term_ref = re.sub(r"[^a-zA-Z0-9]", "-", term.lower())[:30]
            
            paragraphs.append({
                "ref": f"def-{term_ref}",
                "type": "definition",
                "term": term,
                "text": def_text,
                "context": f"Definition: {term}",
            })
    
    return paragraphs


def split_long_text(text: str, max_chars: int) -> list[str]:
    """Split long text into chunks at sentence boundaries."""
    if len(text) <= max_chars:
        return [text]
    
    chunks = []
    current = ""
    
    # Split by sentences
    sentences = re.split(r"(?<=[.!?])\s+", text)
    
    for sentence in sentences:
        if len(current) + len(sentence) + 1 <= max_chars:
            current = (current + " " + sentence).strip()
        else:
            if current:
                chunks.append(current)
            current = sentence
    
    if current:
        chunks.append(current)
    
    # Handle case where a single sentence is too long
    final_chunks = []
    for chunk in chunks:
        if len(chunk) <= max_chars:
            final_chunks.append(chunk)
        else:
            # Force split at max_chars
            for i in range(0, len(chunk), max_chars):
                final_chunks.append(chunk[i:i + max_chars])
    
    return final_chunks


def parse_document(text: str, metadata: dict) -> dict:
    """Parse a full document and extract all paragraphs."""
    
    paragraphs = []
    
    # Extract different section types
    paragraphs.extend(extract_preamble_recitals(text))
    paragraphs.extend(extract_definitions(text))
    paragraphs.extend(extract_articles(text))
    
    # Add document context to each paragraph
    celex = metadata.get("celex", "unknown")
    title = metadata.get("title", "")[:100]
    doc_type = metadata.get("type", "")
    
    for para in paragraphs:
        para["celex"] = celex
        para["doc_title"] = title
        para["doc_type"] = doc_type
    
    return {
        "celex": celex,
        "title": metadata.get("title", ""),
        "date": metadata.get("date", ""),
        "type": metadata.get("type", ""),
        "parsed": datetime.now(timezone.utc).isoformat(),
        "paragraph_count": len(paragraphs),
        "total_chars": sum(len(p["text"]) for p in paragraphs),
        "paragraphs": paragraphs,
    }


# ---------------------------------------------------------------------------
# Main Processing
# ---------------------------------------------------------------------------

def process_all_documents(
    doc_type: str = "all",
    force: bool = False,
):
    """Process all downloaded documents."""
    
    raw_dir = DATA_DIR / "raw"
    parsed_dir = DATA_DIR / "parsed"
    
    if not raw_dir.exists():
        log.error(f"Raw data directory not found: {raw_dir}")
        sys.exit(1)
    
    # Find all document directories
    doc_dirs = []
    
    type_dirs = ["regulation", "directive", "decision", "other"]
    if doc_type != "all":
        type_dirs = [doc_type]
    
    for type_name in type_dirs:
        type_path = raw_dir / type_name
        if type_path.exists():
            for doc_dir in type_path.iterdir():
                if doc_dir.is_dir() and (doc_dir / "text.txt").exists():
                    doc_dirs.append(doc_dir)
    
    log.info("=" * 60)
    log.info("EU Law Parser")
    log.info(f"  Document type: {doc_type}")
    log.info(f"  Documents:     {len(doc_dirs)}")
    log.info(f"  Force reparse: {force}")
    log.info(f"  Data dir:      {DATA_DIR.resolve()}")
    log.info("=" * 60)
    
    stats = {"parsed": 0, "skipped": 0, "failed": 0}
    
    for idx, doc_dir in enumerate(doc_dirs, 1):
        if _shutdown:
            break
        
        celex = doc_dir.name
        doc_type_name = doc_dir.parent.name
        
        out_dir = parsed_dir / doc_type_name / celex
        out_file = out_dir / "paragraphs.json"
        
        if out_file.exists() and not force:
            stats["skipped"] += 1
            continue
        
        log.info(f"[{idx}/{len(doc_dirs)}] Parsing {celex}...")
        
        try:
            # Read source files
            text = (doc_dir / "text.txt").read_text(encoding="utf-8", errors="replace")
            
            meta_file = doc_dir / "metadata.json"
            if meta_file.exists():
                metadata = json.loads(meta_file.read_text())
            else:
                metadata = {"celex": celex}
            
            # Parse
            result = parse_document(text, metadata)
            
            # Save
            out_dir.mkdir(parents=True, exist_ok=True)
            tmp = out_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(out_file)
            
            log.info(f"  Extracted {result['paragraph_count']} paragraphs ({result['total_chars']:,} chars)")
            stats["parsed"] += 1
            
        except Exception as e:
            log.error(f"  Failed to parse: {e}")
            stats["failed"] += 1
    
    # Final summary
    log.info("=" * 60)
    log.info("Parsing complete.")
    log.info(f"  Parsed:  {stats['parsed']}")
    log.info(f"  Skipped: {stats['skipped']}")
    log.info(f"  Failed:  {stats['failed']}")
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="Parse EU legislation and extract paragraphs",
    )
    
    parser.add_argument(
        "--type", "-t",
        choices=["regulation", "directive", "decision", "all"],
        default="all",
        help="Document type to parse (default: all)",
    )
    parser.add_argument(
        "--data-dir", "-d",
        type=Path,
        default=DATA_DIR,
        help=f"Data directory (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--force", "-f",
        action="store_true",
        help="Force re-parsing of already parsed documents",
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
    
    process_all_documents(
        doc_type=args.type,
        force=args.force,
    )


if __name__ == "__main__":
    main()
