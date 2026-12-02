"""Proposals (A42): the "Proposta" status, the generator, versions, the PDF and
what a client sees while a project is a proposal."""

import re
import zlib
from datetime import date

import pytest
from sqlalchemy import text

from backend.identity.models import Role
from backend.proposals.content import ProposalContent, area_text, in_words, money
from backend.proposals.pdf import render, work_line
from backend.tenancy.models import Locale
from backend.tests import test_office
from backend.tests.test_office import ALINEA, NORTE, PNG, sign_in_as
from backend.tests.test_projects_api import create

office_owner = test_office.owner  # fixtures


@pytest.fixture
async def owner(office_owner):
    """Alinea's owner."""
    return office_owner


pytestmark = pytest.mark.anyio


def pdf_text(pdf: bytes) -> str:
    """The text a PDF draws, line after line joined by spaces, from its
    (compressed) content streams."""
    shown = []
    for stream in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            commands = zlib.decompress(stream).decode("cp1252", "replace")
        except zlib.error:
            continue
        # Each string drawn, escapes undone: "(Prezado\(a\))" -> "Prezado(a)".
        for string in re.findall(r"\(((?:\\.|[^\\)])*)\) ?Tj", commands):
            shown.append(re.sub(r"\\(.)", r"\1", string))
    return re.sub(r"\s+", " ", " ".join(shown))


def content(**changes):
    return {
        "client_name": "Helena Duarte Ramos",
        "city": "Joinville",
        "date": "2026-10-28",
        "intro": "Conforme solicitação, segue nossa proposta.",
        "services": [
            {"title": "Briefing", "description": "Conversas sobre o programa."},
            {"title": "Imagens renderizadas", "description": "Perspectivas da fachada."},
        ],
        "fee": 2_900_000,
        "payments": [{"amount": 1_450_000, "when": "no aceite da proposta"}] * 2,
        "not_included": ["Projeto estrutural", "  ", "Projeto de paisagismo"],
        "notes": "As despesas com RRT correm por conta do contratante.",
        "signatory": "Arq. Laura Mendes",
        "address": "Rua das Palmeiras, 120 - Centro",
        "phone": "(47) 3000-0000",
        "email": "contato@alinea.example",
    } | changes


async def casa_jardim(client):
    """Casa Jardim as the painel lists it: with the projects, or, while a
    proposal, in the Propostas tab (A42)."""
    found = [p for p in (await client.get("/api/projects", headers=ALINEA)).json()]
    project = next((p for p in found if p["slug"] == "casa-jardim"), None)
    if project is not None:
        return project
    rows = (await client.get("/api/proposals", headers=ALINEA)).json()
    row = next(r for r in rows if r["slug"] == "casa-jardim")
    return {"id": row["project_id"], **row}


async def make_proposal(db_session, name="Casa Jardim"):
    await db_session.execute(
        text("UPDATE projects SET status = 'proposal' WHERE name = :n"), {"n": name}
    )


async def accept(client, headers, project_id):
    found = next(
        r
        for r in (await client.get("/api/proposals", headers=ALINEA)).json()
        if r["project_id"] == project_id
    )
    return await client.post(
        f"/api/projects/{project_id}/accept-proposal",
        json={"row_version": found["row_version"]},
        headers=headers,
    )


async def save(client, headers, project_id, **changes):
    return await client.post(
        f"/api/projects/{project_id}/proposals", json=content(**changes), headers=headers
    )


# -- the status ---------------------------------------------------------------------


async def test_a_project_created_as_a_proposal_shows_only_its_proposal(client, owner):
    created = await create(client, owner, proposal=True)
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "proposal"
    # Its folders are made as for any project (A07 unchanged).
    assert created.json()["stage_count"] > 0
    page = (await client.get("/api/pages/casa-do-lago", headers=ALINEA)).json()
    assert page["in_proposal"] is True
    assert (page["stages"], page["details"], page["description"]) == ([], [], "")
    assert page["next_meeting"] is None and page["proposal"] is None  # none saved yet


async def test_the_propostas_tab_lists_open_accepted_and_declined_proposals(
    client, db_session, owner
):
    lake = (await create(client, owner, proposal=True)).json()
    await make_proposal(db_session)
    garden = await casa_jardim(client)
    assert (await save(client, owner, garden["id"], fee=2_900_000)).status_code == 201
    assert (await accept(client, owner, garden["id"])).status_code == 200
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert {row["name"]: (row["state"], row["version"], row["fee"]) for row in listed} == {
        "Casa Jardim": ("accepted", 1, 2_900_000),  # the project now
        "Casa do Lago": ("open", None, None),  # none saved yet
    }
    # Proposals have their own tab: the projects list leaves open ones out.
    projects = (await client.get("/api/projects", headers=owner)).json()
    assert "Casa do Lago" not in {p["name"] for p in projects}

    # "Recusada": archived while a proposal.
    declined = await client.patch(
        f"/api/projects/{lake['id']}",
        json={"status": "archived", "row_version": lake["row_version"]},
        headers=owner,
    )
    assert declined.status_code == 200, declined.text
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert {row["name"]: row["state"] for row in listed}["Casa do Lago"] == "declined"
    # And back, undone.
    reopened = await client.patch(
        f"/api/projects/{lake['id']}",
        json={"status": "proposal", "row_version": declined.json()["row_version"]},
        headers=owner,
    )
    assert reopened.status_code == 200, reopened.text
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert {row["name"]: row["state"] for row in listed}["Casa do Lago"] == "open"


