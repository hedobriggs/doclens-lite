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


def run_account(base: str, args, report: Report, run_id: str, number: int, doc_name: str, doc: dict) -> None:
    email = f"doclens-test-{run_id}-{number:02d}@example.com"
    password = secrets.token_urlsafe(12)
    tag = f"[account {number:02d}]"
    c = Client(base, args.timeout)
    status, body = c.post_json("/api/signup", {"email": email, "password": password})
    if not report.check(f"{tag} sign-up", status == 200, f"got {status} {body.get('detail', '')}"):
        return
    c.call("POST", "/api/logout")
    status, _ = c.post_json("/api/login", {"email": email, "password": password})
    if not report.check(f"{tag} sign-in", status == 200, f"got {status}"):
        return
    started = time.perf_counter()
    status, body = load_document(c, doc["load"])
    if not report.check(f"{tag} loads {doc_name}", status == 200, f"got {status} {body.get('detail', '')}"):
        return
    print(f"  {tag} document ready in {time.perf_counter() - started:.1f} s", flush=True)
    status, me = c.call("GET", "/api/me")
    allowance = me.get("questions_left", 0)
    asked = 0
    for question in doc["questions"]:
        if asked >= allowance:
            break
        started = time.perf_counter()
        status, body = c.post_json("/api/ask", {"question": question["q"]})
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
            # Wrong answers are saved with the expected one, for tuning.
            expected = question.get("expected", "")
            if question.get("page") and not question.get("not_found"):
                expected += f" [p. {question['page']}]"
            vote = {"answer_id": body.get("answer_id"), "vote": "up" if ok else "down",
                    "reason": reason or None, "expected": expected}
            rated, _ = c.post_json("/api/feedback", vote)
            if rated != 200:
                report.check(f"{tag} rating an answer works", False, f"got {rated}")
        row = {"doc": doc_name, "type": question["type"], "q": question["q"], "ok": ok, "why": why,
               "answer": answer, "pages": pages, "quotes": quotes, "seconds": round(seconds, 2),
               "account": number, "expected": question.get("expected", ""), "expected_page": question.get("page")}
        report.answer(row)
        print("RESULT " + json.dumps(row, ensure_ascii=False), flush=True)
        print(f"  {tag} {'ok  ' if ok else 'MISS'} {seconds:5.1f} s  {question['q'][:60]}", flush=True)
    if asked == allowance:
        status, _ = c.post_json("/api/ask", {"question": "One more?"})
        report.check(f"{tag} question limit ({allowance}) is enforced", status == 429, f"got {status}")


def cell(text: str, limit: int = 300) -> str:
    text = str(text).replace("|", "/").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"


def write_report(report: Report, args, base: str, started: float, documents: dict) -> str:
    lines = [f"# DocLens Lite test report", "",
             f"Server: {base}  ",
             f"Accounts: {args.accounts}, {args.parallel} at a time. Took {(time.time() - started) / 60:.1f} minutes.", "",
             "Documents:", ""] + [f"- **{name}**: {doc.get('title', doc['load'])}" for name, doc in documents.items()] + [
             "", "Scoring is strict: an answer is right only if it has the expected fact and cites the expected page. "
             "Every answer was rated in the app (thumbs up/down); wrong ones are saved with the expected answer "
             "(export: python feedback.py --tests).", ""]
    failed = [c for c in report.checks if not c[1]]
    lines += [f"## Sign-up, sign-in and limits: {len(report.checks) - len(failed)}/{len(report.checks)} passed", "",
              "| Check | Result |", "|---|---|"]
    lines += [f"| {cell(n)} | {'pass' if ok else 'FAIL: ' + cell(d)} |" for n, ok, d in report.checks] + [""]
    answers = report.answers
    if answers:
        times = sorted(a["seconds"] for a in answers)
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        lines += [f"## Answers: {sum(a['ok'] for a in answers)}/{len(answers)} correct", "",
                  f"Answer time: median {statistics.median(times):.1f} s, 95% within {p95:.1f} s, "
                  f"slowest {times[-1]:.1f} s.", "",
                  "| Kind | Correct |", "|---|---|"]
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
    parser.add_argument("--out", default="remote-test-report.md")
    args = parser.parse_args()

    base = args.url.rstrip("/")
    documents = json.loads(Path(args.questions).read_text())["documents"]
    run_id = time.strftime("%m%d%H%M")
    report = Report()
    started = time.time()

    auth_checks(base, args, report, run_id)

    print(f"\n{args.accounts} accounts, {args.parallel} at a time", flush=True)
    names = list(documents)
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        jobs = [pool.submit(run_account, base, args, report, run_id, n, names[(n - 1) % len(names)],
                            documents[names[(n - 1) % len(names)]]) for n in range(1, args.accounts + 1)]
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
