"""Storage backends: Amazon S3 (production) and local folder (run on your own computer)."""
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import quote, unquote

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


class StorageError(Exception):
    pass


def _enc(meta: Dict[str, str]) -> Dict[str, str]:
    # S3 metadata must be ASCII, so values are percent-encoded (keeps Nepali text intact).
    return {k: quote(v) for k, v in meta.items()}


def _dec(meta: Dict[str, str]) -> Dict[str, str]:
    return {k: unquote(v) for k, v in meta.items()}


class S3Storage:
    backend = "s3"

    def __init__(self, bucket: str, region: str):
        self.bucket = bucket
        self.label = f"s3://{bucket}"
        self.client = boto3.client(
            "s3", region_name=region,
            # Keep presigned URLs on the bucket's regional endpoint, including for newly created buckets.
            config=Config(signature_version="s3v4", s3={
                "addressing_style": "virtual", "us_east_1_regional_endpoint": "regional",
            }),
        )

    def put(self, key: str, data: bytes, content_type: str, metadata: Dict[str, str]) -> None:
        try:
            self.client.put_object(
                Bucket=self.bucket, Key=key, Body=data, ContentType=content_type,
                Metadata=_enc(metadata),
                ServerSideEncryption="AES256",  # encrypted at rest
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"S3 upload failed: {exc}") from exc

    def get(self, key: str) -> Optional[bytes]:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise StorageError(f"S3 read failed: {exc}") from exc
        except BotoCoreError as exc:
            raise StorageError(f"S3 read failed: {exc}") from exc

    def list(self, prefix: str) -> List[dict]:
        out = []
        try:
            for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    head = self.client.head_object(Bucket=self.bucket, Key=obj["Key"])
                    out.append({
                        "key": obj["Key"], "size": obj["Size"], "modified": obj["LastModified"],
                        "metadata": _dec(head.get("Metadata", {})),
                    })
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"S3 list failed: {exc}") from exc
        return out

    def update_metadata(self, key: str, metadata: Dict[str, str]) -> None:
        """Change an object's details in place (S3 needs a copy onto itself to do this)."""
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=key)
            self.client.copy_object(
                Bucket=self.bucket, Key=key, CopySource={"Bucket": self.bucket, "Key": key},
                Metadata=_enc(metadata), MetadataDirective="REPLACE",
                ContentType=head.get("ContentType", "application/octet-stream"),
                ServerSideEncryption="AES256",
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"S3 update failed: {exc}") from exc

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"S3 delete failed: {exc}") from exc

    def presign(self, key: str, filename: str, expires: int) -> str:
        try:
            return self.client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key,
                        "ResponseContentDisposition": f'attachment; filename="{filename}"'},
                ExpiresIn=expires,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Could not create link: {exc}") from exc


class LocalStorage:
    """Same interface as S3Storage, but files live in a folder. For learning and testing only."""
    backend = "local"

    def __init__(self, root: str, make_link: Callable[[str, str, int], str]):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.label = f"local folder {self.root}"
        self._make_link = make_link

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise StorageError("Invalid key.")
        return p

    @staticmethod
    def _meta_path(p: Path) -> Path:
        return p.with_name(p.name + ".meta.json")

    def put(self, key: str, data: bytes, content_type: str, metadata: Dict[str, str]) -> None:
        p = self.path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        self._meta_path(p).write_text(json.dumps({"content_type": content_type, "metadata": metadata}), encoding="utf-8")

    def get(self, key: str) -> Optional[bytes]:
        p = self.path(key)
        return p.read_bytes() if p.is_file() else None

    def list(self, prefix: str) -> List[dict]:
        folder, _, name_prefix = prefix.rpartition("/")
        base = self.path(folder) if folder else self.root
        out = []
        if not base.is_dir():
            return out
        for f in sorted(base.iterdir()):
            if not f.is_file() or f.name.endswith(".meta.json") or not f.name.startswith(name_prefix):
                continue
            mp = self._meta_path(f)
            meta = json.loads(mp.read_text(encoding="utf-8")).get("metadata", {}) if mp.exists() else {}
            st = f.stat()
            out.append({
                "key": f"{folder}/{f.name}" if folder else f.name, "size": st.st_size,
                "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc), "metadata": meta,
            })
        return out

    def update_metadata(self, key: str, metadata: Dict[str, str]) -> None:
        p = self.path(key)
        mp = self._meta_path(p)
        content_type = "application/octet-stream"
        if mp.exists():
            content_type = json.loads(mp.read_text(encoding="utf-8")).get("content_type", content_type)
        mp.write_text(json.dumps({"content_type": content_type, "metadata": metadata}), encoding="utf-8")

    def delete(self, key: str) -> None:
        p = self.path(key)
        p.unlink(missing_ok=True)
        self._meta_path(p).unlink(missing_ok=True)

    def presign(self, key: str, filename: str, expires: int) -> str:
        return self._make_link(key, filename, expires)
