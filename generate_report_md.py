#!/usr/bin/env python3
"""
Generate REPORT.md with embedded PNG charts in the same visual style as the
existing HTML visualizations (white cards, #1a365d navy, #c53030 red, #2b6cb0 blue).

Run: python generate_report_md.py
Output: REPORT.md + docs/charts/*.png
"""

import json
import os
from pathlib import Path

import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

DATA_DIR   = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))
REPORTS    = DATA_DIR / "reports"
CHART_DIR  = Path(__file__).parent / "docs" / "charts"
OUT_FILE   = Path(__file__).parent / "REPORT.md"

CHART_DIR.mkdir(parents=True, exist_ok=True)

# ─── visual constants (match existing HTML viz) ──────────────────────────────
NAVY   = "#1a365d"
RED    = "#c53030"
BLUE   = "#2b6cb0"
PURPLE = "#805ad5"
GREY   = "#718096"
GREEN  = "#276749"
BG     = "white"
GRID   = "#e2e8f0"
FONT   = dict(family="'Segoe UI', 'Helvetica Neue', Arial, sans-serif", color="#2d3748")

def base_layout(**kwargs):
    defaults = dict(
        plot_bgcolor=BG,
        paper_bgcolor=BG,
        font=FONT,
        margin=dict(l=70, r=30, t=40, b=55),
        xaxis=dict(showgrid=True, gridcolor=GRID, linecolor="#cbd5e0", zeroline=False),
        yaxis=dict(showgrid=True, gridcolor=GRID, linecolor="#cbd5e0", zeroline=False),
    )
    defaults.update(kwargs)
    return defaults

def save(fig, name, width=900, height=360):
    path = CHART_DIR / f"{name}.png"
    pio.write_image(fig, str(path), width=width, height=height, scale=2)
    return path

# ─── load data ───────────────────────────────────────────────────────────────
summary = json.loads((REPORTS / "summary.json").read_text())
by_year = json.loads((REPORTS / "by_year.json").read_text())
by_cat  = json.loads((REPORTS / "by_category.json").read_text())
by_doc  = json.loads((REPORTS / "by_document.json").read_text())
dist    = json.loads((REPORTS / "distribution.json").read_text())
top_pos = json.loads((REPORTS / "top_positive.json").read_text())
top_neg = json.loads((REPORTS / "top_negative.json").read_text())

# ─── year data ───────────────────────────────────────────────────────────────
# Full history (1960–today) for all timeline charts
years_all = by_year  # all years, no cutoff
Y   = [y["year"]          for y in years_all]
YD  = [y["document_count"] for y in years_all]
YM  = [y["mean_score"]     for y in years_all]
YMAB= [y["mean_abs_bias"]  for y in years_all]
YP  = [y["positive_pct"]   for y in years_all]
YN  = [y["negative_pct"]   for y in years_all]

# ─── distribution ────────────────────────────────────────────────────────────
edges   = dist["bin_edges"]
counts  = dist["bin_counts"]
total_p = sum(counts)
mid     = [(edges[i] + edges[i+1]) / 2 for i in range(len(counts))]
pct_v   = [c / total_p * 100 for c in counts]
bcolors = [BLUE if m < -0.05 else (RED if m > 0.05 else GREY) for m in mid]

# ─── categories ──────────────────────────────────────────────────────────────
cat_items = sorted(
    [(k, v) for k, v in by_cat.items() if k != "other"],
    key=lambda x: x[1]["mean_score"]
)
CN   = [k.title()                               for k, _ in cat_items]
CM   = [v["mean_score"]                         for _, v in cat_items]
CMAB = [v["mean_abs_bias"]                      for _, v in cat_items]
CP   = [v["positive_count"]/v["count"]*100      for _, v in cat_items]
CNEG = [v["negative_count"]/v["count"]*100      for _, v in cat_items]
CC   = [BLUE if m < 0 else RED                  for m in CM]

