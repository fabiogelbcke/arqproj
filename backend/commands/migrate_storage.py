"""Moving a tenant's files from Drive to Unio's bucket (A50, plan section 15, phase 2).

`uv run python -m backend.commands.migrate_storage <tenant> --dry-run` walks the
tenant's Drive and reports what the move would make, writing nothing anywhere:
the files, their versions, sections, before-and-after pairs, covers, logos and
portfolio media, what would be renamed to fit the new rules, and what would not
be copied and why. `--copy` then makes it real (`storage_copy`): the rows, and
each version's bytes in the bucket, checked; it can be run again and again.

The names become rows by the page's own rules: what a stage shows is
`stage_groups` (the page's listing), versions are `versions.group`, pairs are
`comparisons.pair`. What the page shows nobody, "Ocultar do cliente" in
`_arquivados` or a leading `_` (before 21 Nov 2026), is kept too, archived and
hidden, since nothing may be lost.

Read-only on Drive. Reads the database as the owner login, as every admin
command (`make migrate-storage TENANT=alinea ENV=staging`), scoped to the tenant.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from enum import StrEnum

import httpx2
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.commands.storage_copy import copy_tenant
from backend.db.isolation import scope_to_tenant
from backend.documents import comparisons, versions
from backend.files.models import (
    COMPARISON_TITLE_MAX,
    FILE_NAME_MAX,
    LABEL_MAX,
    SECTION_NAME_MAX,
    FilePurpose,
)
from backend.office.models import OfficeProfile
from backend.portfolio.models import Portfolio, PortfolioPhoto, PortfolioVideo
from backend.projects.models import Project, ProjectStage
from backend.settings import Settings
from backend.storage.base import StorageError, StorageItem, StorageProblem
from backend.storage.connections import storage_for
from backend.storage.google import GoogleDriveStorage, ServerIdentity
from backend.storage.models import StorageConnection
from backend.storage.objects import ObjectStore
from backend.tenancy.models import FileStore, Tenant
from backend.web.covers import COVER_FOLDER
from backend.web.page_files import INLINE_IMAGES, stage_groups
from backend.web.page_uploads import ARCHIVE_FOLDER

PROJECT_METADATA = "_project"  # the old app's project files: their data is in the database


class SkipReason(StrEnum):
    """Why something found in Drive would not be copied."""

    GOOGLE_FORMAT = "google_format"  # a Doc, Sheet or Slides made in Drive: nothing converted
    SHORTCUT = "shortcut"
    DEEPER_FOLDER = "deeper_folder"  # sections are one level; a folder inside one is flagged
    PROJECT_METADATA = "project_metadata"
    OUTSIDE_STAGES = "outside_stages"  # in a project's folder, but in none of its stages
    # A stage's folder no longer in its project's (moved or deleted in Drive):
    # the page doesn't show it either (page_files' check), nor is it copied.
    OUTSIDE_PROJECT = "outside_project"
    UNREADABLE = "unreadable"  # Drive refused or failed to list it
    # A cover, logo or portfolio file that also sits in a stage's folder: the
    # tables give a Drive file one place, and the stage keeps it.
    ELSEWHERE = "elsewhere"


@dataclass
class PlannedSection:
    project_id: uuid.UUID
    stage_id: uuid.UUID
    name: str
    position: int
    hidden: bool
    folder_id: str
    renamed_from: str | None = None
    where: str = ""  # the project and stage, for the report


@dataclass
class PlannedVersion:
    number: int
    item: StorageItem


@dataclass
class PlannedFile:
    purpose: FilePurpose
    name: str
    extension: str
    versions: list[PlannedVersion]
    project_id: uuid.UUID | None = None
    stage_id: uuid.UUID | None = None
    section: PlannedSection | None = None
    hidden: bool = False
    archived: bool = False
    renamed_from: str | None = None
    where: str = ""  # the project, stage and section, for the report

    @property
    def size(self) -> int:
        return sum(v.item.size or 0 for v in self.versions)

    @property
    def shown(self) -> str:
        return f"{self.name}.{self.extension}" if self.extension else self.name


@dataclass
class PlannedPair:
    before: PlannedFile
    after: PlannedFile
    title: str
    before_label: str | None
    after_label: str | None


@dataclass
class Skipped:
    where: str
    name: str
    reason: SkipReason


@dataclass
class Plan:
    sections: list[PlannedSection] = field(default_factory=list)
    files: list[PlannedFile] = field(default_factory=list)
    pairs: list[PlannedPair] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    # Where each project's files are, for the report: project id → name.
    projects: dict[uuid.UUID, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)  # a reference with no file found
    # Shown files of one document that claim the same version, by place: each
    # becomes a file of its own, which nothing joins again once the office switched.
    clashes: list[tuple[str, list[str]]] = field(default_factory=list)
    # The stages read whole, subfolders included, and those that show nothing as
    # their folder is no longer in the project's: what an earlier run copied there
    # and Drive no longer has is put away. One not read whole is left as it was.
    stages: list[uuid.UUID] = field(default_factory=list)
    # The same for covers (by project), logos and portfolio media.
    flat: set[tuple[FilePurpose, uuid.UUID | None]] = field(default_factory=set)

    @property
    def unread(self) -> bool:
        return any(s.reason is SkipReason.UNREADABLE for s in self.skipped)


# -- what the database knows about the tenant --------------------------------------


@dataclass
class StageSource:
    stage_id: uuid.UUID
    title: str
    folder_id: str | None


@dataclass
class ProjectSource:
    project_id: uuid.UUID
    name: str
    folder_id: str | None
    cover_folder_id: str | None
    cover_file_id: str | None
    stages: list[StageSource]


@dataclass
class TenantSource:
    projects: list[ProjectSource]
    brand_folder_id: str | None = None
    logo_ids: set[str] = field(default_factory=set)
    portfolio_folder_id: str | None = None
    portfolio_ids: set[str] = field(default_factory=set)


async def load_tenant(db, tenant_id: uuid.UUID) -> TenantSource:
    """The tenant's projects, stages, covers, logos and portfolio. Each query names
    the tenant, besides row-level security: the owner login commands use is a
    superuser locally, which security does not bind."""
    stages: dict[uuid.UUID, list[StageSource]] = defaultdict(list)
    rows = await db.execute(
        select(ProjectStage)
        .where(ProjectStage.tenant_id == tenant_id)
        .order_by(ProjectStage.project_id, ProjectStage.position)
    )
    for stage in rows.scalars():
        title = stage.title or stage.builtin_key or f"Etapa {stage.position}"
        stages[stage.project_id].append(StageSource(stage.id, title, stage.folder_id))
    projects = [
        ProjectSource(p.id, p.name, p.folder_id, p.cover_folder_id, p.cover_file_id, stages[p.id])
        for p in (
            await db.execute(
                select(Project).where(Project.tenant_id == tenant_id).order_by(Project.created_at)
            )
        ).scalars()
    ]
    tenant = TenantSource(projects)
    profile = await db.scalar(select(OfficeProfile).where(OfficeProfile.tenant_id == tenant_id))
    if profile is not None:
        tenant.brand_folder_id = profile.brand_folder_id
        tenant.logo_ids = {
            i
            for i in (profile.logo_file_id, profile.logo_png_file_id, profile.logo_dark_file_id)
            if i
        }
    portfolio = await db.scalar(select(Portfolio).where(Portfolio.tenant_id == tenant_id))
    if portfolio is not None:
        tenant.portfolio_folder_id = portfolio.folder_id
        tenant.portfolio_ids = set(
            await db.scalars(
                select(PortfolioPhoto.file_id).where(PortfolioPhoto.tenant_id == tenant_id)
            )
        )
        for video in await db.scalars(
            select(PortfolioVideo).where(PortfolioVideo.tenant_id == tenant_id)
        ):
            tenant.portfolio_ids |= {video.file_id, video.poster_file_id}
    return tenant


# -- the walk ----------------------------------------------------------------------


async def plan_tenant(storage, tenant: TenantSource) -> Plan:
    plan = Plan()
    for project in tenant.projects:
        plan.projects[project.project_id] = project.name
        await _plan_project(storage, plan, project)
    await _plan_flat(
        storage, plan, FilePurpose.LOGO, "Marca", tenant.brand_folder_id, tenant.logo_ids
    )
    await _plan_flat(
        storage,
        plan,
        FilePurpose.PORTFOLIO,
        "Portfólio",
        tenant.portfolio_folder_id,
        tenant.portfolio_ids,
    )
    _one_place_each(plan)
    return plan


def _one_place_each(plan: Plan) -> None:
    """A Drive file is planned once: a cover dragged into a stage's folder is the
    stage's, as the page shows it there, and is reported as a cover left out."""
    seen: set[str] = set()
    kept: dict[int, PlannedFile] = {}
    for file in sorted(plan.files, key=lambda f: f.purpose is not FilePurpose.PROJECT):
        ids = {v.item.identity for v in file.versions}
        if ids & seen:
            plan.skipped.append(Skipped(file.where, file.shown, SkipReason.ELSEWHERE))
        else:
            seen |= ids
            kept[id(file)] = file
    plan.files = [f for f in plan.files if id(f) in kept]


