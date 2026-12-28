"""Each stage's files on the client's page (step 2.5).

    GET /api/pages/{slug}/files              every stage's files, read live
    GET /api/pages/{slug}/files/{key}        one file: download, or ?inline=1
    GET /api/pages/{slug}/files/{key}/thumb  its small preview image

A stage shows the files directly in its folder, and each subfolder as a titled
group (one level; Fabio, 16 Oct 2026). Names starting with "_" stay hidden (the
office's own, like `_capa`), and so do shortcuts (their target may lie outside
the office's folder) and Google formats that can't be exported.

A file is named by an encrypted key, never by its Drive id: the key carries the
project, its `access_version`, the stage, the folder and the item, so it opens
only what this page listed (rechecked against Drive on every request), and a
new password or access mode ends every key handed out before.
A folder's files are grouped into documents by name (A25, plan section 12):
`Planta.pdf` and `Planta v2.pdf` show as one "Planta.pdf", v2 current, with v1
under its older versions. Nothing is stored; each listing works it out again.
An older version is a file like any other, with its own key. Two images named
as a comparison (A46), `Cozinha (antes).jpg` and `Cozinha (depois).jpg`, show as
one card, "Cozinha": the "before" side's, with the "after" side in it.

Bytes come through the office's storage view (the reader identity on Drive),
which refuses anything outside the office's folder; a stage's folder shows only
while it is still directly in its project's folder.

The page links straight to a file, so a failure there answers with a short page
in the office's language (and the support code), not the API's JSON.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.comments.models import Author, Comment
from backend.comments.threads import office_said, still_said, threads
from backend.db.engine import get_tenant_session
from backend.documents import comparisons, versions
from backend.documents.versions import shown_name
from backend.files import listing
from backend.files.models import FileVersion
from backend.files.thumbnails import Source
from backend.identity.models import Role
from backend.notifications.models import EventKind, ProjectEvent
from backend.projects.enums import ProjectStatus
from backend.projects.models import Project, ProjectStage
from backend.security import keys
from backend.storage.base import StorageError, StorageItem, StorageProblem
from backend.storage.bucket import files_bucket, local_objects
from backend.storage.connections import storage_for
from backend.storage.models import StorageConnection
from backend.storage.objects import thumbnail_key
from backend.tenancy.models import FileStore, Locale, Tenant
from backend.tenancy.resolve import CurrentTenant, current_tenant
from backend.transfers import link_given, measured
from backend.web.access import refuse_on_bucket
from backend.web.auth import CurrentStaff, optional_staff
from backend.web.errors import ApiError, ErrorCode, documented
from backend.web.office import image_type
from backend.web.pages import PAGE_HEADERS, _readable
from backend.web.request_id import current_request_id

log = logging.getLogger(__name__)
router = APIRouter()

KEY_PURPOSE = "page-file"
KEY_HOURS = 12  # a listed file's key; the page lists again on every visit
THUMB_SIZE = 480
# Shown in the page itself; everything else only downloads.
INLINE_IMAGES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
PDF = "application/pdf"


class FileKind(StrEnum):
    """How the page shows a file."""

    IMAGE = "image"  # inline, with a thumbnail
    PDF = "pdf"  # the browser's own viewer; Google's formats come as PDF
    OTHER = "other"  # downloaded


# The page's own words, for the one answer a browser shows directly: a file
# link that fails (AGENTS.md, user-facing errors).
_TEXTS = {
    locale: json.loads((Path(__file__).parent.parent / "i18n" / f"{locale.value}.json").read_text())
    for locale in Locale
}


class FileOut(BaseModel):
    key: str
    name: str  # a document's clean name: "Planta.pdf" for `Planta v3.pdf`
    kind: FileKind
    size: int | None
    modified_at: datetime
    version: int | None = None  # None: a file whose name carries no version (A25)
    updated: bool = False  # "Atualizado": a new version from the last few days
    # Another file of its folder claims the same version: shown on its own, and
    # staff are asked to rename one.
    clash: bool = False
    # Staff only: hidden from the client ("Ocultar do cliente", A50).
    hidden: bool = False
    older: list[FileOut] = []  # "Versões anteriores", newest first, by Drive's names
    # A before-and-after comparison (A46): this card is its "before" side, named
    # by the comparison's title ("Cozinha"), with the "after" side here.
    comparison: ComparisonOut | None = None
    # Its conversation (A49), oldest first; None on an older version or a
    # comparison's "after" side, whose comments are on the card's.
    comments: list[CommentOut] | None = None


class CommentOut(BaseModel):
    id: uuid.UUID
    author: Author  # a client (by the name they typed) or the office's staff
    name: str
    body: str
    created_at: datetime
    removable: bool = False  # by the signed-in staff member asking (owner: any; member: own)
    # Only in the answer to a client posting it: the device keeps it, to remove it later.
    receipt: str | None = None


def comment_out(comment: Comment, staff: CurrentStaff | None = None) -> CommentOut:
    """As the page shows it; `removable` for staff who may remove it (A49): an
    owner any, a member their own. A client's own go by the receipt the device kept."""
    return CommentOut(
        removable=staff is not None
        and (staff.role is Role.OWNER or comment.user_id == staff.user_id),
        id=comment.id,
        author=comment.author,
        name=comment.author_name,
        body=comment.body,
        created_at=comment.created_at,
    )


