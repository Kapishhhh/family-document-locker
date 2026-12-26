from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile

app = FastAPI(title="Family Document Locker API", version="1.0.0")