async def _list(storage, plan: Plan, folder: str, where: str) -> list[StorageItem] | None:
    try:
        return await storage.list_folder(folder)
    except StorageError:
        plan.skipped.append(Skipped(where, "", SkipReason.UNREADABLE))
        return None


async def _plan_project(storage, plan: Plan, project: ProjectSource) -> None:
    stage_folders = {s.folder_id for s in project.stages if s.folder_id}
    cover_folder = project.cover_folder_id
    # The folders in the project's folder, as the page reads them: a stage's
    # folder elsewhere isn't shown. None: the project's folder couldn't be read.
    children: set[str] | None = set()
    if project.folder_id:
        listed = await _list(storage, plan, project.folder_id, project.name)
        children = None if listed is None else set()
        for item in listed or []:
            children.add(item.id)
            if item.is_folder and item.name == COVER_FOLDER and cover_folder is None:
                cover_folder = item.id  # the folder covers.py makes, its id not kept
            if item.id in stage_folders or item.id == cover_folder:
                continue
            reason = (
                SkipReason.PROJECT_METADATA
                if item.name.startswith(PROJECT_METADATA)
                else SkipReason.OUTSIDE_STAGES
            )
            plan.skipped.append(Skipped(project.name, item.name, reason))
    for stage in project.stages:
        if not stage.folder_id:
            if children is not None:
                plan.stages.append(stage.stage_id)  # shows nothing
            continue
        if children is None:
            plan.skipped.append(Skipped(project.name, stage.title, SkipReason.UNREADABLE))
        elif stage.folder_id in children:
            await _plan_stage(storage, plan, project, stage)
        else:
            plan.skipped.append(Skipped(project.name, stage.title, SkipReason.OUTSIDE_PROJECT))
            plan.stages.append(stage.stage_id)  # shows nothing
    await _plan_flat(
        storage,
        plan,
        FilePurpose.COVER,
        f"{project.name} / capa",
        cover_folder,
        {project.cover_file_id} if project.cover_file_id else set(),
        project_id=project.project_id,
    )


