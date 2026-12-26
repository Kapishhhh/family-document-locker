"""Family Document Locker - a private cloud vault for a family's important papers.

Storage : private Amazon S3 bucket, encrypted at rest (or a local folder for learning)
Access  : EC2 uses an IAM role (no keys in code); every family has its own login
Sharing : time-limited presigned URLs
"""
import io
import json
import logging
import os
import re
import secrets
import socket
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from folder_db import FolderDatabase
from security import DUMMY_HASH, hash_password, make_token, read_token, verify_password
from storage import LocalStorage, S3Storage, StorageError

log = logging.getLogger("locker")
BASE_DIR = Path(__file__).parent

# ---------------- configuration ----------------
S3_BUCKET = os.getenv("S3_BUCKET_NAME", "")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
BACKEND = os.getenv("STORAGE_BACKEND") or ("s3" if S3_BUCKET else "local")
DATA_DIR = os.getenv("DATA_DIR", str(BASE_DIR / "data"))
SECRET_KEY = os.getenv("SECRET_KEY", "")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(32)
    log.warning("SECRET_KEY not set: logins will reset every time the app restarts. Set it in production.")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"  # set to 1 once you serve over HTTPS
ALLOW_REGISTRATION = os.getenv("ALLOW_REGISTRATION", "1") == "1"
SESSION_SECONDS = 8 * 3600
SHARE_EXPIRY_SECONDS = int(os.getenv("SHARE_EXPIRY_SECONDS", "300"))  # 5 minutes
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
EXPIRING_SOON_DAYS = 30
MAX_FILES_PER_UPLOAD = 20
MAX_BATCH_BYTES = 60 * 1024 * 1024
MAX_ZIP_BYTES = 150 * 1024 * 1024
SHARE_CHOICES_MINUTES = [5, 30, 60]
MAX_FOLDERS = 200
ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx", ".txt"}
DOC_TYPES = ["Citizenship", "Land / Property", "School / Education", "Passport", "Driving License",
             "Medical", "Insurance", "Bank / Finance", "Other"]
USERNAME_RE = re.compile(r"^[a-z0-9_]{3,30}$")
ID_RE = re.compile(r"^[0-9a-f]{8}$")
MAX_FAILS, FAIL_WINDOW = 5, 300  # lock a username for 5 minutes after 5 wrong passwords


# ---------------- storage ----------------
def _local_link(key: str, filename: str, expires: int) -> str:
    token = make_token(SECRET_KEY, {"k": key, "f": filename}, expires)
    return f"/local-download?token={token}"


if BACKEND == "s3":
    if not S3_BUCKET:
        raise RuntimeError("STORAGE_BACKEND=s3 needs S3_BUCKET_NAME to be set.")
    storage = S3Storage(S3_BUCKET, AWS_REGION)
else:
    storage = LocalStorage(DATA_DIR, _local_link)

folder_db = FolderDatabase() if os.getenv("DATABASE_URL") or os.getenv("DATABASE_CREDENTIALS") else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    if folder_db is not None:
        await run_in_threadpool(folder_db.initialize)
    yield


app = FastAPI(title="Family Document Locker API", version="1.0.0", lifespan=lifespan)
_failed: Dict[str, List[float]] = {}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path in ("/docs", "/redoc"):
        # Swagger UI loads its script and styles from a CDN and starts with a small inline script,
        # so the API documentation pages get a looser policy. The app itself keeps the strict one.
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com https://cdn.jsdelivr.net; "
            "worker-src blob:; frame-ancestors 'none'")
    else:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'")
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(StorageError)
async def storage_error_handler(request: Request, exc: StorageError):
    log.error("storage error: %s", exc)
    return JSONResponse(status_code=502, content={"detail": "Storage service error. Please try again."})


# ---------------- helpers ----------------
def safe_name(name: str) -> str:
    base = Path(name or "").name
    stem, ext = Path(base).stem, Path(base).suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9._ -]", "_", stem).strip(" .") or "document"
    return f"{stem[:80]}{ext}"


def content_matches(ext: str, data: bytes) -> bool:
    """Light check that the file really is what its extension says."""
    if ext == ".pdf":
        return data.lstrip()[:5] == b"%PDF-"
    if ext == ".png":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if ext in (".jpg", ".jpeg"):
        return data[:3] == b"\xff\xd8\xff"
    return True


