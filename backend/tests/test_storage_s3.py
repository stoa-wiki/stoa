import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from stoa.config import Settings
from stoa.providers.storage import FilesystemStorage, S3Storage, get_storage


@mock_aws
def test_s3_roundtrip_and_exists():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    assert store.exists("a/b.txt") is False
    uri = store.put("a/b.txt", b"payload")
    assert uri == "s3://stoa-test/a/b.txt"
    assert store.get("a/b.txt") == b"payload"
    assert store.exists("a/b.txt") is True


@mock_aws
def test_s3_get_missing_raises_keyerror():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")
    try:
        store.get("missing.txt")
        assert False, "expected KeyError"
    except KeyError:
        pass


@mock_aws
def test_s3_uri_construction_preserves_nested_key():
    """The returned URI is s3://<bucket>/<key> with the key verbatim (POSIX-style path)."""
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    key = "brains/b1/raw/2024/notes.md"
    uri = store.put(key, b"x")
    assert uri == f"s3://stoa-test/{key}"
    # The object is stored under the exact key — fetch it back via the raw client.
    raw = boto3.client("s3", region_name="us-east-1").get_object(Bucket="stoa-test", Key=key)
    assert raw["Body"].read() == b"x"


@mock_aws
def test_s3_overwrite_replaces_content():
    """S3 keys are last-write-wins; put() to an existing key overwrites it.

    (The StorageProvider contract documents objects as immutable by convention — the
    provider does not *enforce* immutability, and S3 PutObject semantics are overwrite.
    This pins the actual behavior so a future immutability guard is a deliberate change.)
    """
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    store.put("k.txt", b"first")
    assert store.get("k.txt") == b"first"
    store.put("k.txt", b"second")
    assert store.get("k.txt") == b"second"


@mock_aws
def test_s3_handles_largeish_binary_content():
    """Round-trip a multi-megabyte binary blob unchanged (PutObject/GetObject, no multipart)."""
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    blob = bytes(range(256)) * 8192  # 2 MiB, every byte value represented
    uri = store.put("big.bin", blob)
    assert uri == "s3://stoa-test/big.bin"
    fetched = store.get("big.bin")
    assert fetched == blob
    assert len(fetched) == len(blob)


@mock_aws
def test_s3_empty_payload_roundtrip():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    store.put("empty.txt", b"")
    assert store.exists("empty.txt") is True
    assert store.get("empty.txt") == b""


@mock_aws
def test_s3_exists_propagates_unexpected_clienterror():
    """exists() maps only 404/NoSuchKey/NotFound to False; other errors (e.g. 403) propagate.

    Guards against a too-broad ``except`` swallowing real failures (a bucket-policy denial
    must not be silently reported as 'object does not exist').
    """
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    def _raise_access_denied(*args, **kwargs):
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "HeadObject"
        )

    store.client.head_object = _raise_access_denied
    with pytest.raises(ClientError) as exc:
        store.exists("k.txt")
    assert exc.value.response["Error"]["Code"] == "AccessDenied"


@mock_aws
def test_s3_get_propagates_unexpected_clienterror():
    """get() maps only NoSuchKey/404 to KeyError; other ClientErrors propagate unchanged."""
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    def _raise_access_denied(*args, **kwargs):
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "GetObject"
        )

    store.client.get_object = _raise_access_denied
    with pytest.raises(ClientError) as exc:
        store.get("k.txt")
    assert exc.value.response["Error"]["Code"] == "AccessDenied"


@mock_aws
def test_s3_delete_removes_object_and_is_idempotent():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="stoa-test")
    store = S3Storage(bucket="stoa-test", region="us-east-1")

    store.put("k/doc.md", b"x")
    assert store.exists("k/doc.md") is True
    store.delete("k/doc.md")
    assert store.exists("k/doc.md") is False
    # idempotent: deleting an absent key does not raise
    store.delete("k/doc.md")


def test_get_storage_returns_s3_when_configured():
    """The provider factory selects S3Storage and threads bucket + region from Settings."""
    settings = Settings(
        _env_file=None,
        storage_provider="s3",
        s3_bucket="my-bucket",
        aws_region="us-west-2",
    )
    store = get_storage(settings)
    assert isinstance(store, S3Storage)
    assert store.bucket == "my-bucket"
    assert store.client.meta.region_name == "us-west-2"


def test_get_storage_returns_filesystem_by_default():
    settings = Settings(_env_file=None)  # storage_provider defaults to "filesystem"
    store = get_storage(settings)
    assert isinstance(store, FilesystemStorage)
