"""Tests that run without Ollama: the two model calls are replaced by simple fakes."""

import re
import zlib

import numpy as np
import pytest
from fastapi.testclient import TestClient

import app


def fake_embed(texts):
    """Bag-of-words vectors: good enough to find the passage that shares words."""
    vectors = np.zeros((len(texts), 512), dtype=np.float32)
    for row, text in enumerate(texts):
        for word in re.findall(r"[a-z]+", text.lower()):
            vectors[row, zlib.crc32(word.encode()) % 512] += 1
    return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app, "embed", fake_embed)
    app.doc.__init__()
    return TestClient(app.app)


def test_ask_before_upload_is_refused(client):
    assert client.post("/api/ask", json={"question": "Rent?"}).status_code == 400


def test_upload_rejects_non_pdf(client):
    response = client.post("/api/upload", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert response.status_code == 400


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
