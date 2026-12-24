"""Reads and writes the feed."""

import json
from pathlib import Path
from typing import Protocol

import boto3
from botocore.config import Config

ACCOUNT = "0118ae3e09eb0c27a8eb056b5b41afc2"
BUCKET = "arlberg-weather"
# why: the number is the format version. A breaking change needs a new one.
PREFIX = "weather/v1/"


class Store(Protocol):
    """Everything the service does with storage."""

    def read(self, name: str) -> dict | None:
        """Read one file, or nothing if there is none yet. Any other fault raises."""

    def write(self, name: str, data: dict) -> None:
        """Store one file."""


def _pack(data: dict) -> bytes:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return text.encode()


class Folder:
    """A folder on this computer, for trying the service out."""

    def __init__(self, folder: Path) -> None:
        """Use this folder."""
        self._folder = folder / PREFIX

    def read(self, name: str) -> dict | None:
        """Read one file."""
        file = self._folder / name
        return json.loads(file.read_bytes()) if file.exists() else None

    def write(self, name: str, data: dict) -> None:
        """Store one file."""
        file = self._folder / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(_pack(data))


class R2:
    """The real bucket. Unlike the one for the maps, it has no EU jurisdiction."""

    def __init__(self, access_key_id: str, secret_access_key: str) -> None:
        """Connect with a key that reaches this bucket only."""
        self._s3 = boto3.client(
            "s3",
            endpoint_url=f"https://{ACCOUNT}.r2.cloudflarestorage.com",
            region_name="auto",
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(request_checksum_calculation="when_required"),
        )

    def read(self, name: str) -> dict | None:
        """Read one file."""
        try:
            reply = self._s3.get_object(Bucket=BUCKET, Key=PREFIX + name)
        except self._s3.exceptions.NoSuchKey:
            return None
        return json.loads(reply["Body"].read())

    def write(self, name: str, data: dict) -> None:
        """Store one file."""
        self._s3.put_object(
            Bucket=BUCKET,
            Key=PREFIX + name,
            Body=_pack(data),
            ContentType="application/json",
        )
