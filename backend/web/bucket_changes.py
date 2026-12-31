"""Changing the files of an office on Unio's bucket (A50): renaming, moving, hiding
from the client, archiving and restoring. Each changes the file's row only; its
bytes, versions, comments and news stay where they are (plan section 15, "Hidden
and archived").

    POST /api/pages/{slug}/files/{key}/rename, /move, /hide   page_uploads.py's, answered here
    POST /api/pages/{slug}/files/{key}/show                   the client sees it again
    POST /api/pages/{slug}/files/{key}/archive                off the page, for everyone
    GET  /api/pages/{slug}/archived                           what restoring can bring back
    POST /api/pages/{slug}/archived/{file_id}/restore

The last four are for these offices only: on Drive, 404.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.analytics import AnalyticsEvent, capture
from backend.db.engine import get_tenant_session
from backend.documents import comparisons, versions
from backend.files import listing, uploads
from backend.files.models import (
    FILE_NAME_MAX,
    File,
    FileComparison,
    FilePurpose,
    FileSection,
    FileVersion,
)
from backend.projects.models import Project, ProjectStage
from backend.tenancy.models import FileStore
from backend.tenancy.resolve import CurrentTenant, current_tenant
from backend.web import bucket_uploads
from backend.web.auth import CurrentStaff, current_staff
from backend.web.errors import ApiError, ErrorCode, documented
from backend.web.pages import _readable, changeable_page

router = APIRouter()


def bucket_only(tenant: CurrentTenant = Depends(current_tenant)) -> None:
    if tenant.file_store is not FileStore.BUCKET:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)


async def _hold(db: AsyncSession, stage_id: uuid.UUID) -> None:
    """Names in a stage are given out one at a time, as when an upload ends."""
    await db.execute(select(ProjectStage.id).where(ProjectStage.id == stage_id).with_for_update())


async def _taken(db: AsyncSession, file: File, stage_id, section_id, name: str) -> bool:
    others = [f for f in await uploads.files_in(db, stage_id, section_id) if f.id != file.id]
    return (
        uploads.same_name(others, f"{name}.{file.extension}" if file.extension else name)
        is not None
    )


async def rename(request: Request, db, project: Project, key: str, name: str, clean) -> int:
    """Its number of versions, for the metric."""
    file = await bucket_uploads.file_named_by(request, db, project, key)
    ending = f".{file.extension}" if file.extension else ""
    try:
        base = clean(name)
    except ApiError:
        raise ApiError(422, ErrorCode.FILE_NAME_INVALID) from None
    if ending and base.casefold().endswith(ending):
        base = base[: -len(ending)].rstrip()  # typed with it: the same name
    # As on Drive: a name ending in a version or a comparison's marker would read
    # as something it isn't.
    if (
        not base
        or len(base) > FILE_NAME_MAX
        or versions.parse(base + ending).base != base
        or comparisons.marked(base) is not None
    ):
        raise ApiError(422, ErrorCode.FILE_NAME_INVALID)
    await _hold(db, file.stage_id)
    if await _taken(db, file, file.stage_id, file.section_id, base):
        raise ApiError(409, ErrorCode.FILE_NAME_TAKEN)
    file.name = base
    count = await db.scalar(
        select(func.count()).where(
            FileVersion.file_id == file.id, FileVersion.ready_at.is_not(None)
        )
    )
    await db.commit()
    return count


async def move(
    request: Request,
    db,
    project: Project,
    key: str,
    position: int,
    row_version: int,
    folder: str | None,
) -> None:
    stage = await bucket_uploads.stage_at(db, project, position, row_version)
    file = await bucket_uploads.file_named_by(request, db, project, key)
    section = await bucket_uploads.section_named(db, stage, folder) if folder is not None else None
    if stage.id != file.stage_id and await db.scalar(
        select(
            exists().where(
                or_(
                    FileComparison.before_file_id == file.id,
                    FileComparison.after_file_id == file.id,
                )
            )
        )
    ):
        # A comparison and both its images share a stage; moving one whole comes
        # with the rest of the comparisons' changes.
        raise ApiError(503, ErrorCode.FILES_MOVING)
    await _hold(db, stage.id)
    if await _taken(db, file, stage.id, section and section.id, file.name):
        raise ApiError(409, ErrorCode.FILE_NAME_TAKEN)
    file.stage_id, file.section_id = stage.id, section and section.id
    await db.commit()


async def hide(request: Request, db, project: Project, key: str) -> None:
    file = await bucket_uploads.file_named_by(request, db, project, key)
    file.hidden_at = file.hidden_at or func.now()
    await db.commit()


@router.post(
    "/api/pages/{slug}/files/{key}/show",
    status_code=204,
    responses=documented(401, 404, 409),
)
async def show_file(
    request: Request,
    slug: str,
    key: str,
    project: Project = Depends(changeable_page),
    _bucket: None = Depends(bucket_only),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Mostrar ao cliente". Not news: nothing is emailed for it."""
    file = await bucket_uploads.file_named_by(request, db, project, key)
    file.hidden_at = None
    await db.commit()
    capture(request, AnalyticsEvent.FILE_SHOWN)
    return Response(status_code=204)


