"""The maintenance pass's scan (A10, plan section 13): files a project's page
shows for the first time become "file published" records (A28).

For the pilot this lists each published project's stage folders, as the client
page does, rather than reading Drive's changes feed (Fabio, 16 Oct 2026): a
couple of hundred Drive calls a pass at a handful of offices, and nothing to
miss. A project's first scan only notes what is there, so files from before
never email. A project is written to only when something changed: its
`updated_at` versions the cover's address, which a quiet pass must not move.

One scan of a project at a time: each takes a PostgreSQL advisory lock for that
project, released when its transaction ends, so two passes that overlap (the
scheduler firing again, or someone running the command) skip each other's
project instead of recording its files twice. Nothing holds a connection for the
whole pass.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.comments import alerts
from backend.comments.models import Author, Comment
from backend.db.isolation import scope_to_tenant
from backend.documents.versions import shown_name
from backend.files.models import File, FileVersion
from backend.files.uploads import finish_unreported, unreported
from backend.notifications import digest, notices, reminders, whatsapp_updates
from backend.notifications.email import EmailSender
from backend.notifications.events import CLIENT_VISIBLE, record
from backend.notifications.models import (
    EventKind,
    MaintenanceRun,
    NotificationBatch,
    ProjectEvent,
    ProjectFileSeen,
)
from backend.notifications.office import office_of
from backend.notifications.whatsapp import WhatsAppSender
from backend.projects.models import Project, ProjectStage
from backend.storage.base import StorageError, StorageProblem
from backend.storage.bucket import Bucket
from backend.tenancy.models import FileStore, Tenant, TenantStatus
from backend.web.page_files import _in_project, stage_groups, storage_view

log = logging.getLogger(__name__)

# A number added less than this ago may still be getting its first message from
# the request that added it: the pass leaves it alone.
GREETING_GRACE = timedelta(minutes=10)
# A first message still failing a day later (a template Meta hasn't approved, a
# number that replied SAIR since) is no longer tried.
GREETING_TRIES = timedelta(days=1)
MAINTENANCE_LOCK = 7_202_611  # next to the migrations' (backend/migrations/registry.py)
_LOCK_PROJECT = text("SELECT pg_try_advisory_xact_lock(:key, hashtext(:project))")
_WAIT_FOR_PROJECT = text("SELECT pg_advisory_xact_lock(:key, hashtext(:project))")


@dataclass
class Report:
    offices: int = 0
    projects: int = 0
    new_files: int = 0
    failed: int = 0  # projects whose folders couldn't be read: logged, tried next pass
    failed_offices: int = 0  # an office's own setup failed (logged): its projects next pass
    busy: int = 0  # being scanned by another pass just then
    emails: int = 0
    emails_by_tenant: dict[str, int] = field(default_factory=dict)  # for analytics
    greeted: int = 0  # WhatsApp numbers sent their first message, left over by a request
    asked_again: int = 0  # numbers staff added, asked once more after no answer
    reminder_emails: int = 0  # meeting reminders (A48)
    reminder_messages: int = 0
    # Per office, for analytics: {"emails": n, "whatsapp": n} (both are paid for).
    reminders_by_tenant: dict[str, dict[str, int]] = field(default_factory=dict)
    staff_emails: int = 0  # clients' comments, to the office (A49)
    unfinished: int = 0  # not reached before the time budget ran out: the next pass


class Busy(Exception):
    """Another pass is scanning this project."""


async def hold_scans(db: AsyncSession, project_id) -> None:
    """Until this transaction ends, no pass scans the project, and one already
    scanning it finishes first. For a change of its folders (another Drive
    account), so no scan of the old folders is saved after it."""
    await db.execute(_WAIT_FOR_PROJECT, {"key": MAINTENANCE_LOCK, "project": str(project_id)})


async def scan_project(db: AsyncSession, storage, project: Project) -> int:
    """Record the files shown for the first time; how many (0 on a first scan).
    The caller holds the project's lock and commits."""
    folders = (
        await db.execute(
            select(ProjectStage.position, ProjectStage.folder_id)
            .where(ProjectStage.project_id == project.id, ProjectStage.folder_id.is_not(None))
            .order_by(ProjectStage.position)
        )
    ).all()
    inside = await _in_project(storage, project)  # a folder moved away shows nothing
    shown = {}
    for position, folder in folders:
        if folder not in inside:
            continue
        for _group, _listed, files in await stage_groups(storage, folder):
            for item in files:
                # Its identity, not its id: a local file renamed or moved, or its
                # stage folder renamed, is not new (section 14).
                shown.setdefault(item.identity, (position, item))
    seen = set(
        await db.scalars(
            select(ProjectFileSeen.item_id).where(ProjectFileSeen.project_id == project.id)
        )
    )
    new = [found for item_id, found in shown.items() if item_id not in seen]
    first = project.files_scanned_at is None
    if not new and not first:
        return 0
    now = datetime.now(UTC)
    for position, item in new:
        db.add(ProjectFileSeen(project_id=project.id, item_id=item.identity))
        if not first:
            name = shown_name(item)  # Drive's, with its version: "Planta v3.pdf"
            record(
                db,
                project,
                EventKind.FILE_PUBLISHED,
                stage_position=position,
                item_id=item.identity,  # what the email finds it by, renamed or not
                title=name,
            )
    values: dict = {"files_scanned_at": project.files_scanned_at or now}
    if new and not first:
        values["last_activity_at"] = now  # "Atualizado" (A28)
    await db.execute(update(Project).where(Project.id == project.id).values(**values))
    return 0 if first else len(new)


