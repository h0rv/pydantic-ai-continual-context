"""Immutable UTF-8 objects. Cloud SDKs are optional and owned by the caller."""

import asyncio
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic_ai_continual_context.archive import (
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


def _directory(scope: Scope) -> str:
    return reference(
        json.dumps([scope.user_id, scope.conversation_id], separators=(",", ":"))
    )


class _ObjectArchive(ABC):
    __slots__ = ()

    async def save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        await asyncio.to_thread(self._save, scope, tuple(outputs))

    def _save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        directory = _directory(scope)
        for entry in outputs:
            ref = entry.ref
            data = entry.text.encode()
            # A conditional write conflict is safe only for an intact replay.
            if (
                not self._create(directory, ref, data)
                and self._get(directory, ref) != data
            ):
                raise OSError("Existing output does not match its reference")

    async def read(self, scope: Scope, ref: str, page: int = 0) -> Page | None:
        if not _REF.fullmatch(ref) or not 0 <= page < 2**63:
            return None
        return await asyncio.to_thread(self._read, scope, ref, page)

    def _read(self, scope: Scope, ref: str, page: int) -> Page | None:
        data = self._get(_directory(scope), ref)
        if data is None:
            return None
        text = data.decode()
        if reference(text) != ref:
            raise OSError("Stored output does not match its reference")
        start = page * PAGE_SIZE
        if page and start >= len(text):
            return None
        end = start + PAGE_SIZE
        return Page(text[start:end], page + 1 if end < len(text) else None)

    async def delete(self, scope: Scope) -> None:
        await asyncio.to_thread(self._delete, _directory(scope))

    @abstractmethod
    def _create(self, directory: str, ref: str, data: bytes) -> bool:
        """Return False only when the destination already exists."""

    @abstractmethod
    def _get(self, directory: str, ref: str) -> bytes | None: ...

    @abstractmethod
    def _delete(self, directory: str) -> None: ...


@dataclass(frozen=True, slots=True)
class S3Archive(_ObjectArchive):
    """Use a synchronous boto3 S3 client with conditional PUT support."""

    client: S3Client
    bucket: str
    prefix: str = "continual-context/v1"

    def _create(self, directory: str, ref: str, data: bytes) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.put_object(
                Bucket=self.bucket,
                Key=f"{self.prefix}/{directory}/{ref}",
                Body=data,
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "PreconditionFailed":
                return False
            raise
        return True

    def _get(self, directory: str, ref: str) -> bytes | None:
        from botocore.exceptions import ClientError

        try:
            result = self.client.get_object(
                Bucket=self.bucket, Key=f"{self.prefix}/{directory}/{ref}"
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise
        with closing(result["Body"]) as body:
            return body.read()

    def _delete(self, directory: str) -> None:
        prefix = f"{self.prefix}/{directory}/"
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", ()):
                key = item.get("Key", "")
                if key.startswith(prefix) and _REF.fullmatch(key[len(prefix) :]):
                    self.client.delete_object(Bucket=self.bucket, Key=key)


@dataclass(frozen=True, slots=True)
class GCSArchive(_ObjectArchive):
    """Use a synchronous google.cloud.storage Bucket."""

    bucket: Bucket
    prefix: str = "continual-context/v1"

    def _create(self, directory: str, ref: str, data: bytes) -> bool:
        from google.api_core.exceptions import PreconditionFailed

        blob = self.bucket.blob(f"{self.prefix}/{directory}/{ref}")
        try:
            blob.upload_from_string(data, if_generation_match=0)
        except PreconditionFailed:
            return False
        return True

    def _get(self, directory: str, ref: str) -> bytes | None:
        from google.api_core.exceptions import NotFound

        blob = self.bucket.blob(f"{self.prefix}/{directory}/{ref}")
        try:
            return blob.download_as_bytes()
        except NotFound:
            return None

    def _delete(self, directory: str) -> None:
        from google.api_core.exceptions import NotFound

        prefix = f"{self.prefix}/{directory}/"
        for blob in self.bucket.list_blobs(prefix=prefix):
            if blob.name.startswith(prefix) and _REF.fullmatch(
                blob.name[len(prefix) :]
            ):
                try:
                    self.bucket.delete_blob(
                        blob.name, if_generation_match=blob.generation
                    )
                except NotFound:
                    pass
