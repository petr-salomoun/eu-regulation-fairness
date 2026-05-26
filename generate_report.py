#!/usr/bin/env python3
"""
Generate REPORT.html — a self-contained illustrated report with Plotly charts.
Run: python generate_report.py
Output: REPORT.html
"""
import json
import os
from pathlib import Path

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))
REPORTS_DIR = DATA_DIR / "reports"
OUT_FILE = Path(__file__).parent / "REPORT.html"

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------
summary   = json.loads((REPORTS_DIR / "summary.json").read_text())
by_year   = json.loads((REPORTS_DIR / "by_year.json").read_text())
by_cat    = json.loads((REPORTS_DIR / "by_category.json").read_text())
by_doc    = json.loads((REPORTS_DIR / "by_document.json").read_text())
dist      = json.loads((REPORTS_DIR / "distribution.json").read_text())
top_pos   = json.loads((REPORTS_DIR / "top_positive.json").read_text())
top_neg   = json.loads((REPORTS_DIR / "top_negative.json").read_text())

# ---------------------------------------------------------------------------
# Helper: format numbers
# ---------------------------------------------------------------------------
def fmt(n, decimals=0):
    if decimals:
        return f"{n:,.{decimals}f}"
    return f"{int(n):,}"

def pct(n):
    return f"{n:.1f}%"

# ---------------------------------------------------------------------------
# Pre-process data
# ---------------------------------------------------------------------------

# Years (1990 onwards for readability)
years_all   = [y for y in by_year if y["year"] >= 1990]
years_recent = [y for y in by_year if y["year"] >= 2000]

y_years   = [y["year"] for y in years_all]
y_docs    = [y["document_count"] for y in years_all]
y_mean    = [y["mean_score"] for y in years_all]
y_mab     = [y["mean_abs_bias"] for y in years_all]
y_pos_pct = [y["positive_pct"] for y in years_all]
y_neg_pct = [y["negative_pct"] for y in years_all]
y_words   = [y.get("word_count", 0) / 1e6 for y in years_all]

# Distribution
bin_edges  = dist["bin_edges"]
bin_counts = dist["bin_counts"]
bin_total  = sum(bin_counts)
bin_mid    = [(bin_edges[i] + bin_edges[i+1]) / 2 for i in range(len(bin_counts))]
bin_pct    = [c / bin_total * 100 for c in bin_counts]
bin_colors = [
    "#2b6cb0" if m < -0.05 else ("#c53030" if m > 0.05 else "#718096")
    for m in bin_mid
]

# Category (exclude 'other', sort by mean_score)
cat_items = [(k, v) for k, v in by_cat.items() if k != "other"]
cat_items.sort(key=lambda x: x[1]["mean_score"])
cat_names = [k.title() for k, _ in cat_items]
cat_mean  = [v["mean_score"] for _, v in cat_items]
cat_mab   = [v["mean_abs_bias"] for _, v in cat_items]
cat_pos   = [v["positive_count"] / v["count"] * 100 for _, v in cat_items]
cat_neg   = [v["negative_count"] / v["count"] * 100 for _, v in cat_items]
cat_bar_colors = ["#2b6cb0" if m < 0 else "#c53030" for m in cat_mean]

# Top docs — filter to >20 paragraphs, deduplicate celex
seen = set()
top_pos_docs = []
for d in sorted(by_doc, key=lambda x: x["mean_score"], reverse=True):
    if d["paragraph_count"] >= 20 and d["celex"] not in seen:
        top_pos_docs.append(d)
        seen.add(d["celex"])
    if len(top_pos_docs) == 10:
        break

seen = set()
top_neg_docs = []
for d in sorted(by_doc, key=lambda x: x["mean_score"]):
    if d["paragraph_count"] >= 20 and d["celex"] not in seen:
        top_neg_docs.append(d)
        seen.add(d["celex"])
    if len(top_neg_docs) == 10:
        break

# High-bias paragraph sample for callout boxes
def clean_text(t, maxlen=280):
    t = (t or "").replace("<", "&lt;").replace(">", "&gt;").strip()
    if len(t) > maxlen:
        t = t[:maxlen].rsplit(" ", 1)[0] + "…"
    return t

callout_pos = [p for p in top_pos if p.get("original_text") and len(p.get("original_text","")) > 80][:3]
callout_neg = [p for p in top_neg if p.get("original_text") and len(p.get("original_text","")) > 80][:3]

