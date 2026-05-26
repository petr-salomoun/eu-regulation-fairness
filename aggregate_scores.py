#!/usr/bin/env python3
"""
Score Extraction and Aggregation (aggregate_scores.py)
======================================================

Aggregates fairness scores from analyzed documents into various views:
- Per-document summaries
- Per-article/section scores
- Top most biased paragraphs
- Score distributions
- Time series (by year)
- Category analysis

Can be run while LLM analysis is still in progress to get partial stats.

Output: data/reports/
  - summary.json: overall statistics
  - top_positive.json: most lobbying-like provisions
  - top_negative.json: most discriminatory provisions  
  - by_document.json: per-document aggregates
  - by_year.json: temporal trends
  - distribution.json: score histogram data

Usage:
    python aggregate_scores.py [options]
    
    # Generate all reports
    python aggregate_scores.py
    
    # Show top 50 biased paragraphs
    python aggregate_scores.py --top 50
    
    # Export to CSV
    python aggregate_scores.py --csv

Environment:
    EU_LAW_DATA_DIR    Data directory (default: ./data)
"""

import argparse
import bisect
import csv
import json
import logging
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))

# Score thresholds
POSITIVE_THRESHOLD = 0.05
NEGATIVE_THRESHOLD = -0.05
HIGH_POSITIVE = 0.4
HIGH_NEGATIVE = -0.4

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("aggregate_scores")

# ---------------------------------------------------------------------------
# Data Collection — streaming, single pass
# ---------------------------------------------------------------------------

def iter_score_records(analyzed_dir: Path):
    """
    Generator: yields (celex, doc_type, year, record) tuples from all
    analyzed batch_*.json / scores.json files without loading everything
    into memory at once.
    """
    year_re = re.compile(r"3(\d{4})")

    for type_dir in analyzed_dir.iterdir():
        if not type_dir.is_dir():
            continue
        doc_type = type_dir.name

        for doc_dir in type_dir.iterdir():
            if not doc_dir.is_dir():
                continue

            celex = doc_dir.name
            m = year_re.search(celex)
            year = int(m.group(1)) if m else None

            # Support both old scores.json and new batch_*.json layout
            score_files = list(doc_dir.glob("batch_*.json"))
            if not score_files:
                sf = doc_dir / "scores.json"
                if sf.exists():
                    score_files = [sf]

            for sf in score_files:
                try:
                    records = json.loads(sf.read_text())
                    for rec in records:
                        yield celex, doc_type, year, rec
                except (json.JSONDecodeError, OSError) as e:
                    log.warning(f"Error reading {sf}: {e}")


def collect_all_scores(analyzed_dir: Path) -> list[dict]:
    """
    Collect all score records, annotating each with doc_type / year / celex.
    Kept for functions that need the full list (top-N, category scan).
    """
    all_scores = []
    for celex, doc_type, year, rec in iter_score_records(analyzed_dir):
        rec["doc_type"] = doc_type
        rec["year"] = year
        if "celex" not in rec:
            rec["celex"] = celex
        all_scores.append(rec)
    return all_scores


def get_progress_stats(analyzed_dir: Path, parsed_dir: Path) -> dict:
    """Get processing progress statistics — fast filesystem scan only."""

    # Count parsed documents (no file reads — just directory presence)
    total_documents = sum(
        1
        for type_dir in parsed_dir.iterdir()
        if type_dir.is_dir()
        for doc_dir in type_dir.iterdir()
        if (doc_dir / "paragraphs.json").exists()
    ) if parsed_dir.exists() else 0

    # Count analyzed documents via sentinel
    analyzed_documents = sum(
        1
        for type_dir in analyzed_dir.iterdir()
        if type_dir.is_dir()
        for doc_dir in type_dir.iterdir()
        if (doc_dir / "_analysis_done.json").exists()
    ) if analyzed_dir.exists() else 0

    progress_pct = min(
        (analyzed_documents / total_documents * 100) if total_documents > 0 else 0,
        100.0,
    )

    return {
        "total_paragraphs": 0,       # not computed (slow) — use document count
        "analyzed_paragraphs": 0,
        "total_documents": total_documents,
        "analyzed_documents": analyzed_documents,
        "progress_pct": progress_pct,
    }


# ---------------------------------------------------------------------------
# Aggregation — single-pass streaming where possible
# ---------------------------------------------------------------------------