async def _project_pass(
    db, settings, sender, storage, office, project, report, whatsapp=None, rules=notices.DEFAULT
) -> None:
    """One project, under its lock (taken by the caller): its clients' comments to
    the office first, then its new files, WhatsApp first messages that didn't go,
    and its email if one is due."""
    if sender is not None:
        # Clients' comments, to the office's staff (A49), first: they need nothing
        # from Drive, which may fail below or hold the update email back. Archived
        # since, the project's last comments still reach them.
        report.staff_emails += await alerts.deliver(db, sender, office, project, datetime.now(UTC))
    if project.status not in CLIENT_VISIBLE:
        # Archived (or back to draft) while an email or a change waited: it is
        # never sent, even if the project comes back later (section 14).
        await digest.drop_unsent(db, project)
        await db.commit()
        return
    try:
        # A failure below (Drive, or a bug) undoes only its own work: the comments'
        # emails went, so they are saved (which ends the project's lock: its pass
        # stops there), then the failure is the caller's to log.
        async with db.begin_nested():
            await _files_and_email(
                db, settings, sender, storage, office, project, report, whatsapp, rules
            )
    except Exception:
        await db.commit()
        raise
    await db.commit()


async def _files_and_email(
    db, settings, sender, storage, office, project, report, whatsapp=None, rules=notices.DEFAULT
) -> None:
    """The project's new files, WhatsApp first messages that didn't go, then its
    update email if one is due; the caller commits."""
    if storage is not None and project.folder_id is not None:
        report.new_files += await scan_project(db, storage, project)
    now = datetime.now(UTC)
    if office.whatsapp and whatsapp is not None:
        waiting = await whatsapp_updates.ungreeted(
            db, project.id, now - GREETING_GRACE, now - GREETING_TRIES
        )
        for recipient in waiting:
            report.greeted += await whatsapp_updates.greet(
                db, settings, whatsapp, office, project.tenant_id, project, recipient, now
            )
        # Staff's question left unanswered is asked once more (A47), tried for
        # GREETING_TRIES like a first message.
        asked = now - rules.ask_again
        for recipient in await whatsapp_updates.unanswered(
            db, project.id, asked, asked - GREETING_TRIES
        ):
            report.asked_again += await whatsapp_updates.greet(
                db,
                settings,
                whatsapp,
                office,
                project.tenant_id,
                project,
                recipient,
                now,
                again=True,
            )
    # Batches that came due, or are being retried, go as they were: changes made
    # after start the next one, with its own quiet period (section 14).
    for due in await digest.to_send(db, project, now, rules) if sender is not None else []:
        try:
            sent = await digest.deliver(
                db, settings, sender, storage, office, project, due, now, whatsapp, rules
            )
            report.emails += sent
            if sent:
                tenant = str(project.tenant_id)
                report.emails_by_tenant[tenant] = report.emails_by_tenant.get(tenant, 0) + sent
        except digest.Wait as wait:
            # A file still changing: the next pass. Logged, so an email held back
            # pass after pass shows.
            log.warning(
                "emails: batch %s of %s/%s waits: %s", due.id, project.tenant_id, project.id, wait
            )
            return
    await digest.gather(db, project)


