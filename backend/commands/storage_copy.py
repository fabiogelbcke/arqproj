"""Moving a tenant's files to Unio's bucket: the copy (A50, plan section 15, phase 2).

Takes the dry run's plan (`migrate_storage`) and makes it real: the rows in
`file_sections`, `files`, `file_versions` and `file_comparisons`, and each
version's bytes in the bucket, streamed from Drive and checked (size, Drive's
MD5 against the bytes that went through and against the MD5 Cloud Storage
computed for the object). A version's row is written first, unready; it is
marked ready only once its bytes are in and checked.

Runs again and again, while the office goes on working in Drive, and each run
leaves the tables saying what Drive says then: a file is found again by its
Drive ids, whatever was renamed, renumbered, regrouped, hidden or deleted
since. What Drive no longer has is archived and hidden, never deleted. Only
versions not yet ready, or whose content changed, are copied. Refused once the
tenant is switched (`migrate_storage.refuse_if_switched`), as staff then change
the tables themselves. Read-only on Drive. Writes as the owner login, as every
admin command does, always naming the tenant.

References elsewhere (comments, share links, covers, logos, portfolio) are not
rewritten here: their new columns wait on a naming decision (plan section 24).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from backend.db.isolation import scope_to_tenant
from backend.files.models import File, FileComparison, FileSection, FileVersion
from backend.storage.base import StorageError, StorageItem
from backend.storage.objects import AlreadyWritten, ObjectStore, version_key

if TYPE_CHECKING:  # the plan's module runs the copy: no import at run time
    from backend.commands.migrate_storage import Plan, PlannedFile, PlannedSection


@dataclass
class Copied:
    copied: int = 0  # versions whose bytes went into the bucket in this run
    changed: int = 0  # of those, versions whose content changed in Drive since
    already: int = 0  # versions ready from an earlier run
    bytes: int = 0
    failed: list[str] = field(default_factory=list)
    archived: list[str] = field(default_factory=list)  # gone from Drive since a run
    # Versions no longer with their file in Drive, put away: for a person to look at.
    attention: list[str] = field(default_factory=list)
    unread: bool = False  # part of Drive couldn't be read
    # Per project (or "Marca", "Portfólio"): copied, there already, failed, bytes.
    places: dict[str, list[int]] = field(default_factory=dict)

    def lines(self) -> list[str]:
        lines = [
            "",
            f"Copiadas agora: {self.copied} versões, {self.bytes / 1_000_000:.1f} MB.",
            f"Já copiadas antes: {self.already} versões.",
        ]
        lines += [
            f"  {place}: {copied} copiadas, {already} já copiadas, {failed} com falha, "
            f"{size / 1_000_000:.1f} MB"
            for place, (copied, already, failed, size) in self.places.items()
        ]
        if self.changed:
            lines.append(
                f"Trocadas no Drive desde a última cópia, copiadas de novo: {self.changed}."
            )
        if self.failed:
            lines += ["", "Falharam (rode de novo; se persistir, veja o log):"]
            lines += [f"  {line}" for line in self.failed]
        if self.archived:
            lines += ["", "Arquivados (não estão mais no lugar no Drive desde a última cópia):"]
            lines += [f"  {line}" for line in self.archived]
        if self.unread:
            lines += [
                "",
                "ATENÇÃO: parte do Drive não pôde ser lida (veja 'unreadable' acima). O que foi",
                "copiado de lá antes ficou como estava. Rode de novo antes de trocar o escritório.",
            ]
        if self.attention:
            lines += [
                "",
                "Versões que saíram do Drive, guardadas à parte como arquivadas (verificar):",
            ]
            lines += [f"  {line}" for line in self.attention]
        return lines


@asynccontextmanager
async def _scoped(sessionmaker: Callable, tenant_id: uuid.UUID):
    async with sessionmaker() as db:
        scope_to_tenant(db.sync_session, tenant_id)
        yield db


async def copy_tenant(
    plan: Plan, drive, store: ObjectStore, sessionmaker: Callable, tenant_id: uuid.UUID
) -> Copied:
    done = Copied(unread=plan.unread)
    sections = await _write_sections(plan, sessionmaker, tenant_id)
    written = await _write_files(plan, sections, sessionmaker, tenant_id, done)
    for planned in plan.files:
        label = f"{planned.where}: {planned.shown}"
        row = written.get(id(planned))
        place = plan.projects.get(planned.project_id) or planned.where
        counts = done.places.setdefault(place, [0, 0, 0, 0])
        if row is None:
            counts[2] += len(planned.versions)
            continue  # reported as it failed
        before = (done.copied, done.already, len(done.failed), done.bytes)
        pending = list(row.pending)
        for version_id, size, item in row.ready:
            try:
                changed = await _changed(store, tenant_id, version_id, size, item)
            except StorageError:  # logged by the store; this run moves on
                done.failed.append(f"{label} ({item.name}: armazenamento indisponível)")
                continue
            if changed:
                pending.append((version_id, item))
                done.changed += 1
            else:
                done.already += 1
        for version_id, item in pending:
            if await _copy_version(item, version_id, drive, store, sessionmaker, tenant_id):
                done.copied += 1
                done.bytes += item.size or 0
            else:
                done.failed.append(f"{label} ({item.name})")
        after = (done.copied, done.already, len(done.failed), done.bytes)
        done.places[place] = [c + a - b for c, a, b in zip(counts, after, before, strict=True)]
    files = {planned: row.file_id for planned, row in written.items()}
    await _write_pairs(plan, files, sessionmaker, tenant_id, done)
    return done


# -- rows ---------------------------------------------------------------------------


async def _write_sections(plan: Plan, sessionmaker, tenant_id) -> dict[int, uuid.UUID]:
    """Each stage's sections, matched with those already written by name (one in
    the same hidden state first), in the plan's order and state. One no longer in
    Drive keeps its row after the others, hidden if the stage was read whole."""
    ids: dict[int, uuid.UUID] = {}
    by_stage: dict[uuid.UUID, list[PlannedSection]] = {stage: [] for stage in plan.stages}
    for section in plan.sections:
        by_stage.setdefault(section.stage_id, []).append(section)
    for stage_id, sections in by_stage.items():
        async with _scoped(sessionmaker, tenant_id) as db:
            unused = list(
                await db.scalars(
                    select(FileSection).where(
                        FileSection.tenant_id == tenant_id, FileSection.stage_id == stage_id
                    )
                )
            )
            written: list[tuple[PlannedSection, FileSection]] = []
            for section in sections:
                same = [r for r in unused if r.name == section.name]
                row = next((r for r in same if bool(r.hidden_at) == section.hidden), None)
                row = row or (same[0] if same else None)
                if row is None:
                    row = FileSection(tenant_id=tenant_id, stage_id=stage_id, name=section.name)
                    db.add(row)
                else:
                    unused.remove(row)
                row.position = section.position
                row.hidden_at = _keep_or_set(row.hidden_at, section.hidden)
                written.append((section, row))
            for position, row in enumerate(unused, start=len(sections) + 1):
                row.position = position
                if stage_id in plan.stages:
                    row.hidden_at = _keep_or_set(row.hidden_at, True)
            await db.flush()
            ids.update({id(section): row.id for section, row in written})
            await db.commit()
    return ids


@dataclass
class Written:
    """A planned file's row, and its versions: those to copy (id and Drive item)
    and those ready from before (id, size copied, Drive item)."""

    file_id: uuid.UUID
    pending: list[tuple[uuid.UUID, StorageItem]] = field(default_factory=list)
    ready: list[tuple[uuid.UUID, int, StorageItem]] = field(default_factory=list)


async def _write_files(
    plan: Plan, sections: dict[int, uuid.UUID], sessionmaker, tenant_id, done: Copied
) -> dict[int, Written]:
    """The files' and versions' rows made to say what Drive says now, all in one
    transaction, so a run cut short changes none of them.

    Names, places and version numbers are unique, and Drive may have swapped any
    of them: every row about to change is first moved out of the way (archived,
    or given a number nothing else has), then written as it should be."""
    written: dict[int, Written] = {}
    async with _scoped(sessionmaker, tenant_id) as db:
        versions = {
            row.drive_id: row
            for row in await db.scalars(
                select(FileVersion).where(
                    FileVersion.tenant_id == tenant_id, FileVersion.drive_id.is_not(None)
                )
            )
        }
        files = {
            row.id: row
            for row in await db.scalars(
                select(File).where(
                    File.tenant_id == tenant_id,
                    File.id.in_({v.file_id for v in versions.values()}),
                )
            )
        }
        kept = _rows_kept(plan, versions, files)
        state = {f.id: (f.hidden_at, f.archived_at) for f in files.values()}
        wanted = {v.item.identity for f in plan.files for v in f.versions}
        await _put_away_the_rest(db, plan, versions, files, kept, wanted, tenant_id, done)
        await _clear_the_way(db, plan, versions, files, kept, sections, tenant_id)
        for planned in plan.files:
            label = f"{planned.where}: {planned.shown}"
            try:
                async with db.begin_nested():
                    file = kept.get(id(planned))
                    hidden_at, archived_at = state[file.id] if file else (None, None)
                    if file is None:
                        file = File(tenant_id=tenant_id)
                        db.add(file)
                    _place(file, planned, sections)
                    file.hidden_at = _keep_or_set(hidden_at, planned.hidden)
                    file.archived_at = _keep_or_set(archived_at, planned.archived)
                    await db.flush()
                    rows = Written(file.id)
                    for version in planned.versions:
                        row = versions.get(version.item.identity)
                        if row is None:
                            row = _new_version(version.item, tenant_id)
                            db.add(row)
                        row.file_id = file.id
                        row.number = version.number
                        # The date pages show, and "Atualizado" goes by: Drive's.
                        row.created_at = version.item.modified_at
                        if row.ready_at is None:
                            rows.pending.append((row.id, version.item))
                        else:
                            rows.ready.append((row.id, row.size, version.item))
                    await db.flush()
            except IntegrityError:
                # Left out of the way (archived), never shown as something it isn't.
                done.failed.append(f"{label} (não coube nas regras do banco)")
                continue
            written[id(planned)] = rows
        await db.commit()
    return written


def _rows_kept(plan: Plan, versions, files) -> dict[int, File]:
    """Which row each planned file goes on using: one that held a version of it.
    When two documents in Drive come from one row ("Planta v2" renamed "Corte"),
    the one still called as the row keeps it, and the other gets a new one."""
    kept: dict[int, File] = {}
    taken: set[uuid.UUID] = set()
    for same_name in (True, False):
        for planned in plan.files:
            if id(planned) in kept:
                continue
            for version in planned.versions:
                known = versions.get(version.item.identity)
                file = files[known.file_id] if known else None
                if file is None or file.id in taken:
                    continue
                if same_name and (file.name, file.extension) != (planned.name, planned.extension):
                    continue
                kept[id(planned)] = file
                taken.add(file.id)
                break
    return kept


async def _put_away_the_rest(
    db, plan: Plan, versions, files, kept, wanted: set[str], tenant_id, done: Copied
) -> None:
    """What an earlier run copied and is no longer in its place in Drive, so the
    page no longer shows it: archived and hidden, its bytes and rows kept."""
    by_file: dict[uuid.UUID, list[FileVersion]] = {file_id: [] for file_id in files}
    for version in versions.values():
        by_file[version.file_id].append(version)
    planned_by_row = {kept[id(p)].id: p for p in plan.files if id(p) in kept}
    for file in list(files.values()):
        left = [v for v in by_file[file.id] if v.drive_id not in wanted]
        planned = planned_by_row.get(file.id)
        if planned is not None:
            if left:  # versions gone from a document still there: a file of their own
                aside = File(
                    tenant_id=tenant_id,
                    purpose=file.purpose,
                    project_id=file.project_id,
                    stage_id=file.stage_id,
                    section_id=file.section_id,
                    name=file.name,
                    extension=file.extension,
                    hidden_at=func.now(),
                    archived_at=func.now(),
                )
                db.add(aside)
                await db.flush()
                for version in sorted(left, key=lambda v: v.number):
                    version.file_id = aside.id
                    done.attention.append(f"{planned.where}: {planned.shown} v{version.number}")
        elif not left:
            # Every version is now another document's: an empty row, which would
            # hold its name. Its versions move first (they'd go with it).
            continue
        elif file.archived_at is None and (
            file.stage_id in plan.stages
            if file.stage_id
            else (file.purpose, file.project_id) in plan.flat
        ):
            file.archived_at = func.now()
            file.hidden_at = _keep_or_set(file.hidden_at, True)
            done.archived.append(f"{file.name}.{file.extension}" if file.extension else file.name)
    await db.flush()


async def _clear_the_way(db, plan: Plan, versions, files, kept, sections, tenant_id) -> None:
    emptied = {f.id for f in files.values()} - {f.id for f in kept.values()}
    number = PARKED
    for planned in plan.files:
        file = kept.get(id(planned))
        for version in planned.versions:
            row = versions.get(version.item.identity)
            if row is None:
                continue
            if file is None or (row.file_id, row.number) != (file.id, version.number):
                number += 1
                row.number = number
        if file is None:
            continue
        if file.stage_id != planned.stage_id:
            # Its pairs go with this change (they are written again after, from
            # Drive's names), or they would hold it in the old stage.
            await db.execute(
                delete(FileComparison).where(
                    FileComparison.tenant_id == tenant_id,
                    or_(
                        FileComparison.before_file_id == file.id,
                        FileComparison.after_file_id == file.id,
                    ),
                )
            )
        place = (planned.stage_id, _section_of(planned, sections), planned.name, planned.extension)
        if file.archived_at is None and place != (
            file.stage_id,
            file.section_id,
            file.name,
            file.extension,
        ):
            file.archived_at = func.now()
        elif file.archived_at is None and planned.archived:
            file.archived_at = func.now()
    left = {v.file_id for v in versions.values() if v.drive_id not in _drive_ids(plan)}
    for file_id in emptied - left:
        files[file_id].archived_at = func.now()
        files[file_id].hidden_at = func.now()
    await db.flush()


PARKED = 1_000_000  # above any version number a name can give (versions.parse)


def _drive_ids(plan: Plan) -> set[str]:
    return {v.item.identity for f in plan.files for v in f.versions}


def _section_of(planned: PlannedFile, sections: dict[int, uuid.UUID]) -> uuid.UUID | None:
    return sections[id(planned.section)] if planned.section else None


def _place(file: File, planned: PlannedFile, sections: dict[int, uuid.UUID]) -> None:
    file.purpose = planned.purpose
    file.project_id = planned.project_id
    file.stage_id = planned.stage_id
    file.section_id = _section_of(planned, sections)
    file.name = planned.name
    file.extension = planned.extension


def _new_version(item: StorageItem, tenant_id) -> FileVersion:
    version_id = uuid.uuid4()
    return FileVersion(
        id=version_id,
        tenant_id=tenant_id,
        object_key=version_key(tenant_id, version_id),
        size=item.size or 0,
        content_type=item.mime_type,
        drive_id=item.identity,
    )


def _keep_or_set(when, wanted: bool):
    """A date kept as it was if still wanted, set now if newly wanted, else none."""
    if not wanted:
        return None
    return when or func.now()


async def _write_pairs(plan: Plan, files, sessionmaker, tenant_id, done: Copied) -> None:
    """The pairs Drive's names make now. Each is written on its own: one that
    doesn't fit is reported, and the others still written."""
    wanted = {(files.get(id(p.before)), files.get(id(p.after))) for p in plan.pairs}
    # A pair Drive still has, one of whose files couldn't be written this time, is
    # left as it is: only the file that was written is known here.
    unsure = {file_id for pair in wanted if None in pair for file_id in pair if file_id}
    async with _scoped(sessionmaker, tenant_id) as db:
        # A pair no longer in Drive goes first (its files stay), in stages read
        # whole: it would otherwise hold its files from a pairing made since.
        for row in await db.scalars(
            select(FileComparison).where(
                FileComparison.tenant_id == tenant_id,
                FileComparison.stage_id.in_(plan.stages),
            )
        ):
            sides = (row.before_file_id, row.after_file_id)
            if sides not in wanted and not unsure & set(sides):
                await db.delete(row)
        await db.flush()
        for pair in plan.pairs:
            label = f"{pair.before.where}: comparação {pair.title}"
            before, after = files.get(id(pair.before)), files.get(id(pair.after))
            if before is None or after is None:
                done.failed.append(label)
                continue
            try:
                async with db.begin_nested():
                    row = await db.scalar(
                        select(FileComparison).where(
                            FileComparison.tenant_id == tenant_id,
                            FileComparison.before_file_id == before,
                        )
                    )
                    if row is None:
                        row = FileComparison(tenant_id=tenant_id, before_file_id=before)
                        db.add(row)
                    row.after_file_id = after
                    row.stage_id = pair.before.stage_id
                    row.title = pair.title
                    row.before_label = pair.before_label
                    row.after_label = pair.after_label
                    await db.flush()
            except IntegrityError:
                done.failed.append(f"{label} (não coube nas regras do banco)")
        await db.commit()


