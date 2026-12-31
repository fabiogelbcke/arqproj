"""Uploads and sections of an office on Unio's bucket (A50): the same requests as
page_uploads.py takes, answered from the file tables. The rules are in
backend/files/uploads.py."""

from __future__ import annotations

import logging
import re
import uuid

from fastapi import Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.files import listing, uploads
from backend.files.models import EXTENSION_MAX, FILE_NAME_MAX, File, FileSection
from backend.projects.models import Project, ProjectStage
from backend.storage.base import StorageError
from backend.storage.bucket import files_bucket
from backend.storage.objects import MAX_FILE_SIZE
from backend.web.errors import ApiError, ErrorCode
from backend.web.page_files import _new_key, read_key

log = logging.getLogger(__name__)

_TYPE = re.compile(r"[\w.+-]+/[\w.+-]+", re.ASCII)


async def stage_at(
    db: AsyncSession, project: Project, position: int, row_version: int
) -> ProjectStage:
    if project.row_version != row_version:
        raise ApiError(409, ErrorCode.PROJECT_CHANGED)  # that position may be another stage now
    stage = await db.scalar(
        select(ProjectStage).where(
            ProjectStage.project_id == project.id, ProjectStage.position == position
        )
    )
    if stage is None:
        raise ApiError(404, ErrorCode.PROJECT_NOT_FOUND)
    return stage


async def _sections(db: AsyncSession, stage: ProjectStage) -> list[FileSection]:
    return list(
        await db.scalars(
            select(FileSection)
            .where(FileSection.stage_id == stage.id, FileSection.hidden_at.is_(None))
            .order_by(FileSection.position)
        )
    )


async def section_named(db: AsyncSession, stage: ProjectStage, name: str) -> FileSection:
    found = next((s for s in await _sections(db, stage) if s.name == name), None)
    if found is None:
        raise ApiError(404, ErrorCode.FOLDER_NOT_FOUND)  # renamed or hidden since
    return found


async def _place(db: AsyncSession, stage: ProjectStage, folder: str | None) -> uuid.UUID | None:
    return (await section_named(db, stage, folder)).id if folder is not None else None


async def start(
    request: Request, db: AsyncSession, project: Project, position: int, body, name: str, user_id
) -> tuple[str, str]:
    """Where the browser sends the file, and the key it reports the end with."""
    if body.size > MAX_FILE_SIZE:
        raise ApiError(422, ErrorCode.FILE_TOO_LARGE)
    base, extension, _number = uploads.split(name)
    if len(base) > FILE_NAME_MAX or len(extension) > EXTENSION_MAX or not base:
        raise ApiError(422, ErrorCode.INVALID_FILE_NAME)
    stage = await stage_at(db, project, position, body.row_version)
    kind = body.mime_type if _TYPE.fullmatch(body.mime_type) else "application/octet-stream"
    if body.version_of is not None:
        file = await file_named_by(request, db, project, body.version_of)
        if file.stage_id != stage.id:
            raise ApiError(409, ErrorCode.PROJECT_CHANGED)  # the page is out of date
        if extension != file.extension:
            raise ApiError(422, ErrorCode.VERSION_TYPE_MISMATCH)
        again = _upload_id(request, project, body.again) if body.again else None
        if again is not None:
            # It may have arrived whole, unreported: its key is taken, so it is
            # finished, and this one is a version of its own.
            await _finish(request, db, project, again)
        version = await uploads.begin_version(db, file, body.size, kind, user_id, again)
    else:
        section_id = await _place(db, stage, body.folder)
        version = await uploads.begin_file(db, stage, section_id, name, body.size, kind, user_id)
    version_id, object_key, tenant_id = version.id, version.object_key, version.tenant_id
    origin = request.headers.get("origin") or str(request.base_url).rstrip("/")
    await db.commit()  # the row first, so nothing arrives that no row knows of
    try:
        bucket = await files_bucket(request.app)
        url = await bucket.start_upload(object_key, body.size, kind, origin)
    except StorageError as error:
        log.error(
            "uploads: opening an upload failed for %s/%s, stage %s: %s %s",
            tenant_id,
            project.id,
            position,
            error.problem,
            error.detail,
        )
        raise ApiError(503, ErrorCode.FILES_UNAVAILABLE) from None
    return url, _new_key(request, project, {"u": str(version_id)})


