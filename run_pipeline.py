#!/usr/bin/env python3
"""
EU Law Fairness Analysis Pipeline Orchestrator (run_pipeline.py)
================================================================

End-to-end pipeline that orchestrates all stages:
1. Download EU legislation from EUR-Lex
2. Parse and extract paragraphs
3. Analyze with LLM for fairness scores
4. Aggregate scores and generate reports
5. Create visualizations

The pipeline is fully resumable at each stage.

Usage:
    python run_pipeline.py [options]
    
    # Run full pipeline (default: regulations, last 5 years)
    python run_pipeline.py
    
    # Run specific stage only
    python run_pipeline.py --stage download
    python run_pipeline.py --stage parse
    python run_pipeline.py --stage analyze
    python run_pipeline.py --stage aggregate
    python run_pipeline.py --stage visualize
    
    # Run with options
    python run_pipeline.py --type directive --years 10 --workers 4
    
    # Dry run (no LLM calls)
    python run_pipeline.py --dry-run
    
    # Skip download (use existing data)
    python run_pipeline.py --skip-download

Environment:
    EU_LAW_DATA_DIR         Data directory (default: ./data)
    LITELLM_PROXY_BASE      LiteLLM proxy URL
    LITELLM_PROXY_API_KEY   API key
    EU_LAW_MODEL            Model name (default: gpt-5-mini)
"""

import argparse
import logging
import os
import signal
import subprocess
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
log = logging.getLogger("pipeline")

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
# Stage Runners
# ---------------------------------------------------------------------------

def run_stage(
    script: str,
    args: list[str],
    description: str,
    required_input: Path = None,
) -> bool:
    """Run a pipeline stage."""
    
    if _shutdown:
        return False
    
    log.info("=" * 60)
    log.info(f"STAGE: {description}")
    log.info("=" * 60)
    
    if required_input and not required_input.exists():
        log.error(f"Required input not found: {required_input}")
        return False
    
    script_path = Path(__file__).parent / script
    if not script_path.exists():
        log.error(f"Script not found: {script_path}")
        return False
    
    cmd = [sys.executable, str(script_path)] + args
    log.info(f"Running: {' '.join(cmd)}")
    
    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        
        # Stream output
        for line in process.stdout:
            print(line, end="", flush=True)
            if _shutdown:
                process.terminate()
                process.wait(timeout=10)
                return False
        
        process.wait()
        
        if process.returncode != 0:
            log.error(f"Stage failed with return code {process.returncode}")
            return False
        
        log.info(f"Stage completed: {description}")
        return True
        
    except Exception as e:
        log.error(f"Error running stage: {e}")
        return False


def run_download(doc_type: str, years: int, max_docs: int, dry_run: bool) -> bool:
    """Run the download stage."""
    
    args = [
        "--type", doc_type,
        "--years", str(years),
        "--data-dir", str(DATA_DIR),
    ]
    
    if max_docs > 0:
        args.extend(["--max-docs", str(max_docs)])
    
    if dry_run:
        args.append("--dry-run")
    
    return run_stage(
        "download_eurlex.py",
        args,
        "Download EU legislation from EUR-Lex",
    )


def run_parse(doc_type: str) -> bool:
    """Run the parsing stage."""
    
    args = [
        "--type", doc_type,
        "--data-dir", str(DATA_DIR),
    ]
    
    return run_stage(
        "parse_law.py",
        args,
        "Parse and extract paragraphs",
        required_input=DATA_DIR / "raw",
    )


def run_analyze(doc_type: str, workers: int, max_docs: int, dry_run: bool) -> bool:
    """Run the LLM analysis stage."""
    
    args = [
        "--type", doc_type,
        "--data-dir", str(DATA_DIR),
        "--workers", str(workers),
    ]
    
    if max_docs > 0:
        args.extend(["--max-docs", str(max_docs)])
    
    if dry_run:
        args.append("--dry-run")
    
    return run_stage(
        "analyze_fairness.py",
        args,
        "Analyze paragraphs with LLM",
        required_input=DATA_DIR / "parsed",
    )


def run_aggregate(export_csv: bool) -> bool:
    """Run the aggregation stage."""
    
    args = [
        "--data-dir", str(DATA_DIR),
        "--top", "50",
    ]
    
    if export_csv:
        args.append("--csv")
    
    return run_stage(
        "aggregate_scores.py",
        args,
        "Aggregate scores and generate reports",
        required_input=DATA_DIR / "analyzed",
    )


def run_visualize() -> bool:
    """Run the visualization stage."""
    
    args = [
        "--data-dir", str(DATA_DIR),
    ]
    
    return run_stage(
        "visualize.py",
        args,
        "Generate visualizations",
        required_input=DATA_DIR / "reports",
    )


# ---------------------------------------------------------------------------
# Progress Monitor
# ---------------------------------------------------------------------------

