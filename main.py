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
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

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

app = FastAPI(title="Family Document Locker API", version="1.0.0")
_failed: Dict[str, List[float]] = {}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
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
    return {"status": "ok", "host": socket.gethostname(), "backend": storage.backend, "storage": storage.label}


