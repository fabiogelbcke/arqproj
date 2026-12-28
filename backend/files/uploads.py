"""Files sent into the bucket (A50, plan section 15, "Uploads").

An upload is a `file_versions` row from the start, not ready, so nothing that
arrives is ever lost track of; pages show ready versions only. A new file's row
waits archived: it holds no name while its bytes travel, and takes one that is
free only when they are in. A version keeps the number it was given, which the
app can't change later: sending the same file again after a failure goes on with
the row the failed one left, so its number isn't skipped.

`finish` makes a version ready once the bucket holds all of it. The browser asks
for it; the maintenance pass does it for uploads that arrived and were never
reported (a tab closed at the wrong moment).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.documents import versions
from backend.files.listing import full_name
from backend.files.models import FILE_NAME_MAX, File, FilePurpose, FileSection, FileVersion
from backend.notifications.events import record
from backend.notifications.models import EventKind
from backend.projects.models import Project, ProjectStage
from backend.storage.base import StorageError
from backend.storage.bucket import Bucket
from backend.storage.objects import version_key

log = logging.getLogger(__name__)

# The browser reports an upload within moments of its end; its session, which
# may still be sending, lives a week.
UNREPORTED_AFTER = timedelta(minutes=5)
SESSION_LIFE = timedelta(days=8)


def split(name: str) -> tuple[str, str, int]:
    """A name as `files` keeps it: "Planta v3.PDF" is ("Planta", "pdf", 3)."""
    named = versions.parse(name)
    return named.base, named.extension[1:].lower(), named.version


def _key(name: str, extension: str) -> str:
    """What the names of one document share (A25): case and separators don't count."""
    return versions.Name(name, f".{extension}" if extension else "", None).key


async def files_in(db: AsyncSession, stage_id, section_id) -> list[File]:
    """The files holding a name in one place: a stage's own, or a section's."""
    return list(
        await db.scalars(
            select(File)
            .where(
                File.purpose == FilePurpose.PROJECT,
                File.stage_id == stage_id,
                File.section_id == section_id if section_id else File.section_id.is_(None),
                File.archived_at.is_(None),
            )
            .order_by(File.created_at, File.id)
        )
    )


def same_name(files: list[File], name: str) -> File | None:
    """The file an uploaded name would be a new version of, if any."""
    base, extension, _number = split(name)
    return next((f for f in files if _key(f.name, f.extension) == _key(base, extension)), None)


def _free_name(files: list[File], name: str, extension: str) -> str:
    taken = {_key(f.name, f.extension) for f in files}
    free, n = name, 2
    while _key(free, extension) in taken:
        ending = f" ({n})"
        free, n = name[: FILE_NAME_MAX - len(ending)].rstrip() + ending, n + 1
    return free


async def next_number(db: AsyncSession, file_id: uuid.UUID) -> int:
    return 1 + await db.scalar(
        select(func.coalesce(func.max(FileVersion.number), 0)).where(FileVersion.file_id == file_id)
    )


def _version(file: File, number: int, size: int, content_type: str, user_id) -> FileVersion:
    version_id = uuid.uuid4()
    return FileVersion(
        id=version_id,
        tenant_id=file.tenant_id,
        file_id=file.id,
        number=number,
        object_key=version_key(file.tenant_id, version_id),
        size=size,
        content_type=content_type,
        created_by=user_id,
    )


async def begin_file(
    db: AsyncSession, stage: ProjectStage, section_id, name: str, size: int, content_type, user_id
) -> FileVersion:
    base, extension, number = split(name)
    file = File(
        tenant_id=stage.tenant_id,
        purpose=FilePurpose.PROJECT,
        project_id=stage.project_id,
        stage_id=stage.id,
        section_id=section_id,
        name=base,
        extension=extension,
        archived_at=func.now(),  # until it is all in (`finish`)
        created_by=user_id,
    )
    db.add(file)
    await db.flush()
    version = _version(file, number, size, content_type, user_id)
    db.add(version)
    await db.flush()
    return version


async def settle_last(db: AsyncSession, bucket, file: File) -> None:
    """Before another version: one that arrived whole and was never reported is
    finished first. Its key is taken, so nothing more could be sent to it. Commits."""
    file_id, project_id = file.id, file.project_id
    last = await db.scalar(
        select(FileVersion)
        .where(FileVersion.file_id == file_id)
        .order_by(FileVersion.number.desc())
        .limit(1)
    )
    if last is not None and last.ready_at is None:
        await finish(db, bucket, project_id, last.id)


