"""Answers use only the document's own words (see app.keep_to_document)."""

import app
from test_app import anonymous, client  # noqa: F401  (pytest fixtures)


ARTICLE_6 = app.tidy(
    "ARTICLE 6\nRIGHT TO A FAIR TRIAL\n1 In the determination of his civil rights and obligations or of any "
    "criminal charge against him, everyone is entitled to a fair and public hearing within a reasonable time by "
    "an independent and impartial tribunal established by law. Judgment shall be pronounced publicly.\n"
    "2 Everyone charged with a criminal offence shall be presumed innocent until proved guilty according to law.")


FULL_6_1 = ("In the determination of his civil rights and obligations or of any criminal charge against him, "
            "everyone is entitled to a fair and public hearing within a reasonable time by an independent and "
            "impartial tribunal established by law")
FAIR_TRIAL = "What does the Act say about the right to a fair trial?"


def answer(text, pages=("Contents", ARTICLE_6), near=(2,), question=FAIR_TRIAL):
    rebuilt = app.keep_to_document(text, list(pages), list(near), question)
    return rebuilt and rebuilt[0]


def test_reworded_sentence_becomes_the_documents_own():
    # The model's second sentence rewords Article 6(1) and adds "guaranteed",
    # which the Article doesn't say. The answer becomes the Article's sentence.
    text = ("Everyone is entitled to a fair and public hearing within a reasonable time by an independent and "
            "impartial tribunal established by law [p. 2]. This right is guaranteed in the determination of civil "
            "rights and obligations or of any criminal charge against him [p. 2].")
    rebuilt, sources = app.keep_to_document(text, ["Contents", ARTICLE_6], [2], FAIR_TRIAL)
    assert rebuilt == FULL_6_1 + " [p. 2]."
    # The quote shown is the sentence the answer uses.
    # The words the model quoted are marked, so the app can highlight them.
    assert sources == [{"page": 2, "text": FULL_6_1 + ".", "highlight":
                        "everyone is entitled to a fair and public hearing within a reasonable time by an independent "
                        "and impartial tribunal established by law"}]


def test_part_of_a_sentence_becomes_the_whole_sentence_and_answers_stay_short():
    # Quoting the middle of Article 6(1) gives the whole of it, and a long
    # second sentence is left out to keep the answer short.
    long_second = ("Judgment shall be pronounced publicly but the press and public may be excluded from all or part "
                   "of the trial in the interest of morals, public order or national security in a democratic society, "
                   "where the interests of juveniles or the protection of the private life of the parties so require, "
                   "or to the extent strictly necessary in the opinion of the court in special circumstances where "
                   "publicity would prejudice the interests of justice")
    page = app.tidy(ARTICLE_6.replace("Judgment shall be pronounced publicly.", long_second + "."))
    text = "Everyone is entitled to a fair and public hearing [p. 2]. " + long_second + " [p. 2]."
    assert answer(text, pages=("Contents", page)) == FULL_6_1 + " [p. 2]."
    # Short sentences after the first are kept.
    assert answer("Everyone is entitled to a fair and public hearing [p. 2]. Judgment shall be pronounced "
                  "publicly [p. 2].") == FULL_6_1 + " [p. 2]. Judgment shall be pronounced publicly [p. 2]."


def test_yes_no_leads_stay_and_wrong_pages_move():
    assert answer("Judgment shall be pronounced publicly [p. 1].", near=(1, 2)) == \
        "Judgment shall be pronounced publicly [p. 2]."
    assert answer("Yes, everyone charged with a criminal offence shall be presumed innocent until proved guilty "
                  "[p. 2].", question="Are you presumed innocent?") == \
        "Yes. Everyone charged with a criminal offence shall be presumed innocent until proved guilty " \
        "according to law [p. 2]."
    assert answer("Yes [p. 2].") == "Yes [p. 2]."
    # "No pets may be kept" is a quote, not a No answer.
    tenancy = ["No pets may be kept without the Landlord's written permission."]
    assert answer("No pets may be kept without the Landlord's written permission [p. 1].",
                  pages=tenancy, near=(1,)).startswith("No pets may be kept")


TIME_LIMIT = app.tidy(
    "7 Proceedings.\n(1) A person who claims that a public authority has acted in a way which is made unlawful by "
    "section 6(1) may bring proceedings against the authority under this Act in the appropriate court or tribunal.\n"
    "(5) Proceedings under subsection (1)(a) must be brought before the end of\u2014 (a) the period of one year "
    "beginning with the date on which the act complained of took place; or (b) such longer period as the court or "
    "tribunal considers equitable having regard to all the circumstances.")


def test_paraphrase_that_reuses_the_questions_words_finds_its_source():
    # "bring a claim" comes from the question; "one year" is the answer. The
    # time-limit clause wins over the clause that only shares the question's words.
    question = "How long do you have to bring a claim against a public authority?"
    for text in ("You have one year to bring a claim [p. 1].",
                 "Within one year of the act complained of [p. 1].",
                 "One year [p. 1]."):
        assert answer(text, pages=(TIME_LIMIT,), near=(1,), question=question).startswith(
            "Proceedings under subsection (1)(a) must be brought before the end of"), text


def test_made_up_sentence_is_dropped():
    assert answer("The Act is a great law that protects everyone's freedom [p. 2].") is None
    mixed = ("Judgment shall be pronounced publicly [p. 2]. Courts must always publish their reasons online "
             "within a week [p. 2].")
    assert answer(mixed) == "Judgment shall be pronounced publicly [p. 2]."


def test_answers_use_only_the_documents_words(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer",
                        lambda q, p: "Yes, you can end it early, but you have to give two months' notice in writing [p. 3].")
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "Can I end the tenancy early?"}).json()
    sentence = ("Either party may end the tenancy early after the first 6 months by giving the other at least "
                "two months' written notice")
    assert data["answer"] == f"Yes. {sentence} [p. 3]."
    assert data["pages"] == [3] and data["sources"] == [{"page": 3, "text": sentence + "."}]
    # An answer with nothing from the document in it is not found.
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "Residents get free gym membership downtown [p. 2].")
    data = client.post("/api/ask", json={"question": "Is there a gym?"}).json()
    assert data["answer"] == app.NOT_FOUND and data["sources"] == []


def test_highlight_is_the_documents_own_spelling():
    assert app.quoted_part("The Tenant pays a deposit of £1,325, which is protected.", ["deposit", "of", "£1", "325"]) \
        == "deposit of £1,325"
    assert app.quoted_part("Everyone shall be free.", ["one", "shall"]) == ""  # whole words only
