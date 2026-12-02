"""Proposals in the painel (A42): the generator, its versions and presets.

    GET   /api/proposals                       the Propostas tab: open, accepted, declined
    GET   /api/projects/{id}/proposal          what the generator starts from
    POST  /api/projects/{id}/proposal/preview  the PDF of what is on screen, unsaved
    POST  /api/projects/{id}/proposals         save it as the next version
    GET   /api/projects/{id}/proposals/{v}/pdf a saved version's PDF (staff)
    POST  /api/projects/{id}/accept-proposal   "Proposta aceita": the project goes live
    PUT   /api/proposal-presets                the office's services, the whole list
    PATCH /api/proposal-defaults               the office's opening and observations

Anyone signed in may use them (A42: every staff member for now). Saving a proposal
also fills in the office's address, city, phone, WhatsApp, email and signing
architect where the office has none yet, so they are asked for once. An owner may
also replace the ones already set, when asked on saving (`update_office`).
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from enum import StrEnum
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.engine import get_tenant_session
from backend.identity.emails import is_email, tidy_email
from backend.identity.models import User
from backend.office.models import LogoType, OfficeProfile
from backend.office.profile import profile as load_profile
from backend.projects.enums import DetailKey, ProjectStatus
from backend.projects.models import Project, ProjectDetail, ProjectSlug
from backend.projects.stages import BuiltinText, builtin_texts, stage_texts
from backend.proposals.content import (
    AMOUNT_MAX,
    INTRO_MAX,
    LOCATION_MAX,
    NOTES_MAX,
    SERVICES_MAX,
    ProposalContent,
    Service,
    in_words,
    money,
)
from backend.proposals.models import (
    SERVICE_DESCRIPTION_MAX,
    Proposal,
    ProposalServicePreset,
)
from backend.proposals.pdf import date_line, fill, render, texts, work_line
from backend.storage.base import StorageError
from backend.storage.connections import storage_for
from backend.storage.models import StorageConnection
from backend.tenancy.models import Locale
from backend.tenancy.resolve import CurrentTenant, current_tenant
from backend.web.access import locked_changeable_project, refuse_unless_owner
from backend.web.auth import CurrentStaff, current_staff, require_csrf
from backend.web.errors import ApiError, ErrorCode, documented
from backend.web.projects import ProjectSummary, summaries

log = logging.getLogger(__name__)
# The office's services are saved one at a time (change_presets).
_LOCK_PRESETS = text(
    "SELECT pg_advisory_xact_lock(hashtext('proposal-presets'), hashtext(:tenant))"
)


router = APIRouter(prefix="/api")

PDF_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
}


# -- shared with the client page -------------------------------------------------


def in_proposal(project: Project) -> bool:
    """The client page shows only the proposal: a proposal still open, or one
    archived without being accepted."""
    return project.status is ProjectStatus.PROPOSAL or (
        project.status is ProjectStatus.ARCHIVED and project.archived_from is ProjectStatus.PROPOSAL
    )


# A proposal not accepted (open or declined) that staff archived: its page is
# offline for clients, as if it never existed, until it is unarchived (2 Dec 2026).
# Accepted ones keep their page: it is the project's now.
ARCHIVED_OFFLINE = Project.proposal_archived_at.is_not(None) & (
    (Project.status == ProjectStatus.PROPOSAL)
    | (
        (Project.status == ProjectStatus.ARCHIVED)
        & (Project.archived_from == ProjectStatus.PROPOSAL)
    )
)


async def latest(db: AsyncSession, project_id: uuid.UUID) -> Proposal | None:
    return await db.scalar(
        select(Proposal)
        .where(Proposal.project_id == project_id)
        .order_by(Proposal.version.desc())
        .limit(1)
    )


async def logo_bytes(
    request: Request, db: AsyncSession, found: OfficeProfile | None
) -> bytes | None:
    """The office's logo for a PDF: an SVG logo's PNG (PDF readers draw no SVG).
    None without one, or when storage can't give it: the PDF shows the name."""
    if found is None or found.logo_file_id is None:
        return None
    file_id = found.logo_png_file_id if found.logo_type is LogoType.SVG else found.logo_file_id
    connection = await db.scalar(select(StorageConnection))
    if file_id is None or connection is None:
        return None
    try:
        google = getattr(request.app.state, "google", None)  # set up at app start
        storage = storage_for(connection, request.app.state.settings, google)
        download = await storage.download(await storage.get(file_id))
        try:
            return b"".join([chunk async for chunk in download.chunks])
        finally:
            await download.aclose()
    except StorageError as error:
        log.warning("proposal logo unavailable: %s %s", error.problem, error.detail)
        return None


