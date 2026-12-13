"""Answer feedback: every answer is saved, and people can mark it right or wrong.

What is saved: the question, the answer, the cited pages and the quotes shown
under the answer. The document itself is never saved.

Export the thumbs-down list (or everything) as CSV, for tuning:
    python feedback.py            # thumbs down only
    python feedback.py --all      # every answer, rated or not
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
                voted_at REAL
            )"""
        )


def save_answer(user_id: int, document: str, question: str, answer: str,
                pages: list[int], sources: list[dict], found: bool) -> int:
    with auth.db() as conn:
        cursor = conn.execute(
            """INSERT INTO answers (user_id, document, question, answer, pages, sources, found, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, document, question, answer, json.dumps(pages), json.dumps(sources), int(found), time.time()),
        )
        return cursor.lastrowid


def vote(user_id: int, answer_id: int, value: str, reason: str | None) -> bool:
    """Records (or changes) a vote on one of the user's own answers. False if not theirs."""
    if value != "down":
        reason = None
    with auth.db() as conn:
        cursor = conn.execute(
            "UPDATE answers SET vote = ?, reason = ?, voted_at = ? WHERE id = ? AND user_id = ?",
            (value, reason, time.time(), answer_id, user_id),
        )
        return cursor.rowcount == 1


def counts() -> dict:
    """Totals for the dashboard: votes, and thumbs-down reasons."""
    with auth.db() as conn:
        real = auth.REAL_USERS  # leave out scripts/remote_test.py's accounts
        votes = dict(conn.execute(
            f"SELECT vote, COUNT(*) FROM answers WHERE vote IS NOT NULL AND {real} GROUP BY vote").fetchall())
        reasons = dict(conn.execute(
            f"SELECT COALESCE(reason, 'none'), COUNT(*) FROM answers WHERE vote = 'down' AND {real} GROUP BY 1").fetchall())
        answers = conn.execute(f"SELECT COUNT(*) FROM answers WHERE {real}").fetchone()[0]
    return {
        "answers": answers,
        "votes": {v: votes.get(v, 0) for v in VOTES},
        "reasons": {r: reasons.get(r, 0) for r in (*REASONS, "none")},
    }


def export(out, everything: bool = False) -> int:
    where = "" if everything else "WHERE answers.vote = 'down'"
    with auth.db() as conn:
        rows = conn.execute(
            f"""SELECT answers.created_at, users.email, answers.document, answers.question, answers.answer,
                       answers.pages, answers.sources, answers.vote, answers.reason
                FROM answers JOIN users ON users.id = answers.user_id {where}
                ORDER BY answers.created_at"""
        ).fetchall()
    writer = csv.writer(out)
    writer.writerow(["asked_at", "user", "document", "question", "answer", "pages", "quotes", "vote", "reason"])
    for row in rows:
        quotes = " | ".join(f"p. {s['page']}: {s['text']}" for s in json.loads(row["sources"]))
        writer.writerow([
            time.strftime("%Y-%m-%d %H:%M", time.gmtime(row["created_at"])), row["email"], row["document"],
            row["question"], row["answer"], row["pages"], quotes, row["vote"] or "", row["reason"] or "",
        ])
    return len(rows)


if __name__ == "__main__":
    count = export(sys.stdout, everything="--all" in sys.argv)
    print(f"{count} rows", file=sys.stderr)