async def archived(client, headers, project_id, value=True):
    return await client.put(
        f"/api/projects/{project_id}/proposal-archived", json={"archived": value}, headers=headers
    )


async def seen_by_a_client(client, path):
    """The answer without the staff session, which stays for what follows."""
    kept = list(client.cookies.jar)
    client.cookies.clear()
    try:
        return (await client.get(path, headers=ALINEA)).status_code
    finally:
        for cookie in kept:
            client.cookies.jar.set_cookie(cookie)


def states(listed):
    return {row["name"]: (row["state"], row["archived"]) for row in listed}


async def test_archiving_puts_a_proposal_away_and_takes_its_page_offline(client, db_session, owner):
    """ "Arquivar" (2 Dec 2026): apart from accepting or declining. A proposal not
    accepted is offline for clients until "Desarquivar"; staff still see it."""
    await make_proposal(db_session)
    garden = await casa_jardim(client)
    assert (await save(client, owner, garden["id"])).status_code == 201
    assert await seen_by_a_client(client, "/api/pages/casa-jardim") == 200

    assert (await archived(client, owner, garden["id"])).status_code == 204
    assert (await archived(client, owner, garden["id"])).status_code == 204  # twice: the same
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert states(listed)["Casa Jardim"] == ("open", True)
    # (The page's shell answers from the same lookup; it needs the built app.)
    for path in ("/api/pages/casa-jardim", "/api/pages/casa-jardim/proposal.pdf"):
        assert await seen_by_a_client(client, path) == 404, path
    assert (await client.get("/api/pages/casa-jardim", headers=owner)).status_code == 200

    assert (await archived(client, owner, garden["id"], False)).status_code == 204
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert states(listed)["Casa Jardim"] == ("open", False)
    assert await seen_by_a_client(client, "/api/pages/casa-jardim") == 200


async def test_an_archived_accepted_proposal_keeps_the_projects_page(client, db_session, owner):
    await make_proposal(db_session)
    garden = await casa_jardim(client)
    await save(client, owner, garden["id"])
    assert (await accept(client, owner, garden["id"])).status_code == 200
    assert (await archived(client, owner, garden["id"])).status_code == 204
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert states(listed)["Casa Jardim"] == ("accepted", True)
    assert await seen_by_a_client(client, "/api/pages/casa-jardim") == 200


async def test_accepting_an_archived_proposal_brings_it_back(client, db_session, owner):
    await make_proposal(db_session)
    garden = await casa_jardim(client)
    await save(client, owner, garden["id"])
    await archived(client, owner, garden["id"])
    assert (await accept(client, owner, garden["id"])).status_code == 200
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert states(listed)["Casa Jardim"] == ("accepted", False)
    assert await seen_by_a_client(client, "/api/pages/casa-jardim") == 200


async def test_only_a_proposal_is_archived_here(client, db_session, owner):
    """A project that never was a proposal, or another office's, isn't found."""
    garden = await casa_jardim(client)  # an active project with no proposal
    assert (await archived(client, owner, garden["id"])).status_code == 404
    await make_proposal(db_session)
    norte = await sign_in_as(
        client, db_session, "dona@norte.example", Role.OWNER, host=NORTE, slug="norte"
    )
    assert (await archived(client, norte, garden["id"])).status_code == 404


async def test_a_proposal_never_saved_cant_be_accepted(client, db_session, owner):
    """A stale page or a direct call: it would become a project with no proposal,
    gone from the Propostas tab (Claude's review, PR #168)."""
    lake = (await create(client, owner, proposal=True)).json()
    refused = await client.post(
        f"/api/projects/{lake['id']}/accept-proposal",
        json={"row_version": lake["row_version"]},
        headers=owner,
    )
    assert (refused.status_code, refused.json()["error"]) == (422, "invalid_status_change")
    listed = (await client.get("/api/proposals", headers=owner)).json()
    assert [(row["name"], row["state"]) for row in listed] == [("Casa do Lago", "open")]


