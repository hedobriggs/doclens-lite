# DocLens Lite

**Upload a PDF, ask a question, and get an answer with the exact quote and page number it came from.**

A small, readable example of retrieval-augmented generation (RAG) that runs on your own machine or a cheap cloud GPU with [Ollama](https://ollama.com). No API keys and no cost per question. It comes with sign-in, a per-user question limit, and live monitoring with Prometheus and Grafana, so you can run it as a public demo and watch how it's used.

![DocLens Lite answering "How much notice do I need to give to end the tenancy early?" from a sample tenancy agreement, citing page 3](docs/screenshot.png)

<details>
<summary>See it in motion</summary>

![Signing up, loading the sample tenancy agreement, typing a question and getting a cited answer](docs/demo.gif)

</details>

## Architecture

![DocLens Lite architecture: one RunPod GPU pod running the app, Ollama, Prometheus and Grafana, with the question flow, the monitoring and daily review loop, and the release flow](docs/architecture.png)

Everything runs in one container on one GPU machine: the app, Ollama (which runs the AI models), Prometheus and Grafana. No paid AI service is used. Follow the numbered arrows:

- **Blue, 1 to 6: answering a question.** The app cuts your PDF into short passages, finds the 4 that best match your question, and lets the AI answer using only those. You get the answer, the exact quote and the page.
- **Orange, 7 to 11: finding mistakes.** Every answer has a "Was this right?" button. Grafana shows usage, speed, errors and wrong answers. Every morning at 9, any answers marked wrong are emailed to the admin to check.
- **Green, 12 to 13: fixing them.** A fix is pushed to GitHub, tested automatically (including with the real AI model), and the new version goes live.

A step-by-step walkthrough of the diagram is on Medium: *link coming soon*.

## Try it

You need [Docker](https://docs.docker.com/get-docker/). Then:

```bash
git clone https://github.com/hedobriggs/doclens-lite.git
cd doclens-lite
docker compose up
```

- **The app**: open **http://localhost:8000**, create an account, click **Try a sample tenancy agreement**, and ask something.
- **The dashboard**: open **http://localhost:3000** and sign in as `admin` with password `doclens` (set your own with `GRAFANA_PASSWORD=... docker compose up`).
- **Prometheus**: open **http://localhost:9090** to look at the raw metrics and try your own queries. It is only reachable from your own computer.

Questions to try:

- *How much notice do I need to give to end the tenancy early?*
- *Can I keep a cat?*
- *How quickly must the landlord fix the heating?*
- *Is there a gym?* (it should say it could not find this)

The first start downloads two models (about 2.3 GB). After that it starts in seconds.

## Run it on a Mac

Ollama inside Docker on a Mac can't use the Mac's GPU and needs a lot of memory, so on a Mac it is better to use the [Ollama app](https://ollama.com/download) and run only the app, Prometheus and Grafana in Docker. [`docker-compose.mac.yml`](docker-compose.mac.yml) does that, with small memory limits, and [`mac.sh`](mac.sh) starts it.

**Will it fit on an 8 GB Mac?** Yes, if you close other big apps first. Roughly: macOS uses about 3 GB, the Ollama app with Llama 3.2 3B uses about 2.5 to 3 GB while it answers, and the three containers use about 0.5 GB (capped at 1.25 GB). Set Docker Desktop's memory to 2 GB so it doesn't hold on to more. On an Intel Mac an answer takes roughly 20 to 60 seconds, because the model runs on the CPU. On Apple Silicon it is much quicker.

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and the Ollama app. Then, in Terminal:

```bash
cd doclens-lite
bash mac.sh start
```

It checks that Docker and Ollama are running, downloads `llama3.2` and `nomic-embed-text` into Ollama if they are missing, starts everything and prints the links:

- App: **http://localhost:8000**
- Grafana: **http://localhost:3000** (user `admin`, password `doclens`)
- Prometheus: **http://localhost:9090**

Each account can ask 15 questions. To change that, for example to 10, run `QUESTIONS_PER_USER=10 bash mac.sh start` (it's remembered, and accounts that already exist get the new limit too). To give accounts their questions back, run `bash mac.sh reset-questions` (everyone) or `bash mac.sh reset-questions you@example.com` (one account). If someone forgets their password, `bash mac.sh reset-password them@example.com` prints a new one to give them (on RunPod: `cd /app && DB_PATH=/workspace/doclens/doclens.db /venv/bin/python auth.py reset-password them@example.com` in the web terminal).

`bash mac.sh stop` stops it (accounts and charts are kept), `bash mac.sh logs` shows the app's log, and `bash mac.sh status` shows what is running. By default everything is only reachable from the Mac itself.

On a Mac, the CPU and memory panels in Grafana show Docker's small Linux machine, not the whole Mac, and the GPU panels stay empty.

### Open it to other devices on your Wi-Fi

```bash
bash mac.sh start --lan
```

This lets other computers and phones on the same Wi-Fi open the app, Grafana and Prometheus. It prints the Mac's addresses, like `http://192.168.1.20:8000`, `:3000` and `:9090`. If macOS asks whether Docker may accept incoming connections, click **Allow**.

On the Wi-Fi, Prometheus asks for a user name and password: `admin` and the same password as Grafana. Anyone on the same Wi-Fi who knows that password can sign in, so pick your own instead of `doclens`:

```bash
GRAFANA_PASSWORD=pick-a-long-password bash mac.sh start --lan
```

The choice is remembered (in `~/.doclens-lite`), so a plain `bash mac.sh start` and the automatic deploy below keep it. To go back to this-Mac-only:

```bash
bash mac.sh start --local
```

It is plain `http`, which is fine on your home Wi-Fi. Don't use `--lan` on public Wi-Fi such as a café or a train.

### Redeploy on your Mac on every push

[`.github/workflows/mac-deploy.yml`](.github/workflows/mac-deploy.yml) restarts the Mac version with the newest code whenever something is pushed to `main`. It runs on a **self-hosted runner**, a small program from GitHub that sits on your Mac and waits for jobs. It's free. It only works while the Mac is on and awake; if it's asleep, the job waits and runs when it wakes (GitHub gives up after a day).

It only runs for pushes to `main` and the **Run workflow** button, never for pull requests, so if the repo is public, code from someone else's fork can't run on your Mac. Only people who can push to `main` can make it run something.

**One-time setup** (about 10 minutes):

1. On GitHub, open the repo, then **Settings → Actions → Runners → New self-hosted runner**, and pick **macOS** and **x64** (or **ARM64** on Apple Silicon).
2. Open Terminal and go to your home folder first:
   ```bash
   cd ~
   ```
3. Copy and paste the commands from the GitHub page one at a time, under **Download** and then **Configure**. When `./config.sh` asks questions, press Enter to accept each default, **except** for *"Enter any additional labels"*: type `doclens-mac` there.
4. Don't run `./run.sh`. Instead, make the runner start by itself whenever you log in:
   ```bash
   cd ~/actions-runner
   ./svc.sh install
   ./svc.sh start
   ```
5. Back on the GitHub page, the runner should show as **Idle** (green).
6. Test it: open the repo's **Actions** tab, click **Deploy to my Mac**, then **Run workflow**. When it goes green, open http://localhost:8000.

Docker Desktop has to be open for a deploy to work. In Docker Desktop's settings, tick **Start Docker Desktop when you sign in** so you don't have to remember. The deployed copy lives in `~/actions-runner/_work/doclens-lite/doclens-lite`, and it shares its accounts and charts with any other copy you start with `bash mac.sh start`.

To stop the automatic deploys: `cd ~/actions-runner && ./svc.sh stop`. To remove the runner completely: `./svc.sh uninstall`, then remove it on the GitHub Runners page.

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

Metrics are served on http://localhost:9100/metrics. Point your own Prometheus at it if you want the dashboard.

</details>

## Run it free in the cloud (GitHub Codespaces)

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/hedobriggs/doclens-lite?quickstart=1)

A free GitHub account is all you need: no card, no other sign-ups. GitHub gives every personal account [120 core-hours a month](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces) of Codespaces for free. This setup uses a 4-core machine, so that is about **30 hours a month**. Without a card on file GitHub simply stops it when the free hours run out; it never charges you.

There is no GPU, so the model (Llama 3.1 8B, as on RunPod) runs on the CPU. On a 4-core GitHub machine, answers about the sample tenancy agreement took **2 to 7 seconds** and were all right. Long PDFs take longer, and when several people ask at once they wait their turn. Fine for a demo; RunPod is the faster choice for a crowd.

1. Click the **Open in GitHub Codespaces** button above, then **Create new codespace**. It opens an editor in your browser.
2. Wait. The first start downloads the image and the two models (about 5 GB), roughly 5 minutes. It starts by itself; to watch, run `tail -f /workspaces/doclens-data/start.log` in the terminal. It says `DocLens Lite is ready on port 8000` when it is done.
3. Open the **PORTS** tab at the bottom. Right-click port **8000** → **Port Visibility** → **Public**. Copy its **Forwarded Address** (it looks like `https://<name>-8000.app.github.dev`). That is the link you share. Visitors may see a one-time GitHub notice first and click **Continue**.
4. Port **3000** is Grafana. Leave it **Private**: only you, signed in to GitHub, can open it. Sign in as `admin` with the password the terminal shows when you open it.

**Good to know**

- **It goes to sleep.** A codespace stops after 30 minutes without you using it (people using the app don't count). To make that longer, set **Default idle timeout** to 240 minutes at [github.com/settings/codespaces](https://github.com/settings/codespaces). To wake it, open [github.com/codespaces](https://github.com/codespaces) and click it: everything starts again by itself, with the same link.
- **Stop it** when you are done, to save hours: [github.com/codespaces](https://github.com/codespaces) → **⋯** → **Stop codespace**.
- **Your data stays.** Accounts, ratings and charts are kept in `/workspaces/doclens-data` through stops and restarts. Deleting the codespace deletes them. GitHub deletes a codespace that has been stopped for 30 days.
- **Settings** (optional): in the codespace terminal, run `code /workspaces/doclens-data/settings.env`, write one setting per line (for example `ADMIN_EMAILS=you@example.com`, `QUESTIONS_PER_USER=10`, `GRAFANA_PASSWORD=...` or the `SMTP_...` settings for the daily review reminder), save, then restart the codespace. The file stays out of the repository.
- **New version of the app?** In the codespace press F1 and run **Codespaces: Rebuild Container**. Your data is kept.

## Run it on a GPU in the cloud (RunPod)

RunPod runs one container per pod, so this repo also publishes a single image with everything inside (Ollama, the app, Prometheus and Grafana): `ghcr.io/hedobriggs/doclens-lite:latest`, built from [`runpod/Dockerfile`](runpod/Dockerfile). On a GPU, answers come back much faster than on a laptop CPU.

0. If the image is private (new GitHub packages are), RunPod can't download it. Either make it public: on GitHub open your profile, **Packages → doclens-lite → Package settings → Change visibility → Public**. Or keep it private and give RunPod a key: create a GitHub token (classic) with only `read:packages`, then in RunPod go to **Settings → Container Registry Authentication → Add Credential** and enter your GitHub user name and that token.
1. Sign in at [runpod.io](https://www.runpod.io) and add some credit.
2. Go to **Pods** and click **Deploy**.
3. Pick a GPU with 16 GB of memory or more. An **RTX A5000** (24 GB) was about $0.27 an hour when this was written, so a 72-hour run is roughly $20. See [current prices](https://www.runpod.io/pricing).
4. Click **Edit Template** (or **Change Template**, then start a blank one) and set:
   - **Container Image**: `ghcr.io/hedobriggs/doclens-lite:latest`
   - **Expose HTTP Ports**: `8000,3000,9090`
   - **Container Disk**: `20` GB
   - **Volume Disk**: `10` GB, mounted at `/workspace` (keeps models, accounts and monitoring data across restarts)
   - **Environment Variables**: `GRAFANA_PASSWORD` = a long password only you know. Optional: `QUESTIONS_PER_USER` (default 15).
5. Click **Deploy On-Demand**.
6. Open the pod's **Logs**. The first start downloads the models (a minute or two). Wait for `DocLens Lite is ready on port 8000`.
7. Click **Connect**:
   - **HTTP Service [Port 8000]** is the app, at `https://<pod-id>-8000.proxy.runpod.net`. This is the link you share.
   - **HTTP Service [Port 3000]** is Grafana. Sign in as `admin` with your `GRAFANA_PASSWORD`. The DocLens dashboard opens first and shows the last 72 hours.
   - **HTTP Service [Port 9090]** is Prometheus. Your browser asks for a user name and password: `admin` and your `GRAFANA_PASSWORD`.
8. **When you are done, stop paying**: click **Stop** to pause the pod (you then pay only for the volume, a few cents a month), or **Terminate** to delete it and stop all charges.

Anyone with the app link can create an account and use their question allowance, so only share the app link (keep the 3000 and 9090 links to yourself), and stop the pod when the run is over.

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

The RAG pipeline is the first 150 lines of [`app.py`](app.py). The page is plain HTML in [`static/index.html`](static/index.html).

## Sign-in and limits

[`auth.py`](auth.py) keeps accounts in a SQLite file. Passwords are hashed with scrypt and a random salt, sessions are random tokens in an HttpOnly cookie, and each account can ask `QUESTIONS_PER_USER` questions. Every user gets their own document. Set `ALLOW_SIGNUPS=false` to close sign-ups.

## Answer feedback

Under every answer people can click **👍 Yes** or **👎 No** ("Was this answer right?"), and after a 👎 say why: *Wrong answer*, *It's in the document* (search missed it), *Wrong page* or *Incomplete*. One vote per answer, and it can be changed.

[`feedback.py`](feedback.py) saves every answer in the SQLite file: the question, the answer, the cited pages and the quotes shown. It never saves the document itself. The page tells people their rating is saved to help improve answers.

Grafana shows the share marked correct, how many answers were rated, the share of answers rated, and the reasons for 👎. To get the list of 👎 answers as a spreadsheet (CSV), for working out what to fix:

```bash
# Docker Compose or the Mac version
docker compose exec app python feedback.py > thumbs-down.csv
docker compose exec app python feedback.py --all > all-answers.csv   # rated or not

# RunPod: in the pod's web terminal (Connect > Start Web Terminal)
cd /app && DB_PATH=/workspace/doclens/doclens.db /venv/bin/python feedback.py
```

The CSV includes each person's email, so treat it as private.

### Daily review of wrong answers

Every 👎 from a real person waits on the **Wrong answers to review** page (`/review`) until you decide:

- **Approve** when the answer really was wrong. Type the right answer and its page: it goes into your test set.
- **Dismiss** when the answer was fine, or not worth a test.

A 👎 is only saved once the person picks what went wrong (*Wrong answer*, *It's in the document*, *Wrong page* or *Incomplete*), and nothing changes until you approve it. To spot careless or mischievous ratings, a card is marked **Answer looks correct** when every number and most of the words in the answer appear in the quote from the cited page. It's a hint, not a verdict (it can't see a "not" that flips the meaning), so check the quote, then dismiss.

Only emails in `ADMIN_EMAILS` can open the page; they also see a *Review wrong answers* link next to *Sign out*. Grafana shows the count as **To review**.

**The reminder.** Each morning (9 AM UK time by default), if anything is waiting, DocLens Lite sends you one message: *"DocLens Lite: 3 wrong answers to review"* with a link to the page. Days with nothing to review send nothing, and once you've cleared the list the messages stop. The app sends it, so it only goes out while the app (or the RunPod pod) is running; if it was off at 9, it sends when it next starts that day.

Set up Telegram (free, no card):

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name. It replies with a **bot token**.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<token>/getUpdates` in a browser and copy the number after `"chat":{"id":`. That's your **chat id**.
3. Start DocLens Lite with these set (on RunPod: Edit Pod → Environment Variables):

```bash
ADMIN_EMAILS=you@example.com PUBLIC_URL=https://your-doclens-address \
TELEGRAM_BOT_TOKEN=123456:ABC... TELEGRAM_CHAT_ID=987654321 bash mac.sh start
```

Check it works now, without waiting for the morning: `docker compose exec app python review.py send-test` (RunPod web terminal: `cd /app && DB_PATH=/workspace/doclens/doclens.db /venv/bin/python review.py send-test`).

Email works too instead of (or as well as) Telegram: set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `REVIEW_EMAIL_TO` (for Gmail: `smtp.gmail.com`, port 587, and an app password).

Approved questions as JSON, in the same shape as [`tests/remote/questions.json`](tests/remote/questions.json):

```bash
docker compose exec app python feedback.py --approved > approved-questions.json
```

The document itself is never saved, so keep a copy of the PDF if you want to re-run an approved question later.

## Monitoring

![Grafana dashboard for DocLens Lite: accounts, active users, questions, answer time, errors, CPU, memory and GPU](docs/grafana.png)

```mermaid
flowchart LR
    U[Visitors] --> APP[DocLens Lite :8000]
    APP -->|/metrics :9100| P[(Prometheus<br/>7-day retention)]
    P --> G[Grafana :3000<br/>admin password]
    YOU[You] --> G
    YOU --> P
```

[`metrics.py`](metrics.py) exposes Prometheus metrics on port 9100, kept off the public port:

| Metric | What it tells you |
|---|---|
| `doclens_users` | Accounts created so far |
| `doclens_active_users` | People who used the app in the last 15 minutes |
| `doclens_daily_active_users`, `doclens_weekly_active_users` | People who used it in the last 24 hours / 7 days |
| `doclens_returning_users` | People who used it on 2 or more different days |
| `doclens_feedback_votes{vote}`, `doclens_feedback_reasons{reason}` | Answers marked right (`up`) or wrong (`down`), and why |
| `doclens_saved_answers` | Answers given (rated or not) |
| `doclens_signed_in_users` | People with a sign-in that hasn't expired (sign-ins last 7 days) |
| `doclens_signups_total`, `doclens_logins_total{result,traffic}` | Sign-ups (test accounts left out), sign-ins and wrong passwords |
| `doclens_questions_total{result,traffic}` | Questions: `answered`, `not_found`, `limit`, `error` (model not responding) |
| `doclens_answer_seconds{traffic}` | How long answers take (histogram, so median and slowest 5%) |
| `doclens_uploads_total{result,traffic}` | PDFs: `ok`, `rejected` (not a readable PDF), `failed` (model not responding) |
| `doclens_server_errors_total` | Requests that failed on the server (HTTP 5xx). Mistakes like wrong passwords are not counted |

`traffic` is `real` for people and `test` for the accounts of `scripts/remote_test.py`. The dashboard's **Traffic** drop-down shows real people by default.
| `doclens_cpu_percent`, `doclens_memory_*` | Machine CPU and memory |
| `doclens_gpu_percent`, `doclens_gpu_memory_*` | GPU use, read from `nvidia-smi` when there is a GPU |

Prometheus has its own page on port 9090, where you can type a query and see the numbers behind the dashboard. Some to try:

- `doclens_questions_total`: every question so far, split by result
- `rate(doclens_questions_total[5m])`: questions per second over the last 5 minutes
- `histogram_quantile(0.95, sum by (le) (rate(doclens_answer_seconds_bucket[15m])))`: the slowest 5% of answer times
- `up`: whether Prometheus can reach the app (1 means yes)

Under Docker Compose it is only reachable from your own computer. In the RunPod image it is open on port 9090 but asks for `admin` and the `GRAFANA_PASSWORD`, because Prometheus has no sign-in of its own and RunPod's port links are public.

Grafana is set up from files in [`monitoring/`](monitoring): the Prometheus data source and the dashboard load on start, nobody can sign up to Grafana, and anonymous access is off. The dashboard defaults to the last 72 hours and refreshes every 30 seconds. It is generated by [`scripts/make_dashboard.py`](scripts/make_dashboard.py), so the panels are easy to read and change.

## Project layout

```
app.py                         the RAG pipeline and the API
auth.py                        accounts, sessions and the question limit
feedback.py                    saved answers, thumbs up/down, the review list and the CSV export
review.py                      the daily "wrong answers to review" reminder (Telegram or email)
metrics.py                     Prometheus metrics
static/index.html              the page you see
static/review.html             the review page for admins (/review)
samples/tenancy-agreement.pdf  an invented 3-page agreement to try
monitoring/                    Prometheus config, Grafana data source and dashboard
docker-compose.yml             Ollama + models + app + Prometheus + Grafana
docker-compose.mac.yml         Mac version: uses the Ollama app, smaller memory limits
docker-compose.lan.yml         added by mac.sh --lan: opens the ports to your Wi-Fi
mac.sh                         start, stop and check the Mac version
.github/workflows/             tests, the RunPod image, screenshots and the Mac deploy
runpod/                        one image with everything inside, for RunPod
.devcontainer/                 runs that image in GitHub Codespaces
tests/                         tests that run without Ollama
scripts/                       sample PDF, dashboard, screenshots and the image check
```

## Settings

| Variable | Default | What it does |
|---|---|---|
| `OLLAMA_URL` | `http://localhost:11434` | Where Ollama runs |
| `CHAT_MODEL` | `llama3.2` | The model that writes answers |
| `EMBED_MODEL` | `nomic-embed-text` | The model that embeds passages |
| `QUESTIONS_PER_USER` | `15` | Questions each account can ask |
| `ALLOW_SIGNUPS` | `true` | Set to `false` to stop new accounts |
| `MAX_UPLOAD_MB` | `10` | Largest PDF accepted |
| `DB_PATH` | `data/doclens.db` | The SQLite file for accounts |
| `METRICS_PORT` | `9100` | Port for Prometheus metrics (`0` turns it off) |
| `ADMIN_EMAILS` | none | Comma-separated emails that can open `/review` |
| `PUBLIC_URL` | none | The address people open, so the reminder links to `/review` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | none | Where the daily review reminder goes |
| `REVIEW_HOUR`, `REVIEW_TIMEZONE` | `9`, `Europe/London` | When the reminder goes out |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `REVIEW_EMAIL_TO` | none, `587` | Email reminder instead of (or as well as) Telegram |
| `GRAFANA_PASSWORD` | `doclens` locally, random on RunPod if unset | Grafana `admin` password (and Prometheus's on RunPod) |

## Tests and CI

```bash
pip install -r requirements.txt pytest
pytest
```

The tests swap the two Ollama calls for simple fakes, so they run in about a second. They cover sign-up, sign-in, the question limit, password hashing and the metrics.

GitHub Actions also:

- **Tests** on every push.
- **Publish image**: builds the RunPod image, starts it, signs up three users, asks real questions, checks the numbers reached Prometheus and that Grafana and Prometheus refuse visitors without the password, and only then pushes the image.
- **Codespace check**: starts the Codespaces setup the way Codespaces does, on a 4-core machine, runs the same checks, times answers on the CPU, and checks the data survives a restart.
- **Deploy to my Mac**: on every push to `main`, restarts the Mac version on your own Mac through a self-hosted runner (see above).
- **Demo screenshot**: runs the real model on a GitHub runner, asks the sample question in a browser and commits the screenshot and GIF above.
- **Test a live server**: tests a running copy, for example your RunPod pod (see below).

### Test a running server

`scripts/remote_test.py` uses a running DocLens Lite the way real users would:

- It checks sign-up and sign-in, including what must be refused: bad emails, short passwords, signing up twice, wrong passwords, non-PDF and broken uploads, empty questions, and rating someone else's answer.
- It then makes 10 test accounts and runs 5 of them at the same time. Each account loads the sample tenancy agreement or an invented staff handbook (`tests/remote/`) and asks 15 questions: 5 plain ones, 5 that need some thinking and 5 edge cases (not in the document, false premises, nonsense, prompt injection).
- Last, it checks that the question limit is enforced.

Each account gets its own random mix of 15 questions from the bank (5 valid, 5 smart, 5 edge, across both documents). Every account also runs the sign-up and sign-in edge cases itself. With `--ramp 5,10,20,40`, accounts start in waves, and the report shows answer times for each level of how many people were asking at once. Scoring is strict: an answer counts as right only if it has the expected fact and cites the expected page (see `expected` and `page` in `tests/remote/questions.json`). The test also rates every answer in the app with 👍/👎. Wrong answers are saved with the expected answer, so `python feedback.py --tests` exports them for tuning. Grafana shows them as **Test accuracy**, kept apart from real people's ratings. The report lists every check, every question with its expected answer, and every answer the app gave. It is saved to `remote-test-report.md`, with every answer also in `remote-test-report.json`.

The easiest way to run it is **Actions → Test a live server → Run workflow**, with your app's address (the RunPod port 8000 link). The report appears on the run's page. Or, from a computer with Python 3:

```bash
python3 scripts/remote_test.py https://abc123-8000.proxy.runpod.net --accounts 40 --ramp 5,10,20,40
```

Test accounts are named `doclens-test-…@example.com`. Grafana's user numbers (accounts, new accounts, current users) leave them out. Each one uses its whole question allowance. You can keep them, so their ratings stay in Test accuracy, or delete them with their ratings: on the Mac with `bash mac.sh delete-test-accounts`, or in the RunPod web terminal with `cd /app && DB_PATH=/workspace/doclens/doclens.db /venv/bin/python auth.py delete-test-accounts`. To use your own questions, copy `tests/remote/questions.json` and pass `--questions my-questions.json`. Keep a personal document such as a CV out of the repo.

## Limits

This is a learning project, kept small on purpose. Documents are held in memory (one per user) and are gone after a restart. There is no email verification or self-service password reset (whoever runs it can set a new password with `auth.py reset-password`), scanned PDFs aren't read (no OCR), and a 3B model can still get things wrong, which is why every answer shows its source sentence so you can check it.

## License

MIT
