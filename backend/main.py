"""FastAPI backend for the Fauji Food Vertical AI Brain React UI.

Run with:  python -m uvicorn backend.main:app --port 8001
"""

from dotenv import load_dotenv

load_dotenv()  # must run before any of the auth env vars below are read

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from backend.access_control import (
    employee_folder_name,
    find_owning_employee_folder,
    get_accessible_filenames,
)
from backend.admin import router as admin_router
from backend.auth import get_current_user
from backend.auth import router as auth_router
from backend.conversations import router as conversations_router
from backend.data_files import router as data_files_router
from backend.db import (
    add_message,
    get_all_file_metadata,
    get_conversation,
    init_db,
    record_file_upload,
    set_file_metadata,
)
from backend.local_auth import router as local_auth_router
from src.agent import MODEL, answer
from src.file_types import detect_file_type
from src.generic_index import build_chunk_index
from src.ingest import DATA_DIR

# _state["chunk_index_cache"] holds one built (embedded) chunk index per
# distinct accessible-files set, since embedding is the expensive step -
# see ACCESS-CONTROL.md's "Performance & caching" section for why this is
# safe to cache (and when it's invalidated). Nothing in this app ever
# answers a query from anything outside that scope, including to decide
# how to respond to an out-of-scope question - see ACCESS-CONTROL.md's
# "Queries never reference data outside the asker's scope."
#
# _state["answer_cache"] holds final generated answers, keyed by (the same
# accessible-files frozenset used above, normalized question text) - so a
# repeated question only ever hits the cache if BOTH the asker's exact
# access scope and the question text match. Two users with different
# accessible files can never share a cache entry, even if they ask the
# identical question.
_state: dict = {}


def _refresh_state():
    """Re-run after any file is added to/removed from data/ so the
    running process picks up the change without needing a restart."""
    _state["chunk_index_cache"] = {}
    _state["answer_cache"] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    _state["chunk_index_cache"] = {}
    _state["answer_cache"] = {}
    yield
    _state.clear()


app = FastAPI(title="Fauji Food Vertical AI Brain API", lifespan=lifespan)

# "production" enables the cross-origin cookie settings needed once the
# frontend (Vercel) and backend (a separate server) are on different
# domains - see DEPLOYMENT.md and SETUP.md. Locally, the Vite dev proxy
# makes everything same-origin, so the simpler same-site settings apply.
APP_ENV = os.environ.get("APP_ENV", "development")
IS_PRODUCTION = APP_ENV == "production"

SESSION_SECRET_KEY = os.environ.get("SESSION_SECRET_KEY")
if not SESSION_SECRET_KEY:
    if IS_PRODUCTION:
        raise RuntimeError("SESSION_SECRET_KEY must be set in production - see SETUP.md")
    SESSION_SECRET_KEY = "dev-insecure-secret-change-me"
    print("WARNING: SESSION_SECRET_KEY not set - using an insecure local-dev default.")

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET_KEY,
    max_age=8 * 60 * 60,  # 8-hour session expiry
    same_site="none" if IS_PRODUCTION else "lax",
    https_only=IS_PRODUCTION,
)