async def pdf_response(
    request: Request,
    db: AsyncSession,
    tenant: CurrentTenant,
    project: Project,
    content: ProposalContent,
    download: bool,
    headers: dict[str, str] | None = None,
) -> Response:
    found = await load_profile(db)
    pdf = render(
        content,
        office_name=found.display_name if found else tenant.name,
        project_name=project.name,
        logo=await logo_bytes(request, db, found),
        locale=tenant.locale,
    )
    name = fill(texts(tenant.locale)["pdf"]["fileName"], name=project.name)
    # The name as typed (UTF-8), and a plain one for older browsers.
    plain = name.encode("ascii", "ignore").decode().replace('"', "")
    disposition = f'{"attachment" if download else "inline"}; filename="{plain}"; '
    disposition += f"filename*=UTF-8''{quote(name)}"
    return Response(
        pdf,
        media_type="application/pdf",
        headers={**PDF_HEADERS, **(headers or {}), "Content-Disposition": disposition},
    )


class ServiceOut(BaseModel):
    title: str
    description: str


class PaymentOut(BaseModel):
    amount: str  # "R$ 5.800,00", in the office's language
    when: str


class ProposalOut(BaseModel):
    """The latest proposal, ready to show on the page (A42)."""

    version: int
    date_line: str  # "Joinville, 7 de outubro de 2026"
    client_name: str
    # "Local: … · Área: 380 m²", under the client's name in the letter and under the
    # date on the client's page; "" without either.
    work_line: str
    intro: str
    services: list[ServiceOut]
    fee: str  # "" while the generator has no fee yet
    fee_in_words: str
    payments: list[PaymentOut]
    not_included: list[str]
    notes: str
    signatory: str
    address: str
    phone: str
    whatsapp: str
    email: str
    pdf_url: str  # changes with each version, so browsers fetch the new one


def proposal_out(content: ProposalContent, version: int, locale: Locale, url: str) -> ProposalOut:
    """The proposal, ready to show on a page."""
    return ProposalOut(
        version=version,
        date_line=date_line(content, locale),
        client_name=content.client_name,
        work_line=work_line(content, locale),
        intro=content.intro,
        services=[ServiceOut(title=s.title, description=s.description) for s in content.services],
        fee=money(content.fee, locale) if content.fee else "",
        fee_in_words=in_words(content.fee, locale) if content.fee else "",
        payments=[
            PaymentOut(amount=money(p.amount, locale), when=p.when) for p in content.payments
        ],
        not_included=content.not_included,
        notes=content.notes,
        signatory=content.signatory,
        address=content.address,
        phone=content.phone,
        whatsapp=content.whatsapp,
        email=content.email,
        pdf_url=url,
    )


# -- the generator ----------------------------------------------------------------


class PresetOut(BaseModel):
    title: str
    description: str


class VersionOut(BaseModel):
    version: int
    created_at: datetime
    created_by: str | None  # the staff member's name


class ProposalStart(ProposalContent):
    """What the generator opens with: the latest version, or a new proposal from
    the office's details and defaults. Without a version, no fee yet."""

    fee: int | None = Field(default=None, gt=0, le=AMOUNT_MAX)  # type: ignore[assignment]
    services: list[Service] = Field(default=[], max_length=SERVICES_MAX)


class OfficeDetailsOut(BaseModel):
    address: str
    city: str
    phone: str
    whatsapp: str
    email: str
    signatory: str


class GeneratorOut(BaseModel):
    project_id: uuid.UUID
    project_name: str
    slug: str
    status: ProjectStatus
    row_version: int
    start: ProposalStart
    versions: list[VersionOut]  # newest first
    presets: list[PresetOut]  # the office's services, or the built-in list
    project_type: str
    # Each built-in stage's description in the type's words: a new proposal's first
    # step makes the stages chosen its services (2 Nov 2026).
    stage_about: dict[str, str]
    # The office's details as set: a blank one is filled in from the next saved proposal.
    office: OfficeDetailsOut
    # The office's own opening and observations, else the built-in ones.
    default_intro: str
    default_notes: str


