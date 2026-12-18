"""DocLens Lite: ask a PDF a question and get an answer that cites its pages.

The whole pipeline lives in this file:
  1. read    - pull the text out of every PDF page
  2. chunk   - split each page into small overlapping passages
  3. embed   - turn each passage into a vector with a local Ollama model
  4. search  - find the passages closest to the question (short documents
               are given to the LLM whole, page by page, instead)
  5. answer  - ask a local LLM to answer from those passages only, citing pages

Accounts live in auth.py and Prometheus metrics in metrics.py.
"""

import io
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

import auth
import feedback
import metrics
import review
from pypdf import PdfReader

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
CHAT_MODEL = os.getenv("CHAT_MODEL", "llama3.2")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
CHUNK_SIZE = 700  # characters per passage
CHUNK_OVERLAP = 150  # characters shared by neighbouring passages
TOP_K = 4  # passages given to the LLM
# Documents up to this many characters (about 2-3 pages) are sent whole, so
# questions that need the whole picture ("the first job", "the latest date")
# aren't answered from a few passages that happened to match.
WHOLE_DOCUMENT_CHARS = int(os.getenv("WHOLE_DOCUMENT_CHARS", "8000"))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_PDF = os.path.join(HERE, "samples", "tenancy-agreement.pdf")

NOT_FOUND = "I could not find this in the document."
PROMPT = """You answer questions about a document using ONLY the passages below.
Each passage starts with its page number.
Rules:
- Answer in one to three plain sentences. No bullet points or markdown.
- After each fact, cite its page like [p. 2]. For a list, name the items in one
  sentence and cite the page they are on.
- For a yes/no question, start with Yes or No, and give one answer only. If the
  passages only mention the thing as planned, in progress or partly done, say that
  instead of not found.
- When asked what someone has, holds or has completed, leave out items that are
  only planned or in progress, or name them separately as in progress. Only list
  items of the kind the question asks for.
- For questions about the first, earliest, last, latest or most recent item,
  compare the dates in the passages. Do not go by the order the items are listed.
- For questions about now or the current one, use the item marked Present,
  Current or Now, or else the one with the latest dates.
- If the passages do not contain the answer, reply exactly: {not_found}

Passages:
{passages}

Question: {question}
Answer:"""


@dataclass
class Chunk:
    page: int
    text: str


class Document:
    """The PDF a user has loaded, kept in memory."""

    def __init__(self, name: str, pages: list[str], chunks: list[Chunk], vectors: np.ndarray) -> None:
        self.name, self.pages, self.chunks, self.vectors = name, pages, chunks, vectors


documents: dict[int, Document] = {}  # user id -> their current PDF


@asynccontextmanager
async def lifespan(_: FastAPI):
    auth.init_db()
    feedback.init_db()
    metrics.start()
    stop_reminder = review.start()
    yield
    stop_reminder.set()


app = FastAPI(title="DocLens Lite", lifespan=lifespan)


@app.middleware("http")
async def count_server_errors(request: Request, call_next):
    """Counts requests that fail on the server (5xx), including crashes.

    Things people get wrong (a wrong password, a file that isn't a PDF) are
    4xx answers and are not errors of the app."""
    try:
        response = await call_next(request)
    except Exception:
        metrics.SERVER_ERRORS.inc()
        raise
    if response.status_code >= 500:
        metrics.SERVER_ERRORS.inc()
    return response


# 1. read ---------------------------------------------------------------------
def read_pages(pdf_bytes: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [tidy(page.extract_text() or "") for page in reader.pages]


def tidy(text: str) -> str:
    """Squeeze spaces but keep line breaks between list items and headings.

    A line that starts with a lower-case letter carries on the sentence above
    (the PDF just wrapped it), so it is joined back on.
    """
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in text.splitlines())
    return re.sub(r"\n(?=[a-z(])", " ", "\n".join(line for line in lines if line))


# 2. chunk --------------------------------------------------------------------
def split_into_chunks(pages: list[str]) -> list[Chunk]:
    chunks = []
    step = CHUNK_SIZE - CHUNK_OVERLAP
    for number, text in enumerate(pages, start=1):
        for start in range(0, max(len(text), 1), step):
            piece = text[start : start + CHUNK_SIZE].strip()
            if piece:
                chunks.append(Chunk(page=number, text=piece))
            if start + CHUNK_SIZE >= len(text):
                break
    return chunks