class ComparisonOut(BaseModel):
    after: FileOut
    # The slider's words, from the names; None: the page's own ("Antes", "Depois").
    before_label: str | None = None
    after_label: str | None = None
    before_name: str  # each side's document as Drive names it: "Cozinha (antes).jpg"
    after_name: str


FileOut.model_rebuild()


class GroupOut(BaseModel):
    # A section: a subfolder of the stage's folder, by its name; None: files
    # directly in the stage's folder.
    folder: str | None
    files: list[FileOut]


class StageFilesOut(BaseModel):
    position: int  # the stage's place on the page, from 1
    groups: list[GroupOut]
    unavailable: bool = False  # Drive couldn't be read just now
    # Staff only: the project's own folder is gone from Drive (deleted, trashed or
    # moved out of reach), so retrying won't help; the page says where to look.
    folder_missing: bool = False
    # The stage's own conversation (A49).
    comments: list[CommentOut] | None = None


class UpdateOut(BaseModel):
    """One entry of the page's "Atualizações" (A28), newest first. The page words
    it from what it shows now (the stage's title and note, the meeting)."""

    id: uuid.UUID  # what the visitor's browser remembers as read
    kind: EventKind
    occurred_at: datetime
    stage_position: int | None  # a file's: the stage it is in now
    # A file's name as the page shows it now; a cancelled meeting's title.
    name: str | None = None
    version: int | None = None  # a file's, when its document has versions (A25)
    comparison: bool | None = None  # True: a file of a comparison (A46), by its title


class PageFilesOut(BaseModel):
    stages: list[StageFilesOut]
    # The support code, when a stage couldn't be read (its detail is in the log).
    reference: str | None = None
    # The latest client-visible changes (A28): files only while the page shows them.
    updates: list[UpdateOut] = []


def _hidden(item: StorageItem) -> bool:
    return item.name.startswith("_") or item.is_shortcut


def _showable(item: StorageItem) -> bool:
    if _hidden(item) or item.is_folder:
        return False
    return not item.is_native or item.exports_as_pdf


def _kind(item: StorageItem) -> FileKind:
    return FileKind.PDF if item.is_native else _kind_of(item.mime_type)


def _kind_of(mime_type: str) -> FileKind:
    if mime_type in INLINE_IMAGES:
        return FileKind.IMAGE
    return FileKind.PDF if mime_type == PDF else FileKind.OTHER


NO_STORE = {"Cache-Control": "private, no-store"}


async def _list(storage, folder: str) -> list[StorageItem]:
    """Always Drive's current listing: what a key may open is decided now."""
    return await storage.list_folder(folder)


async def _in_project(storage, project: Project) -> set[str]:
    """The folders directly in the project's folder, where its stage folders
    live: a stage folder moved elsewhere (say, into another project's folder)
    stops showing here (A05, plan section 6)."""
    if project.folder_id is None:
        return set()
    return {i.id for i in await _list(storage, project.folder_id) if i.is_folder}


async def stage_groups(
    storage, folder: str, empty: bool = False
) -> list[tuple[str | None, str, list[StorageItem]]]:
    """What the page shows of one stage folder: its own files, then each visible
    subfolder's (one level), as (group name or None, folder listed, files). The
    maintenance scan reads the same, so it notices exactly what clients see.
    `empty`: subfolders with nothing to show too, for staff to send files into
    a section they just made."""
    items = await _list(storage, folder)
    groups = []
    direct = [i for i in items if _showable(i)]
    if direct:
        groups.append((None, folder, direct))
    for sub in (i for i in items if i.is_folder and not _hidden(i)):
        inner = [i for i in await _list(storage, sub.id) if _showable(i)]
        if inner or empty:
            groups.append((sub.name, sub.id, inner))
    return groups


def _new_key(request: Request, project: Project, names: dict) -> str:
    """Encrypted, not just signed: a key never reveals Drive, project or file ids."""
    return keys.encrypt(
        request.app.state.settings.app_secret,
        KEY_PURPOSE,
        json.dumps(
            {
                "p": str(project.id),
                "v": project.access_version,
                **names,
                "exp": int(time.time()) + KEY_HOURS * 3600,
            }
        ),
    )


def _file(
    request: Request, project: Project, item: StorageItem, stage: int, folder: str
) -> FileOut:
    """The file with its key: project, access version, stage, the folder it was
    listed in, and the item, so a download can check it's still there."""
    return FileOut(
        key=_new_key(request, project, {"s": stage, "f": folder, "i": item.id}),
        name=shown_name(item),
        kind=_kind(item),
        size=item.size,
        modified_at=item.modified_at,
    )