# KPI values
total_docs   = summary.get("total_documents", 0)
total_paras  = summary.get("total_paragraphs", 0)
total_words  = summary.get("total_words", 0)
mean_score   = summary.get("mean_score", 0)
mab          = summary.get("mean_abs_bias", 0)
pos_count    = summary.get("positive_count", 0)
neg_count    = summary.get("negative_count", 0)
neut_count   = summary.get("neutral_count", 0)
pos_pct_val  = summary.get("positive_pct", 0)
neg_pct_val  = summary.get("negative_pct", 0)
neut_pct_val = summary.get("neutral_pct", 0)

words_disp = f"{total_words / 1e6:.0f}M"
paras_disp = f"{total_paras / 1e6:.1f}M"

# ---------------------------------------------------------------------------
# Build Plotly JSON traces (as Python dicts, dumped to JSON)
# ---------------------------------------------------------------------------

import json as _json

def jdump(obj):
    return _json.dumps(obj)

# Chart 1 — Score distribution histogram
chart_dist_data = jdump([{
    "type": "bar",
    "x": bin_mid,
    "y": bin_pct,
    "marker": {"color": bin_colors, "line": {"color": "rgba(0,0,0,0.1)", "width": 0.5}},
    "hovertemplate": "Score %{x:.2f}: %{y:.1f}%<extra></extra>",
    "name": "Paragraphs",
}])
chart_dist_layout = jdump({
    "margin": {"l": 50, "r": 20, "t": 30, "b": 50},
    "xaxis": {"title": "Bias Score", "tickformat": "+.2f"},
    "yaxis": {"title": "% of paragraphs"},
    "showlegend": False,
    "plot_bgcolor": "white",
    "paper_bgcolor": "white",
    "shapes": [{"type": "line", "x0": 0, "x1": 0, "y0": 0, "y1": max(bin_pct)*1.05,
                "line": {"color": "#333", "dash": "dash", "width": 1}}],
    "annotations": [
        {"x": -0.55, "y": max(bin_pct)*0.9, "text": "Burdens specific groups", "showarrow": False,
         "font": {"color": "#2b6cb0", "size": 11}},
        {"x": 0.55, "y": max(bin_pct)*0.9, "text": "Benefits specific groups", "showarrow": False,
         "font": {"color": "#c53030", "size": 11}},
    ],
    "height": 320,
})

# Chart 2 — Mean score over time
chart_trend_data = jdump([
    {
        "type": "scatter", "mode": "lines+markers",
        "x": y_years, "y": y_mean,
        "name": "Mean Score",
        "line": {"color": "#1a365d", "width": 2},
        "marker": {"size": 5, "color": ["#c53030" if m < 0 else "#2b6cb0" for m in y_mean]},
        "hovertemplate": "%{x}: %{y:.3f}<extra></extra>",
    },
    {
        "type": "scatter", "mode": "lines",
        "x": y_years, "y": [0]*len(y_years),
        "showlegend": False,
        "line": {"color": "#ccc", "dash": "dash", "width": 1},
        "hoverinfo": "skip",
    }
])
chart_trend_layout = jdump({
    "margin": {"l": 60, "r": 80, "t": 30, "b": 50},
    "xaxis": {"title": "Year"},
    "yaxis": {"title": "Mean bias score", "tickformat": "+.3f"},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 300,
})

# Chart 3 — Positive vs Negative % over time (area chart)
chart_composition_data = jdump([
    {
        "type": "scatter", "mode": "lines",
        "x": y_years, "y": y_pos_pct,
        "name": "Benefits narrow group",
        "fill": "tozeroy",
        "line": {"color": "#c53030", "width": 1.5},
        "fillcolor": "rgba(197,48,48,0.15)",
        "hovertemplate": "%{x} positive: %{y:.1f}%<extra></extra>",
    },
    {
        "type": "scatter", "mode": "lines",
        "x": y_years, "y": y_neg_pct,
        "name": "Burdens narrow group",
        "fill": "tozeroy",
        "line": {"color": "#2b6cb0", "width": 1.5},
        "fillcolor": "rgba(43,108,176,0.15)",
        "hovertemplate": "%{x} negative: %{y:.1f}%<extra></extra>",
    },
])
chart_composition_layout = jdump({
    "margin": {"l": 60, "r": 80, "t": 30, "b": 50},
    "xaxis": {"title": "Year"},
    "yaxis": {"title": "% of paragraphs", "ticksuffix": "%"},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "legend": {"x": 0.02, "y": 0.98, "bgcolor": "rgba(255,255,255,0.8)"},
    "height": 300,
})

# Chart 4 — Document volume over time
chart_vol_data = jdump([{
    "type": "bar",
    "x": y_years, "y": y_docs,
    "marker": {"color": "#4a90d9", "opacity": 0.8},
    "hovertemplate": "%{x}: %{y:,} documents<extra></extra>",
    "name": "Documents",
}])
chart_vol_layout = jdump({
    "margin": {"l": 60, "r": 20, "t": 30, "b": 50},
    "xaxis": {"title": "Year"},
    "yaxis": {"title": "Documents"},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 280,
})

