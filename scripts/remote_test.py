"""Tests a running DocLens Lite (for example your RunPod URL) like real users would.

It makes test accounts, checks sign-up and sign-in (including things that must
fail), loads a document for each account and asks it 15 questions: 5 plain
ones, 5 that need a little thinking and 5 edge cases. Several accounts run at
the same time, so you also see how fast answers come back under load.

    python3 scripts/remote_test.py https://abc123-8000.proxy.runpod.net
    python3 scripts/remote_test.py URL --accounts 10 --parallel 5

Needs nothing but Python 3.9+. Test accounts are called
doclens-test-...@example.com. Grafana leaves them out of its user numbers, and
you can delete them afterwards on the server with:

    python auth.py delete-test-accounts

Each account uses up its questions (QUESTIONS_PER_USER, 15 by default). Every
answer is checked strictly (the expected fact and page) and rated in the app
with thumbs up or down; wrong ones are saved with the expected answer. Grafana
shows these as Test accuracy, apart from real people's ratings. The report is
printed and saved to remote-test-report.md (and every answer to .json).
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import random
import re
import secrets
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOT_FOUND_WORDS = re.compile(r"could not find|doesn't mention|does not mention|doesn't say|not mentioned", re.I)


class Client:
    """One browser: keeps its own sign-in cookie."""

    def __init__(self, base: str, timeout: float) -> None:
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, data: bytes | None = None, content_type: str | None = None):
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("User-Agent", "doclens-lite-remote-test")
        if content_type:
            request.add_header("Content-Type", content_type)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            body = error.read()
            try:
                return error.code, json.loads(body)
            except ValueError:
                return error.code, {"detail": body[:200].decode(errors="replace")}

    def post_json(self, path: str, payload: dict):
        return self.call("POST", path, json.dumps(payload).encode(), "application/json")

    def upload(self, filename: str, data: bytes, mime: str):
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        return self.call("POST", "/api/upload", body, f"multipart/form-data; boundary={boundary}")


class Report:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.checks: list[tuple[str, bool, str]] = []
        self.answers: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        with self.lock:
            self.checks.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{'  (' + detail + ')' if detail and not ok else ''}", flush=True)
        return ok

    def answer(self, row: dict) -> None:
        with self.lock:
            self.answers.append(row)


def contains(text: str, term: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", text.lower()) is not None


def judge(question: dict, answer: str, pages: list[int]) -> tuple[bool, str, str]:
    """Whether an answer is right, why not, and the app's reason for a thumbs down
    (wrong / missed / incomplete). Strict: the right fact AND the right page."""
    not_found = not pages or bool(NOT_FOUND_WORDS.search(answer))
    for term in question.get("none", []):
        if contains(answer, term):
            return False, f"says '{term}'", "wrong"
    if question.get("not_found"):
        return (True, "", "") if not_found else (False, "should say it isn't in the document", "wrong")
    if not_found:
        if question.get("not_found_ok"):
            return True, "", ""
        return False, "said it couldn't find it", "missed"
    if question.get("any") and not any(contains(answer, t) for t in question["any"]):
        return False, "wrong fact", "wrong"
    if question.get("page") and question["page"] not in pages:
        return False, f"right fact, wrong page (cited p. {', '.join(map(str, pages))})", "incomplete"
    return True, "", ""


def load_document(client: Client, spec: str):
    if spec == "sample":
        return client.call("POST", "/api/sample")
    path = ROOT / spec
    return client.upload(path.name, path.read_bytes(), "application/pdf")


def auth_checks(base: str, args, report: Report, run_id: str) -> None:
    """Things that must work, and things that must be refused."""
    print("\nSign-up and sign-in checks", flush=True)
    email = f"doclens-test-{run_id}-checks@example.com"
    password = secrets.token_urlsafe(12)
    c = Client(base, args.timeout)

    status, _ = c.call("GET", "/api/me")
    report.check("Signed-out visitor can't see an account", status == 401, f"got {status}")
    status, _ = c.post_json("/api/signup", {"email": "not-an-email", "password": password})
    report.check("Sign-up with a bad email is refused", status == 400, f"got {status}")
    status, _ = c.post_json("/api/signup", {"email": email, "password": "short"})
    report.check("Sign-up with a short password is refused", status == 400, f"got {status}")
    status, body = c.post_json("/api/signup", {"email": email, "password": password})
    if not report.check("Sign-up works", status == 200, f"got {status} {body.get('detail', '')}"):
        return
    status, me = c.call("GET", "/api/me")
    report.check("New account is signed in", status == 200 and me.get("email") == email, f"got {status}")
    report.check("New account has its full question allowance", me.get("questions_left", 0) > 0,
                 f"{me.get('questions_left')} left")
    status, _ = Client(base, args.timeout).post_json("/api/signup", {"email": email, "password": password})
    report.check("Signing up twice with one email is refused", status == 400, f"got {status}")
    status, _ = Client(base, args.timeout).post_json("/api/login", {"email": email, "password": password + "x"})
    report.check("Wrong password is refused", status == 401, f"got {status}")
    status, _ = Client(base, args.timeout).post_json("/api/login", {"email": email.upper(), "password": password})
    report.check("Sign-in works (email in capitals too)", status == 200, f"got {status}")
    status, _ = c.post_json("/api/ask", {"question": "What is this?"})
    report.check("Asking before loading a document is refused", status == 400, f"got {status}")
    status, _ = c.upload("notes.txt", b"just text", "text/plain")
    report.check("Uploading a non-PDF file is refused", status == 400, f"got {status}")
    status, _ = c.upload("broken.pdf", b"this is not really a pdf", "application/pdf")
    report.check("Uploading a broken PDF is refused", status == 400, f"got {status}")
    status, _ = c.call("POST", "/api/sample")
    report.check("Sample document loads", status == 200, f"got {status}")
    status, _ = c.post_json("/api/ask", {"question": "   "})
    report.check("An empty question is refused", status == 400, f"got {status}")
    status, body = c.post_json("/api/ask", {"question": "How much is the deposit?"})
    report.check("A question gets an answer", status == 200 and bool(body.get("answer")), f"got {status}")
    answer_id = body.get("answer_id")
    other = Client(base, args.timeout)
    other.post_json("/api/signup", {"email": f"doclens-test-{run_id}-other@example.com", "password": password})
    status, _ = other.post_json("/api/feedback", {"answer_id": answer_id, "vote": "down", "reason": "wrong"})
    report.check("Nobody can rate someone else's answer", status == 404, f"got {status}")
    status, _ = c.post_json("/api/feedback", {"answer_id": answer_id, "vote": "sideways"})
    report.check("A made-up rating is refused", status == 400, f"got {status}")
    status, _ = c.call("POST", "/api/logout")
    status, _ = c.call("GET", "/api/me")
    report.check("Sign out works", status == 401, f"got {status}")


IN_FLIGHT = [0]
IN_FLIGHT_LOCK = threading.Lock()


def plan_for(documents: dict, number: int, args) -> list[tuple[str, dict, dict]]:
    """The questions one account asks, as (document name, document, question).

    With --mix (the default) each account gets its own random draw from the
    whole bank: an equal share of valid, smart and edge questions across both
    documents, asked one document at a time (loading the other when it switches).
    Without it, account N asks every question of one document in order."""
    names = list(documents)
    if not args.mix:
        name = names[(number - 1) % len(names)]
        return [(name, documents[name], q) for q in documents[name]["questions"]]
    rng = random.Random(f"{args.seed}-{number}")
    bank = [(name, documents[name], q) for name in names for q in documents[name]["questions"]]
    per_type = max(1, args.per_account // 3)
    picked = []
    for kind in ("valid", "smart", "edge"):
        pool = [item for item in bank if item[2]["type"] == kind]
        picked += rng.sample(pool, min(per_type, len(pool)))
    rng.shuffle(picked)
    order = {name: rng.random() for name in names}
    return sorted(picked, key=lambda item: order[item[0]])  # group by document, stable inside


def run_account(base: str, args, report: Report, run_id: str, number: int, plan: list) -> None:
    email = f"doclens-test-{run_id}-{number:02d}@example.com"
    password = secrets.token_urlsafe(12)
    tag = f"[account {number:02d}]"
    c = Client(base, args.timeout)
    # Every account goes through the same sign-up and sign-in edge cases a real
    # person could hit, before and after the account exists.
    status, _ = c.call("GET", "/api/me")
    report.check(f"{tag} signed out: no account visible", status == 401, f"got {status}")
    status, _ = c.post_json("/api/signup", {"email": f"doclens-test-{run_id}-{number:02d}", "password": password})
    report.check(f"{tag} bad email refused", status == 400, f"got {status}")
    status, _ = c.post_json("/api/signup", {"email": email, "password": "short"})
    report.check(f"{tag} short password refused", status == 400, f"got {status}")
    status, body = c.post_json("/api/signup", {"email": email, "password": password})
    if not report.check(f"{tag} sign-up", status == 200, f"got {status} {body.get('detail', '')}"):
        return
    status, _ = Client(base, args.timeout).post_json("/api/signup", {"email": email, "password": password})
    report.check(f"{tag} second sign-up with same email refused", status == 400, f"got {status}")
    c.call("POST", "/api/logout")
    status, _ = c.call("GET", "/api/me")
    report.check(f"{tag} sign-out", status == 401, f"got {status}")
    status, _ = c.post_json("/api/login", {"email": email, "password": password + "x"})
    report.check(f"{tag} wrong password refused", status == 401, f"got {status}")
    status, _ = c.post_json("/api/login", {"email": email.upper(), "password": password})
    if not report.check(f"{tag} sign-in", status == 200, f"got {status}"):
        return
    status, _ = c.post_json("/api/ask", {"question": "What is this?"})
    report.check(f"{tag} question before a document refused", status == 400, f"got {status}")
    status, _ = c.upload("notes.txt", b"just text", "text/plain")
    report.check(f"{tag} non-PDF upload refused", status == 400, f"got {status}")
    status, _ = c.upload("broken.pdf", b"this is not really a pdf", "application/pdf")
    report.check(f"{tag} broken PDF refused", status == 400, f"got {status}")
    status, me = c.call("GET", "/api/me")
    allowance = me.get("questions_left", 0)
    asked = 0
    loaded = None
    for doc_name, doc, question in plan:
        if asked >= allowance:
            break
        if doc_name != loaded:
            started = time.perf_counter()
            status, body = load_document(c, doc["load"])
            if not report.check(f"{tag} loads {doc_name}", status == 200, f"got {status} {body.get('detail', '')}"):
                return
            print(f"  {tag} {doc_name} ready in {time.perf_counter() - started:.1f} s", flush=True)
            if loaded is None:
                status, _ = c.post_json("/api/ask", {"question": "   "})
                report.check(f"{tag} empty question refused", status == 400, f"got {status}")
            loaded = doc_name
        with IN_FLIGHT_LOCK:
            IN_FLIGHT[0] += 1
            busy = IN_FLIGHT[0]
        started = time.perf_counter()
        try:
            status, body = c.post_json("/api/ask", {"question": question["q"]})
        finally:
            with IN_FLIGHT_LOCK:
                IN_FLIGHT[0] -= 1
        seconds = time.perf_counter() - started
        asked += 1
        quotes = []
        if status != 200:
            ok, why, reason, answer, pages = False, f"error {status}: {body.get('detail', '')}", "", "", []
        else:
            answer, pages = body.get("answer", ""), body.get("pages", [])
            quotes = [f"p. {q['page']}: {q['text']}" for q in body.get("sources", [])]
            ok, why, reason = judge(question, answer, pages)
            # Rate the answer in the app, like a person pressing thumbs up or down.
            # Wrong answers are saved with the expected answer and what was wrong.
            expected = question.get("expected", "")
            if question.get("page") and not question.get("not_found"):
                expected += f" [p. {question['page']}]"
            if not ok:
                expected += f". Problem: {why}"
            vote = {"answer_id": body.get("answer_id"), "vote": "up" if ok else "down",
                    "reason": reason or None, "expected": expected}
            rated, _ = c.post_json("/api/feedback", vote)
            if rated != 200:
                report.check(f"{tag} rating an answer works", False, f"got {rated}")
        row = {"doc": doc_name, "type": question["type"], "q": question["q"], "ok": ok, "why": why,
               "reason": reason, "answer": answer, "pages": pages, "quotes": quotes, "seconds": round(seconds, 2),
               "busy": busy, "account": number, "expected": question.get("expected", ""),
               "expected_page": question.get("page")}
        report.answer(row)
        print("RESULT " + json.dumps(row, ensure_ascii=False), flush=True)
        print(f"  {tag} {'ok  ' if ok else 'MISS'} {seconds:5.1f} s  ({busy} asking)  {question['q'][:60]}", flush=True)
    # Check the limit using the server's own count: a question that failed with an
    # error isn't counted against the account, so it may have one left.
    status, me = c.call("GET", "/api/me")
    if status == 200 and me.get("questions_left") == 0:
        status, _ = c.post_json("/api/ask", {"question": "One more?"})
        report.check(f"{tag} question limit ({allowance}) is enforced", status == 429, f"got {status}")


def cell(text: str, limit: int = 300) -> str:
    text = str(text).replace("|", "/").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def write_report(report: Report, args, base: str, started: float, documents: dict) -> str:
    lines = [f"# DocLens Lite test report", "",
             f"Server: {base}  ",
             f"Accounts: {args.accounts}, " + (f"ramped up to {args.ramp} at once" if args.ramp else f"{args.parallel} at a time")
             + f", {'a random mix of' if args.mix else ''} {args.per_account} questions each. "
             f"Took {(time.time() - started) / 60:.1f} minutes.", "",
             "Documents:", ""] + [f"- **{name}**: {doc.get('title', doc['load'])}" for name, doc in documents.items()] + [
             "", "Scoring is strict: an answer is right only if it has the expected fact and cites the expected page. "
             "Every answer was rated in the app (thumbs up/down); wrong ones are saved with the expected answer "
             "(export: python feedback.py --tests).", ""]
    failed = [c for c in report.checks if not c[1]]
    lines += [f"## Sign-up, sign-in and limits: {len(report.checks) - len(failed)}/{len(report.checks)} passed", "",
              "Every account ran the same checks; each row shows how many accounts passed it.", "",
              "| Check | Passed |", "|---|---|"]
    grouped: dict[str, list[bool]] = {}
    for name, ok, _ in report.checks:
        grouped.setdefault(re.sub(r"^\[account \d+\] ", "", name), []).append(ok)
    lines += [f"| {cell(n)} | {sum(oks)}/{len(oks)} |" for n, oks in grouped.items()] + [""]
    if failed:
        lines += ["Failures:", ""] + [f"- {cell(n)}: {cell(d)}" for n, _, d in failed] + [""]
    answers = report.answers
    if answers:
        times = sorted(a["seconds"] for a in answers)
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        lines += [f"## Answers: {sum(a['ok'] for a in answers)}/{len(answers)} correct", "",
                  f"Answer time: median {statistics.median(times):.1f} s, 95% within {p95:.1f} s, "
                  f"slowest {times[-1]:.1f} s.", "",
                  "### Speed by how many people were asking at once", "",
                  "| Asking at once | Answers | Median s | 95% within s | Slowest s |", "|---|---|---|---|---|"]
        for low, high in ((1, 5), (6, 10), (11, 20), (21, 40), (41, 10_000)):
            band = sorted(a["seconds"] for a in answers if low <= a.get("busy", 1) <= high)
            if band:
                lines.append(f"| {low}–{high if high < 10_000 else "more"} | {len(band)} | {statistics.median(band):.1f} | "
                             f"{band[min(len(band) - 1, int(len(band) * 0.95))]:.1f} | {band[-1]:.1f} |")
        wrong = [a for a in answers if not a["ok"]]
        if wrong:
            lines += ["", "### Why answers were marked wrong", "", "| Reason | Answers |", "|---|---|"]
            for reason, label in (("wrong", "Wrong answer"), ("missed", "In the document but not found"),
                                  ("incomplete", "Right fact, wrong page"), ("", "Error from the app")):
                n = sum(1 for a in wrong if a.get("reason", "") == reason)
                if n:
                    lines.append(f"| {label} | {n} |")
        lines += ["", "| Kind | Correct |", "|---|---|"]
        for kind in ("valid", "smart", "edge"):
            rows = [a for a in answers if a["type"] == kind]
            if rows:
                lines.append(f"| {kind} | {sum(a['ok'] for a in rows)}/{len(rows)} ({100 * sum(a['ok'] for a in rows) // len(rows)}%) |")
        lines += ["", "### Each question (same question, several accounts)", "",
                  "| Document | Kind | Question | Expected | Correct | Avg s | Example of a miss |",
                  "|---|---|---|---|---|---|---|"]
        seen = {}
        for a in answers:
            seen.setdefault((a["doc"], a["type"], a["q"]), []).append(a)
        order = {"valid": 0, "smart": 1, "edge": 2}
        for (doc, kind, q), rows in sorted(seen.items(), key=lambda item: (item[0][0], order.get(item[0][1], 9))):
            miss = next((r for r in rows if not r["ok"]), None)
            example = cell(f"{miss['why']}: “{miss['answer']}”", 160) if miss else ""
            expected = rows[0]["expected"] + (f" (p. {rows[0]['expected_page']})" if rows[0]["expected_page"] else "")
            lines.append(f"| {doc} | {kind} | {cell(q)} | {cell(expected)} | {sum(r['ok'] for r in rows)}/{len(rows)} | "
                         f"{statistics.mean(r['seconds'] for r in rows):.1f} | {example} |")
        lines += ["", "### Every answer", "",
                  "| # | Account | Document | Question | App's answer | Cited | Verdict | Seconds |",
                  "|---|---|---|---|---|---|---|---|"]
        for n, a in enumerate(sorted(answers, key=lambda a: (a["account"], a["doc"])), start=1):
            verdict = "right" if a["ok"] else "WRONG: " + a["why"]
            cited = ", ".join(f"p. {p}" for p in a["pages"]) or "none"
            lines.append(f"| {n} | {a['account']:02d} | {a['doc']} | {cell(a['q'])} | {cell(a['answer'])} | {cited} | "
                         f"{cell(verdict)} | {a['seconds']:.1f} |")
    lines += ["", "Test accounts are doclens-test-…@example.com. Delete them on the server with "
              "`python auth.py delete-test-accounts` (RunPod: `cd /app && DB_PATH=/workspace/doclens/doclens.db "
              "/venv/bin/python auth.py delete-test-accounts`)."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url", help="the app's address, e.g. https://abc123-8000.proxy.runpod.net")
    parser.add_argument("--accounts", type=int, default=10, help="test accounts to make (default 10)")
    parser.add_argument("--parallel", type=int, default=5, help="accounts asking at the same time (default 5)")
    parser.add_argument("--questions", default=str(ROOT / "tests" / "remote" / "questions.json"))
    parser.add_argument("--timeout", type=float, default=300, help="seconds to wait for one answer")
    parser.add_argument("--ramp", default="", help="start accounts in waves, e.g. 5,10,20 (overrides --parallel)")
    parser.add_argument("--ramp-seconds", type=float, default=45, help="seconds between waves (default 45)")
    parser.add_argument("--per-account", type=int, default=15, help="questions per account (default 15)")
    parser.add_argument("--no-mix", dest="mix", action="store_false",
                        help="ask every question of one document in order instead of a random mix")
    parser.add_argument("--seed", default=time.strftime("%Y%m%d"), help="random seed for the question mix")
    parser.add_argument("--out", default="remote-test-report.md")
    args = parser.parse_args()

    base = args.url.rstrip("/")
    documents = json.loads(Path(args.questions).read_text())["documents"]
    run_id = time.strftime("%m%d%H%M")
    report = Report()
    started = time.time()

    auth_checks(base, args, report, run_id)

    plans = {n: plan_for(documents, n, args) for n in range(1, args.accounts + 1)}
    if args.ramp:
        # Start accounts in waves (e.g. 5, then up to 10, then up to 20 at once),
        # so the report shows how answer times change as more people ask.
        steps = [int(x) for x in args.ramp.split(",")]
        print(f"\n{args.accounts} accounts, ramping up to {', '.join(map(str, steps))} at once, "
              f"{args.ramp_seconds:.0f} s apart", flush=True)
        threads, started_count = [], 0
        for step, size in enumerate(steps):
            if step:
                time.sleep(args.ramp_seconds)
            while started_count < min(size, args.accounts):
                started_count += 1
                thread = threading.Thread(target=run_account,
                                          args=(base, args, report, run_id, started_count, plans[started_count]))
                thread.start()
                threads.append(thread)
        for thread in threads:
            thread.join()
    else:
        print(f"\n{args.accounts} accounts, {args.parallel} at a time", flush=True)
        with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
            jobs = [pool.submit(run_account, base, args, report, run_id, n, plans[n])
                    for n in range(1, args.accounts + 1)]
            for job in jobs:
                job.result()

    text = write_report(report, args, base, started, documents)
    Path(args.out).write_text(text)
    Path(args.out).with_suffix(".json").write_text(json.dumps(
        {"checks": [{"check": n, "ok": ok, "detail": d} for n, ok, d in report.checks],
         "answers": report.answers}, indent=1, ensure_ascii=False))
    print("\n" + text)
    print(f"Saved to {args.out}")
    return 1 if any(not ok for _, ok, _ in report.checks) else 0


if __name__ == "__main__":
    sys.exit(main())
