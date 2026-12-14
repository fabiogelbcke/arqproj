"""Unio's own file store (A50), against moto's stand-in for S3/R2: keys made
only from ids, signed links that bind what the browser may send, a copy that
proves what it wrote, and R2's failures as storage problems."""

import base64
import hashlib
import os
import uuid
from urllib.parse import parse_qs, urlparse

import anyio
import boto3
import pytest
import requests
from moto import mock_aws

from backend.settings import Settings
from backend.storage import objects
from backend.storage.base import StorageError, StorageProblem
from backend.storage.objects import (
    DOWNLOAD_WINDOW_SECONDS,
    ObjectStore,
    R2Settings,
    thumbnail_key,
    version_key,
)

pytestmark = pytest.mark.anyio

BUCKET = "unio-test"
TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")
VERSION = uuid.UUID("22222222-2222-4222-8222-222222222222")
KEY = version_key(TENANT, VERSION)


@pytest.fixture
def store():
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1", config=objects.CLIENT_CONFIG)
        client.create_bucket(Bucket=BUCKET)
        yield ObjectStore(client, BUCKET)


async def as_chunks(data: bytes, size: int = 1024 * 1024):
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def read_all(store, key) -> bytes:
    return b"".join([chunk async for chunk in store.chunks(key)])


async def http(method, url, **values):
    """A browser's request, off the event loop."""
    return await anyio.to_thread.run_sync(
        lambda: requests.request(method, url, timeout=5, **values)
    )


def query(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlparse(url).query).items()}


# -- keys ----------------------------------------------------------------------------


def test_a_versions_key_names_its_tenant_and_its_id():
    assert version_key(TENANT, VERSION) == f"t/{TENANT}/v/{VERSION}"
    assert thumbnail_key(TENANT, VERSION, 480) == f"t/{TENANT}/thumb/{VERSION}/480.webp"


@pytest.mark.parametrize(
    "tenant, version",
    [
        (str(TENANT), VERSION),  # the same id, as text from a request
        (TENANT, str(VERSION)),
        (TENANT, "../../outro-escritorio"),
    ],
)
def test_a_key_is_never_made_from_text(tenant, version):
    with pytest.raises(TypeError):
        version_key(tenant, version)
    with pytest.raises(TypeError):
        thumbnail_key(tenant, version, 480)


def test_a_thumbnail_has_one_of_the_pages_sizes():
    with pytest.raises(ValueError):
        thumbnail_key(TENANT, VERSION, 481)


# -- links for the browser -----------------------------------------------------------


def test_an_upload_link_binds_the_size_and_type_agreed(store):
    upload = store.upload_link(KEY, 1234, "application/pdf")
    signed = query(upload.url)["X-Amz-SignedHeaders"].split(";")
    assert {"content-length", "content-type"} <= set(signed)
    assert query(upload.url)["X-Amz-Expires"] == str(objects.UPLOAD_SECONDS)
    assert upload.headers == {"Content-Type": "application/pdf"}


async def test_a_file_sent_through_its_upload_link_arrives(store):
    data = b"%PDF-1.7 planta"
    upload = store.upload_link(KEY, len(data), "application/pdf")
    answer = await http("PUT", upload.url, data=data, headers=upload.headers)
    assert answer.ok
    assert await store.size_of(KEY) == len(data)
    assert await read_all(store, KEY) == data


async def test_a_large_file_goes_up_in_parts_through_their_links(store):
    upload_id = await store.start_parts(KEY, "video/mp4")
    first, last = b"a" * (5 * 1024 * 1024), b"b" * 100  # every part but the last 5 MiB
    etags = {}
    for number, data in ((1, first), (2, last)):
        answer = await http("PUT", store.part_link(KEY, upload_id, number), data=data)
        assert answer.ok
        etags[number] = answer.headers["ETag"]
    await store.finish_parts(KEY, upload_id, etags, len(first) + len(last))
    assert await store.size_of(KEY) == len(first) + len(last)


async def test_parts_adding_up_to_more_than_agreed_never_become_a_file(store):
    """A part's link can't bind its size: the total is checked before joining."""
    upload_id = await store.start_parts(KEY, "video/mp4")
    etags = {}
    for number, data in ((1, b"a" * (5 * 1024 * 1024)), (2, b"b" * 100)):
        answer = await http("PUT", store.part_link(KEY, upload_id, number), data=data)
        etags[number] = answer.headers["ETag"]
    with pytest.raises(objects.SizeMismatch):
        await store.finish_parts(KEY, upload_id, etags, 5 * 1024 * 1024)
    assert await store.size_of(KEY) is None
    assert not store._client.list_multipart_uploads(Bucket=BUCKET).get("Uploads")


async def test_joining_only_some_parts_never_makes_a_shorter_file(store):
    """The size is checked on the parts being joined, not on every part sent."""
    upload_id = await store.start_parts(KEY, "video/mp4")
    first, last = b"a" * (5 * 1024 * 1024), b"b" * 100
    etags = {}
    for number, data in ((1, first), (2, last)):
        answer = await http("PUT", store.part_link(KEY, upload_id, number), data=data)
        etags[number] = answer.headers["ETag"]
    with pytest.raises(objects.SizeMismatch):
        await store.finish_parts(KEY, upload_id, {1: etags[1]}, len(first) + len(last))
    assert await store.size_of(KEY) is None


async def test_a_part_claimed_with_another_etag_is_refused(store):
    upload_id = await store.start_parts(KEY, "video/mp4")
    data = b"a" * 100
    await http("PUT", store.part_link(KEY, upload_id, 1), data=data)
    with pytest.raises(objects.SizeMismatch):
        await store.finish_parts(KEY, upload_id, {1: '"outra"'}, len(data))