# ─── top docs ────────────────────────────────────────────────────────────────
seen = set()
top_pos_docs = []
for d in sorted(by_doc, key=lambda x: x["mean_score"], reverse=True):
    if d["paragraph_count"] >= 20 and d["celex"] not in seen:
        top_pos_docs.append(d); seen.add(d["celex"])
    if len(top_pos_docs) == 10: break

seen = set()
top_neg_docs = []
for d in sorted(by_doc, key=lambda x: x["mean_score"]):
    if d["paragraph_count"] >= 20 and d["celex"] not in seen:
        top_neg_docs.append(d); seen.add(d["celex"])
    if len(top_neg_docs) == 10: break

# ═══════════════════════════════════════════════════════════════════
# CHART 1 — score distribution
# ═══════════════════════════════════════════════════════════════════
fig = go.Figure()
fig.add_trace(go.Bar(
    x=mid, y=pct_v,
    marker=dict(color=bcolors, line=dict(color="rgba(0,0,0,0.08)", width=0.5)),
    hovertemplate="Score %{x:.2f}: %{y:.1f}%<extra></extra>",
))
fig.add_vline(x=0, line=dict(color="#444", dash="dash", width=1.2))
fig.add_annotation(x=-0.55, y=max(pct_v)*0.88, text="Burdens narrow groups",
                   font=dict(color=BLUE, size=11), showarrow=False)
fig.add_annotation(x=0.55,  y=max(pct_v)*0.88, text="Benefits narrow groups",
                   font=dict(color=RED,  size=11), showarrow=False)
fig.update_layout(**base_layout(
    title=dict(text="Score distribution across all 5.26 million paragraphs", font=dict(size=14, color=NAVY), x=0),
    xaxis_title="Bias score", yaxis_title="% of paragraphs",
    showlegend=False, height=360,
))
save(fig, "01_distribution")

# ═══════════════════════════════════════════════════════════════════
# CHART 2 — mean score over time
# ═══════════════════════════════════════════════════════════════════
marker_colors = [RED if m > 0 else BLUE for m in YM]
fig = go.Figure()
fig.add_hline(y=0, line=dict(color="#bbb", dash="dash", width=1))
fig.add_trace(go.Scatter(
    x=Y, y=YM, mode="lines+markers",
    line=dict(color=NAVY, width=2.5),
    marker=dict(size=6, color=marker_colors, line=dict(width=1.5, color="white")),
    hovertemplate="%{x}: %{y:+.3f}<extra></extra>",
))
fig.update_layout(**base_layout(
    title=dict(text="Mean bias score per year (1960–2026)", font=dict(size=14, color=NAVY), x=0),
    xaxis_title="Year", yaxis_title="Mean bias score",
    yaxis_tickformat="+.3f",
    showlegend=False, height=340,
))
save(fig, "02_mean_score_trend", height=340)

# ═══════════════════════════════════════════════════════════════════
# CHART 3 — volume + MAB side by side (MAB panel has linear trend)
# ═══════════════════════════════════════════════════════════════════
import numpy as np
_x = np.array(Y, dtype=float)
_y = np.array(YMAB, dtype=float)
_m, _b = np.polyfit(_x, _y, 1)
MAB_TREND = (_m * _x + _b).tolist()

fig = make_subplots(rows=1, cols=2,
                    subplot_titles=("Annual legislative volume (documents)",
                                    "Mean Absolute Bias per year"))
fig.add_trace(go.Bar(x=Y, y=YD,
                     marker=dict(color=BLUE, opacity=0.75),
                     hovertemplate="%{x}: %{y:,}<extra></extra>",
                     showlegend=False), row=1, col=1)
fig.add_trace(go.Scatter(x=Y, y=YMAB, mode="lines+markers",
                         line=dict(color=PURPLE, width=2.5),
                         marker=dict(size=5),
                         hovertemplate="%{x}: MAB=%{y:.3f}<extra></extra>",
                         name="MAB", showlegend=False), row=1, col=2)
