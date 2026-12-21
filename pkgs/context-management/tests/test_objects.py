from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from typing import TypedDict
from unittest.mock import call, patch

import pytest

from pydantic_ai_context_management.archive import (
    PAGE_SIZE,
    ArchiveEntry,
    Page,
    Scope,
    reference,
)
from pydantic_ai_context_management.objects import GCSArchive, S3Archive

pytestmark = pytest.mark.asyncio

_SCOPE = Scope("../chat", "owner")
_DIRECTORY = reference('["owner","../chat"]')
_PREFIX = f"private/{_DIRECTORY}/"
_TEXT = "λ" * PAGE_SIZE + "𐐀\0"
_ENTRY = ArchiveEntry(text=_TEXT)
_REF = _ENTRY.ref
_FIRST = f"{_PREFIX}{_REF}.0"
_LAST = f"{_PREFIX}{_REF}.1"
_END = 33 + 4 * PAGE_SIZE


def _page(key: str, payload: bytes) -> bytes:
    return (
        sha256(key.removeprefix("private/").encode() + b"\0" + payload).digest()
        + payload
    )


_FIRST_DATA = _page(_FIRST, b"0" + _TEXT[:PAGE_SIZE].encode())
_LAST_DATA = _page(_LAST, b"1" + _TEXT[PAGE_SIZE:].encode())


class _Response(TypedDict, total=False):
    Body: BytesIO
    Contents: list[_Item]
    IsTruncated: bool
    NextContinuationToken: str


class _Item(TypedDict):
    Key: str


async def test_s3_conditional_replay_and_errors() -> None:
    boto3 = pytest.importorskip("boto3")
    from botocore.exceptions import ClientError
    from botocore.stub import Stubber
    from types_boto3_s3.type_defs import (
        GetObjectRequestTypeDef,
        PutObjectRequestTypeDef,
    )

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    archive = S3Archive(client, "bucket", "private")
    pages = ((_LAST, _LAST_DATA), (_FIRST, _FIRST_DATA))
    with Stubber(client) as stub:
        for replay in (False, True):
            for key, data in pages:
                put = PutObjectRequestTypeDef(
                    Bucket="bucket", Key=key, Body=data, IfNoneMatch="*"
                )
                if not replay:
                    stub.add_response("put_object", _Response(), put)
                    continue
                stub.add_client_error(
                    "put_object",
                    "PreconditionFailed",
                    http_status_code=412,
                    expected_params=put,
                )
                stub.add_response(
                    "get_object",
                    _Response(Body=BytesIO(data)),
                    GetObjectRequestTypeDef(
                        Bucket="bucket", Key=key, Range=f"bytes=0-{_END}"
                    ),
                )
            await archive.save(_SCOPE, [_ENTRY])
        get = GetObjectRequestTypeDef(
            Bucket="bucket", Key=_LAST, Range=f"bytes=0-{_END}"
        )
        body = BytesIO(_LAST_DATA)
        stub.add_response("get_object", _Response(Body=body), get)
        stub.add_client_error(
            "get_object", "NoSuchKey", http_status_code=404, expected_params=get
        )
        stub.add_client_error(
            "get_object", "AccessDenied", http_status_code=403, expected_params=get
        )
        stub.add_client_error(
            "put_object",
            "AccessDenied",
            http_status_code=403,
            expected_params=PutObjectRequestTypeDef(
                Bucket="bucket", Key=_LAST, Body=_LAST_DATA, IfNoneMatch="*"
            ),
        )
        assert await archive.read(_SCOPE, _REF, 1) == Page("𐐀\0", None)
        assert body.closed
        assert await archive.read(_SCOPE, _REF, 1) is None
        with pytest.raises(ClientError, match="AccessDenied"):
            await archive.read(_SCOPE, _REF, 1)
        with pytest.raises(ClientError, match="AccessDenied"):
            await archive.save(_SCOPE, [_ENTRY])
        stub.assert_no_pending_responses()


async def test_s3_delete_paginates_and_only_removes_scoped_outputs() -> None:
    boto3 = pytest.importorskip("boto3")
    from botocore.stub import Stubber
    from types_boto3_s3.type_defs import (
        DeleteObjectRequestTypeDef,
        ListObjectsV2RequestTypeDef,
    )

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    archive = S3Archive(client, "bucket", "private")
    with Stubber(client) as stub:
        stub.add_response(
            "list_objects_v2",
            _Response(
                Contents=[
                    _Item(Key=key)
                    for key in (
                        _FIRST,
                        _PREFIX + "unrelated",
                        "other/" + _FIRST,
                        _LAST + "/nested",
                    )
                ],
                IsTruncated=True,
                NextContinuationToken="next",
            ),
            ListObjectsV2RequestTypeDef(Bucket="bucket", Prefix=_PREFIX),
        )
        stub.add_response(
            "delete_object",
            _Response(),
            DeleteObjectRequestTypeDef(Bucket="bucket", Key=_FIRST),
        )
        stub.add_response(
            "list_objects_v2",
            _Response(Contents=[_Item(Key=_LAST)]),
            ListObjectsV2RequestTypeDef(
                Bucket="bucket", Prefix=_PREFIX, ContinuationToken="next"
            ),
        )
        stub.add_response(
            "delete_object",
            _Response(),
            DeleteObjectRequestTypeDef(Bucket="bucket", Key=_LAST),
        )
        await archive.delete(_SCOPE)
        stub.assert_no_pending_responses()


async def test_gcs_conditional_replay_and_scoped_deletion() -> None:
    storage = pytest.importorskip("google.cloud.storage")
    from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed

    bucket = storage.Client.create_anonymous_client().bucket("bucket")
    archive = GCSArchive(bucket, "private")
    blob = bucket.blob(_FIRST, generation=42)
    with (
        patch.object(bucket, "blob", return_value=blob) as lookup,
        patch.object(blob, "upload_from_string") as upload,
        patch.object(blob, "download_as_bytes") as download,
    ):
        await archive.save(_SCOPE, [_ENTRY])
        assert lookup.call_args_list == [call(_LAST), call(_FIRST)]
        assert upload.call_args_list == [
            call(_LAST_DATA, if_generation_match=0),
            call(_FIRST_DATA, if_generation_match=0),
        ]
        upload.side_effect = PreconditionFailed("exists")
        download.side_effect = [_LAST_DATA, _FIRST_DATA]
        await archive.save(_SCOPE, [_ENTRY])
        download.reset_mock(side_effect=True)
        download.return_value = _FIRST_DATA
        assert await archive.read(_SCOPE, _REF) == Page(_TEXT[:PAGE_SIZE], 1)
        download.assert_called_once_with(start=0, end=_END, raw_download=True)
        download.return_value = b"corrupt"
        with pytest.raises(OSError, match="reference"):
            await archive.save(_SCOPE, [_ENTRY])
        download.side_effect = NotFound("missing")
        assert await archive.read(_SCOPE, _REF) is None
        download.side_effect = Forbidden("denied")
        with pytest.raises(Forbidden):
            await archive.read(_SCOPE, _REF)
    with (
        patch.object(
            bucket,
            "list_blobs",
            return_value=[
                blob,
                bucket.blob(_PREFIX + "keep"),
                bucket.blob("other/" + _LAST),
            ],
        ) as listing,
        patch.object(bucket, "delete_blob", side_effect=NotFound("gone")) as delete,
    ):
        await archive.delete(_SCOPE)
        listing.assert_called_once_with(prefix=_PREFIX)
        delete.assert_called_once_with(_FIRST, if_generation_match=42)
