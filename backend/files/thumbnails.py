"""Small images of the files in the bucket (A50, plan section 15, "Thumbnails").

Made the first time a page asks for one, then kept beside the original for good:
an upload's appears as soon as someone looks, and no job has to find what is
missing. `make thumbnails` makes a migrated office's all at once, before its switch.

The server is small (512 MB), so one file is drawn at a time, in a process of its
own (render.py), and only files up to `MAX_SOURCE`; a larger one keeps its icon.
"""

from __future__ import annotations

import hashlib
import logging
import sys
import tempfile
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import anyio

from backend.storage.objects import THUMBNAIL_SIZES, AlreadyWritten, thumbnail_key

log = logging.getLogger(__name__)

DRAWN = ("image/jpeg", "image/png", "image/gif", "image/webp", "application/pdf")
MAX_SOURCE = 64 * 1024 * 1024  # held in the server's memory while drawn
DRAW_SECONDS = 25
WAIT_SECONDS = 40  # for the files ahead; the page then shows the icon until asked again
FAILED_FOR = 3600  # seconds before one that couldn't be drawn is tried again
REMEMBERED = 10_000

_RENDER = Path(__file__).with_name("render.py")
# Written last, so it is there only when the others are.
_LAST = min(THUMBNAIL_SIZES)


@dataclass(frozen=True)
class Source:
    """What is needed of a version once the database connection is let go."""

    tenant_id: uuid.UUID
    version_id: uuid.UUID
    object_key: str
    size: int
    content_type: str


class Thumbnails:
    """One per app: which are known to be there, and whose turn it is."""

    def __init__(self) -> None:
        self._there: OrderedDict[uuid.UUID, None] = OrderedDict()
        self._failed: OrderedDict[uuid.UUID, float] = OrderedDict()
        self._turn = anyio.Semaphore(1)

    async def ensure(self, bucket, source: Source) -> tuple[bool, str | None]:
        """Whether the version has its small images, making them if not; and the
        file's SHA-256 when they were made now. Raises StorageError."""
        if source.content_type not in DRAWN or not 0 < source.size <= MAX_SOURCE:
            return False, None
        if await self._known(bucket, source):
            return True, None
        if self._failed.get(source.version_id, 0) > time.monotonic():
            return False, None
        with anyio.move_on_after(WAIT_SECONDS) as waiting:
            await self._turn.acquire()
        if waiting.cancelled_caught:
            return False, None
        try:
            if await self._known(bucket, source):  # made while this one waited
                return True, None
            if self._failed.get(source.version_id, 0) > time.monotonic():
                return False, None
            sha256 = await _make(bucket, source)
        finally:
            self._turn.release()
        if sha256 is None:
            _remember(self._failed, source.version_id, time.monotonic() + FAILED_FOR)
            return False, None
        _remember(self._there, source.version_id, None)
        return True, sha256

    async def _known(self, bucket, source: Source) -> bool:
        if source.version_id in self._there:
            return True
        key = thumbnail_key(source.tenant_id, source.version_id, _LAST)
        if await bucket.size_of(key) is None:
            return False
        _remember(self._there, source.version_id, None)
        return True


def _remember(memory: OrderedDict, version_id: uuid.UUID, value) -> None:
    memory[version_id] = value
    memory.move_to_end(version_id)
    if len(memory) > REMEMBERED:
        memory.popitem(last=False)


async def _make(bucket, source: Source) -> str | None:
    """The file's SHA-256, or None if it can't be drawn."""
    with tempfile.TemporaryDirectory(prefix="thumb-") as made:
        folder = Path(made)
        original, digest = folder / "original", hashlib.sha256()
        async with await anyio.open_file(original, "wb") as out:
            async for chunk in bucket.chunks(source.object_key):
                digest.update(chunk)
                await out.write(chunk)
        if not await _draw(original, folder, source):
            return None
        for size in sorted(THUMBNAIL_SIZES, reverse=True):
            data = await anyio.Path(folder / f"{size}.webp").read_bytes()
            key = thumbnail_key(source.tenant_id, source.version_id, size)
            try:
                await bucket.put(key, _once(data), "image/webp")
            except AlreadyWritten:
                pass  # another server, or a run cut short: a key is written once
    return digest.hexdigest()


async def _draw(original: Path, folder: Path, source: Source) -> bool:
    command = [sys.executable, "-I", str(_RENDER), str(original), str(folder)]
    why = f"over {DRAW_SECONDS} s"
    with anyio.move_on_after(DRAW_SECONDS):  # leaving it stops the process
        done = await anyio.run_process(
            [*command, *map(str, THUMBNAIL_SIZES)],
            check=False,
            env={},  # none of the app's settings
        )
        if done.returncode == 0:
            return True
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        why = lines[-1][:300] if lines else f"exit {done.returncode}"
    log.warning("thumbnails: version %s can't be drawn: %s", source.version_id, why)
    return False


async def _once(data: bytes) -> AsyncIterator[bytes]:
    yield data
