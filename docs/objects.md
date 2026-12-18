# File and object archives

Choose one archive and pass it to `RecoverableToolResults(archive=archive)`. Keep the directory or bucket private and outside the agent's workspace. Your application must authorize the user and conversation IDs on every run.

## Local files

```python
from pathlib import Path
from pydantic_ai_continual_context.filesystem import FileArchive

archive = FileArchive(Path.home() / ".context")
```

Use a directory that only your application can modify. The filesystem must support hard links. The archive writes a private temporary file and links it into place only after flushing its contents. It does not change permissions on existing directories.

## Amazon S3

Install `pydantic-ai-continual-context[s3]`. Supply a synchronous boto3 client for a bucket that supports conditional writes.

```python
import boto3
from pydantic_ai_continual_context.objects import S3Archive

archive = S3Archive(boto3.client("s3"), "my-private-bucket", prefix="reports")
```

## Google Cloud Storage

Install `pydantic-ai-continual-context[gcs]`. Supply a bucket from a synchronous Google Cloud Storage client.

```python
from google.cloud import storage
from pydantic_ai_continual_context.objects import GCSArchive

client = storage.Client()
archive = GCSArchive(client.bucket("my-private-bucket"), prefix="reports")
```

Your application configures credentials and closes the clients. Grant permission to create, read, list and delete objects under a dedicated prefix. Both cloud archives default to `continual-context/v1`. Keep the prefix stable across runs.

## Storage and deletion

Each output occupies one UTF-8 object at `<scope digest>/<reference>` under the root or prefix. The scope digest is the SHA-256 hash of a compact JSON array containing the user ID followed by the conversation ID. Anonymous users have a JSON `null` ID. These hashes do not encrypt the text.

Each page read downloads the entire output and verifies its hash before returning up to 4,096 characters. Choose a database archive if you need to read small pages from very large outputs. The archive performs storage operations in worker threads.

Pass a sequence of `ArchiveEntry(text=...)` values to `save`. Each entry computes its own reference. Each write is atomic, but a failed batch can leave complete outputs behind. Retry the same batch safely. The archive verifies existing content rather than replacing it.

Stop writers and let outstanding storage operations finish before calling `await archive.delete(scope)`. Retry deletion if it fails partway through. For cloud storage, deletion removes current objects. Check bucket versioning and retention settings if you also need to erase older copies.