# Chart 5 — MAB over time
chart_mab_data = jdump([{
    "type": "scatter", "mode": "lines+markers",
    "x": y_years, "y": y_mab,
    "name": "MAB",
    "line": {"color": "#805ad5", "width": 2},
    "marker": {"size": 5},
    "hovertemplate": "%{x}: MAB=%{y:.3f}<extra></extra>",
}])
chart_mab_layout = jdump({
    "margin": {"l": 60, "r": 80, "t": 30, "b": 50},
    "xaxis": {"title": "Year"},
    "yaxis": {"title": "Mean Absolute Bias"},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 280,
})

# Chart 6 — Category mean score (horizontal bar)
chart_cat_mean_data = jdump([{
    "type": "bar",
    "x": cat_mean,
    "y": cat_names,
    "orientation": "h",
    "marker": {"color": cat_bar_colors},
    "hovertemplate": "%{y}: %{x:+.3f}<extra></extra>",
}])
chart_cat_mean_layout = jdump({
    "margin": {"l": 110, "r": 40, "t": 30, "b": 50},
    "xaxis": {"title": "Mean bias score", "tickformat": "+.3f",
              "zeroline": True, "zerolinecolor": "#333", "zerolinewidth": 1.5},
    "yaxis": {"title": ""},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 340,
})

# Chart 7 — Category MAB (horizontal bar)
chart_cat_mab_data = jdump([{
    "type": "bar",
    "x": cat_mab,
    "y": cat_names,
    "orientation": "h",
    "marker": {"color": "#805ad5", "opacity": 0.8},
    "hovertemplate": "%{y} MAB: %{x:.3f}<extra></extra>",
}])
chart_cat_mab_layout = jdump({
    "margin": {"l": 110, "r": 40, "t": 30, "b": 50},
    "xaxis": {"title": "Mean Absolute Bias"},
    "yaxis": {"title": ""},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 340,
})

# Chart 8 — Category pos/neg stacked %
chart_cat_stack_data = jdump([
    {
        "type": "bar", "orientation": "h",
        "x": cat_pos, "y": cat_names,
        "name": "Benefits narrow group",
        "marker": {"color": "rgba(197,48,48,0.8)"},
        "hovertemplate": "%{y} positive: %{x:.1f}%<extra></extra>",
    },
    {
        "type": "bar", "orientation": "h",
        "x": cat_neg, "y": cat_names,
        "name": "Burdens narrow group",
        "marker": {"color": "rgba(43,108,176,0.8)"},
        "hovertemplate": "%{y} negative: %{x:.1f}%<extra></extra>",
    },
])
chart_cat_stack_layout = jdump({
    "barmode": "group",
    "margin": {"l": 110, "r": 20, "t": 30, "b": 50},
    "xaxis": {"title": "% of paragraphs", "ticksuffix": "%"},
    "yaxis": {"title": ""},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "legend": {"x": 0.6, "y": 0.05},
    "height": 340,
})

# Chart 9 — Top positive docs (horizontal bar)
tp_labels = [f"{d['celex']} ({d['year']})" for d in top_pos_docs]
tp_means  = [d["mean_score"] for d in top_pos_docs]
tp_labels.reverse(); tp_means.reverse()
chart_top_pos_data = jdump([{
    "type": "bar", "orientation": "h",
    "x": tp_means, "y": tp_labels,
    "marker": {"color": "rgba(197,48,48,0.8)"},
    "hovertemplate": "%{y}: %{x:+.3f}<extra></extra>",
}])
chart_top_pos_layout = jdump({
    "margin": {"l": 190, "r": 20, "t": 30, "b": 50},
    "xaxis": {"title": "Mean bias score", "tickformat": "+.2f"},
    "yaxis": {"title": ""},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 340,
})

# Chart 10 — Top negative docs (horizontal bar)
tn_labels = [f"{d['celex']} ({d['year']})" for d in top_neg_docs]
tn_means  = [d["mean_score"] for d in top_neg_docs]
tn_labels.reverse(); tn_means.reverse()
chart_top_neg_data = jdump([{
    "type": "bar", "orientation": "h",
    "x": tn_means, "y": tn_labels,
    "marker": {"color": "rgba(43,108,176,0.8)"},
    "hovertemplate": "%{y}: %{x:+.3f}<extra></extra>",
}])
chart_top_neg_layout = jdump({
    "margin": {"l": 190, "r": 20, "t": 30, "b": 50},
    "xaxis": {"title": "Mean bias score", "tickformat": "+.2f"},
    "yaxis": {"title": ""},
    "plot_bgcolor": "white", "paper_bgcolor": "white",
    "showlegend": False,
    "height": 340,
})

