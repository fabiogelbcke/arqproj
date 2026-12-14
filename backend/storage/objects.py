"""Unio's own file store: one private Cloudflare R2 bucket per environment (A50).

Each version of a file is one object, keyed by the tenant and the version's id
only (`t/<tenant id>/v/<version id>`): never by a name or a path a browser sent,
so nothing a visitor types can reach another tenant's objects, and renaming or
moving a file touches no bytes. The bucket is never public. Browsers send and
fetch bytes straight to and from R2 through short-lived signed links, made only
after the app's usual checks; nothing here checks access.

R2 speaks S3's protocol, so this uses boto3 (blocking calls run in a thread).
Failures are a `StorageError`; R2's own words stay in `detail`, for the log.
"""

from __future__ import annotations

import base64
import hashlib
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import anyio
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.storage.base import StorageError, StorageProblem

# Thumbnails' long side in pixels; what the page asks for (plan section 15).
THUMBNAIL_SIZES = (480, 960, 2000)
# An upload link: long enough to start sending a part, short enough not to matter
# if it leaks (the request was checked when it was made).
UPLOAD_SECONDS = 10 * 60
# Download links are signed for fixed windows, so a page asking again within one
# gets the same link and the browser reuses what it already has; each stays
# valid a whole window after its own ends.
DOWNLOAD_WINDOW_SECONDS = 5 * 60
# S3's rules for uploads in parts: every part but the last at least 5 MiB, at most
# 10,000 parts. 16 MiB parts reach 156 GiB, far past the 500 MB a file.
PART_SIZE = 16 * 1024 * 1024
MAX_PARTS = 10_000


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


CLIENT_CONFIG = Config(
    signature_version="s3v4",
    s3={"addressing_style": "path"},
    # Only the checksums a call requires: R2 doesn't take every checksum newer
    # clients add by default.
    request_checksum_calculation="when_required",
    response_checksum_validation="when_required",
    retries={"max_attempts": 4, "mode": "standard"},
)


@dataclass(frozen=True)
class SignedUpload:
    """Where the browser sends the bytes, and the headers it must send with them
    (they are part of the signature)."""

    url: str
    headers: dict[str, str]


@dataclass(frozen=True)
class Stored:
    """What was written: its size and fingerprint, computed from the bytes as they
    went through. Every piece is sent with its MD5, which R2 checks on arrival
    and refuses on a mismatch. A single upload's ETag is also compared with the
    bytes (the plan's check); an object sent in parts has an ETag whose rule R2
    doesn't promise, so that check is None there."""

    size: int
    sha256: str
    md5: str  # of the whole object, to compare with Drive's
    etag_matches: bool | None


class SizeMismatch(Exception):
    """An upload in parts doesn't add up to the size the app agreed to."""


@dataclass(frozen=True)
class R2Settings:
    account_id: str
    access_key_id: str
    secret_access_key: str
    bucket: str

    @classmethod
    def from_settings(cls, settings) -> R2Settings | None:
        """The environment's bucket, or None where none is configured (locally,
        and until the bucket exists)."""
        values = (
            settings.r2_account_id,
            settings.r2_access_key_id,
            settings.r2_secret_access_key,
            settings.r2_bucket,
        )
        if not all(values):
            return None
        return cls(*values)


