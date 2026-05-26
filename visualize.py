#!/usr/bin/env python3
"""
Visualization Tools for EU Law Fairness Analysis (visualize.py)
================================================================

Generates visualizations from aggregated fairness scores:
- Score distribution heatmap
- Time series trends
- Category comparisons
- Interactive HTML viewer with highlighted text

Output: data/visualizations/
  - heatmap.html: interactive score heatmap
  - trends.html: time series visualization
  - categories.html: category comparison charts
  - document_viewer.html: browse documents with highlighted unfair sections

Usage:
    python visualize.py [options]
    
    # Generate all visualizations
    python visualize.py
    
    # Generate only heatmap
    python visualize.py --only heatmap
    
    # Open in browser after generation
    python visualize.py --open

Environment:
    EU_LAW_DATA_DIR    Data directory (default: ./data)
"""

import argparse
import json
import logging
import os
import re
import sys
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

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
log = logging.getLogger("visualize")

# ---------------------------------------------------------------------------
# HTML Templates
# ---------------------------------------------------------------------------

BASE_HTML = """\
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <script src="https://cdn.plot.ly/plotly-latest.min.js"></script>
    <style>
        * {{ box-sizing: border-box; }}
        body {{ 
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            margin: 0; padding: 20px;
            background: #f5f5f5;
        }}
        .container {{ max-width: 1400px; margin: 0 auto; }}
        h1 {{ color: #1a365d; margin-bottom: 5px; }}
        .subtitle {{ color: #666; margin-bottom: 20px; }}
        .chart {{ 
            background: white; 
            border-radius: 8px; 
            padding: 20px; 
            margin-bottom: 20px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        .stats-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 15px;
            margin-bottom: 15px;
        }}
        .stats-row-3 {{
            grid-template-columns: repeat(3, 1fr);
        }}
        .stats-row-4 {{
            grid-template-columns: repeat(4, 1fr);
        }}
        .stat-card {{
            background: white;
            border-radius: 8px;
            padding: 15px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            text-align: center;
        }}
        .stat-value {{ font-size: 24px; font-weight: bold; color: #1a365d; }}
        .stat-label {{ color: #666; font-size: 14px; }}
        .positive {{ color: #c53030; }}
        .negative {{ color: #2b6cb0; }}
        .neutral {{ color: #718096; }}
        nav {{
            background: white;
            padding: 15px 20px;
            margin: -20px -20px 20px -20px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        nav a {{
            color: #1a365d;
            text-decoration: none;
            margin-right: 20px;
            font-weight: 500;
        }}
        nav a:hover {{ text-decoration: underline; }}
        {extra_styles}
    </style>
</head>
<body>
    <nav>
        <a href="heatmap.html">Summary</a>
        <a href="document_heatmap.html">2D Heatmap</a>
        <a href="trends.html">Trends</a>
        <a href="categories.html">Categories</a>
        <a href="document_viewer.html">Biased Paragraphs</a>
        <a href="full_viewer.html">Full Documents</a>
    </nav>
    <div class="container">
        <h1>{title}</h1>
        <p class="subtitle">{subtitle}</p>
        {content}
    </div>
    {extra_scripts}
</body>
</html>
"""

# ---------------------------------------------------------------------------
# Visualization Generators
# ---------------------------------------------------------------------------