def current_user(request: Request) -> str:
    token = request.cookies.get("session")
    data = read_token(SECRET_KEY, token) if token else None
    if not data or not data.get("u"):
        raise HTTPException(401, "Please log in.")
    return data["u"]


def set_session(response: Response, username: str) -> None:
    response.set_cookie(
        "session", make_token(SECRET_KEY, {"u": username}, SESSION_SECONDS),
        max_age=SESSION_SECONDS, httponly=True, samesite="strict", secure=COOKIE_SECURE, path="/")


def user_key(username: str) -> str:
    return f"users/{username}.json"


def load_user(username: str) -> Optional[dict]:
    raw = storage.get(user_key(username))
    return json.loads(raw) if raw else None


def doc_status(expiry: str):
    if not expiry:
        return "none", None
    days = (date.fromisoformat(expiry) - date.today()).days
    if days < 0:
        return "expired", days
    return ("expiring" if days <= EXPIRING_SOON_DAYS else "ok"), days


def to_doc(obj: dict, folders: Optional[Dict[str, dict]] = None) -> dict:
    name = Path(obj["key"]).name
    doc_id, filename = name.split("_", 1)
    meta = obj["metadata"]
    status, days = doc_status(meta.get("expiry", ""))
    folder_id = meta.get("folder_id", "")
    return {
        "id": doc_id, "filename": filename, "member": meta.get("member", ""),
        "doc_type": meta.get("doc_type", ""), "expiry": meta.get("expiry", ""),
        "status": status, "days_left": days, "size_bytes": obj["size"],
        "folder_id": folder_id, "folder_name": (folders or {}).get(folder_id, {}).get("name", ""),
        # the real upload time is kept in the metadata, so editing a document does not change it
        "uploaded_at": meta.get("uploaded") or obj["modified"].astimezone(timezone.utc).isoformat(),
    }


def folder_key(username: str, folder_id: str) -> str:
    return f"folders/{username}/{folder_id}.json"


def load_folders(username: str) -> Dict[str, dict]:
    if folder_db is not None:
        return folder_db.list(username)
    out: Dict[str, dict] = {}
    for obj in storage.list(f"folders/{username}/"):
        raw = storage.get(obj["key"])
        if raw:
            f = json.loads(raw)
            out[f["id"]] = f
    return out


def save_folder(username: str, folder: dict) -> None:
    if folder_db is not None:
        folder_db.save(username, folder)
    else:
        storage.put(folder_key(username, folder["id"]), json.dumps(folder).encode(), "application/json", {})


def user_docs(username: str, folders: Optional[Dict[str, dict]] = None) -> List[dict]:
    folders = load_folders(username) if folders is None else folders
    return [to_doc(o, folders) for o in storage.list(f"docs/{username}/")]


def find_obj(username: str, doc_id: str) -> dict:
    if not ID_RE.match(doc_id):
        raise HTTPException(400, "Invalid document id.")
    items = storage.list(f"docs/{username}/{doc_id}_")
    if not items:
        raise HTTPException(404, "Document not found.")
    return items[0]  # the prefix always contains the user's own name, so other families' files are unreachable


def find_key(username: str, doc_id: str) -> str:
    return find_obj(username, doc_id)["key"]


def get_folder_or_404(username: str, folder_id: str) -> dict:
    if not ID_RE.match(folder_id):
        raise HTTPException(400, "Invalid folder id.")
    if folder_db is not None:
        folder = folder_db.get(username, folder_id)
    else:
        raw = storage.get(folder_key(username, folder_id))
        folder = json.loads(raw) if raw else None
    if folder is None:
        raise HTTPException(404, "Folder not found.")
    return folder


def clean_expiry(value: str) -> str:
    value = (value or "").strip()
    if value:
        try:
            date.fromisoformat(value)
        except ValueError:
            raise HTTPException(400, "Expiry date must look like 2030-12-31.")
    return value


def folder_view(folder: dict, docs: List[dict]) -> dict:
    mine = [d for d in docs if d["folder_id"] == folder["id"]]
    return {**folder, "doc_count": len(mine), "total_bytes": sum(d["size_bytes"] for d in mine)}


# ---------------- auth ----------------
class Credentials(BaseModel):
    username: str
    password: str


