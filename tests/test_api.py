import contextlib
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import boto3
import pytest
from moto import mock_aws

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

BUCKET = "test-family-locker"
PDF = b"%PDF-1.4 sample"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


@pytest.fixture(params=["s3", "local"])
def env(request, tmp_path, monkeypatch):
    backend = request.param
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    if backend == "s3":
        monkeypatch.setenv("STORAGE_BACKEND", "s3")
        monkeypatch.setenv("S3_BUCKET_NAME", BUCKET)
        ctx = mock_aws()
    else:
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        monkeypatch.delenv("S3_BUCKET_NAME", raising=False)
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
        ctx = contextlib.nullcontext()
    with ctx:
        if backend == "s3":
            boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=BUCKET)
        for m in ("main", "storage", "security"):
            sys.modules.pop(m, None)
        import main
        main._failed.clear()
        yield backend, main


def make_client(main):
    from fastapi.testclient import TestClient
    return TestClient(main.app)


@pytest.fixture()
def client(env):
    return make_client(env[1])


def register_only(c, name="sharma", pw="correct-horse-1"):
    return c.post("/api/register", json={"username": name, "password": pw})


def signup(c, name="sharma", pw="correct-horse-1"):
    """Create the account and then log in (registering alone does not log you in)."""
    r = register_only(c, name, pw)
    if r.status_code != 201:
        return r
    c.post("/api/login", json={"username": name, "password": pw})
    return r


def upload(c, name="citizenship.pdf", member="Ram Sharma", doc_type="Citizenship", expiry="", data=PDF):
    return c.post("/api/documents", files={"file": (name, data, "application/pdf")},
                  data={"member": member, "doc_type": doc_type, "expiry": expiry})


# ---------- auth ----------
def test_register_login_logout(client):
    assert signup(client).status_code == 201
    assert client.get("/api/me").json() == {"username": "sharma"}
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"username": "sharma", "password": "correct-horse-1"}).status_code == 200
    assert client.get("/api/me").status_code == 200


def test_register_validation(client):
    assert signup(client, name="ab").status_code == 400
    assert signup(client, name="bad name!").status_code == 400
    assert signup(client, pw="short").status_code == 400
    assert signup(client).status_code == 201
    assert signup(client).status_code == 409