async def test_a_project_archived_after_acceptance_is_no_declined_proposal(
    client, db_session, owner
):
    await make_proposal(db_session)
    garden = await casa_jardim(client)
    await save(client, owner, garden["id"])
    await accept(client, owner, garden["id"])
    await db_session.execute(
        text("UPDATE projects SET status = 'archived', archived_from = 'active'")
    )
    assert (await client.get("/api/proposals", headers=owner)).json() == []


async def test_a_project_created_without_the_option_is_active_as_before(client, owner):
    created = await create(client, owner)
    assert created.json()["status"] == "active"
    page = (await client.get("/api/pages/casa-do-lago", headers=ALINEA)).json()
    assert page["in_proposal"] is False and page["proposal_url"] is None


async def test_while_a_proposal_a_client_reaches_nothing_but_the_page_and_its_pdf(
    client, db_session, owner
):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    assert (await save(client, owner, found["id"])).status_code == 201
    await client.delete("/api/session", headers=owner)  # now a client
    assert (await client.get("/api/pages/casa-jardim", headers=ALINEA)).status_code == 200
    assert (
        await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    ).status_code == 200
    for path in ("files", "meeting.ics", "updates"):
        response = await client.get(f"/api/pages/casa-jardim/{path}", headers=ALINEA)
        assert response.status_code == 404, path
    subscribe = await client.post(
        "/api/pages/casa-jardim/subscribe", json={"email": "a@b.example"}, headers=ALINEA
    )
    assert subscribe.status_code == 404


async def test_staff_still_reach_a_proposals_files(client, db_session, owner):
    await make_proposal(db_session)
    assert (await client.get("/api/pages/casa-jardim/files", headers=ALINEA)).status_code == 200