@app.post("/api/register", status_code=201)
def register(body: Credentials):
    if not ALLOW_REGISTRATION:
        raise HTTPException(403, "Registration is closed.")
    username = body.username.strip().lower()
    if not USERNAME_RE.match(username):
        raise HTTPException(400, "Username must be 3-30 characters: letters, numbers or underscore.")
    if len(body.password) < 8 or len(body.password) > 128:
        raise HTTPException(400, "Password must be 8 to 128 characters.")
    if load_user(username):
        raise HTTPException(409, "That username is taken.")
    record = {"username": username, "pw_hash": hash_password(body.password),
              "created": datetime.now(timezone.utc).isoformat()}
    storage.put(user_key(username), json.dumps(record).encode(), "application/json", {})
    # No session is started here: the person must log in after creating the account.
    return {"username": username, "message": "Account created. Please log in."}


@app.post("/api/login")
def login(body: Credentials, response: Response):
    username = body.username.strip().lower()
    now = time.time()
    fails = [t for t in _failed.get(username, []) if now - t < FAIL_WINDOW]
    _failed[username] = fails
    if len(fails) >= MAX_FAILS:
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    user = load_user(username) if USERNAME_RE.match(username) else None
    ok = verify_password(body.password, user["pw_hash"] if user else DUMMY_HASH)
    if not (user and ok):
        fails.append(now)
        raise HTTPException(401, "Invalid username or password.")
    _failed.pop(username, None)
    set_session(response, username)
    return {"username": username}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie("session", path="/")
    return {"message": "Logged out."}


@app.get("/api/me")
def me(user: str = Depends(current_user)):
    return {"username": user}


# ---------------- documents ----------------
@app.get("/api/meta")
def meta():
    return {"doc_types": DOC_TYPES, "max_upload_mb": MAX_UPLOAD_MB, "max_files": MAX_FILES_PER_UPLOAD,
            "allowed_extensions": sorted(ALLOWED_EXTENSIONS), "share_minutes": SHARE_CHOICES_MINUTES,
            "registration_open": ALLOW_REGISTRATION}


@app.get("/health")
def health():
    return {"status": "ok", "host": socket.gethostname(), "backend": storage.backend, "storage": storage.label,
            "folder_backend": "postgresql" if folder_db is not None else storage.backend}


# ----- folders (for example one folder with many photos of a land paper) -----
class FolderBody(BaseModel):
    name: str
    member: str = ""
    doc_type: str = ""


class FolderPatch(BaseModel):
    name: Optional[str] = None
    member: Optional[str] = None
    doc_type: Optional[str] = None


def check_folder_fields(name: str, member: str, doc_type: str):
    name, member = name.strip(), member.strip()[:60]
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "Folder name must be 1 to 60 characters.")
    if doc_type and doc_type not in DOC_TYPES:
        raise HTTPException(400, f"Document type must be one of: {DOC_TYPES}")
    return name, member


@app.post("/api/folders", status_code=201)
def create_folder(body: FolderBody, user: str = Depends(current_user)):
    name, member = check_folder_fields(body.name, body.member, body.doc_type)
    existing = load_folders(user)
    if len(existing) >= MAX_FOLDERS:
        raise HTTPException(400, "Folder limit reached.")
    if any(f["name"].lower() == name.lower() for f in existing.values()):
        raise HTTPException(409, "You already have a folder with that name.")
    folder = {"id": uuid.uuid4().hex[:8], "name": name, "member": member, "doc_type": body.doc_type,
              "created": datetime.now(timezone.utc).isoformat()}
    save_folder(user, folder)
    return folder_view(folder, [])


@app.get("/api/folders")
def list_folders(user: str = Depends(current_user)):
    folders = load_folders(user)
    docs = user_docs(user, folders)
    out = sorted((folder_view(f, docs) for f in folders.values()), key=lambda f: f["name"].lower())
    return {"count": len(out), "folders": out}


@app.patch("/api/folders/{folder_id}")
def update_folder(folder_id: str, body: FolderPatch, user: str = Depends(current_user)):
    folder = get_folder_or_404(user, folder_id)
    name, member = check_folder_fields(body.name if body.name is not None else folder["name"],
                                       body.member if body.member is not None else folder["member"],
                                       body.doc_type if body.doc_type is not None else folder["doc_type"])
    others = [f for f in load_folders(user).values() if f["id"] != folder_id]
    if any(f["name"].lower() == name.lower() for f in others):
        raise HTTPException(409, "You already have a folder with that name.")
    folder.update(name=name, member=member, doc_type=body.doc_type if body.doc_type is not None else folder["doc_type"])
    save_folder(user, folder)
    return folder_view(folder, user_docs(user, {folder_id: folder}))