def _document(
    request: Request,
    project: Project,
    document: versions.Document,
    stage: int,
    folder: str,
    now: datetime,
) -> FileOut:
    """A document as one card: its current version, with the older ones."""
    shown = _file(request, project, document.current, stage, folder)
    shown.name = document.name
    shown.version = document.version
    shown.updated = document.updated(now)
    shown.clash = document.clash
    for number, item in document.older:
        older = _file(request, project, item, stage, folder)
        older.version = number  # under Drive's own name: "Planta v2.pdf"
        shown.older.append(older)
    return shown


def _is_image(item: StorageItem) -> bool:
    return _kind(item) is FileKind.IMAGE


def _entry(
    request: Request,
    project: Project,
    entry: versions.Document | comparisons.Comparison,
    stage: int,
    folder: str,
    now: datetime,
) -> FileOut:
    """A document's card, or a comparison's: its "before" side under the
    comparison's title, with the "after" side in it."""
    if isinstance(entry, versions.Document):
        return _document(request, project, entry, stage, folder, now)
    shown = _document(request, project, entry.before, stage, folder, now)
    after = _document(request, project, entry.after, stage, folder, now)
    shown.comparison = ComparisonOut(
        after=after,
        before_label=entry.before_label,
        after_label=entry.after_label,
        before_name=shown.name,
        after_name=after.name,
    )
    shown.name = entry.title
    # The card dates and sorts by its newer side; each side keeps its own date.
    shown.modified_at = max(shown.modified_at, after.modified_at)
    shown.updated = shown.updated or after.updated
    return shown


def _identities(entry: versions.Document | comparisons.Comparison) -> list[str]:
    """Every file of a card: its versions, and a comparison's two sides'."""
    sides = (entry.before, entry.after) if isinstance(entry, comparisons.Comparison) else (entry,)
    return [item.identity for side in sides for _number, item in side.versions]


def _note_visible(visible: dict, entry, position: int, folder: str) -> None:
    """Each file the page shows, older versions too: (stage, name, version, and
    for a comparison's files its folder). They all go by its title, as its card
    does; the folder tells apart two comparisons of one title in two sections."""
    if isinstance(entry, comparisons.Comparison):
        for side in (entry.before, entry.after):
            for _number, item in side.versions:
                visible.setdefault(item.identity, (position, entry.title, None, folder))
        return
    for number, item in entry.versions:
        version = number if entry.version is not None else None
        visible.setdefault(item.identity, (position, entry.name, version, None))


async def _storage(request: Request, db: AsyncSession):
    """The office's Drive view, or None when there is none to read (no
    connection, or Drive disconnected). An office on the bucket is refused."""
    refuse_on_bucket(getattr(request.state, "tenant", None))
    # `google` is set up at app start.
    return await storage_view(
        db, request.app.state.settings, getattr(request.app.state, "google", None)
    )


async def storage_view(db: AsyncSession, settings, google):
    """As `_storage`, outside a request too (the maintenance scan). None for an
    office on the bucket: its old Drive folder is never read as its files."""
    found = (
        await db.execute(
            select(StorageConnection, Tenant.file_store).join(
                Tenant, Tenant.id == StorageConnection.tenant_id
            )
        )
    ).first()
    if found is None or found.file_store is FileStore.BUCKET:
        return None
    connection = found[0]
    try:
        return storage_for(connection, settings, google)
    except StorageError as error:  # e.g. the office disconnected Drive
        log.error(
            "files: storage unusable for %s: %s %s",
            connection.tenant_id,
            error.problem,
            error.detail,
        )
        return None