async def _plan_stage(storage, plan: Plan, project: ProjectSource, stage: StageSource) -> None:
    where = f"{project.name} / {stage.title}"
    place = {"project_id": project.project_id, "stage_id": stage.stage_id}
    try:
        groups = await stage_groups(storage, stage.folder_id, empty=True)
    except StorageError:
        plan.skipped.append(Skipped(where, "", SkipReason.UNREADABLE))
        return
    items = await _list(storage, plan, stage.folder_id, where)
    if items is None:  # reported unreadable: the stage is left as it is
        return
    sections: list[PlannedSection] = []

    def new_section(folder: StorageItem, name: str, hidden: bool) -> PlannedSection:
        section = PlannedSection(
            project.project_id,
            stage.stage_id,
            name,
            len(sections) + 1,
            hidden,
            folder.id,
            where=where,
        )
        sections.append(section)
        return section

    # What the page shows: its own listing, so the move keeps exactly that visible.
    whole = True
    by_folder = {item.id: item for item in items if item.is_folder}
    for group, folder, files in groups:
        section = None if group is None else new_section(by_folder[folder], group, False)
        _plan_documents(plan, files, where, section=section, **place)
        if section is not None:
            whole &= await _plan_hidden_in(storage, plan, folder, where, section, place)
    # What it shows nobody, kept archived and hidden; what can't be copied, reported.
    _plan_underscored(plan, items, where, None, place)
    _report_unshowable(plan, items, where)
    for folder in (i for i in items if i.is_folder and i.name.startswith("_")):
        if folder.name == ARCHIVE_FOLDER:
            whole &= await _plan_archive(storage, plan, folder, where, None, place, new_section)
        else:  # a section hidden before 21 Nov 2026, renamed "_Plantas"
            section = new_section(folder, folder.name[1:] or folder.name, True)
            whole &= await _plan_section(storage, plan, folder, where, section, place)
    _settle_sections(sections)
    plan.sections.extend(sections)
    if whole:
        plan.stages.append(stage.stage_id)


