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

from fastapi import HTTPException, Request

DB_PATH = os.getenv("DB_PATH", "data/doclens.db")
QUESTIONS_PER_USER = int(os.getenv("QUESTIONS_PER_USER", "15"))
ALLOW_SIGNUPS = os.getenv("ALLOW_SIGNUPS", "true").lower() == "true"
SESSION_COOKIE = "doclens_session"
SESSION_DAYS = 7


def db() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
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
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
