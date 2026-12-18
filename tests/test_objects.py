from io import BytesIO
from unittest.mock import patch

import pytest

from pydantic_ai_continual_context.archive import (
    PAGE_SIZE,
    ArchiveEntry,
    Page,
    Scope,
    reference,
)
from pydantic_ai_continual_context.objects import GCSArchive, S3Archive

pytestmark = pytest.mark.asyncio

_SCOPE = Scope("../chat", "owner")
_PREFIX = "private/" + reference('["owner","../chat"]') + "/"
_TEXT = "λ" * PAGE_SIZE + "𐐀\0"
_ENTRY = ArchiveEntry(text=_TEXT)
_REF = _ENTRY.ref
_KEY = _PREFIX + _REF


async def test_s3_conditional_replay_and_errors() -> None:
    boto3 = pytest.importorskip("boto3")
    from botocore.exceptions import ClientError
    from botocore.stub import Stubber

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    archive = S3Archive(client, "bucket", "private")
    get = {"Bucket": "bucket", "Key": _KEY}
    put = {**get, "Body": _TEXT.encode(), "IfNoneMatch": "*"}
    with Stubber(client) as stub:
        stub.add_response("put_object", {}, put)
        stub.add_client_error(
            "put_object",
            "PreconditionFailed",
            http_status_code=412,
            expected_params=put,
        )
        stub.add_response("get_object", {"Body": BytesIO(_TEXT.encode())}, get)
        body = BytesIO(_TEXT.encode())
        stub.add_response("get_object", {"Body": body}, get)
        stub.add_client_error(
            "get_object", "NoSuchKey", http_status_code=404, expected_params=get
        )
        stub.add_client_error(
            "get_object", "AccessDenied", http_status_code=403, expected_params=get
        )
        stub.add_client_error(
            "put_object", "AccessDenied", http_status_code=403, expected_params=put
        )
        for _ in range(2):
            await archive.save(_SCOPE, [_ENTRY])
        assert await archive.read(_SCOPE, _REF, 1) == Page("𐐀\0", None)
        assert body.closed
        assert await archive.read(_SCOPE, _REF) is None
        with pytest.raises(ClientError, match="AccessDenied"):
            await archive.read(_SCOPE, _REF)
        with pytest.raises(ClientError, match="AccessDenied"):
            await archive.save(_SCOPE, [_ENTRY])
        stub.assert_no_pending_responses()


async def test_s3_delete_paginates_and_only_removes_scoped_outputs() -> None:
    boto3 = pytest.importorskip("boto3")
    from botocore.stub import Stubber

    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    )
    archive = S3Archive(client, "bucket", "private")
    listing = {"Bucket": "bucket", "Prefix": _PREFIX}
    second = _PREFIX + reference("other")
    with Stubber(client) as stub:
        stub.add_response(
            "list_objects_v2",
            {
                "Contents": [{"Key": _KEY}, {"Key": _PREFIX + "unrelated"}],
                "IsTruncated": True,
                "NextContinuationToken": "next",
            },
            listing,
        )
        stub.add_response("delete_object", {}, {"Bucket": "bucket", "Key": _KEY})
        stub.add_response(
            "list_objects_v2",
            {"Contents": [{"Key": second}]},
            {**listing, "ContinuationToken": "next"},
        )
        stub.add_response("delete_object", {}, {"Bucket": "bucket", "Key": second})
        await archive.delete(_SCOPE)
        stub.assert_no_pending_responses()


async def test_gcs_conditional_replay_and_scoped_deletion() -> None:
    storage = pytest.importorskip("google.cloud.storage")
    from google.api_core.exceptions import Forbidden, NotFound, PreconditionFailed

    bucket = storage.Client.create_anonymous_client().bucket("bucket")
    archive = GCSArchive(bucket, "private")
    blob = bucket.blob(_KEY, generation=42)
    with (
        patch.object(bucket, "blob", return_value=blob) as lookup,
        patch.object(blob, "upload_from_string") as upload,
        patch.object(
            blob, "download_as_bytes", return_value=_TEXT.encode()
        ) as download,
    ):
        await archive.save(_SCOPE, [_ENTRY])
        lookup.assert_called_once_with(_KEY)
        upload.assert_called_once_with(_TEXT.encode(), if_generation_match=0)
        upload.side_effect = PreconditionFailed("exists")
        await archive.save(_SCOPE, [_ENTRY])
        assert await archive.read(_SCOPE, _REF) == Page(_TEXT[:PAGE_SIZE], 1)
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
            bucket, "list_blobs", return_value=[blob, bucket.blob(_PREFIX + "keep")]
        ) as listing,
        patch.object(bucket, "delete_blob", side_effect=NotFound("gone")) as delete,
    ):
        await archive.delete(_SCOPE)
        listing.assert_called_once_with(prefix=_PREFIX)
        delete.assert_called_once_with(_KEY, if_generation_match=42)
