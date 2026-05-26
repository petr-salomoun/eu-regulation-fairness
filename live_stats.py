#!/usr/bin/env python3
"""
Live Statistics Monitor (live_stats.py)
========================================

Monitor analysis progress in real-time while LLM processing is running.
Displays live statistics and can generate interim reports.

Usage:
    python live_stats.py [options]
    
    # Watch progress with auto-refresh (every 30s)
    python live_stats.py --watch
    
    # Show current stats once
    python live_stats.py
    
    # Generate interim report
    python live_stats.py --report

Environment:
    EU_LAW_DATA_DIR    Data directory (default: ./data)
"""

import argparse
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("live_stats")

# ---------------------------------------------------------------------------
# Signal handling
# ---------------------------------------------------------------------------

_shutdown = False


def _signal_handler(signum, frame):
    global _shutdown
    _shutdown = True
    print("\nStopping...")


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

# ---------------------------------------------------------------------------
# Stats Collection
# ---------------------------------------------------------------------------

def collect_stats(data_dir: Path) -> dict:
    """Collect current statistics from all pipeline stages."""
    
    stats = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "download": {},
        "parse": {},
        "analyze": {},
        "scores": {},
    }
    
    # Download stats
    raw_dir = data_dir / "raw"
    if raw_dir.exists():
        progress_file = raw_dir / "_download_progress.json"
        if progress_file.exists():
            try:
                progress = json.loads(progress_file.read_text())
                stats["download"] = {
                    "documents": progress.get("count", 0),
                    "updated": progress.get("updated", ""),
                }
            except:
                pass
        
        # Count by type
        for type_name in ["regulation", "directive", "decision", "other"]:
            type_dir = raw_dir / type_name
            if type_dir.exists():
                count = sum(1 for d in type_dir.iterdir() if d.is_dir())
                stats["download"][type_name] = count
    
    # Parse stats
    parsed_dir = data_dir / "parsed"
    if parsed_dir.exists():
        total_paragraphs = 0
        total_documents = 0
        
        for type_dir in parsed_dir.iterdir():
            if not type_dir.is_dir():
                continue
            
            for doc_dir in type_dir.iterdir():
                if not doc_dir.is_dir():
                    continue
                
                para_file = doc_dir / "paragraphs.json"
                if para_file.exists():
                    try:
                        data = json.loads(para_file.read_text())
                        total_paragraphs += len(data.get("paragraphs", []))
                        total_documents += 1
                    except:
                        pass
        
        stats["parse"] = {
            "documents": total_documents,
            "paragraphs": total_paragraphs,
        }
    
    # Analysis stats
    analyzed_dir = data_dir / "analyzed"
    if analyzed_dir.exists():
        analyzed_paragraphs = 0
        analyzed_documents = 0
        all_scores = []
        
        for type_dir in analyzed_dir.iterdir():
            if not type_dir.is_dir():
                continue
            
            for doc_dir in type_dir.iterdir():
                if not doc_dir.is_dir():
                    continue
                
                # Read sentinel
                sentinel = doc_dir / "_analysis_done.json"
                if sentinel.exists():
                    try:
                        data = json.loads(sentinel.read_text())
                        analyzed_paragraphs += len(data.get("refs_done", []))
                        analyzed_documents += 1
                    except:
                        pass
                
                # Read scores
                scores_file = doc_dir / "scores.json"
                if scores_file.exists():
                    try:
                        scores = json.loads(scores_file.read_text())
                        all_scores.extend([s["score"] for s in scores if "score" in s])
                    except:
                        pass
        
        stats["analyze"] = {
            "documents": analyzed_documents,
            "paragraphs": analyzed_paragraphs,
        }
        
        if all_scores:
            positive = sum(1 for s in all_scores if s > 0.05)
            negative = sum(1 for s in all_scores if s < -0.05)
            neutral = len(all_scores) - positive - negative
            
            stats["scores"] = {
                "total": len(all_scores),
                "mean": sum(all_scores) / len(all_scores),
                "min": min(all_scores),
                "max": max(all_scores),
                "positive": positive,
                "negative": negative,
                "neutral": neutral,
                "positive_pct": positive / len(all_scores) * 100,
                "negative_pct": negative / len(all_scores) * 100,
            }
    
    # Compute progress using document counts (more reliable than paragraphs
    # since analyzed docs may have different paragraph counts than current parsed data)
    parsed_docs = stats["parse"].get("documents", 0)
    analyzed_docs = stats["analyze"].get("documents", 0)
    if parsed_docs > 0:
        stats["progress_pct"] = min(analyzed_docs / parsed_docs * 100, 100.0)
    else:
        stats["progress_pct"] = 0
    
    return stats


