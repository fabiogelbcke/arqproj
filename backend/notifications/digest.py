"""Client email updates (A12, A32, plan section 14): a project's changes gathered
into one email, sent once things have been quiet.

Each maintenance pass, for each published project:

1. Changes not yet in an email (all but notes, A32) join the project's open batch.
2. The batch is due 45 minutes after its last change, or 2 hours after its first
   (by default: "Configurações" → "Avisos" sets both, A48). A change made
   between two passes, before the batch came due, joins it first.
3. Just before sending: the project must still be published, files must still be
   on its page and unchanged for a minute (section 11's settling check), and the
   address still subscribed; outside production, only the office's own staff.
   While the office's Drive is disconnected its pages are offline: the email waits.
   Nothing left to say, or nobody to say it to: the batch is dropped.
4. One email per address, each with its own idempotency key and recorded as sent,
   so a retry never sends twice. A failure is retried on the next pass.
5. The same news as one WhatsApp message to each subscribed number, in offices
   with WhatsApp (A47, whatsapp_updates.py).
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from html import escape
from pathlib import Path
from string import Template

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.comments.threads import office_said, still_said
from backend.files import listing
from backend.notifications import whatsapp_updates
from backend.notifications.email import Email, EmailError, EmailSender
from backend.notifications.events import CLIENT_VISIBLE
from backend.notifications.models import (
    BatchState,
    DeliveryStatus,
    EventKind,
    NotificationBatch,
    NotificationDelivery,
    ProjectEvent,
    ProjectRecipient,
    RecipientStatus,
)
from backend.notifications.notices import DEFAULT, Notices
from backend.notifications.office import Office
from backend.notifications.texts import t
from backend.notifications.whatsapp import WhatsAppSender
from backend.projects.enums import ProjectStatus
from backend.projects.models import Meeting, Project, ProjectSlug, ProjectStage
from backend.security import keys
from backend.settings import Settings
from backend.storage.models import StorageConnection
from backend.tenancy.models import FileStore, Locale, Tenant
from backend.web.page_files import _in_project, stage_groups
from backend.web.page_stages import _title

log = logging.getLogger(__name__)

SETTLE = timedelta(minutes=1)  # section 11: a file still changing waits
EMAILED = [kind for kind in EventKind if kind is not EventKind.NOTE_CHANGED]  # A32
MEETINGS = {EventKind.MEETING_SCHEDULED, EventKind.MEETING_CHANGED, EventKind.MEETING_CLEARED}
PROGRESS = {EventKind.STAGE_COMPLETED: 1, EventKind.STAGE_REOPENED: -1}
MAX_ATTEMPTS = 5  # then that address is given up on for this email (logged)
UNSUBSCRIBE_PURPOSE = "unsubscribe"
# Inline styles only: email programs ignore stylesheets.
TEMPLATE = Template((Path(__file__).parent / "templates" / "update.html").read_text("utf-8"))


# -- unsubscribe links ----------------------------------------------------------------


def _hashed(email: str) -> str:
    return hashlib.sha256(email.encode()).hexdigest()[:24]


def unsubscribe_token(settings: Settings, project_id: uuid.UUID, email: str) -> str:
    """The project and the address, never a row: an old email's link keeps working
    even if staff removed the address and added it back (section 14)."""
    plain = json.dumps({"p": str(project_id), "e": email})
    return keys.encrypt(settings.app_secret, UNSUBSCRIBE_PURPOSE, plain)


def unsubscribing(settings: Settings, token: str) -> tuple[uuid.UUID, str] | None:
    try:
        found = json.loads(keys.decrypt(settings.app_secret, UNSUBSCRIBE_PURPOSE, token))
        return uuid.UUID(found["p"]), str(found["e"])
    except (keys.BadToken, ValueError, KeyError, TypeError):
        return None


# -- batches --------------------------------------------------------------------------


async def open_batch(db: AsyncSession, project: Project) -> NotificationBatch | None:
    return await db.scalar(
        select(NotificationBatch).where(
            NotificationBatch.project_id == project.id, NotificationBatch.state == BatchState.OPEN
        )
    )


UNSENT = (BatchState.OPEN, BatchState.SENDING)


async def to_send(
    db: AsyncSession, project: Project, now: datetime, notices: Notices = DEFAULT
) -> list[NotificationBatch]:
    """Batches going out: any still sending (retried as they are), then the open
    one if it has come due."""
    await _join_before_due(db, project, notices)
    batches = list(
        await db.scalars(
            select(NotificationBatch)
            .where(NotificationBatch.project_id == project.id, NotificationBatch.state.in_(UNSENT))
            .order_by(NotificationBatch.first_event_at)
        )
    )
    return [b for b in batches if b.state is BatchState.SENDING or is_due(b, now, notices)]


async def drop_unsent(db: AsyncSession, project: Project) -> None:
    """Every change not yet emailed is never emailed: those already in a batch, and
    those made since the last pass (archived minutes after a change)."""
    await gather(db, project)
    for batch in await db.scalars(
        select(NotificationBatch).where(
            NotificationBatch.project_id == project.id, NotificationBatch.state.in_(UNSENT)
        )
    ):
        batch.state, batch.closed_at = BatchState.DROPPED, datetime.now(batch.first_event_at.tzinfo)


async def _loose(db: AsyncSession, project: Project) -> list[ProjectEvent]:
    """Changes not yet in an email, oldest first."""
    return list(
        await db.scalars(
            select(ProjectEvent)
            .where(
                ProjectEvent.project_id == project.id,
                ProjectEvent.batch_id.is_(None),
                ProjectEvent.kind.in_(EMAILED),
            )
            .order_by(ProjectEvent.occurred_at)
        )
    )


async def _join_before_due(db: AsyncSession, project: Project, notices: Notices) -> None:
    """Changes made since the last pass but before the open batch came due join it
    first: it was not quiet for 45 minutes after all (A12), so it is due later, as
    one email (still within its 2 hours). Changes after it came due wait their turn."""
    batch = await open_batch(db, project)
    if batch is None:
        return
    for event in await _loose(db, project):
        if event.occurred_at >= due_at(batch, notices):
            break
        event.batch_id = batch.id
        batch.last_event_at = max(batch.last_event_at, event.occurred_at)


async def gather(db: AsyncSession, project: Project) -> NotificationBatch | None:
    """Changes not yet in an email join the project's open batch (made if none)."""
    batch = await open_batch(db, project)
    loose = await _loose(db, project)
    if loose:
        if batch is None:
            batch = NotificationBatch(
                project_id=project.id,
                first_event_at=loose[0].occurred_at,
                last_event_at=loose[-1].occurred_at,
            )
            db.add(batch)
            await db.flush()
        else:
            batch.last_event_at = max(batch.last_event_at, loose[-1].occurred_at)
        for event in loose:
            event.batch_id = batch.id
    return batch