# -- bytes --------------------------------------------------------------------------


async def _copy_version(item, version_id, drive, store, sessionmaker, tenant_id) -> bool:
    """Streams the version from Drive into the bucket and checks it; tried twice.
    The row changes only once the bytes are in and match, so a version copied
    before stays as it was until its new content is safely there. A key is
    written once (nobody may overwrite, A50): when something is already there,
    the bytes go under a new id, which the row then takes."""
    for _attempt in range(2):
        try:
            target = version_id
            if await store.size_of(version_key(tenant_id, version_id)) is not None:
                target = uuid.uuid4()
            download = await drive.download(item)
            try:
                stored = await store.put(
                    version_key(tenant_id, target), download.chunks, item.mime_type
                )
            finally:
                await download.aclose()
        except (StorageError, AlreadyWritten):  # taken meanwhile: the next try moves on
            continue
        if _matches(item, stored):
            await _mark_ready(version_id, target, item, stored, sessionmaker, tenant_id)
            return True
    return False


async def _mark_ready(version_id, target, item, stored, sessionmaker, tenant_id) -> None:
    """The version's row says what was stored; under a new id, a new row takes the
    old one's place. Before the switch nothing points at a version row yet; the
    owner login commands use may delete one (the app's may not)."""
    async with _scoped(sessionmaker, tenant_id) as db:
        row = await db.scalar(
            select(FileVersion).where(
                FileVersion.tenant_id == tenant_id, FileVersion.id == version_id
            )
        )
        if target != version_id:
            fields = {
                name: getattr(row, name)
                for name in ("file_id", "number", "created_by", "drive_id", "created_at")
            }
            await db.delete(row)
            await db.flush()
            row = FileVersion(
                id=target,
                tenant_id=tenant_id,
                object_key=version_key(tenant_id, target),
                **fields,
            )
            db.add(row)
        row.sha256 = stored.sha256
        row.size = stored.size
        row.content_type = item.mime_type
        row.ready_at = func.now()
        await db.commit()


async def _changed(store, tenant_id, version_id, size, item: StorageItem) -> bool:
    """Whether a version copied before differs from Drive's now (its content
    replaced under the same Drive file): by size, and by Drive's MD5 against
    the MD5 Cloud Storage keeps for the object."""
    if item.size is not None and item.size != size:
        return True
    found = await store.stat(version_key(tenant_id, version_id))
    if found is None:
        return True  # the object is gone: copy it again
    if item.size is not None and found.size != item.size:
        return True
    return bool(item.checksum) and found.md5 is not None and found.md5 != item.checksum


def _matches(item: StorageItem, stored) -> bool:
    if item.size is not None and stored.size != item.size:
        return False
    if item.checksum and stored.md5 != item.checksum:
        return False
    return stored.md5_matches