class ObjectStore:
    """The bucket of one environment."""

    def __init__(self, client, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._download_links: dict[tuple[str, str, int], str] = {}

    @classmethod
    def for_r2(cls, settings: R2Settings) -> ObjectStore:
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{settings.account_id}.r2.cloudflarestorage.com",
            aws_access_key_id=settings.access_key_id,
            aws_secret_access_key=settings.secret_access_key,
            region_name="auto",
            config=CLIENT_CONFIG,
        )
        return cls(client, settings.bucket)

    # -- links for the browser -----------------------------------------------------

    def upload_link(self, key: str, size: int, content_type: str) -> SignedUpload:
        """One PUT of the whole file. Its size and type are signed, so R2 refuses
        other bytes than the app agreed to."""
        url = self._sign(
            "put_object",
            {"Key": key, "ContentLength": size, "ContentType": content_type},
            UPLOAD_SECONDS,
        )
        return SignedUpload(url, {"Content-Type": content_type})

    async def start_parts(self, key: str, content_type: str) -> str:
        """Begins an upload in parts (a large file): returns its id. Each part is
        then sent through its own link, so an interrupted upload resumes from
        the parts already sent."""
        answer = await self._call("create_multipart_upload", Key=key, ContentType=content_type)
        return answer["UploadId"]

    def part_link(self, key: str, upload_id: str, number: int) -> str:
        if not 1 <= number <= MAX_PARTS:
            raise ValueError("a part's number is from 1 to 10000")
        return self._sign(
            "upload_part",
            {"Key": key, "UploadId": upload_id, "PartNumber": number},
            UPLOAD_SECONDS,
        )

    async def finish_parts(
        self, key: str, upload_id: str, etags: dict[int, str], size: int
    ) -> None:
        """Joins the parts, given each part's number and the ETag R2 answered it
        with, into the object, only if exactly those parts, as R2 holds them, add
        up to the size agreed when the upload began (each part's link can't bind
        its own size). Otherwise the upload is abandoned and `SizeMismatch`
        raised, so no object larger or smaller than agreed ever exists (deletes
        are blocked, A50)."""
        held = await self._parts(key, upload_id)
        joined = {number: held.get(number) for number in etags}
        fits = all(
            part is not None and part[1] == _etag(etags[number]) for number, part in joined.items()
        )
        sent = sum(part[0] for part in joined.values()) if fits else None
        if sent != size:
            await self.abandon_parts(key, upload_id)
            raise SizeMismatch(f"{key}: parts joining to {sent} bytes, {size} agreed")
        await self._complete(key, upload_id, etags)

    async def _parts(self, key: str, upload_id: str) -> dict[int, tuple[int, str]]:
        """R2's record of the parts received: number → (size, ETag)."""
        parts, marker = {}, 0
        while True:
            answer = await self._call(
                "list_parts", Key=key, UploadId=upload_id, PartNumberMarker=marker
            )
            for part in answer.get("Parts", []):
                parts[part["PartNumber"]] = (part["Size"], _etag(part["ETag"]))
            if not answer.get("IsTruncated"):
                return parts
            marker = answer["NextPartNumberMarker"]

    async def _complete(self, key: str, upload_id: str, etags: dict[int, str]) -> None:
        parts = [{"PartNumber": number, "ETag": etags[number]} for number in sorted(etags)]
        await self._call(
            "complete_multipart_upload",
            Key=key,
            UploadId=upload_id,
            MultipartUpload={"Parts": parts},
        )

    async def abandon_parts(self, key: str, upload_id: str) -> None:
        await self._call("abort_multipart_upload", Key=key, UploadId=upload_id)

    def download_link(self, key: str, disposition: str, now: float | None = None) -> str:
        """A GET link to the object, with the name and the way the browser should
        open it (`Content-Disposition`, made by the caller). The same within a
        window, so the browser's cache works."""
        window = int((now if now is not None else time.time()) // DOWNLOAD_WINDOW_SECONDS)
        cache_key = (key, disposition, window)
        link = self._download_links.get(cache_key)
        if link is None:
            if len(self._download_links) > 10_000:
                self._download_links = {
                    k: v for k, v in self._download_links.items() if k[2] >= window
                }
            link = self._sign(
                "get_object",
                {"Key": key, "ResponseContentDisposition": disposition},
                2 * DOWNLOAD_WINDOW_SECONDS,
            )
            self._download_links[cache_key] = link
        return link

    def _sign(self, operation: str, params: dict, seconds: int) -> str:
        return self._client.generate_presigned_url(
            operation, Params={"Bucket": self._bucket, **params}, ExpiresIn=seconds
        )

    # -- the server's own reads and writes -----------------------------------------

    async def size_of(self, key: str) -> int | None:
        """The object's size, or None if there is none (an upload never finished)."""
        found = await self.head(key)
        return None if found is None else found[0]

    async def head(self, key: str) -> tuple[int, str] | None:
        """The object's size and ETag (an MD5 of its bytes when sent in one piece),
        or None if there is none."""
        try:
            answer = await self._call("head_object", Key=key)
        except StorageError as error:
            if error.problem is StorageProblem.NOT_FOUND:
                return None
            raise
        return answer["ContentLength"], _etag(answer["ETag"])

    async def put(self, key: str, chunks: AsyncIterator[bytes], content_type: str) -> Stored:
        """Writes the object from chunks as they come, holding at most two parts
        (32 MiB) in memory: what the migration copies from Drive, and thumbnails."""
        sha256, md5 = hashlib.sha256(), hashlib.md5()  # md5: Drive's and S3's checksum
        part_md5s: list[bytes] = []
        etags: dict[int, str] = {}
        upload_id: str | None = None
        buffer = bytearray()
        size = 0

        async def send_part(data: bytes) -> None:
            nonlocal upload_id
            if upload_id is None:
                upload_id = await self.start_parts(key, content_type)
            number = len(part_md5s) + 1
            digest = hashlib.md5(data).digest()
            part_md5s.append(digest)
            answer = await self._call(
                "upload_part",
                Key=key,
                UploadId=upload_id,
                PartNumber=number,
                Body=data,
                ContentMD5=base64.b64encode(digest).decode(),
            )
            etags[number] = answer["ETag"]

        try:
            async for chunk in chunks:
                sha256.update(chunk)
                md5.update(chunk)
                size += len(chunk)
                buffer.extend(chunk)
                while len(buffer) >= PART_SIZE * 2:  # keep the last part big enough
                    await send_part(bytes(buffer[:PART_SIZE]))
                    del buffer[:PART_SIZE]
            if upload_id is None and len(buffer) <= PART_SIZE:
                answer = await self._call(
                    "put_object",
                    Key=key,
                    Body=bytes(buffer),
                    ContentType=content_type,
                    ContentMD5=base64.b64encode(md5.digest()).decode(),
                )
                etag_matches = answer["ETag"].strip('"') == md5.hexdigest()
            else:
                await send_part(bytes(buffer))
                await self._complete(key, upload_id, etags)
                etag_matches = None  # each part's MD5 was checked by R2 on arrival
        except BaseException:
            if upload_id is not None:
                with anyio.CancelScope(shield=True):
                    try:
                        await self.abandon_parts(key, upload_id)
                    except StorageError:
                        pass  # R2 drops unfinished uploads itself after a week
            raise
        return Stored(
            size=size,
            sha256=sha256.hexdigest(),
            md5=md5.hexdigest(),
            etag_matches=etag_matches,
        )

    async def chunks(self, key: str, chunk_size: int = 1024 * 1024) -> AsyncIterator[bytes]:
        """The object's bytes, a chunk at a time (thumbnails, the fingerprint)."""
        answer = await self._call("get_object", Key=key)
        body = answer["Body"]
        try:
            while chunk := await anyio.to_thread.run_sync(body.read, chunk_size):
                yield chunk
        finally:
            body.close()

    async def _call(self, operation: str, **params):
        method = getattr(self._client, operation)
        try:
            return await anyio.to_thread.run_sync(lambda: method(Bucket=self._bucket, **params))
        except ClientError as error:
            raise StorageError(_problem(error), f"{operation}: {error}") from error
        except BotoCoreError as error:
            raise StorageError(StorageProblem.UNAVAILABLE, f"{operation}: {error}") from error


def _etag(value: str) -> str:
    return value.strip('"')


def _problem(error: ClientError) -> StorageProblem:
    code = str(error.response.get("Error", {}).get("Code", ""))
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    if code in {"NoSuchKey", "NoSuchUpload", "NotFound", "404"} or status == 404:
        return StorageProblem.NOT_FOUND
    if code in {"AccessDenied", "403"} or status == 403:
        return StorageProblem.NO_ACCESS
    if code in {"SlowDown", "TooManyRequests"} or status in {429, 503}:
        return StorageProblem.RATE_LIMITED
    return StorageProblem.UNAVAILABLE
