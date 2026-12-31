"""Uploading files from the project page's edit mode, and hiding them (A31).

    POST /api/projects/{id}/stages/{n}/uploads   open an upload; says where to send the file
    POST .../uploads/check                       which names would be a new version (A25)
    POST .../uploads/failed                      the browser's report of one that failed
    POST .../uploads/done                        ... of one that arrived (the bucket only)
    POST /api/projects/{id}/stages/{n}/folders   "Nova seção": a subfolder of the stage
    POST .../folders/rename                      "Renomear seção"
    POST .../folders/hide                        "Ocultar seção": a leading "_"
    PUT  /api/local-uploads/{token}              local folders only (never deployed): take it
    POST /api/pages/{slug}/files/{key}/hide      "Ocultar do cliente": a leading "_"
    POST /api/pages/{slug}/files/{key}/move      "Mover para outra etapa"

An office on Unio's bucket (A50) has the same routes, answered by
bucket_uploads.py; the rest of this describes Drive.

Any staff member uploads, at most 100 MB a file (Fabio, 16 Oct 2026). The app
checks the request and opens a Google resumable upload in the stage's folder
through the office's grant; the browser then sends the bytes straight to Google,
so they never pass through Cloud Run (32 MB a request). With local folders the
app stands in for Google at `/api/local-uploads/{token}`. Nothing is recorded:
the page lists Drive live (A10), so a finished upload shows on the next load.

Versions (A25, plan section 12) are worked out from names, so an upload is a
version by the name it is saved with. "Enviar nova versão" on a file
(`version_of`, its key) saves the chosen file as the next version in that
file's folder: `Planta v3.pdf` after `Planta v2.pdf`. Before an upload the page
asks `uploads/check` which names match a document already in the stage, and
asks staff "É uma nova versão de Planta.pdf?"; yes sends `version_of`, no a
plain upload, which is saved apart ("Planta (2).pdf") so it never joins it.
Nothing reserves a number while the bytes travel to Google: two new versions of
one document opened at the same moment both get the next number, and the page
flags the clash for staff to rename one (plan section 12).
A section is a subfolder of the stage's folder (one level, as the page lists
them), named by staff on the page. Uploads, the check and moves name a section
by that name, never by a Drive id; with two of one name in Drive, the first as
listed, which is the one the page shows first. A section is renamed or hidden
(a leading "_", as a file is) only if the app made it: the grant reaches only
what it created (`folder_not_ours`).
Hiding renames it with a leading "_", which the page never shows (A05), every
version of its document; moving
puts it in another stage's folder, where the page shows it next. The office's
grant (drive.file) reaches only files the app created, so a file put straight
into Drive is hidden or moved there (`file_not_ours`, `file_not_ours_to_move`).
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.analytics import AnalyticsEvent, capture
from backend.db.engine import get_tenant_session
from backend.documents import comparisons, versions
from backend.documents.versions import shown_name
from backend.projects.creation import LocalFolders
from backend.projects.models import Project, ProjectStage
from backend.security import keys
from backend.storage.base import StorageError
from backend.storage.google_connect import ConnectError
from backend.tenancy.models import FileStore
from backend.tenancy.resolve import CurrentTenant, current_tenant
from backend.web import bucket_changes, bucket_uploads
from backend.web.access import changeable, changeable_project
from backend.web.auth import CurrentStaff, require_csrf
from backend.web.errors import ApiError, ErrorCode, documented
from backend.web.page_files import (
    _file,
    _hidden,
    _in_project,
    _item,
    _item_at,
    _list,
    _showable,
    _storage,
)
from backend.web.pages import _origin, changeable_page
from backend.web.projects import _folders

log = logging.getLogger(__name__)
router = APIRouter()

UPLOAD_MAX_MB = 100
UPLOAD_MAX = UPLOAD_MAX_MB * 1024 * 1024
SECTION_NAME_MAX = 80
CHECK_NAMES_MAX = 100  # names a check takes: the page asks in batches of this many
LOCAL_PURPOSE = "local-upload"
LOCAL_SECONDS = 3600  # like Google's session, it is used at once


class UploadIn(BaseModel):
    # The page's: stages may have moved since it loaded (plan section 7).
    row_version: int
    name: str = Field(max_length=255)
    size: int = Field(ge=0)
    mime_type: str = Field(default="", max_length=255)
    # "Enviar nova versão": a file's key from the page; saved as the next version
    # of its document, in its folder.
    version_of: str | None = Field(default=None, max_length=2000)
    # The same file again, after an upload of it that broke: that one's `upload`, so
    # a version keeps the number it was given (A50). Unio's bucket only.
    again: str | None = Field(default=None, max_length=2000)
    # A section of the stage, by its name; None: the stage's folder itself.
    folder: str | None = Field(default=None, max_length=255)


class UploadOut(BaseModel):
    # Send the file here with one PUT: Google's upload session, or the app's own
    # stand-in for local folders.
    upload_url: str
    # On the bucket (A50): what to send to `uploads/done` once it is all there.
    # None on Drive, where the page lists what arrived.
    upload: str | None = None


def _clean(name: str) -> str:
    """A file name, never a path. Invisible spaces (macOS puts a narrow one before
    "PM" in screenshot names) become plain ones; other invisible characters go."""
    shown = (ch if ch.isprintable() else " " if ch.isspace() else "" for ch in name)
    cleaned = "".join(shown).replace("/", "-").replace("\\", "-")
    cleaned = cleaned.strip()
    if cleaned in ("", ".", ".."):
        raise ApiError(422, ErrorCode.INVALID_FILE_NAME)
    if cleaned.startswith("_"):
        raise ApiError(422, ErrorCode.HIDDEN_FILE_NAME)  # the page would never show it (A05)
    return cleaned


async def _stage_for_upload(
    request: Request, db: AsyncSession, tenant: CurrentTenant, project_id, position, row_version
):
    """The project, the stage and the office's storage view, if files may go in."""
    project = await changeable(db, project_id)
    if project.row_version != row_version:
        # Someone moved or removed stages meanwhile: this position may now be
        # another stage, and the file would go to its folder.
        raise ApiError(409, ErrorCode.PROJECT_CHANGED)
    stage = await db.scalar(
        select(ProjectStage).where(
            ProjectStage.project_id == project_id, ProjectStage.position == position
        )
    )
    if stage is None:
        raise ApiError(404, ErrorCode.PROJECT_NOT_FOUND)
    if stage.folder_id is None:
        raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)
    # Only into a folder the page shows: one moved out of the project in Drive
    # would take the file where no one sees it (A05, section 11).
    reader = await _storage(request, db)
    try:
        if reader is not None and stage.folder_id not in await _in_project(reader, project):
            raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    return project, stage, reader