fig.add_trace(go.Scatter(x=Y, y=MAB_TREND, mode="lines",
                         line=dict(color="rgba(180,50,50,0.7)", width=2, dash="dash"),
                         name="Trend", showlegend=False,
                         hovertemplate="Trend %{x}: %{y:.3f}<extra></extra>"), row=1, col=2)
fig.update_layout(
    plot_bgcolor=BG, paper_bgcolor=BG, font=FONT,
    margin=dict(l=60, r=20, t=60, b=55),
    height=340,
)
for ax in ["xaxis", "xaxis2"]:
    fig.update_layout(**{ax: dict(showgrid=True, gridcolor=GRID, title="Year")})
fig.update_layout(yaxis=dict(showgrid=True, gridcolor=GRID, title="Documents"))
fig.update_layout(yaxis2=dict(showgrid=True, gridcolor=GRID, title="MAB"))
save(fig, "03_volume_mab", width=1000, height=340)

# ═══════════════════════════════════════════════════════════════════
# CHART 01b — document volume full history (for Section 1b)
# ═══════════════════════════════════════════════════════════════════
fig = go.Figure()
fig.add_trace(go.Bar(
    x=Y, y=YD,
    marker=dict(color=BLUE, opacity=0.75),
    hovertemplate="%{x}: %{y:,} documents<extra></extra>",
))
fig.update_layout(**base_layout(
    title=dict(text="Annual legislative output (documents) — full history 1960–2026", font=dict(size=14, color=NAVY), x=0),
    xaxis_title="Year", yaxis_title="Documents",
    showlegend=False, height=340,
))
save(fig, "01b_volume_history", height=340)

# ═══════════════════════════════════════════════════════════════════
# CHART 4 — positive vs negative % area chart
# ═══════════════════════════════════════════════════════════════════
fig = go.Figure()
fig.add_trace(go.Scatter(
    x=Y, y=YP, name="Benefits narrow group",
    fill="tozeroy", mode="lines",
    line=dict(color=RED, width=1.5),
    fillcolor="rgba(197,48,48,0.18)",
    hovertemplate="%{x} — positive: %{y:.1f}%<extra></extra>",
))
fig.add_trace(go.Scatter(
    x=Y, y=YN, name="Burdens narrow group",
    fill="tozeroy", mode="lines",
    line=dict(color=BLUE, width=1.5),
    fillcolor="rgba(43,108,176,0.18)",
    hovertemplate="%{x} — negative: %{y:.1f}%<extra></extra>",
))
fig.update_layout(**base_layout(
    title=dict(text="Share of positively and negatively biased paragraphs per year (1960–2026)", font=dict(size=14, color=NAVY), x=0),
    xaxis_title="Year", yaxis_title="% of paragraphs",
    yaxis_ticksuffix="%",
    legend=dict(x=0.02, y=0.98, bgcolor="rgba(255,255,255,0.9)", bordercolor=GRID, borderwidth=1),
    height=340,
))
save(fig, "04_composition", height=340)

# ═══════════════════════════════════════════════════════════════════
# CHART 5 — sector mean score (horizontal bar)
# ═══════════════════════════════════════════════════════════════════
fig = go.Figure(go.Bar(
    x=CM, y=CN, orientation="h",
    marker=dict(color=CC, opacity=0.85),
    hovertemplate="%{y}: %{x:+.3f}<extra></extra>",
))
fig.add_vline(x=0, line=dict(color="#444", width=1.2))
fig.update_layout(**base_layout(
    title=dict(text="Mean bias score by sector (positive = net beneficiary)", font=dict(size=14, color=NAVY), x=0),
    xaxis_title="Mean bias score", xaxis_tickformat="+.3f",
    margin=dict(l=110, r=30, t=45, b=55),
    showlegend=False, height=380,
))
save(fig, "05_sector_mean", height=380)

# ═══════════════════════════════════════════════════════════════════
# CHART 6 — sector MAB + sector pos/neg grouped
# ═══════════════════════════════════════════════════════════════════
fig = make_subplots(rows=1, cols=2,
                    subplot_titles=("Mean Absolute Bias by sector",
                                    "% positive vs % negative by sector"))
