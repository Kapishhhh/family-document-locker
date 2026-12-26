"""Command-line client for the Family Document Locker cloud service.

It talks to the same REST API as the web page, so it is a second, separate client.

Examples
  python client_cli.py --url http://localhost:8000 -u sharma register
  python client_cli.py -u sharma folders
  python client_cli.py -u sharma new-folder "Land papers" --member Ram --type "Land / Property"
  python client_cli.py -u sharma upload photo1.jpg photo2.jpg --folder "Land papers" --member Ram --type "Land / Property"
  python client_cli.py -u sharma list --member ram
  python client_cli.py -u sharma download <doc-id> --out ./downloads
  python client_cli.py -u sharma zip "Land papers" --out land.zip
  python client_cli.py -u sharma reminders

The password is asked at the prompt (or set LOCKER_PASSWORD). The server URL can be set with LOCKER_URL.
"""
import argparse
import getpass
import mimetypes
import os
import sys
from pathlib import Path

import httpx


class Locker:
    def __init__(self, url, username, password, register=False):
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=60, follow_redirects=True)
        if register:  # creating an account does not log you in; log in as a second step
            self._check(self.http.post("/api/register", json={"username": username, "password": password}))
        self._check(self.http.post("/api/login", json={"username": username, "password": password}))

    @staticmethod
    def _check(r):
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except Exception:
                detail = r.text
            raise SystemExit(f"Error {r.status_code}: {detail}")
        return r

    def get(self, path, **kw):
        return self._check(self.http.get(path, **kw))

    def folders(self):
        return self.get("/api/folders").json()["folders"]

    def folder_id(self, name_or_id):
        for f in self.folders():
            if name_or_id in (f["id"], f["name"]):
                return f["id"]
        raise SystemExit(f'No folder called "{name_or_id}".')

    def upload(self, paths, member="", doc_type="", expiry="", folder=""):
        files, handles = [], []
        try:
            for p in paths:
                p = Path(p)
                h = open(p, "rb")
                handles.append(h)
                files.append(("file", (p.name, h, mimetypes.guess_type(p.name)[0] or "application/octet-stream")))
            data = {"member": member, "doc_type": doc_type, "expiry": expiry,
                    "folder_id": self.folder_id(folder) if folder else ""}
            return self._check(self.http.post("/api/documents", files=files, data=data)).json()
        finally:
            for h in handles:
                h.close()


def main(argv=None):
    p = argparse.ArgumentParser(description="Family Document Locker command-line client")
    p.add_argument("--url", default=os.getenv("LOCKER_URL", "http://localhost:8000"))
    p.add_argument("-u", "--username", required=True)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("register", help="create the account, then log in")
    sub.add_parser("folders", help="list folders")
    nf = sub.add_parser("new-folder", help="create a folder")
    nf.add_argument("name"); nf.add_argument("--member", default=""); nf.add_argument("--type", default="")
    up = sub.add_parser("upload", help="upload one or many files")
    up.add_argument("files", nargs="+"); up.add_argument("--folder", default="")
    up.add_argument("--member", default=""); up.add_argument("--type", default=""); up.add_argument("--expiry", default="")
    ls = sub.add_parser("list", help="list/search documents")
    ls.add_argument("--member", default=""); ls.add_argument("--type", default="")
    ls.add_argument("--q", default=""); ls.add_argument("--folder", default="")
    dl = sub.add_parser("download", help="download a document by id")
    dl.add_argument("id"); dl.add_argument("--out", default=".")
    zp = sub.add_parser("zip", help="download a whole folder as a ZIP")
    zp.add_argument("folder"); zp.add_argument("--out", default="folder.zip")
    rm = sub.add_parser("delete", help="delete a document by id")
    rm.add_argument("id")
    sub.add_parser("reminders", help="show documents with an expiry reminder")
    a = p.parse_args(argv)

    pw = os.getenv("LOCKER_PASSWORD") or getpass.getpass("Password: ")
    c = Locker(a.url, a.username, pw, register=(a.cmd == "register"))

    if a.cmd == "register":
        print("Account created. (The client then logged in with it.)")
    elif a.cmd == "folders":
        for f in c.folders():
            print(f'{f["id"]}  {f["name"]:<28} {f["doc_count"]} file(s)  {f["member"]}')
    elif a.cmd == "new-folder":
        r = c._check(c.http.post("/api/folders", json={"name": a.name, "member": a.member, "doc_type": a.type})).json()
        print("Created folder", r["name"], r["id"])
    elif a.cmd == "upload":
        r = c.upload(a.files, a.member, a.type, a.expiry, a.folder)
        print(f'Uploaded {r["count"]} file(s).')
        for d in r["uploaded"]:
            print(" ", d["id"], d["filename"])
    elif a.cmd == "list":
        params = {k: v for k, v in {"member": a.member, "doc_type": a.type, "q": a.q}.items() if v}
        if a.folder:
            params["folder_id"] = "none" if a.folder == "none" else c.folder_id(a.folder)
        data = c.get("/api/documents", params=params).json()
        print(f'{data["count"]} document(s)')
        for d in data["documents"]:
            print(f'  {d["id"]}  {d["filename"]:<26} {d["member"]:<14} {d["doc_type"]:<16} {d.get("folder_name") or "-":<14} {d["expiry"] or "-"}')
    elif a.cmd == "download":
        info = c.get(f"/api/documents/{a.id}/share?minutes=5").json()
        r = c._check(c.http.get(info["url"]))
        name = info.get("filename") or a.id
        out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(r.content)
        print("Saved", out / name, f"({len(r.content)} bytes)")
    elif a.cmd == "zip":
        r = c.get(f"/api/folders/{c.folder_id(a.folder)}/download")
        Path(a.out).write_bytes(r.content)
        print("Saved", a.out, f"({len(r.content)} bytes)")
    elif a.cmd == "delete":
        c._check(c.http.delete(f"/api/documents/{a.id}"))
        print("Deleted", a.id)
    elif a.cmd == "reminders":
        data = c.get("/api/documents/expiring").json()
        print(f'{data["count"]} reminder(s) (nothing is deleted automatically)')
        for d in data["documents"]:
            print(f'  {d["filename"]}  {d["member"]}  {d["expiry"]}  ({d["days_left"]} days)')


if __name__ == "__main__":
    sys.exit(main())