def due_at(batch: NotificationBatch, notices: Notices = DEFAULT) -> datetime:
    """The quiet period after its last change, or the maximum hold after its first
    (A12; 45 minutes and 2 hours by default, A48)."""
    return min(batch.last_event_at + notices.quiet, batch.first_event_at + notices.hold)


def is_due(batch: NotificationBatch, now: datetime, notices: Notices = DEFAULT) -> bool:
    return now >= due_at(batch, notices)


# -- who gets it ----------------------------------------------------------------------


async def subscribed(
    db: AsyncSession, settings: Settings, office: Office, project: Project
) -> set[str]:
    """Who may get the project's emails now: subscribed, and outside production
    the office's staff only (section 14)."""
    return {
        r.email
        for r in await db.scalars(
            select(ProjectRecipient).where(
                ProjectRecipient.project_id == project.id,
                ProjectRecipient.status == RecipientStatus.SUBSCRIBED,
            )
        )
        if not settings.email_staff_only or r.email in office.staff
    }


# -- what it says ---------------------------------------------------------------------


class Wait(Exception):
    """Not now: a file is still changing, or the office's files or pages can't be
    read (why, for the log)."""


async def _on_bucket(db: AsyncSession, project: Project) -> bool:
    store = await db.scalar(select(Tenant.file_store).where(Tenant.id == project.tenant_id))
    return store is FileStore.BUCKET