def _listing_failed(error: StorageError, tenant: CurrentTenant, project_id, position) -> ApiError:
    log.error(
        "uploads: checking the stage folder failed for %s/%s, stage %s: %s %s",
        tenant.id,
        project_id,
        position,
        error.problem,
        error.detail,
    )
    return ApiError(503, ErrorCode.FILES_UNAVAILABLE)


async def _documents(reader, folder: str) -> list[versions.Document]:
    """The folder's documents, as the page shows them."""
    return versions.group([i for i in await _list(reader, folder) if _showable(i)])


def _document_of(documents: list[versions.Document], item) -> versions.Document | None:
    """The document the item is a version of."""
    return next((d for d in documents if any(i.id == item.id for _n, i in d.versions)), None)


async def _section(reader, stage: ProjectStage, name: str | None) -> str:
    """The folder files go into: the stage's own, or its section of that name."""
    if name is None:
        return stage.folder_id
    if reader is None:
        raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)
    for item in await _list(reader, stage.folder_id):
        if item.is_folder and not _hidden(item) and item.name == name:
            return item.id
    raise ApiError(404, ErrorCode.FOLDER_NOT_FOUND)  # renamed or removed in Drive since


async def _as_new_version(
    request: Request, db: AsyncSession, tenant: CurrentTenant, project: Project, position, key, name
) -> tuple[str, str]:
    """The folder and the name a new version of the file the key names goes in
    with: the next version of its document, in the file's own folder."""
    reader, item, found = await _item_at(request, db, project, key)  # still listed
    if found.get("s") != position:
        raise ApiError(409, ErrorCode.PROJECT_CHANGED)  # the page's stages are out of date
    try:
        documents = await _documents(reader, found["f"])
    except StorageError as error:
        raise _listing_failed(error, tenant, project.id, position) from None
    document = _document_of(documents, item)
    if document is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # gone since
    extension = versions.parse(name).extension.casefold()
    if extension != document.named.extension.casefold():
        raise ApiError(422, ErrorCode.VERSION_TYPE_MISMATCH)  # it would not group
    return found["f"], versions.next_name(documents, document)


