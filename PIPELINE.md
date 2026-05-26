# Pipeline Guide

How to reproduce this analysis from scratch, or run it on new data.

---

## Repository Contents

| File / Directory | Description |
|-----------------|-------------|
| `README.md` | Full analysis report |
| `REPORT.md` | Same report (kept for reference) |
| `PIPELINE.md` | This file |
| `generate_report_md.py` | Regenerates README.md + PNG charts from data files |
| `generate_report.py` | Generates an interactive HTML version |
| `download_eurlex.py` | Stage 1: fetch legislation from EUR-Lex CELLAR API |
| `parse_law.py` | Stage 2: extract paragraphs |
| `analyze_fairness.py` | Stage 3: score paragraphs with GPT-5-mini |
| `aggregate_scores.py` | Stage 4: build report data files |
| `run_pipeline.py` | Orchestrates all stages end-to-end |
| `import_multieurlex.py` | Alternative Stage 1: import from MultiEURLEX dataset |
| `live_stats.py` | Watch scoring progress in real time |
| `visualize.py` | Generate charts independently |
| `docs/charts/` | PNG charts embedded in the report |
| `data/biased_documents.csv.gz` | Per-document statistics for 1,043 docs with \|mean_score\| > 0.4 |
| `data/biased_scores.csv.gz` | Paragraph-level scores for those documents (214,683 rows) |
| `data/by_year.json.gz` | Year-by-year aggregate stats (1960–2026) |
| `data/by_category.json.gz` | Stats by sector |
| `data/summary.json.gz` | Overall summary statistics |
| `data/distribution.json.gz` | Score distribution histogram data |
| `data/top_positive.json.gz` | Example paragraphs with high positive scores |
| `data/top_negative.json.gz` | Example paragraphs with high negative scores |

For the full paragraph-level dataset (5.3M rows, ~4.5 GB uncompressed), contact [petr.salomoun@gmail.com](mailto:petr.salomoun@gmail.com).

---

## Overview

The pipeline has five sequential stages:

```
EUR-Lex API
    │
    ▼
1. download_eurlex.py   — fetch raw legislation text
    │
    ▼
2. parse_law.py         — extract paragraphs with structure
    │
    ▼
3. analyze_fairness.py  — score each paragraph with GPT-5-mini
    │
    ▼
4. aggregate_scores.py  — build report data files
    │
    ▼
5. generate_report_md.py / generate_report.py   — render reports
```

Each stage is independently resumable. You can also run all stages via `run_pipeline.py`.

---

## Requirements

```bash
pip install requests plotly kaleido pandas numpy openai
```

You will need:
- An **OpenAI API key** (or compatible endpoint) for the scoring step
- Internet access to EUR-Lex CELLAR SPARQL endpoint for the download step

Set your key:
```bash
export OPENAI_API_KEY=sk-...
```

---

## Stage 1 · Download legislation

```bash
python download_eurlex.py
```

Downloads Regulations, Directives, and Decisions from EUR-Lex via the CELLAR SPARQL endpoint and REST API. Output goes to `data/raw/{document_type}/{celex_id}/`:

```
data/raw/regulation/32019R0221/
    metadata.json    # celex, type, date, title
    text.txt         # full document text
```

The script is fully resumable — already-downloaded documents are skipped.

**Options:**
```bash
python download_eurlex.py --types regulation directive decision
python download_eurlex.py --year-from 2020 --year-to 2025
python download_eurlex.py --workers 4   # parallel downloads
```

Alternatively, you can import from the **MultiEURLEX dataset** (65k laws, 23 languages) if you have it locally:
```bash
python import_multieurlex.py --input /path/to/multieurlex
```

---

## Stage 2 · Parse and extract paragraphs

```bash
python parse_law.py
```

Splits each document into scoreable units: recitals, articles, definitions, and annexes. Output goes to `data/parsed/{doc_type}/{celex}/paragraphs.json`.