async def _visible_files(db: AsyncSession, storage, project: Project) -> dict:
    """Every file the page shows now, by identity, with the stage it is in now."""
    inside = await _in_project(storage, project)
    stages = (
        await db.execute(
            select(ProjectStage.position, ProjectStage.folder_id)
            .where(ProjectStage.project_id == project.id, ProjectStage.folder_id.is_not(None))
            .order_by(ProjectStage.position)
        )
    ).all()
    visible = {}
    for position, folder in stages:
        if folder in inside:
            for _group, _listed, items in await stage_groups(storage, folder):
                for item in items:
                    visible.setdefault(item.identity, (position, item))
    return visible


@dataclass(frozen=True)
class StageNews:
    """One stage's changes, for messages that word them their own way (A47)."""

    name: str | None  # its current title; None if the stage was removed meanwhile
    files: int  # new files still on the page
    progress: str | None  # "completed", "reopened" or None


@dataclass
class Summary:
    """An email's news: each stage's changes (its title, then phrases such as
    "3 arquivos enviados"), and the rest (the project, the meeting) as sentences.
    The same news as data (`news`, `project_completed`, `meeting`) for WhatsApp."""

    stages: list[tuple[str, list[str]]] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    news: list[StageNews] = field(default_factory=list)
    project_completed: bool = False
    # ("scheduled" | "changed", title, starts in the office's zone) or ("cleared", title, None)
    meeting: tuple[str, str, datetime | None] | None = None

    def __bool__(self) -> bool:
        return bool(self.stages or self.others)


def _joined(locale, phrases: list[str]) -> str:
    """ "a", "a e b", "a, b e c"."""
    if len(phrases) == 1:
        return phrases[0]
    return ", ".join(phrases[:-1]) + t(locale, "and") + phrases[-1]