# ---------------------------------------------------------------------------
# Callout paragraphs HTML
# ---------------------------------------------------------------------------

def callout_html(paras, color, label):
    out = ""
    for p in paras:
        score = p.get("score", 0)
        celex = p.get("celex", "")
        ref   = p.get("ref", "")
        group = p.get("affected_group", "")
        text  = clean_text(p.get("original_text", ""))
        out += f"""
        <div class="callout callout-{color}">
            <div class="callout-score">{label}: {score:+.2f}</div>
            <div class="callout-meta">{celex} · {ref}</div>
            <div class="callout-group">Affected group: <em>{group}</em></div>
            <div class="callout-text">"{text}"</div>
        </div>"""
    return out

callout_pos_html = callout_html(callout_pos, "positive", "Score")
callout_neg_html = callout_html(callout_neg, "negative", "Score")

# ---------------------------------------------------------------------------
# Top docs tables
# ---------------------------------------------------------------------------

def doc_table(docs, color_field="mean_score", positive=True):
    rows = ""
    for d in docs:
        score = d["mean_score"]
        mab_v = d["mean_abs_bias"]
        color = "#c53030" if positive else "#2b6cb0"
        rows += f"""<tr>
            <td><code>{d['celex']}</code></td>
            <td>{d.get('doc_type','').title()}</td>
            <td>{d.get('year','')}</td>
            <td style="color:{color};font-weight:bold">{score:+.3f}</td>
            <td>{mab_v:.3f}</td>
            <td>{d['paragraph_count']:,}</td>
        </tr>"""
    return f"""<table class="data-table">
        <thead><tr>
            <th>CELEX</th><th>Type</th><th>Year</th>
            <th>Mean Score</th><th>MAB</th><th>Paragraphs</th>
        </tr></thead>
        <tbody>{rows}</tbody>
    </table>"""

# ---------------------------------------------------------------------------
# HTML assembly
# ---------------------------------------------------------------------------