async def _remind(db, settings, sender, whatsapp, office, project, report, rules) -> None:
    """The project's meeting reminders now due (A48)."""
    emailed, messaged = await reminders.remind(
        db,
        settings,
        sender,
        whatsapp if office.whatsapp else None,
        office,
        project,
        rules,
        datetime.now(UTC),
    )
    report.reminder_emails += emailed
    report.reminder_messages += messaged
    if emailed or messaged:
        counts = report.reminders_by_tenant.setdefault(
            str(project.tenant_id), {"emails": 0, "whatsapp": 0}
        )
        counts["emails"] += emailed
        counts["whatsapp"] += messaged


async def _scan_office(
    sessionmaker,
    settings,
    google,
    sender,
    tenant_id,
    report: Report,
    deadline: float,
    whatsapp,
    rules: notices.Notices,
    bucket=None,
) -> None:
    async with sessionmaker() as db:
        scope_to_tenant(db.sync_session, tenant_id)
        # Published projects, and any with an email waiting or changes not yet in
        # one (to drop them if the project was archived meanwhile), or clients'
        # comments not yet emailed to staff.
        waiting = select(NotificationBatch.project_id).where(
            NotificationBatch.state.in_(digest.UNSENT)
        )
        loose = select(ProjectEvent.project_id).where(
            ProjectEvent.batch_id.is_(None), ProjectEvent.kind.in_(digest.EMAILED)
        )
        untold = select(Comment.project_id).where(
            Comment.author == Author.CLIENT, Comment.staff_notified_at.is_(None)
        )
        # And, on the bucket (A50), uploads to finish: a proposal takes files too.
        arrived = (
            select(File.project_id)
            .join(FileVersion, FileVersion.file_id == File.id)
            .where(File.project_id.is_not(None), *unreported())
        )
        project_ids = list(
            await db.scalars(
                select(Project.id).where(
                    Project.deleted_at.is_(None),
                    Project.status.in_(CLIENT_VISIBLE)
                    | Project.id.in_(waiting)
                    | Project.id.in_(loose)
                    | Project.id.in_(untold)
                    | Project.id.in_(arrived),
                )
            )
        )
        office = await office_of(db, settings, tenant_id) if project_ids else None
        store = await db.scalar(select(Tenant.file_store).where(Tenant.id == tenant_id))
    report.offices += 1
    random.shuffle(project_ids)  # if passes keep running out of time, not always the same last
    for index, project_id in enumerate(project_ids):
        if time.monotonic() >= deadline:
            report.unfinished += len(project_ids) - index
            return
        report.projects += 1
        # Its own session: a project that fails leaves the others' work alone.
        async with sessionmaker() as db:
            scope_to_tenant(db.sync_session, tenant_id)
            try:
                if store is FileStore.BUCKET and bucket is not None:
                    # Before the lock, which a commit ends; `finish` is safe twice.
                    report.new_files += await finish_unreported(db, bucket, project_id)
                # The lock first, so the office's folder and the project's are read
                # under it: a switch of Drive account (hold_scans) is seen whole.
                if not await db.scalar(
                    _LOCK_PROJECT, {"key": MAINTENANCE_LOCK, "project": str(project_id)}
                ):
                    raise Busy
                # Reminders first, saved on their own: a folder Drive can't read
                # (rolled back below) must neither hold them nor send them twice.
                project = await db.scalar(select(Project).where(Project.id == project_id))
                if project is not None and project.status in CLIENT_VISIBLE:
                    await _remind(db, settings, sender, whatsapp, office, project, report, rules)
                    await db.commit()  # which ends the lock: taken again
                    if not await db.scalar(
                        _LOCK_PROJECT, {"key": MAINTENANCE_LOCK, "project": str(project_id)}
                    ):
                        raise Busy
                # None without Drive: no scan. A due email with files, or any while
                # the office is disconnected, waits for Drive to be back.
                storage = await storage_view(db, settings, google)
                project = await db.scalar(select(Project).where(Project.id == project_id))
                if project is not None:
                    await _project_pass(
                        db, settings, sender, storage, office, project, report, whatsapp, rules
                    )
            except Busy:
                report.busy += 1
            except StorageError as error:
                await db.rollback()
                report.failed += 1
                # A folder that is gone is the office's doing, seen every pass: a
                # warning. Drive failing is ours to look at: an error (AGENTS.md).
                gone = error.problem in (StorageProblem.NOT_FOUND, StorageProblem.NO_ACCESS)
                log.log(
                    logging.WARNING if gone else logging.ERROR,
                    "maintenance: scanning files of %s/%s failed: %s %s",
                    tenant_id,
                    project_id,
                    error.problem,
                    error.detail,
                )
            except Exception:
                # Anything else is a bug in this project's work: logged with its
                # traceback, and the pass goes on to the others (and records itself).
                await db.rollback()
                report.failed += 1
                log.exception("maintenance: project %s/%s failed", tenant_id, project_id)