Each paragraph entry includes:
- `ref` — structural reference (e.g. `art-3-2`, `recital-5`)
- `context` — the parent article/section heading
- `original_text` — the paragraph text
- `doc_type`, `year`, `celex`

---

## Stage 3 · Score with LLM

```bash
python analyze_fairness.py
```

Sends each paragraph to GPT-5-mini with a prompt asking for a **−1 to +1 fairness score**:
- **+1**: disproportionately benefits a narrow group
- **−1**: disproportionately burdens a narrow group
- **0**: applies broadly and equally

The model also returns `reasoning` and `affected_group` for each scored paragraph. Output goes to `data/analyzed/{doc_type}/{celex}/scores.json`.

The script is resumable — already-scored documents are skipped.

**Options:**
```bash
python analyze_fairness.py --workers 8      # parallel API calls
python analyze_fairness.py --model gpt-4o   # use a different model
python analyze_fairness.py --batch-size 20  # paragraphs per API call
```

**Cost estimate:** The original run processed ~350M tokens at GPT-4o-mini pricing. At current rates (~$0.15/1M input tokens) a full re-run costs roughly $50–60.

---

## Stage 4 · Aggregate scores

```bash
python aggregate_scores.py
```

Reads all `scores.json` files and produces report data in `data/reports/`:

| File | Contents |
|------|----------|
| `summary.json` | Overall stats (total docs, paragraphs, mean, MAB) |
| `by_year.json` | Year-by-year breakdown (1960–2026) |
| `by_category.json` | Stats by sector (agriculture, finance, etc.) |
| `by_document.json/csv` | Per-document summary |
| `all_scores.csv` | Full paragraph-level scores (~5.3M rows, ~4.5 GB) |
| `distribution.json` | Score histogram |
| `top_positive.json` | 500 highest-scoring paragraphs |
| `top_negative.json` | 500 lowest-scoring paragraphs |

Can be run while Stage 3 is still in progress to get partial statistics:
```bash
python aggregate_scores.py --partial
```

You can also watch live progress during a scoring run:
```bash
python live_stats.py
```

---

## Stage 5 · Generate reports

```bash
# Regenerate README.md + PNG charts (requires plotly + kaleido)
python generate_report_md.py

# Generate interactive HTML report with embedded Plotly charts
python generate_report.py
```

Both scripts read from `data/reports/` and write to the project root. The data directory can be overridden:
```bash
EU_LAW_DATA_DIR=/path/to/data python generate_report_md.py
```

---

## Full pipeline (all stages)

```bash
python run_pipeline.py
```

Runs all five stages in sequence. Each stage is skipped if already complete. Use `--force-stage N` to re-run a specific stage.

---

## Data directory layout

```
data/
├── raw/
│   ├── regulation/{celex}/
│   │   ├── metadata.json
│   │   └── text.txt
│   ├── directive/{celex}/...
│   └── decision/{celex}/...
├── parsed/
│   └── {doc_type}/{celex}/paragraphs.json
├── analyzed/
│   └── {doc_type}/{celex}/scores.json
└── reports/
    ├── summary.json
    ├── by_year.json
    ├── by_category.json
    ├── by_document.json
    ├── by_document.csv
    ├── all_scores.csv
    ├── distribution.json
    ├── top_positive.json
    └── top_negative.json
```

---

## Using this repo's pre-computed data

If you only want to explore results or regenerate charts without re-running the pipeline:

1. Decompress the data files:
   ```bash
   cd data
   for f in *.gz; do gunzip -k "$f"; done
   ```

2. Regenerate the report:
   ```bash
   python generate_report_md.py
   ```

Note: the compressed data in this repo covers only documents with `|mean_score| > 0.4` (1,043 documents, 214,683 paragraphs). For the full dataset contact [petr.salomoun@gmail.com](mailto:petr.salomoun@gmail.com).
