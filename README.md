# Fauji Food Vertical AI Brain

Ask natural-language questions about any uploaded file in `data/` - sales
reports, finance sheets, HR policies, contracts, anything - and get
answers grounded in the real content: exact pandas-computed totals for
tabular data, cited excerpts for documents.

Runs **entirely locally and free** — no API keys, no cloud calls, no data
leaving this machine. It uses a local embedding model (sentence-transformers)
for retrieval and a local LLM via [Ollama](https://ollama.com) for the actual
answers.

## How it works (RAG pipeline)

1. **Ingest** (`src/ingest.py`) — loads every report in `data/` (Excel
   `.xlsx`, PDF, or Word `.docx` — see "Adding new monthly reports" below),
   cleans and normalizes the Cereals/Dairy data into one tidy pandas
   DataFrame (~55K transaction rows), cached to `cache/master_sales.parquet`.
2. **Summarize** (`src/summarize.py`) — instead of embedding raw rows (too
   many, too noisy), pandas `groupby` aggregations turn the raw data into a
   few hundred natural-language summaries: totals by month/brand, by
   month/channel, by month/category, brand trends over time, and top
   customers. Every number in a summary is a real pandas calculation.
3. **Embed** (`src/embeddings.py`) — each summary is turned into a vector
   using a local `sentence-transformers` model (`all-MiniLM-L6-v2`, no API
   key needed). Cached to `cache/chunks.parquet`.
4. **Retrieve** (`src/index.py`) — when you ask a question, it's embedded
   with the same model and compared (cosine similarity) against every
   summary to find the most relevant ones.
5. **Generate** (`src/agent.py`) — the top matches are sent to a local LLM
   running via Ollama (`qwen2.5:3b`) as context, with instructions to answer
   only from that context and cite the figures used.

There are three ways to use the pipeline:
- **`backend/main.py`** — a FastAPI server exposing the pipeline over HTTP,
  used by the React UI.
- **`frontend/`** — a React (Vite) chat interface that talks to the backend.
- **`src/chat.py`** — a plain command-line chat loop, no server needed.

## Setup

1. **Install [Ollama](https://ollama.com/download)** (already done on this
   machine) and pull the model used by the agent:
   ```
   ollama pull qwen2.5:3b
   ```
   Ollama runs as a background service once installed — no need to start
   anything manually.

2. **Python side** — activate the virtual environment (already created in
   `venv/`) and install dependencies:
   ```
   venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. **Frontend side** — install the React app's dependencies (already done
   once, only needed again if `frontend/node_modules` is deleted):
   ```
   cd frontend
   npm install
   ```

## Run it

**Web UI** — needs two terminals running at the same time:

Terminal 1 (backend API, from the project root):
```
venv\Scripts\activate
python -m uvicorn backend.main:app --port 8001
```

Terminal 2 (React dev server):
```
cd frontend
npm run dev
```

Then open **http://localhost:5173** in your browser.

**Command line**, if you'd rather not run a UI at all:
```
venv\Scripts\activate
python -m src.chat
```

The first run of any of these builds the index (parses the report files,
computes summaries, generates embeddings) — this takes a bit. Every run
after that is instant because the index is cached in `cache/`. Answers
themselves take a few seconds to a couple of minutes since the model runs
on CPU.

Example questions:
- "What were total net sales for Cereals in April 2026?"
- "Which Dairy brand performed best in May?"
- "How did the Coated brand trend from January to June?"
- "Who were the top customers for Cereals in March?"

## Adding new monthly reports

Easiest way: attach the file in the chat UI (drag-and-drop or the `+`
button) - it validates and merges automatically, with an auto-generated
summary. See `DEPLOYMENT.md`'s "After deployment" section for the
production equivalent.

**Supported formats**: Excel (`.xlsx`), PDF, and Word (`.docx`) - detected
from the file's actual content, not its name. Excel needs sheets named
`Cereals`/`Dairy` (the header row is detected automatically, so it doesn't
have to be a fixed row); PDF/Word need the same columns as a table, with
a "Cereals" or "Dairy" heading nearby so the right one gets picked -
otherwise you'll be asked to confirm. A Word document with the sales data
written as prose rather than a real table isn't parsed automatically yet
(see `src/docx_ingest.py`) - it comes back as 0 rows with the extracted
text shown for manual review, rather than risk fabricating figures from
free text with no real sample to validate against.

You can also drop a file directly into `data/` (same rules as above). The
next time you run the agent, it will notice the new file is newer than the
cache and rebuild automatically. If you ever want to force a full rebuild,
just delete the `cache/` folder.

## Checking accuracy

Two evaluation scripts, checking two different things:

- **`eval_accuracy.py`** - does the agent give the *right numbers*? Runs a
  diverse sample of questions against the live agent and grades each one
  against ground truth computed independently via pandas straight from
  the current dataset (not from the agent's own output). Useful after any
  change to `src/summarize.py`, `src/agent.py`, or `src/index.py`.
- **`eval_rbac_accuracy.py`** - does access control actually hold end to
  end? For every real employee in the current hierarchy, checks that the
  live chat pipeline answers correctly about their own data and, just as
  importantly, never leaks a real figure when asked about data outside
  their accessible branch. See `ACCESS-CONTROL.md`'s "Testing" section
  for what a leak vs. a correct refusal looks like in the output.

```
python eval_accuracy.py
python eval_rbac_accuracy.py          # full N^2 matrix across all employees
python eval_rbac_accuracy.py --quick  # self-access + one in/out-of-scope pair each
```
Both take a while - each question is a real local Ollama call (roughly
15-40s apiece with the current `qwen2.5:3b` model, more for broader
whole-dataset questions), so `eval_accuracy.py` is easily 10-20 minutes
and `eval_rbac_accuracy.py`'s full matrix scales with the *square* of the
employee count (`--quick` avoids that). Both print a pass/fail per
question and a final accuracy percentage.

## Swapping in Claude instead (optional, better answer quality)

If you later get an Anthropic API key, you can get noticeably better
answers by swapping `src/agent.py` to call the Claude API
(`anthropic.Anthropic().messages.create(model="claude-opus-5", ...)`)
instead of `ollama.chat(...)` — everything else (ingest, summarize, embed,
retrieve, backend, frontend) stays exactly the same, since only the final
generation step changes.

## Project structure

```
data/                  monthly sales reports (Excel/PDF/Word, input, not modified)
cache/                 generated: cleaned data + embeddings (safe to delete)
deploy/                systemd unit + nginx config templates for the backend server
DEPLOYMENT.md          full deployment runbook (Vercel frontend + self-hosted backend)
ACCESS-CONTROL.md      RBAC model - hierarchy, admin profile creation, file scoping
eval_accuracy.py       answer-correctness evaluation - see "Checking accuracy" above
eval_rbac_accuracy.py  RBAC scoping evaluation - see "Checking accuracy" above
scripts/
  bulk_import_users.py bulk-create employee accounts from an explicit CSV
  make_admin.py         one-time bootstrap for the first admin - see SETUP.md
backend/
  main.py              FastAPI server: /api/stats, /api/chat, /api/upload(/resolve)
  admin.py             admin-only profile create/edit/delete, linked to M365
  data_files.py         per-user data-folder viewing/management
  auth.py / local_auth.py   Microsoft SSO / email-password sign-in
  graph_client.py       read-only Microsoft Graph helper
  uploads.py           upload staging, filename disambiguation, summary text
frontend/              React (Vite) UI
  src/App.jsx           top-level state, page switching
  src/Sidebar.jsx        collapsible left nav (Chat/Data/Admin, access-based)
  src/ChatView.jsx       chat interface + file upload
  src/DataPage.jsx       per-user data-folder viewing/management
  src/AdminPanel.jsx     admin profile create/edit/delete
  src/App.css            layout + component styles (glassmorphism theme)
  src/index.css          base theme tokens, font stack
src/
  ingest.py            load + clean report files -> one DataFrame; upload validation
  file_types.py         signature-based file-type detection (xlsx/pdf/docx)
  pdf_ingest.py          PDF table extraction
  docx_ingest.py         Word table extraction
  summarize.py         pandas aggregations -> text summary chunks
  embeddings.py         local embedding model wrapper
  index.py             build/cache the embedded index; hybrid retrieval
  agent.py             retrieval + local Ollama call
  chat.py              command-line chat loop
```