async def _plan_section(storage, plan, folder, where, section, place) -> bool:
    """A hidden section: its files as they were, inside it. As the two below,
    says whether all of it could be read."""
    items = await _list(storage, plan, folder.id, f"{where} / {folder.name}")
    if items is None:
        return False
    shown = [i for i in items if not i.is_folder and not i.name.startswith("_")]
    _plan_documents(plan, shown, where, section=section, **place)
    _plan_underscored(plan, items, where, section, place)
    return await _plan_hidden_in(storage, plan, folder.id, where, section, place, items)


async def _plan_hidden_in(storage, plan, folder_id, where, section, place, items=None) -> bool:
    """Inside a section: its `_arquivados`, its `_` files, and any deeper folder,
    flagged rather than flattened."""
    inner = f"{where} / {section.name}"
    if items is None:
        items = await _list(storage, plan, folder_id, inner)
        if items is None:
            return False
        _plan_underscored(plan, items, where, section, place)
        _report_unshowable(plan, items, inner)
    whole = True
    for folder in (i for i in items if i.is_folder):
        if folder.name == ARCHIVE_FOLDER:
            whole &= await _plan_archive(storage, plan, folder, where, section, place, None)
        else:
            plan.skipped.append(Skipped(inner, folder.name, SkipReason.DEEPER_FOLDER))
    return whole


async def _plan_archive(storage, plan, folder, where, section, place, new_section) -> bool:
    """An `_arquivados`: its files archived; in a stage's, its folders are the
    sections hidden with "Ocultar seção"."""
    inner = f"{where} / {ARCHIVE_FOLDER}"
    items = await _list(storage, plan, folder.id, inner)
    if items is None:
        return False
    whole = True
    files = [dataclasses.replace(i, name=i.name.removeprefix("_")) for i in items]
    _plan_documents(plan, files, where, section=section, archived=True, **place)
    for sub in (i for i in items if i.is_folder):
        if new_section is None:
            plan.skipped.append(Skipped(inner, sub.name, SkipReason.DEEPER_FOLDER))
        else:
            hidden = new_section(sub, sub.name, True)
            whole &= await _plan_section(storage, plan, sub, where, hidden, place)
    return whole


def _plan_underscored(plan, items, where, section, place) -> None:
    """Files hidden before 21 Nov 2026 by a leading `_` where they were (the old
    app's `_project` files aside)."""
    hidden = []
    for item in items:
        if item.is_folder or not item.name.startswith("_") or len(item.name) < 2:
            continue
        if item.name.startswith(PROJECT_METADATA):
            plan.skipped.append(Skipped(where, item.name, SkipReason.PROJECT_METADATA))
        else:
            hidden.append(dataclasses.replace(item, name=item.name[1:]))
    _plan_documents(plan, hidden, where, section=section, archived=True, **place)


def _report_unshowable(plan, items, where) -> None:
    """What the page's listing leaves out and isn't hidden: shortcuts, and Google
    formats with no PDF (those with one are listed, and reported there)."""
    for item in items:
        if item.is_folder or item.name.startswith("_"):
            continue
        if item.is_shortcut:
            plan.skipped.append(Skipped(where, item.name, SkipReason.SHORTCUT))
        elif item.is_native and not item.exports_as_pdf:
            plan.skipped.append(Skipped(where, item.name, SkipReason.GOOGLE_FORMAT))