fig.add_trace(go.Bar(x=CMAB, y=CN, orientation="h",
                     marker=dict(color=PURPLE, opacity=0.8),
                     hovertemplate="%{y} MAB: %{x:.3f}<extra></extra>",
                     showlegend=False), row=1, col=1)
fig.add_trace(go.Bar(x=CP, y=CN, orientation="h", name="Benefits narrow group",
                     marker=dict(color="rgba(197,48,48,0.8)"),
                     hovertemplate="%{y} positive: %{x:.1f}%<extra></extra>"), row=1, col=2)
fig.add_trace(go.Bar(x=CNEG, y=CN, orientation="h", name="Burdens narrow group",
                     marker=dict(color="rgba(43,108,176,0.8)"),
                     hovertemplate="%{y} negative: %{x:.1f}%<extra></extra>"), row=1, col=2)
fig.update_layout(
    plot_bgcolor=BG, paper_bgcolor=BG, font=FONT,
    barmode="group",
    margin=dict(l=110, r=20, t=60, b=55),
    legend=dict(x=0.55, y=0.05, bgcolor="rgba(255,255,255,0.9)"),
    height=380,
)
for ax in ["xaxis", "xaxis2"]:
    fig.update_layout(**{ax: dict(showgrid=True, gridcolor=GRID)})
for ay in ["yaxis", "yaxis2"]:
    fig.update_layout(**{ay: dict(showgrid=True, gridcolor=GRID)})
save(fig, "06_sector_detail", width=1100, height=380)

# ═══════════════════════════════════════════════════════════════════
# CHART 7 — top pos / neg docs
# ═══════════════════════════════════════════════════════════════════
tp_labels = [f"{d['celex']} ({d['year']})" for d in top_pos_docs][::-1]
tp_means  = [d["mean_score"]               for d in top_pos_docs][::-1]
tn_labels = [f"{d['celex']} ({d['year']})" for d in top_neg_docs][::-1]
tn_means  = [d["mean_score"]               for d in top_neg_docs][::-1]

fig = make_subplots(rows=1, cols=2,
                    subplot_titles=("Top 10 most positively-biased documents (≥20 paras)",
                                    "Top 10 most negatively-biased documents (≥20 paras)"))
fig.add_trace(go.Bar(x=tp_means, y=tp_labels, orientation="h",
                     marker=dict(color="rgba(197,48,48,0.85)"),
                     hovertemplate="%{y}: %{x:+.3f}<extra></extra>",
                     showlegend=False), row=1, col=1)
fig.add_trace(go.Bar(x=tn_means, y=tn_labels, orientation="h",
                     marker=dict(color="rgba(43,108,176,0.85)"),
                     hovertemplate="%{y}: %{x:+.3f}<extra></extra>",
                     showlegend=False), row=1, col=2)
fig.update_layout(
    plot_bgcolor=BG, paper_bgcolor=BG, font=FONT,
    margin=dict(l=190, r=20, t=60, b=55),
    height=380,
)
for ax in ["xaxis", "xaxis2"]:
    fig.update_layout(**{ax: dict(showgrid=True, gridcolor=GRID, tickformat="+.2f")})
for ay in ["yaxis", "yaxis2"]:
    fig.update_layout(**{ay: dict(showgrid=True, gridcolor=GRID)})
save(fig, "07_top_docs", width=1200, height=380)

print("All charts saved.")

# ═══════════════════════════════════════════════════════════════════
# BUILD REPORT.md
# ═══════════════════════════════════════════════════════════════════

def fmt(n): return f"{int(n):,}"
def fmtf(n, d=3): return f"{n:+.{d}f}"
def pct(n): return f"{n:.1f}%"