@app.get("/api/folders/{folder_id}/download")
def download_folder(folder_id: str, user: str = Depends(current_user)):
    """All files of a folder in one ZIP (handy for sending land papers to a lawyer or bank)."""
    folder = get_folder_or_404(user, folder_id)
    objs = [o for o in storage.list(f"docs/{user}/") if o["metadata"].get("folder_id") == folder_id]
    if not objs:
        raise HTTPException(400, "This folder has no files yet.")
    if sum(o["size"] for o in objs) > MAX_ZIP_BYTES:
        raise HTTPException(413, "The folder is too large to download as one ZIP. Download the files one by one.")
    buf, used = io.BytesIO(), set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for o in sorted(objs, key=lambda o: o["key"]):
            filename = Path(o["key"]).name.split("_", 1)[1]
            name, n = filename, 1
            while name.lower() in used:
                n += 1
                name = f"{Path(filename).stem} ({n}){Path(filename).suffix}"
            used.add(name.lower())
            zf.writestr(name, storage.get(o["key"]) or b"")
    zip_name = safe_name(folder["name"] + ".zip").replace(".zip", "") or "folder"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{zip_name}.zip"'})


@app.delete("/api/folders/{folder_id}")
def delete_folder(folder_id: str, delete_files: bool = Query(False), user: str = Depends(current_user)):
    get_folder_or_404(user, folder_id)
    objs = [o for o in storage.list(f"docs/{user}/") if o["metadata"].get("folder_id") == folder_id]
    if objs and not delete_files:
        raise HTTPException(409, f"This folder has {len(objs)} file(s). Delete them with the folder, or move them first.")
    for o in objs:
        storage.delete(o["key"])
    if folder_db is not None:
        folder_db.delete(user, folder_id)
    else:
        storage.delete(folder_key(user, folder_id))
    return {"message": "Folder deleted.", "files_deleted": len(objs)}