def display_stats(stats: dict, clear: bool = False):
    """Display stats in a formatted way."""
    
    if clear:
        # Clear screen
        print("\033[2J\033[H", end="")
    
    print("=" * 60)
    print("EU LAW FAIRNESS ANALYSIS - LIVE STATS")
    print(f"Updated: {stats['timestamp']}")
    print("=" * 60)
    
    # Download
    dl = stats.get("download", {})
    print(f"\n📥 DOWNLOAD")
    print(f"   Total documents: {dl.get('documents', 0)}")
    print(f"   - Regulations:   {dl.get('regulation', 0)}")
    print(f"   - Directives:    {dl.get('directive', 0)}")
    print(f"   - Decisions:     {dl.get('decision', 0)}")
    
    # Parse
    parse = stats.get("parse", {})
    print(f"\n📋 PARSE")
    print(f"   Documents parsed:  {parse.get('documents', 0)}")
    print(f"   Paragraphs:        {parse.get('paragraphs', 0):,}")
    
    # Analyze
    analyze = stats.get("analyze", {})
    progress = stats.get("progress_pct", 0)
    
    print(f"\n🔬 ANALYZE")
    print(f"   Documents done:    {analyze.get('documents', 0)}")
    print(f"   Paragraphs done:   {analyze.get('paragraphs', 0):,}")
    print(f"   Progress:          {progress:.1f}%")
    
    # Progress bar
    bar_width = 40
    filled = int(bar_width * progress / 100)
    bar = "█" * filled + "░" * (bar_width - filled)
    print(f"   [{bar}]")
    
    # Scores
    scores = stats.get("scores", {})
    if scores:
        print(f"\n📊 SCORES")
        print(f"   Total scored:      {scores.get('total', 0):,}")
        print(f"   Mean score:        {scores.get('mean', 0):.4f}")
        print(f"   Range:             [{scores.get('min', 0):.3f}, {scores.get('max', 0):.3f}]")
        print(f"\n   Distribution:")
        print(f"   🔴 Positive (lobbying):     {scores.get('positive', 0):,} ({scores.get('positive_pct', 0):.1f}%)")
        print(f"   🔵 Negative (discriminatory): {scores.get('negative', 0):,} ({scores.get('negative_pct', 0):.1f}%)")
        print(f"   ⚪ Neutral/Fair:            {scores.get('neutral', 0):,}")
    
    print("\n" + "=" * 60)


def watch_stats(data_dir: Path, interval: int = 30):
    """Watch stats with auto-refresh."""
    
    print("Watching stats... (Ctrl+C to stop)")
    
    while not _shutdown:
        stats = collect_stats(data_dir)
        display_stats(stats, clear=True)
        
        # Wait with countdown
        for remaining in range(interval, 0, -1):
            if _shutdown:
                break
            print(f"\rRefreshing in {remaining}s... ", end="", flush=True)
            time.sleep(1)
    
    print("\nStopped.")


def generate_interim_report(data_dir: Path):
    """Generate an interim report while analysis is running."""
    
    from aggregate_scores import generate_reports
    
    analyzed_dir = data_dir / "analyzed"
    parsed_dir = data_dir / "parsed"
    reports_dir = data_dir / "reports"
    
    if not analyzed_dir.exists():
        log.error("No analysis data found yet.")
        return
    
    log.info("Generating interim report...")
    generate_reports(
        analyzed_dir=analyzed_dir,
        parsed_dir=parsed_dir,
        reports_dir=reports_dir,
        top_n=20,
        export_csv=False,
    )
    log.info(f"Report saved to: {reports_dir}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="Monitor EU law fairness analysis progress",
    )
    
    parser.add_argument(
        "--data-dir", "-d",
        type=Path,
        default=DATA_DIR,
        help=f"Data directory (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--watch", "-w",
        action="store_true",
        help="Watch progress with auto-refresh",
    )
    parser.add_argument(
        "--interval", "-i",
        type=int,
        default=30,
        help="Refresh interval in seconds (default: 30)",
    )
    parser.add_argument(
        "--report", "-r",
        action="store_true",
        help="Generate interim report",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output stats as JSON",
    )
    
    args = parser.parse_args()
    
    DATA_DIR = args.data_dir
    
    if args.report:
        generate_interim_report(DATA_DIR)
        return
    
    if args.watch:
        watch_stats(DATA_DIR, args.interval)
    else:
        stats = collect_stats(DATA_DIR)
        
        if args.json:
            print(json.dumps(stats, indent=2))
        else:
            display_stats(stats)


if __name__ == "__main__":
    main()