async def summarize(
    db: AsyncSession,
    storage,
    project: Project,
    events: list[ProjectEvent],
    office: Office,
    now: datetime,
) -> Summary:
    """What the email says, as things are now (section 14: a file taken down
    meanwhile is left out; several meeting changes read as the latest): each
    stage's changes, in general terms ("3 arquivos enviados", no file names:
    Fabio, 26 Oct 2026), then the project and the meeting. The office's comments
    (A49) count under the stage they are on, or their file is in now."""
    locale = office.locale
    summary = Summary()
    changes: dict[int, list[str]] = {}  # by stage position
    counts: dict[int, int] = {}
    progress: dict[int, str] = {}
    files = [e for e in events if e.kind is EventKind.FILE_PUBLISHED]
    said = [e for e in events if e.kind is EventKind.OFFICE_COMMENTED]
    if said:
        # Only comments still shown: one removed since is no news.
        shown = await office_said(db, project.id)
        said = [e for e in said if still_said(shown, e)]
    visible = {}
    if files or any(e.item_id is not None for e in said):
        if await _on_bucket(db, project):
            # A version is listed only once it is all there: nothing to settle.
            places = await listing.shown_places(db, project.id)
            visible = {item_id: (position, None) for item_id, position in places.items()}
        elif storage is None:
            raise Wait("the office's files can't be read")  # nor can the page's
        else:
            visible = await _visible_files(db, storage, project)
    if files:
        # As the page shows them now: renamed or moved meanwhile, by their current
        # name and stage; taken down, left out (section 14).
        shown = {e.item_id: visible[e.item_id] for e in files if e.item_id in visible}
        # Changed in the last minute: still changing. A time ahead of ours (a
        # computer's wrong clock, kept by Drive's sync) is not a change happening
        # now, and would otherwise hold the email back for good. "Ours" is read
        # after the listing: a file changed while Drive was being read still waits.
        listed = datetime.now(UTC)
        if any(
            item is not None and listed - SETTLE < item.modified_at <= listed
            for _position, item in shown.values()
        ):
            raise Wait("a file changed in the last minute")
        for position, _item in shown.values():
            counts[position] = counts.get(position, 0) + 1
        for position, count in counts.items():
            changes.setdefault(position, []).append(t(locale, "filesSent", count=count))
    # Progress as it is now: a stage reopened, or a project reopened, within the
    # quiet period is no news (section 14). Reordered meanwhile, a stage keeps its
    # identity; a removed one takes its news with it.
    stages = {
        s.id: s
        for s in await db.scalars(select(ProjectStage).where(ProjectStage.project_id == project.id))
    }
    # Each stage completed or reopened (0032, 0033), once, if it differs from how
    # it stood before this email's changes: they alternate, so whichever happened
    # more often says which way it went (not their order: they may share a time).
    turns: dict[uuid.UUID, int] = {}
    for e in events:
        if e.kind in PROGRESS and e.stage_id in stages:
            turns[e.stage_id] = turns.get(e.stage_id, 0) + PROGRESS[e.kind]
    for stage in (stages[i] for i in turns):
        completed = stage.completed_at is not None
        if turns[stage.id] == (1 if completed else -1):
            key = "markedCompleted" if completed else "markedReopened"
            changes.setdefault(stage.position, []).append(t(locale, key))
            progress[stage.position] = "completed" if completed else "reopened"
    # By position, under each stage's current title; files in a stage removed
    # meanwhile are on the page under no stage, and say so by number.
    # Comments on a stage, or on a file the page still shows, where it is now.
    noted: dict[int, int] = {}
    for e in said:
        if e.stage_id is not None:
            position = stages[e.stage_id].position if e.stage_id in stages else None
        else:
            position = visible[e.item_id][0] if e.item_id in visible else None
        if position is not None:
            noted[position] = noted.get(position, 0) + 1
    for position, count in noted.items():
        changes.setdefault(position, []).append(t(locale, "officeComments", count=count))
    by_position = {s.position: s for s in stages.values()}
    for position in sorted(changes):
        stage = by_position.get(position)
        name = await _title(db, stage, locale) if stage else None
        title = f"{position:02d} {name}" if stage else f"{position:02d}"
        summary.stages.append((title, changes[position]))
        summary.news.append(StageNews(name, counts.get(position, 0), progress.get(position)))
    if project.status is ProjectStatus.COMPLETED and any(
        e.kind is EventKind.PROJECT_COMPLETED for e in events
    ):
        summary.others.append(t(locale, "completed"))
        summary.project_completed = True
    meetings = [e for e in events if e.kind in MEETINGS]
    if meetings:
        upcoming = await db.scalar(
            select(Meeting)
            .where(Meeting.project_id == project.id, Meeting.ends_at > now)
            .order_by(Meeting.starts_at)
            .limit(1)
        )
        if upcoming is not None:
            when = upcoming.starts_at.astimezone(office.zone)
            # The date as the language writes it ("02/03/2026", in English "03/02/2026"),
            # as the portfolio page does.
            day = "%d/%m/%Y" if locale is Locale.PT_BR else "%m/%d/%Y"
            new = any(e.kind is EventKind.MEETING_SCHEDULED for e in meetings)
            summary.meeting = ("scheduled" if new else "changed", upcoming.title, when)
            summary.others.append(
                t(
                    locale,
                    "meetingScheduled" if new else "meetingChanged",
                    title=upcoming.title,
                    when=t(locale, "when", date=when.strftime(day), time=when.strftime("%H:%M")),
                )
            )
        elif (cleared := [e for e in meetings if e.kind is EventKind.MEETING_CLEARED]) and not any(
            e.kind is EventKind.MEETING_SCHEDULED for e in meetings
        ):
            # Only a meeting the client heard of: one scheduled and cancelled within
            # this quiet period was never news (section 14).
            summary.others.append(t(locale, "meetingCleared", title=cleared[-1].title))
            summary.meeting = ("cleared", cleared[-1].title, None)
    return summary


