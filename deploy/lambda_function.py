"""Summarize locker uploads and record PNG and JPEG dimensions in CloudWatch."""

from contextlib import closing
import json
from pathlib import PurePosixPath
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError


FILE_CATEGORIES = {
    ".pdf": "pdf",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".doc": "word",
    ".docx": "word",
    ".txt": "text",
}

IMAGE_HEADER_LIMIT = 1024 * 1024
JPEG_FRAME_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def image_dimensions(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and len(header) >= 33:
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        return (width, height) if 0 < width < 2**31 and 0 < height < 2**31 else None

    if not header.startswith(b"\xff\xd8"):
        return None

    offset = 2
    while offset < len(header) and header[offset] == 0xFF:
        while offset < len(header) and header[offset] == 0xFF:
            offset += 1
        if offset + 3 > len(header):
            break
        marker = header[offset]
        if marker in {0x00, 0xD8, 0xD9, 0xDA} or 0xD0 <= marker <= 0xD7:
            break
        offset += 1
        if marker == 0x01:
            continue
        length = int.from_bytes(header[offset:offset + 2], "big")
        if length < 2 or offset + length > len(header):
            break
        if marker in JPEG_FRAME_MARKERS and length >= 8:
            height = int.from_bytes(header[offset + 3:offset + 5], "big")
            width = int.from_bytes(header[offset + 5:offset + 7], "big")
            return (width, height) if width and height else None
        offset += length
    return None


def read_image_header(s3, bucket, key, obj):
    request = {"Bucket": bucket, "Key": key, "Range": f"bytes=0-{IMAGE_HEADER_LIMIT - 1}"}
    if obj.get("versionId"):
        request["VersionId"] = obj["versionId"]
    if obj.get("eTag"):
        request["IfMatch"] = '"' + obj["eTag"].strip('"') + '"'
    with closing(s3.get_object(**request)["Body"]) as body:
        return body.read(IMAGE_HEADER_LIMIT)


def lambda_handler(event, context):
    summary = {"processed": 0, "flagged": 0, "skipped": 0}
    s3 = None
    for record in event.get("Records", []):
        if record.get("eventSource") != "aws:s3" or record.get("eventName") != "ObjectCreated:Put":
            summary["skipped"] += 1
            continue

        obj = record["s3"]["object"]
        key = unquote_plus(obj["key"])
        if not key.startswith("docs/"):
            summary["skipped"] += 1
            continue

        category = FILE_CATEGORIES.get(PurePosixPath(key).suffix.lower(), "other")
        size = obj["size"]
        flags = []
        if size == 0:
            flags.append("empty_file")
        if category == "other":
            flags.append("unsupported_extension")

        details = {
            "event": "locker_document_upload",
            "category": category,
            "size_bytes": size,
            "flags": flags,
        }
        if category == "image" and size > 0:
            if s3 is None:
                s3 = boto3.client("s3")
            try:
                header = read_image_header(s3, record["s3"]["bucket"]["name"], key, obj)
            except ClientError as error:
                if error.response["Error"]["Code"] not in {
                    "NoSuchKey", "NoSuchVersion", "PreconditionFailed", "412", "InvalidRange"
                }:
                    raise
                flags.append("image_unavailable")
            else:
                dimensions = image_dimensions(header)
                if dimensions is None:
                    flags.append("image_dimensions_unavailable")
                else:
                    details["width"], details["height"] = dimensions

        print(json.dumps(details))
        summary["processed"] += 1
        summary["flagged"] += bool(flags)

    return summary
