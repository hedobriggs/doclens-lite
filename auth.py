"""Accounts: email + password sign-up, login sessions and a per-user question limit.

Users and sessions live in one SQLite file. Passwords are hashed with scrypt
(from Python's standard library) and a random salt per user.
"""

import hashlib
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from fastapi import HTTPException, Request

DB_PATH = os.getenv("DB_PATH", "data/doclens.db")
QUESTIONS_PER_USER = int(os.getenv("QUESTIONS_PER_USER", "15"))
ALLOW_SIGNUPS = os.getenv("ALLOW_SIGNUPS", "true").lower() == "true"
SESSION_COOKIE = "doclens_session"
SESSION_DAYS = 7


# Accounts made by scripts/remote_test.py. They are left out of the dashboard's
# user numbers and can be removed with:  python auth.py delete-test-accounts
TEST_EMAIL_PATTERN = "doclens-test-%@example.com"
REAL_USERS = f"user_id NOT IN (SELECT id FROM users WHERE email LIKE '{TEST_EMAIL_PATTERN}')"


def is_test_email(email: str) -> bool:
    return email.lower().startswith("doclens-test-") and email.lower().endswith("@example.com")


_test_user_ids: dict[int, bool] = {}


def is_test_user(user_id: int) -> bool:
    if user_id not in _test_user_ids:
        with db() as conn:
            row = conn.execute("SELECT email FROM users WHERE id = ?", (user_id,)).fetchone()
        _test_user_ids[user_id] = bool(row) and is_test_email(row["email"])
    return _test_user_ids[user_id]


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """A connection that commits (or rolls back) and closes when the block ends.

    Many people at once means many writes at once (sign-ups, ratings, activity).
    SQLite allows one writer at a time, so a writer waits up to 30 s for its turn
    instead of failing with "database is locked", and WAL mode lets reads carry
    on while someone writes."""
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")  # stays set in the database file
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                questions_asked INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                created_at REAL NOT NULL
            );
            -- One row per user per day they used the app (UTC), for the
            -- daily/weekly active and returning-user numbers. Survives restarts.
            CREATE TABLE IF NOT EXISTS activity (
                user_id INTEGER NOT NULL REFERENCES users(id),
                day TEXT NOT NULL,
                last_at REAL NOT NULL,
                PRIMARY KEY (user_id, day)
            );
            """
        )


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${digest.hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, _ = stored.split("$")
    return secrets.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)


def create_user(email: str, password: str) -> int:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Enter a valid email address.")
    if len(password) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    try:
        with db() as conn:
            cursor = conn.execute(
                "INSERT INTO users (email, password_hash, created_at) VALUES (?, ?, ?)",
                (email, hash_password(password), time.time()),
            )
            return cursor.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(400, "An account with this email already exists. Sign in instead.")


def check_login(email: str, password: str) -> int:
    with db() as conn:
        row = conn.execute(
            "SELECT id, password_hash FROM users WHERE email = ?", (email.strip().lower(),)
        ).fetchone()
    if not row or not password_matches(password, row["password_hash"]):
        raise HTTPException(401, "Wrong email or password.")
    return row["id"]


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, time.time()),
        )
    return token


def end_session(token: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def current_user(request: Request) -> sqlite3.Row:
    """FastAPI dependency: the signed-in user, or a 401."""
    token = request.cookies.get(SESSION_COOKIE, "")
    oldest = time.time() - SESSION_DAYS * 86400
    with db() as conn:
        user = conn.execute(
            """SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token = ? AND sessions.created_at > ?""",
            (token, oldest),
        ).fetchone()
    if not user:
        raise HTTPException(401, "Please sign in.")
    return user


def count_question(user_id: int) -> None:
    with db() as conn:
        conn.execute("UPDATE users SET questions_asked = questions_asked + 1 WHERE id = ?", (user_id,))


def user_count() -> int:
    with db() as conn:
        return conn.execute("SELECT COUNT(*) FROM users WHERE email NOT LIKE ?", (TEST_EMAIL_PATTERN,)).fetchone()[0]


def record_activity(user_id: int) -> None:
    now = time.time()
    with db() as conn:
        conn.execute(
            """INSERT INTO activity (user_id, day, last_at) VALUES (?, ?, ?)
               ON CONFLICT (user_id, day) DO UPDATE SET last_at = excluded.last_at""",
            (user_id, time.strftime("%Y-%m-%d", time.gmtime(now)), now),
        )


def active_since(seconds: float) -> int:
    """People who used the app in the last `seconds`."""
    with db() as conn:
        return conn.execute(
            f"SELECT COUNT(DISTINCT user_id) FROM activity WHERE last_at > ? AND {REAL_USERS}",
            (time.time() - seconds,)
        ).fetchone()[0]


def returning_count() -> int:
    """People who came back: used the app on two or more different days."""
    with db() as conn:
        return conn.execute(
            f"SELECT COUNT(*) FROM (SELECT user_id FROM activity WHERE {REAL_USERS} "
            "GROUP BY user_id HAVING COUNT(*) >= 2)"
        ).fetchone()[0]


def signed_in_count() -> int:
    """People with a sign-in that hasn't expired or been signed out of."""
    oldest = time.time() - SESSION_DAYS * 86400
    with db() as conn:
        return conn.execute(
            f"SELECT COUNT(DISTINCT user_id) FROM sessions WHERE created_at > ? AND {REAL_USERS}", (oldest,)
        ).fetchone()[0]


def reset_password(email: str) -> str | None:
    """Gives an account a new random password and signs it out everywhere.

    Returns the new password to pass on to its owner, or None if there is no such account.
    """
    password = secrets.token_urlsafe(9)
    with db() as conn:
        row = conn.execute("SELECT id FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
    return password


def delete_test_accounts() -> int:
    """Removes the accounts made by scripts/remote_test.py, with their answers."""
    with db() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM users WHERE email LIKE ?", (TEST_EMAIL_PATTERN,))]
        for table in ("sessions", "activity", "answers"):
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if exists:
                conn.executemany(f"DELETE FROM {table} WHERE user_id = ?", [(i,) for i in ids])
        conn.executemany("DELETE FROM users WHERE id = ?", [(i,) for i in ids])
    _test_user_ids.clear()
    return len(ids)


if __name__ == "__main__":
    # For whoever runs the demo:  python auth.py reset-password someone@example.com
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "reset-password":
        new_password = reset_password(sys.argv[2])
        if new_password is None:
            sys.exit(f"No account for {sys.argv[2]}")
        print(f"New password for {sys.argv[2].strip().lower()}: {new_password}")
        print("Give it to them; they can sign in with it straight away.")
    elif sys.argv[1:] == ["delete-test-accounts"]:
        print(f"Deleted {delete_test_accounts()} test accounts.")
    else:
        sys.exit("Usage: python auth.py reset-password <email>  |  python auth.py delete-test-accounts")