def generate_heatmap(reports_dir: Path, vis_dir: Path) -> Path:
    """Generate score distribution heatmap."""
    
    log.info("Generating heatmap...")
    
    # Load data
    by_doc_file = reports_dir / "by_document.json"
    if not by_doc_file.exists():
        log.warning("by_document.json not found")
        return None
    
    by_doc = json.loads(by_doc_file.read_text())
    
    summary_file = reports_dir / "summary.json"
    summary = json.loads(summary_file.read_text()) if summary_file.exists() else {}
    
    # Prepare heatmap data: documents (x) vs score bins (y)
    # Group documents by type and year
    
    score_data = []
    for doc in by_doc[:100]:  # Limit to top 100 for visibility
        score_data.append({
            "celex": doc["celex"],
            "type": doc.get("doc_type", "unknown"),
            "year": doc.get("year", 0),
            "mean": doc.get("mean_score", 0),
            "mab": doc.get("mean_abs_bias", 0),
            "max": doc.get("max_score", 0),
            "min": doc.get("min_score", 0),
            "bias_ratio": doc.get("bias_ratio", 0),
        })
    
    # Sort chronologically by CELEX (contains date info)
    score_data.sort(key=lambda x: x["celex"])
    
    # Calculate total words for display
    total_words = summary.get('total_words', 0)
    words_display = f"{total_words / 1000000:.1f}M" if total_words >= 1000000 else f"{total_words / 1000:.0f}K" if total_words >= 1000 else str(total_words)
    
    # Build stats cards - 3 rows
    stats_html = f"""
    <!-- Row 1: Volume & Progress -->
    <div class="stats-grid stats-row-3">
        <div class="stat-card">
            <div class="stat-value">{summary.get('total_documents', 0):,}</div>
            <div class="stat-label">Documents</div>
        </div>
        <div class="stat-card">
            <div class="stat-value">{words_display}</div>
            <div class="stat-label">Words</div>
        </div>
        <div class="stat-card">
            <div class="stat-value">{summary.get('progress', {}).get('progress_pct', 0):.1f}%</div>
            <div class="stat-label">Analysis Progress</div>
        </div>
    </div>
    <!-- Row 2: Paragraph Stats -->
    <div class="stats-grid stats-row-4">
        <div class="stat-card">
            <div class="stat-value">{summary.get('total_paragraphs', 0):,}</div>
            <div class="stat-label">Paragraphs</div>
        </div>
        <div class="stat-card">
            <div class="stat-value positive">{summary.get('positive_count', 0):,}</div>
            <div class="stat-label">Positive (Lobbying)</div>
        </div>
        <div class="stat-card">
            <div class="stat-value negative">{summary.get('negative_count', 0):,}</div>
            <div class="stat-label">Negative (Discriminatory)</div>
        </div>
        <div class="stat-card">
            <div class="stat-value neutral">{summary.get('neutral_count', 0):,}</div>
            <div class="stat-label">Neutral/Fair</div>
        </div>
    </div>
    <!-- Row 3: Bias Score Stats -->
    <div class="stats-grid stats-row-4">
        <div class="stat-card">
            <div class="stat-value">{summary.get('mean_score', 0):.4f}</div>
            <div class="stat-label">Mean Score</div>
        </div>
        <div class="stat-card">
            <div class="stat-value">{summary.get('mean_abs_bias', 0):.4f}</div>
            <div class="stat-label">Mean |Bias| (MAB)</div>
        </div>
        <div class="stat-card">
            <div class="stat-value">{summary.get('median_score', 0):.4f}</div>
            <div class="stat-label">Median Score</div>
        </div>
        <div class="stat-card">
            <div class="stat-value">{summary.get('std_dev', 0):.4f}</div>
            <div class="stat-label">Std Dev</div>
        </div>
    </div>
    """
    
    # Build heatmap (no volume chart here - moved to trends)
    content = stats_html + """
    <div class="chart" id="heatmap-chart"></div>
    <div class="chart" id="distribution-chart"></div>
    """
    
    # Distribution data
    dist_file = reports_dir / "distribution.json"
    dist = json.loads(dist_file.read_text()) if dist_file.exists() else {"bin_edges": [], "bin_counts": []}
    
    scripts = f"""
    <script>
        // Heatmap data
        const scoreData = {json.dumps(score_data)};
        
        // Create heatmap with MAB row - no x-axis labels for dense view
        const heatmapTrace = {{
            x: scoreData.map((d, i) => i),  // Use index instead of CELEX
            y: ['Mean |Bias|', 'Mean', 'Max', 'Min'],
            z: [
                scoreData.map(d => d.mab),
                scoreData.map(d => d.mean),
                scoreData.map(d => d.max),
                scoreData.map(d => d.min)
            ],
            type: 'heatmap',
            colorscale: [
                [0, '#2b6cb0'],
                [0.5, '#f7fafc'],
                [1, '#c53030']
            ],
            zmin: -1,
            zmax: 1,
            hovertemplate: 'Doc %{{x}}: %{{customdata}}<br>%{{y}}: %{{z:.3f}}<extra></extra>',
            customdata: scoreData.map(d => d.celex)
        }};
        
        Plotly.newPlot('heatmap-chart', [heatmapTrace], {{
            title: `Document Score Heatmap (${{scoreData.length}} docs, chronological)`,
            xaxis: {{ 
                title: 'Document Index (chronological)', 
                showticklabels: false  // Hide for dense view
            }},
            yaxis: {{ title: '' }},
            height: 250,
            margin: {{ l: 80, r: 50, t: 40, b: 40 }}
        }});
        
        // Distribution histogram
        const distData = {json.dumps(dist)};
        
        const distTrace = {{
            x: distData.bin_edges.slice(0, -1).map((e, i) => (e + distData.bin_edges[i+1]) / 2),
            y: distData.bin_counts,
            type: 'bar',
            marker: {{
                color: distData.bin_edges.slice(0, -1).map((e, i) => {{
                    const mid = (e + distData.bin_edges[i+1]) / 2;
                    if (mid < -0.05) return '#2b6cb0';
                    if (mid > 0.05) return '#c53030';
                    return '#718096';
                }})
            }}
        }};
        
        Plotly.newPlot('distribution-chart', [distTrace], {{
            title: 'Score Distribution',
            xaxis: {{ title: 'Score', range: [-1.1, 1.1] }},
            yaxis: {{ title: 'Count' }},
            height: 350
        }});
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law Fairness Heatmap",
        subtitle="Score distribution across analyzed documents",
        content=content,
        extra_styles="",
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "heatmap.html"
    out_file.write_text(html)
    
    return out_file


def generate_document_heatmap(analyzed_dir: Path, vis_dir: Path, max_docs: int = 200) -> Path:
    """Generate 2D heatmap: documents (y-axis) vs paragraph position (x-axis), color = score."""
    
    log.info("Generating 2D document heatmap...")
    
    # Collect data from analyzed documents
    doc_data = []
    
    for doc_type_dir in analyzed_dir.iterdir():
        if not doc_type_dir.is_dir():
            continue
        for doc_dir in doc_type_dir.iterdir():
            scores_file = doc_dir / "scores.json"
            if not scores_file.exists():
                continue
            
            try:
                scores = json.loads(scores_file.read_text())
                if not scores:
                    continue
                
                # Extract paragraph scores in order
                para_scores = []
                for s in scores:
                    # Parse ref to get paragraph number
                    ref = s.get("ref", "")
                    # Handle refs like "31979R2081:art-1" or "para-5"
                    if ":" in ref:
                        ref = ref.split(":", 1)[1]
                    
                    # Try to extract numeric position
                    match = re.search(r'(\d+)', ref)
                    pos = int(match.group(1)) if match else len(para_scores)
                    
                    para_scores.append({
                        "pos": pos,
                        "score": s.get("score", 0),
                        "ref": ref,
                    })
                
                # Sort by position
                para_scores.sort(key=lambda x: x["pos"])
                
                # Calculate document metrics
                all_scores = [p["score"] for p in para_scores]
                max_bias = max(max(all_scores), abs(min(all_scores))) if all_scores else 0
                mean_abs_bias = sum(abs(s) for s in all_scores) / len(all_scores) if all_scores else 0
                
                doc_data.append({
                    "celex": doc_dir.name,
                    "type": doc_type_dir.name,
                    "para_scores": [p["score"] for p in para_scores],
                    "max_bias": max_bias,
                    "mean_abs_bias": mean_abs_bias,
                    "para_count": len(para_scores),
                })
                
            except Exception as e:
                log.debug(f"Error loading {doc_dir.name}: {e}")
                continue
    
    if not doc_data:
        log.warning("No analyzed documents found")
        return None
    
    # Sort by max bias (most biased first)
    doc_data.sort(key=lambda x: x["max_bias"], reverse=True)
    doc_data = doc_data[:max_docs]  # Limit for visibility
    
    log.info(f"  Building heatmap for {len(doc_data)} documents")
    
    # Find max paragraph count for x-axis
    max_paras = max(d["para_count"] for d in doc_data)
    max_paras = min(max_paras, 100)  # Cap at 100 for readability
    
    # Build 2D matrix: rows = documents, cols = paragraph positions
    # Pad shorter documents with None (will show as grey)
    z_matrix = []
    y_labels = []
    
    for doc in doc_data:
        scores = doc["para_scores"][:max_paras]
        # Pad with None for missing paragraphs
        padded = scores + [None] * (max_paras - len(scores))
        z_matrix.append(padded)
        y_labels.append(f"{doc['celex'][:12]} ({doc['type'][:3]}) MAB:{doc['mean_abs_bias']:.2f}")
    
    content = f"""
    <div class="info-bar" style="margin-bottom: 15px; padding: 15px; background: white; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1);">
        <span style="color: #1a365d; font-weight: bold;">{len(doc_data)} documents</span>
        <span style="color: #718096; margin-left: 15px;">Sorted chronologically by CELEX | Hover for details</span>
    </div>
    <div class="chart" id="doc-heatmap"></div>
    <div class="chart">
        <h3>Reading the Heatmap</h3>
        <p><strong>Y-axis:</strong> Documents sorted chronologically (earliest at bottom)</p>
        <p><strong>X-axis:</strong> Paragraph position within document</p>
        <p><strong>Color:</strong> 
            <span style="color: #c53030;">Red = positive bias (benefits specific group)</span> | 
            <span style="color: #718096;">Grey = neutral</span> | 
            <span style="color: #2b6cb0;">Blue = negative bias (penalizes specific group)</span>
        </p>
        <p>Hover over cells to see document CELEX, paragraph number, and exact score.</p>
    </div>
    """
    
    scripts = f"""
    <script>
        // Full document data for sorting
        const docData = {json.dumps([{
            "celex": d["celex"],
            "type": d["type"],
            "max_bias": d["max_bias"],
            "mean_abs_bias": d["mean_abs_bias"],
            "para_scores": d["para_scores"],
            "para_count": d["para_count"],
        } for d in doc_data])};
        
        const maxParas = {max_paras};
        
        function buildHeatmap(sortedData) {{
            // Build matrix - no labels needed for dense view
            const zMatrix = [];
            const celexList = [];
            
            for (const doc of sortedData) {{
                const scores = doc.para_scores.slice(0, maxParas);
                const padded = [...scores, ...Array(maxParas - scores.length).fill(null)];
                zMatrix.push(padded);
                celexList.push(doc.celex);
            }}
            
            // X-axis labels (paragraph positions)
            const xLabels = Array.from({{length: maxParas}}, (_, i) => i + 1);
            
            // Hover text - shows full info on hover
            const hoverText = zMatrix.map((row, docIdx) => 
                row.map((score, paraIdx) => {{
                    if (score === null) return '';
                    return `${{celexList[docIdx]}}<br>Para ${{paraIdx + 1}}<br>Score: ${{score.toFixed(3)}}`;
                }})
            );
            
            const heatmapTrace = {{
                x: xLabels,
                y: celexList,
                z: zMatrix,
                type: 'heatmap',
                colorscale: [
                    [0, '#2b6cb0'],
                    [0.45, '#a0aec0'],
                    [0.5, '#e2e8f0'],
                    [0.55, '#feb2b2'],
                    [1, '#c53030']
                ],
                zmin: -1,
                zmax: 1,
                hoverinfo: 'text',
                text: hoverText,
                showscale: true,
                colorbar: {{
                    title: 'Score',
                    tickvals: [-1, 0, 1],
                    ticktext: ['-1', '0', '+1'],
                    len: 0.5
                }}
            }};
            
            // Calculate dynamic height based on document count (min 3px per row)
            const rowHeight = Math.max(3, Math.min(10, 600 / sortedData.length));
            const chartHeight = Math.max(400, sortedData.length * rowHeight + 100);
            
            Plotly.newPlot('doc-heatmap', [heatmapTrace], {{
                title: `2D Bias Heatmap: ${{sortedData.length}} documents (chronological)`,
                xaxis: {{ 
                    title: 'Paragraph Position', 
                    tickmode: 'linear',
                    dtick: 10
                }},
                yaxis: {{ 
                    title: '',
                    showticklabels: false,  // Hide labels for dense view
                    automargin: true
                }},
                height: chartHeight,
                margin: {{ l: 30, r: 80, t: 50, b: 50 }}
            }});
        }}
        
        // Sort chronologically by CELEX and render
        const sortedData = [...docData].sort((a, b) => a.celex.localeCompare(b.celex));
        buildHeatmap(sortedData);
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law 2D Document Heatmap",
        subtitle=f"Paragraph-level bias scores across {len(doc_data)} documents",
        content=content,
        extra_styles="",
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "document_heatmap.html"
    out_file.write_text(html)
    
    return out_file


