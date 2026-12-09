# DocLens Lite

**Ask a PDF a question. Get a short answer and the page it came from.**

A small, readable example of retrieval-augmented generation (RAG) that runs entirely on your own computer with [Ollama](https://ollama.com). No API keys, no cloud, no cost per question.

![DocLens Lite answering "How much notice do I need to give to end the tenancy early?" from a sample tenancy agreement, citing page 3](docs/screenshot.png)

<details>
<summary>See it in motion</summary>

![Loading the sample tenancy agreement, typing a question and getting a cited answer](docs/demo.gif)

</details>

## Try it

You need [Docker](https://docs.docker.com/get-docker/). Then:

```bash
git clone https://github.com/hedobriggs/doclens-lite.git
cd doclens-lite
docker compose up
```

Open **http://localhost:8000**, click **Try a sample tenancy agreement**, and ask something like:

- *How much notice do I need to give to end the tenancy early?*
- *Can I keep a cat?*
- *How quickly must the landlord fix the heating?*
- *Is there a gym?* (it should say it could not find this)

The first start downloads two models (about 2.3 GB). After that it starts in seconds.

<details>
<summary>Run it without Docker</summary>

Install [Ollama](https://ollama.com/download), then:

```bash
ollama pull llama3.2
ollama pull nomic-embed-text
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --port 8000
```

</details>

## How it works

```mermaid
flowchart LR
    A[PDF] -->|1. read each page| B[Page text]
    B -->|2. split into passages| C[Passages<br/>with page numbers]
    C -->|3. embed| D[(Vectors<br/>in memory)]
    Q[Your question] -->|embed| S{4. find the<br/>closest passages}
    D --> S
    S -->|top 4 passages| L[5. Llama 3.2<br/>via Ollama]
    L --> R[Answer with<br/>page citations]
```

1. **Read**: `pypdf` pulls the text out of every page.
2. **Split**: each page is cut into overlapping passages of about 700 characters, and each passage remembers its page number.
3. **Embed**: `nomic-embed-text` turns every passage into a vector, a list of numbers that captures its meaning.
4. **Search**: the question is embedded the same way, and the four passages closest to it are picked (cosine similarity, plain NumPy).
5. **Answer**: `llama3.2` gets only those passages and is told to answer from them, cite pages like `[p. 3]`, and say *"I could not find this in the document"* when the answer is not there. The app then shows the sentence from each cited page that backs the answer.

The whole pipeline is one file, [`app.py`](app.py), under 200 lines. The page is plain HTML in [`static/index.html`](static/index.html).

## Project layout

```
app.py                      the RAG pipeline and the API
static/index.html           the page you see
samples/tenancy-agreement.pdf   an invented 3-page agreement to try
tests/                      tests that run without Ollama
scripts/make_sample_pdf.py  rebuilds the sample PDF
scripts/screenshot.py       takes the screenshot above
docker-compose.yml          Ollama + model download + the app
```

## Settings

| Variable | Default | What it does |
|---|---|---|
| `OLLAMA_URL` | `http://localhost:11434` | Where Ollama runs |
| `CHAT_MODEL` | `llama3.2` | The model that writes answers |
| `EMBED_MODEL` | `nomic-embed-text` | The model that embeds passages |

## Tests

```bash
pip install -r requirements.txt pytest
pytest
```

The tests swap the two Ollama calls for simple fakes, so they run in under a second.

## Limits

This is a learning project, kept small on purpose. It holds one PDF at a time in memory, does not read scanned PDFs (no OCR), and a 3B model can still get things wrong, which is why every answer shows its source sentence so you can check it.

## License

MIT
