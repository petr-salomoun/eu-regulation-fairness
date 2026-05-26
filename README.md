# EU Regulation Fairness

An AI analysis of 65 years of European Union legislation — scoring every paragraph for who it benefits or burdens.

**→ [Read the full report](REPORT.md)**  
**→ [Interactive HTML version](REPORT.html)** (open locally in a browser)

## What this is

Every paragraph of 25,364 EUR-Lex documents (1960–2026) was scored by GPT-5-mini on a **−1 to +1** scale:
- **+1** = disproportionately benefits a narrow group
- **−1** = disproportionately burdens a narrow group  
- **0** = applies broadly and equally

5.3 million paragraphs, 522 million words, ~350M tokens processed.

## Key findings

- **65.4%** of all paragraphs are neutral (score near zero)
- **18.1%** benefit specific groups, **16.5%** burden them
- Mean score: **−0.011** — slightly negative, largely driven by sanctions legislation
- Biggest positive bias: feed additive & GMO authorisations naming specific patent holders (Monsanto/Bayer)
- Biggest negative bias: sanctions regimes (Russia/Ukraine, North Korea, Belarus) — by design

## Repository contents

```
REPORT.md                  Full analysis report
REPORT.html                Interactive version with Plotly charts (open in browser)
docs/charts/               PNG charts embedded in REPORT.md
generate_report_md.py      Regenerates REPORT.md + PNG charts from data
generate_report.py         Generates the HTML report
data/
  biased_documents.csv.gz  Per-document stats for docs with |mean_score| > 0.4 (1,043 docs)
  biased_scores.csv.gz     Paragraph-level scores for those docs (214,683 paragraphs)
  by_year.json.gz           Year-by-year aggregate statistics (1960–2026)
  by_category.json.gz       Statistics by sector category
  summary.json.gz           Overall summary statistics
  distribution.json.gz      Score distribution histogram data
  top_positive.json.gz      Top positively-scored paragraph examples
  top_negative.json.gz      Top negatively-scored paragraph examples
```

## Data notes

- **biased_scores.csv.gz** contains paragraph-level scores only for documents with `|mean_score| > 0.4`. For the full dataset contact the author.
- All data is derived from EUR-Lex, which is published under the EUR-Lex reuse policy.

## License & attribution

Freely usable for any purpose including commercial use. Any publication or derivative work must credit:

> *Analysis by Petr Salomoun · [petr.salomoun@gmail.com](mailto:petr.salomoun@gmail.com)*
