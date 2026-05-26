#!/usr/bin/env python3
"""
Import MultiEURLEX dataset into our data format.

The MultiEURLEX dataset contains 65k EU laws in 23 languages.
Source: https://zenodo.org/record/5363165

This script converts the JSONL format to our per-document directory format.
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("import_multieurlex")

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))


def get_doc_type(celex: str) -> str:
    """Extract document type from CELEX ID."""
    if len(celex) >= 6:
        type_char = celex[5]
        return {
            "R": "regulation",
            "L": "directive", 
            "D": "decision",
        }.get(type_char, "other")
    return "other"


def import_jsonl(
    input_path: Path,
    output_dir: Path,
    min_chars: int = 10000,
    max_docs: int = 0,
    dry_run: bool = False,
):
    """Import documents from JSONL file."""
    
    stats = {"imported": 0, "skipped_short": 0, "skipped_no_text": 0, "total": 0}
    
    with open(input_path, "r") as f:
        for line_num, line in enumerate(f, 1):
            stats["total"] += 1
            
            if max_docs > 0 and stats["imported"] >= max_docs:
                break
            
            try:
                doc = json.loads(line)
            except json.JSONDecodeError:
                log.warning(f"Invalid JSON at line {line_num}")
                continue
            
            celex = doc.get("celex_id", "")
            if not celex:
                log.warning(f"No CELEX ID at line {line_num}")
                continue
            
            # Get English text (our primary language)
            text = doc.get("text", {}).get("en", "")
            if not text:
                stats["skipped_no_text"] += 1
                continue
            
            # Filter by minimum length
            if len(text) < min_chars:
                stats["skipped_short"] += 1
                continue
            
            # Determine document type
            doc_type = get_doc_type(celex)
            doc_dir = output_dir / "raw" / doc_type / celex
            
            if dry_run:
                log.info(f"Would import: {celex} ({len(text)} chars)")
                stats["imported"] += 1
                continue
            
            # Create directory and save
            doc_dir.mkdir(parents=True, exist_ok=True)
            
            # Save text
            text_file = doc_dir / "text.txt"
            text_file.write_text(text)
            
            # Save metadata
            metadata = {
                "celex": celex,
                "title": text.split("\n")[0][:200] if text else celex,
                "date": doc.get("publication_date", ""),
                "type": doc_type,
                "source": "multieurlex",
                "eurovoc_concepts": doc.get("eurovoc_concepts", []),
                "imported": datetime.now(timezone.utc).isoformat(),
                "text_length": len(text),
            }
            
            meta_file = doc_dir / "metadata.json"
            meta_file.write_text(json.dumps(metadata, indent=2))
            
            stats["imported"] += 1
            
            if stats["imported"] % 1000 == 0:
                log.info(f"  Imported {stats['imported']} documents...")
    
    return stats


def main():
    parser = argparse.ArgumentParser(description="Import MultiEURLEX dataset")
    parser.add_argument(
        "--input", "-i",
        type=Path,
        default=DATA_DIR / "eurlex57k" / "train.jsonl",
        help="Input JSONL file (default: data/eurlex57k/train.jsonl)",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=DATA_DIR,
        help="Output data directory (default: data)",
    )
    parser.add_argument(
        "--min-chars", "-m",
        type=int,
        default=10000,
        help="Minimum document length in characters (default: 10000)",
    )
    parser.add_argument(
        "--max-docs", "-n",
        type=int,
        default=0,
        help="Maximum documents to import (0=unlimited)",
    )
    parser.add_argument(
        "--all-splits",
        action="store_true",
        help="Import all splits (train, dev, test)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be imported without writing",
    )
    
    args = parser.parse_args()
    
    log.info("=" * 60)
    log.info("MultiEURLEX Importer")
    log.info(f"  Input:      {args.input}")
    log.info(f"  Output:     {args.output}")
    log.info(f"  Min chars:  {args.min_chars}")
    log.info(f"  Max docs:   {args.max_docs if args.max_docs > 0 else 'unlimited'}")
    log.info(f"  All splits: {args.all_splits}")
    log.info(f"  Dry run:    {args.dry_run}")
    log.info("=" * 60)
    
    total_stats = {"imported": 0, "skipped_short": 0, "skipped_no_text": 0, "total": 0}
    
    if args.all_splits:
        splits = ["train.jsonl", "dev.jsonl", "test.jsonl"]
        base_dir = args.input.parent
    else:
        splits = [args.input.name]
        base_dir = args.input.parent
    
    for split in splits:
        input_path = base_dir / split
        if not input_path.exists():
            log.warning(f"File not found: {input_path}")
            continue
        
        log.info(f"Importing {split}...")
        stats = import_jsonl(
            input_path=input_path,
            output_dir=args.output,
            min_chars=args.min_chars,
            max_docs=args.max_docs - total_stats["imported"] if args.max_docs > 0 else 0,
            dry_run=args.dry_run,
        )
        
        for key in total_stats:
            total_stats[key] += stats[key]
        
        if args.max_docs > 0 and total_stats["imported"] >= args.max_docs:
            break
    
    log.info("=" * 60)
    log.info("Import complete")
    log.info(f"  Total processed: {total_stats['total']}")
    log.info(f"  Imported:        {total_stats['imported']}")
    log.info(f"  Skipped (short): {total_stats['skipped_short']}")
    log.info(f"  Skipped (no EN): {total_stats['skipped_no_text']}")
    log.info("=" * 60)


if __name__ == "__main__":
    main()
