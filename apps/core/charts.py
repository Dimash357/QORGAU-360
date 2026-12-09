"""Server-side SVG chart geometry. Templates draw the marks; no chart library or inline JS.

Specs: 2px lines, 1px solid recessive grid, bars at most 24px thick with a
rounded data end, one series per chart (one axis, never two), every mark has a
<title> tooltip and every chart has a table view.
"""

from dataclasses import dataclass, field


@dataclass
class LineChart:
    width: int
    height: int
    points: str = ""
    dots: list = field(default_factory=list)
    gridlines: list = field(default_factory=list)
    thresholds: list = field(default_factory=list)
    x_labels: list = field(default_factory=list)
    empty: bool = True


def nice_max(value: float) -> float:
    if value <= 0:
        return 1.0
    for step in (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000):
        if value <= step:
            return float(step)
    return float(value)


def line_chart(rows, *, width=640, height=200, thresholds=(), fmt="{:.2f}", time_fmt="%H:%M", y_min=0.0) -> LineChart:
    """rows: [(datetime, value)]; thresholds: [(value, label, css class)]."""
    from django.utils import timezone

    pad_l, pad_r, pad_t, pad_b = 44, 12, 12, 24
    chart = LineChart(width=width, height=height)
    if not rows:
        return chart
    values = [v for _t, v in rows] + [t for t, _l, _c in thresholds]
    top = nice_max(max(values) * 1.1)
    bottom = min(y_min, min(v for _t, v in rows))
    span = (top - bottom) or 1.0
    t0, t1 = rows[0][0], rows[-1][0]
    tspan = (t1 - t0).total_seconds() or 1.0
    inner_w, inner_h = width - pad_l - pad_r, height - pad_t - pad_b

    def x(t):
        return pad_l + (t - t0).total_seconds() / tspan * inner_w

    def y(v):
        return pad_t + inner_h - (v - bottom) / span * inner_h

    chart.empty = False
    chart.points = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in rows)
    step = max(1, len(rows) // 60)
    chart.dots = [
        {"x": round(x(t), 1), "y": round(y(v), 1), "label": f"{timezone.localtime(t).strftime(time_fmt)} · {fmt.format(v)}"}
        for t, v in rows[::step]
    ]
    chart.gridlines = [
        {"y": round(y(bottom + span * k / 4), 1), "label": fmt.format(bottom + span * k / 4)} for k in range(5)
    ]
    chart.thresholds = [
        {"y": round(y(value), 1), "label": label, "cls": cls} for value, label, cls in thresholds if bottom <= value <= top
    ]
    chart.x_labels = [
        {"x": round(x(t), 1), "label": timezone.localtime(t).strftime(time_fmt)}
        for t in (t0, t0 + (t1 - t0) / 2, t1)
    ]
    chart.plot = {"left": pad_l, "right": width - pad_r, "top": pad_t, "bottom": pad_t + inner_h}
    return chart


def bar_rows(items, *, value_key="value"):
    """Horizontal bars as percentages of the largest value (drawn with CSS widths via classes is not
    possible under CSP, so templates use SVG with these fractions)."""
    items = list(items)
    peak = max((i[value_key] for i in items), default=0) or 1
    for item in items:
        item["fraction"] = item[value_key] / peak
    return items


def column_chart(items, *, width=1100, height=240):
    """Vertical columns from one baseline, at most 24px thick, 4px rounded top."""
    pad_l, pad_r, pad_t, pad_b = 32, 8, 12, 22
    items = list(items)
    if not items or not any(i["value"] for i in items):
        return {"empty": True}
    peak = max(i["value"] for i in items)
    top = max(4, -(-peak // 4) * 4)  # counts: a multiple of 4, so every gridline is a whole number
    inner_w, inner_h = width - pad_l - pad_r, height - pad_t - pad_b
    slot = inner_w / len(items)
    bar = min(24, slot * 0.7)
    label_every = max(1, len(items) // 10)
    bars = []
    for n, item in enumerate(items):
        h = item["value"] / top * inner_h
        x = pad_l + n * slot + (slot - bar) / 2
        base = pad_t + inner_h
        top_y = base - h
        r = min(4.0, h, bar / 2)
        path = (
            f"M{x:.1f} {base:.1f}V{top_y + r:.1f}Q{x:.1f} {top_y:.1f} {x + r:.1f} {top_y:.1f}"
            f"H{x + bar - r:.1f}Q{x + bar:.1f} {top_y:.1f} {x + bar:.1f} {top_y + r:.1f}V{base:.1f}Z"
        ) if h > 0 else ""
        bars.append({
            "path": path,
            "x": round(x, 1), "y": round(pad_t + inner_h - h, 1), "w": round(bar, 1), "h": round(h, 1),
            "label": item["label"], "value": item["value"], "cx": round(x + bar / 2, 1),
            "show_label": n % label_every == 0,
        })
    grid = [{"y": round(pad_t + inner_h - inner_h * k / 4, 1), "label": top * k // 4} for k in range(5)]
    return {"empty": False, "width": width, "height": height, "bars": bars, "grid": grid,
            "left": pad_l, "right": width - pad_r, "baseline": pad_t + inner_h, "label_y": height - 6}


def hbar_rows(items, *, width=100):
    """Horizontal bar lengths (0..width) relative to the largest value."""
    items = [dict(i) for i in items]
    peak = max((i["value"] for i in items), default=0) or 1
    for item in items:
        item["length"] = round(item["value"] / peak * width, 1)
    return items


def heatmap(cells: dict, labels=(), rows: int = 7, cols: int = 24):
    """cells: {(row, col): count}. Five sequential steps of one hue, 0 = empty."""
    peak = max(cells.values(), default=0)
    grid = []
    for r in range(rows):
        row = []
        for c in range(cols):
            value = cells.get((r, c), 0)
            step = 0 if not value or not peak else min(4, 1 + int((value / peak) * 3.999))
            row.append({"x": 34 + c * 22, "y": 6 + r * 22, "value": value, "step": step, "col": c})
        label = labels[r] if r < len(labels) else ""
        grid.append({"label": label, "label_y": 6 + r * 22 + 14, "cells": row})
    hour_labels = [{"x": 34 + h * 22 + 10, "label": f"{h}:00"} for h in range(0, cols, 3)]
    legend = [{"x": n * 22, "step": n} for n in range(5)]
    return {"rows": grid, "width": 34 + cols * 22 + 4, "height": 6 + rows * 22 + 20, "peak": peak,
            "hour_labels": hour_labels, "legend": legend, "hour_y": 6 + rows * 22 + 14}