def compute_summary_and_aggregates(scores: list[dict]) -> tuple[dict, list, list, list, dict]:
    """
    Single pass over all scores to compute:
      - summary statistics
      - per-document aggregates
      - per-year aggregates
      - distribution bins
      - category counts

    Returns (summary, by_doc_list, by_year_list, distribution_dict, by_category_dict)
    """
    if not scores:
        empty = {"error": "No scores found"}
        return empty, [], [], {}, {}

    # ---- accumulators ----
    n = 0
    s1 = 0.0      # sum of scores
    s2 = 0.0      # sum of score²
    sabs = 0.0    # sum of |score|
    s_min = float("inf")
    s_max = float("-inf")
    total_words = 0
    pos_count = neg_count = neut_count = 0
    hi_pos = hi_neg = 0

    # per-document: celex -> {s1, sabs, n, pos, neg, s_min, s_max, year, doc_type}
    by_doc: dict[str, dict] = {}

    # per-year: year -> same shape
    by_year: dict[int, dict] = {}

    # distribution: 21 bins from -1..+1
    BINS = 21
    bin_edges = [-1.0 + i * (2.0 / BINS) for i in range(BINS + 1)]
    bin_counts = [0] * BINS

    # category keyword sets (lowercase)
    cat_kw = {
        "agriculture": ["farm", "agri", "crop", "livestock", "dairy", "wine", "olive", "fish"],
        "industry":    ["manufactur", "producer", "industrial", "factory", "plant"],
        "finance":     ["bank", "financ", "credit", "insurance", "investment"],
        "digital":     ["data", "digital", "online", "platform", "software", "tech"],
        "environment": ["environment", "emission", "pollut", "climate", "green"],
        "health":      ["health", "medical", "pharma", "patient", "hospital"],
        "labor":       ["worker", "employee", "labor", "employ", "wage"],
        "trade":       ["import", "export", "trade", "customs", "tariff"],
        "transport":   ["transport", "vehicle", "aviation", "maritime", "rail"],
        "sme":         ["sme", "small", "medium", "enterprise", "startup"],
    }
    by_cat: dict[str, dict] = {}

    def _acc(d, score, year, doc_type):
        """Update an accumulator dict in place."""
        d["n"] += 1
        d["s1"] += score
        d["sabs"] += abs(score)
        if score < d["s_min"]: d["s_min"] = score
        if score > d["s_max"]: d["s_max"] = score
        if score > POSITIVE_THRESHOLD: d["pos"] += 1
        elif score < NEGATIVE_THRESHOLD: d["neg"] += 1
        if "year" not in d and year is not None:
            d["year"] = year
        if "doc_type" not in d and doc_type:
            d["doc_type"] = doc_type

    def _empty_acc():
        return {"n": 0, "s1": 0.0, "sabs": 0.0, "s_min": float("inf"),
                "s_max": float("-inf"), "pos": 0, "neg": 0}

    all_scores_list = []   # keep for top-N and median

    for rec in scores:
        score = rec.get("score")
        if score is None:
            continue

        celex = rec.get("celex", "unknown")
        year  = rec.get("year")
        doc_type = rec.get("doc_type", "")

        all_scores_list.append(score)
        n += 1
        s1   += score
        s2   += score * score
        sabs += abs(score)
        if score < s_min: s_min = score
        if score > s_max: s_max = score

        if score > POSITIVE_THRESHOLD:
            pos_count += 1
            if score >= HIGH_POSITIVE: hi_pos += 1
        elif score < NEGATIVE_THRESHOLD:
            neg_count += 1
            if score <= HIGH_NEGATIVE: hi_neg += 1
        else:
            neut_count += 1

        # word count — only len of split (no join copy)
        orig = rec.get("original_text")
        if orig:
            total_words += orig.count(" ") + 1  # ~fast approximation

        # per-doc accumulator
        if celex not in by_doc:
            by_doc[celex] = _empty_acc()
        _acc(by_doc[celex], score, year, doc_type)
        by_doc[celex].setdefault("celex", celex)

        # per-year accumulator
        if year is not None:
            if year not in by_year:
                by_year[year] = _empty_acc()
                by_year[year]["word_count"] = 0
            _acc(by_year[year], score, year, doc_type)
            if orig:
                by_year[year]["word_count"] += orig.count(" ") + 1

        # distribution bin — O(log BINS) via bisect
        idx = bisect.bisect_right(bin_edges, score) - 1
        idx = max(0, min(BINS - 1, idx))
        bin_counts[idx] += 1

        # category
        text = (
            (orig or "") + " " +
            rec.get("affected_group", "") + " " +
            rec.get("reasoning", "")
        ).lower()
        matched_cat = "other"
        for cat, keywords in cat_kw.items():
            if any(kw in text for kw in keywords):
                matched_cat = cat
                break
        if matched_cat not in by_cat:
            by_cat[matched_cat] = _empty_acc()
        _acc(by_cat[matched_cat], score, year, doc_type)

    if n == 0:
        return {"error": "No valid scores"}, [], [], {}, {}

    mean = s1 / n
    variance = s2 / n - mean * mean
    std_dev = variance ** 0.5

    all_scores_list.sort()
    median = all_scores_list[n // 2]

    summary = {
        "total_documents": len(by_doc),
        "total_paragraphs": n,
        "total_words": total_words,
        "mean_score": mean,
        "mean_abs_bias": sabs / n,
        "median_score": median,
        "min_score": s_min,
        "max_score": s_max,
        "std_dev": std_dev,
        "positive_count": pos_count,
        "negative_count": neg_count,
        "neutral_count": neut_count,
        "positive_pct": pos_count / n * 100,
        "negative_pct": neg_count / n * 100,
        "neutral_pct": neut_count / n * 100,
        "high_positive_count": hi_pos,
        "high_negative_count": hi_neg,
    }

    # Materialise per-document list
    doc_list = []
    for celex, acc in by_doc.items():
        nn = acc["n"]
        doc_list.append({
            "celex": celex,
            "doc_type": acc.get("doc_type", ""),
            "year": acc.get("year"),
            "paragraph_count": nn,
            "mean_score": acc["s1"] / nn,
            "mean_abs_bias": acc["sabs"] / nn,
            "max_score": acc["s_max"],
            "min_score": acc["s_min"],
            "positive_count": acc["pos"],
            "negative_count": acc["neg"],
            "bias_ratio": (acc["pos"] + acc["neg"]) / nn,
        })
    doc_list.sort(key=lambda x: abs(x["mean_score"]), reverse=True)

    # Materialise per-year list
    year_list = []
    for year, acc in sorted(by_year.items()):
        nn = acc["n"]
        pos_n = acc["pos"]
        neg_n = acc["neg"]
        # Count unique docs for this year from by_doc
        unique_docs = sum(
            1 for d in doc_list if d.get("year") == year
        )
        year_list.append({
            "year": year,
            "document_count": unique_docs,
            "paragraph_count": nn,
            "word_count": acc.get("word_count", 0),
            "mean_score": acc["s1"] / nn,
            "mean_abs_bias": acc["sabs"] / nn,
            "positive_count": pos_n,
            "negative_count": neg_n,
            "positive_pct": pos_n / nn * 100,
            "negative_pct": neg_n / nn * 100,
        })

    distribution = {
        "bin_edges": bin_edges,
        "bin_counts": bin_counts,
        "bin_labels": [f"{bin_edges[i]:.2f}" for i in range(BINS)],
    }

    # Materialise category dict
    cat_dict = {}
    for cat, acc in by_cat.items():
        nn = acc["n"]
        cat_dict[cat] = {
            "count": nn,
            "mean_score": acc["s1"] / nn,
            "mean_abs_bias": acc["sabs"] / nn,
            "positive_count": acc["pos"],
            "negative_count": acc["neg"],
            "max_score": acc["s_max"],
            "min_score": acc["s_min"],
        }

    return summary, doc_list, year_list, distribution, cat_dict


def get_top_scores(scores: list[dict], n: int = 20, positive: bool = True) -> list[dict]:
    """Get top N most positive or negative scores."""
    if positive:
        filtered = [s for s in scores if s.get("score", 0) > POSITIVE_THRESHOLD]
        filtered.sort(key=lambda x: x.get("score", 0), reverse=True)
    else:
        filtered = [s for s in scores if s.get("score", 0) < NEGATIVE_THRESHOLD]
        filtered.sort(key=lambda x: x.get("score", 0))
    return filtered[:n]


# ---------------------------------------------------------------------------
# Report Generation
# ---------------------------------------------------------------------------

def generate_reports(
    analyzed_dir: Path,
    parsed_dir: Path,
    reports_dir: Path,
    top_n: int = 20,
    export_csv: bool = False,
):
    """Generate all aggregation reports."""

    reports_dir.mkdir(parents=True, exist_ok=True)

    log.info("Collecting scores...")
    scores = collect_all_scores(analyzed_dir)
    log.info(f"Found {len(scores)} score records.")

    if not scores:
        log.warning("No scores found. Run analyze_fairness.py first.")
        return

    # Progress stats (fast — no file reads)
    progress = get_progress_stats(analyzed_dir, parsed_dir)
    log.info(
        f"Progress: {progress['analyzed_documents']}/{progress['total_documents']} documents "
        f"({progress['progress_pct']:.1f}%)"
    )

    # Single-pass aggregation
    log.info("Computing aggregates (single pass)...")
    summary, by_doc, by_year, distribution, by_category = compute_summary_and_aggregates(scores)

    summary["progress"] = progress
    summary["generated"] = datetime.now(timezone.utc).isoformat()

    with open(reports_dir / "summary.json", "w") as f:
        json.dump(summary, f, indent=2)
    log.info(f"  Mean score: {summary.get('mean_score', 0):.4f}")
    log.info(f"  Positive: {summary.get('positive_count', 0)} ({summary.get('positive_pct', 0):.1f}%)")
    log.info(f"  Negative: {summary.get('negative_count', 0)} ({summary.get('negative_pct', 0):.1f}%)")

    # Top positive / negative
    log.info(f"Finding top {top_n} scores...")
    top_positive = get_top_scores(scores, top_n, positive=True)
    top_negative = get_top_scores(scores, top_n, positive=False)

    with open(reports_dir / "top_positive.json", "w") as f:
        json.dump(top_positive, f, indent=2, ensure_ascii=False)
    if top_positive:
        log.info(f"  Highest: {top_positive[0].get('score', 0):.3f} - {top_positive[0].get('ref', 'N/A')}")

    with open(reports_dir / "top_negative.json", "w") as f:
        json.dump(top_negative, f, indent=2, ensure_ascii=False)
    if top_negative:
        log.info(f"  Lowest: {top_negative[0].get('score', 0):.3f} - {top_negative[0].get('ref', 'N/A')}")

    with open(reports_dir / "by_document.json", "w") as f:
        json.dump(by_doc, f, indent=2)
    log.info(f"  Documents with scores: {len(by_doc)}")

    with open(reports_dir / "by_year.json", "w") as f:
        json.dump(by_year, f, indent=2)
    if by_year:
        log.info(f"  Years covered: {by_year[0]['year']} - {by_year[-1]['year']}")

    with open(reports_dir / "distribution.json", "w") as f:
        json.dump(distribution, f, indent=2)

    with open(reports_dir / "by_category.json", "w") as f:
        json.dump(by_category, f, indent=2)
    for cat, stats in sorted(by_category.items(), key=lambda x: abs(x[1]["mean_score"]), reverse=True)[:5]:
        log.info(f"  {cat}: mean={stats['mean_score']:.3f}, count={stats['count']}")

    if export_csv:
        log.info("Exporting to CSV...")
        csv_file = reports_dir / "all_scores.csv"
        with open(csv_file, "w", newline="", encoding="utf-8") as f:
            if scores:
                writer = csv.DictWriter(f, fieldnames=list(scores[0].keys()))
                writer.writeheader()
                writer.writerows(scores)

        csv_file = reports_dir / "by_document.csv"
        with open(csv_file, "w", newline="", encoding="utf-8") as f:
            if by_doc:
                writer = csv.DictWriter(f, fieldnames=list(by_doc[0].keys()))
                writer.writeheader()
                writer.writerows(by_doc)
        log.info("  CSV files exported.")

    log.info("=" * 60)
    log.info(f"Reports generated in: {reports_dir}")
    log.info("=" * 60)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR

    parser = argparse.ArgumentParser(
        description="Aggregate fairness scores and generate reports",
    )
    parser.add_argument("--data-dir", "-d", type=Path, default=DATA_DIR,
                        help=f"Data directory (default: {DATA_DIR})")
    parser.add_argument("--top", "-n", type=int, default=20,
                        help="Number of top scores to include (default: 20)")
    parser.add_argument("--csv", action="store_true",
                        help="Export data to CSV files")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Enable debug logging")

    args = parser.parse_args()
    DATA_DIR = args.data_dir

    if args.verbose:
        log.setLevel(logging.DEBUG)

    analyzed_dir = DATA_DIR / "analyzed"
    parsed_dir   = DATA_DIR / "parsed"
    reports_dir  = DATA_DIR / "reports"

    if not analyzed_dir.exists():
        log.error(f"Analyzed directory not found: {analyzed_dir}")
        log.error("Run analyze_fairness.py first.")
        sys.exit(1)

    log.info("=" * 60)
    log.info("EU Law Fairness Score Aggregation")
    log.info(f"  Data dir:     {DATA_DIR.resolve()}")
    log.info(f"  Top N:        {args.top}")
    log.info(f"  Export CSV:   {args.csv}")
    log.info("=" * 60)

    generate_reports(
        analyzed_dir=analyzed_dir,
        parsed_dir=parsed_dir,
        reports_dir=reports_dir,
        top_n=args.top,
        export_csv=args.csv,
    )


if __name__ == "__main__":
    main()