@router.get("/api/pages/{slug}/files", responses=documented(403, 404))
async def page_files(
    request: Request,
    slug: str,
    response: Response,
    staff: CurrentStaff | None = Depends(optional_staff),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> PageFilesOut:
    project = await _readable(db, slug, staff, request)
    # Comments (A49) come with the files, so a hidden file's go with it. Never kept
    # in the browser: a comment just posted must be there on a reload.
    talk = await threads(db, project.id)
    response.headers.update({**PAGE_HEADERS, **NO_STORE})
    if tenant.file_store is FileStore.BUCKET:
        return await _bucket_page(request, db, project, talk, staff)
    storage = await _storage(request, db)
    has_connection = await db.scalar(select(StorageConnection.id)) is not None
    rows = (
        await db.execute(
            select(ProjectStage.id, ProjectStage.folder_id)
            .where(ProjectStage.project_id == project.id)
            .order_by(ProjectStage.position)
        )
    ).all()
    folders = [folder for _id, folder in rows]
    stages = []
    # Each file shown, older versions too: its stage, name and version.
    visible: dict[str, tuple[int, str, int | None]] = {}
    now = datetime.now(UTC)
    in_project: set[str] | None = None
    folder_missing = False
    if storage is not None and any(folders):
        try:
            in_project = await _in_project(storage, project)
        except StorageError as error:
            # Deleted, trashed or moved out of the reader's reach: Drive says 404
            # (a trashed one too, google.py). Not NO_ACCESS: that is also a revoked
            # or broken connection, where "look in the trash" would mislead.
            folder_missing = staff is not None and error.problem is StorageProblem.NOT_FOUND
            log.error(
                "files: listing the folder of %s/%s failed: %s %s",
                project.tenant_id,
                slug,
                error.problem,
                error.detail,
            )
            storage = None  # every bound stage shows as unavailable
            has_connection = True
    for position, (stage_id, folder) in enumerate(rows, start=1):
        shown = StageFilesOut(position=position, groups=[])
        shown.comments = [comment_out(c, staff) for c in talk.by_stage.get(stage_id, [])]
        if folder is None:
            stages.append(shown)
            continue
        if storage is None:  # a bound folder that can't be read at all
            shown.unavailable = has_connection
            shown.folder_missing = folder_missing
            stages.append(shown)
            continue
        if folder not in (in_project or set()):
            log.warning(
                "files: stage %s of %s/%s is not in its project folder",
                position,
                project.tenant_id,
                slug,
            )
            stages.append(shown)  # moved out of the project: nothing to show
            continue
        try:
            # Staff see empty sections too, to send files into; clients never do.
            for group, parent, files in await stage_groups(
                storage, folder, empty=staff is not None
            ):
                documents = versions.group(files)
                entries = comparisons.pair(documents, _is_image)
                for entry in entries:
                    _note_visible(visible, entry, position, parent)
                cards = []
                for entry in entries:
                    card = _entry(request, project, entry, position, parent, now)
                    said = talk.of_items(_identities(entry))
                    card.comments = [comment_out(c, staff) for c in said]
                    cards.append(card)
                shown.groups.append(GroupOut(folder=group, files=cards))
        except StorageError as error:
            # AGENTS.md: the detail in the log at ERROR, with the support code shown.
            log.error(
                "files: listing stage %s of %s/%s failed: %s %s",
                position,
                project.tenant_id,
                slug,
                error.problem,
                error.detail,
            )
            shown.unavailable = True
            shown.groups = []
        stages.append(shown)
    unavailable = any(stage.unavailable for stage in stages)
    return PageFilesOut(
        stages=stages,
        reference=current_request_id() if unavailable else None,
        updates=await _updates(db, project, visible),
    )


# -- an office on the bucket (A50): the same page, from the file tables -------------


def _bucket_card(
    request: Request, project: Project, shown: listing.ShownFile, now: datetime
) -> FileOut:
    """As `_document`: the current version, with the older ones under it."""

    def one(version: FileVersion, name: str) -> FileOut:
        return FileOut(
            key=_new_key(request, project, {"b": str(version.id)}),
            name=name,
            kind=_kind_of(version.content_type),
            size=version.size,
            modified_at=version.created_at,
        )

    current = shown.current
    card = one(current, shown.name)
    card.hidden = shown.file.hidden_at is not None
    if current.number >= 2:  # a first version is never numbered (A25)
        card.version = current.number
        card.updated = current.created_at > now - timedelta(days=versions.UPDATED_DAYS)
    for version in shown.versions[1:]:
        older = one(version, listing.full_name(shown.file, version.number))
        older.version = version.number
        card.older.append(older)
    return card


def _bucket_entry(request: Request, project: Project, entry, now: datetime) -> FileOut:
    """As `_entry`: a file's card, or a comparison's under its title."""
    if isinstance(entry, listing.ShownFile):
        return _bucket_card(request, project, entry, now)
    card = _bucket_card(request, project, entry.before, now)
    after = _bucket_card(request, project, entry.after, now)
    card.comparison = ComparisonOut(
        after=after,
        before_label=entry.comparison.before_label,
        after_label=entry.comparison.after_label,
        before_name=card.name,
        after_name=after.name,
    )
    card.name = entry.comparison.title
    card.modified_at = max(card.modified_at, after.modified_at)
    card.updated = card.updated or after.updated
    card.hidden = card.hidden or after.hidden
    return card


async def _bucket_page(
    request: Request, db: AsyncSession, project: Project, talk, staff: CurrentStaff | None
) -> PageFilesOut:
    stage_ids = list(
        await db.scalars(
            select(ProjectStage.id)
            .where(ProjectStage.project_id == project.id)
            .order_by(ProjectStage.position)
        )
    )
    found = await listing.stage_files(db, project.id, stage_ids, staff is not None)
    now = datetime.now(UTC)
    visible: dict = {}
    stages = []
    for position, stage_id in enumerate(stage_ids, start=1):
        shown = StageFilesOut(position=position, groups=[])
        shown.comments = [comment_out(c, staff) for c in talk.by_stage.get(stage_id, [])]
        for group in found[stage_id]:
            if not group.entries and staff is None:
                continue  # an empty section: only staff see it
            cards = []
            for entry in group.entries:
                pair = isinstance(entry, listing.ShownPair)
                sides = (entry.before, entry.after) if pair else (entry,)
                said = []
                for side in sides:
                    for version in side.versions:
                        identity = listing.identity(version)
                        said.append(identity)
                        if pair:  # one entry under its title, as one card
                            about = (
                                position,
                                entry.comparison.title,
                                None,
                                str(entry.comparison.id),
                            )
                        else:
                            number = version.number if side.current.number >= 2 else None
                            about = (position, side.name, number, None)
                        if side.file.hidden_at is None:  # "Atualizações" is the client's
                            visible[identity] = about
                card = _bucket_entry(request, project, entry, now)
                card.comments = [comment_out(c, staff) for c in talk.of_items(said)]
                cards.append(card)
            shown.groups.append(
                GroupOut(folder=group.section.name if group.section else None, files=cards)
            )
        stages.append(shown)
    return PageFilesOut(stages=stages, updates=await _updates(db, project, visible))


async def _bucket_file(
    request: Request,
    db: AsyncSession,
    project: Project,
    key: str,
    inline: bool,
    staff: CurrentStaff | None,
) -> Response:
    """Sends the browser to a link that opens this one version for a few minutes.
    The bytes never pass through the app (plan section 15, "Downloads")."""
    try:
        version_id = uuid.UUID(read_key(request, project, key).get("b", ""))
    except ValueError:  # a key from before the switch: the page lists again
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND) from None
    found = await listing.shown_version(db, project.id, version_id, staff is not None)
    if found is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # archived, hidden or removed since
    file, version = found
    # Only what a browser shows safely opens in it; anything else downloads.
    shown_inline = inline and _kind_of(version.content_type) is not FileKind.OTHER
    disposition = _disposition(listing.full_name(file, version.number), shown_inline)
    object_key, size = version.object_key, version.size
    await db.close()  # signing asks Google: hold no connection meanwhile
    try:
        bucket = await files_bucket(request.app)
        link = await bucket.download_link(object_key, disposition)
    except StorageError as error:
        raise _storage_failure(error, project, "link") from None
    source = "preview" if shown_inline else "project_download"
    link_given(request, project, size, source, staff=staff is not None)
    # Never kept: the link stops working within minutes, and access may change.
    return RedirectResponse(link, status_code=302, headers={**PAGE_HEADERS, **NO_STORE})