async def begin_version(
    db: AsyncSession, file: File, size: int, content_type: str, user_id
) -> FileVersion:
    # One at a time for this file, so two never take one number.
    await db.execute(select(File.id).where(File.id == file.id).with_for_update())
    last = await db.scalar(
        select(FileVersion)
        .where(FileVersion.file_id == file.id)
        .order_by(FileVersion.number.desc())
        .limit(1)
    )
    if (
        last is not None
        and last.ready_at is None
        and (last.size, last.content_type, last.created_by) == (size, content_type, user_id)
    ):
        return last  # the same file again, after an upload that broke
    version = _version(file, await next_number(db, file.id), size, content_type, user_id)
    db.add(version)
    await db.flush()
    return version


async def finish(db: AsyncSession, bucket, project_id: uuid.UUID, version_id: uuid.UUID) -> bool:
    """Whether the version is all in the bucket, making it ready, shown and news if
    it wasn't yet. Safe to ask again. Commits; raises StorageError when the bucket
    can't be asked."""
    found = (
        await db.execute(
            select(FileVersion.object_key, FileVersion.size, FileVersion.ready_at)
            .join(File, File.id == FileVersion.file_id)
            .where(FileVersion.id == version_id, File.project_id == project_id)
        )
    ).first()
    await db.commit()  # hold no connection while the bucket answers
    if found is None:
        return False
    if found.ready_at is not None:
        return True
    if await bucket.size_of(found.object_key) != found.size:
        return False
    file_id, stage_id = (
        await db.execute(
            select(File.id, File.stage_id)
            .join(FileVersion, FileVersion.file_id == File.id)
            .where(FileVersion.id == version_id)
        )
    ).one()
    # The stage's row: names in it are given out one at a time.
    stage = await db.scalar(
        select(ProjectStage).where(ProjectStage.id == stage_id).with_for_update()
    )
    made_ready = await db.scalar(
        update(FileVersion)
        .where(FileVersion.id == version_id, FileVersion.ready_at.is_(None))
        .values(ready_at=func.now())
        .returning(FileVersion.number)
    )
    if made_ready is None:  # the other of the two that ask got here first
        await db.commit()
        return True
    file = await db.scalar(
        select(File).where(File.id == file_id).execution_options(populate_existing=True)
    )
    earlier = await db.scalar(
        select(FileVersion.id)
        .where(
            FileVersion.file_id == file_id,
            FileVersion.id != version_id,
            FileVersion.ready_at.is_not(None),
        )
        .limit(1)
    )
    if earlier is None:  # a new file: shown from now on, under a name that is free
        file.name = _free_name(
            await files_in(db, file.stage_id, file.section_id), file.name, file.extension
        )
        file.archived_at = None
    await db.flush()
    project = await db.scalar(select(Project).where(Project.id == project_id))
    section_hidden = file.section_id is not None and await db.scalar(
        select(FileSection.hidden_at).where(FileSection.id == file.section_id)
    )
    if not (file.archived_at or file.hidden_at or section_hidden):
        record(
            db,
            project,
            EventKind.FILE_PUBLISHED,
            stage_position=stage.position,
            item_id=str(version_id),
            title=full_name(file, made_ready),
        )
        await db.execute(
            update(Project).where(Project.id == project_id).values(last_activity_at=func.now())
        )
    await db.commit()
    return True


def unreported() -> tuple:
    """Which versions were sent a while ago and not finished, as conditions."""
    now = datetime.now(UTC)
    return (
        FileVersion.ready_at.is_(None),
        FileVersion.created_at < now - UNREPORTED_AFTER,
        FileVersion.created_at > now - SESSION_LIFE,
    )


async def finish_unreported(
    db: AsyncSession, open_bucket: Callable[[], Awaitable[Bucket]], project_id: uuid.UUID
) -> int:
    """The maintenance pass: uploads that arrived though no browser said so. The
    bucket is opened only when some wait. Nothing that fails here stops the pass:
    the project's emails and reminders still go."""
    waiting = list(
        await db.scalars(
            select(FileVersion.id)
            .join(File, File.id == FileVersion.file_id)
            .where(File.project_id == project_id, *unreported())
        )
    )
    await db.commit()
    finished = 0
    try:
        bucket = await open_bucket() if waiting else None
        for version_id in waiting:
            try:
                finished += await finish(db, bucket, project_id, version_id)
            except StorageError:
                raise
            except Exception:  # a bug with this one: the others go on
                await db.rollback()
                log.exception("uploads: finishing %s/%s failed", project_id, version_id)
    except StorageError as error:  # the next pass asks again
        log.error(
            "uploads: asking the bucket about %s failed: %s %s",
            project_id,
            error.problem,
            error.detail,
        )
    return finished
