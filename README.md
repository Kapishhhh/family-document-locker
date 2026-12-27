# Family Document Locker

Install Python 3.12, then open a terminal in the project folder. Local setup needs no AWS account.

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_local.py
```

**macOS or Linux**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_local.py
```

Open [localhost:8000](http://localhost:8000), create an account, and sign in. Local files are saved in `data/`. [API docs](http://localhost:8000/docs)

[AWS deployment](docs/aws-milestones.md) · [Screenshots](screenshots/evidence/)
