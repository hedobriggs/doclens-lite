"""Tests that run without Ollama: the two model calls are replaced by simple fakes."""

import re
import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

import app


def fake_embed(texts):
    """Bag-of-words vectors: good enough to find the passage that shares words."""
    vectors = np.zeros((len(texts), 512), dtype=np.float32)
    for row, text in enumerate(texts):
        for word in re.findall(r"[a-z]+", text.lower()):
            vectors[row, zlib.crc32(word.encode()) % 512] += 1
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


@pytest.fixture
def anonymous(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "embed", fake_embed)
    monkeypatch.setattr(app.auth, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(app.metrics, "METRICS_PORT", 0)
    app.documents.clear()
    with TestClient(app.app) as client:
        yield client


@pytest.fixture
def client(anonymous):
    response = anonymous.post("/api/signup", json={"email": "sam@example.com", "password": "correct horse"})
    assert response.status_code == 200
    return anonymous


def test_must_sign_in_first(anonymous):
    assert anonymous.post("/api/sample").status_code == 401
    assert anonymous.post("/api/ask", json={"question": "Rent?"}).status_code == 401


def test_sign_up_log_out_and_log_in(client):
    assert client.get("/api/me").json()["email"] == "sam@example.com"
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401
    bad = client.post("/api/login", json={"email": "sam@example.com", "password": "wrong password"})
    assert bad.status_code == 401
    good = client.post("/api/login", json={"email": "SAM@example.com", "password": "correct horse"})
    assert good.status_code == 200
    assert client.get("/api/me").status_code == 200


def test_duplicate_email_and_short_password_are_refused(client):
    again = client.post("/api/signup", json={"email": "sam@example.com", "password": "another one"})
    assert again.status_code == 400
    short = client.post("/api/signup", json={"email": "new@example.com", "password": "short"})
    assert short.status_code == 400


def test_passwords_are_not_stored_in_plain_text(client):
    with app.auth.db() as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert "correct horse" not in stored


def test_ask_before_upload_is_refused(client):
    assert client.post("/api/ask", json={"question": "Rent?"}).status_code == 400


def test_upload_rejects_non_pdf(client):
    response = client.post("/api/upload", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


def test_question_limit(client, monkeypatch):
    monkeypatch.setattr(app.auth, "QUESTIONS_PER_USER", 2)
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "Two months [p. 3].")
    client.post("/api/sample")
    assert client.post("/api/ask", json={"question": "Notice?"}).json()["questions_left"] == 1
    assert client.post("/api/ask", json={"question": "Notice?"}).status_code == 200
    assert client.post("/api/ask", json={"question": "Notice?"}).status_code == 429


def test_metrics_count_questions(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer", lambda q, p: app.NOT_FOUND)
    before = REGISTRY.get_sample_value("doclens_questions_total", {"result": "not_found", "traffic": "real"}) or 0
    client.post("/api/sample")
    client.post("/api/ask", json={"question": "Is there a gym?"})
    after = REGISTRY.get_sample_value("doclens_questions_total", {"result": "not_found", "traffic": "real"})
    assert after == before + 1
    assert REGISTRY.get_sample_value("doclens_users") == 1
    assert REGISTRY.get_sample_value("doclens_signed_in_users") == 1
    assert REGISTRY.get_sample_value("doclens_daily_active_users") == 1
    assert REGISTRY.get_sample_value("doclens_returning_users") == 0
    client.post("/api/logout")
    assert REGISTRY.get_sample_value("doclens_signed_in_users") == 0


def test_sample_answer_cites_its_page(client, monkeypatch):
    seen = {}

    def fake_llm(question, passages):
        seen["pages"] = [p.page for p in passages]
        return "You must give at least two months' written notice [p. 3]."

    monkeypatch.setattr(app, "generate_answer", fake_llm)
    info = client.post("/api/sample").json()
    assert info["pages"] == 3

    data = client.post("/api/ask", json={"question": "How much notice to end the tenancy early?"}).json()
    assert 3 in seen["pages"]
    assert data["pages"] == [3]
    assert data["sources"][0]["page"] == 3
    assert "two months' written notice" in data["sources"][0]["text"]


def test_not_found_answer_has_no_sources(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer", lambda q, p: app.NOT_FOUND)
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "Is there a gym?"}).json()
    assert data["answer"] == app.NOT_FOUND
    assert data["sources"] == []


def test_chunks_overlap_and_keep_page_numbers():
    chunks = app.split_into_chunks(["a" * 1500, "short page"])
    assert [c.page for c in chunks] == [1, 1, 1, 2]
    assert all(len(c.text) <= app.CHUNK_SIZE for c in chunks)


def test_short_document_is_read_whole_and_long_one_is_searched(client, monkeypatch):
    seen = {}

    def fake_llm(question, passages):
        seen["pages"] = [p.page for p in passages]
        return app.NOT_FOUND

    monkeypatch.setattr(app, "generate_answer", fake_llm)
    client.post("/api/sample")
    client.post("/api/ask", json={"question": "What was the first thing agreed?"})
    assert seen["pages"] == [1, 2, 3]  # every page, once

    monkeypatch.setattr(app, "WHOLE_DOCUMENT_CHARS", 100)
    client.post("/api/ask", json={"question": "What was the first thing agreed?"})
    assert len(seen["pages"]) == app.TOP_K


def test_list_lines_stay_apart_and_wrapped_lines_join():
    text = app.tidy("Skills\nFirst tool\nSecond tool  with  spaces\nA sentence that\nwraps here.")
    assert text == "Skills\nFirst tool\nSecond tool with spaces\nA sentence that wraps here."
    assert app.best_quote(text, "They use the Second tool [p. 1].") == "Second tool with spaces"


def test_answer_without_citation_still_gets_a_source(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "You need the landlord's written permission to keep pets.")
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "Can I keep a cat?"}).json()
    assert data["pages"] == [2]
    assert "written permission" in data["sources"][0]["text"]