def email_header(office: Office) -> str:
    """The office's logo, else its name, atop its emails."""
    if office.logo_url:
        return (
            f'<img src="{escape(office.logo_url)}" alt="{escape(office.name)}" height="40" '
            'style="height:40px;max-width:200px;display:block">'
        )
    return f'<strong style="font-size:18px">{escape(office.name)}</strong>'


def render(
    office: Office, project: Project, link: str, summary: Summary, unsubscribe: str
) -> tuple[str, str]:
    """The email as HTML (inline styles: email programs ignore stylesheets) and as
    plain text. One stage changed reads as a sentence; several, as a list."""
    locale = office.locale
    intro = t(locale, "intro", project=project.name)
    why = t(locale, "why", office=office.name, project=project.name)
    header = email_header(office)
    p = '<p style="margin:0 0 12px">{}</p>'
    html_parts: list[str] = []
    text_parts: list[str] = []
    if len(summary.stages) == 1:
        [(stage, phrases)] = summary.stages
        sentence = t(locale, "stageUpdated", stage=stage, changes=_joined(locale, phrases))
        html_parts.append(p.format(escape(sentence)))
        text_parts.append(sentence)
    elif summary.stages:
        lead = t(locale, "stagesUpdated")
        rows = [f"{stage}: {_joined(locale, phrases)}" for stage, phrases in summary.stages]
        items = "".join(f'<li style="margin:0 0 6px">{escape(row)}</li>' for row in rows)
        html_parts.append(p.format(escape(lead)))
        html_parts.append(f'<ul style="margin:0 0 12px;padding-left:20px">{items}</ul>')
        text_parts.extend([lead, *(f"- {row}" for row in rows)])
    for other in summary.others:
        html_parts.append(p.format(escape(other)))
        text_parts.append(other)
    html = TEMPLATE.substitute(
        lang=locale.value,
        header=header,
        intro=escape(intro),
        body="".join(html_parts),
        link=escape(link),
        open=escape(t(locale, "open")),
        why=escape(why),
        unsubscribe=escape(unsubscribe),
        unsubscribe_label=escape(t(locale, "unsubscribe")),
    )
    text = "\n".join(
        [
            office.name,
            "",
            intro,
            "",
            *text_parts,
            "",
            f"{t(locale, 'open')}: {link}",
            "",
            why,
            f"{t(locale, 'unsubscribe')}: {unsubscribe}",
        ]
    )
    return html, text


# -- sending --------------------------------------------------------------------------