# 3. embed --------------------------------------------------------------------
def embed(texts: list[str]) -> np.ndarray:
    response = httpx.post(
        f"{OLLAMA_URL}/api/embed",
        json={"model": EMBED_MODEL, "input": texts},
        timeout=300,
    )
    response.raise_for_status()
    vectors = np.array(response.json()["embeddings"], dtype=np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


# 4. search -------------------------------------------------------------------
def search(doc: Document, question: str, k: int = TOP_K) -> list[Chunk]:
    scores = doc.vectors @ embed([question])[0]  # cosine similarity
    best = np.argsort(scores)[::-1][:k]
    return [doc.chunks[i] for i in sorted(best)]  # keep reading order


def passages_for(doc: Document, question: str) -> list[Chunk]:
    """The whole document when it is short, otherwise the closest passages."""
    if sum(len(page) for page in doc.pages) <= WHOLE_DOCUMENT_CHARS:
        return [Chunk(page=n, text=text) for n, text in enumerate(doc.pages, start=1) if text]
    return search(doc, question)


# 5. answer -------------------------------------------------------------------
def generate_answer(question: str, passages: list[Chunk]) -> str:
    context = "\n\n".join(f"[p. {c.page}] {c.text}" for c in passages)
    prompt = PROMPT.format(not_found=NOT_FOUND, passages=context, question=question)
    response = httpx.post(
        f"{OLLAMA_URL}/api/generate",
        json={
            "model": CHAT_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 4096},
        },
        timeout=300,
    )
    response.raise_for_status()
    return response.json()["response"].strip()


def cited_pages(answer: str) -> list[int]:
    return sorted({int(n) for n in re.findall(r"p\.\s*(\d+)", answer)})


def words(text: str) -> set[str]:
    """The words that carry meaning: longer words, numbers, and short terms
    written with capitals (MSc, PhD, AWS) that would otherwise be dropped."""
    found = {w.lower() for w in re.findall(r"[A-Za-z0-9£]+", text)
             if len(w) > 3 or w.isdigit() or (len(w) > 1 and any(ch.isupper() for ch in w[1:]))
             or (len(w) > 1 and w.isupper())}
    return found


NOW_WORDS = re.compile(r"\b(now|current|currently|present|today|latest)\b", re.I)
# Phrases that say something isn't finished. Kept narrow on purpose: words like
# "planned" or "expected" alone appear in plenty of finished, factual sentences.
UNFINISHED = re.compile(
    r"\b(in progress|in preparation|preparing for|pursuing|working towards|studying for|"
    r"not yet|expected (in|by) \w+|due to (complete|finish))\b", re.I)
YES_NO = re.compile(r"^\s*(is|are|was|were|do|does|did|has|have|had|can|could|will|would|should)\b", re.I)


# A line with a year or month is usually the specific record of something (an
# entry in a list, a dated clause), not a summary that mentions it in passing.
DATED = re.compile(r"\b(19|20)\d{2}\b|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? (19|20)\d{2}\b", re.I)


def scored_quote(passage: str, answer: str, question: str = "") -> tuple[str, float]:
    """The sentence of a passage that best supports the answer, and its score.

    Shared words with the answer count most, words from the question a little.
    For questions about now a line marked Present/Current wins, and a dated
    line wins a tie over a summary line that says the same thing."""
    candidates = [c for c in re.split(r"(?<=[.!?])\s+|\n", passage) if c.strip()] or [passage]
    target = words(answer)

    asked = words(question)
    about_now = bool(NOW_WORDS.search(question))

    def score(candidate: str) -> float:
        found = words(candidate)
        shared = len(found & target)
        value = shared + 0.3 * len(found & asked) - 0.01 * len(found - target)
        if about_now and NOW_WORDS.search(candidate):
            value += 1
        if shared and DATED.search(candidate):
            value += 0.5
        return value

    best = max(candidates, key=score)
    return best.strip(), score(best)


def best_quote(passage: str, answer: str, question: str = "") -> str:
    return scored_quote(passage, answer, question)[0]


def better_page(passages: list[Chunk], answer: str, question: str, page: int) -> int:
    """When an answer cites one page but another page has a clearly better line
    for it (say the dated education entry instead of a summary that mentions the
    degree in passing), the better page."""
    best = {}
    for c in passages:
        quote, score = scored_quote(c.text, answer, question)
        if score > best.get(c.page, (None, float("-inf")))[1]:
            best[c.page] = (quote, score)
    if page not in best:
        return page
    top = max(best, key=lambda p: best[p][1])
    return top if best[top][1] >= best[page][1] + 0.25 else page


# Words that don't say what a question is about.
QUESTION_WORDS = set("""
a an the of in on at to for and or any some with by from as this that these those there
do does did is are was were be been has have had can could will would should may might
they them their he him his she her it its you your we our i me my one ones
what which who whom whose when where why how hold holds held own owns got get mention mentioned
person candidate applicant document text file cv
""".split())