def show_progress():
    """Display current pipeline progress."""
    
    log.info("=" * 60)
    log.info("PIPELINE PROGRESS")
    log.info("=" * 60)
    
    # Check each stage
    stages = [
        ("Download", DATA_DIR / "raw"),
        ("Parse", DATA_DIR / "parsed"),
        ("Analyze", DATA_DIR / "analyzed"),
        ("Aggregate", DATA_DIR / "reports"),
        ("Visualize", DATA_DIR / "visualizations"),
    ]
    
    for name, path in stages:
        if path.exists():
            # Count items
            if path.is_dir():
                count = sum(1 for _ in path.rglob("*") if _.is_file())
                log.info(f"  {name}: ✓ ({count} files)")
            else:
                log.info(f"  {name}: ✓")
        else:
            log.info(f"  {name}: ✗ (not started)")
    
    # Try to get analysis progress
    try:
        import json
        summary_file = DATA_DIR / "reports" / "summary.json"
        if summary_file.exists():
            summary = json.loads(summary_file.read_text())
            progress = summary.get("progress", {})
            log.info("")
            log.info(f"  Analysis progress: {progress.get('analyzed_paragraphs', 0)}/{progress.get('total_paragraphs', 0)}")
            log.info(f"  Total paragraphs analyzed: {summary.get('total_paragraphs', 0)}")
            log.info(f"  Mean score: {summary.get('mean_score', 0):.4f}")
    except:
        pass
    
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="EU Law Fairness Analysis Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run full pipeline with default settings
  python run_pipeline.py
  
  # Download only directives from last 10 years
  python run_pipeline.py --stage download --type directive --years 10
  
  # Run analysis with 4 workers
  python run_pipeline.py --stage analyze --workers 4
  
  # Generate reports from existing analysis
  python run_pipeline.py --stage aggregate --csv
  
  # Skip download, process existing data
  python run_pipeline.py --skip-download
        """,
    )
    
    parser.add_argument(
        "--stage",
        choices=["download", "parse", "analyze", "aggregate", "visualize", "all"],
        default="all",
        help="Run specific stage (default: all)",
    )
    parser.add_argument(
        "--type", "-t",
        choices=["regulation", "directive", "decision", "all"],
        default="regulation",
        help="Document type (default: regulation)",
    )
    parser.add_argument(
        "--years", "-y",
        type=int,
        default=5,
        help="Years to download (default: 5)",
    )
    parser.add_argument(
        "--max-docs", "-m",
        type=int,
        default=0,
        help="Max documents to process (0=unlimited)",
    )
    parser.add_argument(
        "--workers", "-w",
        type=int,
        default=1,
        help="Parallel LLM workers (default: 1)",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Skip download stage (use existing data)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Don't make LLM calls",
    )
    parser.add_argument(
        "--csv",
        action="store_true",
        help="Export reports to CSV",
    )
    parser.add_argument(
        "--data-dir", "-d",
        type=Path,
        default=DATA_DIR,
        help=f"Data directory (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--progress",
        action="store_true",
        help="Show pipeline progress and exit",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    
    args = parser.parse_args()
    
    DATA_DIR = args.data_dir
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    
    if args.verbose:
        log.setLevel(logging.DEBUG)
    
    if args.progress:
        show_progress()
        return
    
    log.info("=" * 60)
    log.info("EU LAW FAIRNESS ANALYSIS PIPELINE")
    log.info("=" * 60)
    log.info(f"  Data dir:     {DATA_DIR.resolve()}")
    log.info(f"  Stage:        {args.stage}")
    log.info(f"  Doc type:     {args.type}")
    log.info(f"  Years:        {args.years}")
    log.info(f"  Max docs:     {args.max_docs if args.max_docs > 0 else 'unlimited'}")
    log.info(f"  Workers:      {args.workers}")
    log.info(f"  Skip download:{args.skip_download}")
    log.info(f"  Dry run:      {args.dry_run}")
    log.info("=" * 60)
    
    start_time = time.time()
    success = True
    
    # Run stages
    if args.stage in ["download", "all"] and not args.skip_download:
        if not run_download(args.type, args.years, args.max_docs, args.dry_run):
            success = False
    
    if success and args.stage in ["parse", "all"]:
        if not run_parse(args.type):
            success = False
    
    if success and args.stage in ["analyze", "all"]:
        if not run_analyze(args.type, args.workers, args.max_docs, args.dry_run):
            success = False
    
    if success and args.stage in ["aggregate", "all"]:
        if not run_aggregate(args.csv):
            success = False
    
    if success and args.stage in ["visualize", "all"]:
        if not run_visualize():
            success = False
    
    elapsed = time.time() - start_time
    
    log.info("=" * 60)
    if success:
        log.info(f"PIPELINE COMPLETED in {elapsed:.1f}s")
        log.info(f"  Reports:        {DATA_DIR / 'reports'}")
        log.info(f"  Visualizations: {DATA_DIR / 'visualizations'}")
    else:
        log.error(f"PIPELINE FAILED after {elapsed:.1f}s")
        if _shutdown:
            log.info("Stopped by user. Re-run to resume.")
    log.info("=" * 60)
    
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