total_docs  = summary["total_documents"]
total_paras = summary["total_paragraphs"]
total_words = summary["total_words"]
mean_score  = summary["mean_score"]
mab         = summary["mean_abs_bias"]
pos_pct_v   = summary["positive_pct"]
neg_pct_v   = summary["negative_pct"]
neut_pct_v  = summary["neutral_pct"]

words_disp  = f"{total_words / 1e6:.0f} million"
paras_disp  = f"{total_paras / 1e6:.1f} million"

def callout_block(p, positive=True):
    score = p.get("score", 0)
    celex = p.get("celex", "")
    ref   = p.get("ref", "")
    group = p.get("affected_group", "")
    text  = (p.get("original_text") or "").strip()
    if len(text) > 300:
        text = text[:300].rsplit(" ", 1)[0] + "…"
    direction = "benefits" if positive else "burdens"
    lq = "\u201c"
    rq = "\u201d"
    return (f"> **Score {score:+.2f}** \u2014 {celex} \u00b7 `{ref}`  \n"
            f"> *Affected group: {group}*  \n"
            f">  \n"
            f"> {lq}{text}{rq}\n")

callouts_pos = "\n".join(
    callout_block(p, True)
    for p in [x for x in top_pos if x.get("original_text") and len(x.get("original_text","")) > 80][:3]
)
callouts_neg = "\n".join(
    callout_block(p, False)
    for p in [x for x in top_neg if x.get("original_text") and len(x.get("original_text","")) > 80][:3]
)

def doc_table_md(docs, positive=True):
    TITLES = {
        "31993D0606": "Commission Decision — approved fishery establishments (Canada)",
        "32019D1579": "Commission Implementing Decision — GMO authorisations (Monsanto/Bayer)",
        "32021D0184": "Commission Implementing Decision — GMO authorisations (Bayer/Monsanto)",
        "31984L0167": "Council Directive — less-favoured farming areas, Italy",
        "32019R0221": "Commission Implementing Regulation — feed additive authorisations (phytase, xylanase, protease)",
        "32005D0813": "Commission Decision — approved fishery establishments",
        "32013D0155": "Commission Implementing Decision — EU aid to reference laboratories",
        "32004D0850": "Commission Decision — approved fishery establishments",
        "32008D0427": "Commission Decision — approved fishery establishments",
        "32013D0451": "Commission Decision — Daimler engine encapsulation as CO₂ innovation",
        "32017D0994": "Council Decision — North Korea (DPRK) restrictive measures",
        "32014R0810": "Council Implementing Regulation — Ukraine/Russia sanctions",
        "32011D0069": "Council Decision — Belarus officials, restrictive measures",
        "32022R0408": "Council Implementing Regulation — Ukraine/Russia sanctions (Mar 2022)",
        "32020R0398": "Council Implementing Regulation — Ukraine/Russia sanctions (Mar 2020)",
        "32025R0631": "Council Implementing Regulation — Belarus sanctions (Mar 2025)",
        "32025R0042": "Council Implementing Regulation — Venezuela sanctions (Jan 2025)",
        "32014R0081": "Council Implementing Regulation — Tunisia sanctions",
        "32014D0049": "Council Decision — Tunisia sanctions",
        "32025R0958": "Council Implementing Regulation — Russia sanctions (May 2025)",
    }
    rows = "\n".join(
        f"| `{d['celex']}` | {TITLES.get(d['celex'], d['celex'])} | {d.get('year','')} "
        f"| {d['mean_score']:+.3f} |"
        for d in docs
    )
    return (
        "| CELEX | Title | Year | Score |\n"
        "|-------|-------|------|-------|\n"
        + rows
    )

CHART = "docs/charts"