def key_terms(question: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in QUESTION_WORDS and len(w) > 1}


def mentions(text: str, term: str) -> bool:
    text = text.lower()
    if re.search(rf"\b{re.escape(term)}", text):
        return True
    return len(term) > 6 and term[:6] in text  # certified / certification


def check_unrelated_no(question: str, answer: str, sources: list[dict]) -> str | None:
    """Catches a "No" whose evidence has nothing to do with the question.

    Asked "Do they have a PhD?", a small model may answer "No [p. 2]" and the
    best line it can point at is about something else. If neither the answer nor
    its quotes mention any of the question's key terms, the honest answer is that
    the document doesn't mention it. Returns that answer, or None to keep it."""
    if not (YES_NO.search(question) and re.match(r"\s*no\b", answer, re.I)):
        return None
    terms = key_terms(question)
    if not terms:
        return None
    rest = re.sub(r"^\s*no\b[.,!]?", "", answer, flags=re.I)
    evidence = [rest] + [s["text"] for s in sources]
    if any(mentions(text, term) for text in evidence for term in terms):
        return None
    m = re.match(r"\s*\w+\s+(?:they|he|she|it|you|we|the \w+)\s+"
                 r"(?:have|has|hold|holds|own|owns|possess|possesses|mention|mentions)\s+(.+?)[?.!\s]*$",
                 question, re.I)
    if m:
        return f"No, the document doesn't mention {m.group(1)}."
    return "No, the document doesn't say."


# Only "mention"-style phrases: "does not include X" can be a real fact from the
# document, but "does not mention X" means the answer isn't there.
NOT_MENTIONED = re.compile(
    r"\b(does not|doesn't|do not|don't) (mention|refer to)\b|\b(is|are) not mentioned\b|\bno mention of\b", re.I)