async def run_maintenance(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings,
    google,
    sender: EmailSender | None = None,
    budget: float | None = None,
    whatsapp: WhatsAppSender | None = None,
    bucket: Callable[[], Awaitable[Bucket]] | None = None,
) -> Report:
    """One pass over every active office: new files, meeting reminders, then the
    emails that are due (none without a `sender`) and their WhatsApp messages
    (none without `whatsapp`). With a `budget` in seconds, no new project starts
    after it: each project's work is saved as it finishes, and the rest is the
    next pass's (section 4: bounded work). `bucket` opens the file bucket, for
    the offices on it (A50): uploads that arrived unreported are finished."""
    async with sessionmaker() as db:
        offices = list(
            await db.scalars(select(Tenant.id).where(Tenant.status == TenantStatus.ACTIVE))
        )
        rules = await notices.current(db)  # "Avisos" (A48), as they are for this pass
    report = Report()
    deadline = time.monotonic() + budget if budget is not None else float("inf")
    random.shuffle(offices)
    for tenant_id in offices:
        try:
            await _scan_office(
                sessionmaker,
                settings,
                google,
                sender,
                tenant_id,
                report,
                deadline,
                whatsapp,
                rules,
                bucket,
            )
        except Exception:
            # One office's trouble (once, a time zone Python doesn't know) is that
            # office's: logged with its traceback, and the others still get their pass.
            report.failed_offices += 1
            log.exception("maintenance: office %s failed", tenant_id)
    log.info("maintenance: %s", report)
    await _record(sessionmaker, report)
    return report


async def _record(sessionmaker, report: Report) -> None:
    """When it ran, and when it last ran to the end (plan section 4)."""
    now = datetime.now(UTC)
    # Every project done by this pass: none left, failed, or held by another pass.
    complete = not (report.unfinished or report.failed or report.failed_offices or report.busy)
    values = {"last_run_at": now, "last_report": asdict(report)}
    async with sessionmaker() as db:
        await db.execute(
            insert(MaintenanceRun)
            .values(id=1, last_success_at=now if complete else None, **values)
            .on_conflict_do_update(
                index_elements=[MaintenanceRun.id],
                set_=values | ({"last_success_at": now} if complete else {}),
            )
        )
        await db.commit()
