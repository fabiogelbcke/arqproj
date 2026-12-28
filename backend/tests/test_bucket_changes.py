"""Renaming, moving, hiding, archiving and restoring the files of an office on
Unio's bucket (A50)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from backend.files.models import FileComparison
from backend.notifications.models import ProjectEvent
from backend.tenancy.models import FileStore, Tenant
from backend.tests import test_bucket_pages, test_office, test_page_files
from backend.tests.test_bucket_pages import groups, names
from backend.tests.test_office import ALINEA, tenant_id

owner = test_office.owner  # fixtures
fresh_attempts = test_page_files.fresh_attempts
files = test_page_files.files
office = test_bucket_pages.office

pytestmark = pytest.mark.anyio
PAGE = "/api/pages/casa-jardim"


async def shown(client, headers=ALINEA, stage=0):
    return names(await groups(client, stage, headers))


async def key_of(client, owner, name="Planta.pdf"):
    page = (await client.get(f"{PAGE}/files", headers=owner)).json()
    return next(
        f["key"]
        for s in page["stages"]
        for g in s["groups"]
        for f in g["files"]
        if f["name"] == name
    )


async def change(client, owner, what, name="Planta.pdf", **body):
    key = await key_of(client, owner, name)
    return await client.post(f"{PAGE}/files/{key}/{what}", json=body, headers=owner)


async def move(client, owner, position, folder=None, name="Planta.pdf"):
    row = (await client.get(PAGE, headers=owner)).json()["staff"]["row_version"]
    return await change(
        client, owner, "move", name, position=position, row_version=row, folder=folder
    )


async def archived(client, owner):
    response = await client.get(f"{PAGE}/archived", headers=owner)
    assert response.status_code == 200, response.text
    return response.json()["files"]


async def restore(client, owner, file_id):
    return await client.post(f"{PAGE}/archived/{file_id}/restore", headers=owner)


async def test_renaming_keeps_versions_and_extension(client, office, owner):
    file = await office.file()
    await office.version(file)
    await office.version(file, number=2)
    assert (await change(client, owner, "rename", name="Planta.pdf")).status_code == 422  # no name
    key = await key_of(client, owner)
    response = await client.post(
        f"{PAGE}/files/{key}/rename", json={"name": "Planta Térreo.pdf"}, headers=owner
    )
    assert response.status_code == 204, response.text
    (card,) = (await groups(client))[0]["files"]
    assert (card["name"], card["version"]) == ("Planta Térreo.pdf", 2)


@pytest.mark.parametrize(
    ("name", "status", "error"),
    [
        ("Corte", 409, "file_name_taken"),
        ("Planta v3", 422, "file_name_invalid"),
        ("Sala (antes)", 422, "file_name_invalid"),
        ("  ", 422, "file_name_invalid"),
    ],
)
async def test_a_name_that_would_confuse_is_refused(client, office, owner, name, status, error):
    await office.version(await office.file())
    await office.version(await office.file("Corte"))
    key = await key_of(client, owner)
    response = await client.post(f"{PAGE}/files/{key}/rename", json={"name": name}, headers=owner)
    assert (response.status_code, response.json()["error"]) == (status, error)


async def test_a_file_moves_to_another_stage_or_section(client, office, owner, db_session):
    await office.version(await office.file())
    await office.section("Plantas", stage=1)
    assert (await move(client, owner, 2, "Plantas")).status_code == 204
    assert await shown(client) == []
    assert await shown(client, stage=1) == [("Plantas", ["Planta.pdf"])]
    assert (await move(client, owner, 2)).status_code == 204  # out of its section
    assert await shown(client, stage=1) == [(None, ["Planta.pdf"])]  # clients: no empty section
    assert list(await db_session.scalars(select(ProjectEvent))) == []  # not news


async def test_a_file_never_lands_beside_one_of_its_name(client, office, owner):
    await office.version(await office.file())
    await office.version(await office.file("Planta", stage=1))
    response = await move(client, owner, 2)
    assert (response.status_code, response.json()["error"]) == (409, "file_name_taken")


async def test_a_name_that_only_looks_alike_is_free(client, office, owner):
    await office.version(await office.file("Corte A"))
    await office.version(await office.file("Planta"))
    key = await key_of(client, owner, "Planta.pdf")
    response = await client.post(
        f"{PAGE}/files/{key}/rename", json={"name": "Corte-A"}, headers=owner
    )
    assert response.status_code == 204, response.text


async def test_half_a_comparison_does_not_change_stage(client, office, owner, db_session):
    before, after = await office.file("Antes"), await office.file("Depois")
    await office.version(before)
    await office.version(after)
    db_session.add(
        FileComparison(
            tenant_id=office.tenant,
            stage_id=office.stages[0],
            before_file_id=before.id,
            after_file_id=after.id,
            title="Sala",
        )
    )
    await db_session.flush()
    response = await move(client, owner, 2, name="Sala")
    assert (response.status_code, response.json()["error"]) == (503, "files_moving")


async def test_a_hidden_file_is_marked_for_staff_and_gone_for_clients(client, office, owner):
    await office.version(await office.file())
    client_key = (await groups(client))[0]["files"][0]["key"]
    assert (await change(client, owner, "hide")).status_code == 204
    assert await shown(client) == []
    for address in (client_key, f"{client_key}/thumb"):
        assert (await client.get(f"{PAGE}/files/{address}", headers=ALINEA)).status_code == 404
    (card,) = (await groups(client, headers=owner))[0]["files"]
    assert card["hidden"] is True
    opened = await client.get(f"{PAGE}/files/{card['key']}", headers=owner)
    assert opened.status_code == 302
    assert (await change(client, owner, "show")).status_code == 204
    (card,) = (await groups(client))[0]["files"]
    assert card["hidden"] is False


async def test_an_archived_file_leaves_everyone_and_comes_back(client, office, owner):
    file = await office.file()
    await office.version(file)
    assert await archived(client, owner) == []
    assert (await change(client, owner, "archive")).status_code == 204
    assert await shown(client, owner) == []
    (one,) = await archived(client, owner)
    assert (one["id"], one["name"], one["position"]) == (str(file.id), "Planta.pdf", 1)
    await office.version(await office.file())  # its name was free
    assert (await restore(client, owner, file.id)).status_code == 204
    assert sorted((await shown(client))[0][1]) == ["Planta (2).pdf", "Planta.pdf"]
    assert await archived(client, owner) == []
    assert (await restore(client, owner, file.id)).status_code == 404


async def test_restoring_keeps_it_hidden_from_the_client(client, office, owner):
    now = datetime.now(UTC)
    file = await office.file(hidden_at=now, archived_at=now)  # as brought from Drive
    await office.version(file)
    assert (await restore(client, owner, file.id)).status_code == 204
    assert await shown(client) == []
    assert await shown(client, owner) == [(None, ["Planta.pdf"])]


async def test_files_of_a_hidden_section_can_come_back(client, office, owner):
    section = await office.section("Plantas", hidden_at=datetime.now(UTC))
    file = await office.file(section=section)
    await office.version(file)
    assert [f["name"] for f in await archived(client, owner)] == ["Planta.pdf"]
    assert (await restore(client, owner, file.id)).status_code == 204
    assert await shown(client) == [(None, ["Planta.pdf"])]  # in the stage itself


async def test_an_upload_that_never_arrived_is_not_listed(client, office, owner):
    await office.version(await office.file(archived_at=datetime.now(UTC)), ready=False)
    assert await archived(client, owner) == []


async def test_only_the_offices_staff(client, office, owner, db_session):
    file = await office.file()
    await office.version(file)
    key = (await groups(client))[0]["files"][0]["key"]
    for what in ("hide", "show", "archive"):
        response = await client.post(f"{PAGE}/files/{key}/{what}", headers=ALINEA)
        assert response.status_code in (401, 403), what
    assert (await client.get(f"{PAGE}/archived", headers=ALINEA)).status_code == 401
    assert (await restore(client, ALINEA, file.id)).status_code in (401, 403)
    # Another office's file, by its id.
    other = await tenant_id(db_session, "norte")
    assert other != office.tenant
    assert (await restore(client, owner, other)).status_code == 404


async def test_an_office_on_drive_has_none_of_this(client, office, owner, db_session):
    await db_session.execute(
        update(Tenant).where(Tenant.id == office.tenant).values(file_store=FileStore.DRIVE)
    )
    assert (await client.get(f"{PAGE}/archived", headers=owner)).status_code == 404
    for what in ("show", "archive"):
        response = await client.post(f"{PAGE}/files/x/{what}", headers=owner)
        assert response.status_code == 404