def generate_trends(reports_dir: Path, vis_dir: Path) -> Path:
    """Generate time series trend visualization."""
    
    log.info("Generating trends visualization...")
    
    by_year_file = reports_dir / "by_year.json"
    if not by_year_file.exists():
        log.warning("by_year.json not found")
        return None
    
    by_year = json.loads(by_year_file.read_text())
    
    content = """
    <div class="chart" id="volume-chart"></div>
    <div class="chart" id="mean-trend-chart"></div>
    <div class="chart" id="mab-trend-chart"></div>
    <div class="chart" id="composition-chart"></div>
    """
    
    scripts = f"""
    <script>
        const yearData = {json.dumps(by_year)};
        
        // Chart 0: Volume timeline - Documents, Paragraphs, Words per year
        const docTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.document_count || 0),
            type: 'bar',
            name: 'Documents',
            marker: {{ color: '#1a365d' }},
            yaxis: 'y'
        }};
        
        const paraTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.paragraph_count),
            type: 'scatter',
            mode: 'lines+markers',
            name: 'Paragraphs',
            line: {{ color: '#38a169', width: 2 }},
            yaxis: 'y2'
        }};
        
        const wordTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => (d.word_count || 0) / 1000),
            type: 'scatter',
            mode: 'lines+markers',
            name: 'Words (K)',
            line: {{ color: '#dd6b20', width: 2, dash: 'dot' }},
            yaxis: 'y2'
        }};
        
        // Consistent margins for all charts (accommodates right axis labels)
        const chartMargin = {{ t: 40, b: 40, l: 60, r: 80 }};
        
        Plotly.newPlot('volume-chart', [docTrace, paraTrace, wordTrace], {{
            title: 'Legislation Volume by Year',
            xaxis: {{ title: 'Year' }},
            yaxis: {{ 
                title: 'Documents',
                titlefont: {{ color: '#1a365d' }},
                tickfont: {{ color: '#1a365d' }},
                side: 'left'
            }},
            yaxis2: {{
                title: 'Paragraphs / Words (K)',
                titlefont: {{ color: '#38a169' }},
                tickfont: {{ color: '#38a169' }},
                overlaying: 'y',
                side: 'right'
            }},
            height: 320,
            margin: chartMargin,
            legend: {{ x: 0.02, y: 0.98, bgcolor: 'rgba(255,255,255,0.8)' }},
            barmode: 'overlay'
        }});
        
        // Chart 1: Mean Score (no legend)
        const meanTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.mean_score),
            type: 'scatter',
            mode: 'lines+markers',
            name: 'Mean Score',
            line: {{ color: '#1a365d', width: 2 }},
            fill: 'tozeroy',
            fillcolor: 'rgba(26, 54, 93, 0.1)',
            showlegend: false
        }};
        
        const zeroLine = {{
            x: [Math.min(...yearData.map(d => d.year)), Math.max(...yearData.map(d => d.year))],
            y: [0, 0],
            type: 'scatter',
            mode: 'lines',
            line: {{ color: '#718096', dash: 'dash', width: 1 }},
            showlegend: false,
            hoverinfo: 'skip'
        }};
        
        Plotly.newPlot('mean-trend-chart', [meanTrace, zeroLine], {{
            title: 'Mean Score by Year (positive/negative can cancel out)',
            xaxis: {{ title: 'Year' }},
            yaxis: {{ title: 'Mean Score', range: [-0.12, 0.12] }},
            height: 280,
            margin: chartMargin,
            showlegend: false
        }});
        
        // Chart 2: MAB (no legend)
        const mabTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.mean_abs_bias || 0),
            type: 'scatter',
            mode: 'lines+markers',
            name: 'Mean |Bias|',
            line: {{ color: '#9f7aea', width: 2 }},
            fill: 'tozeroy',
            fillcolor: 'rgba(159, 122, 234, 0.2)',
            showlegend: false
        }};
        
        Plotly.newPlot('mab-trend-chart', [mabTrace], {{
            title: 'Mean |Bias| (MAB) by Year - total bias without cancellation',
            xaxis: {{ title: 'Year' }},
            yaxis: {{ title: 'Mean |Bias|', range: [0, 0.22] }},
            height: 280,
            margin: chartMargin,
            showlegend: false
        }});
        
        // Chart 3: Composition (keep legend for this one)
        const positiveTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.positive_pct),
            type: 'scatter',
            mode: 'lines',
            fill: 'tonexty',
            name: 'Positive (lobbying)',
            fillcolor: 'rgba(197, 48, 48, 0.5)',
            line: {{ color: '#c53030' }}
        }};
        
        const negativeTrace = {{
            x: yearData.map(d => d.year),
            y: yearData.map(d => d.negative_pct),
            type: 'scatter',
            mode: 'lines',
            fill: 'tozeroy',
            name: 'Negative (discriminatory)',
            fillcolor: 'rgba(43, 108, 176, 0.5)',
            line: {{ color: '#2b6cb0' }}
        }};
        
        Plotly.newPlot('composition-chart', [negativeTrace, positiveTrace], {{
            title: 'Biased Paragraphs by Year (%)',
            xaxis: {{ title: 'Year' }},
            yaxis: {{ title: 'Percentage' }},
            height: 320,
            margin: chartMargin,
            legend: {{ x: 0.02, y: 0.98, bgcolor: 'rgba(255,255,255,0.8)' }}
        }});
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law Fairness Trends",
        subtitle="How fairness scores have changed over time",
        content=content,
        extra_styles="",
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "trends.html"
    out_file.write_text(html)
    
    return out_file


def generate_categories(reports_dir: Path, vis_dir: Path) -> Path:
    """Generate category comparison visualization."""
    
    log.info("Generating categories visualization...")
    
    by_cat_file = reports_dir / "by_category.json"
    if not by_cat_file.exists():
        log.warning("by_category.json not found")
        return None
    
    by_cat = json.loads(by_cat_file.read_text())
    
    content = """
    <div class="chart" id="category-chart"></div>
    <div class="chart" id="mab-category-chart"></div>
    <div class="chart" id="category-counts-chart"></div>
    """
    
    scripts = f"""
    <script>
        const catData = {json.dumps(by_cat)};
        
        const categories = Object.keys(catData).sort((a, b) => 
            Math.abs(catData[b].mean_score) - Math.abs(catData[a].mean_score)
        );
        
        // Mean score by category
        const meanTrace = {{
            x: categories,
            y: categories.map(c => catData[c].mean_score),
            type: 'bar',
            name: 'Mean Score',
            marker: {{
                color: categories.map(c => catData[c].mean_score > 0 ? '#c53030' : '#2b6cb0')
            }}
        }};
        
        Plotly.newPlot('category-chart', [meanTrace], {{
            title: 'Mean Score by Category (positive/negative can cancel)',
            xaxis: {{ title: 'Category' }},
            yaxis: {{ title: 'Mean Score', range: [-0.3, 0.3] }},
            height: 400
        }});
        
        // MAB by category - sorted by MAB
        const mabCategories = Object.keys(catData).sort((a, b) => 
            (catData[b].mean_abs_bias || 0) - (catData[a].mean_abs_bias || 0)
        );
        
        const mabTrace = {{
            x: mabCategories,
            y: mabCategories.map(c => catData[c].mean_abs_bias || 0),
            type: 'bar',
            name: 'Mean |Bias|',
            marker: {{ color: '#9f7aea' }}
        }};
        
        Plotly.newPlot('mab-category-chart', [mabTrace], {{
            title: 'Mean |Bias| (MAB) by Category - Total Bias Without Cancellation',
            xaxis: {{ title: 'Category' }},
            yaxis: {{ title: 'Mean |Bias|', range: [0, 0.25] }},
            height: 400
        }});
        
        // Paragraph counts by category
        const countTrace = {{
            x: categories,
            y: categories.map(c => catData[c].count),
            type: 'bar',
            marker: {{ color: '#1a365d' }}
        }};
        
        Plotly.newPlot('category-counts-chart', [countTrace], {{
            title: 'Paragraph Count by Category',
            xaxis: {{ title: 'Category' }},
            yaxis: {{ title: 'Count' }},
            height: 400
        }});
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law Fairness by Category",
        subtitle="Which sectors show the most bias in legislation?",
        content=content,
        extra_styles="",
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "categories.html"
    out_file.write_text(html)
    
    return out_file