async def test_accepting_makes_the_project_active_and_keeps_a_link_to_the_proposal(
    client, db_session, owner
):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"])
    found = await casa_jardim(client)
    accepted = await client.post(
        f"/api/projects/{found['id']}/accept-proposal",
        json={"row_version": found["row_version"]},
        headers=owner,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "active"
    page = (await client.get("/api/pages/casa-jardim", headers=ALINEA)).json()
    assert page["in_proposal"] is False and page["stages"]
    assert page["proposal"] is None
    assert page["proposal_url"].startswith("/api/pages/casa-jardim/proposal.pdf?v=1")
    # Accepting again changes nothing.
    again = await client.post(
        f"/api/projects/{found['id']}/accept-proposal",
        json={"row_version": accepted.json()["row_version"]},
        headers=owner,
    )
    assert (again.status_code, again.json()["status"]) == (200, "active")


async def test_an_accepted_proposal_is_no_longer_changed(client, db_session, owner):
    """What the client agreed to stays as it was (Fabio, 29 Oct 2026)."""
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"], fee=1_000_000)
    assert (await accept(client, owner, found["id"])).status_code == 200
    refused = await save(client, owner, found["id"], fee=2_000_000)
    assert (refused.status_code, refused.json()["error"]) == (409, "proposal_accepted")
    generator = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert [v["version"] for v in generator["versions"]] == [1]
    assert generator["start"]["fee"] == 1_000_000


async def test_accepting_a_proposal_someone_changed_meanwhile_is_refused(client, db_session, owner):
    await make_proposal(db_session)
    await save(client, owner, (await casa_jardim(client))["id"])
    found = await casa_jardim(client)
    stale = await client.post(
        f"/api/projects/{found['id']}/accept-proposal",
        json={"row_version": found["row_version"] - 1},
        headers=owner,
    )
    assert (stale.status_code, stale.json()["error"]) == (409, "project_changed")


async def test_only_a_proposal_or_an_active_project_can_be_accepted(client, db_session, owner):
    await db_session.execute(text("UPDATE projects SET status = 'completed'"))
    found = await casa_jardim(client)
    refused = await client.post(
        f"/api/projects/{found['id']}/accept-proposal",
        json={"row_version": found["row_version"]},
        headers=owner,
    )
    assert (refused.status_code, refused.json()["error"]) == (422, "invalid_status_change")


async def test_an_archived_proposal_still_shows_the_proposal_and_restores_to_one(
    client, db_session, owner
):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    archived = await client.patch(
        f"/api/projects/{found['id']}",
        json={"row_version": found["row_version"], "status": "archived"},
        headers=owner,
    )
    assert archived.status_code == 200, archived.text
    page = (await client.get("/api/pages/casa-jardim", headers=ALINEA)).json()
    assert page["in_proposal"] is True
    restored = await client.patch(
        f"/api/projects/{found['id']}",
        json={"row_version": archived.json()["row_version"], "status": "proposal"},
        headers=owner,
    )
    assert restored.json()["status"] == "proposal"


# -- the generator ------------------------------------------------------------------


async def test_a_first_proposal_starts_from_the_default_texts_and_the_offices_details(
    client, owner
):
    await client.patch(
        "/api/office",
        json={
            "city": "Joinville",
            "signatory": "Arq. Laura Mendes",
            "contact_email": "a@b.example",
        },
        headers=owner,
    )
    found = await casa_jardim(client)
    start = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert start["versions"] == []
    first = start["start"]
    assert first["client_name"] == found["client_name"]
    assert (first["city"], first["signatory"], first["email"]) == (
        "Joinville",
        "Arq. Laura Mendes",
        "a@b.example",
    )
    assert first["fee"] is None
    assert first["intro"] == start["default_intro"] and first["notes"] == start["default_notes"]


async def start_of(client, headers, project_id):
    reply = await client.get(f"/api/projects/{project_id}/proposal", headers=headers)
    return reply.json()["start"]["services"]


async def test_a_new_proposals_services_are_the_stages_ticked_at_creation(client, owner):
    mine = [
        {"title": "Briefing", "description": "Nossa conversa inicial."},
        {"title": "Imagens renderizadas", "description": "Perspectivas."},
    ]
    await client.put("/api/proposal-presets", json={"services": mine}, headers=owner)
    created = await create(
        client,
        owner,
        stages=["briefing", "survey"],
        custom_stages=["Maquete física"],
        proposal=True,
    )
    services = await start_of(client, owner, created.json()["id"])
    # In the stages' order, the office's own last; the office's text for a service
    # of the same name, else the stage's description, else nothing.
    assert [s["title"] for s in services] == ["Briefing", "Levantamento", "Maquete física"]
    assert services[0]["description"] == "Nossa conversa inicial."
    assert services[1]["description"]  # the built-in stage's own words
    assert services[2]["description"] == ""


async def test_a_new_proposal_lists_every_stage_a_project_can_be_created_with(client, owner):
    every = [
        s["key"] for s in (await client.get("/api/project-types", headers=owner)).json()["stages"]
    ]
    own = [f"Etapa própria {n}" for n in range(1, 21)]  # as many as creation takes
    created = await create(client, owner, stages=every, custom_stages=own, proposal=True)
    assert created.status_code == 201, created.text
    services = await start_of(client, owner, created.json()["id"])
    assert len(services) == len(every) + len(own)
    assert services[-1]["title"] == "Etapa própria 20"
    # And such a proposal can be saved as it starts.
    saved = await save(client, owner, created.json()["id"], services=services)
    assert saved.status_code == 201, saved.text


async def test_a_new_proposal_without_stages_lists_its_types_usual_stages(client, owner):
    # Every proposal since 2 Nov 2026 is created without stages: it starts from its
    # type's, so an interiors proposal and a visualization one start differently.
    mine = [{"title": "Briefing", "description": "Nossa conversa inicial."}]
    await client.put("/api/proposal-presets", json={"services": mine}, headers=owner)
    options = (await client.get("/api/project-types", headers=owner)).json()
    titles = {stage["key"]: stage["title"] for stage in options["stages"]}
    usual = {kind["key"]: kind["stages"] for kind in options["types"]}
    firsts = {}
    for n, kind in enumerate(["interiors", "visualization"]):
        created = await create(
            client,
            owner,
            name=f"Proposta {n}",
            slug=f"proposta-{n}",
            creation_key=f"key-proposta-{n}-0123456789",
            project_type=kind,
            stages=[],
            proposal=True,
        )
        firsts[kind] = await start_of(client, owner, created.json()["id"])
        assert [s["title"] for s in firsts[kind]] == [titles[key] for key in usual[kind]]
        # The office's text for a service of the same name, else the type's words.
        assert firsts[kind][0]["description"] == "Nossa conversa inicial."
        assert all(s["description"] for s in firsts[kind])
    assert firsts["interiors"] != firsts["visualization"]


async def test_the_generator_gives_each_stages_text_for_a_new_proposals_first_step(client, owner):
    created = await create(client, owner, project_type="visualization", stages=[], proposal=True)
    found = (
        await client.get(f"/api/projects/{created.json()['id']}/proposal", headers=owner)
    ).json()
    assert found["project_type"] == "visualization"
    every = (await client.get("/api/project-types", headers=owner)).json()["stages"]
    assert set(found["stage_about"]) == {stage["key"] for stage in every}
    # In the type's own words where it has them: the same text its first services use.
    final = next(s for s in found["start"]["services"] if s["title"] == "Entrega Final")
    assert found["stage_about"]["final_delivery"] == final["description"]


async def test_a_saved_proposal_is_where_the_generator_starts_next(client, db_session, owner):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"], fee=1_000_000)
    start = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert start["start"]["fee"] == 1_000_000
    assert [v["version"] for v in start["versions"]] == [1]
    assert start["versions"][0]["created_by"] == "Ana"


async def test_each_save_is_a_new_version_and_the_client_sees_the_latest(client, db_session, owner):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    first = await save(client, owner, found["id"], fee=1_000_000)
    second = await save(client, owner, found["id"], fee=2_000_000)
    assert (first.json()["version"], second.json()["version"]) == (1, 2)
    latest = await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    assert "R$ 20.000,00" in pdf_text(latest.content)
    older = await client.get(f"/api/projects/{found['id']}/proposals/1/pdf", headers=owner)
    assert "R$ 10.000,00" in pdf_text(older.content)


@pytest.mark.parametrize(
    "changes",
    [
        {"fee": 0},
        {"services": []},
        {"services": [{"title": "  ", "description": ""}]},
        {"client_name": " "},
        {"payments": [{"amount": 0, "when": "no aceite"}]},
        {"not_included": ["x" * 81]},
        {"intro": "x" * 1501},
    ],
)
async def test_an_incomplete_proposal_is_refused(client, owner, changes):
    found = await casa_jardim(client)
    refused = await save(client, owner, found["id"], **changes)
    assert refused.status_code == 422, refused.text


async def test_saving_fills_in_only_the_office_details_it_lacks(client, db_session, owner):
    await make_proposal(db_session)
    await client.patch("/api/office", json={"phone": "(11) 1111-1111"}, headers=owner)
    found = await casa_jardim(client)
    await save(
        client,
        owner,
        found["id"],
        phone="(47) 3000-0000",
        whatsapp="(47) 99123-4567",
        email="não é e-mail",
    )
    office = (await client.get("/api/office", headers=ALINEA)).json()
    assert office["phone"] == "(11) 1111-1111"  # set before: owners change it in settings
    assert office["whatsapp"] == "(47) 99123-4567"
    generator = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert generator["office"]["whatsapp"] == "(47) 99123-4567"
    assert office["address"] == "Rua das Palmeiras, 120 - Centro"  # was blank: filled in
    assert (office["city"], office["signatory"]) == ("Joinville", "Arq. Laura Mendes")
    assert office["contact_email"] is None  # not an address: never saved


async def test_an_owner_may_update_the_offices_details_when_saving(client, db_session, owner):
    await make_proposal(db_session)
    await client.patch(
        "/api/office",
        json={"phone": "(11) 1111-1111", "city": "Blumenau", "contact_email": "a@alinea.example"},
        headers=owner,
    )
    found = await casa_jardim(client)
    saved = await client.post(
        f"/api/projects/{found['id']}/proposals?update_office=true",
        json=content(phone="(47) 3000-0000", city="", email="b@alinea.example"),
        headers=owner,
    )
    assert saved.status_code == 201, saved.text
    office = (await client.get("/api/office", headers=ALINEA)).json()
    assert office["phone"] == "(47) 3000-0000"
    assert office["contact_email"] == "b@alinea.example"
    assert office["city"] == "Blumenau"  # left blank in the proposal: kept

    member = await sign_in_as(client, db_session, "membro@alinea.example", Role.MEMBER)
    refused = await client.post(
        f"/api/projects/{found['id']}/proposals?update_office=true",
        json=content(phone="(47) 2222-2222"),
        headers=member,
    )
    assert (refused.status_code, refused.json()["error"]) == (403, "owner_only")
    office = (await client.get("/api/office", headers=ALINEA)).json()
    assert office["phone"] == "(47) 3000-0000"
    versions = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert len(versions["versions"]) == 1  # the refused save made no version


async def test_members_make_proposals_too(client, db_session, owner):
    await make_proposal(db_session)
    member = await sign_in_as(client, db_session, "membro@alinea.example", Role.MEMBER)
    found = await casa_jardim(client)
    assert (await save(client, member, found["id"])).status_code == 201


async def test_an_archived_project_keeps_its_proposals_unchanged(client, db_session, owner):
    await db_session.execute(
        text("UPDATE projects SET status = 'archived', archived_from = 'active'")
    )
    found = (await client.get("/api/projects", headers=ALINEA)).json()
    assert found == []  # archived projects leave the list
    project_id = await db_session.scalar(text("SELECT id FROM projects WHERE name = 'Casa Jardim'"))
    refused = await save(client, owner, project_id)
    assert (refused.status_code, refused.json()["error"]) == (409, "project_archived")


async def test_another_offices_staff_never_reach_a_proposal(client, db_session, owner):
    found = await casa_jardim(client)
    await save(client, owner, found["id"])
    norte = await sign_in_as(
        client, db_session, "dona@norte.example", Role.OWNER, host=NORTE, slug="norte"
    )
    for path in ("proposal", "proposals/1/pdf"):
        response = await client.get(f"/api/projects/{found['id']}/{path}", headers=norte)
        assert response.status_code == 404, path
    assert (await save(client, norte, found["id"])).status_code == 404


async def test_the_page_knows_the_office_features(client, db_session, office_owner):
    """A client's page shows its office's features (the cover band), so anyone's
    page carries them; a feature every office now has (`proposals`), still named
    in the office's row, is ignored (A40)."""
    await casa_jardim(client)
    page = (await client.get("/api/pages/casa-jardim", headers=office_owner)).json()
    assert page["features"] == []
    await db_session.execute(
        text("UPDATE tenants SET features = '{proposals,cover_band}' WHERE slug = 'alinea'")
    )
    page = (await client.get("/api/pages/casa-jardim", headers=office_owner)).json()
    assert page["features"] == ["cover_band"]
    assert "features" not in page["staff"]  # the page's, not the staff view's


async def test_a_missing_version_says_so(client, owner):
    found = await casa_jardim(client)
    missing = await client.get(f"/api/projects/{found['id']}/proposals/3/pdf", headers=owner)
    assert (missing.status_code, missing.json()["error"]) == (404, "proposal_not_found")
    none = await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    assert none.status_code == 404


async def test_a_password_protected_pages_proposal_needs_the_password(client, db_session, owner):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"])
    await client.patch(
        f"/api/projects/{found['id']}",
        json={
            "row_version": found["row_version"],
            "access_mode": "password",
            "password": "segredo1",
        },
        headers=owner,
    )
    await client.delete("/api/session", headers=owner)
    locked = await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    assert locked.status_code == 404
    await client.post(
        "/api/pages/casa-jardim/unlock", json={"password": "segredo1"}, headers=ALINEA
    )
    unlocked = await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    assert unlocked.status_code == 200
    assert unlocked.headers["cache-control"] == "private, no-store"


async def test_the_pdf_is_named_after_the_project_and_downloads_on_request(
    client, db_session, owner
):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"])
    shown = await client.get("/api/pages/casa-jardim/proposal.pdf", headers=ALINEA)
    assert shown.headers["content-type"] == "application/pdf"
    assert shown.headers["content-disposition"].startswith('inline; filename="Proposta - Casa')
    assert (
        "filename*=UTF-8''Proposta%20-%20Casa%20Jardim.pdf" in shown.headers["content-disposition"]
    )
    saved = await client.get("/api/pages/casa-jardim/proposal.pdf?download=true", headers=ALINEA)
    assert saved.headers["content-disposition"].startswith("attachment;")


async def test_previews_save_nothing(client, owner):
    found = await casa_jardim(client)
    pdf = await client.post(
        f"/api/projects/{found['id']}/proposal/preview", json=content(), headers=owner
    )
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    page = await client.post(
        f"/api/projects/{found['id']}/proposal/preview-page",
        json=content(fee=None, services=[]),
        headers=owner,
    )
    assert page.status_code == 200, page.text
    assert (page.json()["fee"], page.json()["services"]) == ("", [])
    start = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert start["versions"] == []


async def test_the_page_shows_the_proposal_with_its_amounts_written_out(client, db_session, owner):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    await save(client, owner, found["id"])
    shown = (await client.get("/api/pages/casa-jardim", headers=ALINEA)).json()["proposal"]
    assert shown["fee"] == "R$ 29.000,00"
    assert shown["fee_in_words"] == "vinte e nove mil reais"
    assert shown["date_line"] == "Joinville, 28 de outubro de 2026"
    assert shown["payments"][0] == {"amount": "R$ 14.500,00", "when": "no aceite da proposta"}
    assert shown["not_included"] == ["Projeto estrutural", "Projeto de paisagismo"]


async def test_a_new_proposal_takes_the_projects_location_and_area(client, db_session, owner):
    from backend.tests.test_page_edit import edit

    await edit(
        client,
        owner,
        "PATCH",
        "/content",
        details=[
            {"key": "location", "value": "Rua das Araucárias, 45 – Joinville"},
            {"key": "built_area", "value": "212,5"},
        ],
    )
    await make_proposal(db_session)
    found = await casa_jardim(client)
    first = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert (first["start"]["location"], first["start"]["area"]) == (
        "Rua das Araucárias, 45 – Joinville",
        212.5,
    )


async def test_location_and_area_are_optional_and_shown_under_the_client(client, db_session, owner):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    assert (await save(client, owner, found["id"])).status_code == 201
    shown = (await client.get("/api/pages/casa-jardim", headers=ALINEA)).json()["proposal"]
    assert shown["work_line"] == ""

    saved = await save(client, owner, found["id"], location=" Joinville ", area=1250.5)
    assert saved.status_code == 201, saved.text
    shown = (await client.get("/api/pages/casa-jardim", headers=ALINEA)).json()["proposal"]
    assert shown["work_line"] == "Local: Joinville · Área:\u00a01.250,5\u00a0m²"


@pytest.mark.parametrize("area", [0, -3, "muito", 10_000_000_000])
async def test_an_area_that_isnt_one_is_refused(client, db_session, owner, area):
    await make_proposal(db_session)
    found = await casa_jardim(client)
    assert (await save(client, owner, found["id"], area=area)).status_code == 422


# -- presets and defaults -------------------------------------------------------------


async def test_the_offices_services_replace_the_built_in_ones_until_emptied(client, owner):
    mine = [{"title": "Consultoria", "description": "Uma visita."}]
    saved = await client.put("/api/proposal-presets", json={"services": mine}, headers=owner)
    assert saved.json() == mine
    found = await casa_jardim(client)
    start = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert start["presets"] == mine
    emptied = await client.put("/api/proposal-presets", json={"services": []}, headers=owner)
    assert emptied.json()[0]["title"] == "Briefing"  # the built-in list again


async def test_two_saves_of_the_offices_services_take_turns(client, db_session, owner):
    """Each save replaces the whole list. Two at once would each insert theirs
    after the other's delete, and the second would break the one-service-per-place
    rule (0057); so a save waits for one already under way, then replaces its list."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine

    from backend.tests.conftest import TEST_DATABASE_URL
    from backend.web.proposals import _LOCK_PRESETS

    alinea = await db_session.scalar(text("SELECT id FROM tenants WHERE slug = 'alinea'"))
    mine = [{"title": "Consultoria", "description": "Uma visita."}]
    other = create_async_engine(TEST_DATABASE_URL)
    try:
        async with other.connect() as saving, saving.begin():
            await saving.execute(_LOCK_PRESETS, {"tenant": str(alinea)})  # a save under way
            second = asyncio.create_task(
                client.put("/api/proposal-presets", json={"services": mine}, headers=owner)
            )
            await asyncio.sleep(1)
            assert not second.done()  # waiting for the first
        saved = await asyncio.wait_for(second, 10)
    finally:
        await other.dispose()
    assert (saved.status_code, saved.json()) == (200, mine)


async def test_an_offices_presets_and_defaults_are_its_own(client, db_session, owner):
    await client.put(
        "/api/proposal-presets",
        json={"services": [{"title": "Só Alinea", "description": ""}]},
        headers=owner,
    )
    await client.patch("/api/proposal-defaults", json={"intro": "Olá da Alinea."}, headers=owner)
    norte = await sign_in_as(
        client, db_session, "dona@norte.example", Role.OWNER, host=NORTE, slug="norte"
    )
    norte_project = (await client.get("/api/projects", headers=NORTE)).json()[0]
    start = (
        await client.get(f"/api/projects/{norte_project['id']}/proposal", headers=norte)
    ).json()
    assert start["presets"][0]["title"] == "Briefing"
    assert start["default_intro"] != "Olá da Alinea."


async def test_saved_defaults_start_the_next_new_proposal(client, owner):
    changed = await client.patch(
        "/api/proposal-defaults", json={"intro": " Nova abertura. ", "notes": ""}, headers=owner
    )
    assert changed.json() == {"intro": "Nova abertura.", "notes": ""}
    found = await casa_jardim(client)
    start = (await client.get(f"/api/projects/{found['id']}/proposal", headers=owner)).json()
    assert (start["start"]["intro"], start["start"]["notes"]) == ("Nova abertura.", "")


async def test_only_owners_change_the_offices_proposal_details(client, db_session, owner):
    changed = await client.patch("/api/office", json={"city": " Blumenau "}, headers=owner)
    assert changed.json()["city"] == "Blumenau"
    cleared = await client.patch("/api/office", json={"city": ""}, headers=owner)
    assert cleared.json()["city"] == ""
    member = await sign_in_as(client, db_session, "membro@alinea.example", Role.MEMBER)
    refused = await client.patch("/api/office", json={"city": "Blumenau"}, headers=member)
    assert refused.status_code == 403


# -- the PDF itself ---------------------------------------------------------------------


def test_the_pdf_says_what_the_proposal_holds():
    proposal = ProposalContent.model_validate(content())
    pdf = render(
        proposal, office_name="Alinea", project_name="Casa Jardim", logo=None, locale=Locale.PT_BR
    )
    drawn = pdf_text(pdf)
    for expected in (
        "Joinville, 28 de outubro de 2026",
        "HELENA DUARTE RAMOS",
        "Prezado(a) Senhor(a),",
        "1. BRIEFING",
        "2. IMAGENS RENDERIZADAS",
        "vinte e nove mil reais",
        "R$ 14.500,00 no aceite da proposta",
        "PROJETO DE PAISAGISMO",
        "ARQ. LAURA MENDES",
        "contato@alinea.example",
        "ALINEA",  # no logo: the office's name at the top
    ):
        assert expected in drawn, expected


def test_the_pdf_names_the_works_location_and_area_when_given():
    bare = ProposalContent.model_validate(content())
    assert work_line(bare, Locale.PT_BR) == ""
    given = ProposalContent.model_validate(content(location="Joinville", area=380))
    pdf = render(
        given, office_name="Alinea", project_name="Casa Jardim", logo=None, locale=Locale.PT_BR
    )
    assert "Local: Joinville · Área: 380 m²" in pdf_text(pdf)
    only_area = ProposalContent.model_validate(content(area=85.5))
    assert work_line(only_area, Locale.EN) == "Area:\u00a085.5\u00a0m²"


@pytest.mark.parametrize(
    ("area", "pt", "en"),
    [
        (380, "380 m²", "380 m²"),
        (1250.5, "1.250,5 m²", "1,250.5 m²"),
        (12.25, "12,25 m²", "12.25 m²"),
    ],
)
def test_areas_are_written_as_people_write_them(area, pt, en):
    assert (area_text(area, Locale.PT_BR), area_text(area, Locale.EN)) == (pt, en)


def test_the_pdf_draws_any_text_and_survives_a_broken_logo():
    """Text from anywhere (an emoji, a dash Helvetica lacks) never stops a proposal,
    nor does a logo that can't be read."""
    proposal = ProposalContent.model_validate(
        content(client_name="Zoë 😀 Ŵ", intro="Prédio – “novo” … ≥ 3 pavimentos")
    )
    pdf = render(proposal, office_name="A", project_name="B", logo=PNG, locale=Locale.EN)
    assert pdf.startswith(b"%PDF")
    drawn = pdf_text(pdf)
    # Windows-1252 kept (Ë, the dash, curly quotes, the ellipsis); Ŵ as its W.
    assert "ZOË W" in drawn and "Prédio – “novo” …" in drawn


def test_a_logo_is_drawn_at_the_top(tmp_path):
    from PIL import Image

    image = tmp_path / "logo.png"
    Image.new("RGB", (400, 100), "black").save(image)
    proposal = ProposalContent.model_validate(content())
    pdf = render(
        proposal,
        office_name="Alinea",
        project_name="B",
        logo=image.read_bytes(),
        locale=Locale.PT_BR,
    )
    assert b"/Subtype /Image" in pdf
    assert "ALINEA" not in pdf_text(pdf).split("Joinville")[0]


@pytest.mark.parametrize(
    ("whatsapp", "shown"),
    [("(47) 99123-4567", True), ("", False), ("(47) 3000-0000", False)],  # the phone's twin: once
)
def test_the_footer_names_a_whatsapp_number_of_its_own(whatsapp, shown):
    proposal = ProposalContent.model_validate(content(whatsapp=whatsapp))
    pdf = render(proposal, office_name="A", project_name="B", logo=None, locale=Locale.PT_BR)
    assert ("WhatsApp" in pdf_text(pdf)) is shown


def test_a_long_proposal_runs_over_several_pages_with_the_footer_on_each():
    many = [{"title": f"Serviço {n}", "description": "Texto longo. " * 40} for n in range(12)]
    proposal = ProposalContent.model_validate(content(services=many))
    pdf = render(proposal, office_name="A", project_name="B", logo=None, locale=Locale.PT_BR)
    pages = len(re.findall(rb"/Type /Page\b", pdf))
    assert pages >= 3
    assert pdf_text(pdf).count("contato@alinea.example") == pages


# -- amounts ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("centavos", "words"),
    [
        (2_900_000, "vinte e nove mil reais"),
        (325_000, "três mil duzentos e cinquenta reais"),
        (580_000, "cinco mil e oitocentos reais"),
        (110_000, "mil e cem reais"),
        (100_100, "mil e um reais"),
        (10_000, "cem reais"),
        (100, "um real"),
        (150, "um real e cinquenta centavos"),
        (1, "um centavo"),
        (100_000_000, "um milhão de reais"),
        (250_000_000, "dois milhões e quinhentos mil reais"),
        (
            123_456_789,
            "um milhão duzentos e trinta e quatro mil quinhentos e sessenta e sete reais "
            "e oitenta e nove centavos",
        ),
    ],
)
def test_amounts_are_written_out_as_a_proposal_writes_them(centavos, words):
    assert in_words(centavos, Locale.PT_BR) == words


def test_amounts_in_english_and_as_figures():
    assert in_words(2_900_050, Locale.EN) == "twenty-nine thousand reais and fifty centavos"
    assert money(2_900_000, Locale.PT_BR) == "R$ 29.000,00"
    assert money(2_900_000, Locale.EN) == "R$29,000.00"


def test_the_date_line_names_the_month_in_the_offices_language():
    from backend.proposals.pdf import date_line

    proposal = ProposalContent.model_validate(content(date=date(2026, 3, 7), city=""))
    assert date_line(proposal, Locale.PT_BR) == "07 de março de 2026"
    assert date_line(proposal, Locale.EN) == "March 07, 2026"