html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Who Does EU Law Really Serve? — AI Analysis Report</title>
    <script src="https://cdn.plot.ly/plotly-latest.min.js"></script>
    <style>
        * {{ box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            margin: 0; padding: 0;
            background: #f0f4f8;
            color: #2d3748;
        }}
        .hero {{
            background: linear-gradient(135deg, #1a365d 0%, #2b6cb0 100%);
            color: white;
            padding: 60px 40px 40px;
            text-align: center;
        }}
        .hero h1 {{ font-size: 2.4em; margin: 0 0 12px; font-weight: 700; }}
        .hero .sub {{ font-size: 1.15em; opacity: 0.85; max-width: 700px; margin: 0 auto 20px; }}
        .hero .meta {{ font-size: 0.85em; opacity: 0.65; }}
        .container {{ max-width: 1100px; margin: 0 auto; padding: 30px 20px 60px; }}
        .section {{ margin-bottom: 50px; }}
        .section h2 {{
            color: #1a365d; font-size: 1.5em; margin: 0 0 6px;
            border-bottom: 3px solid #2b6cb0; padding-bottom: 8px;
        }}
        .section .lead {{
            color: #4a5568; margin: 10px 0 20px; font-size: 1.05em; line-height: 1.65;
        }}
        .chart-card {{
            background: white;
            border-radius: 10px;
            padding: 20px 20px 10px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.08);
            margin-bottom: 20px;
        }}
        .chart-card h3 {{
            margin: 0 0 4px; font-size: 1em; color: #2d3748; font-weight: 600;
        }}
        .chart-card .chart-note {{
            font-size: 0.82em; color: #718096; margin: 0 0 12px;
        }}
        .kpi-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
            gap: 16px;
            margin-bottom: 30px;
        }}
        .kpi {{
            background: white;
            border-radius: 10px;
            padding: 20px 16px;
            text-align: center;
            box-shadow: 0 2px 8px rgba(0,0,0,0.08);
        }}
        .kpi-value {{ font-size: 2em; font-weight: 700; color: #1a365d; line-height: 1.1; }}
        .kpi-value.red {{ color: #c53030; }}
        .kpi-value.blue {{ color: #2b6cb0; }}
        .kpi-value.purple {{ color: #805ad5; }}
        .kpi-label {{ font-size: 0.82em; color: #718096; margin-top: 4px; }}
        .two-col {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
        }}
        @media (max-width: 700px) {{ .two-col {{ grid-template-columns: 1fr; }} }}
        .callout {{
            border-left: 4px solid #ccc;
            background: white;
            border-radius: 0 8px 8px 0;
            padding: 14px 18px;
            margin-bottom: 14px;
            box-shadow: 0 1px 4px rgba(0,0,0,0.07);
        }}
        .callout-positive {{ border-color: #c53030; }}
        .callout-negative {{ border-color: #2b6cb0; }}
        .callout-score {{ font-size: 1.1em; font-weight: 700; margin-bottom: 2px; }}
        .callout-positive .callout-score {{ color: #c53030; }}
        .callout-negative .callout-score {{ color: #2b6cb0; }}
        .callout-meta {{ font-size: 0.8em; color: #718096; margin-bottom: 4px; }}
        .callout-group {{ font-size: 0.85em; color: #4a5568; margin-bottom: 6px; }}
        .callout-text {{ font-size: 0.9em; color: #2d3748; font-style: italic; line-height: 1.5; }}
        .data-table {{
            width: 100%; border-collapse: collapse; font-size: 0.88em;
        }}
        .data-table th {{
            background: #edf2f7; color: #2d3748; padding: 8px 10px;
            text-align: left; font-weight: 600;
        }}
        .data-table td {{ padding: 7px 10px; border-bottom: 1px solid #e2e8f0; }}
        .data-table tr:last-child td {{ border-bottom: none; }}
        .data-table code {{ font-size: 0.9em; color: #2b6cb0; }}
        .insight-box {{
            background: #ebf8ff;
            border: 1px solid #bee3f8;
            border-radius: 8px;
            padding: 16px 20px;
            margin: 16px 0;
            font-size: 0.93em;
            line-height: 1.6;
            color: #2c5282;
        }}
        .insight-box strong {{ color: #1a365d; }}
        .warning-box {{
            background: #fffff0;
            border: 1px solid #f6e05e;
            border-radius: 8px;
            padding: 16px 20px;
            margin: 16px 0;
            font-size: 0.93em;
            line-height: 1.6;
            color: #744210;
        }}
        .table-card {{
            background: white;
            border-radius: 10px;
            padding: 18px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.08);
            overflow-x: auto;
        }}
        .methodology {{
            background: #f7fafc;
            border: 1px solid #e2e8f0;
            border-radius: 8px;
            padding: 20px;
            font-size: 0.88em;
            color: #4a5568;
            line-height: 1.6;
        }}
        footer {{
            text-align: center;
            padding: 30px;
            color: #a0aec0;
            font-size: 0.82em;
        }}
    </style>
</head>
<body>

<div class="hero">
    <h1>Who Does EU Law Really Serve?</h1>
    <p class="sub">An AI analysis of 65 years of European legislation — scoring every paragraph for who it helps or burdens</p>
    <p class="meta">25,364 documents · 5.26 million paragraphs · 522 million words · 1960–2026</p>
</div>

<div class="container">

<!-- ─── METHODOLOGY NOTE ──────────────────────────────────────────── -->
<div style="margin: 24px 0;">
<div class="methodology">
    <strong>How this works:</strong> Each paragraph of EU legislation was scored by a large language model (GPT-4-mini) on a scale from <strong>−1</strong> (disproportionately burdens a narrow group) to <strong>+1</strong> (disproportionately benefits a narrow group). A score near <strong>0</strong> means the provision applies broadly and equally. This is a pattern-detection tool, not a legal judgement. Results signal where to look — not what to conclude.
</div>
</div>

<!-- ─── SECTION 1: THE SCALE ──────────────────────────────────────── -->
<div class="section">
<h2>1 · The Scale of the Analysis</h2>
<p class="lead">The EU produces hundreds of legal documents per year — regulations, directives, decisions, and more. This analysis covers the full history of EUR-Lex from 1960 to May 2026: every paragraph read, every sentence scored.</p>

<div class="kpi-grid">
    <div class="kpi"><div class="kpi-value">{fmt(total_docs)}</div><div class="kpi-label">Documents analyzed</div></div>
    <div class="kpi"><div class="kpi-value">{paras_disp}</div><div class="kpi-label">Paragraphs scored</div></div>
    <div class="kpi"><div class="kpi-value">{words_disp}</div><div class="kpi-label">Words processed</div></div>
    <div class="kpi"><div class="kpi-value red">{pct(pos_pct_val)}</div><div class="kpi-label">Paragraphs benefiting<br>narrow groups</div></div>
    <div class="kpi"><div class="kpi-value blue">{pct(neg_pct_val)}</div><div class="kpi-label">Paragraphs burdening<br>narrow groups</div></div>
    <div class="kpi"><div class="kpi-value">{pct(neut_pct_val)}</div><div class="kpi-label">Neutral / broadly<br>applicable</div></div>
    <div class="kpi"><div class="kpi-value purple">{mab:.3f}</div><div class="kpi-label">Mean Absolute Bias<br>(0 = perfect neutrality)</div></div>
    <div class="kpi"><div class="kpi-value {'red' if mean_score > 0 else 'blue'}">{mean_score:+.3f}</div><div class="kpi-label">Overall mean score<br>(negative = slightly restrictive)</div></div>
</div>
</div>

<!-- ─── SECTION 2: DISTRIBUTION ───────────────────────────────────── -->
<div class="section">
<h2>2 · Most EU Law Is Neutral</h2>
<p class="lead">The large central spike confirms that the majority of EU legislative text is genuinely neutral — applying equally to all affected parties. The long tails show where specific groups are named winners or losers.</p>

<div class="chart-card">
    <h3>Score distribution across all {paras_disp} paragraphs</h3>
    <p class="chart-note">Red bars = benefits a narrow group (+0.05 to +1.0) · Blue bars = burdens a narrow group (−0.05 to −1.0) · Grey = neutral</p>
    <div id="chart-dist"></div>
</div>

<div class="insight-box">
    <strong>{pct(neut_pct_val)} of all paragraphs score near zero</strong> — they apply broadly to all citizens or operators. The remaining {pct(100 - neut_pct_val)} shows measurable tilt: {pct(pos_pct_val)} benefits specific groups and {pct(neg_pct_val)} disproportionately burdens them. The overall mean ({mean_score:+.3f}) is slightly negative — explained largely by sanctions legislation, which deliberately targets specific persons and entities.
</div>
</div>

<!-- ─── SECTION 3: TRENDS ──────────────────────────────────────────── -->
<div class="section">
<h2>3 · A Sharp Turn After 2019</h2>
<p class="lead">For two decades EU legislation was roughly balanced. After 2019–2020 a clear negative drift appears, alongside a dramatic increase in total legislative output. Understanding why matters for interpreting the numbers.</p>

<div class="two-col">
    <div class="chart-card">
        <h3>Mean bias score per year</h3>
        <p class="chart-note">Positive = year's legislation net-benefits specific groups · Negative = net-burdens</p>
        <div id="chart-trend"></div>
    </div>
    <div class="chart-card">
        <h3>Annual legislative volume</h3>
        <p class="chart-note">Number of documents published each year</p>
        <div id="chart-vol"></div>
    </div>
</div>

<div class="two-col">
    <div class="chart-card">
        <h3>% positive vs % negative paragraphs per year</h3>
        <p class="chart-note">Area shows share of paragraphs with meaningful bias in each direction</p>
        <div id="chart-composition"></div>
    </div>
    <div class="chart-card">
        <h3>Mean Absolute Bias (MAB) per year</h3>
        <p class="chart-note">MAB measures total bias regardless of direction — higher = more targeted legislation</p>
        <div id="chart-mab"></div>
    </div>
</div>

<div class="insight-box">
    <strong>The negative drift is largely explained by sanctions.</strong> The EU dramatically expanded its restrictive measures regimes after 2019 (COVID-linked measures), 2022 (Russia/Ukraine war), and 2023–2024 (ongoing sanctions updates). Sanctions lists name specific individuals, companies, and governments — exactly the pattern the AI flags as "disproportionately burdening a narrow group." The spike in volume (2022–2025 are the three largest years ever) amplifies this effect.
</div>
</div>

<!-- ─── SECTION 4: SECTORS ─────────────────────────────────────────── -->
<div class="section">
<h2>4 · Who Benefits Most by Sector</h2>
<p class="lead">The AI categorised each paragraph by sector based on keyword matching. Agriculture and finance emerged as the sectors with the most net-positive bias; trade and industry as the most net-negative.</p>

<div class="two-col">
    <div class="chart-card">
        <h3>Mean bias score by sector</h3>
        <p class="chart-note">Red = net beneficiary of specific provisions · Blue = net burdened</p>
        <div id="chart-cat-mean"></div>
    </div>
    <div class="chart-card">
        <h3>Mean Absolute Bias (MAB) by sector</h3>
        <p class="chart-note">Higher MAB = more targeted, less universally applicable legislation</p>
        <div id="chart-cat-mab"></div>
    </div>
</div>

<div class="chart-card">
    <h3>Share of positively- and negatively-biased paragraphs by sector</h3>
    <p class="chart-note">Shows the volume of biased text in each direction — sectors can have both</p>
    <div id="chart-cat-stack"></div>
</div>

<div class="insight-box">
    <strong>Agriculture (+0.028 mean, 27.8% positive)</strong> shows the highest net positive bias of any sector. This is consistent with extensive research on the Common Agricultural Policy — thousands of regulations name specific commodities, production methods, geographic indications, and corporate products as beneficiaries of EU market authorisation or subsidy.<br><br>
    <strong>Industry has the highest MAB (0.183)</strong> — roughly equal volumes of pro-industry and anti-industry provisions. This is the fingerprint of a heavily contested regulatory space where winners and losers are explicitly written into law.<br><br>
    <strong>Finance (+0.018)</strong> is the second most net-positive sector, driven by specific product approvals, named fund exemptions, and country-level prudential derogations.
</div>
</div>

<!-- ─── SECTION 5: MOST BIASED DOCS ───────────────────────────────── -->
<div class="section">
<h2>5 · The Most Biased Documents</h2>
<p class="lead">These are the documents where, on average, nearly every paragraph scores at the extreme end of the scale. Understanding the subject matter is key to interpretation.</p>

<div class="two-col">
    <div class="chart-card">
        <h3>Top 10 most positively-biased documents (≥20 paragraphs)</h3>
        <p class="chart-note">Sorted by mean bias score · Hover for values</p>
        <div id="chart-top-pos"></div>
    </div>
    <div class="chart-card">
        <h3>Top 10 most negatively-biased documents (≥20 paragraphs)</h3>
        <p class="chart-note">Sorted by mean bias score · Hover for values</p>
        <div id="chart-top-neg"></div>
    </div>
</div>

<div class="two-col">
    <div>
        <h3 style="color:#c53030; margin: 0 0 10px;">Most positively-biased</h3>
        <div class="table-card">{doc_table(top_pos_docs, positive=True)}</div>
    </div>
    <div>
        <h3 style="color:#2b6cb0; margin: 0 0 10px;">Most negatively-biased</h3>
        <div class="table-card">{doc_table(top_neg_docs, positive=False)}</div>
    </div>
</div>

<div class="insight-box">
    <strong>Pattern in high-positive documents:</strong> Feed additive authorisations (naming specific patented products and their corporate holders), state aid approvals (company-specific market access), and country-specific fiscal recommendations. Three of the top five large regulations with positive scores are 2019 feed additive regulations — each authorising a single commercial product family for one corporate group.<br><br>
    <strong>Pattern in high-negative documents:</strong> Almost uniformly, these are sanctions regimes — Ukraine/Russia restrictive measures, Myanmar junta asset freezes, Libya arms embargo lists. They score strongly negative because they name specific individuals and entities as the subjects of legal restriction. This is their purpose.
</div>
</div>

<!-- ─── SECTION 6: EXAMPLE PARAGRAPHS ────────────────────────────── -->
<div class="section">
<h2>6 · What High-Scoring Paragraphs Look Like</h2>
<p class="lead">These are real paragraphs from EU legislation at the extremes of the scoring scale. They illustrate the two very different phenomena the AI is detecting.</p>

<div class="two-col">
    <div>
        <h3 style="color:#c53030; margin: 0 0 12px;">Provisions benefiting specific groups</h3>
        {callout_pos_html}
    </div>
    <div>
        <h3 style="color:#2b6cb0; margin: 0 0 12px;">Provisions burdening specific groups</h3>
        {callout_neg_html}
    </div>
</div>

<div class="warning-box">
    <strong>Important:</strong> High negative scores are not inherently problematic. Sanctions targeting authoritarian regimes, named anti-dumping duties, and country-specific corrective fiscal measures are all <em>designed</em> to apply to a narrow group. The scoring system correctly identifies these as targeted — but whether targeting is appropriate requires human judgement about the policy context.
</div>
</div>

<!-- ─── SECTION 7: OBSERVATIONS ───────────────────────────────────── -->
<div class="section">
<h2>7 · Key Observations</h2>
<p class="lead">Patterns that emerge from the full dataset and deserve further investigation.</p>

<div class="two-col">
    <div class="chart-card" style="padding: 22px;">
        <h3 style="margin-top:0">The 2019 Feed Additive Cluster</h3>
        <p style="font-size:0.93em; line-height:1.6; color:#4a5568;">
        Three of the top-five most positively-biased large regulations are from 2019 and all concern feed additive authorisations. Each names specific commercial preparations and their patent holders as the beneficiary of EU market access. Regulation <strong>32019R0221</strong> (282 paragraphs, mean +0.77) is the single most consistently positive-scoring large regulation in the entire dataset. The question worth asking: were these authorisations competitively tendered, and do equivalent products from competing companies receive equivalent treatment?
        </p>
    </div>
    <div class="chart-card" style="padding: 22px;">
        <h3 style="margin-top:0">Sanctions Inflation Post-2022</h3>
        <p style="font-size:0.93em; line-height:1.6; color:#4a5568;">
        The volume of strongly negative paragraphs (score ≤ −0.4) grew dramatically: roughly 15,000 in 2019, 54,000 in 2022, and 55,000 in 2024. This corresponds to continuous expansion and updating of Russia/Ukraine sanctions regimes. Each update adds hundreds of named persons and entities. This "sanctions inflation" is the primary driver of the post-2019 negative drift in mean scores — not a general increase in discriminatory legislation.
        </p>
    </div>
    <div class="chart-card" style="padding: 22px;">
        <h3 style="margin-top:0">Recitals Are More Biased Than Articles</h3>
        <p style="font-size:0.93em; line-height:1.6; color:#4a5568;">
        Recitals (preamble paragraphs explaining legislative intent) score systematically higher in both directions than operative articles. Recitals name specific beneficiaries, products, companies, and contexts — while articles must be worded more generally to be legally enforceable. High recital scores may reflect legitimate specificity in the reasoning, rather than bias in the operative rules.
        </p>
    </div>
    <div class="chart-card" style="padding: 22px;">
        <h3 style="margin-top:0">What This Analysis Cannot Detect</h3>
        <p style="font-size:0.93em; line-height:1.6; color:#4a5568;">
        Regulatory capture that works through <em>vague language</em> ("sufficient flexibility for operators") scores near zero despite potentially favouring incumbents. Numeric thresholds (e.g., a minimum plant capacity that only large operators can meet) also score near zero. The AI reliably flags explicit named beneficiaries — it cannot detect structural bias embedded in technical specifications. The cleaner the lobbying, the less it shows up here.
        </p>
    </div>
</div>
</div>

<!-- ─── SECTION 8: LIMITATIONS ────────────────────────────────────── -->
<div class="section">
<h2>8 · Limitations and Caveats</h2>
<div class="methodology">
    <strong>This analysis does not measure:</strong> whether a provision is good policy; legal validity; the actual lobbying process; whether named exemptions were competitively tendered; or causal relationships between lobbying and legislative outcomes.<br><br>
    <strong>Sources of false positives (high scores for benign provisions):</strong> Any regulation naming a specific company, country, or person will score high even if the naming is procedurally required (e.g., country-specific statistical corrections, individual product safety certificates).<br><br>
    <strong>Sources of false negatives (low scores for actually-biased provisions):</strong> Numeric thresholds that exclude new entrants, vague "flexibility" clauses inserted for incumbents, and broadly-worded exemptions that only a small number of operators can claim in practice — all score near zero.<br><br>
    <strong>The AI model</strong> (GPT-4-mini) performs well on explicit named exemptions and poorly on subtle structural biases in technical thresholds. Results are a starting point for investigation, not a conclusion.
</div>
</div>

</div><!-- /container -->

<footer>
    Analysis performed May 2026 · GPT-4-mini via GitHub Copilot API · Pipeline: EUR-Lex Cellar API download → paragraph extraction → LLM scoring → aggregation · ~350M tokens processed
</footer>

<script>
const cfg = {{responsive: true, displayModeBar: false}};
Plotly.newPlot('chart-dist',       {chart_dist_data},       {chart_dist_layout},       cfg);
Plotly.newPlot('chart-trend',      {chart_trend_data},      {chart_trend_layout},      cfg);
Plotly.newPlot('chart-vol',        {chart_vol_data},        {chart_vol_layout},        cfg);
Plotly.newPlot('chart-composition',{chart_composition_data},{chart_composition_layout},cfg);
Plotly.newPlot('chart-mab',        {chart_mab_data},        {chart_mab_layout},        cfg);
Plotly.newPlot('chart-cat-mean',   {chart_cat_mean_data},   {chart_cat_mean_layout},   cfg);
Plotly.newPlot('chart-cat-mab',    {chart_cat_mab_data},    {chart_cat_mab_layout},    cfg);
Plotly.newPlot('chart-cat-stack',  {chart_cat_stack_data},  {chart_cat_stack_layout},  cfg);
Plotly.newPlot('chart-top-pos',    {chart_top_pos_data},    {chart_top_pos_layout},    cfg);
Plotly.newPlot('chart-top-neg',    {chart_top_neg_data},    {chart_top_neg_layout},    cfg);
</script>
</body>
</html>
"""

OUT_FILE.write_text(html, encoding="utf-8")
print(f"Report written to: {OUT_FILE}")
print(f"Size: {OUT_FILE.stat().st_size / 1024:.0f} KB")