# In production this is set via the systemd EnvironmentFile (see
# deploy/sales-agent-backend.service) to the real Vercel frontend URL.
ALLOWED_ORIGINS = os.environ.get(
    "ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,  # required for the session cookie to cross origins
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(local_auth_router)
app.include_router(admin_router)
app.include_router(data_files_router)
app.include_router(conversations_router)


class ChatRequest(BaseModel):
    question: str
    conversation_id: int | None = None  # None: answer without saving history


class ChatResponse(BaseModel):
    answer: str
    conversation_id: int | None = None


def _resolve_data_paths(filenames: set[str]) -> list[Path]:
    """Turn get_accessible_filenames()'s returned names (relative to
    data/, no path component) into actual Paths - needed now that
    src/generic_index.py reads files directly rather than filtering a
    pre-built master_df by source_file."""
    paths = []
    for name in filenames:
        owning_folder = find_owning_employee_folder(name, DATA_DIR)
        path = (DATA_DIR / "employees" / owning_folder / name) if owning_folder else (DATA_DIR / name)
        if path.is_file():
            paths.append(path)
    return paths


def _scope_cache_key(user: dict) -> frozenset:
    """The exact set of files `user` can see right now, as a hashable
    cache key - identical for two calls iff the asker's access scope is
    identical, so this doubles as both the chunk-index cache key and (with
    a question appended) the answer cache key below."""
    return frozenset(_resolve_data_paths(get_accessible_filenames(user, DATA_DIR)))


def _scoped_chunk_index(user: dict):
    """One combined, auto-categorized chunk index (src/generic_index.py)
    built from every file `user` can see under data/ - sales reports,
    finance sheets, HR documents, anything, no separate per-type
    pipeline. Folds in whatever optional description/period/category
    metadata (backend/db.py's file_metadata table) each file was uploaded
    with, so a user's own context ends up in the chunk text chat actually
    retrieves from - see src/generic_index.py's build_chunk_index."""
    cache_key = _scope_cache_key(user)
    cache = _state["chunk_index_cache"]
    if cache_key not in cache:
        file_metadata = {k: dict(v) for k, v in get_all_file_metadata().items()}
        cache[cache_key] = build_chunk_index(sorted(cache_key, key=str), file_metadata)
    return cache[cache_key]


@app.get("/api/me")
def me(user: dict = Depends(get_current_user)):
    return user


@app.get("/api/stats")
def stats(user: dict = Depends(get_current_user)):
    """No more fixed "rows/months/categories" breakdown - those were
    sales-specific concepts. Reports what generalizes to any file: how
    many accessible files and retrieval chunks chat can draw on."""
    index_df = _scoped_chunk_index(user)
    file_count = len(_resolve_data_paths(get_accessible_filenames(user, DATA_DIR)))
    return {
        "files": file_count,
        "chunks": int(len(index_df)),
        "model": MODEL,
    }


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest, user: dict = Depends(get_current_user)):
    # One unified, auto-categorized index (src/generic_index.py) scoped to
    # exactly what `user` is permitted to see - tabular data (sales,
    # finance, anything spreadsheet-shaped) and general documents alike,
    # no separate pipelines to pick between. No step anywhere compares
    # against or reasons about anything outside that scope, including to
    # decide how to respond to an out-of-scope question - see
    # ACCESS-CONTROL.md's "Queries never reference data outside the
    # asker's scope."
    conversation_id = req.conversation_id
    if conversation_id is not None:
        convo = get_conversation(conversation_id)
        if convo is None or convo["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="No such conversation.")

    scope_key = _scope_cache_key(user)
    normalized_question = " ".join(req.question.strip().lower().split())
    answer_cache = _state["answer_cache"]
    answer_cache_key = (scope_key, normalized_question)

    if answer_cache_key in answer_cache:
        response_text = answer_cache[answer_cache_key]
    else:
        index_df = _scoped_chunk_index(user)
        if index_df.empty:
            response_text = (
                "There's no data available to you yet - ask your manager, "
                "or upload a report/document to get started."
            )
        else:
            response_text = answer(req.question, index_df)
        answer_cache[answer_cache_key] = response_text

    if conversation_id is not None:
        add_message(conversation_id, "user", req.question)
        add_message(conversation_id, "assistant", response_text)

    return ChatResponse(answer=response_text, conversation_id=conversation_id)


def _is_plain_text(file_bytes: bytes) -> bool:
    """.txt has no binary signature to detect by (src/file_types.py only
    recognizes xlsx/pdf/docx) - a real text file decodes cleanly as UTF-8
    and isn't one of those three formats; anything else that fails to
    decode is a genuinely unsupported binary file, not text."""
    if detect_file_type(file_bytes) != "unknown":
        return False
    try:
        file_bytes.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def _save_generic_file(
    file_bytes: bytes,
    filename: str,
    user: dict,
    description: str | None = None,
    period: str | None = None,
    category: str | None = None,
) -> dict:
    """Save-as-is with auto-disambiguation, no month/schema/category
    requirement - the one save path for every upload, sales report or
    otherwise. src/generic_index.py reads the file straight off disk at
    chat time with no hardcoded schema, so nothing here needs to know or
    care what's actually inside it. A same-named re-upload is kept as a
    separate `_2`-suffixed file rather than replacing the original - if
    that's actually a corrected report for a period already uploaded, the
    old one should be deleted (Data page) so its numbers don't get
    double-counted alongside the new one.

    description/period/category are the optional upload-time fields a
    user can fill in (see frontend/src/UploadDetailsModal.jsx) - stored
    against the FINAL saved filename (after disambiguation) so they stay
    attached to the right file even if it got renamed."""
    folder = DATA_DIR / "employees" / employee_folder_name(user)
    folder.mkdir(parents=True, exist_ok=True)
    target_path = folder / filename
    if target_path.exists():
        stem, suffix = target_path.stem, target_path.suffix
        n = 2
        while (folder / f"{stem}_{n}{suffix}").exists():
            n += 1
        target_path = folder / f"{stem}_{n}{suffix}"
    target_path.write_bytes(file_bytes)
    record_file_upload(target_path.name, user["id"])
    description = (description or "").strip() or None
    period = (period or "").strip() or None
    category = (category or "").strip() or None
    if description or period or category:
        set_file_metadata(target_path.name, description, period, category)
    _refresh_state()
    return {"status": "saved", "summary": f"**Saved** `{target_path.name}`."}


@app.post("/api/upload")
async def upload(
    file: UploadFile = File(...),
    description: str | None = Form(None),
    period: str | None = Form(None),
    category: str | None = Form(None),
    user: dict = Depends(get_current_user),
):
    file_bytes = await file.read()

    # No month/schema/category requirement for anything, including a
    # Cereals/Dairy-shaped sales report - every upload just saves as-is
    # (auto-disambiguated if the name collides) and src/generic_index.py
    # figures out its structure generically at chat time, with no naming
    # convention or recognized-category gate in front of it. The only
    # thing still checked here is whether the bytes are actually one of
    # the supported formats at all. description/period/category are
    # optional, user-typed context from the upload details popup - folded
    # into the actual chunk text chat retrieves from, not just stored for
    # display - see _scoped_chunk_index/src/generic_index.py.
    if not _is_plain_text(file_bytes) and detect_file_type(file_bytes) == "unknown":
        return {
            "status": "error",
            "message": f"{file.filename} isn't a supported file type - only "
            "Excel (.xlsx), PDF, Word (.docx), and plain text are.",
        }

    return _save_generic_file(file_bytes, file.filename, user, description, period, category)
