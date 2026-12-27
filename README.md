# Family Document Locker

A private cloud vault where each family keeps its important papers (citizenship, land, school, passport and more).
Built with **FastAPI** and **Amazon S3**, hosted on **EC2** with an **IAM role** (no access keys in code).

## What it does
- Create an account and log in (each family sees only its own documents)
- Upload a document with family member, type and an optional expiry date
- Search and filter by member, type or file name
- "Needs attention" list for documents that are expired or expire within 30 days
- Download, or copy a temporary link that stops working after 5 minutes
- Delete documents

## Security built in
| Protection | How |
| :--- | :--- |
| Private storage | S3 bucket with Block Public Access; files are reachable only through the app or expiring links |
| Encrypted at rest | Every object is uploaded with S3 server-side encryption (AES256) |
| No keys in code | EC2 uses an IAM role with a least-privilege policy |
| Passwords | PBKDF2-SHA256 with a random salt, 200,000 iterations; never stored in plain text |
| Sessions | Signed, expiring cookie; HttpOnly and SameSite=Strict |
| Brute-force defence | 5 wrong passwords locks that username for 5 minutes |
| Family isolation | Every file lives under `docs/<username>/`; other users' ids return 404 |
| Upload checks | File-type allow-list, size limit, empty-file check, PDF/PNG/JPG content check |
| Browser hardening | Content-Security-Policy, X-Frame-Options, nosniff, no-store on API responses |

## Run it on your own computer (no AWS needed)
```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run_local.py
```
Open http://localhost:8000, click **Create account**, and start uploading. Files are saved in the `data/` folder.
API documentation is at http://localhost:8000/docs.

## Next AWS milestones

See the [deployment and evidence guide](docs/aws-milestones.md) for the S3 upload Lambda, Beanstalk with PostgreSQL, and the Docker deployment on EKS. The Terraform stacks are under `infra/`.

## Run the tests (no AWS needed)
```bash
pip install -r requirements-dev.txt
pytest -q
```
The tests run against both storage backends (mocked S3 and the local folder). Two cases run only on the backend they apply to.



## API
| Method and path | Purpose |
| :--- | :--- |
| `POST /api/register`, `/api/login`, `/api/logout` | Account and session |
| `GET /api/me` | Who am I |
| `POST /api/documents` | Upload (form: file, member, doc_type, expiry) |
| `GET /api/documents?member=&doc_type=&q=` | List and filter |
| `GET /api/documents/expiring?days=30` | Expired or soon-to-expire documents |
| `GET /api/documents/{id}/share` | Temporary download link |
| `DELETE /api/documents/{id}` | Delete |
| `GET /api/meta`, `GET /health` | Settings and status |

## Configuration (environment variables)
| Variable | Default | Meaning |
| :--- | :--- | :--- |
| `S3_BUCKET_NAME` | none | Bucket name. If set, S3 is used; if not, the local folder is used |
| `AWS_REGION` | `us-east-1` | Must match the bucket region |
| `SECRET_KEY` | random per start | Signs login cookies and local links. **Set this in production** |
| `STORAGE_BACKEND` | auto | `s3` or `local` |
| `DATABASE_URL` | none | Optional PostgreSQL connection string for folder metadata |
| `DATABASE_CREDENTIALS` | none | Optional RDS secret JSON. Used with `PGHOST` and `PGDATABASE` on Beanstalk |
| `DATA_DIR` | `./data` | Folder for local mode |
| `SHARE_EXPIRY_SECONDS` | `300` | Share link lifetime |
| `MAX_UPLOAD_MB` | `10` | Upload limit |
| `ALLOW_REGISTRATION` | `1` | Set `0` to close sign-ups |
| `COOKIE_SECURE` | `0` | Set `1` once the site is served over HTTPS |

## Diagrams for the report
`docs/usecase.png`, `docs/sequence.png`, `docs/architecture.png` (Mermaid sources next to them).

## Important
Use **dummy or blank files** for demos and screenshots, never real identity documents. This is a learning project served over plain HTTP; before real use it needs HTTPS (see the guide).

## What's new in v2

- **Folders**: press *Create folder* (top of the page) to group many photos/pages of one document (e.g. land papers). Select many files at once when uploading, and choose the folder. Folders can be renamed, downloaded as one ZIP, or deleted.
- **Show/hide password** eye button on the login and create-account form.
- **Documents stay until you delete them.** The optional *Expiry / reminder date* is only a reminder (shown under *Expiry reminders*); nothing is ever deleted automatically. Use *Edit* to change or remove the date.
- **Copy link** now lets you pick how long the temporary share link works (5 min, 30 min, 1 hour). Only the link expires, never the document.
- **Search your documents** section: search by person's name (partial match), type, file name or folder.
- API change: `POST /api/documents` accepts several `file` fields and returns `{"count": n, "uploaded": [...]}`. New endpoints: `/api/folders` (+ `/{id}`, `/{id}/download`) and `PATCH /api/documents/{id}`.
- Upgrading: copy your old `data/` folder (local mode) into the new project folder; old documents keep working.
- On AWS with an EC2 instance role, S3 presigned links can stop working when the role's temporary credentials rotate, so keep share times short (the 1-hour maximum is safe).

## Command-line client
`python client_cli.py -u <username> --url http://<server>:8000 <command>`; commands: `register`, `folders`, `new-folder`, `upload`, `list`, `download`, `zip`, `delete`, `reminders`. Run with `-h` for help. Same REST API as the web page.
