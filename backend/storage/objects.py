"""Unio's own file store: one private Google Cloud Storage bucket per environment (A50).

Each version of a file is one object, keyed by the tenant and the version's id
only (`t/<tenant id>/v/<version id>`): never by a name or a path a browser sent,
so nothing a visitor types can reach another tenant's objects, and renaming or
moving a file touches no bytes. The bucket is never public. Browsers send bytes
to it through upload sessions the app starts, and fetch them through short-lived
signed links, both made only after the app's usual checks; nothing here checks
access.

No keys: the app calls Cloud Storage's JSON API as its own Google identity (on
Cloud Run, the service's account; on a laptop, application default
credentials), and signs links through Google's signing API as that identity.
The identity may create and read objects but not delete or overwrite them, so
every key is written once (plan section 15). Only this module names the
provider: keys, tables and `file_store` don't.

Failures are a `StorageError`; Google's own words stay in `detail`, for the log.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import anyio
import httpx2

from backend.storage.base import StorageError, StorageProblem

log = logging.getLogger(__name__)

API = "https://storage.googleapis.com"
SIGN_API = "https://iamcredentials.googleapis.com/v1"
# Cloud Storage and the signing API; on Cloud Run the service's token has it.
SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
# Thumbnails' long side in pixels; what the page asks for (plan section 15).
THUMBNAIL_SIZES = (480, 960, 2000)
# At most 500 MB a file (plan section 15).
MAX_FILE_SIZE = 500 * 1000 * 1000
# Download links are signed for fixed windows, so a page asking again within one
# gets the same link and the browser reuses what it already has; each stays
# valid a whole window after its own ends.
DOWNLOAD_WINDOW_SECONDS = 5 * 60
# The server's own copies go up in pieces of this size; Cloud Storage wants a
# multiple of 256 KiB for every piece but the last.
CHUNK_SIZE = 8 * 1024 * 1024
RETRIES = 3

TokenSource = Callable[[], Awaitable[str]]
Signer = Callable[[bytes], Awaitable[bytes]]


def version_key(tenant_id: uuid.UUID, version_id: uuid.UUID) -> str:
    """Where a version's bytes live. Only ids the server holds make a key: a
    string from a request is refused here, before it can name an object."""
    _require_ids(tenant_id, version_id)
    return f"t/{tenant_id}/v/{version_id}"


def thumbnail_key(tenant_id: uuid.UUID, version_id: uuid.UUID, size: int) -> str:
    _require_ids(tenant_id, version_id)
    if size not in THUMBNAIL_SIZES:
        raise ValueError(f"no thumbnail of {size} px")
    return f"t/{tenant_id}/thumb/{version_id}/{size}.webp"


def _require_ids(*ids: object) -> None:
    for value in ids:
        if not isinstance(value, uuid.UUID):
            raise TypeError("an object key is made from ids the server holds, never from text")


@dataclass(frozen=True)
class StoredObject:
    """An object as Cloud Storage describes it. Every object here is written in
    one upload, never composed from parts, so Cloud Storage records its MD5."""

    size: int
    md5: str | None  # hex, as Drive gives it


@dataclass(frozen=True)
class Stored:
    """What the server's own copy wrote: its size and fingerprints, computed
    from the bytes as they went through, and whether the MD5 Cloud Storage
    computed for the object it made matches them."""

    size: int
    sha256: str
    md5: str  # hex, to compare with Drive's
    md5_matches: bool


class AlreadyWritten(Exception):
    """An object already sits at the key. Keys are written once: the caller
    writes under a new version id instead."""


class Identity:
    """The server's own Google identity: access tokens, refreshed when due, and
    the account's email, which signing needs."""

    def __init__(self) -> None:
        self._credentials = None
        self._lock = anyio.Lock()

    async def token(self) -> str:
        async with self._lock:
            if self._credentials is None or not self._credentials.valid:
                await anyio.to_thread.run_sync(self._refresh)
            return self._credentials.token

    async def email(self) -> str | None:
        """The service account's email, or None for a person's own credentials
        (a laptop's), which can't sign."""
        await self.token()
        email = getattr(self._credentials, "service_account_email", None)
        return email if email and email != "default" else None

    def _refresh(self) -> None:
        import google.auth
        from google.auth.transport.requests import Request

        if self._credentials is None:
            self._credentials, _ = google.auth.default(scopes=SCOPES)
        self._credentials.refresh(Request())