def local_upload_url(
    request: Request, tenant: CurrentTenant, folder: str, name: str, size: int
) -> str:
    """Local folders: where the browser sends the file (receive_local_upload), as
    it would to Google's session. `folder`: relative to the office's local root."""
    token = keys.encrypt(
        request.app.state.settings.app_secret,
        LOCAL_PURPOSE,
        json.dumps(
            {
                "t": str(tenant.id),
                "f": folder,
                "n": name,
                "s": size,
                "exp": int(time.time()) + LOCAL_SECONDS,
            }
        ),
    )
    return f"/api/local-uploads/{token}"


def upload_origin(request: Request, tenant: CurrentTenant) -> str:
    """The browser's own origin, so Google lets that page send the bytes (CORS)."""
    return request.headers.get("origin") or _origin(request, tenant)


@router.post(
    "/api/projects/{project_id}/stages/{position}/uploads",
    responses=documented(401, 404, 409, 422, 503),
)
async def start_upload(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: UploadIn,
    changeable_now: Project = Depends(changeable_project),
    staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> UploadOut:
    if tenant.file_store is FileStore.BUCKET:
        url, upload = await bucket_uploads.start(
            request, db, changeable_now, position, body, _clean(body.name), staff.user_id
        )
        _started(request, body, position)
        return UploadOut(upload_url=url, upload=upload)
    if body.size > UPLOAD_MAX:
        raise ApiError(422, ErrorCode.FILE_TOO_LARGE)
    name = _clean(body.name)
    project, stage, reader = await _stage_for_upload(
        request, db, tenant, project_id, position, body.row_version
    )
    if body.version_of is not None:
        folder, name = await _as_new_version(
            request, db, tenant, project, position, body.version_of, name
        )
    else:
        try:
            folder = await _section(reader, stage, body.folder)
            if reader is not None:
                # Never joins a document by accident: that is what "yes" is for.
                name = versions.apart(await _documents(reader, folder), name)
        except StorageError as error:
            raise _listing_failed(error, tenant, project_id, position) from None
    maker, _root = await _folders(request, db)
    if isinstance(maker, LocalFolders):
        return UploadOut(upload_url=local_upload_url(request, tenant, folder, name, body.size))
    try:
        url = await maker.start_upload(
            name,
            folder,
            body.size,
            body.mime_type or "application/octet-stream",
            upload_origin(request, tenant),
        )
    except ConnectError as error:
        log.error(
            "uploads: opening an upload failed for %s/%s, stage %s: %s",
            tenant.id,
            project_id,
            position,
            error.detail,
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    log.info(
        "uploads: opened for %s/%s, stage %s, %s bytes", tenant.id, project_id, position, body.size
    )
    _started(request, body, position)
    return UploadOut(upload_url=url)


def _started(request: Request, body: UploadIn, position: int) -> None:
    capture(
        request,
        AnalyticsEvent.UPLOAD_STARTED,
        {
            "bytes": body.size,
            "new_version": body.version_of is not None,
            "stage_position": position,
        },
    )


class UploadDoneIn(BaseModel):
    upload: str = Field(max_length=2000)  # as the upload was opened with


@router.post(
    "/api/projects/{project_id}/stages/{position}/uploads/done",
    status_code=204,
    responses=documented(401, 404, 409, 503),
)
async def upload_done(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: UploadDoneIn,
    project: Project = Depends(changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """The browser sent all of a file to the bucket: checked there, then shown.
    Asked again, it answers the same."""
    if tenant.file_store is not FileStore.BUCKET:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    await bucket_uploads.finish(request, db, project, body.upload)
    return Response(status_code=204)


class CheckIn(BaseModel):
    row_version: int
    names: list[Annotated[str, Field(max_length=255)]] = Field(max_length=CHECK_NAMES_MAX)
    folder: str | None = Field(default=None, max_length=255)  # a section, as for uploads


class MatchOut(BaseModel):
    name: str  # as chosen
    document: str  # the document it matches, as the page names it: "Planta.pdf"
    current: str  # its current version's name in Drive: "Planta v2.pdf"
    current_version: int
    saved_as: str  # its name in Drive as a new version: "Planta v3.pdf"
    next_version: int
    key: str  # the document's current version: `version_of` for "yes"


class CheckOut(BaseModel):
    matches: list[MatchOut]


@router.post(
    "/api/projects/{project_id}/stages/{position}/uploads/check",
    responses=documented(401, 404, 409, 503),
)
async def check_upload(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: CheckIn,
    changeable_now: Project = Depends(changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> CheckOut:
    """Which of these names match a document in the stage's folder, so the page
    can ask "É uma nova versão de Planta.pdf?" (A25)."""
    if tenant.file_store is FileStore.BUCKET:
        found = await bucket_uploads.matches(request, db, changeable_now, position, body, _clean)
        return CheckOut(matches=[MatchOut(**match) for match in found])
    project, stage, reader = await _stage_for_upload(
        request, db, tenant, project_id, position, body.row_version
    )
    if reader is None:
        return CheckOut(matches=[])
    try:
        folder = await _section(reader, stage, body.folder)
        documents = await _documents(reader, folder)
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    matches = []
    for name in body.names:
        try:
            saved = _clean(name)  # as the upload will save it
        except ApiError:
            continue  # refused when sent, with its reason
        document = versions.same_document(documents, saved)
        if document is not None:
            saved_as = versions.next_name(documents, document)
            matches.append(
                MatchOut(
                    name=name,
                    document=document.name,
                    current=shown_name(document.current),
                    current_version=document.versions[0][0],
                    saved_as=saved_as,
                    next_version=versions.parse(saved_as).version,
                    key=_file(request, project, document.current, position, folder).key,
                )
            )
    return CheckOut(matches=matches)


class SectionIn(BaseModel):
    row_version: int
    name: str = Field(max_length=SECTION_NAME_MAX)


@router.post(
    "/api/projects/{project_id}/stages/{position}/folders",
    status_code=204,
    responses=documented(401, 404, 409, 422, 503),
)
async def create_section(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: SectionIn,
    changeable_now: Project = Depends(changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Nova seção": a subfolder of the stage's folder, which the page shows as a
    titled group once it holds a file (staff see it at once, to send files in)."""
    try:
        name = _clean(body.name)
    except ApiError:
        raise ApiError(422, ErrorCode.INVALID_FOLDER_NAME) from None
    if tenant.file_store is FileStore.BUCKET:
        await bucket_uploads.create_section(db, changeable_now, position, body.row_version, name)
        capture(request, AnalyticsEvent.SECTION_CREATED, {"stage_position": position})
        return Response(status_code=204)
    _project, stage, reader = await _stage_for_upload(
        request, db, tenant, project_id, position, body.row_version
    )
    if reader is None:
        raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)
    try:
        taken = {
            i.name.casefold()
            for i in await _list(reader, stage.folder_id)
            if i.is_folder and not _hidden(i)
        }
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    # Drive allows two of a name; on the page they would read as one section.
    if name.casefold() in taken:
        raise ApiError(409, ErrorCode.FOLDER_EXISTS)
    maker, _root = await _folders(request, db)
    try:
        await maker.create_folder(name, stage.folder_id)
    except ConnectError as error:
        log.error(
            "uploads: creating a section failed for %s/%s, stage %s: %s",
            tenant.id,
            project_id,
            position,
            error.detail,
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    capture(request, AnalyticsEvent.SECTION_CREATED, {"stage_position": position})
    return Response(status_code=204)


class SectionChangeIn(BaseModel):
    row_version: int
    name: str = Field(max_length=255)  # the section's name now, as the page shows it


class SectionRenameIn(SectionChangeIn):
    new_name: str = Field(max_length=SECTION_NAME_MAX)


async def _section_to_change(
    request: Request, db: AsyncSession, tenant: CurrentTenant, project_id, position, body
) -> tuple[ProjectStage, object, str]:
    """The stage, its storage view and the section's folder, if the app may
    rename it (drive.file reaches only what the app made)."""
    _project, stage, reader = await _stage_for_upload(
        request, db, tenant, project_id, position, body.row_version
    )
    try:
        folder = await _section(reader, stage, body.name)
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    return stage, reader, folder


# "Ocultar do cliente" (A31): what is hidden goes into this folder, inside the one
# it was in, its name unchanged; the page never shows a "_" folder (A05). Before
# 21 Nov 2026 it was renamed "_name" where it was, and those stay as they are.
ARCHIVE_FOLDER = "_arquivados"


async def archive_folder(maker, reader, parent: str) -> str:
    """`parent`'s `_arquivados`, made the first time something is hidden there.
    Only one the app made: one made straight in Drive is out of its reach
    (drive.file), so the app makes its own beside it. Raises StorageError when
    `parent` can't be listed."""
    for item in await _list(reader, parent):
        if item.is_folder and item.name == ARCHIVE_FOLDER and await maker.can_rename(item.id):
            return item.id
    return await maker.create_folder(ARCHIVE_FOLDER, parent)


async def _rename_section(request, db, tenant, project_id, position, folder, name) -> None:
    maker, _root = await _folders(request, db)
    try:
        if not await maker.can_rename(folder):
            raise ApiError(409, ErrorCode.FOLDER_NOT_OURS)  # made straight in Drive
        await maker.rename(folder, name)
    except ConnectError as error:
        log.error(
            "uploads: renaming a section failed for %s/%s, stage %s: %s",
            tenant.id,
            project_id,
            position,
            error.detail,
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None


@router.post(
    "/api/projects/{project_id}/stages/{position}/folders/rename",
    status_code=204,
    responses=documented(401, 404, 409, 422, 503),
)
async def rename_section(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: SectionRenameIn,
    changeable_now: Project = Depends(changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Renomear seção": its folder in Drive takes the new name."""
    try:
        new_name = _clean(body.new_name)
    except ApiError:
        raise ApiError(422, ErrorCode.INVALID_FOLDER_NAME) from None
    if tenant.file_store is FileStore.BUCKET:
        await bucket_uploads.rename_section(
            db, changeable_now, position, body.row_version, body.name, new_name
        )
        return Response(status_code=204)
    stage, reader, folder = await _section_to_change(
        request, db, tenant, project_id, position, body
    )
    if new_name == body.name:
        return Response(status_code=204)
    try:
        others = {
            i.name.casefold()
            for i in await _list(reader, stage.folder_id)
            if i.is_folder and not _hidden(i) and i.id != folder
        }
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    if new_name.casefold() in others:
        raise ApiError(409, ErrorCode.FOLDER_EXISTS)
    await _rename_section(request, db, tenant, project_id, position, folder, new_name)
    return Response(status_code=204)


@router.post(
    "/api/projects/{project_id}/stages/{position}/folders/hide",
    status_code=204,
    responses=documented(401, 404, 409, 503),
)
async def hide_section(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: SectionChangeIn,
    changeable_now: Project = Depends(changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Ocultar seção": the folder, with its files and its name, goes into its
    stage's `_arquivados`, which the page never shows (A05), to staff or clients."""
    if tenant.file_store is FileStore.BUCKET:
        await bucket_uploads.hide_section(db, changeable_now, position, body.row_version, body.name)
        return Response(status_code=204)
    stage, reader, folder = await _section_to_change(
        request, db, tenant, project_id, position, body
    )
    maker, _root = await _folders(request, db)
    try:
        if not await maker.can_rename(folder):
            raise ApiError(409, ErrorCode.FOLDER_NOT_OURS)  # made straight in Drive
        await maker.move(folder, await archive_folder(maker, reader, stage.folder_id))
    except StorageError as error:
        raise _listing_failed(error, tenant, project_id, position) from None
    except ConnectError as error:
        log.error(
            "uploads: hiding a section failed for %s/%s, stage %s: %s",
            tenant.id,
            project_id,
            position,
            error.detail,
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    return Response(status_code=204)


class UploadFailedIn(BaseModel):
    name: str = Field(max_length=255)
    size: int = Field(ge=0)
    status: int  # Google's answer; 0 when the connection kept breaking
    detail: str = Field(default="", max_length=500)  # the start of Google's answer


@router.post(
    "/api/projects/{project_id}/stages/{position}/uploads/failed",
    status_code=502,
    responses=documented(401, 502),
)
async def upload_failed(
    request: Request,
    project_id: uuid.UUID,
    position: int,
    body: UploadFailedIn,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
) -> Response:
    """The bytes go from the browser to Google, past the app; when sending fails
    for good, the browser reports it here, so it is logged with the office and the
    operation, and staff get the support code that the log line carries."""
    log.error(
        "uploads: sending failed for %s/%s, stage %s: %r (%s bytes), status %s: %s",
        tenant.id,
        project_id,
        position,
        body.name,
        body.size,
        body.status,
        body.detail,
    )
    capture(request, AnalyticsEvent.UPLOAD_FAILED, {"bytes": body.size, "stage_position": position})
    raise ApiError(502, ErrorCode.UPLOAD_FAILED)


def _free_name(folder: Path, name: str) -> Path:
    """Drive keeps two files of one name; a disk can't, so the new one is "(2)"."""
    stem, dot, extension = name.rpartition(".") if "." in name[1:] else (name, "", "")
    candidate, n = folder / name, 2
    while candidate.exists():
        candidate, n = folder / f"{stem} ({n}){dot}{extension}", n + 1
    return candidate


@router.put("/api/local-uploads/{token}", status_code=201, include_in_schema=False)
async def receive_local_upload(
    request: Request,
    token: str,
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """Google's part, for local folders: the token, like Google's session
    address, is what allows the upload."""
    if request.app.state.settings.deployed:
        return Response(status_code=404)  # never a way onto the server's disk
    try:
        found = json.loads(
            keys.decrypt(request.app.state.settings.app_secret, LOCAL_PURPOSE, token)
        )
    except (keys.BadToken, ValueError):
        return Response(status_code=404)
    if found.get("t") != str(tenant.id) or found.get("exp", 0) < time.time():
        return Response(status_code=404)
    maker, _root = await _folders(request, db)
    if not isinstance(maker, LocalFolders):
        return Response(status_code=404)
    root = maker.root.resolve()
    folder = (root / found["f"]).resolve()
    if not folder.is_relative_to(root) or not folder.is_dir():
        return Response(status_code=404)
    await db.close()  # the body may be slow to arrive: keep no connection meanwhile
    expected = found["s"]
    partial = folder / f"_upload-{uuid.uuid4().hex}.part"  # hidden from the page meanwhile
    received = 0
    try:
        with partial.open("wb") as out:
            async for chunk in request.stream():
                received += len(chunk)
                if received > expected:
                    raise ApiError(413, ErrorCode.FILE_TOO_LARGE)
                out.write(chunk)
        if received != expected:
            raise ApiError(400, ErrorCode.INVALID_REQUEST)
        target = _free_name(folder, found["n"])
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    return JSONResponse({"id": target.relative_to(root).as_posix()}, status_code=201)


@router.post(
    "/api/pages/{slug}/files/{key}/hide", status_code=204, responses=documented(401, 404, 409, 503)
)
async def hide_file(
    request: Request,
    slug: str,
    key: str,
    project: Project = Depends(changeable_page),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """The file stays in Drive, moved into `_arquivados` in its folder with its
    name, which the page doesn't show: every version of its document, so the
    client doesn't see the one before instead; and only if the app may move all
    of them, checked before any is moved (as a comparison is hidden)."""
    if tenant.file_store is FileStore.BUCKET:
        await bucket_changes.hide(request, db, project, key)
        capture(request, AnalyticsEvent.FILE_HIDDEN)
        return Response(status_code=204)
    reader, item, found = await _item_at(request, db, project, key)
    try:
        documents = await _documents(reader, found["f"])
    except StorageError as error:
        raise _listing_failed(error, tenant, project.id, found.get("s")) from None
    document = _document_of(documents, item)
    if document is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # gone since
    items = [version for _n, version in document.versions]
    maker, _root = await _folders(request, db)
    try:
        for version in items:
            if not await maker.can_rename(version.id):
                raise ApiError(409, ErrorCode.FILE_NOT_OURS)
        archive = await archive_folder(maker, reader, found["f"])
        for version in items:
            await maker.move(version.id, archive)
    except StorageError as error:
        raise _listing_failed(error, tenant, project.id, found.get("s")) from None
    except ConnectError as error:
        log.error(
            "uploads: hiding %s failed for %s/%s: %s", item.id, tenant.id, project.id, error.detail
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    capture(request, AnalyticsEvent.FILE_HIDDEN)
    return Response(status_code=204)


FILE_NAME_MAX = 200  # a new name, without its extension: room left for " v999.xlsx"


class RenameIn(BaseModel):
    name: str = Field(max_length=FILE_NAME_MAX)  # the new name, without its extension


@router.post(
    "/api/pages/{slug}/files/{key}/rename",
    status_code=204,
    responses=documented(401, 404, 409, 422, 503),
)
async def rename_file(
    request: Request,
    slug: str,
    key: str,
    body: RenameIn,
    project: Project = Depends(changeable_page),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """ "Renomear": every version of the document, each keeping its version and
    extension (`Planta Térreo v2.pdf`), since the names are what group them
    (A25); only if the app may rename all of them, checked before any is (as a
    file is hidden). The file keeps its identity, so its comments, updates and
    share links follow it."""
    if tenant.file_store is FileStore.BUCKET:
        count = await bucket_changes.rename(request, db, project, key, body.name, _clean)
        capture(request, AnalyticsEvent.FILE_RENAMED, {"versions": count})
        return Response(status_code=204)
    reader, item, found = await _item_at(request, db, project, key)
    try:
        documents = await _documents(reader, found["f"])
    except StorageError as error:
        raise _listing_failed(error, tenant, project.id, found.get("s")) from None
    document = _document_of(documents, item)
    if document is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # gone since
    extension = document.named.extension  # fixed: a new name changes only the rest
    try:
        base = _clean(body.name)
    except ApiError:
        raise ApiError(422, ErrorCode.FILE_NAME_INVALID) from None
    if extension and base.casefold().endswith(extension.casefold()):
        base = base[: -len(extension)].rstrip()  # typed with it: the same name
    # A name ending in a version or a comparison's marker would join (or start)
    # another document instead of naming this one.
    if (
        not base
        or versions.parse(base + extension).base != base
        or comparisons.marked(base) is not None
    ):
        raise ApiError(422, ErrorCode.FILE_NAME_INVALID)
    if any(
        d is not document and d.named.key == versions.parse(base + extension).key for d in documents
    ):
        raise ApiError(409, ErrorCode.FILE_NAME_TAKEN)
    names = {
        version_id: name
        for version_id, name in comparisons.renamed(document, base)
        if name != next(i.name for _n, i in document.versions if i.id == version_id)
    }
    maker, _root = await _folders(request, db)
    try:
        for _n, version in document.versions:
            if not await maker.can_rename(version.id):
                raise ApiError(409, ErrorCode.FILE_NOT_OURS_TO_RENAME)
        for version_id, name in names.items():
            await maker.rename(version_id, name)
    except ConnectError as error:
        log.error(
            "uploads: renaming %s failed for %s/%s: %s",
            item.id,
            tenant.id,
            project.id,
            error.detail,
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    capture(request, AnalyticsEvent.FILE_RENAMED, {"versions": len(document.versions)})
    return Response(status_code=204)


class MoveIn(BaseModel):
    # The page's: stages may have moved since it loaded (plan section 7).
    row_version: int
    position: int  # the stage it goes to, from 1
    folder: str | None = Field(default=None, max_length=255)  # one of its sections, by name


@router.post(
    "/api/pages/{slug}/files/{key}/move", status_code=204, responses=documented(401, 404, 409, 503)
)
async def move_file(
    request: Request,
    slug: str,
    key: str,
    body: MoveIn,
    project: Project = Depends(changeable_page),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """Into a stage's folder, at its top or into one of its sections (the same
    stage's too). The file keeps its identity, so it is not "new" again and sends
    no email (A10)."""
    if tenant.file_store is FileStore.BUCKET:
        await bucket_changes.move(
            request, db, project, key, body.position, body.row_version, body.folder
        )
        capture(request, AnalyticsEvent.FILE_MOVED)
        return Response(status_code=204)
    if project.row_version != body.row_version:
        raise ApiError(409, ErrorCode.PROJECT_CHANGED)  # that position may be another stage now
    stage = await db.scalar(
        select(ProjectStage).where(
            ProjectStage.project_id == project.id, ProjectStage.position == body.position
        )
    )
    if stage is None:
        raise ApiError(404, ErrorCode.PROJECT_NOT_FOUND)
    if stage.folder_id is None:
        raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)
    reader, item = await _item(request, db, project, key)
    try:
        if stage.folder_id not in await _in_project(reader, project):
            raise ApiError(409, ErrorCode.STAGE_HAS_NO_FOLDER)  # moved out of the project in Drive
        target = await _section(reader, stage, body.folder)
    except StorageError as error:
        log.error(
            "uploads: checking the stage folder failed for %s/%s, stage %s: %s %s",
            tenant.id,
            project.id,
            body.position,
            error.problem,
            error.detail,
        )
        raise ApiError(503, ErrorCode.FILES_UNAVAILABLE) from None
    maker, _root = await _folders(request, db)
    try:
        if not await maker.can_rename(item.id):
            raise ApiError(409, ErrorCode.FILE_NOT_OURS_TO_MOVE)
        await maker.move(item.id, target)
    except ConnectError as error:
        log.error(
            "uploads: moving %s failed for %s/%s: %s", item.id, tenant.id, project.id, error.detail
        )
        raise ApiError(503, ErrorCode.DRIVE_CONNECT_FAILED) from None
    capture(request, AnalyticsEvent.FILE_MOVED)
    return Response(status_code=204)
