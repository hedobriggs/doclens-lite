"""Answers use only the document's own words (see app.keep_to_document)."""

import app
from test_app import anonymous, client  # noqa: F401  (pytest fixtures)


ARTICLE_6 = app.tidy(
    "ARTICLE 6\nRIGHT TO A FAIR TRIAL\n1 In the determination of his civil rights and obligations or of any "
    "criminal charge against him, everyone is entitled to a fair and public hearing within a reasonable time by "
    "an independent and impartial tribunal established by law. Judgment shall be pronounced publicly.\n"
    "2 Everyone charged with a criminal offence shall be presumed innocent until proved guilty according to law.")


def test_reworded_sentence_becomes_the_documents_own():
    # The model's second sentence rewords Article 6(1) and adds "guaranteed",
    # which the Article doesn't say. The answer becomes the Article's sentence.
    answer = ("Everyone is entitled to a fair and public hearing within a reasonable time by an independent and "
              "impartial tribunal established by law [p. 2]. This right is guaranteed in the determination of civil "
              "rights and obligations or of any criminal charge against him [p. 2].")
    kept = app.keep_to_document(answer, ["Contents", ARTICLE_6], [2])
    assert kept == ("In the determination of his civil rights and obligations or of any criminal charge against him, "
                    "everyone is entitled to a fair and public hearing within a reasonable time by an independent and "
                    "impartial tribunal established by law [p. 2].")
    assert "guaranteed" not in kept


def test_word_for_word_answers_stay_and_yes_no_leads_are_kept():
    pages = ["Contents", ARTICLE_6]
    quote = "Everyone is entitled to a fair and public hearing within a reasonable time [p. 2]."
    assert app.keep_to_document(quote, pages, [2]) == quote
    # A wrong page number moves to the page the words are on.
    assert app.keep_to_document("Judgment shall be pronounced publicly [p. 1].", pages, [1, 2]) == \
        "Judgment shall be pronounced publicly [p. 2]."
    assert app.keep_to_document("Yes, everyone charged with a criminal offence shall be presumed innocent "
                                "until proved guilty according to law [p. 2].", pages, [2]) == \
        "Yes. Everyone charged with a criminal offence shall be presumed innocent until proved guilty " \
        "according to law [p. 2]."
    assert app.keep_to_document("Yes [p. 2].", pages, [2]) == "Yes [p. 2]."
    # "No pets may be kept" is a quote, not a No answer.
    tenancy = ["No pets may be kept without the Landlord's written permission."]
    assert app.keep_to_document("No pets may be kept without the Landlord's written permission [p. 1].",
                                tenancy, [1]).startswith("No pets may be kept")


def test_made_up_sentence_is_dropped():
    pages = ["Contents", ARTICLE_6]
    assert app.keep_to_document("The Act is a great law that protects everyone's freedom [p. 2].", pages, [2]) is None
    mixed = ("Judgment shall be pronounced publicly [p. 2]. Courts must always publish their reasons online "
             "within a week [p. 2].")
    assert app.keep_to_document(mixed, pages, [2]) == "Judgment shall be pronounced publicly [p. 2]."


def test_answers_use_only_the_documents_words(client, monkeypatch):
    monkeypatch.setattr(app, "generate_answer",
                        lambda q, p: "Yes, you can end it early, but you have to give two months' notice in writing [p. 3].")
    client.post("/api/sample")
    data = client.post("/api/ask", json={"question": "Can I end the tenancy early?"}).json()
    assert data["answer"] == ("Yes. Either party may end the tenancy early after the first 6 months by giving "
                              "the other at least two months' written notice [p. 3].")
    assert data["pages"] == [3] and "two months' written notice" in data["sources"][0]["text"]
    # An answer with nothing from the document in it is not found.
    monkeypatch.setattr(app, "generate_answer", lambda q, p: "Residents get free gym membership downtown [p. 2].")
    data = client.post("/api/ask", json={"question": "Is there a gym?"}).json()
    assert data["answer"] == app.NOT_FOUND and data["sources"] == []