def _plan_documents(
    plan: Plan,
    items: list[StorageItem],
    where: str,
    *,
    project_id,
    stage_id,
    section: PlannedSection | None,
    archived: bool = False,
) -> None:
    """One folder's files: documents with their versions, then pairs among those
    shown (only images compare, as on the page)."""
    kept = []
    for item in items:
        if item.is_folder:
            continue
        if item.is_shortcut:
            plan.skipped.append(Skipped(where, item.name, SkipReason.SHORTCUT))
        elif item.is_native:
            plan.skipped.append(Skipped(where, item.name, SkipReason.GOOGLE_FORMAT))
        elif item.name.startswith(PROJECT_METADATA):
            plan.skipped.append(Skipped(where, item.name, SkipReason.PROJECT_METADATA))
        else:
            kept.append(item)
    documents = versions.group(kept)
    planned: dict[int, PlannedFile] = {}
    for document in documents:
        raw = _raw_name(document)
        name, extension, cut = _split(raw)
        file = PlannedFile(
            FilePurpose.PROJECT,
            name,
            extension,
            _versions_of(document),
            project_id=project_id,
            stage_id=stage_id,
            section=section,
            hidden=archived,
            archived=archived,
            where=f"{where} / {section.name}" if section else where,
            renamed_from=raw if cut else None,
        )
        planned[id(document)] = file
        plan.files.append(file)
    if archived:
        return
    clashing: dict[str, list[str]] = defaultdict(list)
    for document in documents:
        if document.clash:
            clashing[document.named.key].append(document.current.name)
    place = f"{where} / {section.name}" if section else where
    plan.clashes += [(place, sorted(names)) for names in clashing.values()]
    for entry in comparisons.pair(documents, lambda item: item.mime_type in INLINE_IMAGES):
        if isinstance(entry, comparisons.Comparison):
            plan.pairs.append(
                PlannedPair(
                    planned[id(entry.before)],
                    planned[id(entry.after)],
                    entry.title[:COMPARISON_TITLE_MAX],
                    _label(entry.before_label),
                    _label(entry.after_label),
                )
            )


async def _plan_flat(
    storage, plan, purpose, where, folder_id, current: set[str], project_id=None
) -> None:
    """Single files (covers, logos, portfolio media): those in use stay current,
    the others in their folder are archived. One in use but not in the folder (or
    with no folder kept) is fetched by its id; one not found is reported."""
    items = await _list(storage, plan, folder_id, where) if folder_id else []
    whole = items is not None
    found: set[str] = set()
    for item in items or []:
        if item.is_folder:
            plan.skipped.append(Skipped(where, item.name, SkipReason.DEEPER_FOLDER))
            continue
        in_use = bool({item.id, item.identity} & current)
        found |= {item.id, item.identity} & current
        _plan_single(plan, purpose, where, item, project_id, archived=not in_use)
    for item_id in sorted(current - found):
        try:
            item = await storage.get(item_id)
        except StorageError as error:
            if error.problem is StorageProblem.NOT_FOUND:
                plan.missing.append(f"{where}: {item_id}")
            else:  # it may well be there: nothing is concluded from this
                plan.skipped.append(Skipped(where, item_id, SkipReason.UNREADABLE))
                whole = False
            continue
        _plan_single(plan, purpose, where, item, project_id, archived=False)
    if whole:
        plan.flat.add((purpose, project_id))


def _plan_single(plan, purpose, where, item, project_id, archived) -> None:
    if item.is_shortcut or item.is_native:
        reason = SkipReason.SHORTCUT if item.is_shortcut else SkipReason.GOOGLE_FORMAT
        plan.skipped.append(Skipped(where, item.name, reason))
        return
    name, extension, cut = _split(item.name)
    plan.files.append(
        PlannedFile(
            purpose,
            name,
            extension,
            [PlannedVersion(1, item)],
            project_id=project_id,
            archived=archived,
            where=where,
            renamed_from=item.name if cut else None,
        )
    )


# -- names into rows -----------------------------------------------------------------


def _split(name: str) -> tuple[str, str, bool]:
    """Name and extension as `files` keeps them: the extension as the page reads
    it (versions), lowercase, if it fits the table's rule; else part of the name.
    The last value says whether the name had to be cut (or filled in) to fit."""
    named = versions.parse(name)
    stem = name[: len(name) - len(named.extension)] if named.extension else name
    extension = named.extension[1:].lower()
    if not (extension.isascii() and extension.isalnum()):
        stem, extension = name, ""
    fitted = _fit(stem, FILE_NAME_MAX, "Arquivo")
    return fitted, extension, fitted != stem.strip()


