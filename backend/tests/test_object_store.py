"""Unio's own file store (A50), against a stand-in for Cloud Storage's JSON API:
keys made only from ids, upload sessions bound to their object, links signed
exactly as Google signs them, a copy that proves what it wrote and is cancelled
when it fails, and Google's failures as storage problems."""

import base64
import hashlib
import json
import os
import re
import uuid
from urllib.parse import parse_qs, unquote, urlsplit

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from backend.storage import objects
from backend.storage.base import StorageError, StorageProblem
from backend.storage.objects import (
    DOWNLOAD_WINDOW_SECONDS,
    AlreadyWritten,
    ObjectStore,
    SigningIdentity,
    google_signer,
    thumbnail_key,
    version_key,
)

pytestmark = pytest.mark.anyio

BUCKET = "unio-test"
TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")
VERSION = uuid.UUID("22222222-2222-4222-8222-222222222222")
KEY = version_key(TENANT, VERSION)


class FakeBucket:
    """Just enough of Cloud Storage's JSON API and resumable uploads: objects
    are written once (`ifGenerationMatch=0`), an upload's pieces must line up,
    and every call but a session's own needs a token."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.sessions: dict[str, dict] = {}
        self.started: list[dict] = []
        self.calls: list[httpx2.Request] = []
        self.fail: dict[str, list[int]] = {}  # call kind -> statuses to answer first
        self.keep_short = 0  # how many pieces to keep only half of
        self.unfinished = 0  # how many finishing requests to answer "not yet"

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.calls.append(request)
        url = urlsplit(str(request.url))
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if "upload_id" in query:
            return self._piece(request, query["upload_id"])
        if request.headers.get("Authorization") != "Bearer token":
            return httpx2.Response(401)
        kind = "start" if url.path.startswith("/upload/") else "read"
        if self.fail.get(kind):
            return httpx2.Response(self.fail[kind].pop(0), text="Google says no")
        bucket = url.path.split("/b/", 1)[1].split("/", 1)[0]
        if bucket != BUCKET:
            return httpx2.Response(404, json={"error": {"message": "No such bucket"}})
        if kind == "start":
            body = json.loads(request.content)
            session = str(len(self.sessions) + 1)
            self.sessions[session] = {"name": query["name"], "data": b"", **query}
            self.started.append({**query, **dict(request.headers), "body": body})
            location = f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o?uploadType=resumable&upload_id={session}"
            return httpx2.Response(200, headers={"Location": location})
        name = unquote(url.path.split("/o/", 1)[1])
        if name not in self.objects:
            return httpx2.Response(404)
        data = self.objects[name]
        if query.get("alt") == "media":
            return httpx2.Response(200, content=data)
        return httpx2.Response(200, json=self._describe(data))

    def _piece(self, request, session_id):
        session = self.sessions.get(session_id)
        if request.method == "DELETE":
            self.sessions.pop(session_id, None)
            return httpx2.Response(499)
        if session is None:
            return httpx2.Response(404)
        if self.fail.get("piece"):
            return httpx2.Response(self.fail["piece"].pop(0))
        span = re.fullmatch(r"bytes (?:(\d+)-(\d+)|\*)/(\d+|\*)", request.headers["Content-Range"])
        first, _last, total = span.groups()
        data = session["data"]
        if first is not None:
            if int(first) != len(data):
                return httpx2.Response(400, text="pieces must line up")
            arrived = request.content
            if self.keep_short:  # Cloud Storage may keep only part of a piece
                arrived = arrived[: len(arrived) // 2]
                self.keep_short -= 1
                total = "*"  # not all of it: no finishing
            session["data"] = data = data + arrived
        if self.unfinished and total != "*" and int(total) == len(data):
            self.unfinished -= 1
            total = "*"
        if total == "*" or int(total) != len(data):
            headers = {"Range": f"bytes=0-{len(data) - 1}"} if data else {}
            return httpx2.Response(308, headers=headers)
        if session["name"] in self.objects and session.get("ifGenerationMatch") == "0":
            return httpx2.Response(412)
        self.objects[session["name"]] = data
        del self.sessions[session_id]
        return httpx2.Response(200, json=self._describe(data))

    @staticmethod
    def _describe(data: bytes) -> dict:
        md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
        return {"size": str(len(data)), "md5Hash": md5}


async def token() -> str:
    return "token"


async def no_wait(_seconds: float) -> None:
    return None


@pytest.fixture
def bucket():
    return FakeBucket()


@pytest.fixture
async def store(bucket):
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(bucket)) as client:
        yield ObjectStore(client, token, BUCKET, sleep=no_wait)


async def as_chunks(data: bytes, size: int = 1024 * 1024):
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def read_all(store, key) -> bytes:
    return b"".join([chunk async for chunk in store.chunks(key)])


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


# -- the browser's uploads -----------------------------------------------------------


async def test_an_upload_session_is_for_one_new_object_of_the_agreed_size(store, bucket):
    session = await store.start_upload(KEY, 1234, "application/pdf", "https://alinea.myunio.app")
    started = bucket.started[0]
    assert started["name"] == KEY and started["body"]["name"] == KEY
    assert started["ifGenerationMatch"] == "0"  # never over an object already there
    assert started["x-upload-content-length"] == "1234"
    assert started["x-upload-content-type"] == "application/pdf"
    assert started["origin"] == "https://alinea.myunio.app"  # or the browser is refused
    assert "upload_id=" in session


async def test_a_file_sent_through_its_session_arrives(store, bucket):
    """The browser's side: pieces to the session's address, no token needed."""
    data = os.urandom(300_000)
    session = await store.start_upload(KEY, len(data), "image/jpeg", "https://alinea.myunio.app")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(bucket)) as browser:
        first = 256 * 1024
        resumed = await browser.put(
            session, content=data[:first], headers={"Content-Range": f"bytes 0-{first - 1}/*"}
        )
        assert resumed.status_code == 308  # interrupted here, the browser picks up later
        done = await browser.put(
            session,
            content=data[first:],
            headers={"Content-Range": f"bytes {first}-{len(data) - 1}/{len(data)}"},
        )
        assert done.status_code == 200
    found = await store.stat(KEY)
    assert found.size == len(data) and found.md5 == hashlib.md5(data).hexdigest()


@pytest.mark.parametrize("size", [-1, objects.MAX_FILE_SIZE + 1])
async def test_no_session_past_the_size_limit(store, bucket, size):
    with pytest.raises(ValueError):
        await store.start_upload(KEY, size, "video/mp4", "https://alinea.myunio.app")
    assert not bucket.started


# -- links to read ------------------------------------------------------------------

# A throwaway 1024-bit key, only for this test, kept as its two primes. The link
# below is what Google's own library (google-cloud-storage 2.19.0,
# `generate_signed_url_v4`) made with it for the same object, name and moment.
P = int(
    "f192fa6af49a04ef836efac9d1419a3a01fed208d1d8a4ec1d6de75a32c5bb30f3be63788625cd73ab9fee59"
    "040052076ddaf068e0aa2f597e0a961994b01bbb",
    16,
)
Q = int(
    "e5da9260e8a8653d788b63338883e99c0896ddbf7b8fa6587d82e4ec83a8d1a3a3ff5a056822b52576b9bc3d"
    "a9a2b3ce2a32e5cd807283285621611351cc2ccb",
    16,
)
GOOGLES_LINK = (
    "https://storage.googleapis.com/unio-test/t/11111111-1111-4111-8111-111111111111/v/22"
    "222222-2222-4222-8222-222222222222?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Credenti"
    "al=signer%40example.iam.gserviceaccount.com%2F19790705%2Fauto%2Fstorage%2Fgoog4_requ"
    "est&X-Goog-Date=19790705T052000Z&X-Goog-Expires=600&X-Goog-SignedHeaders=host&respon"
    "se-content-disposition=attachment%3B%20filename%3D%22Planta%20T%C3%A9rreo.pdf%22%3B%"
    "20filename%2A%3DUTF-8%27%27Planta%2520T%25C3%25A9rreo.pdf&X-Goog-Signature=b02764b67"
    "c40129e41d892da0460788d88a959fbe5bc2114fc318486a6b6e56a42a0f591019f4bcfe716dcfe899d2"
    "41e5ea0bfb2f56605280103a0626077be25931dde4226693b6495b9b3ba6439751875035c107d2bcf755"
    "ac2c948d83e7f48fa9d15cee1958e6c471a6505e04ad323cfc8eeaa0d95fcc7797c81913ab0d66c"
)


def _test_key():
    e, n = 65537, P * Q
    d = pow(e, -1, (P - 1) * (Q - 1))
    numbers = rsa.RSAPrivateNumbers(
        P,
        Q,
        d,
        rsa.rsa_crt_dmp1(d, P),
        rsa.rsa_crt_dmq1(d, Q),
        rsa.rsa_crt_iqmp(P, Q),
        rsa.RSAPublicNumbers(e, n),
    )
    return numbers.private_key()


def _signer(email="signer@example.iam.gserviceaccount.com", signed=None):
    key = _test_key()

    async def sign(payload: bytes) -> bytes:
        if signed is not None:
            signed.append(payload)
        return key.sign(payload, padding.PKCS1v15(), hashes.SHA256())

    return SigningIdentity(email, sign)


def _signing_store(signed=None):
    return ObjectStore(None, token, BUCKET, signer=_signer(signed=signed))


async def test_a_download_link_is_signed_exactly_as_google_signs_it():
    disposition = (
        "attachment; filename=\"Planta T\u00e9rreo.pdf\"; filename*=UTF-8''Planta%20T%C3%A9rreo.pdf"
    )
    link = await _signing_store().download_link(KEY, disposition, now=1_000_000 * 300 + 7)
    assert link == GOOGLES_LINK


async def test_a_download_link_is_the_same_within_a_window():
    """So a page loaded again reuses what the browser has, and Google isn't
    asked to sign again."""
    signed = []
    store = _signing_store(signed)
    start = 1_000 * DOWNLOAD_WINDOW_SECONDS
    first = await store.download_link(KEY, "inline", now=start)
    assert (
        await store.download_link(KEY, "inline", now=start + DOWNLOAD_WINDOW_SECONDS - 1) == first
    )
    assert len(signed) == 1
    await store.download_link(KEY, "attachment", now=start)  # another name: its own link
    await store.download_link(KEY, "inline", now=start + DOWNLOAD_WINDOW_SECONDS)  # next window
    assert len(signed) == 3


async def test_a_download_link_lasts_a_window_past_its_own():
    link = await _signing_store().download_link(KEY, "inline", now=0)
    query = {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}
    assert query["X-Goog-Expires"] == str(2 * DOWNLOAD_WINDOW_SECONDS)


async def test_without_a_service_account_no_link_is_signed(store):
    with pytest.raises(StorageError) as raised:
        await store.download_link(KEY, "inline")
    assert raised.value.problem is StorageProblem.NO_ACCESS


async def test_googles_signing_api_signs_as_the_account_itself():
    sent = []

    def iam(request):
        sent.append(request)
        return httpx2.Response(
            200, json={"keyId": "k", "signedBlob": base64.b64encode(b"sig").decode()}
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(iam)) as client:
        sign = google_signer(client, token, "portal-staging@arq-proj.iam.gserviceaccount.com")
        assert await sign(b"to sign") == b"sig"
    assert sent[0].url.path == (
        "/v1/projects/-/serviceAccounts/portal-staging@arq-proj.iam.gserviceaccount.com:signBlob"
    )
    assert json.loads(sent[0].content) == {"payload": base64.b64encode(b"to sign").decode()}
    assert sent[0].headers["Authorization"] == "Bearer token"


async def test_a_refused_signature_is_no_access():
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _r: httpx2.Response(403, text="denied"))
    ) as client:
        sign = google_signer(client, token, "portal-staging@arq-proj.iam.gserviceaccount.com")
        with pytest.raises(StorageError) as raised:
            await sign(b"x")
    assert raised.value.problem is StorageProblem.NO_ACCESS
    assert str(raised.value) == "no_access"  # Google's words stay in the detail


# -- the server's own writes ---------------------------------------------------------


async def test_a_copy_reports_what_it_wrote(store):
    data = os.urandom(300_000)
    stored = await store.put(KEY, as_chunks(data, 64_000), "image/jpeg")
    assert stored.size == len(data)
    assert stored.sha256 == hashlib.sha256(data).hexdigest()
    assert stored.md5 == hashlib.md5(data).hexdigest()  # what Drive's checksum is
    assert stored.md5_matches
    assert await read_all(store, KEY) == data


async def test_a_large_copy_goes_in_pieces_and_still_proves_itself(store, bucket, monkeypatch):
    monkeypatch.setattr(objects, "CHUNK_SIZE", 256 * 1024)
    data = os.urandom(700_000)  # two whole pieces and a short last one
    stored = await store.put(KEY, as_chunks(data, 100_000), "video/mp4")
    pieces = [c for c in bucket.calls if "upload_id" in str(c.url)]
    assert [c.headers["Content-Range"] for c in pieces] == [
        "bytes 0-262143/*",
        "bytes 262144-524287/*",
        "bytes 524288-699999/700000",
    ]
    assert stored.md5_matches and stored.sha256 == hashlib.sha256(data).hexdigest()
    assert await read_all(store, KEY) == data


async def test_a_copy_ending_on_a_piece_boundary_finishes_with_the_total(
    store, bucket, monkeypatch
):
    monkeypatch.setattr(objects, "CHUNK_SIZE", 256 * 1024)
    data = os.urandom(512 * 1024)
    await store.put(KEY, as_chunks(data), "video/mp4")
    pieces = [c for c in bucket.calls if "upload_id" in str(c.url)]
    assert pieces[-1].headers["Content-Range"] == f"bytes */{len(data)}"
    assert await store.size_of(KEY) == len(data)


async def test_an_empty_file_is_copied(store):
    stored = await store.put(KEY, as_chunks(b""), "text/plain")
    assert stored.size == 0 and stored.md5_matches
    assert await store.size_of(KEY) == 0


async def test_a_key_is_never_written_twice(store):
    await store.put(KEY, as_chunks(b"primeira"), "text/plain")
    with pytest.raises(AlreadyWritten):
        await store.put(KEY, as_chunks(b"segunda"), "text/plain")
    assert await read_all(store, KEY) == b"primeira"


async def test_a_copy_that_fails_midway_is_cancelled(store, bucket, monkeypatch):
    monkeypatch.setattr(objects, "CHUNK_SIZE", 256 * 1024)

    async def broken():
        yield os.urandom(300 * 1024)  # one piece sent
        raise ConnectionError("Drive went away")

    with pytest.raises(ConnectionError):
        await store.put(KEY, broken(), "video/mp4")
    assert bucket.calls[-1].method == "DELETE"
    assert not bucket.sessions
    assert await store.size_of(KEY) is None


async def test_what_a_piece_left_behind_is_sent_again(store, bucket, monkeypatch):
    """Cloud Storage may keep only part of a piece (its 308's `Range` says how
    much): the rest goes again, so the copy still lines up."""
    monkeypatch.setattr(objects, "CHUNK_SIZE", 256 * 1024)
    bucket.keep_short = 2
    data = os.urandom(600_000)
    stored = await store.put(KEY, as_chunks(data), "video/mp4")
    assert stored.md5_matches
    assert await read_all(store, KEY) == data


async def test_a_piece_that_fails_is_tried_again_from_what_arrived(store, bucket, monkeypatch):
    monkeypatch.setattr(objects, "CHUNK_SIZE", 256 * 1024)
    data = os.urandom(600_000)
    bucket.fail["piece"] = [503, 429]
    stored = await store.put(KEY, as_chunks(data), "video/mp4")
    assert stored.md5_matches and await read_all(store, KEY) == data
    asked = [c for c in bucket.calls if c.headers.get("Content-Range", "").startswith("bytes */")]
    assert asked  # it asked the session how much it held before sending again


@pytest.mark.parametrize("data", [b"", b"x" * 8])
async def test_an_upload_held_whole_but_not_finished_waits_then_gives_up(
    store, bucket, monkeypatch, data
):
    """Everything arrived and Cloud Storage still says "not yet": asked again a few
    times, never forever."""
    monkeypatch.setattr(objects, "CHUNK_SIZE", 4)
    bucket.unfinished = 1
    assert (await store.put(KEY, as_chunks(data), "text/plain")).size == len(data)
    bucket.objects.clear()
    bucket.unfinished = 50
    with pytest.raises(StorageError):
        await store.put(KEY, as_chunks(data), "text/plain")
    assert bucket.unfinished > 40 and not bucket.objects


async def test_a_piece_that_keeps_failing_cancels_the_copy(store, bucket):
    bucket.fail["piece"] = [503] * (objects.RETRIES + 1)
    with pytest.raises(StorageError) as raised:
        await store.put(KEY, as_chunks(b"x"), "text/plain")
    assert raised.value.problem is StorageProblem.UNAVAILABLE
    assert not bucket.sessions


async def test_a_piece_refused_for_good_is_not_tried_again(store, bucket):
    bucket.fail["piece"] = [403, 503]
    with pytest.raises(StorageError) as raised:
        await store.put(KEY, as_chunks(b"x"), "text/plain")
    assert raised.value.problem is StorageProblem.NO_ACCESS
    assert bucket.fail["piece"] == [503]  # sent once, never again


# -- failures ----------------------------------------------------------------------


async def test_a_missing_object_has_no_size(store):
    assert await store.stat(KEY) is None
    assert await store.size_of(KEY) is None


async def test_reading_a_missing_object_is_not_found(store):
    with pytest.raises(StorageError) as raised:
        await read_all(store, KEY)
    assert raised.value.problem is StorageProblem.NOT_FOUND


async def test_another_bucket_is_out_of_reach(bucket):
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(bucket)) as client:
        elsewhere = ObjectStore(client, token, "outro-bucket", sleep=no_wait)
        with pytest.raises(StorageError) as raised:
            await elsewhere.put(KEY, as_chunks(b"x"), "text/plain")
    assert raised.value.problem is StorageProblem.NOT_FOUND


async def test_a_throttled_call_is_tried_again(store, bucket):
    bucket.fail["read"] = [429, 503]
    await store.put(KEY, as_chunks(b"planta"), "application/pdf")
    assert await store.size_of(KEY) == 6


async def test_access_refused_is_not_tried_again(store, bucket):
    bucket.fail["read"] = [403, 403]
    with pytest.raises(StorageError) as raised:
        await store.stat(KEY)
    assert raised.value.problem is StorageProblem.NO_ACCESS
    assert bucket.fail["read"] == [403]  # asked once
    assert str(raised.value) == "no_access"  # Google's words stay in the detail
