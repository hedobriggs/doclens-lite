"""Writes monitoring/grafana/dashboards/doclens.json, the 72-hour Grafana dashboard.

Kept as Python so the panels are easy to read and change. Run: python scripts/make_dashboard.py
"""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}
BRASS, INK, RED, GREEN, GREY = "#c8a96b", "#f3efe6", "#d0664f", "#7fa37a", "#8a8f96"
panels = []


def place(width, height):
    """Lays panels out left to right, wrapping at Grafana's 24-column grid."""
    x = sum(p["gridPos"]["w"] for p in panels if p["gridPos"]["y"] == place.y)
    if x + width > 24:
        place.y += place.row_height
        x = 0
    place.row_height = height if x == 0 else max(place.row_height, height)
    return {"x": x, "y": place.y, "w": width, "h": height}


place.y, place.row_height = 0, 0


def stat(title, expr, unit="short", color=BRASS, description="", decimals=0, width=4):
    panels.append({
        "type": "stat", "title": title, "description": description, "datasource": DS,
        "gridPos": place(width, 4),
        "targets": [{"refId": "A", "expr": expr, "datasource": DS}],
        "fieldConfig": {"defaults": {"unit": unit, "decimals": decimals,
                                    "color": {"mode": "fixed", "fixedColor": color}}},
        "options": {"colorMode": "value", "graphMode": "area", "reduceOptions": {"calcs": ["lastNotNull"]}},
    })


def graph(title, targets, unit="short", width=12, bars=False, max_value=None, no_value=None):
    defaults = {"unit": unit, "custom": {"drawStyle": "bars" if bars else "line", "fillOpacity": 25,
                                         "lineWidth": 2, "stacking": {"mode": "normal" if bars else "none"}}}
    if max_value is not None:
        defaults["max"], defaults["min"] = max_value, 0
    if no_value:
        defaults["noValue"] = no_value
    panels.append({
        "type": "timeseries", "title": title, "datasource": DS, "gridPos": place(width, 8),
        "targets": [{"refId": chr(65 + i), "expr": expr, "legendFormat": legend, "datasource": DS}
                    for i, (expr, legend, _) in enumerate(targets)],
        "fieldConfig": {"defaults": defaults, "overrides": [
            {"matcher": {"id": "byName", "options": legend},
             "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": color}}]}
            for _, legend, color in targets]},
        "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
    })


ANSWERED = 'doclens_questions_total{result=~"answered|not_found"}'

FOUND = 'sum(increase(doclens_questions_total{result="answered"}[$__range]))'

# Row 1: is anyone using it?
stat("Accounts", "doclens_users", description="People who have signed up, ever")
stat("New accounts", "round(sum(increase(doclens_signups_total[$__range])))", description="Sign-ups in the selected time range")
stat("Signed in (7 days)", "doclens_signed_in_users", color=GREEN, description=(
    "People with a sign-in that hasn't expired or been signed out of. Sign-ins last 7 days and "
    "most people never click Sign out, so this means 'signed in this week', not 'on the site now'. "
    "For right now, see Active now."))
stat("Active now", "doclens_active_users", description="Did something in the app in the last 15 minutes")
stat("Active today", "doclens_daily_active_users", description="Did something in the app in the last 24 hours")
stat("Active this week", "doclens_weekly_active_users", description="Did something in the app in the last 7 days")

# Row 2: do they come back, and do they get answers?
stat("Returning users", "doclens_returning_users", color=GREEN,
     description="Used the app on 2 or more different days. The best single sign that people find it useful.")
stat("Questions", f"round(sum(increase({ANSWERED}[$__range])))",
     description="Questions the model worked on in the selected time range (not counting ones refused by the limit or errors)")
stat("Answers", f"round({FOUND})", color=GREEN,
     description="Questions that got an answer with a page and quote. The rest got 'I could not find this in the document'.")
stat("Found an answer", f"100 * {FOUND} / clamp_min(sum(increase({ANSWERED}[$__range])), 1)", "percent", GREEN,
     "Share of questions that got an answer instead of 'could not find'. It does not say whether the answer was right: "
     "a low number can mean people ask about things that aren't in their documents, or that search misses them.")
stat("Median answer", "histogram_quantile(0.5, sum by (le) (increase(doclens_answer_seconds_bucket[$__range])))", "s", decimals=1, width=3)
stat("Errors", 'round(sum(increase(doclens_questions_total{result="error"}[$__range])) + sum(increase(doclens_uploads_total{result="failed"}[$__range])))', color=RED, width=3)
stat("Up", 'up{job="doclens"}', "none", GREEN, "1 = Prometheus can reach the app", width=2)

graph("Questions per hour", [
    ('sum(increase(doclens_questions_total{result="answered"}[1h]))', "Answered", BRASS),
    ('sum(increase(doclens_questions_total{result="not_found"}[1h]))', "Not in the document", GREY),
    ('sum(increase(doclens_questions_total{result="limit"}[1h]))', "Hit the limit", INK),
    ('sum(increase(doclens_questions_total{result="error"}[1h]))', "Error", RED),
])
graph("Answer time", [
    ("histogram_quantile(0.5, sum by (le) (rate(doclens_answer_seconds_bucket[15m])))", "Median", BRASS),
    ("histogram_quantile(0.95, sum by (le) (rate(doclens_answer_seconds_bucket[15m])))", "Slowest 5%", RED),
], unit="s")
graph("Sign-ups and sign-ins per hour", [
    ("sum(increase(doclens_signups_total[1h]))", "Sign-ups", BRASS),
    ('sum(increase(doclens_logins_total{result="ok"}[1h]))', "Sign-ins", GREEN),
    ('sum(increase(doclens_logins_total{result="failed"}[1h]))', "Failed sign-ins", RED),
], width=8)
graph("Users", [
    ("doclens_active_users", "Active now (15 min)", BRASS),
    ("doclens_daily_active_users", "Active today (24 h)", GREEN),
    ("doclens_weekly_active_users", "Active this week", GREY),
    ("doclens_signed_in_users", "Signed in (7 days)", INK),
], width=8)
graph("PDFs loaded per hour", [
    ('sum(increase(doclens_uploads_total{result="ok"}[1h]))', "Loaded", BRASS),
    ('sum(increase(doclens_uploads_total{result="failed"}[1h]))', "Failed", RED),
], width=8)
graph("CPU and memory", [
    ("doclens_cpu_percent", "CPU", BRASS),
    ("100 * doclens_memory_used_bytes / doclens_memory_total_bytes", "Memory", GREY),
], unit="percent", max_value=100)
graph("GPU", [
    ("max(doclens_gpu_percent)", "GPU", BRASS),
    ("100 * max(doclens_gpu_memory_used_bytes) / max(doclens_gpu_memory_total_bytes)", "GPU memory", GREY),
], unit="percent", max_value=100, no_value="No GPU on this machine")

dashboard = {
    "uid": "doclens-lite", "title": "DocLens Lite: 72-hour run", "tags": ["doclens"],
    "time": {"from": "now-72h", "to": "now"}, "refresh": "30s", "timezone": "browser",
    "schemaVersion": 39, "editable": True, "panels": panels,
}
out = Path(__file__).resolve().parent.parent / "monitoring" / "grafana" / "dashboards" / "doclens.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"Wrote {out} with {len(panels)} panels")