def test_wrong_password_and_unknown_user_look_the_same(client):
    signup(client)
    client.post("/api/logout")
    a = client.post("/api/login", json={"username": "sharma", "password": "wrong-password"})
    b = client.post("/api/login", json={"username": "nobody", "password": "wrong-password"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_login_lockout_after_repeated_failures(client):
    signup(client)
    client.post("/api/logout")
    for _ in range(5):
        assert client.post("/api/login", json={"username": "sharma", "password": "nope-nope-1"}).status_code == 401
    assert client.post("/api/login", json={"username": "sharma", "password": "correct-horse-1"}).status_code == 429


def test_password_is_hashed_not_stored_plain(env):
    backend, main = env
    c = make_client(main)
    signup(c)
    raw = main.storage.get("users/sharma.json").decode()
    assert "correct-horse-1" not in raw and "pbkdf2_sha256" in raw


def test_endpoints_need_login(client):
    for method, url in [("get", "/api/documents"), ("get", "/api/documents/expiring"),
                        ("get", "/api/documents/abcd1234/share"), ("delete", "/api/documents/abcd1234")]:
        assert getattr(client, method)(url).status_code == 401
    assert upload(client).status_code == 401


def test_tampered_session_cookie_rejected(client):
    signup(client)
    client.cookies.set("session", "AAAA.BBBB")
    assert client.get("/api/me").status_code == 401


# ---------- documents ----------
def test_upload_list_and_fields(client):
    signup(client)
    r = upload(client, expiry="2035-01-31")
    assert r.status_code == 201
    docs = client.get("/api/documents").json()
    assert docs["count"] == 1
    d = docs["documents"][0]
    assert (d["filename"], d["member"], d["doc_type"], d["expiry"]) == ("citizenship.pdf", "Ram Sharma", "Citizenship", "2035-01-31")


def test_validation_rules(client):
    signup(client)
    assert upload(client, name="virus.exe").status_code == 400
    assert upload(client, data=b"").status_code == 400
    assert upload(client, member="  ").status_code == 400
    assert upload(client, doc_type="Nonsense").status_code == 400
    assert upload(client, expiry="31-12-2030").status_code == 400
    assert upload(client, data=b"this is not a pdf").status_code == 400  # content check


def test_size_limit(env):
    _, main = env
    c = make_client(main)
    signup(c)
    big = b"%PDF-" + b"0" * (main.MAX_UPLOAD_BYTES + 10)
    assert upload(c, data=big).status_code == 413


def test_filters_and_search(client):
    signup(client)
    upload(client, "pp.pdf", "Sita Sharma", "Passport")
    upload(client, "land.pdf", "Ram Sharma", "Land / Property")
    assert client.get("/api/documents", params={"member": "sita sharma"}).json()["count"] == 1
    assert client.get("/api/documents", params={"doc_type": "Land / Property"}).json()["count"] == 1
    assert client.get("/api/documents", params={"q": "pp"}).json()["count"] == 1
    assert client.get("/api/documents", params={"q": "zzz"}).json()["count"] == 0


def test_unicode_member_name(client):
    signup(client)
    upload(client, member="राम शर्मा")
    assert client.get("/api/documents").json()["documents"][0]["member"] == "राम शर्मा"


def test_expiry_status_and_expiring_list(client):
    signup(client)
    today = date.today()
    upload(client, "a.pdf", doc_type="Passport", expiry=(today - timedelta(days=3)).isoformat())
    upload(client, "b.pdf", doc_type="Driving License", expiry=(today + timedelta(days=10)).isoformat())
    upload(client, "c.pdf", doc_type="Insurance", expiry=(today + timedelta(days=400)).isoformat())
    upload(client, "d.pdf")
    by_name = {d["filename"]: d for d in client.get("/api/documents").json()["documents"]}
    assert by_name["a.pdf"]["status"] == "expired"
    assert by_name["b.pdf"]["status"] == "expiring"
    assert by_name["c.pdf"]["status"] == "ok"
    assert by_name["d.pdf"]["status"] == "none"
    exp = client.get("/api/documents/expiring").json()
    assert [d["filename"] for d in exp["documents"]] == ["a.pdf", "b.pdf"]


def test_png_upload_accepted(client):
    signup(client)
    r = client.post("/api/documents", files={"file": ("photo.png", PNG, "image/png")},
                    data={"member": "Ram", "doc_type": "Other", "expiry": ""})
    assert r.status_code == 201


def test_share_link_and_delete(env):
    backend, main = env
    c = make_client(main)
    signup(c)
    doc_id = upload(c).json()["uploaded"][0]["id"]
    share = c.get(f"/api/documents/{doc_id}/share").json()
    assert share["expires_in_seconds"] == 300
    if backend == "local":
        dl = c.get(share["url"])
        assert dl.status_code == 200 and dl.content == PDF
        assert "attachment" in dl.headers["content-disposition"]
    else:
        assert urlsplit(share["url"]).hostname == f"{BUCKET}.s3.{main.AWS_REGION}.amazonaws.com"
        assert "Signature" in share["url"] or "X-Amz-Signature" in share["url"]
    assert c.delete(f"/api/documents/{doc_id}").status_code == 200
    assert c.get("/api/documents").json()["count"] == 0
    assert c.get(f"/api/documents/{doc_id}/share").status_code == 404


def test_bad_and_unknown_ids(client):
    signup(client)
    assert client.get("/api/documents/not-an-id/share").status_code == 400
    assert client.get("/api/documents/deadbeef/share").status_code == 404
    assert client.delete("/api/documents/deadbeef").status_code == 404


# ---------- privacy between families ----------
def test_families_cannot_see_or_touch_each_others_documents(env):
    _, main = env
    a, b = make_client(main), make_client(main)
    signup(a, "family_a")
    signup(b, "family_b")
    doc_id = upload(a).json()["uploaded"][0]["id"]
    assert b.get("/api/documents").json()["count"] == 0
    assert b.get(f"/api/documents/{doc_id}/share").status_code == 404
    assert b.delete(f"/api/documents/{doc_id}").status_code == 404
    assert a.get("/api/documents").json()["count"] == 1


# ---------- security properties ----------
def test_local_link_expired_or_forged_is_rejected(env):
    backend, main = env
    if backend != "local":
        pytest.skip("local backend only")
    c = make_client(main)
    signup(c)
    doc_id = upload(c).json()["uploaded"][0]["id"]
    url = c.get(f"/api/documents/{doc_id}/share").json()["url"]
    assert c.get(url[:-3] + "xyz").status_code == 403
    expired = main.make_token(main.SECRET_KEY, {"k": "x", "f": "x"}, -10)
    assert c.get(f"/local-download?token={expired}").status_code == 403


def test_s3_objects_are_encrypted_at_rest(env):
    backend, main = env
    if backend != "s3":
        pytest.skip("S3 backend only")
    c = make_client(main)
    signup(c)
    upload(c)
    key = main.storage.list("docs/sharma/")[0]["key"]
    head = main.storage.client.head_object(Bucket=BUCKET, Key=key)
    assert head["ServerSideEncryption"] == "AES256"


def test_security_headers_and_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "Family Document Locker" in r.text
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert client.get("/api/meta").headers["Cache-Control"] == "no-store"


def test_cookie_is_httponly_and_strict(client):
    register_only(client)
    r = client.post("/api/login", json={"username": "sharma", "password": "correct-horse-1"})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


# ---------- v2: folders, multi-file upload, edit, share choices ----------
def multi(c, n=3, **extra):
    files = [("file", (f"page{i}.pdf", PDF, "application/pdf")) for i in range(n)]
    return c.post("/api/documents", files=files, data=extra)


def test_multi_file_upload_into_folder(client):
    c = client; signup(c)
    f = c.post("/api/folders", json={"name": "Land papers", "member": "Ram", "doc_type": "Land / Property"})
    assert f.status_code in (200, 201), f.text
    fid = f.json()["id"]
    r = multi(c, 3, folder_id=fid)
    assert r.status_code == 201, r.text
    assert r.json()["count"] == 3
    assert all(d["folder_id"] == fid and d["member"] == "Ram" for d in r.json()["uploaded"])
    fl = c.get("/api/folders").json()["folders"]
    assert fl[0]["doc_count"] == 3
    assert c.get(f"/api/documents?folder_id={fid}").json()["count"] == 3
    assert c.get("/api/documents?folder_id=none").json()["count"] == 0


def test_duplicate_folder_name_rejected(client):
    c = client; signup(c)
    assert c.post("/api/folders", json={"name": "Land"}).status_code in (200, 201)
    assert c.post("/api/folders", json={"name": "land"}).status_code == 409


def test_batch_is_all_or_nothing(client):
    c = client; signup(c)
    files = [("file", ("ok.pdf", PDF, "application/pdf")), ("file", ("bad.exe", b"MZ", "application/octet-stream"))]
    r = c.post("/api/documents", files=files, data={"member": "Ram", "doc_type": "Other"})
    assert r.status_code == 400
    assert c.get("/api/documents").json()["count"] == 0


def test_folder_zip_download_and_delete_rules(client):
    import io, zipfile
    c = client; signup(c)
    fid = c.post("/api/folders", json={"name": "Land"}).json()["id"]
    multi(c, 2, folder_id=fid, member="Ram", doc_type="Other")
    z = c.get(f"/api/folders/{fid}/download")
    assert z.status_code == 200
    assert len(zipfile.ZipFile(io.BytesIO(z.content)).namelist()) == 2
    assert c.delete(f"/api/folders/{fid}").status_code == 409
    assert c.delete(f"/api/folders/{fid}?delete_files=true").status_code == 200
    assert c.get("/api/documents").json()["count"] == 0


def test_edit_document_and_clear_expiry(client):
    c = client; signup(c)
    d = upload(c, expiry="2020-01-01").json()["uploaded"][0]
    assert c.get("/api/documents/expiring").json()["count"] == 1
    r = c.patch(f"/api/documents/{d['id']}", json={"expiry": "", "member": "Sita"})
    assert r.status_code == 200, r.text
    assert c.get("/api/documents/expiring").json()["count"] == 0
    assert c.get("/api/documents").json()["documents"][0]["member"] == "Sita"


def test_share_minutes_choices(client):
    c = client; signup(c)
    did = upload(c).json()["uploaded"][0]["id"]
    for m in (5, 30, 60):
        assert c.get(f"/api/documents/{did}/share?minutes={m}").status_code == 200
    assert c.get(f"/api/documents/{did}/share?minutes=999").status_code == 400


def test_folders_are_private_between_families(env):
    import main
    from fastapi.testclient import TestClient
    a, b = TestClient(main.app), TestClient(main.app)
    signup(a, "sharma"); signup(b, "thapa")
    fid = a.post("/api/folders", json={"name": "Secret"}).json()["id"]
    assert b.get("/api/folders").json()["folders"] == []
    assert b.get(f"/api/folders/{fid}/download").status_code == 404
    assert b.delete(f"/api/folders/{fid}").status_code == 404


def test_register_does_not_log_you_in(client):
    r = register_only(client)
    assert r.status_code == 201
    assert "session" not in r.cookies
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"username": "sharma", "password": "correct-horse-1"}).status_code == 200
    assert client.get("/api/me").status_code == 200
