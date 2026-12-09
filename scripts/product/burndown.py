"""Строит burndown-графики спринта 4 из CSV.

Запуск из корня репозитория:
    python scripts/product/burndown.py

Данные — docs/product/burndown-sprint-4.csv (дневные точки) и
docs/product/burndown-sprint-4-intraday.csv (точки приёмки 9–10 декабря).
Скрипт перезаписывает PNG рядом с CSV; сами CSV — источник истины.
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "docs" / "product"

INK = "#1f2933"
MUTED = "#7b8794"
IDEAL = "#9aa5b1"
ACTUAL = "#1f4e79"
WARN = "#c0392b"
OK = "#2e7d32"
GRID = "#e4e7eb"


def read_rows(name: str) -> list[dict[str, str]]:
    with (DATA_DIR / name).open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def style(ax: plt.Axes) -> None:
    ax.set_facecolor("white")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#cbd2d9")
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g} ч"))


def daily_chart() -> None:
    rows = read_rows("burndown-sprint-4.csv")
    ts = [datetime.fromisoformat(r["timestamp"]) for r in rows]
    ideal = [float(r["ideal_remaining_h"]) for r in rows]
    actual = [float(r["actual_remaining_h"]) for r in rows]

    fig, ax = plt.subplots(figsize=(10.5, 5.6), dpi=200)
    style(ax)

    ax.fill_between(
        ts,
        ideal,
        actual,
        where=[a >= i for a, i in zip(actual, ideal)],
        color=WARN,
        alpha=0.10,
        interpolate=True,
        label="Отставание от идеальной линии",
    )
    ax.plot(
        ts,
        ideal,
        linestyle=(0, (5, 3)),
        color=IDEAL,
        linewidth=2,
        label="Идеальная линия (12,5 ч/день)",
    )
    ax.plot(
        ts,
        actual,
        marker="o",
        markersize=7,
        color=ACTUAL,
        linewidth=2.4,
        label="Факт (принято по DoD)",
    )

    for x, y in zip(ts, actual):
        ax.annotate(
            f"{y:g} ч",
            (x, y),
            textcoords="offset points",
            xytext=(0, 11),
            ha="center",
            fontsize=9,
            color=ACTUAL,
            fontweight="bold",
        )

    ax.annotate(
        "+12,5 ч к плану",
        xy=(ts[1], 50),
        xytext=(ts[1], 55),
        ha="center",
        fontsize=9,
        color=WARN,
    )
    ax.annotate(
        "50 ч принято за один вечер",
        xy=(ts[2], 50),
        xytext=(ts[2] + (ts[3] - ts[2]) * 0.08, 56),
        ha="left",
        fontsize=9,
        color=WARN,
    )

    ax.set_ylim(0, 60)
    ax.set_xlim(ts[0] - (ts[-1] - ts[0]) * 0.04, ts[-1] + (ts[-1] - ts[0]) * 0.04)
    ax.set_xticks(ts)
    ax.set_xticklabels([r["label"].replace(" (", "\n(") for r in rows], fontsize=9)
    ax.set_ylabel("Осталось, идеальных часов", color=MUTED, fontsize=10)
    ax.set_title(
        "Burndown спринта 4 (Lab 4): план 50 ч, факт — 0 ч к 10.12 00:30",
        loc="left",
        fontsize=14,
        color=INK,
        fontweight="bold",
        pad=16,
    )
    ax.text(
        0,
        1.02,
        "Точка «факт» = инкремент принят по DoD, а не закоммичен. "
        "Источник: git log + docs/acceptance.md.",
        transform=ax.transAxes,
        fontsize=9,
        color=MUTED,
    )
    ax.legend(loc="upper right", frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(DATA_DIR / "burndown-sprint-4.png", bbox_inches="tight")
    plt.close(fig)


def intraday_chart() -> None:
    rows = read_rows("burndown-sprint-4-intraday.csv")
    ts = [datetime.fromisoformat(r["timestamp"]) for r in rows]
    remaining = [float(r["remaining_h"]) for r in rows]

    fig, ax = plt.subplots(figsize=(10.5, 5.2), dpi=200)
    style(ax)

    ax.axvspan(ts[0], ts[1], color="#f5f7fa", zorder=0)
    ax.text(
        ts[0] + (ts[1] - ts[0]) / 2,
        26,
        "9 часов без приёмки:\nпрогресс не виден",
        ha="center",
        va="center",
        fontsize=10,
        color=MUTED,
    )
    ax.step(
        ts,
        remaining,
        where="post",
        color=ACTUAL,
        linewidth=2.6,
        label="Осталось после приёмки",
    )
    ax.scatter(ts, remaining, color=ACTUAL, s=45, zorder=3)

    ax.annotate(
        "−32,5 ч одним пакетом\n(Delivery + AI + Q3)",
        xy=(ts[3], remaining[3]),
        xytext=(ts[3] - (ts[3] - ts[2]) * 0.02, remaining[3] + 12),
        ha="right",
        fontsize=9,
        color=WARN,
        arrowprops={"arrowstyle": "-", "color": WARN, "linewidth": 1},
    )
    ax.annotate(
        "−6 ч\n(Q1 + Q2)",
        xy=(ts[2], remaining[2]),
        xytext=(ts[2], remaining[2] + 9),
        ha="center",
        fontsize=9,
        color=OK,
    )

    ax.set_ylim(0, 58)
    ax.set_xlim(ts[0], ts[-1])
    tick_positions = [ts[0], ts[2], ts[3], ts[4], ts[5]]
    tick_labels = [rows[0]["label"].split(" ", 1)[1], "18:30", "22:45", "23:30", "00:30"]
    ax.set_xticks(tick_positions)
    ax.set_xticklabels(tick_labels, fontsize=9)
    ax.set_ylabel("Осталось, идеальных часов", color=MUTED, fontsize=10)
    ax.set_title(
        "Те же 50 ч в масштабе дня: приёмка началась в 18:30, а не утром",
        loc="left",
        fontsize=14,
        color=INK,
        fontweight="bold",
        pad=14,
    )
    ax.text(
        0,
        1.02,
        "Каждая ступень — решение приёмки из docs/acceptance.md; "
        "коммиты без приёмки прогрессом не считаются.",
        transform=ax.transAxes,
        fontsize=9,
        color=MUTED,
    )
    ax.legend(loc="upper right", frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(DATA_DIR / "burndown-sprint-4-intraday.png", bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    daily_chart()
    intraday_chart()
    print("OK: docs/product/burndown-sprint-4.png, burndown-sprint-4-intraday.png")