md = f"""# EU Regulation Fairness
## An AI Analysis of 65 Years of European Legislation

> **How it works:** Every paragraph of EU legislation was scored by GPT-5-mini on a **−1 to +1** scale — **+1** means it disproportionately benefits a narrow group, **−1** means it burdens one, **0** means it applies broadly and equally. This is a pattern-detection tool, not a legal verdict.

---

## 1 · The Numbers

| Metric | Value |
|--------|-------|
| Documents analyzed | **{fmt(total_docs)}** |
| Paragraphs scored | **{paras_disp}** |
| Words processed | **{words_disp}** |
| Years covered | **1960–2026** |
| Overall mean score | **{mean_score:+.3f}** |
| Mean Absolute Bias (MAB) | **{mab:.3f}** |
| Benefiting narrow groups | **{pct(pos_pct_v)}** |
| Burdening narrow groups | **{pct(neg_pct_v)}** |
| Neutral / broadly applicable | **{pct(neut_pct_v)}** |

**Scope:** Regulations, Directives, and Decisions from the Official Journal (EUR-Lex). Documents under 10,000 characters, plus Recommendations, opinions, and preparatory acts are excluded.

---

## 1b · Legislative Output Has Grown Dramatically

EU output was minimal in the 1970s, grew steadily as the single market was built, stabilised at 500–800 documents per year through the 2000s and 2010s, then broke records every year from 2022 onwards.

![Legislative output 1960–2026]({CHART}/01b_volume_history.png)

| Period | Docs/year | Character |
|--------|-----------|-----------|
| 1960–1976 | <5 | Foundational treaties |
| 1977–1993 | 50–480 | Single market; slight positive bias |
| 1994–2010 | 440–790 | Mature regulatory state; near-zero bias |
| 2011–2019 | 590–790 | Sanctions growth begins; drift turns negative |
| 2020–2025 | 725–1,225 | Sanctions inflation; strongly negative mean |

The early positive bias reflects CAP build-out — rules that name specific products, geographic zones, and approved establishments. The post-2020 negative shift is driven by Russia/Ukraine sanctions: each update adds hundreds of named persons and entities, pulling the mean down.

---

## 2 · Most EU Law Is Neutral

![Score distribution]({CHART}/01_distribution.png)

**{pct(neut_pct_v)}** of all paragraphs score near zero — broadly applicable to everyone. Of the remaining {pct(100 - neut_pct_v)}: **{pct(pos_pct_v)}** benefits specific groups and **{pct(neg_pct_v)}** burdens them. The slight overall negative mean ({mean_score:+.3f}) is largely a sanctions artefact.

---

## 3 · A Sharp Turn After 2019

![Mean score trend]({CHART}/02_mean_score_trend.png)

![Volume and MAB]({CHART}/03_volume_mab.png)

![Composition]({CHART}/04_composition.png)

Early decades (1960–1990) show a modest positive bias from agricultural and market-building legislation. The mean stays near zero through the 2000s, then turns persistently negative after 2011 as sanctions regimes expand. The post-2022 plunge tracks directly with Russia/Ukraine restrictive measures — each update names hundreds of individuals, pushing scores down across an ever-larger body of text.

**Key data points:**

| Year | Docs | Mean | MAB | Positive% | Negative% |
|------|------|------|-----|-----------|-----------|
| 2000 | 441 | +0.009 | 0.098 | 17.3% | 12.8% |
| 2010 | 620 | +0.012 | 0.118 | 19.0% | 13.1% |
| 2019 | 792 | −0.009 | 0.128 | 18.1% | 16.8% |
| 2020 | 725 | −0.048 | 0.165 | 17.0% | 22.4% |
| 2022 | 962 | −0.068 | 0.173 | 15.9% | 23.7% |
| 2024 | 1,144 | −0.047 | 0.164 | 18.7% | 22.1% |
| 2025 | 1,225 | −0.059 | 0.168 | 15.9% | 22.9% |

---

## 4 · Who Benefits by Sector

![Sector mean score]({CHART}/05_sector_mean.png)

![Sector detail]({CHART}/06_sector_detail.png)

**Agriculture (+0.028, 27.8% positive)** has the highest net positive bias of any sector. Thousands of CAP rules name specific commodities, geographic indications, and corporate products — each one scoring as a benefit to a narrow group.

**Industry (MAB 0.183)** is the most contested sector, with roughly equal volumes of pro- and anti-industry provisions — the fingerprint of a space where winners and losers are explicitly written into law.

**Finance (+0.018)** sits second on the positive side, driven by named product approvals, fund exemptions, and country-level prudential carve-outs.

---

## 5 · The Most Biased Documents

![Top documents]({CHART}/07_top_docs.png)

### Most positively-biased (≥ 20 paragraphs)

{doc_table_md(top_pos_docs, positive=True)}

### Most negatively-biased (≥ 20 paragraphs)

{doc_table_md(top_neg_docs, positive=False)}

**Positive pattern:** Feed additive and GMO authorisations naming specific products and their patent holders, approved establishment lists, company-specific state aid decisions.

**Negative pattern:** Sanctions lists — Ukraine/Russia, North Korea, Belarus, Venezuela, Tunisia. These are designed to target specific persons; the high negative score is expected and appropriate.

**Note on document types:** CFSP Decisions appear alongside Implementing Regulations because they provide the legal basis for the named-person annexes that drive the score. The pipeline includes them for this reason.

---

## 6 · What High-Scoring Paragraphs Look Like

### Benefiting specific groups

{callouts_pos}

### Burdening specific groups

{callouts_neg}

> **Note:** High negative scores are not inherently problematic. Sanctions against authoritarian regimes are designed to be targeted — the AI correctly identifies them as such. Whether the targeting is justified is a policy question, not a scoring one.

---

## 7 · Key Observations

### Feed Additives & GMO Cluster (2019–2021)
**Regulation 2019/221** (282 paragraphs, mean +0.77) amends authorisations for 6-phytase from *Bacillus amyloliquefaciens* (PTA-6507), endo-1,4-beta-xylanase, and protease — each tied to a specific patent holder and TARIC code. Decisions **2019/1579** and **2021/184** list Monsanto/Bayer GMO crop events by proprietary name. The question is whether these authorisations were competitively tendered and whether equivalent products from competing companies receive equivalent treatment.

### Sanctions Inflation Post-2022

| Year | Paragraphs scoring ≤ −0.4 |
|------|---------------------------|
| 2019 | ~15,000 |
| 2020 | ~38,000 (+153%) |
| 2022 | ~54,000 |
| 2024 | ~55,000 |

Each Russia/Ukraine sanctions update adds hundreds of named persons. This single mechanism explains most of the post-2019 negative drift in the mean score.

### Recitals Score Higher Than Articles
Recitals name specific beneficiaries, products, and companies — articles must be worded broadly to be enforceable. High recital scores often reflect legitimate specificity in the reasoning behind a rule, not bias in the operative text.

### What the AI Cannot See
Bias embedded in vague language ("sufficient flexibility for operators") scores near zero. So do numeric thresholds that only large incumbents can meet in practice. The AI reliably flags explicit named beneficiaries — structural bias hidden in technical specifications is largely invisible to it.

---

## 8 · Limitations

- **Not measured:** whether a provision is good policy, legally valid, lobbying-driven, or competitively tendered.
- **False positives:** Country-specific statistical corrections, individual product safety certificates, and other procedurally required named references all score high — even when the naming is routine.
- **False negatives:** Vague incumbent-friendly clauses, high minimum thresholds, and broad exemptions claimed only by a few operators score near zero.
- **Model:** GPT-5-mini reliably flags explicit named exemptions; subtle structural biases in technical thresholds are outside its detection range.

---

*May 2026 · GPT-5-mini · EUR-Lex Cellar API → paragraph extraction → LLM scoring → aggregation · ~350M tokens*

**License:** Freely usable for any purpose. Any publication must credit:
> *Analysis by Petr Salomoun · [petr.salomoun@gmail.com](mailto:petr.salomoun@gmail.com)*
"""

OUT_FILE.write_text(md, encoding="utf-8")
print(f"Report written to: {OUT_FILE}")
print(f"Charts: {list(CHART_DIR.glob('*.png'))}")