@router.post(
    "/api/pages/{slug}/files/{key}/archive",
    status_code=204,
    responses=documented(401, 404, 409),
)
async def archive_file(
    request: Request,
    slug: str,
    key: str,
    project: Project = Depends(changeable_page),
    _bucket: None = Depends(bucket_only),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Arquivar": off the page for everyone, its name free again. Never deleted."""
    file = await bucket_uploads.file_named_by(request, db, project, key)
    file.archived_at = func.now()
    await db.commit()
    capture(request, AnalyticsEvent.FILE_ARCHIVED)
    return Response(status_code=204)


class ArchivedOut(BaseModel):
    id: uuid.UUID
    name: str
    position: int  # the stage it was in, and goes back to, from 1
    archived_at: datetime  # or when its section was hidden


class ArchivedListOut(BaseModel):
    files: list[ArchivedOut]


def _off_the_page(project_id: uuid.UUID) -> tuple:
    """Archived files, and those that left with a hidden section, or nothing on the
    page could bring them back. Not an upload that never arrived, which has no
    ready version."""
    ready = exists().where(FileVersion.file_id == File.id, FileVersion.ready_at.is_not(None))
    return (
        File.project_id == project_id,
        File.purpose == FilePurpose.PROJECT,
        or_(File.archived_at.is_not(None), FileSection.hidden_at.is_not(None)),
        ready,
    )


@router.get(
    "/api/pages/{slug}/archived",
    responses=documented(401, 404),
)
async def archived_files(
    request: Request,
    slug: str,
    response: Response,
    staff: CurrentStaff = Depends(current_staff),
    _bucket: None = Depends(bucket_only),
    db: AsyncSession = Depends(get_tenant_session),
) -> ArchivedListOut:
    project = await _readable(db, slug, staff, request)
    response.headers["Cache-Control"] = "private, no-store"
    since = func.coalesce(File.archived_at, FileSection.hidden_at)
    rows = await db.execute(
        select(File, ProjectStage.position, since)
        .join(ProjectStage, ProjectStage.id == File.stage_id)
        .outerjoin(FileSection, FileSection.id == File.section_id)
        .where(*_off_the_page(project.id))
        .order_by(since.desc(), File.id)
    )
    return ArchivedListOut(
        files=[
            ArchivedOut(
                id=file.id, name=listing.full_name(file), position=position, archived_at=when
            )
            for file, position, when in rows
        ]
    )


@router.post(
    "/api/pages/{slug}/archived/{file_id}/restore",
    status_code=204,
    responses=documented(401, 404, 409),
)
async def restore_file(
    request: Request,
    slug: str,
    file_id: uuid.UUID,
    project: Project = Depends(changeable_page),
    _bucket: None = Depends(bucket_only),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """Back to its stage, and its section if that is still shown; under a name of
    its own if another file took it meanwhile. One hidden from the client stays so."""
    found = (
        await db.execute(
            select(File, FileSection.hidden_at)
            .outerjoin(FileSection, FileSection.id == File.section_id)
            .where(File.id == file_id, *_off_the_page(project.id))
        )
    ).first()
    if found is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    file, section_hidden = found
    await _hold(db, file.stage_id)
    section_id = None if section_hidden else file.section_id
    others = [f for f in await uploads.files_in(db, file.stage_id, section_id) if f.id != file.id]
    file.name = uploads.free_name(others, file.name, file.extension)
    file.section_id, file.archived_at = section_id, None
    await db.commit()
    capture(request, AnalyticsEvent.FILE_RESTORED)
    return Response(status_code=204)
