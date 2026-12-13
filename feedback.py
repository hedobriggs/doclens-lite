"""Answer feedback: every answer is saved, and people can mark it right or wrong.

What is saved: the question, the answer, the cited pages and the quotes shown
under the answer. The document itself is never saved.

Export the thumbs-down list (or everything) as CSV, for tuning:
    python feedback.py            # thumbs down only
    python feedback.py --all      # every answer, rated or not
    python feedback.py --tests    # answers rated by scripts/remote_test.py, with the expected answer

Real people's answers and the test accounts' answers are always kept apart.
"""

import csv
import json
import sys
import time

import auth

VOTES = ("up", "down")
REASONS = {
    "wrong": "The answer is wrong",
    "missed": "It's in the document but wasn't found",
    "incomplete": "The answer is incomplete",
}


def init_db() -> None:
    with auth.db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS answers (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                document TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                pages TEXT NOT NULL,      -- JSON list of cited pages
                sources TEXT NOT NULL,    -- JSON list of {page, text} quotes shown
                found INTEGER NOT NULL,   -- 0 when the answer was "could not find"
                created_at REAL NOT NULL,
                vote TEXT,                -- up / down / NULL (not rated)
                reason TEXT,              -- for down: wrong / missed / incomplete
                voted_at REAL,
                expected TEXT             -- the right answer, when a test (or reviewer) gave one
            )"""
        )
        columns = {row[1] for row in conn.execute("PRAGMA table_info(answers)")}
        if "expected" not in columns:  # databases made before this column existed
            conn.execute("ALTER TABLE answers ADD COLUMN expected TEXT")


def save_answer(user_id: int, document: str, question: str, answer: str,
                pages: list[int], sources: list[dict], found: bool) -> int:
    with auth.db() as conn:
        cursor = conn.execute(
            """INSERT INTO answers (user_id, document, question, answer, pages, sources, found, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, document, question, answer, json.dumps(pages), json.dumps(sources), int(found), time.time()),
        )
        return cursor.lastrowid


def vote(user_id: int, answer_id: int, value: str, reason: str | None, expected: str | None = None) -> bool:
    """Records (or changes) a vote on one of the user's own answers. False if not theirs."""
    if value != "down":
        reason = None
    with auth.db() as conn:
        cursor = conn.execute(
            "UPDATE answers SET vote = ?, reason = ?, voted_at = ?, expected = ? WHERE id = ? AND user_id = ?",
            (value, reason, time.time(), (expected or "").strip()[:1000] or None, answer_id, user_id),
        )
        return cursor.rowcount == 1


def counts(tests: bool = False) -> dict:
    """Totals for the dashboard: votes, and thumbs-down reasons.

    tests=False counts real people only; tests=True only the test accounts."""
    who = auth.REAL_USERS if not tests else f"NOT ({auth.REAL_USERS})"
    with auth.db() as conn:
        votes = dict(conn.execute(
            f"SELECT vote, COUNT(*) FROM answers WHERE vote IS NOT NULL AND {who} GROUP BY vote").fetchall())
        reasons = dict(conn.execute(
            f"SELECT COALESCE(reason, 'none'), COUNT(*) FROM answers WHERE vote = 'down' AND {who} GROUP BY 1").fetchall())
        answers = conn.execute(f"SELECT COUNT(*) FROM answers WHERE {who}").fetchone()[0]
    return {
        "answers": answers,
        "votes": {v: votes.get(v, 0) for v in VOTES},
        "reasons": {r: reasons.get(r, 0) for r in (*REASONS, "none")},
    }


def export(out, everything: bool = False, tests: bool = False) -> int:
    if tests:
        where = f"WHERE answers.vote IS NOT NULL AND NOT ({auth.REAL_USERS.replace('user_id', 'answers.user_id')})"
    elif everything:
        where = f"WHERE {auth.REAL_USERS.replace('user_id', 'answers.user_id')}"
    else:
        where = f"WHERE answers.vote = 'down' AND {auth.REAL_USERS.replace('user_id', 'answers.user_id')}"
    with auth.db() as conn:
        rows = conn.execute(
            f"""SELECT answers.created_at, users.email, answers.document, answers.question, answers.answer,
                       answers.pages, answers.sources, answers.vote, answers.reason, answers.expected
                FROM answers JOIN users ON users.id = answers.user_id {where}
                ORDER BY answers.created_at"""
        ).fetchall()
    writer = csv.writer(out)
    writer.writerow(["asked_at", "user", "document", "question", "answer", "pages", "quotes", "vote", "reason",
                     "expected"])
    for row in rows:
        quotes = " | ".join(f"p. {s['page']}: {s['text']}" for s in json.loads(row["sources"]))
        writer.writerow([
            time.strftime("%Y-%m-%d %H:%M", time.gmtime(row["created_at"])), row["email"], row["document"],
            row["question"], row["answer"], row["pages"], quotes, row["vote"] or "", row["reason"] or "",
            row["expected"] or "",
        ])
    return len(rows)


if __name__ == "__main__":
    count = export(sys.stdout, everything="--all" in sys.argv, tests="--tests" in sys.argv)
    print(f"{count} rows", file=sys.stderr)
