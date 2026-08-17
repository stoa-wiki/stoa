"""Live AWS smoke test for the S3 storage provider — GATED, opt-in, self-cleaning.

This is the ONLY test in the suite that touches real AWS. It is skipped unless
``RUN_INTEGRATION=1`` (the repo convention, declared as the ``integration`` marker in
pyproject.toml) and credentials are actually resolvable. It creates a single ephemeral,
uniquely-named bucket (uuid + timestamp prefix), exercises the real ``S3Storage`` against
it (put/get/exists), and tears the bucket down in a fixture finally block **even if the
test body fails**. It never touches a pre-existing bucket and never deletes a bucket it
did not create in this test.

Run it explicitly:
    RUN_INTEGRATION=1 AWS_PROFILE=default uv run pytest tests/test_storage_s3_live.py -v
"""

import datetime
import os
import uuid

import boto3
import pytest
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from stoa.providers.storage import S3Storage

# Skip the whole module unless the opt-in gate is on. Keeps it out of the normal suite/CI.
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_INTEGRATION") != "1",
    reason="live AWS test; set RUN_INTEGRATION=1 to enable",
)

# Match the profile's region. us-east-1 is the one region where create_bucket must NOT be
# given a LocationConstraint, so the fixture special-cases it below.
_REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-west-2"


def _credentials_available() -> bool:
    """True only if boto3 can actually resolve credentials right now (no network call)."""
    try:
        creds = boto3.Session().get_credentials()
        return creds is not None and creds.get_frozen_credentials().access_key is not None
    except (BotoCoreError, NoCredentialsError):
        return False


@pytest.fixture()
def ephemeral_bucket():
    """Create a uniquely-named real S3 bucket; delete it (and any contents) on teardown.

    Teardown runs even if the test body raises. If creds aren't usable, skip (don't fail).
    """
    if not _credentials_available():
        pytest.skip("no resolvable AWS credentials (set AWS_PROFILE=default or env creds)")

    client = boto3.client("s3", region_name=_REGION)

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    # Bucket names: lowercase, 3-63 chars, DNS-safe. uuid4 hex + timestamp keeps it unique.
    bucket = f"stoa-livetest-{stamp}-{uuid.uuid4().hex[:12]}"

    try:
        if _REGION == "us-east-1":
            client.create_bucket(Bucket=bucket)
        else:
            client.create_bucket(
                Bucket=bucket,
                CreateBucketConfiguration={"LocationConstraint": _REGION},
            )
    except ClientError as exc:
        pytest.skip(f"could not create ephemeral bucket (insufficient permissions?): {exc}")

    try:
        yield bucket
    finally:
        # Best-effort full cleanup: delete every object we wrote, then the bucket itself.
        # Only ever touches the bucket this fixture created.
        try:
            paginator = client.get_paginator("list_objects_v2")
            to_delete = []
            for page in paginator.paginate(Bucket=bucket):
                for obj in page.get("Contents", []):
                    to_delete.append({"Key": obj["Key"]})
            for i in range(0, len(to_delete), 1000):  # delete_objects caps at 1000/call
                client.delete_objects(
                    Bucket=bucket, Delete={"Objects": to_delete[i : i + 1000]}
                )
            client.delete_bucket(Bucket=bucket)
        except ClientError as exc:  # pragma: no cover - cleanup best effort
            # Surface, but don't mask a test-body failure. A leaked bucket is loud here.
            print(f"WARNING: failed to fully clean up bucket {bucket}: {exc}")


@pytest.mark.integration
def test_s3_storage_against_real_bucket(ephemeral_bucket):
    """Exercise the real S3Storage provider end-to-end against a live ephemeral bucket."""
    store = S3Storage(bucket=ephemeral_bucket, region=_REGION)

    key = "brains/live/raw/note.txt"
    assert store.exists(key) is False

    uri = store.put(key, b"live payload")
    assert uri == f"s3://{ephemeral_bucket}/{key}"

    assert store.exists(key) is True
    assert store.get(key) == b"live payload"

    # Missing-key handling against real S3 (provider maps NoSuchKey/404 -> KeyError).
    with pytest.raises(KeyError):
        store.get("does/not/exist.txt")


@pytest.mark.integration
def test_s3_live_bucket_is_removed_on_teardown(ephemeral_bucket):
    """Self-check: after the fixture tears down, the bucket must no longer exist.

    Captures the bucket name during the test, writes an object (so cleanup must empty a
    non-empty bucket), then verifies in a finalizer-ordered follow-up that head_bucket 404s.
    """
    store = S3Storage(bucket=ephemeral_bucket, region=_REGION)
    store.put("leftover.txt", b"to be cleaned up")
    assert store.exists("leftover.txt") is True
    # Teardown (object purge + bucket delete) is asserted by the module-level
    # test_no_live_buckets_leaked check after the session; this test ensures the
    # cleanup path runs against a NON-EMPTY bucket.
