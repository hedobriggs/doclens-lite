"""Asks the demo questions about a PDF with the real models (Ollama must be running)
and checks each answer, printing what the model wrote and what the app shows.

    python scripts/model_check.py document.pdf tests/model/questions.json

Each question lists phrases the answer must contain and the page it must cite
(page null: the answer must not claim the document says something).
Exits 1 if any answer misses."""

import json
import sys

import app


def main(pdf_path: str, questions_path: str) -> int:
    with open(pdf_path, "rb") as f:
        pages = app.read_pages(f.read())
    chunks = app.split_into_chunks(pages)
    doc = app.Document(pdf_path, pages, chunks, app.embed([c.text for c in chunks]))
    failed = 0
    for case in json.load(open(questions_path)):
        question = case["question"]
        passages = app.passages_for(doc, question)
        raw = app.generate_answer(question, passages)
        answer, found, cited, sources = app.finish_answer(question, raw, doc, passages)
        if case["page"] is None:
            ok = not found or not sources
        else:
            ok = (case["page"] in cited and all(p.lower() in answer.lower() for p in case["expect"])
                  and all(s["text"].rstrip(".") in answer for s in sources))
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {question}\n  model wrote: {raw}\n  answer:      {answer}\n"
              f"  quotes:      {json.dumps(sources)}\n", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