async def _bucket_thumb(
    request: Request, db: AsyncSession, project: Project, key: str, staff: bool
) -> Response:
    """Sends the browser to the version's small image, made now if nobody asked
    before; 404 for a file without one, which keeps its icon."""
    try:
        version_id = uuid.UUID(read_key(request, project, key).get("b", ""))
    except ValueError:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND) from None
    found = await listing.shown_version(db, project.id, version_id, staff)
    if found is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    version = found[1]
    source = Source(
        version.tenant_id, version.id, version.object_key, version.size, version.content_type
    )
    await db.commit()  # hold no connection while it is drawn
    try:
        bucket = await files_bucket(request.app)
        there, sha256 = await request.app.state.thumbnails.ensure(bucket, source)
        if not there:
            return Response(status_code=404, headers={**PAGE_HEADERS, **NO_STORE})
        link = await bucket.download_link(
            thumbnail_key(source.tenant_id, source.version_id, THUMB_SIZE), "inline"
        )
    except StorageError as error:
        raise _storage_failure(error, project, "preview") from None
    if sha256 is not None:  # the file was just read whole: an upload's, noted now
        await db.execute(
            update(FileVersion)
            .where(FileVersion.id == source.version_id, FileVersion.sha256.is_(None))
            .values(sha256=sha256)
        )
        await db.commit()
    return RedirectResponse(link, status_code=302, headers={**PAGE_HEADERS, **NO_STORE})