def tidy_answer(answer: str, page_count: int) -> tuple[str, bool]:
    """Cleans up what a small model sometimes writes around the real answer.

    Returns the answer and whether it found something in the document.
    - Keeps the first paragraph only: models sometimes add a second, contradictory
      one ("No [p. 1]. ... \n\nYes, No. [p. 2]").
    - Drops citations to pages the document doesn't have.
    - An answer that says the document doesn't mention the thing is a clean
      "not in the document" answer, without citations or quotes.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", answer) if p.strip()]
    answer = paragraphs[0] if paragraphs else answer.strip()
    answer = re.sub(r"\s*\[p\.\s*(\d+)\]",
                    lambda m: m.group(0) if 1 <= int(m.group(1)) <= page_count else "", answer)
    if NOT_FOUND.lower() in answer.lower():
        return NOT_FOUND, False
    if NOT_MENTIONED.search(answer):
        sentence = next(s for s in re.split(r"(?<=[.!?])\s+", answer) if NOT_MENTIONED.search(s))
        sentence = re.sub(r"\s*\[p\.\s*\d+\]", "", sentence).strip()
        sentence = re.sub(r"\b[Tt]he (passages?|text|context)\b", "The document", sentence)
        sentence = re.sub(r"^(No|Yes)[,.]?\s*(?=The document)", "", sentence)
        no = "No. " if re.match(r"\s*no\b", answer, re.I) else ""
        return no + sentence[0].upper() + sentence[1:], False
    return answer, True


def check_unfinished_yes(question: str, answer: str, sources: list[dict]) -> str:
    """Catches a "Yes" that its own evidence contradicts.

    Small models often answer "Is X done?" with "Yes" while quoting a line that
    says X is only in progress or planned. If the answer says Yes and the answer
    or its quote says it isn't finished, answer No and show that line instead.
    """
    if not (YES_NO.search(question) and re.match(r"\s*yes\b", answer, re.I)):
        return answer
    for source in sources:
        if UNFINISHED.search(source["text"]):
            return f"No, not yet. The document says: \u201c{source['text']}\u201d [p. {source['page']}]."
    if UNFINISHED.search(answer):
        return "No, not yet. " + re.sub(r"^\s*yes[.,!]?\s*", "", answer, flags=re.I)
    return answer


# API -------------------------------------------------------------------------
class Question(BaseModel):
    question: str


class Vote(BaseModel):
    answer_id: int
    vote: str  # up / down
    reason: str | None = None  # for down (required): wrong / missed / incomplete / page
    expected: str | None = None  # optional: what the right answer is (used by scripts/remote_test.py)


class ReviewDecision(BaseModel):
    action: str  # approved / dismissed
    expected: str | None = None  # the right answer, for the test set
    page: int | None = None  # the page it is on


class Credentials(BaseModel):
    email: str
    password: str


@app.get("/")
def home():
    return FileResponse(os.path.join(HERE, "static", "index.html"))


def start_session(response: Response, request: Request, user_id: int) -> None:
    response.set_cookie(
        auth.SESSION_COOKIE, auth.create_session(user_id),
        max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax",
        secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https",
    )


@app.post("/api/signup")
def signup(body: Credentials, request: Request, response: Response):
    if not auth.ALLOW_SIGNUPS:
        raise HTTPException(403, "Sign-ups are closed.")
    user_id = auth.create_user(body.email, body.password)
    if not auth.is_test_email(body.email.strip()):
        metrics.SIGNUPS.inc()
    metrics.seen(user_id)
    start_session(response, request, user_id)
    return {"ok": True}


@app.post("/api/login")
def login(body: Credentials, request: Request, response: Response):
    try:
        user_id = auth.check_login(body.email, body.password)
    except HTTPException:
        metrics.LOGINS.labels("failed", metrics.traffic(email=body.email)).inc()
        raise
    metrics.LOGINS.labels("ok", metrics.traffic(user_id)).inc()
    metrics.seen(user_id)
    start_session(response, request, user_id)
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    auth.end_session(request.cookies.get(auth.SESSION_COOKIE, ""))
    response.delete_cookie(auth.SESSION_COOKIE)
    return {"ok": True}


def questions_left(user) -> int:
    return max(auth.QUESTIONS_PER_USER - user["questions_asked"], 0)


@app.get("/api/me")
def me(user=Depends(auth.current_user)):
    doc = documents.get(user["id"])
    return {
        "email": user["email"],
        "questions_left": questions_left(user),
        "document": doc.name if doc else None,
        "admin": review.is_admin(user),
    }


def load_pdf(user_id: int, name: str, pdf_bytes: bytes) -> dict:
    try:
        pages = read_pages(pdf_bytes)
    except Exception:
        metrics.UPLOADS.labels("rejected", metrics.traffic(user_id)).inc()
        raise HTTPException(400, "That file could not be read as a PDF.")
    chunks = split_into_chunks(pages)
    if not chunks:
        metrics.UPLOADS.labels("rejected", metrics.traffic(user_id)).inc()
        raise HTTPException(400, "No text found. Scanned PDFs need OCR first.")
    try:
        vectors = embed([c.text for c in chunks])
    except httpx.HTTPError:
        metrics.UPLOADS.labels("failed", metrics.traffic(user_id)).inc()
        raise HTTPException(502, "The model is not reachable. Is Ollama running?")
    documents[user_id] = Document(name, pages, chunks, vectors)
    metrics.UPLOADS.labels("ok", metrics.traffic(user_id)).inc()
    metrics.seen(user_id)
    return {"name": name, "pages": len(pages), "passages": len(chunks)}


@app.post("/api/upload")
async def upload(file: UploadFile, user=Depends(auth.current_user)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF file.")
    data = await file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"PDFs up to {MAX_UPLOAD_MB} MB, please.")
    return load_pdf(user["id"], file.filename, data)


@app.post("/api/sample")
def load_sample(user=Depends(auth.current_user)):
    with open(SAMPLE_PDF, "rb") as f:
        return load_pdf(user["id"], "tenancy-agreement.pdf", f.read())


@app.post("/api/ask")
def ask(body: Question, user=Depends(auth.current_user)):
    doc = documents.get(user["id"])
    if doc is None:
        raise HTTPException(400, "Upload a PDF first.")
    question = body.question.strip()
    if not question:
        raise HTTPException(400, "Type a question.")
    if questions_left(user) == 0:
        metrics.QUESTIONS.labels("limit", metrics.traffic(user["id"])).inc()
        raise HTTPException(429, f"You have used all {auth.QUESTIONS_PER_USER} questions on this demo.")
    metrics.seen(user["id"])

    started = time.perf_counter()
    try:
        passages = passages_for(doc, question)
        answer = generate_answer(question, passages)
    except httpx.HTTPError:
        metrics.QUESTIONS.labels("error", metrics.traffic(user["id"])).inc()
        raise HTTPException(502, "The model is not reachable. Is Ollama running?")
    metrics.ANSWER_SECONDS.labels(metrics.traffic(user["id"])).observe(time.perf_counter() - started)
    auth.count_question(user["id"])

    answer, found = tidy_answer(answer, len(doc.pages))
    pages = cited_pages(answer) if found else []
    if found and not pages:
        # The model forgot to cite: point at the page whose sentence best matches.
        best = max(passages, key=lambda c: len(words(best_quote(c.text, answer, question)) & words(answer)))
        pages = [best.page]
    if len(pages) == 1:
        # The model cited a page that mentions the thing in passing: move the
        # citation to the page with the specific line.
        moved = better_page(passages, answer, question, pages[0])
        if moved != pages[0]:
            answer = re.sub(rf"\[p\.\s*{pages[0]}\]", f"[p. {moved}]", answer)
            pages = [moved]
    sources = {}
    for c in passages:
        if found and c.page in pages:
            quote = best_quote(c.text, answer, question)
            if len(words(quote) & words(answer)) > len(words(sources.get(c.page, "")) & words(answer)):
                sources[c.page] = quote
    sources = [{"page": page, "text": text} for page, text in sorted(sources.items())]
    unrelated = check_unrelated_no(question, answer, sources) if found else None
    if unrelated:
        answer, found, pages, sources = unrelated, False, [], []
    answer = check_unfinished_yes(question, answer, sources)
    metrics.QUESTIONS.labels("answered" if found else "not_found", metrics.traffic(user["id"])).inc()
    answer_id = feedback.save_answer(user["id"], doc.name, question, answer, pages, sources, found)
    return {
        "answer_id": answer_id,
        "answer": answer,
        "pages": pages,
        "sources": sources,
        "questions_left": questions_left(user) - 1,
    }


@app.get("/api/history")
def history(user=Depends(auth.current_user)):
    """Earlier questions and answers, so they stay on the page after a reload,
    a restart or a new upload."""
    return {"answers": feedback.history(user["id"])}


@app.post("/api/feedback")
def give_feedback(body: Vote, user=Depends(auth.current_user)):
    if body.vote not in feedback.VOTES:
        raise HTTPException(400, "Vote up or down.")
    if body.reason is not None and body.reason not in feedback.REASONS:
        raise HTTPException(400, "Unknown reason.")
    if body.vote == "down" and body.reason is None:
        # A reason makes careless or mischievous thumbs-downs cost an extra click,
        # and tells the reviewer what to look for.
        raise HTTPException(400, "Say what went wrong.")
    if not feedback.vote(user["id"], body.answer_id, body.vote, body.reason, body.expected):
        raise HTTPException(404, "Answer not found.")
    metrics.seen(user["id"])
    return {"ok": True}


# Daily review of thumbs-downs (see review.py). Only emails in ADMIN_EMAILS get in.

def admin_user(user=Depends(auth.current_user)):
    if not review.is_admin(user):
        raise HTTPException(403, "Only admins can review answers. Add your email to ADMIN_EMAILS.")
    return user


@app.get("/review")
def review_page():
    return FileResponse(os.path.join(HERE, "static", "review.html"))


FILLER = {"must", "should", "will", "would", "could", "that", "this", "there", "their", "they", "your",
          "with", "from", "have", "been", "does", "document", "says", "according"}


def stem(word: str) -> str:
    """Rough word stem, so "giving" matches "give" and "months" matches "month"."""
    short = re.sub(r"(ing|ed|es|s|e)$", "", word)
    return short if len(short) >= 3 else word


def quote_supports(answer: str, quotes: list[dict]) -> bool:
    """True when the quotes shown under an answer back it up: every number in the
    answer is in them, and most of its other meaningful words are too.

    A first check for the reviewer, not a verdict: a thumbs-down on an answer
    its own quote supports is often a mistake (or mischief), so it can be
    dismissed quickly. The quote always comes from the cited page, so this asks
    whether the page says what the answer says."""
    if not quotes:
        return False
    claim = {stem(w) for w in words(re.sub(r"\[p\.[^\]]*\]", " ", answer))} - FILLER
    quoted = {stem(w) for q in quotes for w in words(q["text"])}
    numbers = {w for w in claim if any(ch.isdigit() for ch in w)}
    if len(claim) < 2 or not numbers <= quoted:
        return False
    return len(claim & quoted) / len(claim) >= 0.7


@app.get("/api/review")
def review_list(_=Depends(admin_user)):
    answers = feedback.to_review()
    for item in answers:
        item["quote_supports"] = quote_supports(item["answer"], item["quotes"])
    return {"answers": answers, "reminders": review.channels()}


@app.post("/api/review/{answer_id}")
def review_decide(answer_id: int, body: ReviewDecision, _=Depends(admin_user)):
    if body.action not in feedback.REVIEW_ACTIONS:
        raise HTTPException(400, "Approve or dismiss.")
    if not feedback.review(answer_id, body.action, body.expected, body.page):
        raise HTTPException(404, "Answer not found.")
    return {"ok": True, "left": feedback.to_review_count()}
