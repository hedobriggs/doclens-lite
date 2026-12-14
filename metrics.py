"""Prometheus metrics for DocLens Lite.

App metrics are updated by app.py. System metrics (CPU, memory and, when an
NVIDIA GPU is present, GPU use) are read each time Prometheus scrapes.
"""

import os
import shutil
import subprocess
import time

import psutil
from prometheus_client import REGISTRY, Counter, Gauge, Histogram, disable_created_metrics, start_http_server
from prometheus_client.core import GaugeMetricFamily

import auth
import feedback

disable_created_metrics()  # skip the extra *_created series

METRICS_PORT = int(os.getenv("METRICS_PORT", "9100"))  # 0 turns the metrics server off
ACTIVE_WINDOW = 15 * 60  # a user is "active" if they did something in the last 15 minutes

SIGNUPS = Counter("doclens_signups", "Accounts created")
# traffic = "real" for people, "test" for the accounts of scripts/remote_test.py,
# so Grafana can show either one (or both) without mixing them up.
LOGINS = Counter("doclens_logins", "Sign-in attempts", ["result", "traffic"])  # ok / failed
UPLOADS = Counter("doclens_uploads", "PDFs loaded",
                  ["result", "traffic"])  # ok / rejected (not a readable PDF) / failed (model unreachable)
QUESTIONS = Counter("doclens_questions", "Questions asked",
                    ["result", "traffic"])  # answered / not_found / limit / error
ANSWER_SECONDS = Histogram(
    "doclens_answer_seconds",
    "Time from question to answer",
    ["traffic"],
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300),
)
SERVER_ERRORS = Counter("doclens_server_errors", "Requests that failed on the server (HTTP 5xx)")
USERS = Gauge("doclens_users", "Accounts in the database")
ACTIVE_USERS = Gauge("doclens_active_users", "Users active in the last 15 minutes")
SIGNED_IN = Gauge("doclens_signed_in_users", "Users with an unexpired sign-in (sessions last 7 days)")
DAILY_ACTIVE = Gauge("doclens_daily_active_users", "Users active in the last 24 hours")
WEEKLY_ACTIVE = Gauge("doclens_weekly_active_users", "Users active in the last 7 days")
RETURNING = Gauge("doclens_returning_users", "Users who used the app on 2 or more different days")

# Create every label up front so dashboards show 0 instead of "no data".
for traffic in ("real", "test"):
    for result in ("ok", "failed"):
        LOGINS.labels(result, traffic)
    for result in ("ok", "rejected", "failed"):
        UPLOADS.labels(result, traffic)
    for result in ("answered", "not_found", "limit", "error"):
        QUESTIONS.labels(result, traffic)
    ANSWER_SECONDS.labels(traffic)


def traffic(user_id: int | None = None, email: str = "") -> str:
    """"test" for scripts/remote_test.py's accounts, "real" for everyone else."""
    if email:
        return "test" if auth.is_test_email(email.strip()) else "real"
    return "test" if user_id is not None and auth.is_test_user(user_id) else "real"

last_seen: dict[int, float] = {}


def seen(user_id: int) -> None:
    auth.record_activity(user_id)
    if not auth.is_test_user(user_id):  # test accounts don't count as current users
        last_seen[user_id] = time.time()


def active_users() -> int:
    cutoff = time.time() - ACTIVE_WINDOW
    return sum(1 for t in last_seen.values() if t > cutoff)


class FeedbackCollector:
    """Thumbs up/down totals, read from the database on every scrape (votes can change)."""

    def collect(self):
        counts = feedback.counts()
        yield GaugeMetricFamily("doclens_saved_answers", "Answers saved (rated or not)", value=counts["answers"])
        votes = GaugeMetricFamily("doclens_feedback_votes", "Answers marked right (up) or wrong (down)", labels=["vote"])
        for vote, n in counts["votes"].items():
            votes.add_metric([vote], n)
        yield votes
        reasons = GaugeMetricFamily("doclens_feedback_reasons", "Why answers were marked wrong", labels=["reason"])
        for reason, n in counts["reasons"].items():
            reasons.add_metric([reason], n)
        yield reasons
        yield GaugeMetricFamily("doclens_answers_to_review",
                                "Thumbs-downs from real people nobody has approved or dismissed yet (see /review)",
                                value=feedback.to_review_count())
        # The same for the test accounts of scripts/remote_test.py, kept apart from real people.
        tests = feedback.counts(tests=True)
        test_votes = GaugeMetricFamily("doclens_test_feedback_votes",
                                       "Test answers marked right (up) or wrong (down) by scripts/remote_test.py",
                                       labels=["vote"])
        for vote, n in tests["votes"].items():
            test_votes.add_metric([vote], n)
        yield test_votes


class SystemCollector:
    """CPU, memory and GPU, read fresh on every scrape."""

    def collect(self):
        yield GaugeMetricFamily("doclens_cpu_percent", "Machine CPU use", value=psutil.cpu_percent())
        memory = psutil.virtual_memory()
        yield GaugeMetricFamily("doclens_memory_used_bytes", "Machine memory in use", value=memory.used)
        yield GaugeMetricFamily("doclens_memory_total_bytes", "Machine memory", value=memory.total)
        yield from self.gpu()

    def gpu(self):
        if not shutil.which("nvidia-smi"):
            return
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout
        except (subprocess.SubprocessError, OSError):
            return
        util = GaugeMetricFamily("doclens_gpu_percent", "GPU use", labels=["gpu"])
        used = GaugeMetricFamily("doclens_gpu_memory_used_bytes", "GPU memory in use", labels=["gpu"])
        total = GaugeMetricFamily("doclens_gpu_memory_total_bytes", "GPU memory", labels=["gpu"])
        for index, line in enumerate(out.strip().splitlines()):
            u, m_used, m_total = (float(x) for x in line.split(","))
            util.add_metric([str(index)], u)
            used.add_metric([str(index)], m_used * 1024 * 1024)
            total.add_metric([str(index)], m_total * 1024 * 1024)
        yield from (util, used, total)


def start() -> None:
    USERS.set_function(auth.user_count)
    ACTIVE_USERS.set_function(active_users)
    SIGNED_IN.set_function(auth.signed_in_count)
    DAILY_ACTIVE.set_function(lambda: auth.active_since(86400))
    WEEKLY_ACTIVE.set_function(lambda: auth.active_since(7 * 86400))
    RETURNING.set_function(auth.returning_count)
    if METRICS_PORT:
        REGISTRY.register(SystemCollector())
        REGISTRY.register(FeedbackCollector())
        start_http_server(METRICS_PORT)