def generate_document_viewer(reports_dir: Path, analyzed_dir: Path, vis_dir: Path) -> Path:
    """Generate interactive document viewer with highlighted text."""
    
    log.info("Generating document viewer...")
    
    # Load top biased paragraphs
    top_pos_file = reports_dir / "top_positive.json"
    top_neg_file = reports_dir / "top_negative.json"
    
    top_positive = json.loads(top_pos_file.read_text()) if top_pos_file.exists() else []
    top_negative = json.loads(top_neg_file.read_text()) if top_neg_file.exists() else []
    
    # Combine and prepare for display
    all_top = []
    for item in top_positive[:25]:
        item["bias_type"] = "positive"
        all_top.append(item)
    for item in top_negative[:25]:
        item["bias_type"] = "negative"
        all_top.append(item)
    
    # Sort by absolute score
    all_top.sort(key=lambda x: abs(x.get("score", 0)), reverse=True)
    
    extra_styles = """
        .paragraph-list { margin-top: 20px; }
        .paragraph-item {
            background: white;
            border-radius: 8px;
            padding: 20px;
            margin-bottom: 15px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            border-left: 4px solid #718096;
        }
        .paragraph-item.positive { border-left-color: #c53030; }
        .paragraph-item.negative { border-left-color: #2b6cb0; }
        .para-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 10px;
        }
        .para-ref { font-weight: bold; color: #1a365d; }
        .para-score {
            padding: 4px 12px;
            border-radius: 20px;
            font-weight: bold;
        }
        .para-score.positive { background: #fed7d7; color: #c53030; }
        .para-score.negative { background: #bee3f8; color: #2b6cb0; }
        .para-text {
            line-height: 1.6;
            margin-bottom: 10px;
        }
        .para-text .score-tag {
            padding: 2px 6px;
            border-radius: 4px;
            font-weight: bold;
            font-size: 0.9em;
        }
        .para-text .score-tag.positive { background: #fed7d7; color: #c53030; }
        .para-text .score-tag.negative { background: #bee3f8; color: #2b6cb0; }
        .para-meta { font-size: 0.9em; color: #666; }
        .para-reasoning { 
            font-style: italic; 
            color: #4a5568;
            border-left: 2px solid #e2e8f0;
            padding-left: 10px;
            margin-top: 10px;
        }
        .filter-controls {
            background: white;
            padding: 15px;
            border-radius: 8px;
            margin-bottom: 20px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }
        .filter-controls label { margin-right: 20px; }
        .filter-controls select { padding: 5px 10px; }
    """
    
    # Build paragraph list HTML
    para_html = ""
    for item in all_top[:50]:
        score = item.get("score", 0)
        score_class = "positive" if score > 0 else "negative"
        
        # Get annotated text or original
        text = item.get("annotated_text", "") or item.get("original_text", "")
        
        # Highlight score tags in text
        def highlight_score(match):
            val = float(match.group(1))
            cls = "positive" if val > 0 else "negative"
            return f'<span class="score-tag {cls}">{{{val:.2f}}}</span>'
        
        text = re.sub(r"\{([+-]?\d*\.?\d+)\}", highlight_score, text)
        
        para_html += f"""
        <div class="paragraph-item {score_class}">
            <div class="para-header">
                <span class="para-ref">{item.get('celex', 'N/A')} / {item.get('ref', 'N/A')}</span>
                <span class="para-score {score_class}">{score:+.3f}</span>
            </div>
            <div class="para-text">{text}</div>
            <div class="para-reasoning">{item.get('reasoning', '')}</div>
            <div class="para-meta">
                Affected: {item.get('affected_group', 'N/A')} | 
                Context: {item.get('context', 'N/A')}
            </div>
        </div>
        """
    
    content = f"""
    <div class="filter-controls">
        <label>
            Filter: 
            <select id="bias-filter" onchange="filterParagraphs()">
                <option value="all">All</option>
                <option value="positive">Positive (Lobbying)</option>
                <option value="negative">Negative (Discriminatory)</option>
            </select>
        </label>
        <label>
            Min |score|: 
            <input type="range" id="score-threshold" min="0" max="1" step="0.1" value="0" 
                   onchange="filterParagraphs()">
            <span id="threshold-value">0.00</span>
        </label>
    </div>
    
    <div class="paragraph-list">
        {para_html}
    </div>
    """
    
    scripts = """
    <script>
        function filterParagraphs() {
            const filter = document.getElementById('bias-filter').value;
            const threshold = parseFloat(document.getElementById('score-threshold').value);
            document.getElementById('threshold-value').textContent = threshold.toFixed(2);
            
            document.querySelectorAll('.paragraph-item').forEach(item => {
                const isPositive = item.classList.contains('positive');
                const isNegative = item.classList.contains('negative');
                const scoreEl = item.querySelector('.para-score');
                const score = Math.abs(parseFloat(scoreEl.textContent));
                
                let show = true;
                
                if (filter === 'positive' && !isPositive) show = false;
                if (filter === 'negative' && !isNegative) show = false;
                if (score < threshold) show = false;
                
                item.style.display = show ? 'block' : 'none';
            });
        }
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law Document Viewer",
        subtitle="Browse and filter biased paragraphs with highlighted scores",
        content=content,
        extra_styles=extra_styles,
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "document_viewer.html"
    out_file.write_text(html)
    
    return out_file


def generate_full_document_viewer(analyzed_dir: Path, raw_dir: Path, vis_dir: Path,
                                    max_docs: int = 1000) -> Path:
    """Generate full document viewer with highlighted unfair sections.

    Only the top ``max_docs`` documents (by max absolute bias) are embedded in
    the HTML to keep memory usage manageable.  With ~150 paragraphs/doc and
    ~500 B/record the default of 1000 produces an HTML file of ~75 MB which
    browsers can handle comfortably.
    """

    log.info("Generating full document viewer...")

    # ---- pass 1: collect lightweight per-doc stats (no full score payload) ----
    doc_meta = []   # list of (mean_abs_bias, celex, doc_type, score_files)
    for doc_type in ["regulation", "directive", "decision"]:
        type_dir = analyzed_dir / doc_type
        if not type_dir.exists():
            continue
        for doc_dir in type_dir.iterdir():
            if not doc_dir.is_dir():
                continue
            score_files = list(doc_dir.glob("batch_*.json"))
            if not score_files:
                sf = doc_dir / "scores.json"
                if sf.exists():
                    score_files = [sf]
            if not score_files:
                continue
            # Quick MAB estimate from first batch file only (fast)
            try:
                sample = json.loads(score_files[0].read_text())
                if not sample:
                    continue
                vals = [r.get("score", 0) for r in sample if "score" in r]
                mab = sum(abs(v) for v in vals) / len(vals) if vals else 0
            except (json.JSONDecodeError, OSError):
                continue
            doc_meta.append((mab, doc_dir.name, doc_type, score_files))

    # sort descending by MAB, keep only top max_docs
    doc_meta.sort(reverse=True)
    doc_meta = doc_meta[:max_docs]
    total_found = len(doc_meta)
    log.info(f"  Embedding top {min(total_found, max_docs)} documents in viewer")

    # ---- pass 2: load full scores for the selected docs ----
    documents = []
    for _mab, celex, doc_type, score_files in doc_meta:
        try:
            scores = []
            for sf in score_files:
                scores.extend(json.loads(sf.read_text()))
            if not scores:
                continue

            # Calculate document-level stats
            doc_scores = [s["score"] for s in scores if "score" in s]
            if not doc_scores:
                continue
            max_score = max(doc_scores)
            min_score = min(doc_scores)
            avg_score = sum(doc_scores) / len(doc_scores)
            mean_abs_bias = sum(abs(s) for s in doc_scores) / len(doc_scores)
            biased_count = sum(1 for s in doc_scores if abs(s) > 0.1)

            # Get document title from raw metadata
            raw_meta_file = raw_dir / doc_type / celex / "metadata.json"
            title = celex
            date = ""
            if raw_meta_file.exists():
                try:
                    meta = json.loads(raw_meta_file.read_text())
                    title = meta.get("title", celex)[:100]
                    date = meta.get("date", "")
                except Exception:
                    pass

            documents.append({
                "celex": celex,
                "type": doc_type,
                "title": title,
                "date": date,
                "paragraphs": len(scores),
                "biased_count": biased_count,
                "max_score": max_score,
                "min_score": min_score,
                "avg_score": avg_score,
                "mean_abs_bias": mean_abs_bias,
                "scores": scores,
            })
        except (json.JSONDecodeError, OSError):
            continue

    # Already sorted by MAB from pass 1 (top max_docs selected)
    
    log.info(f"  Found {len(documents)} analyzed documents")
    
    # Create index data (without full scores to keep JS manageable)
    index_data = [{
        "celex": d["celex"],
        "type": d["type"],
        "title": d["title"],
        "date": d["date"],
        "paragraphs": d["paragraphs"],
        "biased_count": d["biased_count"],
        "max_score": d["max_score"],
        "min_score": d["min_score"],
        "avg_score": d["avg_score"],
        "mean_abs_bias": d["mean_abs_bias"],
    } for d in documents]
    
    # Create full document data map (embedded in HTML to avoid CORS issues)
    doc_data_map = {}
    for doc in documents:
        doc_data_map[doc["celex"]] = {
            "celex": doc["celex"],
            "type": doc["type"],
            "title": doc["title"],
            "scores": doc["scores"],
        }
    
    extra_styles = """
        .viewer-container { display: flex; gap: 20px; }
        .doc-list {
            width: 350px;
            max-height: 80vh;
            overflow-y: auto;
            background: white;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }
        .doc-content {
            flex: 1;
            background: white;
            border-radius: 8px;
            padding: 20px;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1);
            max-height: 80vh;
            overflow-y: auto;
        }
        .doc-item {
            padding: 12px 15px;
            border-bottom: 1px solid #e2e8f0;
            cursor: pointer;
            transition: background 0.2s;
        }
        .doc-item:hover { background: #f7fafc; }
        .doc-item.selected { background: #ebf8ff; border-left: 3px solid #3182ce; }
        .doc-item-title { 
            font-weight: 500; 
            margin-bottom: 4px;
            font-size: 0.9em;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .doc-item-meta { font-size: 0.8em; color: #718096; }
        .doc-item-bias {
            display: flex;
            gap: 8px;
            margin-top: 4px;
        }
        .bias-indicator {
            padding: 2px 6px;
            border-radius: 4px;
            font-size: 0.75em;
            font-weight: bold;
        }
        .bias-indicator.high-pos { background: #fed7d7; color: #c53030; }
        .bias-indicator.low-neg { background: #bee3f8; color: #2b6cb0; }
        .bias-indicator.neutral { background: #e2e8f0; color: #718096; }
        
        .doc-header { 
            margin-bottom: 20px;
            padding-bottom: 15px;
            border-bottom: 2px solid #e2e8f0;
        }
        .doc-title { font-size: 1.3em; font-weight: bold; margin-bottom: 5px; }
        .doc-meta { color: #718096; font-size: 0.9em; }
        
        .paragraph {
            margin-bottom: 15px;
            padding: 15px;
            border-radius: 6px;
            border-left: 4px solid #e2e8f0;
            background: #fafafa;
        }
        .paragraph.biased-positive { 
            border-left-color: #c53030;
            background: #fff5f5;
        }
        .paragraph.biased-negative { 
            border-left-color: #2b6cb0;
            background: #ebf8ff;
        }
        .para-ref-label {
            font-size: 0.8em;
            color: #718096;
            margin-bottom: 5px;
            display: flex;
            justify-content: space-between;
        }
        .para-score-badge {
            padding: 2px 8px;
            border-radius: 4px;
            font-weight: bold;
        }
        .para-score-badge.positive { background: #fed7d7; color: #c53030; }
        .para-score-badge.negative { background: #bee3f8; color: #2b6cb0; }
        .para-score-badge.neutral { background: #e2e8f0; color: #718096; }
        .para-text {
            line-height: 1.7;
            margin-bottom: 8px;
        }
        .highlight-pos {
            background: linear-gradient(180deg, transparent 50%, #fed7d7 50%);
            padding: 2px 4px;
        }
        .highlight-neg {
            background: linear-gradient(180deg, transparent 50%, #bee3f8 50%);
            padding: 2px 4px;
        }
        .para-reason {
            font-size: 0.85em;
            color: #4a5568;
            font-style: italic;
            padding-left: 10px;
            border-left: 2px solid #e2e8f0;
        }
        
        .search-box {
            padding: 10px 15px;
            background: #f7fafc;
            border-bottom: 1px solid #e2e8f0;
        }
        .search-box input {
            width: 100%;
            padding: 8px 12px;
            border: 1px solid #e2e8f0;
            border-radius: 6px;
            font-size: 14px;
        }
        .filter-bar {
            padding: 10px 15px;
            background: #f7fafc;
            border-bottom: 1px solid #e2e8f0;
            display: flex;
            gap: 15px;
            flex-wrap: wrap;
        }
        .filter-bar label {
            font-size: 0.85em;
            color: #4a5568;
        }
        .filter-bar select, .filter-bar input[type="range"] {
            padding: 4px 8px;
            border: 1px solid #e2e8f0;
            border-radius: 4px;
        }
        
        .loading { 
            text-align: center; 
            padding: 40px; 
            color: #718096; 
        }
        .no-selection {
            text-align: center;
            padding: 60px 20px;
            color: #a0aec0;
        }
    """
    
    content = f"""
    <div class="viewer-container">
        <div class="doc-list">
            <div class="search-box">
                <input type="text" id="doc-search" placeholder="Search documents..." 
                       onkeyup="filterDocuments()">
            </div>
            <div class="filter-bar">
                <label>
                    Type:
                    <select id="type-filter" onchange="filterDocuments()">
                        <option value="all">All</option>
                        <option value="regulation">Regulation</option>
                        <option value="directive">Directive</option>
                        <option value="decision">Decision</option>
                    </select>
                </label>
                <label>
                    Min peak bias: 
                    <input type="range" id="bias-filter" min="0" max="1" step="0.1" value="0"
                           onchange="filterDocuments()">
                    <span id="bias-filter-val">0.0</span>
                </label>
                <label>
                    Min avg |bias|: 
                    <input type="range" id="mab-filter" min="0" max="0.5" step="0.05" value="0"
                           onchange="filterDocuments()">
                    <span id="mab-filter-val">0.00</span>
                </label>
            </div>
            <div id="doc-list-items"></div>
        </div>
        <div class="doc-content" id="doc-content">
            <div class="no-selection">
                <h3>Select a document</h3>
                <p>Click on a document from the list to view its full text with highlighted biased sections.</p>
                <p>Documents are sorted by maximum bias score.</p>
            </div>
        </div>
    </div>
    """
    
    scripts = f"""
    <script>
        const indexData = {json.dumps(index_data)};
        const docDataMap = {json.dumps(doc_data_map, ensure_ascii=False)};
        let currentDoc = null;
        
        function renderDocList() {{
            const container = document.getElementById('doc-list-items');
            const search = document.getElementById('doc-search').value.toLowerCase();
            const typeFilter = document.getElementById('type-filter').value;
            const biasFilter = parseFloat(document.getElementById('bias-filter').value);
            const mabFilter = parseFloat(document.getElementById('mab-filter').value);
            document.getElementById('bias-filter-val').textContent = biasFilter.toFixed(1);
            document.getElementById('mab-filter-val').textContent = mabFilter.toFixed(2);
            
            let html = '';
            indexData.forEach((doc, idx) => {{
                // Apply filters
                if (typeFilter !== 'all' && doc.type !== typeFilter) return;
                const maxBias = Math.max(Math.abs(doc.max_score), Math.abs(doc.min_score));
                if (maxBias < biasFilter) return;
                if (doc.mean_abs_bias < mabFilter) return;
                if (search && !doc.celex.toLowerCase().includes(search) && 
                    !doc.title.toLowerCase().includes(search)) return;
                
                const selected = currentDoc === doc.celex ? 'selected' : '';
                let biasClass = 'neutral';
                let biasText = 'Neutral';
                if (doc.max_score > 0.3) {{
                    biasClass = 'high-pos';
                    biasText = `+${{doc.max_score.toFixed(2)}}`;
                }} else if (doc.min_score < -0.3) {{
                    biasClass = 'low-neg';
                    biasText = `${{doc.min_score.toFixed(2)}}`;
                }}
                
                // MAB indicator color
                let mabClass = 'neutral';
                if (doc.mean_abs_bias > 0.15) mabClass = 'high-pos';
                else if (doc.mean_abs_bias > 0.08) mabClass = 'low-neg';
                
                html += `
                    <div class="doc-item ${{selected}}" onclick="loadDocument('${{doc.celex}}')">
                        <div class="doc-item-title">${{doc.celex}}</div>
                        <div class="doc-item-meta">${{doc.type}} | ${{doc.paragraphs}} paras</div>
                        <div class="doc-item-bias">
                            <span class="bias-indicator ${{biasClass}}">peak: ${{biasText}}</span>
                            <span class="bias-indicator ${{mabClass}}">|avg|: ${{doc.mean_abs_bias.toFixed(2)}}</span>
                            <span class="bias-indicator neutral">${{doc.biased_count}} biased</span>
                        </div>
                    </div>
                `;
            }});
            container.innerHTML = html || '<div class="loading">No documents match filters</div>';
        }}
        
        function filterDocuments() {{
            renderDocList();
        }}
        
        function loadDocument(celex) {{
            currentDoc = celex;
            renderDocList();  // Update selection
            
            const contentDiv = document.getElementById('doc-content');
            const doc = docDataMap[celex];
            const docIndex = indexData.find(d => d.celex === celex);
            
            if (!doc) {{
                contentDiv.innerHTML = '<div class="loading">Document not found</div>';
                return;
            }}
            
            // Calculate stats for display
            const mab = docIndex ? docIndex.mean_abs_bias : 0;
            const avgScore = docIndex ? docIndex.avg_score : 0;
            
            let html = `
                <div class="doc-header">
                    <div class="doc-title">${{doc.celex}}</div>
                    <div class="doc-meta">${{doc.type}} | ${{doc.scores.length}} paragraphs</div>
                    <div class="doc-stats" style="margin-top: 8px; display: flex; gap: 15px; font-size: 0.9em;">
                        <span><strong>Mean Score:</strong> ${{avgScore.toFixed(3)}}</span>
                        <span><strong>Mean |Bias|:</strong> ${{mab.toFixed(3)}}</span>
                        <span><strong>Peak:</strong> +${{(docIndex?.max_score || 0).toFixed(2)}} / ${{(docIndex?.min_score || 0).toFixed(2)}}</span>
                    </div>
                </div>
            `;
            
            // Sort paragraphs by ref (to maintain document order)
            const sortedScores = doc.scores.sort((a, b) => {{
                const aNum = parseInt((a.ref.match(/\\d+/) || [0])[0]);
                const bNum = parseInt((b.ref.match(/\\d+/) || [0])[0]);
                return aNum - bNum;
            }});
            
            for (const para of sortedScores) {{
                let paraClass = '';
                let scoreClass = 'neutral';
                if (para.score > 0.1) {{
                    paraClass = 'biased-positive';
                    scoreClass = 'positive';
                }} else if (para.score < -0.1) {{
                    paraClass = 'biased-negative';
                    scoreClass = 'negative';
                }}
                
                // Highlight key phrases in text if high bias
                let text = escapeHtml(para.original_text || '');
                if (Math.abs(para.score) > 0.2 && para.affected_group) {{
                    // Try to highlight related terms
                    const keywords = para.affected_group.split(/[-_\\s]+/);
                    for (const kw of keywords) {{
                        if (kw.length > 3) {{
                            const highlightClass = para.score > 0 ? 'highlight-pos' : 'highlight-neg';
                            const re = new RegExp(`(\\\\b${{kw}}\\\\b)`, 'gi');
                            text = text.replace(re, `<span class="${{highlightClass}}">$1</span>`);
                        }}
                    }}
                }}
                
                html += `
                    <div class="paragraph ${{paraClass}}">
                        <div class="para-ref-label">
                            <span>${{para.ref}} | ${{para.type || 'paragraph'}}</span>
                            <span class="para-score-badge ${{scoreClass}}">${{para.score.toFixed(3)}}</span>
                        </div>
                        <div class="para-text">${{text}}</div>
                        ${{para.reasoning ? `<div class="para-reason">${{escapeHtml(para.reasoning)}}</div>` : ''}}
                    </div>
                `;
            }}
            
            contentDiv.innerHTML = html;
        }}
        
        function escapeHtml(text) {{
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }}
        
        // Initialize
        renderDocList();
    </script>
    """
    
    html = BASE_HTML.format(
        title="EU Law Full Document Viewer",
        subtitle="Navigate full documents with highlighted biased sections",
        content=content,
        extra_styles=extra_styles,
        extra_scripts=scripts,
    )
    
    out_file = vis_dir / "full_viewer.html"
    out_file.write_text(html)
    
    return out_file


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="Generate visualizations from fairness analysis",
    )
    
    parser.add_argument(
        "--data-dir", "-d",
        type=Path,
        default=DATA_DIR,
        help=f"Data directory (default: {DATA_DIR})",
    )
    parser.add_argument(
        "--only",
        choices=["heatmap", "heatmap2d", "trends", "categories", "viewer", "full"],
        help="Generate only specific visualization",
    )
    parser.add_argument(
        "--open", "-o",
        action="store_true",
        help="Open in browser after generation",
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
    
    reports_dir = DATA_DIR / "reports"
    analyzed_dir = DATA_DIR / "analyzed"
    vis_dir = DATA_DIR / "visualizations"
    vis_dir.mkdir(parents=True, exist_ok=True)
    
    if not reports_dir.exists():
        log.error(f"Reports directory not found: {reports_dir}")
        log.error("Run aggregate_scores.py first.")
        sys.exit(1)
    
    log.info("=" * 60)
    log.info("EU Law Fairness Visualization Generator")
    log.info(f"  Data dir: {DATA_DIR.resolve()}")
    log.info(f"  Only:     {args.only or 'all'}")
    log.info("=" * 60)
    
    generated = []
    
    if args.only is None or args.only == "heatmap":
        f = generate_heatmap(reports_dir, vis_dir)
        if f: generated.append(f)
    
    if args.only is None or args.only == "heatmap2d":
        f = generate_document_heatmap(analyzed_dir, vis_dir)
        if f: generated.append(f)
    
    if args.only is None or args.only == "trends":
        f = generate_trends(reports_dir, vis_dir)
        if f: generated.append(f)
    
    if args.only is None or args.only == "categories":
        f = generate_categories(reports_dir, vis_dir)
        if f: generated.append(f)
    
    if args.only is None or args.only == "viewer":
        f = generate_document_viewer(reports_dir, analyzed_dir, vis_dir)
        if f: generated.append(f)
    
    if args.only is None or args.only == "full":
        raw_dir = DATA_DIR / "raw"
        f = generate_full_document_viewer(analyzed_dir, raw_dir, vis_dir)
        if f: generated.append(f)
    
    log.info("=" * 60)
    log.info(f"Generated {len(generated)} visualization(s) in: {vis_dir}")
    for f in generated:
        log.info(f"  - {f.name}")
    log.info("=" * 60)
    
    if args.open and generated:
        webbrowser.open(f"file://{generated[0].absolute()}")


if __name__ == "__main__":
    main()
