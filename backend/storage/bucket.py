"""The environment's file bucket (A50) for the running app: Cloud Storage where
`FILES_BUCKET` is set, a folder on this machine standing in for it locally.

Opened the first time a tenant on the bucket needs it, never at startup, so a
problem reaching it can't touch the tenants still on Drive.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Protocol

import anyio

from backend.security import keys
from backend.storage.base import StorageError, StorageProblem
from backend.storage.objects import DOWNLOAD_WINDOW_SECONDS, ObjectStore

LOCAL_PURPOSE = "local-object"
LOCAL_FOLDER = "_bucket"


class Links(Protocol):
    async def download_link(self, key: str, disposition: str) -> str: ...


class LocalObjects:
    """The bucket's stand-in for `make dev` and tests: an object is a file under
    its key, with its type beside it, and a link is an address of this app."""

    def __init__(self, root: Path, secret: str) -> None:
        self.root = root.resolve()
        self._secret = secret

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError(StorageProblem.NOT_FOUND)
        return path

    def write(self, key: str, data: bytes, content_type: str) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:  # written once, as in the bucket
            out.write(data)
        path.with_name(path.name + ".type").write_text(content_type)

    def content_type(self, key: str) -> str:
        path = self.path(key)
        return path.with_name(path.name + ".type").read_text()

    async def download_link(self, key: str, disposition: str) -> str:
        expires = int(time.time()) + 2 * DOWNLOAD_WINDOW_SECONDS
        token = keys.encrypt(
            self._secret, LOCAL_PURPOSE, json.dumps({"k": key, "d": disposition, "exp": expires})
        )
        return f"/api/local-objects/{token}"

    def opened(self, token: str) -> tuple[str, str] | None:
        """The key and disposition a link names, while it is valid."""
        try:
            found = json.loads(keys.decrypt(self._secret, LOCAL_PURPOSE, token))
        except (keys.BadToken, ValueError):
            return None
        return None if found["exp"] < time.time() else (found["k"], found["d"])


def local_objects(settings) -> LocalObjects:
    return LocalObjects(Path(settings.local_storage_root) / LOCAL_FOLDER, settings.app_secret)


_opening = anyio.Lock()


async def files_bucket(app) -> Links:
    settings = app.state.settings
    if settings.files_bucket is None:
        if settings.deployed:
            raise StorageError(StorageProblem.UNAVAILABLE, "FILES_BUCKET is not set")
        return local_objects(settings)
    async with _opening:
        store = getattr(app.state, "files_bucket", None)
        if store is None:
            from google.auth.exceptions import GoogleAuthError

            try:
                store = await ObjectStore.for_bucket(app.state.http, settings.files_bucket)
            except GoogleAuthError as error:
                raise StorageError(StorageProblem.UNAVAILABLE, str(error)) from error
            app.state.files_bucket = store
        return store