def test_returning_users_need_two_different_days(client):
    user_id = app.auth.check_login("sam@example.com", "correct horse")
    assert app.auth.returning_count() == 0
    with app.auth.db() as conn:
        conn.execute("INSERT INTO activity (user_id, day, last_at) VALUES (?, '2020-01-01', 0)", (user_id,))
    assert app.auth.returning_count() == 1
    assert app.auth.active_since(86400) == 1  # the old day doesn't count as today


def test_feedback_is_saved_changeable_and_private(client, monkeypatch):
    import feedback
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "Two months [p. 3].")
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "How much notice?"}).json()
    answer_id = data["answer_id"]
    assert feedback.counts()["answers"] == 1

    assert client.post("/api/feedback", json={"answer_id": answer_id, "vote": "up"}).status_code == 200
    assert feedback.counts()["votes"] == {"up": 1, "down": 0}
    # Changing the vote replaces it, and a reason only sticks to a thumbs down.
    client.post("/api/feedback", json={"answer_id": answer_id, "vote": "down", "reason": "incomplete"})
    counts = feedback.counts()
    assert counts["votes"] == {"up": 0, "down": 1}
    assert counts["reasons"]["incomplete"] == 1

    assert client.post("/api/feedback", json={"answer_id": answer_id, "vote": "maybe"}).status_code == 400
    assert client.post("/api/feedback", json={"answer_id": answer_id, "vote": "down", "reason": "x"}).status_code == 400
    # A thumbs down needs a reason.
    assert client.post("/api/feedback", json={"answer_id": answer_id, "vote": "down"}).status_code == 400

    # Someone else can't vote on this answer.
    client.post("/api/logout")
    client.post("/api/signup", json={"email": "other@example.com", "password": "another one"})
    assert client.post("/api/feedback", json={"answer_id": answer_id, "vote": "up"}).status_code == 404

    import io
    out = io.StringIO()
    assert feedback.export(out) == 1
    text = out.getvalue()
    assert "How much notice?" in text and "incomplete" in text and "sam@example.com" in text


def test_yes_that_its_quote_contradicts_becomes_no():
    sources = [{"page": 2, "text": "Certified Widget Inspector: preparation in progress"}]
    fixed = app.check_unfinished_yes("Are they a certified widget inspector?",
                                     "Yes, they are a Certified Widget Inspector [p. 2].", sources)
    assert fixed.startswith("No, not yet.") and "preparation in progress" in fixed and "[p. 2]" in fixed
    # A real yes, a no, and a question that isn't yes/no are left alone.
    done = [{"page": 1, "text": "Certified Widget Inspector, 2021"}]
    assert app.check_unfinished_yes("Are they certified?", "Yes [p. 1].", done) == "Yes [p. 1]."
    assert app.check_unfinished_yes("Are they certified?", "No [p. 2].", sources) == "No [p. 2]."
    assert app.check_unfinished_yes("Which certifications?", "Yes [p. 2].", sources) == "Yes [p. 2]."


