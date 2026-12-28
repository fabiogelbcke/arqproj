"""What a project page shows for a tenant on the bucket (A50), read from the file
tables: on Drive the folder listing is the source, here the rows are.

Shown: files in a stage, neither archived nor hidden, in no hidden section, with
at least one ready version. Hidden files stay off the page for staff too, as on
Drive, until the page can mark them (plan section 15, "Hidden and archived").
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.files.models import File, FileComparison, FilePurpose, FileSection, FileVersion
from backend.storage.base import reading_order


@dataclass(frozen=True)
class ShownFile:
    file: File
    versions: list[FileVersion]  # ready ones, the current first

    @property
    def current(self) -> FileVersion:
        return self.versions[0]

    @property
    def name(self) -> str:
        return full_name(self.file)


@dataclass(frozen=True)
class ShownPair:
    """A before-and-after comparison (A46) with both its sides shown."""

    comparison: FileComparison
    before: ShownFile
    after: ShownFile


@dataclass
class ShownGroup:
    section: FileSection | None  # None: the files directly in the stage
    entries: list[ShownFile | ShownPair] = field(default_factory=list)


def full_name(file: File, number: int = 1) -> str:
    """ "Planta.pdf"; a version from the second on is "Planta v2.pdf", the name
    it had, or would have had, on Drive (A25)."""
    stem = file.name if number < 2 else f"{file.name} v{number}"
    return f"{stem}.{file.extension}" if file.extension else stem


def _shown():
    """The rule for one file, joined (outer) to its section."""
    return and_(
        File.purpose == FilePurpose.PROJECT,
        File.archived_at.is_(None),
        File.hidden_at.is_(None),
        or_(File.section_id.is_(None), FileSection.hidden_at.is_(None)),
        FileVersion.ready_at.is_not(None),
    )


async def stage_files(
    db: AsyncSession, project_id: uuid.UUID, stage_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[ShownGroup]]:
    """Each stage's groups: its own files first, if any, then every section not
    hidden, in order, empty ones too (the caller drops those for clients)."""
    rows = (
        await db.execute(
            select(File, FileVersion)
            .join(FileVersion, FileVersion.file_id == File.id)
            .outerjoin(FileSection, FileSection.id == File.section_id)
            .where(File.project_id == project_id, _shown())
            .order_by(File.id, FileVersion.number.desc())
        )
    ).all()
    files: dict[uuid.UUID, ShownFile] = {}
    for file, version in rows:
        files.setdefault(file.id, ShownFile(file, [])).versions.append(version)

    paired: dict[uuid.UUID, ShownPair] = {}  # by its "before" file
    inside: set[uuid.UUID] = set()  # shown in a pair's card, not on their own
    for pair in await db.scalars(
        select(FileComparison).where(FileComparison.stage_id.in_(stage_ids))
    ):
        before, after = files.get(pair.before_file_id), files.get(pair.after_file_id)
        if before is not None and after is not None:
            paired[before.file.id] = ShownPair(pair, before, after)
            inside |= {before.file.id, after.file.id}

    placed: dict[tuple, list[tuple[str, ShownFile | ShownPair]]] = defaultdict(list)
    for file_id, shown in files.items():
        place = (shown.file.stage_id, shown.file.section_id)
        if file_id in paired:
            placed[place].append((paired[file_id].comparison.title, paired[file_id]))
        elif file_id not in inside:
            placed[place].append((shown.name, shown))

    def entries(stage_id, section_id) -> list[ShownFile | ShownPair]:
        found = placed.get((stage_id, section_id), [])
        return [entry for _name, entry in sorted(found, key=lambda one: reading_order(one[0]))]

    groups: dict[uuid.UUID, list[ShownGroup]] = {}
    for stage_id in stage_ids:
        own = entries(stage_id, None)
        groups[stage_id] = [ShownGroup(None, own)] if own else []
    for section in await db.scalars(
        select(FileSection)
        .where(FileSection.stage_id.in_(stage_ids), FileSection.hidden_at.is_(None))
        .order_by(FileSection.position)
    ):
        groups[section.stage_id].append(ShownGroup(section, entries(section.stage_id, section.id)))
    return groups


async def shown_version(
    db: AsyncSession, project_id: uuid.UUID, version_id: uuid.UUID
) -> tuple[File, FileVersion] | None:
    """One version, if the project's page shows it now."""
    row = (
        await db.execute(
            select(File, FileVersion)
            .join(FileVersion, FileVersion.file_id == File.id)
            .outerjoin(FileSection, FileSection.id == File.section_id)
            .where(File.project_id == project_id, FileVersion.id == version_id, _shown())
        )
    ).first()
    return (row[0], row[1]) if row else None