async def deliver(
    db: AsyncSession,
    settings: Settings,
    sender: EmailSender,
    storage,
    office: Office,
    project: Project,
    batch: NotificationBatch,
    now: datetime,
    whatsapp: WhatsAppSender | None = None,
    notices: Notices = DEFAULT,
) -> int:
    """Send a due batch; how many emails went. A batch with a failure stays
    `sending`, retried by the next pass for the addresses it started with."""

    if project.status not in CLIENT_VISIBLE or project.deleted_at is not None:
        batch.state, batch.closed_at = BatchState.DROPPED, now
        return 0
    events = list(
        await db.scalars(
            select(ProjectEvent)
            .where(ProjectEvent.batch_id == batch.id)
            .order_by(ProjectEvent.occurred_at)
        )
    )
    # Disconnected ("Desconectar"), the office's pages are offline (plan section 9):
    # nothing goes, and nothing is dropped, until it reconnects.
    connection = await db.scalar(select(StorageConnection))
    if (
        connection is not None
        and connection.disconnected
        and not await _on_bucket(db, project)  # which needs no Drive (A50)
    ):
        raise Wait("the office disconnected Drive: its pages are offline")
    summary = await summarize(db, storage, project, events, office, now)  # may Wait
    allowed = await subscribed(db, settings, office, project)
    # No WhatsApp sender (not set up): no messages are started that can't go.
    phones = await whatsapp_updates.receivers(db, settings, office, project) if whatsapp else set()
    if batch.state is BatchState.OPEN:
        if not summary or not (allowed or phones):
            batch.state, batch.closed_at = BatchState.DROPPED, now
            return 0
        # Going out: frozen from now on. Later changes start a new batch, and its
        # addresses are fixed: one added later never gets this old news.
        batch.state = BatchState.SENDING
        for email in sorted(allowed):
            db.add(
                NotificationDelivery(batch_id=batch.id, email=email, status=DeliveryStatus.PENDING)
            )
        whatsapp_updates.start(db, batch, phones)
        await db.flush()
    elif not summary:
        batch.state, batch.closed_at = BatchState.DROPPED, now
        return 0
    slug = await db.scalar(
        select(ProjectSlug.slug).where(ProjectSlug.project_id == project.id, ProjectSlug.is_current)
    )
    # Tagged so page analytics (A39) can tell visits that came from an update email.
    link = f"{office.base}/{slug}?utm_source=email&utm_medium=update"
    deliveries = list(
        await db.scalars(
            select(NotificationDelivery)
            .where(NotificationDelivery.batch_id == batch.id)
            .order_by(NotificationDelivery.email)
        )
    )
    sent, pending = 0, False
    for delivery in deliveries:
        if delivery.status is DeliveryStatus.SENT or delivery.attempts >= MAX_ATTEMPTS:
            continue
        if delivery.email not in allowed:
            continue  # unsubscribed (or removed) since it started: not sent
        token = unsubscribe_token(settings, project.id, delivery.email)
        unsubscribe = f"{office.base}/api/emails/unsubscribe/{token}"
        html, text = render(office, project, link, summary, unsubscribe)
        delivery.attempts += 1
        try:
            delivery.provider_id = await sender.send(
                Email(
                    sender=office.sender,
                    to=delivery.email,
                    subject=t(office.locale, "subject", project=project.name),
                    html=html,
                    text=text,
                    reply_to=office.reply_to,
                    # The address hashed: Resend keeps keys in its logs.
                    idempotency_key=f"batch-{batch.id}-{_hashed(delivery.email)}",
                    # Gmail's and Outlook's own "unsubscribe" button (RFC 8058).
                    headers={
                        "List-Unsubscribe": f"<{unsubscribe}>",
                        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                    },
                )
            )
            delivery.status = DeliveryStatus.SENT
            sent += 1
        except EmailError as error:
            delivery.status = DeliveryStatus.FAILED
            # AGENTS.md: the detail in the log at ERROR, with office and operation.
            log.error(
                "emails: sending batch %s of %s/%s failed (attempt %s): %s",
                batch.id,
                project.tenant_id,
                project.id,
                delivery.attempts,
                error.detail,
            )
            pending = pending or delivery.attempts < MAX_ATTEMPTS
    messages, waiting = await whatsapp_updates.send_batch(
        db,
        settings,
        whatsapp,
        office,
        project,
        batch,
        summary,
        phones,
        notices.whatsapp,
    )
    if messages:
        log.info(
            "whatsapp: batch %s of %s/%s went to %s numbers",
            batch.id,
            project.tenant_id,
            project.id,
            messages,
        )
    pending = pending or waiting
    if not pending:
        batch.state, batch.closed_at = BatchState.SENT, now
    return sent