@router.get("/api/local-objects/{token}", include_in_schema=False)
async def local_object(request: Request, token: str) -> Response:
    """The bucket's part, on this machine only: the token, like a signed link,
    is what allows the download."""
    settings = request.app.state.settings
    if settings.deployed:
        return Response(status_code=404)  # never a way to the server's disk
    objects = local_objects(settings)
    found = objects.opened(token)
    if found is None or not objects.path(found[0]).is_file():
        return Response(status_code=404)
    key, disposition = found
    return FileResponse(
        objects.path(key),
        media_type=objects.content_type(key),
        headers={
            **NO_STORE,
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/api/local-objects/{token}", status_code=201, include_in_schema=False)
async def receive_local_object(request: Request, token: str) -> Response:
    """The bucket's part, on this machine only: takes an upload whole."""
    settings = request.app.state.settings
    if settings.deployed:
        return Response(status_code=404)
    objects = local_objects(settings)
    expected = objects.expected(token)
    if expected is None:
        return Response(status_code=404)
    key, size, kind = expected
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > size:
            return Response(status_code=413)
    if len(data) != size:
        return Response(status_code=400)
    try:
        objects.write(key, bytes(data), kind)
    except FileExistsError:
        return Response(status_code=412)  # a key is written once, as in the bucket
    return Response(status_code=201)


UPDATES_SHOWN = 30
UPDATES_DAYS = 180


async def _updates(db: AsyncSession, project: Project, visible: dict) -> list[UpdateOut]:
    """The latest changes the client can see now. A file appears only while the
    page shows it, under its current name and stage; one taken down, or in a stage
    that couldn't be read just now, is left out. A note or a stage advance points at
    where its stage is now, and is left out if the stage was removed. Like the
    panel, only a stage's latest note, the latest advance that still holds and the
    latest meeting change count, so repeated edits never crowd out older news. The
    office's comments (A49) count once per stage or file."""
    since = datetime.now(UTC) - timedelta(days=UPDATES_DAYS)
    stages = (
        await db.execute(
            select(
                ProjectStage.id,
                ProjectStage.position,
                ProjectStage.notes,
                ProjectStage.completed_at,
            ).where(ProjectStage.project_id == project.id)
        )
    ).all()
    positions = {stage.id: stage.position for stage in stages}
    with_notes = {stage.id for stage in stages if stage.notes}
    completed = {stage.id for stage in stages if stage.completed_at is not None}
    events = await db.stream_scalars(
        select(ProjectEvent)
        .where(ProjectEvent.project_id == project.id, ProjectEvent.occurred_at >= since)
        .order_by(ProjectEvent.occurred_at.desc())
    )
    said = await office_said(db, project.id)
    updates = []
    counted = set()  # the notes, advance and meeting already listed
    async for event in events:  # until 30 survive the filtering, however many it takes
        # `compared`: the folder of the comparison a file is in (A46), if it is in one.
        position, name, version, compared = event.stage_position, None, None, None
        commented = event.kind is EventKind.OFFICE_COMMENTED
        if commented and not still_said(said, event):
            continue  # its comment was removed since
        if event.kind is EventKind.FILE_PUBLISHED or (commented and event.item_id is not None):
            if event.item_id not in visible:
                continue
            position, name, version, compared = visible[event.item_id]
            if commented:
                version = None  # on the document, not one of its versions
        elif event.stage_id is not None:
            if event.stage_id not in positions:
                continue  # its stage was removed
            position = positions[event.stage_id]
        if event.kind is EventKind.NOTE_CHANGED:
            if event.stage_id is not None and event.stage_id not in with_notes:
                continue  # removed since: the panel shows a note as it is now
            once = ("note", event.stage_id or position)  # older events: by position
        elif event.kind in (EventKind.STAGE_COMPLETED, EventKind.STAGE_REOPENED):
            if (event.stage_id in completed) != (event.kind is EventKind.STAGE_COMPLETED):
                continue  # reopened, or completed again, since
            once = ("progress", event.stage_id)
        elif event.kind is EventKind.STAGE_ADVANCED:
            continue  # the old progress (before 0032): no current stage now to hold it
        elif event.kind is EventKind.PROJECT_COMPLETED:
            if project.status is not ProjectStatus.COMPLETED:
                continue
            once = "completed"
        elif commented:
            # A stage's, or a card's: all its versions, and a comparison's two
            # sides, by its name in its folder.
            once = ("comment", event.stage_id, position, compared, name)
        elif event.kind is not EventKind.FILE_PUBLISHED:
            once = "meeting"  # the latest change says what the meeting is now
        elif compared:
            once = ("comparison", compared, name)  # its two images are one entry, as one card
        else:
            once = None
        if once is not None:
            if once in counted:
                continue
            counted.add(once)
        if event.kind is EventKind.MEETING_CLEARED:
            name = event.title
        updates.append(
            UpdateOut(
                id=event.id,
                kind=event.kind,
                occurred_at=event.occurred_at,
                stage_position=position,
                name=name,
                version=version,
                comparison=True if compared else None,
            )
        )
        if len(updates) == UPDATES_SHOWN:
            break
    await events.close()
    return updates


async def _item(request: Request, db: AsyncSession, project: Project, key: str):
    """The storage and the item a key names, if it was issued for this project's
    current access."""
    storage, item, _found = await _item_at(request, db, project, key)
    return storage, item


def read_key(request: Request, project: Project, key: str) -> dict:
    """What a file key says, if this page issued it for the project's current
    access and it hasn't expired; else "not found"."""
    found = open_key(request, KEY_PURPOSE, key)
    if found.get("p") != str(project.id) or found.get("v") != project.access_version:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    return found


def open_key(request: Request, purpose: str, key: str) -> dict:
    try:
        found = json.loads(keys.decrypt(request.app.state.settings.app_secret, purpose, key))
    except (keys.BadToken, ValueError):
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND) from None
    if not isinstance(found, dict) or found.get("exp", 0) < time.time():
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # the page lists again on every visit
    return found


async def _item_at(request: Request, db: AsyncSession, project: Project, key: str):
    """As `_item`, with what the key says: its stage ("s") and folder ("f")."""
    found = read_key(request, project, key)
    storage = await _storage(request, db)
    if storage is None:
        raise ApiError(404, ErrorCode.FILE_NOT_FOUND)
    try:
        if not await _still_listed(db, storage, project, found):
            raise ApiError(404, ErrorCode.FILE_NOT_FOUND)  # moved, hidden or removed
        return storage, await storage.get(found["i"]), found
    except StorageError as error:
        raise _storage_failure(error, project, "open") from None


def _storage_failure(error: StorageError, project: Project, operation: str) -> ApiError:
    """Gone is "not found"; Drive down or throttled is a failure to report: logged
    at ERROR with the office and operation, answered with the support code."""
    if error.problem in (StorageProblem.NOT_FOUND, StorageProblem.NO_ACCESS):
        return ApiError(404, ErrorCode.FILE_NOT_FOUND)
    log.error(
        "files: %s failed for %s/%s: %s %s",
        operation,
        project.tenant_id,
        project.id,
        error.problem,
        error.detail,
    )
    return ApiError(503, ErrorCode.FILES_UNAVAILABLE)


async def _still_listed(db: AsyncSession, storage, project: Project, found: dict) -> bool:
    """The item is still where the page would list it (A05, plan section 6): in
    the stage's folder, or in a visible subfolder of it, and still shown."""
    stage_folder = await db.scalar(
        select(ProjectStage.folder_id).where(
            ProjectStage.project_id == project.id, ProjectStage.position == found.get("s")
        )
    )
    folder = found.get("f")
    if stage_folder is None or folder is None:
        return False
    if stage_folder not in await _in_project(storage, project):
        return False
    if folder != stage_folder:
        siblings = await _list(storage, stage_folder)
        if not any(i.id == folder and i.is_folder and not _hidden(i) for i in siblings):
            return False
    return any(i.id == found.get("i") and _showable(i) for i in await _list(storage, folder))


def _disposition(name: str, inline: bool) -> str:
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "'")
    how = "inline" if inline else "attachment"
    return f"{how}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