def test_questions_about_now_prefer_the_present_line():
    page = app.tidy("Experience\nEngineer | Acme Labs | Jan 2023 - Present\n"
                    "Tester | Other Co | 2019 - 2022\nEducation\nMSc Physics, Acme Labs University, 2022")
    quote = app.best_quote(page, "They work at Acme Labs [p. 1].", "Where do they work now?")
    assert quote == "Engineer | Acme Labs | Jan 2023 - Present"


def test_tidy_answer_cleans_mixed_and_impossible_answers():
    garbled = "No, [p. 1]. The passage does not mention a PhD.\n\nYes, No. [p. 2]"
    assert app.tidy_answer(garbled, 2) == ("No. The document does not mention a PhD.", False)
    # A citation to a page the document doesn't have is dropped.
    assert app.tidy_answer("They hold three certificates [p. 4].", 2) == ("They hold three certificates.", True)
    assert app.tidy_answer("Two months [p. 3].", 3) == ("Two months [p. 3].", True)
    assert app.tidy_answer(app.NOT_FOUND, 3) == (app.NOT_FOUND, False)
    # "does not include" can be a real fact, so it keeps its citation.
    assert app.tidy_answer("The rent does not include bills [p. 2].", 3) == ("The rent does not include bills [p. 2].", True)


def test_not_mentioned_answer_has_no_sources(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "No [p. 1]. The text does not mention a gym.\n\nYes [p. 2].")
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "Is there a gym?"}).json()
    assert data["answer"] == "No. The document does not mention a gym."
    assert data["pages"] == [] and data["sources"] == []


def test_admin_password_reset(client):
    assert app.auth.reset_password("nobody@example.com") is None
    new = app.auth.reset_password("SAM@example.com")
    assert client.get("/api/me").status_code == 401  # old sign-ins end
    assert client.post("/api/login", json={"email": "sam@example.com", "password": "correct horse"}).status_code == 401
    assert client.post("/api/login", json={"email": "sam@example.com", "password": new}).status_code == 200


def test_words_keep_short_capitalised_terms():
    assert {"msc", "phd", "aws"} <= app.words("An MSc, a PhD and AWS")
    assert "and" not in app.words("An MSc, a PhD and AWS")


def test_unrelated_no_becomes_not_mentioned():
    unrelated = [{"page": 2, "text": "Delivered Tier 1/2 support for Azure customers."}]
    assert app.check_unrelated_no("Do they have a PhD?", "No, [p. 2].", unrelated) == \
        "No, the document doesn't mention a PhD."
    assert app.check_unrelated_no("Is the deposit refundable?", "No [p. 3].", unrelated) == \
        "No, the document doesn't say."
    # The answer or its quote is about the thing asked: keep it.
    assert app.check_unrelated_no("Do they have a PhD?", "No, they have an MSc, not a PhD [p. 1].", unrelated) is None
    related = [{"page": 3, "text": "The deposit is not refundable after move-in."}]
    assert app.check_unrelated_no("Is the deposit refundable?", "No [p. 3].", related) is None
    # Only for No answers to yes/no questions.
    assert app.check_unrelated_no("Do they have a PhD?", "Yes [p. 2].", unrelated) is None
    assert app.check_unrelated_no("What degree do they have?", "No degree [p. 2].", unrelated) is None


def test_citation_moves_to_the_specific_line():
    passages = [
        app.Chunk(page=1, text="Engineer with cloud experience. Brings a security mindset supported by an MSc in Cybersecurity."),
        app.Chunk(page=2, text="EDUCATION\nMSc Cybersecurity, University of Wolverhampton, 2024"),
    ]
    answer = "They hold an MSc in Cybersecurity [p. 1]."
    assert app.better_page(passages, answer, "What master's degree do they have?", 1) == 2
    # A page that is already the best stays.
    assert app.better_page(passages, "They hold an MSc in Cybersecurity [p. 2].", "Which degree?", 2) == 2


def test_dated_line_wins_a_tie():
    passage = "Supported by an MSc in Cybersecurity.\nMSc Cybersecurity, University of Wolverhampton, 2024"
    assert app.best_quote(passage, "They hold an MSc in Cybersecurity.", "What master's degree?").endswith("2024")


def test_test_accounts_are_hidden_and_deletable(client):
    app.auth.create_user("doclens-test-0101-01@example.com", "password123")
    before = app.auth.user_count()
    assert before >= 1  # the signed-in fixture user counts
    app.auth.create_user("doclens-test-0101-02@example.com", "password123")
    assert app.auth.user_count() == before
    assert app.auth.delete_test_accounts() == 2
    assert app.auth.user_count() == before


def test_test_ratings_are_kept_apart_and_exported(client, monkeypatch):
    import io
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "The deposit is £1,325 [p. 1].")
    asked = client.post("/api/sample")
    assert asked.status_code == 200
    real = client.post("/api/ask", json={"question": "How much is the deposit?"}).json()
    assert client.post("/api/feedback", json={"answer_id": real["answer_id"], "vote": "up"}).status_code == 200
    tester = TestClient(app.app)
    tester.post("/api/signup", json={"email": "doclens-test-0101-01@example.com", "password": "password123"})
    tester.post("/api/sample")
    test = tester.post("/api/ask", json={"question": "How much is the rent?"}).json()
    response = tester.post("/api/feedback", json={"answer_id": test["answer_id"], "vote": "down",
                                                   "reason": "wrong", "expected": "£1,150 [p. 1]"})
    assert response.status_code == 200
    assert app.feedback.counts()["votes"] == {"up": 1, "down": 0}
    assert app.feedback.counts(tests=True)["votes"] == {"up": 0, "down": 1}
    out = io.StringIO()
    assert app.feedback.export(out, tests=True) == 1
    assert "£1,150 [p. 1]" in out.getvalue() and "doclens-test-0101-01" in out.getvalue()
    out = io.StringIO()
    app.feedback.export(out, everything=True)
    assert "doclens-test" not in out.getvalue()


def test_test_accounts_are_not_current_users(client):
    app.metrics.last_seen.clear()
    tester = TestClient(app.app)
    tester.post("/api/signup", json={"email": "doclens-test-0101-02@example.com", "password": "password123"})
    client.get("/api/me")
    client.post("/api/sample")
    assert app.metrics.active_users() == 1


def test_server_errors_and_rejected_uploads_are_counted_apart(client, monkeypatch):
    errors = REGISTRY.get_sample_value("doclens_server_errors_total") or 0
    rejected = REGISTRY.get_sample_value("doclens_uploads_total", {"result": "rejected", "traffic": "real"}) or 0
    response = client.post("/api/upload", files={"file": ("broken.pdf", b"not a pdf", "application/pdf")})
    assert response.status_code == 400
    assert REGISTRY.get_sample_value("doclens_uploads_total", {"result": "rejected", "traffic": "real"}) == rejected + 1
    assert (REGISTRY.get_sample_value("doclens_server_errors_total") or 0) == errors  # a bad file isn't an app error

    def broken(*_):
        raise app.httpx.ConnectError("down")
    monkeypatch.setattr(app, "generate_answer", broken)
    client.post("/api/sample")
    assert client.post("/api/ask", json={"question": "Rent?"}).status_code == 502
    assert REGISTRY.get_sample_value("doclens_server_errors_total") == errors + 1


def test_review_wrong_answers(client, monkeypatch):
    """Thumbs-downs wait on /review until an admin approves (into the test set) or dismisses them."""
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "One month [p. 3].")
    client.post("/api/sample")
    ids = [client.post("/api/ask", json={"question": q}).json()["answer_id"]
           for q in ("How much notice?", "Can I keep a cat?", "Who pays council tax?")]
    client.post("/api/feedback", json={"answer_id": ids[0], "vote": "down", "reason": "wrong"})
    client.post("/api/feedback", json={"answer_id": ids[1], "vote": "down", "reason": "page"})
    client.post("/api/feedback", json={"answer_id": ids[2], "vote": "up"})

    # Not an admin: no access, and no link on the main page.
    assert client.get("/api/me").json()["admin"] is False
    assert client.get("/api/review").status_code == 403
    assert client.post(f"/api/review/{ids[0]}", json={"action": "approved"}).status_code == 403

    monkeypatch.setattr(app.review, "ADMIN_EMAILS", {"sam@example.com"})
    assert client.get("/api/me").json()["admin"] is True
    assert client.get("/review").status_code == 200
    listed = client.get("/api/review").json()["answers"]
    assert [a["id"] for a in listed] == ids[:2]
    assert listed[0]["reason"] == "The answer is wrong" and listed[0]["user"] == "sam@example.com"
    assert app.feedback.to_review_count() == 2

    assert client.post(f"/api/review/{ids[0]}", json={"action": "maybe"}).status_code == 400
    assert client.post(f"/api/review/{ids[2]}", json={"action": "approved"}).status_code == 404  # a thumbs-up
    done = client.post(f"/api/review/{ids[0]}", json={"action": "approved", "expected": "Two months", "page": 3})
    assert done.json() == {"ok": True, "left": 1}
    assert client.post(f"/api/review/{ids[1]}", json={"action": "dismissed"}).json()["left"] == 0
    assert client.get("/api/review").json()["answers"] == []

    assert app.feedback.approved() == [{"document": "tenancy-agreement.pdf", "type": "review",
                                        "q": "How much notice?", "expected": "Two months",
                                        "wrong_answer": "After the fixed term ends, the Tenant may leave by giving at least one "
                                                        "month's written notice, ending on the last day of a rental period [p. 3].",
                                        "page": 3}]
    # A new thumbs-down on a reviewed answer puts it back in the list.
    client.post("/api/feedback", json={"answer_id": ids[1], "vote": "down", "reason": "missed"})
    assert app.feedback.to_review_count() == 1
    gauges = {m.name: m.samples[0].value for m in app.metrics.FeedbackCollector().collect() if m.samples}
    assert gauges["doclens_answers_to_review"] == 1