def _defaults(found: OfficeProfile | None, locale: Locale) -> tuple[str, str]:
    built_in = texts(locale)["defaults"]
    intro = found.proposal_intro if found and found.proposal_intro is not None else None
    notes = found.proposal_notes if found and found.proposal_notes is not None else None
    return (
        intro if intro is not None else built_in["intro"],
        notes if notes is not None else built_in["notes"],
    )


async def presets(db: AsyncSession, locale: Locale) -> list[PresetOut]:
    own = list(
        await db.scalars(select(ProposalServicePreset).order_by(ProposalServicePreset.position))
    )
    if own:
        return [PresetOut(title=p.title, description=p.description) for p in own]
    return [PresetOut(**service) for service in texts(locale)["defaults"]["services"]]


def _office(found: OfficeProfile | None) -> OfficeDetailsOut:
    return OfficeDetailsOut(
        address=(found and found.address) or "",
        city=(found and found.city) or "",
        phone=(found and found.phone) or "",
        whatsapp=(found and found.whatsapp) or "",
        email=(found and found.contact_email) or "",
        signatory=(found and found.signatory) or "",
    )


async def _project(db: AsyncSession, project_id: uuid.UUID) -> Project:
    query = select(Project).where(Project.id == project_id, Project.deleted_at.is_(None))
    project = await db.scalar(query)
    if project is None:
        raise ApiError(404, ErrorCode.PROJECT_NOT_FOUND)
    return project


async def _work(db: AsyncSession, project_id: uuid.UUID) -> tuple[str, float | None]:
    """A new proposal's location and area, from the project's details when it
    has them: its location, and its total area, else its built one."""
    found = {
        key: (text, number)
        for key, text, number in await db.execute(
            select(ProjectDetail.key, ProjectDetail.value_text, ProjectDetail.value_number).where(
                ProjectDetail.project_id == project_id
            )
        )
    }
    location = (found.get(DetailKey.LOCATION) or ("", None))[0] or ""
    areas = (found.get(key, ("", None))[1] for key in (DetailKey.TOTAL_AREA, DetailKey.BUILT_AREA))
    area = next((a for a in areas if a), None)
    return location[:LOCATION_MAX], float(area) if area and area > 0 else None


def _today(tenant: CurrentTenant) -> date:
    try:
        return datetime.now(ZoneInfo(tenant.timezone)).date()
    except (KeyError, ValueError):
        return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


# -- the Propostas tab ------------------------------------------------------------


class ProposalState(StrEnum):
    OPEN = "open"  # still a proposal: "Ativas"
    ACCEPTED = "accepted"  # "Proposta aceita": a project now
    DECLINED = "declined"  # "Recusada": archived while a proposal


class ProposalRow(BaseModel):
    project_id: uuid.UUID
    name: str
    client_name: str
    slug: str
    state: ProposalState
    # The latest saved version: None while none is saved yet.
    version: int | None
    saved_at: datetime | None
    fee: int | None  # centavos
    created_at: datetime
    row_version: int  # for "Recusada" and undoing it, as any project change
    # Put away under "Arquivadas", whatever its state (2 Dec 2026).
    archived: bool


# The Propostas tab's: open, declined (archived while a proposal), and accepted
# (active or completed, with a proposal saved).
LISTED = (
    (Project.status == ProjectStatus.PROPOSAL)
    | (
        (Project.status == ProjectStatus.ARCHIVED)
        & (Project.archived_from == ProjectStatus.PROPOSAL)
    )
    | (
        Project.status.in_([ProjectStatus.ACTIVE, ProjectStatus.COMPLETED])
        & exists().where(Proposal.project_id == Project.id)
    )
)


