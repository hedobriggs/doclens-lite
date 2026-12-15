"""Writes monitoring/grafana/dashboards/doclens.json, the Grafana dashboard (last 72 hours by default).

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


def stat(title, expr, unit="short", color=BRASS, description="", decimals=0, width=4, no_value=None):
    defaults = {"unit": unit, "decimals": decimals, "color": {"mode": "fixed", "fixedColor": color}}
    if no_value:
        defaults["noValue"] = no_value
    panels.append({
        "type": "stat", "title": title, "description": description, "datasource": DS,
        "gridPos": place(width, 4),
        "targets": [{"refId": "A", "expr": expr, "datasource": DS}],
        "fieldConfig": {"defaults": defaults},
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


# The "Traffic" drop-down at the top: real people (default), the automated test
# (scripts/remote_test.py), or both. Account and rating panels always leave tests out.
T = 'traffic=~"$traffic"'
ANSWERED = f'doclens_questions_total{{result=~"answered|not_found",{T}}}'

FOUND = f'sum(increase(doclens_questions_total{{result="answered",{T}}}[$__range]))'

# Row 1: is anyone using it?
stat("Accounts", "doclens_users", description="People who have signed up, ever (test accounts left out)")
stat("New accounts", "round(sum(increase(doclens_signups_total[$__range])))", description="Sign-ups in the selected time range")
stat("Signed in (7 days)", "doclens_signed_in_users", color=GREEN, description=(
    "People with a sign-in that hasn't expired or been signed out of. Sign-ins last 7 days and "
    "most people never click Sign out, so this means 'signed in this week', not 'on the site now'. "
    "For right now, see Current users."))
stat("Current users", "doclens_active_users", description="People who used the app in the last 15 minutes")
stat("Returning users", "doclens_returning_users", color=GREEN,
     description="Used the app on 2 or more different days. The best single sign that people find it useful.")
stat("Questions", f"round(sum(increase({ANSWERED}[$__range])))",
     description="Questions the model worked on in the selected time range (not counting ones refused by the limit or errors)")

# Row 2: do they get answers, and is it healthy?
stat("Found an answer", f"100 * {FOUND} / clamp_min(sum(increase({ANSWERED}[$__range])), 1)", "percent", GREEN,
     "Share of questions that got an answer with a page and quote instead of 'could not find'. It does not say whether "
     "the answer was right: a low number can mean people ask about things that aren't in their documents, or that search misses them.",
     width=6)
stat("Median answer time", f"histogram_quantile(0.5, sum by (le) (increase(doclens_answer_seconds_bucket{{{T}}}[$__range])))", "s", decimals=1, width=6)
stat("Errors", 'round(sum(increase(doclens_server_errors_total[$__range])))', color=RED, width=6,
     description="Requests that failed on the server (HTTP 5xx), for example the model not responding or a crash. "
     "Things people get wrong, like a wrong password or a file that isn't a PDF, are not errors. Real and test traffic together.")
stat("App up", 'up{job="doclens"}', "none", GREEN, "1 = Prometheus can reach the app", width=6)

# Row 3: were the answers right? (people's thumbs up/down under each answer)
VOTES = 'sum(doclens_feedback_votes)'
stat("Marked correct", f'100 * sum(doclens_feedback_votes{{vote="up"}}) / {VOTES} and on() {VOTES} > 0', "percent", GREEN,
     "Of the answers people rated, the share they marked right. Only some people rate, and unhappy people "
     "rate more often, so read it as a trend, not an exact accuracy. Marked wrong is 100% minus this. "
     "Test accounts (scripts/remote_test.py) are left out.", width=4, no_value="No ratings yet")
stat("Answers rated", f"{VOTES}", description="How many answers people marked right or wrong, ever. "
     "Under about 30, the % marked correct can swing a lot.", width=4)
stat("Share rated", f"100 * {VOTES} / clamp_min(sum(doclens_saved_answers), 1)", "percent",
     description="Rated answers as a share of all answers given", width=4)
stat("To review", "doclens_answers_to_review", color=RED, width=4,
     description="Thumbs-downs nobody has approved or dismissed yet. Review them at /review "
     "(sign in with an email in ADMIN_EMAILS). A daily Telegram or email reminder goes out while this is above 0.")
panels.append({
    "type": "bargauge", "title": "Why answers were marked wrong", "datasource": DS, "gridPos": place(8, 4),
    "description": "Wrong answer / It's in the document (search missed it) / Incomplete / Wrong page / "
                   "No reason given (ratings from before a reason was required). "
                   "Export the list with: python feedback.py",
    "targets": [{"refId": "A", "expr": "doclens_feedback_reasons", "legendFormat": "{{reason}}",
                 "instant": True, "datasource": DS}],
    "fieldConfig": {"defaults": {"unit": "short", "decimals": 0, "min": 0,
                                 "color": {"mode": "fixed", "fixedColor": RED}},
                    "overrides": [
                        {"matcher": {"id": "byName", "options": key},
                         "properties": [{"id": "displayName", "value": label}]}
                        for key, label in (("wrong", "Wrong answer"), ("missed", "It's in the document"),
                                           ("incomplete", "Incomplete"), ("page", "Wrong page"),
                                           ("none", "No reason given"))]},
    "options": {"orientation": "vertical", "displayMode": "basic", "showUnfilled": True,
                "reduceOptions": {"calcs": ["lastNotNull"]}},
})

# Automated test runs (scripts/remote_test.py rates its own answers against the
# expected ones). Kept apart from what real people said above.
TEST_VOTES = "sum(doclens_test_feedback_votes)"
stat("Test accuracy", f'100 * sum(doclens_test_feedback_votes{{vote="up"}}) / {TEST_VOTES} and on() {TEST_VOTES} > 0',
     "percent", GREEN, "Answers from the automated test (scripts/remote_test.py) that matched the expected "
     "answer and page. Export them with: python feedback.py --tests", width=8, no_value="No test run yet")
stat("Test answers checked", TEST_VOTES, description="Answers the automated test has rated, kept until "
     "you run: python auth.py delete-test-accounts", width=8)
stat("Test answers wrong", f'sum(doclens_test_feedback_votes{{vote="down"}})', color=RED,
     description="Each one is saved with the expected answer: python feedback.py --tests", width=8)

graph("Questions per hour", [
    (f'sum(increase(doclens_questions_total{{result="answered",{T}}}[1h]))', "Answered", BRASS),
    (f'sum(increase(doclens_questions_total{{result="not_found",{T}}}[1h]))', "Not in the document", GREY),
    (f'sum(increase(doclens_questions_total{{result="limit",{T}}}[1h]))', "Hit the limit", INK),
    (f'sum(increase(doclens_questions_total{{result="error",{T}}}[1h]))', "Model not responding", RED),
])
graph("Answer time", [
    (f"histogram_quantile(0.5, sum by (le) (rate(doclens_answer_seconds_bucket{{{T}}}[15m])))", "Median", BRASS),
    (f"histogram_quantile(0.95, sum by (le) (rate(doclens_answer_seconds_bucket{{{T}}}[15m])))", "Slowest 5%", RED),
], unit="s")
graph("Sign-ups and sign-ins per hour", [
    ("sum(increase(doclens_signups_total[1h]))", "Sign-ups", BRASS),
    (f'sum(increase(doclens_logins_total{{result="ok",{T}}}[1h]))', "Sign-ins", GREEN),
    (f'sum(increase(doclens_logins_total{{result="failed",{T}}}[1h]))', "Wrong passwords", RED),
], width=8)
graph("Users", [
    ("doclens_active_users", "Current users (15 min)", BRASS),
    ("doclens_signed_in_users", "Signed in (7 days)", GREEN),
], width=8)
graph("PDFs loaded per hour", [
    (f'sum(increase(doclens_uploads_total{{result="ok",{T}}}[1h]))', "Loaded", BRASS),
    (f'sum(increase(doclens_uploads_total{{result="rejected",{T}}}[1h]))', "Not a readable PDF", GREY),
    (f'sum(increase(doclens_uploads_total{{result="failed",{T}}}[1h]))', "Model not responding", RED),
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
    "uid": "doclens-lite", "title": "DocLens Lite", "tags": ["doclens"],
    "templating": {"list": [{
        "name": "traffic", "label": "Traffic", "type": "custom", "query": "real,test",
        "current": {"text": "real", "value": "real"}, "includeAll": True, "allValue": ".*",
        "options": [{"text": "All", "value": "$__all", "selected": False},
                    {"text": "real", "value": "real", "selected": True},
                    {"text": "test", "value": "test", "selected": False}],
        "description": "real = people; test = the automated test (scripts/remote_test.py)",
    }]},
    "time": {"from": "now-72h", "to": "now"}, "refresh": "30s", "timezone": "browser",
    "schemaVersion": 39, "editable": True, "panels": panels,
}
out = Path(__file__).resolve().parent.parent / "monitoring" / "grafana" / "dashboards" / "doclens.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"Wrote {out} with {len(panels)} panels")
