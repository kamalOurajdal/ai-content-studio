"""Summarize comparable observations while preserving missing metrics and units."""

from collections import defaultdict
from datetime import datetime
from statistics import median


def summarize(rows):
    latest = {}
    for row in rows:
        latest.setdefault(row["publication_id"], row)
    values = defaultdict(list)
    cohorts = defaultdict(lambda: defaultdict(list))
    for row in latest.values():
        measured = datetime.fromisoformat(row["observed_at"])
        planned = datetime.fromisoformat(row["scheduled_at"])
        days = max(0, (measured - planned).days)
        age = (
            "first day"
            if days < 1
            else "days 1–6"
            if days < 7
            else "days 7–29"
            if days < 30
            else "day 30 onward"
        )
        for name, metric in row["metrics"].items():
            if (
                not isinstance(metric, dict)
                or isinstance(metric.get("value"), bool)
                or not isinstance(metric.get("value"), (float, int))
            ):
                continue
            key = (row["platform"], name, str(metric.get("unit", "")))
            values[key].append(metric["value"])
            if name.lower() in {"views", "video_views", "impressions"}:
                cohorts[(*key, age)][row["profile"]].append(metric["value"])
    metrics = [
        {"platform": p, "name": n, "unit": u, "observed_posts": len(v), "median": median(v)}
        for (p, n, u), v in sorted(values.items())
    ]
    recommendations = []
    for (platform, name, unit, age), groups in cohorts.items():
        ranked = sorted((median(v), len(v), k) for k, v in groups.items() if len(v) >= 3)
        if len(ranked) < 2 or ranked[-1][0] <= ranked[0][0]:
            continue
        high, low = ranked[-1], ranked[0]
        recommendations.append(
            f"Test the {high[2]} profile on another {platform} release. Median {name} during {age} was {high[0]:g} across {high[1]} posts versus {low[0]:g} across {low[1]} {low[2]} posts. Other content differences may explain the association."
        )
    return metrics, recommendations
