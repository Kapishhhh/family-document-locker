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
