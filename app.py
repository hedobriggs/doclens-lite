"""DocLens Lite: ask a PDF a question and get an answer that cites its pages.

The whole pipeline lives in this file:
  1. read    - pull the text out of every PDF page
  2. chunk   - split each page into small overlapping passages
  3. embed   - turn each passage into a vector with a local Ollama model
  4. search  - find the passages closest to the question
  5. answer  - ask a local LLM to answer from those passages only, citing pages
"""

import io
import os
import re
from dataclasses import dataclass

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pypdf import PdfReader

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
CHAT_MODEL = os.getenv("CHAT_MODEL", "llama3.2")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
CHUNK_SIZE = 700  # characters per passage
CHUNK_OVERLAP = 150  # characters shared by neighbouring passages
TOP_K = 4  # passages given to the LLM
HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_PDF = os.path.join(HERE, "samples", "tenancy-agreement.pdf")

NOT_FOUND = "I could not find this in the document."
PROMPT = """You answer questions about a document using ONLY the passages below.
Each passage starts with its page number.
Rules:
- Answer in one to three plain sentences.
- After each fact, cite its page like [p. 2].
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
    """The one PDF currently loaded, kept in memory."""

    def __init__(self) -> None:
        self.name: str | None = None
        self.chunks: list[Chunk] = []
        self.vectors: np.ndarray | None = None


doc = Document()
app = FastAPI(title="DocLens Lite")


# 1. read ---------------------------------------------------------------------
def read_pages(pdf_bytes: bytes) -> list[str]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return [re.sub(r"\s+", " ", page.extract_text() or "").strip() for page in reader.pages]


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
def search(question: str, k: int = TOP_K) -> list[Chunk]:
    scores = doc.vectors @ embed([question])[0]  # cosine similarity
    best = np.argsort(scores)[::-1][:k]
    return [doc.chunks[i] for i in sorted(best)]  # keep reading order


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
    return {w for w in re.findall(r"[a-z0-9£]+", text.lower()) if len(w) > 3 or w.isdigit()}


def best_quote(passage: str, answer: str) -> str:
    """The sentence of a passage that shares the most words with the answer."""
    sentences = re.split(r"(?<=[.!?])\s+", passage)
    target = words(answer)
    return max(sentences, key=lambda sentence: len(words(sentence) & target)).strip()


# API -------------------------------------------------------------------------
class Question(BaseModel):
    question: str


@app.get("/")
def home():
    return FileResponse(os.path.join(HERE, "static", "index.html"))


def load_pdf(name: str, pdf_bytes: bytes) -> dict:
    try:
        pages = read_pages(pdf_bytes)
    except Exception:
        raise HTTPException(400, "That file could not be read as a PDF.")
    chunks = split_into_chunks(pages)
    if not chunks:
        raise HTTPException(400, "No text found. Scanned PDFs need OCR first.")
    doc.name, doc.chunks, doc.vectors = name, chunks, embed([c.text for c in chunks])
    return {"name": name, "pages": len(pages), "passages": len(chunks)}


@app.post("/api/upload")
async def upload(file: UploadFile):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a PDF file.")
    return load_pdf(file.filename, await file.read())


@app.post("/api/sample")
def load_sample():
    with open(SAMPLE_PDF, "rb") as f:
        return load_pdf("tenancy-agreement.pdf", f.read())


@app.post("/api/ask")
def ask(body: Question):
    if doc.vectors is None:
        raise HTTPException(400, "Upload a PDF first.")
    question = body.question.strip()
    if not question:
        raise HTTPException(400, "Type a question.")
    passages = search(question)
    answer = generate_answer(question, passages)
    found = NOT_FOUND.lower() not in answer.lower()
    pages = cited_pages(answer) if found else []
    sources = {}
    for c in passages:
        if found and c.page in pages:
            quote = best_quote(c.text, answer)
            if len(words(quote) & words(answer)) > len(words(sources.get(c.page, "")) & words(answer)):
                sources[c.page] = quote
    sources = [{"page": page, "text": text} for page, text in sorted(sources.items())]
    return {"answer": answer, "pages": pages, "sources": sources}
