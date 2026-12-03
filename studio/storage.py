import hashlib
import os
import hmac
import re
from time import time
from functools import lru_cache
import boto3
from .config import settings

PUBLIC = frozenset(
    {
        "final.mp4",
        "preview.mp4",
        "thumbnail.jpg",
        "captions.srt",
        "captions.vtt",
        "words.json",
        "composition.json",
        "manifest.json",
        "quality.json",
        "narration.wav",
    }
)


def folder(project, version):
    return settings().data / "media" / project / f"v{version}"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def put_json(path, value):
    import json

    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


@lru_cache
def s3():
    return boto3.client("s3", endpoint_url=settings().s3_endpoint)


def valid_asset(name):
    return name in PUBLIC or bool(re.fullmatch(r"shots/[A-Za-z0-9_-]{1,80}\.mp4", name))


@lru_cache
def s3_downloads():
    endpoint = os.getenv("S3_PUBLIC_ENDPOINT")
    return boto3.client("s3", endpoint_url=endpoint) if endpoint else s3()


def archive(
    path,
    project,
    version,
    license_note="Studio original composition and narration; Flite SLT synthetic voice",
):
    name = path.relative_to(folder(project, version)).as_posix()
    if not valid_asset(name):
        raise ValueError("Invalid artifact path")
    key = f"{project}/v{version}/{name}"
    if settings().bucket:
        s3().upload_file(str(path), settings().bucket, key)
    return {
        "name": name,
        "storage_key": key,
        "sha256": sha(path),
        "size_bytes": path.stat().st_size,
        "license": license_note,
    }


def token(key, expiry):
    secret = settings().signing
    if len(secret) < 32:
        raise RuntimeError("Set STUDIO_SIGNING_KEY to at least 32 characters")
    return hmac.new(secret.encode(), f"{key}\n{expiry}".encode(), hashlib.sha256).hexdigest()


def asset_url(project, version, name):
    exp = int(time()) + 1800
    key = f"{project}/v{version}/{name}"
    return f"/api/v1/assets/{project}/{version}/{name}?expires={exp}&sig={token(key, exp)}"
