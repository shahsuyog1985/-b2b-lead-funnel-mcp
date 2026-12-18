"""Regenerate the README / ANALYSIS.md charts from the synthetic data (pip install .[charts])."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, PercentFormatter  # noqa: E402

from b2b_lead_funnel_mcp.analytics import LeadFunnel  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "charts"
SERIES = "#257de0"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
SOURCE = "Source: synthetic HubSpot-style data for a fictional packaging distributor (2026-01-01 to 2026-12-15)."


def _style(ax: plt.Axes, grid_axis: str) -> None:
    ax.grid(axis=grid_axis, color=GRID, linewidth=1)
    ax.grid(axis="y" if grid_axis == "x" else "x", visible=False)
    ax.set_axisbelow(True)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TEXT_2, length=0)


def _titles(fig: plt.Figure, ax: plt.Axes, title: str, subtitle: str, note: str = "") -> None:
    ax.set_title(title, loc="left", fontsize=16, fontweight="bold", color=TEXT, pad=26)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=10, color=TEXT_2)
    fig.text(0.01, 0.01, SOURCE + (f"\n{note}" if note else ""), fontsize=8, color=TEXT_2)


def stage_funnel(funnel: LeadFunnel) -> None:
    rows = funnel.stage_conversion()
    labels = ["Lead", "MQL", "SQL", "Opportunity", "Won"]
    counts = [r["contacts"] for r in rows]
    fig, ax = plt.subplots(figsize=(9.5, 5.2), dpi=160)
    bars = ax.barh(labels[::-1], counts[::-1], height=0.5, color=SERIES)
    for bar, row in zip(bars, rows[::-1], strict=True):
        step = "" if row["stage"] == "lead" else f"  ({row['conversion_from_previous_pct']:.0f}% of previous)"
        ax.text(bar.get_width() + 25, bar.get_y() + bar.get_height() / 2,
                f"{row['contacts']:,}{step}", va="center", fontsize=10, color=TEXT)
    ax.set_xlim(0, max(counts) * 1.35)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{int(v):,}"))
    _style(ax, "x")
    _titles(fig, ax, "Lead-to-Customer Funnel",
            f"{rows[-1]['conversion_from_lead_pct']}% of 2026 leads became customers; the biggest drop is lead -> MQL",
            "Counts are contacts that ever entered each stage. Late-2026 cohorts are still maturing.")
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(OUT / "stage-funnel.png", facecolor="white")
    plt.close(fig)


def speed_vs_conversion(funnel: LeadFunnel) -> None:
    rows = funnel.speed_to_lead_by_rep()
    fig, ax = plt.subplots(figsize=(9.5, 5.8), dpi=160)
    x = [r["touched_within_1h_pct"] for r in rows]
    y = [r["mql_to_sql_pct"] for r in rows]
    ax.scatter(x, y, s=[r["leads_assigned"] / 2 + 30 for r in rows], color=SERIES,
               edgecolor="white", linewidth=2, zorder=3)
    for r in rows:
        ax.annotate(f"{r['rep_name']} ({r['team']})", (r["touched_within_1h_pct"], r["mql_to_sql_pct"]),
                    xytext=(9, 4), textcoords="offset points", fontsize=9, color=TEXT)
    ax.set_xlim(-3, 108)
    ax.set_ylim(35, 80)
    ax.xaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.yaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.set_xlabel("Leads touched within 1 hour of assignment", color=TEXT_2)
    ax.set_ylabel("MQL -> SQL conversion", color=TEXT_2)
    _style(ax, "both")
    ax.grid(axis="both", color=GRID, linewidth=1)
    _titles(fig, ax, "Speed to Lead vs. MQL -> SQL Conversion, by Rep",
            "Reps who reach leads within the hour convert far more MQLs to SQLs",
            "Dot size = leads assigned. Synthetic data: the relationship was built into the generator.")
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(OUT / "speed-to-lead.png", facecolor="white")
    plt.close(fig)


def channel_conversion(funnel: LeadFunnel) -> None:
    rows = sorted(funnel.funnel_by_channel(), key=lambda r: r["lead_to_customer_pct"])
    names = [r["channel"].replace("_", " ").title() for r in rows]
    fig, ax = plt.subplots(figsize=(9.5, 5.4), dpi=160)
    bars = ax.barh(names, [r["lead_to_customer_pct"] for r in rows], height=0.55, color=SERIES)
    for bar, r in zip(bars, rows, strict=True):
        ax.text(bar.get_width() + 0.1, bar.get_y() + bar.get_height() / 2,
                f"{r['lead_to_customer_pct']:.1f}%", va="center", fontsize=10, color=TEXT)
    ax.xaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.set_xlim(0, max(r["lead_to_customer_pct"] for r in rows) * 1.2)
    _style(ax, "x")
    _titles(fig, ax, "Lead-to-Customer Rate by Channel",
            "Paid search and organic convert best; outbound prospecting rarely closes")
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(OUT / "channel-conversion.png", facecolor="white")
    plt.close(fig)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    funnel = LeadFunnel()
    stage_funnel(funnel)
    speed_vs_conversion(funnel)
    channel_conversion(funnel)
    print(f"Charts written to {OUT}")


if __name__ == "__main__":
    main()
