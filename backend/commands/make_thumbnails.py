"""Makes the small images of an office's files in Unio's bucket (A50).

`uv run python -m backend.commands.make_thumbnails <tenant>`, after its files are
copied and before its switch, so no visitor waits for them. The pages make any
that are missing, so this is safe to stop, and to run again: it makes only those.
In the database it only notes an uploaded file's SHA-256, if it has none.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

import httpx2
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.db.isolation import scope_to_tenant
from backend.files.models import File, FileVersion
from backend.files.thumbnails import DRAWN, Source, Thumbnails
from backend.settings import Settings
from backend.storage.base import StorageError
from backend.storage.bucket import open_bucket
from backend.tenancy.models import Tenant


async def sources(sessionmaker, slug: str) -> list[Source] | None:
    """Every ready version a page could show a picture of; None for no such office."""
    async with sessionmaker() as db:
        tenant_id = await db.scalar(select(Tenant.id).where(Tenant.slug == slug))
    if tenant_id is None:
        return None
    async with sessionmaker() as db:
        scope_to_tenant(db.sync_session, tenant_id)
        rows = await db.scalars(
            select(FileVersion)
            .join(File, File.id == FileVersion.file_id)
            .where(
                FileVersion.tenant_id == tenant_id,  # the owner login sees every office
                FileVersion.ready_at.is_not(None),
                FileVersion.content_type.in_(DRAWN),
            )
            .order_by(File.archived_at.is_not(None), FileVersion.created_at.desc())
        )
        return [Source(v.tenant_id, v.id, v.object_key, v.size, v.content_type) for v in rows]


async def make(sessionmaker, bucket, slug: str) -> bool:
    found = await sources(sessionmaker, slug)
    if found is None:
        print(f"no tenant {slug!r}")
        return False
    thumbnails, there, without, failed = Thumbnails(), 0, 0, 0
    for source in found:
        try:
            done, sha256 = await thumbnails.ensure(bucket, source)
        except StorageError as error:
            failed += 1
            print(f"  {source.version_id}: {error.problem} {error.detail}")
            continue
        if sha256 is not None:  # as the page notes it (an upload's; a copied file has its own)
            async with sessionmaker() as db:
                scope_to_tenant(db.sync_session, source.tenant_id)
                await db.execute(
                    update(FileVersion)
                    .where(FileVersion.id == source.version_id, FileVersion.sha256.is_(None))
                    .values(sha256=sha256)
                )
                await db.commit()
        there, without = there + done, without + (not done)
    print(f"{slug}: {there} with thumbnails, {without} keep the icon, {failed} failed")
    return not failed


async def run(slug: str) -> bool:
    settings = Settings()
    engine = create_async_engine(settings.migration_database_url)
    try:
        async with httpx2.AsyncClient(timeout=60) as http:
            return await make(async_sessionmaker(engine), await open_bucket(settings, http), slug)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tenant")
    sys.exit(0 if asyncio.run(run(parser.parse_args().tenant)) else 1)


if __name__ == "__main__":
    main()