# ----- documents -----
@app.post("/api/documents", status_code=201)
async def upload(
    file: List[UploadFile] = File(...),
    member: str = Form(""),
    doc_type: str = Form(""),
    expiry: str = Form(""),
    folder_id: str = Form(""),
    user: str = Depends(current_user),
):
    """Upload one or many files in one go. Every file is checked first; nothing is saved if one is rejected."""
    folder = get_folder_or_404(user, folder_id) if folder_id.strip() else None
    member = member.strip()[:60] or (folder["member"] if folder else "")
    doc_type = doc_type.strip() or (folder["doc_type"] if folder else "")
    if not member:
        raise HTTPException(400, "Family member name is required.")
    if doc_type not in DOC_TYPES:
        raise HTTPException(400, f"Please choose a document type: {DOC_TYPES}")
    expiry = clean_expiry(expiry)
    if not 1 <= len(file) <= MAX_FILES_PER_UPLOAD:
        raise HTTPException(400, f"Choose 1 to {MAX_FILES_PER_UPLOAD} files at a time.")

    checked, total = [], 0
    for f in file:
        filename = safe_name(f.filename or "")
        ext = Path(filename).suffix
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(400, f"{filename}: unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}")
        data = await f.read(MAX_UPLOAD_BYTES + 1)
        if not data:
            raise HTTPException(400, f"{filename}: file is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"{filename}: file too large (max {MAX_UPLOAD_MB} MB each).")
        if not content_matches(ext, data):
            raise HTTPException(400, f"{filename}: the content does not look like a real {ext} file.")
        total += len(data)
        if total > MAX_BATCH_BYTES:
            raise HTTPException(413, f"Too much data at once (max {MAX_BATCH_BYTES // 1024 // 1024} MB per upload). Upload in smaller groups.")
        checked.append((filename, data, f.content_type or "application/octet-stream"))

    now = datetime.now(timezone.utc).isoformat()
    saved = []
    for filename, data, ctype in checked:
        doc_id = uuid.uuid4().hex[:8]
        storage.put(f"docs/{user}/{doc_id}_{filename}", data, ctype,
                    {"member": member, "doc_type": doc_type, "expiry": expiry,
                     "folder_id": folder["id"] if folder else "", "uploaded": now})
        saved.append({"id": doc_id, "filename": filename, "member": member, "doc_type": doc_type, "expiry": expiry,
                      "folder_id": folder["id"] if folder else "", "size_bytes": len(data)})
    return {"count": len(saved), "uploaded": saved}


@app.get("/api/documents")
def list_documents(
    member: Optional[str] = Query(None), doc_type: Optional[str] = Query(None),
    q: Optional[str] = Query(None), folder_id: Optional[str] = Query(None, description="a folder id, or 'none'"),
    user: str = Depends(current_user),
):
    docs = user_docs(user)
    if member and member.strip():
        docs = [d for d in docs if member.strip().lower() in d["member"].lower()]
    if doc_type:
        docs = [d for d in docs if d["doc_type"] == doc_type]
    if q and q.strip():
        docs = [d for d in docs if q.strip().lower() in d["filename"].lower()]
    if folder_id:
        docs = [d for d in docs if d["folder_id"] == ("" if folder_id == "none" else folder_id)]
    docs.sort(key=lambda d: d["uploaded_at"], reverse=True)
    return {"count": len(docs), "documents": docs}


@app.get("/api/documents/expiring")
def expiring(days: int = Query(EXPIRING_SOON_DAYS, ge=1, le=365), user: str = Depends(current_user)):
    """Documents whose (optional) expiry date has passed or is near. This is only a reminder: nothing is deleted."""
    docs = [d for d in user_docs(user) if d["days_left"] is not None and d["days_left"] <= days]
    docs.sort(key=lambda d: d["days_left"])
    return {"days": days, "count": len(docs), "documents": docs}


class DocPatch(BaseModel):
    member: Optional[str] = None
    doc_type: Optional[str] = None
    expiry: Optional[str] = None      # "" removes the expiry date
    folder_id: Optional[str] = None   # "" moves the file out of its folder


@app.patch("/api/documents/{doc_id}")
def update_document(doc_id: str, body: DocPatch, user: str = Depends(current_user)):
    obj = find_obj(user, doc_id)
    meta_now = dict(obj["metadata"])
    if body.member is not None:
        if not body.member.strip():
            raise HTTPException(400, "Family member name cannot be empty.")
        meta_now["member"] = body.member.strip()[:60]
    if body.doc_type is not None:
        if body.doc_type not in DOC_TYPES:
            raise HTTPException(400, f"Document type must be one of: {DOC_TYPES}")
        meta_now["doc_type"] = body.doc_type
    if body.expiry is not None:
        meta_now["expiry"] = clean_expiry(body.expiry)
    if body.folder_id is not None:
        if body.folder_id.strip():
            get_folder_or_404(user, body.folder_id.strip())
        meta_now["folder_id"] = body.folder_id.strip()
    meta_now.setdefault("uploaded", obj["modified"].astimezone(timezone.utc).isoformat())
    storage.update_metadata(obj["key"], meta_now)
    return to_doc(find_obj(user, doc_id), load_folders(user))


@app.get("/api/documents/{doc_id}/share")
def share(doc_id: str, minutes: int = Query(SHARE_EXPIRY_SECONDS // 60), user: str = Depends(current_user)):
    """A temporary download link. The document itself stays in your locker until you delete it."""
    if minutes not in SHARE_CHOICES_MINUTES:
        raise HTTPException(400, f"Link time must be one of {SHARE_CHOICES_MINUTES} minutes.")
    key = find_key(user, doc_id)
    filename = Path(key).name.split("_", 1)[1]
    url = storage.presign(key, filename, minutes * 60)
    return {"id": doc_id, "filename": filename, "expires_in_seconds": minutes * 60, "url": url}


@app.delete("/api/documents/{doc_id}")
def delete_document(doc_id: str, user: str = Depends(current_user)):
    storage.delete(find_key(user, doc_id))
    return {"message": "Document deleted.", "id": doc_id}


@app.get("/local-download")
def local_download(token: str):
    """Only used by the local backend, to mimic S3 presigned links."""
    if storage.backend != "local":
        raise HTTPException(404, "Not found.")
    data = read_token(SECRET_KEY, token)
    if not data:
        raise HTTPException(403, "Link is invalid or has expired.")
    path = storage.path(data["k"])
    if not path.is_file():
        raise HTTPException(404, "Document not found.")
    return FileResponse(path, filename=data["f"], media_type="application/octet-stream")


# ---------------- web client ----------------
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")
