"""Moving a tenant's files to Unio's bucket: the copy (A50, plan section 15, phase 2).

Takes the dry run's plan (`migrate_storage`) and makes it real: the rows in
`file_sections`, `files`, `file_versions` and `file_comparisons`, and each
version's bytes in the bucket, streamed from Drive and checked (size, Drive's
MD5 against the bytes that went through and against the MD5 Cloud Storage
computed for the object). A version's
row is written first, unready; it is marked ready only once its bytes are in
and checked. Runs again and again with the same result: a file is found again
by its Drive ids, its row brought up to date with Drive, and only versions not
yet ready are copied. Read-only on Drive. Writes as the owner login, as every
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

from sqlalchemy import delete, func, or_, select, update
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
    # Versions gone from Drive since a run, still in the bucket: for a person to look at.
    attention: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        lines = [
            "",
            f"Copiadas agora: {self.copied} versões, {self.bytes / 1_000_000:.1f} MB.",
            f"Já copiadas antes: {self.already} versões.",
        ]
        if self.changed:
            lines.append(
                f"Trocadas no Drive desde a última cópia, copiadas de novo: {self.changed}."
            )
        if self.failed:
            lines += ["", "Falharam (rode de novo; se persistir, veja o log):"]
            lines += [f"  {line}" for line in self.failed]
        if self.archived:
            lines += ["", "Arquivados (apagados do Drive desde a última cópia):"]
            lines += [f"  {line}" for line in self.archived]
        if self.attention:
            lines += [
                "",
                "Versões apagadas do Drive que continuam no armazenamento da Unio (verificar):",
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
    done = Copied()
    await _archive_vanished(plan, sessionmaker, tenant_id, done)
    sections = await _write_sections(plan, sessionmaker, tenant_id)
    files: dict[int, uuid.UUID] = {}
    contested = await _contested(plan, sessionmaker, tenant_id)
    for planned in plan.files:
        label = f"{planned.where}: {planned.shown}"
        try:
            file_id, pending, ready = await _write_file(
                planned, sections, sessionmaker, tenant_id, done, contested
            )
        except IntegrityError:
            done.failed.append(f"{label} (não coube nas regras do banco)")
            continue
        except Regrouped:
            done.failed.append(f"{label} (versões agora agrupadas de outro jeito no Drive)")
            continue
        except Renumbered:
            done.failed.append(f"{label} (versão renumerada no Drive desde a cópia)")
            continue
        files[id(planned)] = file_id
        for version_id, size, item in ready:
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
    await _write_pairs(plan, files, sessionmaker, tenant_id, done)
    return done


# -- rows ---------------------------------------------------------------------------


async def _write_sections(plan: Plan, sessionmaker, tenant_id) -> dict[int, uuid.UUID]:
    """Each stage's sections, matched with those already written by name (one in
    the same hidden state first), in the plan's order and state. One no longer in
    Drive keeps its row, hidden, after the others."""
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
                row.hidden_at = _keep_or_set(row.hidden_at, True)
            await db.flush()
            ids.update({id(section): row.id for section, row in written})
            await db.commit()
    return ids


class Renumbered(Exception):
    """A version copied before now carries another number in Drive."""


class Regrouped(Exception):
    """Drive's names now group versions written as different files: left for a
    person to look at rather than merged."""


async def _write_file(
    planned: PlannedFile,
    sections: dict[int, uuid.UUID],
    sessionmaker,
    tenant_id,
    done: Copied,
    contested: set[uuid.UUID],
) -> tuple[uuid.UUID, list[tuple[uuid.UUID, StorageItem]], list[tuple]]:
    """The file's row, made or brought up to date with Drive, and a row for each
    of its versions. Returns the file's id, the versions still to copy (id and
    Drive item), and those ready from before (id, size copied, Drive item)."""
    by_drive = {v.item.identity: v for v in planned.versions}
    async with _scoped(sessionmaker, tenant_id) as db:
        known = {
            row.drive_id: row
            for row in await db.scalars(
                select(FileVersion).where(
                    FileVersion.tenant_id == tenant_id, FileVersion.drive_id.in_(list(by_drive))
                )
            )
        }
        file = None
        owners = {row.file_id for row in known.values()}
        # Versions written as one file and now two documents in Drive (or the
        # other way round): left for a person rather than merged or split here.
        if len(owners) > 1 or owners & contested:
            raise Regrouped
        # A version renamed in Drive to another number ("Planta v2" now "v3"):
        # left for a person, as the numbers of a file's rows never change here.
        if any(known[d].number != v.number for d, v in by_drive.items() if d in known):
            raise Renumbered
        if known:
            file = await db.get(File, next(iter(known.values())).file_id)
        if file is None:
            file = File(tenant_id=tenant_id, purpose=planned.purpose)
            db.add(file)
        elif file.stage_id != planned.stage_id:
            # Moved to another stage: its pairs go with this change (they are
            # written again after, from Drive's names), or they would hold it.
            await db.execute(
                delete(FileComparison).where(
                    FileComparison.tenant_id == tenant_id,
                    or_(
                        FileComparison.before_file_id == file.id,
                        FileComparison.after_file_id == file.id,
                    ),
                )
            )
        file.purpose = planned.purpose
        file.project_id = planned.project_id
        file.stage_id = planned.stage_id
        file.section_id = sections[id(planned.section)] if planned.section else None
        file.name = planned.name
        file.extension = planned.extension
        file.hidden_at = _keep_or_set(file.hidden_at, planned.hidden)
        file.archived_at = _keep_or_set(file.archived_at, planned.archived)
        await db.flush()
        gone = await db.scalars(
            select(FileVersion.number).where(
                FileVersion.tenant_id == tenant_id,
                FileVersion.file_id == file.id,
                FileVersion.drive_id.not_in(list(by_drive)),
            )
        )
        done.attention += [f"{planned.where}: {planned.shown} v{n}" for n in gone]
        pending, ready = [], []
        for drive_id, version in by_drive.items():
            row = known.get(drive_id)
            if row is None:
                version_id = uuid.uuid4()
                row = FileVersion(
                    id=version_id,
                    tenant_id=tenant_id,
                    file_id=file.id,
                    number=version.number,
                    object_key=version_key(tenant_id, version_id),
                    size=version.item.size or 0,
                    content_type=version.item.mime_type,
                    drive_id=drive_id,
                )
                db.add(row)
            if row.ready_at is None:
                pending.append((row.id, version.item))
            else:
                ready.append((row.id, row.size, version.item))
        await db.commit()
        return file.id, pending, ready


async def _contested(plan: Plan, sessionmaker, tenant_id) -> set[uuid.UUID]:
    """Files copied before whose versions now belong to more than one of Drive's
    documents ("Planta v2.pdf" renamed "Corte.pdf"): found before any is
    written, so none of those documents changes the row."""
    owner_of: dict[str, uuid.UUID] = {}
    ids = [v.item.identity for f in plan.files for v in f.versions]
    async with _scoped(sessionmaker, tenant_id) as db:
        for drive_id, file_id in await db.execute(
            select(FileVersion.drive_id, FileVersion.file_id).where(
                FileVersion.tenant_id == tenant_id, FileVersion.drive_id.in_(ids)
            )
        ):
            owner_of[drive_id] = file_id
    claims: dict[uuid.UUID, int] = {}
    for planned in plan.files:
        for owner in {
            owner_of[v.item.identity] for v in planned.versions if v.item.identity in owner_of
        }:
            claims[owner] = claims.get(owner, 0) + 1
    return {owner for owner, count in claims.items() if count > 1}


def _keep_or_set(when, wanted: bool):
    """A date kept as it was if still wanted, set now if newly wanted, else none."""
    if not wanted:
        return None
    return when or func.now()


async def _write_pairs(plan: Plan, files, sessionmaker, tenant_id, done: Copied) -> None:
    """The pairs Drive's names make now. Each is written on its own: one that
    doesn't fit is reported, and the others still written."""
    wanted = {(files.get(id(p.before)), files.get(id(p.after))) for p in plan.pairs}
    async with _scoped(sessionmaker, tenant_id) as db:
        # A pair no longer in Drive goes first (its files stay), in stages read
        # whole: it would otherwise hold its files from a pairing made since.
        for row in await db.scalars(
            select(FileComparison).where(
                FileComparison.tenant_id == tenant_id,
                FileComparison.stage_id.in_(plan.stages),
            )
        ):
            if (row.before_file_id, row.after_file_id) not in wanted:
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


