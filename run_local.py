"""Run Family Document Locker on your own computer (no AWS needed).

    python run_local.py

Files are saved in the ./data folder. Open http://localhost:8000
"""
import os
import secrets
import sys
from pathlib import Path

import uvicorn

here = Path(__file__).parent
os.chdir(here)
sys.path.insert(0, str(here))

os.environ.setdefault("STORAGE_BACKEND", "local")
secret_file = here / ".local_secret"
if not os.environ.get("SECRET_KEY"):
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32))
    os.environ["SECRET_KEY"] = secret_file.read_text().strip()

if __name__ == "__main__":
    print("\nFamily Document Locker (local mode) -> http://localhost:8000\n")
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
