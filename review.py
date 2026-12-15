"""Daily review reminder: once a day, if real people marked answers wrong and
nobody has reviewed them yet, send a message saying how many are waiting.

Quiet days send nothing, so a message always means there is something to review.
Review them at /review (signed in with an email listed in ADMIN_EMAILS).

Where the message goes (set one or both):
    Telegram:  TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    Email:     SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, REVIEW_EMAIL_TO

When:      REVIEW_HOUR (default 9) in REVIEW_TIMEZONE (default Europe/London).
           If the app was off at that hour, it sends as soon as it starts later that day.
Link:      PUBLIC_URL, the address people open DocLens Lite at, so the message links to /review.

Try it now (sends even when nothing is waiting):
    python review.py send-test
"""

import json
import os
import smtplib
import sys
import threading
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import auth
import feedback

ADMIN_EMAILS = {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}
REVIEW_HOUR = int(os.getenv("REVIEW_HOUR", "9"))
REVIEW_TIMEZONE = ZoneInfo(os.getenv("REVIEW_TIMEZONE", "Europe/London"))
PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")
CHECK_EVERY = 60  # seconds


def is_admin(user) -> bool:
    return user["email"].lower() in ADMIN_EMAILS


def channels() -> list[str]:
    found = []
    if os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        found.append("telegram")
    if os.getenv("SMTP_HOST") and os.getenv("REVIEW_EMAIL_TO"):
        found.append("email")
    return found


def message(count: int) -> str:
    noun = "answer" if count == 1 else "answers"
    where = f"{PUBLIC_URL}/review" if PUBLIC_URL else "the /review page"
    return f"DocLens Lite: {count} wrong {noun} to review. Approve or dismiss them at {where}"


def send_telegram(text: str) -> None:
    body = json.dumps({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
        data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        response.read()


def send_email(text: str) -> None:
    mail = EmailMessage()
    mail["Subject"] = text.split(". ")[0]
    mail["From"] = os.getenv("SMTP_FROM") or os.getenv("SMTP_USER") or os.environ["REVIEW_EMAIL_TO"]
    mail["To"] = os.environ["REVIEW_EMAIL_TO"]
    mail.set_content(text)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
        smtp.starttls()
        if os.getenv("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(mail)


def send(text: str) -> list[str]:
    """Sends to every channel that is set up. Returns the ones that worked."""
    sent = []
    for channel in channels():
        try:
            (send_telegram if channel == "telegram" else send_email)(text)
            sent.append(channel)
        except Exception as error:  # a failed reminder must never stop the app
            print(f"Review reminder by {channel} failed: {error}", file=sys.stderr)
    return sent


def init_db() -> None:
    with auth.db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def _claim_today(today: str) -> bool:
    """Marks today's reminder as sent. False if it already was (by this or another process)."""
    with auth.db() as conn:
        cursor = conn.execute(
            """INSERT INTO settings (key, value) VALUES ('review_reminder_sent', ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value WHERE value != excluded.value""",
            (today,))
        return cursor.rowcount == 1


def check(now: datetime | None = None) -> str | None:
    """Sends today's reminder if it is due. Returns the text sent, or None."""
    now = now or datetime.now(REVIEW_TIMEZONE)
    if now.hour < REVIEW_HOUR or not channels():
        return None
    count = feedback.to_review_count()
    if count == 0:
        return None
    if not _claim_today(now.date().isoformat()):
        return None
    text = message(count)
    if not send(text):
        with auth.db() as conn:  # nothing went out: try again at the next check
            conn.execute("DELETE FROM settings WHERE key = 'review_reminder_sent'")
        return None
    return text


def _loop(stop: threading.Event) -> None:
    while not stop.wait(CHECK_EVERY):
        try:
            check()
        except Exception as error:
            print(f"Review reminder check failed: {error}", file=sys.stderr)


def start() -> threading.Event:
    """Starts the daily check in the background. Set the returned event to stop it."""
    init_db()
    stop = threading.Event()
    if channels():
        threading.Thread(target=_loop, args=(stop,), daemon=True, name="review-reminder").start()
    return stop


if __name__ == "__main__":
    if sys.argv[1:] == ["send-test"]:
        if not channels():
            sys.exit("No channel set up. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (or the SMTP_ settings).")
        feedback.init_db()
        count = feedback.to_review_count()
        sent = send(f"Test from DocLens Lite. {message(count)}")
        print(f"Sent by: {', '.join(sent) or 'nothing (see the error above)'}")
        sys.exit(0 if sent else 1)
    sys.exit(__doc__)