async def file_named_by(request: Request, db: AsyncSession, project: Project, key: str) -> File:
    try:
        version_id = uuid.UUID(read_key(request, project, key).get("b", ""))
    except ValueError:  # a key from before the switch
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND) from None
    found = await listing.shown_version(db, project.id, version_id, staff=True)
    if found is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    return found[0]


def _upload_id(request: Request, project: Project, key: str) -> uuid.UUID:
    try:
        return uuid.UUID(read_key(request, project, key).get("u", ""))
    except ValueError:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND) from None


async def _finish(
    request: Request, db: AsyncSession, project: Project, version_id: uuid.UUID
) -> bool:
    tenant_id, project_id = project.tenant_id, project.id
    try:
        bucket = await files_bucket(request.app)
        return await uploads.finish(db, bucket, project_id, version_id)
    except StorageError as error:
        log.error(
            "uploads: checking an upload failed for %s/%s: %s %s",
            tenant_id,
            project_id,
            error.problem,
            error.detail,
        )
        raise ApiError(503, ErrorCode.FILES_UNAVAILABLE) from None


async def finish(request: Request, db: AsyncSession, project: Project, key: str) -> None:
    version_id, place = _upload_id(request, project, key), (project.tenant_id, project.id)
    if not await _finish(request, db, project, version_id):
        log.error("uploads: %s/%s: %s isn't all there", *place, version_id)
        raise ApiError(409, ErrorCode.UPLOAD_FAILED)


async def matches(
    request: Request, db: AsyncSession, project: Project, position: int, body, clean
) -> list[dict]:
    """As `check_upload`: which names are a file already there."""
    stage = await stage_at(db, project, position, body.row_version)
    files = await uploads.files_in(db, stage.id, await _place(db, stage, body.folder))
    found = []
    for name in body.names:
        try:
            saved = clean(name)
        except ApiError:
            continue  # refused when sent, with its reason
        file = uploads.same_name(files, saved)
        shown = file and await listing.current_version(db, project.id, file.id, staff=True)
        if not shown:
            continue
        number = await uploads.next_number(db, file.id)
        found.append(
            {
                "name": name,
                "document": listing.full_name(file),
                "current": listing.full_name(file, shown.number),
                "current_version": shown.number,
                "saved_as": listing.full_name(file, number),
                "next_version": number,
                "key": _new_key(request, project, {"b": str(shown.id)}),
            }
        )
    return found


# -- sections -----------------------------------------------------------------------


async def _refuse_taken(db, stage, name: str, besides: uuid.UUID | None = None) -> None:
    if any(
        s.name.casefold() == name.casefold() for s in await _sections(db, stage) if s.id != besides
    ):
        raise ApiError(409, ErrorCode.FOLDER_EXISTS)


async def _hold(db: AsyncSession, stage: ProjectStage) -> None:
    """Changes to a stage's sections, one at a time (names and order are unique)."""
    await db.execute(select(ProjectStage.id).where(ProjectStage.id == stage.id).with_for_update())


async def create_section(db, project: Project, position: int, row_version: int, name: str) -> None:
    stage = await stage_at(db, project, position, row_version)
    await _hold(db, stage)
    await _refuse_taken(db, stage, name)
    last = await db.scalar(
        select(func.coalesce(func.max(FileSection.position), 0)).where(
            FileSection.stage_id == stage.id  # hidden ones too: they keep their place
        )
    )
    db.add(FileSection(tenant_id=stage.tenant_id, stage_id=stage.id, name=name, position=last + 1))
    await db.commit()


async def rename_section(
    db, project: Project, position: int, row_version: int, name: str, new_name: str
) -> None:
    stage = await stage_at(db, project, position, row_version)
    await _hold(db, stage)
    section = await section_named(db, stage, name)
    await _refuse_taken(db, stage, new_name, besides=section.id)
    section.name = new_name
    await db.commit()


async def hide_section(db, project: Project, position: int, row_version: int, name: str) -> None:
    """Its files go off the page with it, and its name is free again."""
    stage = await stage_at(db, project, position, row_version)
    await _hold(db, stage)
    section = await section_named(db, stage, name)
    section.hidden_at = func.now()
    await db.commit()
