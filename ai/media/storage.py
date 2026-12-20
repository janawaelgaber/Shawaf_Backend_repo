"""Private S3 object access. Never interpret an object key as a local path."""

import os
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
from botocore.config import Config


def bucket() -> str:
    return os.getenv("S3_BUCKET", "shawaf-media")


def client():
    return boto3.client(
        "s3", endpoint_url=os.getenv("S3_ENDPOINT_URL", "http://localhost:9000"),
        region_name="us-east-1", config=Config(s3={"addressing_style": "path"}),
    )


@contextmanager
def download(media_ref: str):
    with TemporaryDirectory() as directory, closing(client()) as s3:
        path = Path(directory) / "original.mp4"
        s3.download_file(bucket(), media_ref, str(path))
        yield path


def upload_clip(path: Path, key: str) -> None:
    with closing(client()) as s3:
        s3.upload_file(str(path), bucket(), key, ExtraArgs={"ContentType": "video/mp4"})