@dataclass(frozen=True)
class SigningIdentity:
    """Who signs links: the account's email goes in the link, and `sign` returns
    an RSA-SHA256 signature made with that account's key."""

    email: str
    sign: Signer


def google_signer(client: httpx2.AsyncClient, token: TokenSource, email: str) -> Signer:
    """Signs through Google's signing API (`signBlob`) as the account itself: the
    app holds no private key. The account needs Token Creator on itself."""

    async def sign(payload: bytes) -> bytes:
        try:
            response = await client.post(
                f"{SIGN_API}/projects/-/serviceAccounts/{email}:signBlob",
                json={"payload": base64.b64encode(payload).decode()},
                headers={"Authorization": f"Bearer {await token()}"},
            )
        except httpx2.TransportError as error:
            raise StorageError(StorageProblem.UNAVAILABLE, f"signBlob: {error!r}") from error
        if response.status_code >= 400:
            problem, _retry = _classify(response.status_code)
            raise StorageError(problem, f"signBlob {response.status_code}: {response.text[:300]}")
        return base64.b64decode(response.json()["signedBlob"])

    return sign


class ObjectStore:
    def __init__(
        self,
        client: httpx2.AsyncClient,
        token: TokenSource,
        bucket: str,
        *,
        signer: SigningIdentity | None = None,
        api: str = API,
        sleep: Callable[[float], Awaitable[None]] = anyio.sleep,
    ) -> None:
        self._client = client
        self._token = token
        self._bucket = bucket
        self._signer = signer
        self._api = api
        self._sleep = sleep
        self._links: dict[tuple[str, str, int], str] = {}

    @classmethod
    async def for_bucket(cls, client: httpx2.AsyncClient, bucket: str) -> ObjectStore:
        """The environment's bucket, as the server's own identity. Links are
        signed only where that identity is a service account (Cloud Run)."""
        identity = Identity()
        email = await identity.email()
        signer = (
            SigningIdentity(email, google_signer(client, identity.token, email)) if email else None
        )
        return cls(client, identity.token, bucket, signer=signer)

    # -- the browser's uploads ----------------------------------------------------

    async def start_upload(self, key: str, size: int, content_type: str, origin: str) -> str:
        """A resumable upload session for one object of `size` bytes, for the
        browser to send to. Its address is the credential: it writes only this
        object, for a week. Started with the page's origin, which Cloud Storage
        requires before a browser may send to it. The app checks the object's
        size and MD5 once the browser says it's done."""
        if not 0 <= size <= MAX_FILE_SIZE:
            raise ValueError(f"a file of {size} bytes")
        return await self._start_session(key, content_type, size=size, origin=origin)

    async def _start_session(
        self, key: str, content_type: str, *, size: int | None = None, origin: str | None = None
    ) -> str:
        headers = {"X-Upload-Content-Type": content_type}
        if size is not None:
            headers["X-Upload-Content-Length"] = str(size)
        if origin is not None:
            headers["Origin"] = origin
        response = await self._send(
            "POST",
            f"{self._api}/upload/storage/v1/b/{self._bucket}/o",
            # Never over an object already there: keys are written once.
            params={"uploadType": "resumable", "name": key, "ifGenerationMatch": "0"},
            headers=headers,
            json={"name": key, "contentType": content_type},
        )
        return response.headers["Location"]

    # -- links to read -----------------------------------------------------------

    async def download_link(self, key: str, disposition: str, now: float | None = None) -> str:
        """A signed GET link to one object, naming the download (`disposition`:
        keys carry no name). The same within a window, so the browser reuses
        what it already fetched and Google isn't asked to sign again."""
        if self._signer is None:
            raise StorageError(StorageProblem.NO_ACCESS, "no service account to sign links with")
        now = time.time() if now is None else now
        window = int(now // DOWNLOAD_WINDOW_SECONDS)
        link = self._links.get((key, disposition, window))
        if link is None:
            link = await self._sign(key, disposition, window * DOWNLOAD_WINDOW_SECONDS)
            # Only this window's links are worth keeping.
            self._links = {k: v for k, v in self._links.items() if k[2] == window}
            self._links[(key, disposition, window)] = link
        return link

    async def _sign(self, key: str, disposition: str, start: int) -> str:
        """Cloud Storage's V4 signed URL, signed as the service account."""
        moment = datetime.fromtimestamp(start, UTC)
        stamp, day = moment.strftime("%Y%m%dT%H%M%SZ"), moment.strftime("%Y%m%d")
        scope = f"{day}/auto/storage/goog4_request"
        path = f"/{self._bucket}/{quote(key, safe='/')}"
        query = {
            "X-Goog-Algorithm": "GOOG4-RSA-SHA256",
            "X-Goog-Credential": f"{self._signer.email}/{scope}",
            "X-Goog-Date": stamp,
            "X-Goog-Expires": str(2 * DOWNLOAD_WINDOW_SECONDS),
            "X-Goog-SignedHeaders": "host",
            "response-content-disposition": disposition,
        }
        canonical_query = "&".join(
            f"{_encode(name)}={_encode(value)}" for name, value in sorted(query.items())
        )
        host = urlsplit(self._api).netloc
        request = "\n".join(
            ["GET", path, canonical_query, f"host:{host}", "", "host", "UNSIGNED-PAYLOAD"]
        )
        digest = hashlib.sha256(request.encode()).hexdigest()
        to_sign = "\n".join(["GOOG4-RSA-SHA256", stamp, scope, digest])
        signature = (await self._signer.sign(to_sign.encode())).hex()
        return f"{self._api}{path}?{canonical_query}&X-Goog-Signature={signature}"

    # -- the server's own reads and writes ---------------------------------------

    async def stat(self, key: str) -> StoredObject | None:
        """The object's size and MD5, or None where nothing was written."""
        try:
            response = await self._send(
                "GET", self._object_url(key), params={"fields": "size,md5Hash"}
            )
        except StorageError as error:
            if error.problem is StorageProblem.NOT_FOUND:
                return None
            raise
        body = response.json()
        md5 = body.get("md5Hash")
        return StoredObject(int(body["size"]), base64.b64decode(md5).hex() if md5 else None)

    async def size_of(self, key: str) -> int | None:
        found = await self.stat(key)
        return None if found is None else found.size

    async def put(self, key: str, chunks: AsyncIterator[bytes], content_type: str) -> Stored:
        """Copy a stream into one new object, in one resumable upload, without
        holding the whole file. Raises `AlreadyWritten` if the key is taken. An
        upload that fails midway is cancelled, so nothing is left at the key."""
        session = await self._start_session(key, content_type)
        sha256, md5 = hashlib.sha256(), hashlib.md5()
        sent, pending = 0, b""
        try:
            async for chunk in chunks:
                sha256.update(chunk)
                md5.update(chunk)
                pending += chunk
                while len(pending) >= CHUNK_SIZE:
                    piece, pending = pending[:CHUNK_SIZE], pending[CHUNK_SIZE:]
                    await self._send_piece(session, piece, sent, total=None)
                    sent += len(piece)
            size = sent + len(pending)
            body = (await self._send_piece(session, pending, sent, total=size)).json()
        except BaseException:
            with anyio.CancelScope(shield=True):
                await self._cancel(session)
            raise
        made = base64.b64decode(body.get("md5Hash", "")).hex()
        return Stored(size, sha256.hexdigest(), md5.hexdigest(), made == md5.hexdigest())

    async def _send_piece(
        self, session: str, piece: bytes, start: int, total: int | None
    ) -> httpx2.Response:
        """Sends `piece` (the object's bytes from `start`) until Cloud Storage
        holds all of it: a 308 says, in `Range`, how much it kept, and the rest
        is sent again. A piece that fails (throttled, Google's side, the
        network) is retried with growing waits after asking the session how
        much it holds. The last piece (`total` known) finishes the upload."""
        end, held, ask = start + len(piece), start, False
        failures, problem, detail = 0, StorageProblem.UNAVAILABLE, ""
        size = "*" if total is None else str(total)
        while True:
            if ask:  # only ask how much arrived
                content, span = b"", f"bytes */{size}"
            else:
                content = piece[held - start :]
                span = f"bytes {held}-{end - 1}/{size}" if content else f"bytes */{size}"
            try:
                response = await self._client.put(
                    session, content=content, headers={"Content-Range": span}
                )
            except httpx2.TransportError as error:
                response, detail = None, f"upload: {error!r}"
            if response is not None:
                status = response.status_code
                if status in (200, 201) and total is not None:
                    return response
                if status == 308:
                    kept, ask = _held(response), False
                    if kept >= end and total is None:
                        return response
                    if kept < start:  # pieces it confirmed before are gone
                        raise StorageError(StorageProblem.UNAVAILABLE, f"upload lost bytes: {span}")
                    if kept != held or (kept < end and not content):
                        held = kept
                        continue  # send what it doesn't hold, at once
                    # Nothing new kept, or all of it held and still not finished:
                    # a failure, so it waits and gives up in the end.
                    detail = f"upload got no further with {span}"
                elif status == 412:
                    raise AlreadyWritten(span)
                else:
                    problem, retry = _classify(status)
                    detail = f"upload {status}: {response.text[:500]}"
                    if not retry:
                        raise StorageError(problem, detail)
            failures += 1
            if failures > RETRIES:
                raise StorageError(problem, detail)
            await self._sleep(0.5 * 2**failures + random.random() / 2)
            ask = True

    async def _cancel(self, session: str) -> None:
        try:
            await self._client.delete(session)  # Cloud Storage answers 499: cancelled
        except httpx2.TransportError as error:
            log.warning("cancelling an upload failed: %r", error)

    async def chunks(self, key: str) -> AsyncIterator[bytes]:
        response = await self._send(
            "GET", self._object_url(key), params={"alt": "media"}, stream=True
        )
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()

    # -- requests ----------------------------------------------------------------

    def _object_url(self, key: str) -> str:
        return f"{self._api}/storage/v1/b/{self._bucket}/o/{quote(key, safe='')}"

    async def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
        json: dict | None = None,
        stream: bool = False,
    ) -> httpx2.Response:
        """One call to Cloud Storage, retried with growing waits when it is
        throttled or fails on its side. Every call sent here is safe to repeat."""
        problem, detail = StorageProblem.UNAVAILABLE, ""
        for attempt in range(RETRIES + 1):
            if attempt:
                await self._sleep(0.5 * 2**attempt + random.random() / 2)
            try:
                token = await self._token()
            except Exception as error:  # no credentials, or Google's token service down
                problem, detail = StorageProblem.UNAVAILABLE, f"token: {error!r}"
                continue
            sent = {"Authorization": f"Bearer {token}", **(headers or {})}
            request = self._client.build_request(
                method, url, params=params, headers=sent, json=json
            )
            try:
                response = await self._client.send(request, stream=stream)
            except httpx2.TransportError as error:
                problem, detail = StorageProblem.UNAVAILABLE, f"{method} {url}: {error!r}"
                log.warning("Cloud Storage request failed: %s", detail)
                continue
            if response.status_code < 400:
                return response
            if stream:
                await response.aread()
            await response.aclose()
            if response.status_code == 412:
                raise AlreadyWritten(url)
            problem, retry = _classify(response.status_code)
            detail = f"{response.status_code} {method} {url}: {response.text[:500]}"
            if response.status_code != 404:
                log.warning("Cloud Storage answered %s", detail)
            if not retry:
                break
        raise StorageError(problem, detail)


def _classify(status: int) -> tuple[StorageProblem, bool]:
    """The problem, and whether trying again may help."""
    if status == 404:
        return StorageProblem.NOT_FOUND, False
    if status in (401, 403):
        return StorageProblem.NO_ACCESS, False
    if status == 429:
        return StorageProblem.RATE_LIMITED, True
    if status >= 500 or status == 408:
        return StorageProblem.UNAVAILABLE, True
    return StorageProblem.UNAVAILABLE, False


def _held(response: httpx2.Response) -> int:
    """How many bytes an upload session holds, from a 308's `Range: bytes=0-N`;
    none when it has no `Range`."""
    span = response.headers.get("Range", "")
    return int(span.rsplit("-", 1)[1]) + 1 if span.startswith("bytes=0-") else 0


def _encode(value: str) -> str:
    """Percent-encoding as V4 signing wants it: all but A-Z a-z 0-9 - . _ ~"""
    return quote(value, safe="-._~")
