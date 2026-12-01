"""One visual system for the dashboard: a dark surface, near-white text, muted grids.

Contrast first: body text is #F3F4F6 on #0B0F17 (about 17:1), secondary text #A3ACB9
(about 8:1), both above WCAG AA. Plot backgrounds are transparent over the page, grids are
faint, and each series has one saturated colour that keeps its meaning everywhere: teal for
traffic and success, rose for failures, blue for input tokens, violet for output tokens,
amber for money.
"""

import plotly.graph_objects as go
import plotly.io as pio

BACKGROUND = "#0B0F17"
SURFACE = "#121826"
BORDER = "#232B3B"
TEXT = "#F3F4F6"
MUTED = "#A3ACB9"
GRID = "rgba(243, 244, 246, 0.07)"

TEAL = "#2DD4BF"
ROSE = "#FB7185"
BLUE = "#60A5FA"
VIOLET = "#A78BFA"
AMBER = "#FBBF24"
GREEN = "#34D399"
SLATE = "#64748B"

SEQUENCE = [TEAL, BLUE, VIOLET, AMBER, GREEN, ROSE, SLATE]
FONT = "Inter, 'Segoe UI', system-ui, -apple-system, sans-serif"

# Flags for `streamlit run` (launch.py): the page uses the same colours as the plots.
STREAMLIT_THEME = {
    "theme.base": "dark",
    "theme.primaryColor": TEAL,
    "theme.backgroundColor": BACKGROUND,
    "theme.secondaryBackgroundColor": SURFACE,
    "theme.textColor": TEXT,
    "theme.font": "sans serif",
}


def _template() -> go.layout.Template:
    axis = {
        "gridcolor": GRID,
        "zerolinecolor": GRID,
        "linecolor": BORDER,
        "tickfont": {"color": MUTED, "size": 11},
        "title": {"font": {"color": MUTED, "size": 11}},
    }
    return go.layout.Template(
        layout={
            "font": {"family": FONT, "color": TEXT, "size": 12},
            "paper_bgcolor": "rgba(0,0,0,0)",
            "plot_bgcolor": "rgba(0,0,0,0)",
            "colorway": SEQUENCE,
            "xaxis": axis,
            "yaxis": axis,
            # Top right, on the title's line but at the other end: never over the title.
            "legend": {
                "orientation": "h",
                "yanchor": "bottom",
                "y": 1.0,
                "xanchor": "right",
                "x": 1,
                "font": {"color": MUTED, "size": 11},
                "bgcolor": "rgba(0,0,0,0)",
            },
            "hoverlabel": {
                "bgcolor": SURFACE,
                "bordercolor": BORDER,
                "font": {"color": TEXT, "family": FONT},
            },
            "margin": {"l": 8, "r": 8, "t": 44, "b": 8},
            "title": {
                "font": {"size": 14, "color": TEXT},
                "x": 0,
                "xanchor": "left",
                "xref": "paper",
                "y": 0.98,
                "yanchor": "top",
                "yref": "container",
            },
            "bargap": 0.25,
        }
    )


pio.templates["municipal"] = _template()
TEMPLATE = "municipal"

CSS = f"""
<style>
  .block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1500px; }}
  h1, h2, h3 {{ color: {TEXT}; letter-spacing: -0.01em; }}
  .md-eyebrow {{ color: {MUTED}; font-size: 0.72rem; letter-spacing: 0.12em;
                 text-transform: uppercase; margin: 1.4rem 0 0.5rem; }}
  .md-cards {{ display: grid; gap: 12px; margin-bottom: 0.6rem;
               grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); }}
  .md-card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
              padding: 14px 16px 12px; min-height: 96px; }}
  .md-card .label {{ color: {MUTED}; font-size: 0.74rem; letter-spacing: 0.04em; }}
  .md-card .value {{ color: {TEXT}; font-size: 1.55rem; font-weight: 600; line-height: 1.25;
                     margin-top: 4px; font-variant-numeric: tabular-nums; }}
  .md-card .detail {{ color: {MUTED}; font-size: 0.76rem; margin-top: 4px; }}
  .md-card.accent {{ border-left: 3px solid {TEAL}; }}
  .md-card.warn {{ border-left: 3px solid {AMBER}; }}
  .md-card.bad {{ border-left: 3px solid {ROSE}; }}
  .md-up {{ color: {GREEN}; }} .md-down {{ color: {ROSE}; }}
  .md-badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.72rem;
               border: 1px solid {BORDER}; color: {MUTED}; margin-right: 6px; }}
  .md-banner {{ background: rgba(251, 191, 36, 0.10); border: 1px solid {AMBER};
                color: {TEXT}; border-radius: 10px; padding: 8px 14px; margin-bottom: 12px; }}
  code {{ color: {TEXT}; }}
</style>
"""