def _failure_page(
    tenant: CurrentTenant, slug: str, code: ErrorCode, status: int, back: str | None = None
) -> Response:
    """What the browser shows when a file link fails: the reason in the office's
    language, the support code for a failure, and the way back (the project's
    page, or `back`); never the API's answer. (The page's links open this address
    directly.)"""
    texts = _TEXTS[tenant.locale]
    lines = [texts["errors"][code.value]]
    if status >= 500:
        lines.append(texts["errors"]["reference"].replace("{{id}}", current_request_id()))
    body = "".join(f"<p>{html.escape(line)}</p>" for line in lines)
    label = html.escape(texts["page"]["backToShare" if back else "backToProject"])
    href = html.escape(back or f"/{quote(slug)}", quote=True)
    return HTMLResponse(
        f'<!doctype html><html lang="{tenant.locale.value}"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(lines[0])}</title>"
        '<body style="font: 16px/1.5 system-ui, sans-serif; max-width: 32rem; margin: 15vh auto;'
        f' padding: 0 16px">{body}<p><a href="{href}">{label}</a></p>',
        status_code=status,
        headers={
            **PAGE_HEADERS,
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )


@router.get("/api/pages/{slug}/files/{key}", include_in_schema=False)
async def page_file(
    request: Request,
    slug: str,
    key: str,
    inline: bool = False,
    staff: CurrentStaff | None = Depends(optional_staff),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    try:
        project = await _readable(db, slug, staff, request)
        if tenant.file_store is FileStore.BUCKET:
            return await _bucket_file(request, db, project, key, inline, staff)
        storage, item = await _item(request, db, project, key)
        try:
            part = byte_range(request, item)
        except RangeNotSatisfiable:
            return not_satisfiable(item)
        try:
            download = await storage.download(item, part)
        except StorageError as error:
            raise _storage_failure(error, project, "download") from None
    except ApiError as error:
        if error.code is ErrorCode.FILES_UNAVAILABLE:
            return _failure_page(tenant, slug, error.code, 503)  # "try again", with the code
        return _failure_page(tenant, slug, ErrorCode.FILE_NOT_FOUND, 404)
    # Everything is checked: let the database connection go before the bytes
    # flow, so slow downloads never hold the small pool (plan section 15).
    await db.close()
    return streamed(
        project, item, download, inline, request=request, part=part, staff=staff is not None
    )


class RangeNotSatisfiable(Exception):
    """The range asked for starts past the file's end (answered 416)."""


def etag(item: StorageItem) -> str:
    """The file's version as a strong validator: its id, last change, size and
    checksum (Drive's MD5, where it has one). A resumed download asks for the rest
    only if this still matches (If-Range), so two versions of a file are never
    stitched together."""
    seen = f"{item.id}\n{item.modified_at.isoformat()}\n{item.size}\n{item.checksum}"
    return '"' + hashlib.sha256(seen.encode()).hexdigest()[:32] + '"'


def byte_range(request: Request, item: StorageItem) -> tuple[int, int] | None:
    """The one byte range the request asks for (`bytes=first-last`, `first-` or
    `-suffix`), clipped to the file; None for the whole file: no Range, several,
    one we don't read, a native export (no size), or an If-Range that no longer
    matches (RFC 9110 section 14). Past the end: RangeNotSatisfiable."""
    header, size = request.headers.get("range"), item.size
    if not header or size is None or item.is_native:
        return None
    if_range = request.headers.get("if-range")
    if if_range is not None and if_range != etag(item):
        return None  # changed since the first part (or a date): the whole file again
    match = re.fullmatch(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", header)
    if not match or match.groups() == ("", ""):
        return None
    first, last = match.groups()
    if first == "":  # the last N bytes
        if int(last) == 0 or size == 0:  # no bytes to send
            raise RangeNotSatisfiable
        return max(size - int(last), 0), size - 1
    if last and int(last) < int(first):
        return None  # reversed: unreadable, so the whole file (and a share counts all of it)
    if int(first) >= size:
        raise RangeNotSatisfiable
    return int(first), min(int(last), size - 1) if last else size - 1


def not_satisfiable(item: StorageItem) -> Response:
    return Response(
        status_code=416,
        headers={**PAGE_HEADERS, **NO_STORE, "Content-Range": f"bytes */{item.size}"},
    )


def streamed(
    project: Project,
    item: StorageItem,
    download,
    inline: bool,
    *,
    request=None,
    source=None,
    staff: bool = False,
    part: tuple[int, int] | None = None,
) -> StreamingResponse:
    """A checked file's bytes, as they come from Drive; never run on the office's
    address. `part`: the byte range asked for and downloaded (206)."""
    kind = _kind(item)
    shown_inline = inline and kind in (FileKind.IMAGE, FileKind.PDF)
    name = shown_name(item)  # Drive's, with its version: "Planta v3.pdf"
    headers = {
        **PAGE_HEADERS,
        **NO_STORE,
        "Content-Disposition": _disposition(name, shown_inline),
        "X-Content-Type-Options": "nosniff",
        # Nothing in a file may run on the office's address. A PDF keeps the
        # browser's own viewer, which a sandbox would block.
        "Content-Security-Policy": "default-src 'none'"
        + ("" if kind is FileKind.PDF and shown_inline else "; sandbox"),
    }
    if download.size is not None:
        headers["Content-Length"] = str(download.size)
    # Ranges for files of known size: a PDF opens at any page, a broken download
    # resumes (plan section 15). A native document's export has no size.
    rangeable = item.size is not None and not item.is_native
    headers["Accept-Ranges"] = "bytes" if rangeable else "none"
    if rangeable:
        headers["ETag"] = etag(item)
    if part is not None:
        headers["Content-Range"] = f"bytes {part[0]}-{part[1]}/{item.size}"
    media_type = download.media_type if shown_inline else "application/octet-stream"

    async def body():
        try:
            async for chunk in download.chunks:
                yield chunk
        except StorageError as error:  # Drive gave up partway: the client sees a cut download
            log.error(
                "files: download broke off for %s/%s, item %s: %s %s",
                project.tenant_id,
                project.id,
                item.id,
                error.problem,
                error.detail,
            )
            raise
        finally:
            await download.aclose()

    return StreamingResponse(
        measured(
            request,
            project,
            body(),
            source or ("preview" if shown_inline else "project_download"),
            staff=staff,
        )
        if request is not None
        else body(),
        media_type=media_type,
        headers=headers,
        status_code=206 if part is not None else 200,
    )


@router.get("/api/pages/{slug}/files/{key}/thumb", include_in_schema=False)
async def page_file_thumb(
    request: Request,
    slug: str,
    key: str,
    staff: CurrentStaff | None = Depends(optional_staff),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    try:
        project = await _readable(db, slug, staff, request)
        if tenant.file_store is FileStore.BUCKET:
            return await _bucket_thumb(request, db, project, key, staff is not None)
        storage, item = await _item(request, db, project, key)
        try:
            small = await storage.thumbnail(item, THUMB_SIZE)
        except StorageError as error:
            raise _storage_failure(error, project, "preview") from None
    except ApiError as error:
        if error.code is ErrorCode.FILES_UNAVAILABLE:
            raise
        return Response(status_code=404, headers=PAGE_HEADERS)
    kind = image_type(small) if small is not None else None
    if kind is None or kind not in INLINE_IMAGES:  # none here (local folders), or odd bytes
        return Response(status_code=404, headers=PAGE_HEADERS)
    return Response(
        small,
        media_type=kind,
        headers={
            **PAGE_HEADERS,
            **NO_STORE,
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )
