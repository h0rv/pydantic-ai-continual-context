"""Immutable UTF-8 pages. Cloud SDKs are optional and owned by the caller."""

from __future__ import annotations

import asyncio
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING

from pydantic_ai_context_management.archive import (
    PAGE_SIZE,
    ArchiveEntry,
    Page,
    Scope,
    reference,
)

if TYPE_CHECKING:
    from google.cloud.storage import Bucket
    from types_boto3_s3.client import S3Client

_REF = re.compile(r"[0-9a-f]{64}")
_PAGE = re.compile(rf"{_REF.pattern}\.(?:0|[1-9][0-9]{{0,18}})")
# SHA-256 digest, final page flag, then at most four UTF-8 bytes per character.
_MAX_BYTES = 32 + 1 + 4 * PAGE_SIZE


def _directory(scope: Scope) -> str:
    return reference(
        json.dumps([scope.user_id, scope.conversation_id], separators=(",", ":"))
    )


def _digest(directory: str, name: str, payload: bytes) -> bytes:
    return sha256(f"{directory}/{name}\0".encode() + payload).digest()


class _ObjectArchive(ABC):
    __slots__ = ()

    async def save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        await asyncio.to_thread(self._save, scope, tuple(outputs))

    def _save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        directory = _directory(scope)
        for entry in outputs:
            ref, text = entry.ref, entry.text
            last = max(0, (len(text) - 1) // PAGE_SIZE)
            # Publish page zero only after every continuation is in place.
            for page in range(last, -1, -1):
                name = f"{ref}.{page}"
                start = page * PAGE_SIZE
                flag = b"1" if page == last else b"0"
                payload = flag + text[start : start + PAGE_SIZE].encode()
                data = _digest(directory, name, payload) + payload
                if (
                    not self._create(directory, name, data)
                    and self._get(directory, name) != data
                ):
                    raise OSError("Existing page does not match its reference")

    async def read(self, scope: Scope, ref: str, page: int = 0) -> Page | None:
        if not _REF.fullmatch(ref) or not 0 <= page < 2**63:
            return None
        return await asyncio.to_thread(self._read, scope, ref, page)

    def _read(self, scope: Scope, ref: str, page: int) -> Page | None:
        directory, name = _directory(scope), f"{ref}.{page}"
        data = self._get(directory, name)
        if data is None:
            return None
        digest, payload = data[:32], data[32:]
        if len(data) > _MAX_BYTES or digest != _digest(directory, name, payload):
            raise OSError("Stored page does not match its reference")
        flag, text = payload[:1], payload[1:].decode()
        if flag == b"1" and len(text) <= PAGE_SIZE:
            return Page(text, None)
        if flag == b"0" and len(text) == PAGE_SIZE:
            return Page(text, page + 1)
        raise OSError("Invalid stored page")

    async def delete(self, scope: Scope) -> None:
        await asyncio.to_thread(self._delete, _directory(scope))

    @abstractmethod
    def _create(self, directory: str, name: str, data: bytes) -> bool:
        """Return False only when the destination already exists."""

    @abstractmethod
    def _get(self, directory: str, name: str) -> bytes | None: ...

    @abstractmethod
    def _delete(self, directory: str) -> None: ...


@dataclass(frozen=True, slots=True)
class S3Archive(_ObjectArchive):
    """Use a synchronous boto3 S3 client with conditional PUT support."""

    client: S3Client
    bucket: str
    prefix: str = "continual-context/v2"

    def _create(self, directory: str, name: str, data: bytes) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=f"{self.prefix}/{directory}/{name}",
                Body=data,
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "PreconditionFailed":
                return False
            raise
        return True

    def _get(self, directory: str, name: str) -> bytes | None:
        from botocore.exceptions import ClientError

        try:
            result = self.client.get_object(
                Bucket=self.bucket,
                Key=f"{self.prefix}/{directory}/{name}",
                Range=f"bytes=0-{_MAX_BYTES}",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise
        with closing(result["Body"]) as body:
            return body.read(_MAX_BYTES + 1)

    def _delete(self, directory: str) -> None:
        prefix = f"{self.prefix}/{directory}/"
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", ()):
                key = item.get("Key", "")
                if key.startswith(prefix) and _PAGE.fullmatch(key[len(prefix) :]):
                    self.client.delete_object(Bucket=self.bucket, Key=key)


@dataclass(frozen=True, slots=True)
class GCSArchive(_ObjectArchive):
    """Use a synchronous google.cloud.storage Bucket."""

    bucket: Bucket
    prefix: str = "continual-context/v2"

    def _create(self, directory: str, name: str, data: bytes) -> bool:
        from google.api_core.exceptions import PreconditionFailed

        blob = self.bucket.blob(f"{self.prefix}/{directory}/{name}")
        try:
            blob.upload_from_string(data, if_generation_match=0)
        except PreconditionFailed:
            return False
        return True

    def _get(self, directory: str, name: str) -> bytes | None:
        from google.api_core.exceptions import NotFound

        blob = self.bucket.blob(f"{self.prefix}/{directory}/{name}")
        try:
            return blob.download_as_bytes(start=0, end=_MAX_BYTES, raw_download=True)
        except NotFound:
            return None

    def _delete(self, directory: str) -> None:
        from google.api_core.exceptions import NotFound

        prefix = f"{self.prefix}/{directory}/"
        for blob in self.bucket.list_blobs(prefix=prefix):
            if blob.name.startswith(prefix) and _PAGE.fullmatch(
                blob.name[len(prefix) :]
            ):
                try:
                    self.bucket.delete_blob(
                        blob.name, if_generation_match=blob.generation
                    )
                except NotFound:
                    pass