def _raw_name(document: versions.Document) -> str:
    if document.numbered and not document.clash:  # "Planta v3.pdf" is "Planta.pdf"
        return document.named.base + document.named.extension
    return versions.shown_name(document.current)


def _versions_of(document: versions.Document) -> list[PlannedVersion]:
    if document.numbered and not document.clash:
        return sorted(
            (PlannedVersion(n, item) for n, item in document.versions), key=lambda v: v.number
        )
    return [PlannedVersion(1, document.current)]  # a file on its own, whatever its name says


def _fit(text: str, limit: int, fallback: str) -> str:
    return text.strip()[:limit].strip() or fallback


def _label(label: str | None) -> str | None:
    return (_fit(label, LABEL_MAX, "") or None) if label else None


def _settle_sections(sections: list[PlannedSection]) -> None:
    """Names fit the table, and two shown sections of a stage never share one: the
    second becomes "Plantas (2)"."""
    taken: set[str] = set()
    for section in sections:
        fitted = _fit(section.name, SECTION_NAME_MAX, "Seção")
        if fitted != section.name.strip():
            section.renamed_from = section.name
        section.name = fitted
        if section.hidden:
            continue
        name = _free(section.name, taken, SECTION_NAME_MAX)
        if name != section.name:
            section.renamed_from = section.renamed_from or section.name
            section.name = name
        taken.add(name)


def settle_names(plan: Plan) -> None:
    """Two files of one name and extension never sit side by side among those not
    archived: the later one becomes "Planta (2)", and the report says so."""
    taken: dict[tuple, set[tuple[str, str]]] = defaultdict(set)
    for file in plan.files:
        if file.archived or file.stage_id is None:
            continue
        place = taken[(file.stage_id, id(file.section) if file.section else None)]
        names = {n for n, e in place if e == file.extension}
        name = _free(file.name, names, FILE_NAME_MAX)
        if name != file.name:
            file.renamed_from = file.renamed_from or file.shown
            file.name = name
        place.add((name, file.extension))


def _free(name: str, taken: set[str], limit: int) -> str:
    if name not in taken:
        return name
    number = 2
    while True:
        suffix = f" ({number})"
        candidate = name[: limit - len(suffix)].rstrip() + suffix
        if candidate not in taken:
            return candidate
        number += 1


# -- the report ---------------------------------------------------------------------


def report(plan: Plan, tenant: str, copying: bool = False) -> str:
    header = (
        f"Escritório {tenant}: o que vai para o armazenamento da Unio (a cópia segue abaixo)."
        if copying
        else f"Escritório {tenant}: o que a mudança de armazenamento faria (nada foi escrito)."
    )
    lines = [header, ""]
    by_project: dict[uuid.UUID | None, list[PlannedFile]] = defaultdict(list)
    for file in plan.files:
        by_project[file.project_id].append(file)
    for project_id, name in plan.projects.items():
        lines.append(_summary(name, by_project.get(project_id, []), plan, project_id))
    for purpose, title in ((FilePurpose.LOGO, "Marca"), (FilePurpose.PORTFOLIO, "Portfólio")):
        files = [f for f in by_project.get(None, []) if f.purpose is purpose]
        lines.append(_summary(title, files, plan, None))
    total = sum(f.size for f in plan.files)
    versions_count = sum(len(f.versions) for f in plan.files)
    lines += [
        "",
        f"Total: {len(plan.files)} arquivos, {versions_count} versões, {_mb(total)}.",
    ]
    renamed = [f for f in plan.files if f.renamed_from] + [
        s for s in plan.sections if s.renamed_from
    ]
    if renamed:
        lines += ["", "Renomeados para caber nas regras novas:"]
        for row in renamed:
            new = row.shown if isinstance(row, PlannedFile) else f"seção {row.name}"
            lines.append(f"  {row.where}: {row.renamed_from} → {new}")
    if plan.clashes:
        lines += [
            "",
            "Mesma versão em mais de um arquivo (vão separados, sem histórico em comum;",
            "renomeie no Drive e rode de novo antes da troca):",
        ]
        lines += [f"  {where}: {', '.join(names)}" for where, names in plan.clashes]
    if plan.skipped:
        lines += ["", "Não copiados:"]
        for skipped in plan.skipped:
            lines.append(f"  [{skipped.reason}] {skipped.where} / {skipped.name}".rstrip(" /"))
    if plan.missing:
        lines += ["", "Referências sem arquivo encontrado:"]
        lines += [f"  {m}" for m in plan.missing]
    return "\n".join(lines)