@router.get("/proposals", responses=documented(401))
async def proposal_list(
    _staff: CurrentStaff = Depends(current_staff),
    db: AsyncSession = Depends(get_tenant_session),
) -> list[ProposalRow]:
    """Every proposal: open ones, those accepted (projects now) and those declined;
    the most recently changed first."""
    rows = (
        await db.execute(
            select(Project, ProjectSlug.slug)
            .join(ProjectSlug, (ProjectSlug.project_id == Project.id) & ProjectSlug.is_current)
            .where(Project.deleted_at.is_(None), LISTED)
        )
    ).all()
    newest = {
        found.project_id: found
        for found in await db.scalars(
            select(Proposal)
            .where(Proposal.project_id.in_([project.id for project, _ in rows]))
            .order_by(Proposal.project_id, Proposal.version.desc())
            .ext(distinct_on(Proposal.project_id))
        )
    }

    def state(project: Project) -> ProposalState:
        if project.status is ProjectStatus.PROPOSAL:
            return ProposalState.OPEN
        if project.status is ProjectStatus.ARCHIVED:
            return ProposalState.DECLINED
        return ProposalState.ACCEPTED

    listed = []
    for project, slug in rows:
        found = newest.get(project.id)
        listed.append(
            ProposalRow(
                project_id=project.id,
                name=project.name,
                client_name=project.client_name,
                slug=slug,
                state=state(project),
                version=found.version if found else None,
                saved_at=found.created_at if found else None,
                fee=found.content.get("fee") if found else None,
                created_at=project.created_at,
                row_version=project.row_version,
                archived=project.proposal_archived_at is not None,
            )
        )
    return sorted(listed, key=lambda row: row.saved_at or row.created_at, reverse=True)


async def _first_services(
    db: AsyncSession,
    project: Project,
    locale: Locale,
    offered: list[PresetOut],
    builtins: list[BuiltinText],
) -> list[Service]:
    """A new proposal's services: its stages, the office's own among them (A42),
    each in the office's words for a service of that name, else the stage's
    description. Without stages (every new proposal since 2 Nov 2026, created
    without them), its type's usual stages; its first step lets staff choose others."""
    by_title = {p.title.strip().casefold(): p.description for p in offered}
    stages = [(row.title, row.about) for row in await stage_texts(db, project, locale)]
    if not stages:
        stages = [(row.title, row.about) for row in builtins if row.usual]
    return [
        Service(
            title=title,
            description=by_title.get(title.strip().casefold(), about or "")[
                :SERVICE_DESCRIPTION_MAX
            ],
        )
        for title, about in stages[:SERVICES_MAX]
    ]


