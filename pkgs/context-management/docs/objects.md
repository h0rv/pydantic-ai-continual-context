# File and object archives

Choose one archive and pass it to `context_management(archive=archive)`. Keep the directory or bucket private and outside the agent's workspace. Your application must authorize the user and conversation IDs on every run.

## Local files

```python
from pathlib import Path
from pydantic_ai_context_management.filesystem import FileArchive

archive = FileArchive(Path.home() / ".context")
```

Use a directory that only your application can modify. The filesystem must support hard links. The archive writes a private temporary file and links it into place only after flushing its contents. It does not change permissions on existing directories.

## Amazon S3

In a checkout, run `uv sync --extra s3`. Supply a synchronous boto3 client for a bucket that supports conditional writes.

```python
import boto3
from pydantic_ai_context_management.objects import S3Archive

archive = S3Archive(boto3.client("s3"), "my-private-bucket", prefix="reports")
```

## Google Cloud Storage

In a checkout, run `uv sync --extra gcs`. Supply a bucket from a synchronous Google Cloud Storage client.

```python
from google.cloud import storage
from pydantic_ai_context_management.objects import GCSArchive

client = storage.Client()
archive = GCSArchive(client.bucket("my-private-bucket"), prefix="reports")
```

Your application configures credentials and closes the clients. Grant permission to create, read, list and delete objects under a dedicated prefix. Both cloud archives default to `continual-context/v2`. Keep the prefix stable across runs.

## Storage and deletion

The archive stores each page in a separate file or object at `<scope digest>/<reference>.<page number>` under the root or prefix. Page numbers start at zero. The scope digest is the SHA-256 hash of a compact JSON array containing the user ID followed by the conversation ID. Anonymous users have a JSON `null` ID. These hashes do not encrypt the text.

Each page holds up to 4,096 characters of UTF-8 text and a flag that marks the last page. A cloud read makes one GET request for at most 16,418 bytes, including one extra byte to detect oversized pages. The archive checks the SHA-256 digest of the page key, flag and text before returning the page. It runs storage operations in worker threads.

Pass a sequence of `ArchiveEntry(text=...)` values to `save`. Each entry computes its own reference. The archive writes page zero last, so you can read the whole output once you can read page zero. If a write fails, later pages may already exist and you can still read them by number. Retry the same batch safely. The archive checks existing pages rather than replacing them.

Stop writers and let outstanding storage operations finish before calling `await archive.delete(scope)`. Retry deletion if it fails partway through. For cloud storage, deletion removes current objects. Check bucket versioning and retention settings if you also need to erase older copies.