async def _archive_vanished(plan: Plan, sessionmaker, tenant_id, done: Copied) -> None:
    """Files copied by an earlier run and no longer in Drive (put in its trash) are
    archived first, as the page no longer shows them, which also frees their
    names for files of the same name made since. Only in stages read whole."""
    in_drive = {v.item.identity for f in plan.files for v in f.versions}
    async with _scoped(sessionmaker, tenant_id) as db:
        rows = await db.execute(
            select(File, func.array_agg(FileVersion.drive_id))
            .join(FileVersion, FileVersion.file_id == File.id)
            .where(
                FileVersion.drive_id.is_not(None),  # only what came from Drive
                File.tenant_id == tenant_id,
                File.stage_id.in_(plan.stages),
                File.archived_at.is_(None),
            )
            .group_by(File.id)
        )
        for file, drive_ids in rows:
            if not set(drive_ids) & in_drive:
                file.archived_at = func.now()
                file.hidden_at = file.hidden_at or func.now()
                shown = f"{file.name}.{file.extension}" if file.extension else file.name
                done.archived.append(shown)
        await db.commit()


# -- bytes --------------------------------------------------------------------------


async def _copy_version(item, version_id, drive, store, sessionmaker, tenant_id) -> bool:
    """Streams the version from Drive into the bucket and checks it; tried twice.
    Marks the row ready only when the bytes are in and match. A key is written
    once (nobody may overwrite, A50): when something is already there, from a
    copy that didn't match, the unready row is replaced by a fresh one, with a
    new id and so a new key."""
    for _attempt in range(2):
        try:
            if await store.size_of(version_key(tenant_id, version_id)) is not None:
                version_id = await _fresh_row(version_id, sessionmaker, tenant_id)
            download = await drive.download(item)
            try:
                stored = await store.put(
                    version_key(tenant_id, version_id), download.chunks, item.mime_type
                )
            finally:
                await download.aclose()
        except (StorageError, AlreadyWritten):  # taken meanwhile: the next try moves on
            continue
        if _matches(item, stored):
            async with _scoped(sessionmaker, tenant_id) as db:
                await db.execute(
                    update(FileVersion)
                    .where(FileVersion.tenant_id == tenant_id, FileVersion.id == version_id)
                    .values(
                        sha256=stored.sha256,
                        size=stored.size,
                        content_type=item.mime_type,
                        ready_at=func.now(),
                    )
                )
                await db.commit()
            return True
    return False


async def _fresh_row(version_id, sessionmaker, tenant_id) -> uuid.UUID:
    """The same version under a new id, unready, so its bytes go to a new key.
    Before the switch nothing points at a version row yet; the owner login
    commands use may delete one (the app's may not)."""
    async with _scoped(sessionmaker, tenant_id) as db:
        old = await db.scalar(
            select(FileVersion).where(
                FileVersion.tenant_id == tenant_id,
                FileVersion.id == version_id,
            )
        )
        new_id = uuid.uuid4()
        fields = {
            name: getattr(old, name)
            for name in ("file_id", "number", "size", "content_type", "created_by", "drive_id")
        }
        await db.delete(old)
        await db.flush()
        db.add(
            FileVersion(
                id=new_id,
                tenant_id=tenant_id,
                object_key=version_key(tenant_id, new_id),
                **fields,
            )
        )
        await db.commit()
    return new_id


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