@router.get("/projects/{project_id}/proposal", responses=documented(401, 404))
async def generator(
    project_id: uuid.UUID,
    _staff: CurrentStaff = Depends(current_staff),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> GeneratorOut:
    project = await _project(db, project_id)
    found = await load_profile(db)
    office = _office(found)
    intro, notes = _defaults(found, tenant.locale)
    offered = await presets(db, tenant.locale)
    builtins = await builtin_texts(db, project.project_type, tenant.locale)
    newest = await latest(db, project.id)
    if newest is not None:
        start = ProposalStart.model_validate(newest.content)
    else:
        location, area = await _work(db, project.id)
        start = ProposalStart(
            client_name=project.client_name,
            location=location,
            area=area,
            city=office.city,
            date=_today(tenant),
            intro=intro,
            services=await _first_services(db, project, tenant.locale, offered, builtins),
            notes=notes,
            signatory=office.signatory,
            address=office.address,
            phone=office.phone,
            whatsapp=office.whatsapp,
            email=office.email,
        )
    slug = await db.scalar(
        select(ProjectSlug.slug).where(ProjectSlug.project_id == project.id, ProjectSlug.is_current)
    )
    versions = [
        VersionOut(version=version, created_at=created_at, created_by=name)
        for version, created_at, name in await db.execute(
            select(Proposal.version, Proposal.created_at, User.name)
            .outerjoin(User, User.id == Proposal.created_by)
            .where(Proposal.project_id == project.id)
            .order_by(Proposal.version.desc())
        )
    ]
    return GeneratorOut(
        project_id=project.id,
        project_name=project.name,
        slug=slug or "",
        status=project.status,
        row_version=project.row_version,
        start=start,
        versions=versions,
        presets=offered,
        project_type=project.project_type,
        stage_about={row.key: row.about for row in builtins},
        office=office,
        default_intro=intro,
        default_notes=notes,
    )


@router.post(
    "/projects/{project_id}/proposal/preview",
    responses={**documented(401, 404, 422), 200: {"content": {"application/pdf": {}}}},
    response_class=Response,
)
async def preview(
    request: Request,
    project_id: uuid.UUID,
    body: ProposalContent,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    """What is on screen, as the PDF will be: nothing is saved."""
    project = await _project(db, project_id)
    return await pdf_response(request, db, tenant, project, body, download=False)


@router.post("/projects/{project_id}/proposal/preview-page", responses=documented(401, 404, 422))
async def preview_page(
    project_id: uuid.UUID,
    body: ProposalStart,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> ProposalOut:
    """What is on screen, as the client page will show it (amounts written out in
    the office's language): the generator's live preview. Nothing is saved."""
    await _project(db, project_id)
    return proposal_out(body, 0, tenant.locale, "")


async def _fill_office_details(
    db: AsyncSession, tenant: CurrentTenant, content: ProposalContent, replace: bool
) -> None:
    """The office's details from the proposal: those it has no value for yet, or,
    with `replace`, every one the proposal gives. A blank never clears one."""
    found = await load_profile(db)
    if found is None:
        found = OfficeProfile(display_name=tenant.name)
        db.add(found)
    for column, value in (
        ("address", content.address),
        ("city", content.city),
        ("phone", content.phone),
        ("whatsapp", content.whatsapp),
        ("signatory", content.signatory),
    ):
        if value and (replace or not getattr(found, column)):
            setattr(found, column, value)
    email = tidy_email(content.email)
    if email and is_email(email) and (replace or not found.contact_email):
        found.contact_email = email


@router.post(
    "/projects/{project_id}/proposals",
    status_code=201,
    responses=documented(401, 403, 404, 409, 422),
)
async def save(
    project_id: uuid.UUID,
    body: ProposalContent,
    update_office: bool = False,
    staff: CurrentStaff = Depends(require_csrf),
    # Locked until saved: two saves at once get consecutive versions.
    project: Project = Depends(locked_changeable_project),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> VersionOut:
    """The next version. The client page shows it at once (A42: no email)."""
    if update_office:
        refuse_unless_owner(staff)
    # Accepted, it is what the client agreed to: no new versions (Fabio, 29 Oct 2026).
    if project.status is not ProjectStatus.PROPOSAL:
        raise ApiError(409, ErrorCode.PROPOSAL_ACCEPTED)
    number = (
        await db.scalar(
            select(func.coalesce(func.max(Proposal.version), 0)).where(
                Proposal.project_id == project.id
            )
        )
    ) + 1
    saved = Proposal(
        project_id=project.id,
        version=number,
        content=body.model_dump(mode="json"),
        created_by=staff.user_id,
    )
    db.add(saved)
    await _fill_office_details(db, tenant, body, replace=update_office)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ApiError(409, ErrorCode.PROJECT_CHANGED) from None
    await db.refresh(saved)
    log.info("proposal v%s saved for project %s in %s", number, project.id, tenant.slug)
    return VersionOut(version=number, created_at=saved.created_at, created_by=staff.name)


@router.get(
    "/projects/{project_id}/proposals/{version}/pdf",
    responses={**documented(401, 404), 200: {"content": {"application/pdf": {}}}},
    response_class=Response,
)
async def version_pdf(
    request: Request,
    project_id: uuid.UUID,
    version: int,
    download: bool = False,
    _staff: CurrentStaff = Depends(current_staff),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> Response:
    project = await _project(db, project_id)
    found = await db.scalar(
        select(Proposal).where(Proposal.project_id == project.id, Proposal.version == version)
    )
    if found is None:
        raise ApiError(404, ErrorCode.PROPOSAL_NOT_FOUND)
    content = ProposalContent.model_validate(found.content)
    return await pdf_response(request, db, tenant, project, content, download)


class AcceptIn(BaseModel):
    row_version: int


class ArchiveIn(BaseModel):
    archived: bool


@router.put(
    "/projects/{project_id}/proposal-archived", status_code=204, responses=documented(401, 404)
)
async def archive(
    project_id: uuid.UUID,
    body: ArchiveIn,
    _staff: CurrentStaff = Depends(require_csrf),
    db: AsyncSession = Depends(get_tenant_session),
) -> None:
    """ "Arquivar" and "Desarquivar" in the Propostas tab: the proposal goes under
    "Arquivadas", or back to its group. Its outcome stays as it was; one not
    accepted is offline for clients meanwhile. Doing it twice changes nothing."""
    changed = await db.execute(
        update(Project)
        .where(Project.id == project_id, Project.deleted_at.is_(None), LISTED)
        .values(proposal_archived_at=func.now() if body.archived else None)
    )
    if changed.rowcount != 1:
        raise ApiError(404, ErrorCode.PROJECT_NOT_FOUND)
    await db.commit()


@router.post("/projects/{project_id}/accept-proposal", responses=documented(401, 404, 409, 422))
async def accept(
    project_id: uuid.UUID,
    body: AcceptIn,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> ProjectSummary:
    """ "Proposta aceita": the same record becomes the project, its page showing
    the work and the proposal as its "Proposta" stage. Accepting twice changes
    nothing; a proposal never saved can't be accepted (nothing to show)."""
    project = await _project(db, project_id)
    if project.status is ProjectStatus.PROPOSAL and await latest(db, project.id) is None:
        raise ApiError(422, ErrorCode.INVALID_STATUS_CHANGE)
    if project.status is ProjectStatus.PROPOSAL:
        accepted = await db.execute(
            update(Project)
            .where(
                Project.id == project.id,
                Project.status == ProjectStatus.PROPOSAL,
                Project.row_version == body.row_version,
            )
            # Accepted, it leaves "Arquivadas": its page is the project's now.
            .values(
                status=ProjectStatus.ACTIVE,
                row_version=Project.row_version + 1,
                proposal_archived_at=None,
            )
        )
        if accepted.rowcount != 1:  # archived or changed meanwhile
            raise ApiError(409, ErrorCode.PROJECT_CHANGED)
        await db.commit()
    elif project.status is not ProjectStatus.ACTIVE:
        raise ApiError(422, ErrorCode.INVALID_STATUS_CHANGE)  # completed, archived or draft
    db.expire_all()
    return (await summaries(db, tenant, only=project_id))[0]


# -- the office's presets and defaults --------------------------------------------


class PresetsIn(BaseModel):
    services: list[Service] = Field(max_length=SERVICES_MAX)


@router.put("/proposal-presets", responses=documented(401, 422))
async def change_presets(
    body: PresetsIn,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> list[PresetOut]:
    """The office's services, in order ("Salvar como padrão"). An empty list goes
    back to the built-in one. One save at a time: two at once would each insert
    their list after the other's delete (one service per place, 0057)."""
    await db.execute(_LOCK_PRESETS, {"tenant": str(tenant.id)})
    await db.execute(delete(ProposalServicePreset))
    for position, service in enumerate(body.services, start=1):
        db.add(
            ProposalServicePreset(
                position=position, title=service.title, description=service.description
            )
        )
    await db.commit()
    return await presets(db, tenant.locale)


class DefaultsIn(BaseModel):
    # None leaves it as it is; "" saves an empty one.
    intro: str | None = Field(default=None, max_length=INTRO_MAX)
    notes: str | None = Field(default=None, max_length=NOTES_MAX)


class DefaultsOut(BaseModel):
    intro: str
    notes: str


@router.patch("/proposal-defaults", responses=documented(401, 422))
async def change_defaults(
    body: DefaultsIn,
    _staff: CurrentStaff = Depends(require_csrf),
    tenant: CurrentTenant = Depends(current_tenant),
    db: AsyncSession = Depends(get_tenant_session),
) -> DefaultsOut:
    """The opening and observations new proposals start with."""
    found = await load_profile(db)
    if found is None:
        found = OfficeProfile(display_name=tenant.name)
        db.add(found)
    if body.intro is not None:
        found.proposal_intro = body.intro.strip()
    if body.notes is not None:
        found.proposal_notes = body.notes.strip()
    await db.commit()
    intro, notes = _defaults(found, tenant.locale)
    return DefaultsOut(intro=intro, notes=notes)