@pytest.mark.parametrize("number", [0, 10_001])
def test_a_part_number_is_within_s3s_limits(store, number):
    with pytest.raises(ValueError):
        store.part_link(KEY, "upload", number)


def test_a_download_link_names_the_file_and_lasts_minutes(store):
    disposition = "attachment; filename=\"Planta.pdf\"; filename*=UTF-8''Planta.pdf"
    link = query(store.download_link(KEY, disposition, now=0))
    assert link["response-content-disposition"] == disposition
    assert link["X-Amz-Expires"] == str(2 * DOWNLOAD_WINDOW_SECONDS)


def test_a_download_link_is_the_same_within_a_window(store, monkeypatch):
    """So a page loaded again reuses the thumbnails the browser already has."""
    signed = []
    sign = store._sign
    monkeypatch.setattr(store, "_sign", lambda *a: signed.append(a) or sign(*a))
    start = 1_000 * DOWNLOAD_WINDOW_SECONDS
    first = store.download_link(KEY, "inline", now=start)
    assert store.download_link(KEY, "inline", now=start + DOWNLOAD_WINDOW_SECONDS - 1) == first
    assert len(signed) == 1
    store.download_link(KEY, "attachment", now=start)  # another name: its own link
    store.download_link(KEY, "inline", now=start + DOWNLOAD_WINDOW_SECONDS)  # the next window
    assert len(signed) == 3


async def test_a_download_link_fetches_the_file_under_its_name(store):
    data = b"planta"
    await store.put(KEY, as_chunks(data), "application/pdf")
    disposition = 'attachment; filename="Planta.pdf"'
    answer = await http("GET", store.download_link(KEY, disposition))
    assert answer.content == data
    assert answer.headers["Content-Disposition"] == disposition


# -- the server's own writes ---------------------------------------------------------


async def test_a_copy_reports_what_it_wrote(store):
    data = os.urandom(300_000)
    stored = await store.put(KEY, as_chunks(data, 64_000), "image/jpeg")
    assert stored.size == len(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert stored.md5 == hashlib.md5(data).hexdigest()  # what Drive's checksum is
    assert stored.etag_matches
    assert await read_all(store, KEY) == data


async def test_a_large_copy_goes_in_parts_and_still_proves_itself(store, monkeypatch):
    monkeypatch.setattr(objects, "PART_SIZE", 5 * 1024 * 1024)
    data = os.urandom(13 * 1024 * 1024)
    sent = []
    upload_part = store._client.upload_part
    monkeypatch.setattr(
        store._client, "upload_part", lambda **p: sent.append(p) or upload_part(**p)
    )
    stored = await store.put(KEY, as_chunks(data), "video/mp4")
    assert stored.etag_matches is None  # R2's rule for these ETags isn't promised
    assert len(sent) == 2
    for part, piece in zip(sent, (data[: 5 * 1024 * 1024], data[5 * 1024 * 1024 :]), strict=True):
        assert part["ContentMD5"] == base64.b64encode(hashlib.md5(piece).digest()).decode()
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert await read_all(store, KEY) == data


async def test_an_empty_file_is_copied(store):
    stored = await store.put(KEY, as_chunks(b""), "text/plain")
    assert stored.size == 0 and stored.etag_matches
    assert await store.size_of(KEY) == 0


async def test_a_copy_that_fails_midway_leaves_no_upload_behind(store, monkeypatch):
    monkeypatch.setattr(objects, "PART_SIZE", 5 * 1024 * 1024)

    async def broken():
        yield os.urandom(11 * 1024 * 1024)  # one part sent
        raise ConnectionError("Drive went away")

    with pytest.raises(ConnectionError):
        await store.put(KEY, broken(), "video/mp4")
    uploads = store._client.list_multipart_uploads(Bucket=BUCKET)
    assert not uploads.get("Uploads")
    assert await store.size_of(KEY) is None


# -- failures ----------------------------------------------------------------------


async def test_a_missing_object_has_no_size(store):
    assert await store.size_of(KEY) is None


async def test_reading_a_missing_object_is_not_found(store):
    with pytest.raises(StorageError) as raised:
        await read_all(store, KEY)
    assert raised.value.problem is StorageProblem.NOT_FOUND
    assert str(raised.value) == "not_found"  # R2's words stay in the detail


async def test_another_bucket_is_out_of_reach(store):
    elsewhere = ObjectStore(store._client, "outro-bucket")
    with pytest.raises(StorageError) as raised:
        await elsewhere.put(KEY, as_chunks(b"x"), "text/plain")
    assert raised.value.problem is StorageProblem.NOT_FOUND


# -- configuration -----------------------------------------------------------------


def test_no_bucket_is_used_until_every_setting_is_there():
    assert R2Settings.from_settings(Settings(r2_account_id="a", r2_bucket="b")) is None
    full = Settings(
        r2_account_id="conta", r2_access_key_id="id", r2_secret_access_key="s", r2_bucket="b"
    )
    assert R2Settings.from_settings(full) == R2Settings("conta", "id", "s", "b")


def test_the_r2_client_signs_for_the_accounts_endpoint():
    store = ObjectStore.for_r2(R2Settings("conta", "id", "segredo", "unio-producao"))
    link = urlparse(store.upload_link(KEY, 10, "application/pdf").url)
    assert link.netloc == "conta.r2.cloudflarestorage.com"
    assert link.path == f"/unio-producao/{KEY}"