def test_daily_review_reminder(client, monkeypatch):
    from datetime import datetime
    review = app.review
    sent = []
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(review, "send_telegram", sent.append)
    monkeypatch.setattr(review, "PUBLIC_URL", "https://doclens.example")
    zone = review.REVIEW_TIMEZONE
    morning = datetime(2026, 12, 15, 9, 1, tzinfo=zone)

    # A quiet day sends nothing.
    assert review.check(morning) is None
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "One month [p. 3].")
    client.post("/api/sample")
    answer_id = client.post("/api/ask", json={"question": "How much notice?"}).json()["answer_id"]
    client.post("/api/feedback", json={"answer_id": answer_id, "vote": "down", "reason": "wrong"})

    # Not before the review hour, then once that day, then again the next day if still waiting.
    assert review.check(datetime(2026, 12, 15, 8, 59, tzinfo=zone)) is None
    assert review.check(morning) == ("DocLens Lite: 1 wrong answer to review. "
                                     "Approve or dismiss them at https://doclens.example/review")
    assert review.check(datetime(2026, 12, 15, 18, 0, tzinfo=zone)) is None
    assert len(sent) == 1
    assert review.check(datetime(2026, 12, 16, 9, 0, tzinfo=zone)) is not None
    assert len(sent) == 2

    # A failed send is retried at the next check instead of skipping the day.
    def broken(_):
        raise OSError("no network")
    monkeypatch.setattr(review, "send_telegram", broken)
    assert review.check(datetime(2026, 12, 17, 9, 0, tzinfo=zone)) is None
    monkeypatch.setattr(review, "send_telegram", sent.append)
    assert review.check(datetime(2026, 12, 17, 9, 1, tzinfo=zone)) is not None

    # No channel set up: nothing is sent.
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    assert review.check(datetime(2026, 12, 18, 9, 0, tzinfo=zone)) is None


def test_review_flags_answers_their_quote_supports():
    quote = [{"page": 3, "text": "Either party may end this agreement by giving two months' written notice."}]
    assert app.quote_supports("You must give two months' written notice [p. 3].", quote)
    # A number the quote doesn't have, or words it doesn't say, are not backed up.
    assert not app.quote_supports("You must give 3 months' written notice [p. 3].", quote)
    assert not app.quote_supports("The landlord keeps the deposit for repairs [p. 3].", quote)
    assert not app.quote_supports("Two months [p. 3].", [])


def test_review_list_shows_the_check(client, monkeypatch):
    monkeypatch.setattr(app.review, "ADMIN_EMAILS", {"sam@example.com"})
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "The rent is £1,150 per month [p. 1].")
    client.post("/api/sample")
    answer_id = client.post("/api/ask", json={"question": "How much is the rent?"}).json()["answer_id"]
    client.post("/api/feedback", json={"answer_id": answer_id, "vote": "down", "reason": "wrong"})
    item = client.get("/api/review").json()["answers"][0]
    assert item["quote_supports"] is True, item["quotes"]


def test_history_lists_own_answers_newest_first_with_votes(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "Two months' notice [p. 1].")
    client.post("/api/sample")
    first = client.post("/api/ask", json={"question": "How much notice?"}).json()
    client.post("/api/ask", json={"question": "Can I keep a cat?"})
    client.post("/api/feedback", json={"answer_id": first["answer_id"], "vote": "down", "reason": "wrong"})
    answers = client.get("/api/history").json()["answers"]
    assert [a["question"] for a in answers] == ["Can I keep a cat?", "How much notice?"]
    assert answers[1]["document"] == "tenancy-agreement.pdf"
    assert (answers[1]["vote"], answers[1]["reason"]) == ("down", "wrong")
    assert answers[1]["sources"] == first["sources"]

    client.post("/api/logout")
    client.post("/api/signup", json={"email": "other@example.org", "password": "password123"})
    assert client.get("/api/history").json()["answers"] == []