def _summary(name, files, plan, project_id) -> str:
    sections = [s for s in plan.sections if project_id and s.project_id == project_id]
    pairs = [p for p in plan.pairs if project_id and p.before.project_id == project_id]
    archived = sum(1 for f in files if f.archived)
    versions_count = sum(len(f.versions) for f in files)
    return (
        f"{name}: {len(files)} arquivos ({archived} arquivados), {versions_count} versões, "
        f"{_mb(sum(f.size for f in files))}, {len(sections)} seções, {len(pairs)} comparações"
    )


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


# -- the command --------------------------------------------------------------------


async def read_tenant(sessionmaker, slug: str, settings: Settings, google):
    """The tenant's file store and what the database knows of its files, scoped to
    the tenant (row-level security, and each query names it), so another tenant's
    rows never come in. Holds no transaction afterwards, while Drive is walked."""
    async with sessionmaker() as db:
        tenant_id = await db.scalar(select(Tenant.id).where(Tenant.slug == slug))
        if tenant_id is None:
            raise SystemExit(f"no tenant {slug!r}")
        # The tenant applies from the next transaction on (row-level security
        # hides every tenant's rows from one begun without it).
        await db.rollback()
        scope_to_tenant(db.sync_session, tenant_id)
        connection = await db.scalar(
            select(StorageConnection).where(StorageConnection.tenant_id == tenant_id)
        )
        if connection is None:
            raise SystemExit(f"tenant {slug!r} has no file store connected")
        storage = storage_for(connection, settings, google)
        tenant = await load_tenant(db, tenant_id)
        await db.rollback()
    return tenant_id, storage, tenant


async def refuse_if_switched(sessionmaker, slug: str) -> None:
    """The copy makes the tables say what Drive says. Once the tenant's pages read
    the tables, that would undo what its staff changed since."""
    async with sessionmaker() as db:
        store = await db.scalar(select(Tenant.file_store).where(Tenant.slug == slug))
    if store is not None and store != FileStore.DRIVE:
        raise SystemExit(f"tenant {slug!r} no longer keeps its files in Drive: nothing to copy")


async def run(slug: str, settings: Settings, copy: bool = False) -> None:
    """Prints the dry run's report; with `copy`, then the copy into the bucket and its
    report. The bucket is written as the person running this (their application
    default credentials), never over a key already written."""
    if copy and not settings.files_bucket:
        raise SystemExit("--copy needs FILES_BUCKET, the environment's bucket")
    # The owner login, as every admin command (`make ... ENV=staging` sets only it).
    engine = create_async_engine(settings.migration_database_url)
    try:
        async with httpx2.AsyncClient(timeout=60) as http:
            store = await ObjectStore.for_bucket(http, settings.files_bucket) if copy else None
            google = GoogleDriveStorage(ServerIdentity(), http)
            sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
            if copy:
                await refuse_if_switched(sessionmaker, slug)
            tenant_id, storage, tenant = await read_tenant(sessionmaker, slug, settings, google)
            plan = await plan_tenant(storage, tenant)
            settle_names(plan)
            print(report(plan, slug, copying=store is not None), flush=True)
            if store is not None:  # which may take long, or be cut short
                copied = await copy_tenant(plan, storage, store, sessionmaker, tenant_id)
                print("\n".join(copied.lines()), flush=True)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tenant", help="the tenant's slug")
    how = parser.add_mutually_exclusive_group(required=True)
    how.add_argument("--dry-run", action="store_true", help="walk and report, write nothing")
    how.add_argument(
        "--copy", action="store_true", help="copy into the bucket and write the tables"
    )
    args = parser.parse_args(argv)
    asyncio.run(run(args.tenant, Settings(), copy=args.copy))
    return 0


if __name__ == "__main__":
    sys.exit(main())
