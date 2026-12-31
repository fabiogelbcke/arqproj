"""An office on Unio's bucket (A50): its pages come from the file tables and its
downloads from links to the bucket; what still works only in Drive refuses it,
and an office on Drive never touches the bucket."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from backend.db.engine import scope_to_tenant
from backend.files.models import File, FileComparison, FilePurpose, FileSection, FileVersion
from backend.projects.models import Project, ProjectStage
from backend.storage.base import StorageError, StorageProblem
from backend.storage.bucket import files_bucket, local_objects
from backend.tenancy.models import FileStore, Tenant
from backend.tests import test_office, test_page_files
from backend.tests.test_office import ALINEA, PNG, tenant_id
from backend.web import page_files

owner = test_office.owner  # fixtures
fresh_attempts = test_page_files.fresh_attempts
files = test_page_files.files

pytestmark = pytest.mark.anyio

PDF = b"%PDF-1.4 no balde"
PAGE = "/api/pages/casa-jardim/files"


class Office:
    """Alinea on the bucket, with ways to put files on Casa Jardim's page."""

    def __init__(self, app, db, tenant, project, stages):
        self.app, self.db, self.tenant, self.project = app, db, tenant, project
        self.stages = stages

    async def section(self, name, position=1, stage=0, **values):
        section = FileSection(
            tenant_id=self.tenant,
            stage_id=self.stages[stage],
            name=name,
            position=position,
            **values,
        )
        self.db.add(section)
        await self.db.flush()
        return section

    async def file(self, name="Planta", extension="pdf", *, stage=0, section=None, **values):
        file = File(
            tenant_id=self.tenant,
            purpose=FilePurpose.PROJECT,
            project_id=self.project,
            stage_id=self.stages[stage],
            section_id=section.id if section else None,
            name=name,
            extension=extension,
            **values,
        )
        self.db.add(file)
        await self.db.flush()
        return file

    async def version(self, file, number=1, data=PDF, kind="application/pdf", ready=True, **values):
        version_id = uuid.uuid4()
        key = f"t/{self.tenant}/v/{version_id}"
        version = FileVersion(
            id=version_id,
            tenant_id=self.tenant,
            file_id=file.id,
            number=number,
            object_key=key,
            size=len(data),
            content_type=kind,
            ready_at=datetime.now(UTC) if ready else None,
            **values,
        )
        self.db.add(version)
        await self.db.flush()
        if ready:
            local_objects(self.app.state.settings).write(key, data, kind)
        return version


@pytest.fixture
async def office(app, client, db_session, owner):
    _visitors_are_not_staff(client)
    tenant = await tenant_id(db_session, "alinea")
    await db_session.execute(
        update(Tenant).where(Tenant.id == tenant).values(file_store=FileStore.BUCKET)
    )
    await db_session.execute(
        text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant)}
    )
    project = await db_session.scalar(select(Project.id).where(Project.name == "Casa Jardim"))
    stages = list(
        await db_session.scalars(
            select(ProjectStage.id)
            .where(ProjectStage.project_id == project)
            .order_by(ProjectStage.position)
        )
    )
    return Office(app, db_session, tenant, project, stages)


def _visitors_are_not_staff(client) -> None:
    """`owner` signed this browser in. A request without the owner's headers is a
    visitor's here, so it goes without the session."""
    send = client.request

    async def request(method, url, **options):
        if options.get("headers") != ALINEA:
            return await send(method, url, **options)
        session, client.cookies = client.cookies, {}
        try:
            return await send(method, url, **options)
        finally:
            client.cookies = session

    client.request = request


async def groups(client, stage=0, headers=ALINEA):
    response = await client.get(PAGE, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["stages"][stage]["groups"]


def names(found):
    return [(g["folder"], [f["name"] for f in g["files"]]) for g in found]


@pytest.fixture
async def visitor(app):
    """Someone signed out: the client's own view of the page."""
    import httpx2

    transport = httpx2.ASGITransport(app=app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://test") as other:
        yield other


async def test_the_page_lists_the_tables_not_the_drive_folder(client, office, owner, files):
    await office.version(await office.file("Planta"))
    plans = await office.section("Plantas", position=2)
    await office.section("Fotos", position=1)
    await office.version(await office.file("Corte", "dwg", section=plans), kind="image/vnd.dwg")
    found = await groups(client, headers=owner)
    # The Drive folder (the `files` fixture) has other files: none of them shows.
    assert names(found) == [
        (None, ["Planta.pdf"]),
        ("Fotos", []),
        ("Plantas", ["Corte.dwg"]),
    ]
    assert [f["kind"] for g in found for f in g["files"]] == ["pdf", "other"]


async def test_clients_never_see_an_empty_section(client, visitor, office, owner):
    await office.section("Fotos")
    assert names(await groups(client, headers=owner)) == [("Fotos", [])]
    assert await groups(visitor) == []


async def test_only_what_the_office_shows_is_listed(client, office):
    now = datetime.now(UTC)
    await office.version(await office.file("Oculta", hidden_at=now))
    await office.version(await office.file("Arquivada", archived_at=now))
    await office.version(await office.file("Enviando"), ready=False)
    put_away = await office.section("Antigas", hidden_at=now)
    await office.version(await office.file("Dentro", section=put_away))
    assert await groups(client) == []


async def test_versions_show_as_one_file_with_the_older_ones_under_it(client, office):
    plan = await office.file("Planta")
    await office.version(plan, 1, b"um")
    await office.version(plan, 2, b"dois")
    await office.version(plan, 3, b"nao chegou", ready=False)
    [card] = (await groups(client))[0]["files"]
    assert (card["name"], card["version"], card["updated"]) == ("Planta.pdf", 2, True)
    assert [(o["name"], o["version"]) for o in card["older"]] == [("Planta.pdf", 1)]
    for shown, bytes_, name in ((card, b"dois", "Planta v2.pdf"), (card["older"][0], b"um", None)):
        link = await client.get(f"{PAGE}/{shown['key']}", headers=ALINEA)
        got = await client.get(link.headers["location"], headers=ALINEA)
        assert got.content == bytes_
        assert (name or "Planta.pdf") in got.headers["content-disposition"]


async def test_a_file_keeps_the_date_it_had_before_the_move(client, office):
    """ "Atualizado" is for new work: a version copied today from an old Drive
    file is dated by the file, not by the copy."""
    long_ago = datetime.now(UTC) - timedelta(days=90)
    plan = await office.file("Planta")
    await office.version(plan, 1, created_at=long_ago)
    await office.version(plan, 2, created_at=long_ago)
    [card] = (await groups(client))[0]["files"]
    assert card["updated"] is False
    assert datetime.fromisoformat(card["modified_at"]) == long_ago


async def test_a_pair_shows_as_one_card_until_a_side_is_hidden(client, office):
    before = await office.file("Cozinha (antes)", "png")
    after = await office.file("Cozinha (depois)", "png")
    for side in (before, after):
        await office.version(side, data=PNG, kind="image/png")
    office.db.add(
        FileComparison(
            tenant_id=office.tenant,
            stage_id=office.stages[0],
            before_file_id=before.id,
            after_file_id=after.id,
            title="Cozinha",
            after_label="Projeto",
        )
    )
    await office.db.flush()
    [card] = (await groups(client))[0]["files"]
    assert card["name"] == "Cozinha"
    pair = card["comparison"]
    assert (pair["before_name"], pair["after_name"]) == (
        "Cozinha (antes).png",
        "Cozinha (depois).png",
    )
    assert (pair["before_label"], pair["after_label"]) == (None, "Projeto")
    after.hidden_at = datetime.now(UTC)
    await office.db.flush()
    assert names(await groups(client)) == [(None, ["Cozinha (antes).png"])]


async def key_of(client):
    return (await groups(client))[0]["files"][0]["key"]


async def test_a_download_is_a_short_lived_link_never_kept(client, office):
    await office.version(await office.file("Plantação"))
    response = await client.get(f"{PAGE}/{await key_of(client)}", headers=ALINEA)
    assert response.status_code == 302
    assert response.headers["cache-control"] == "private, no-store"
    got = await client.get(response.headers["location"], headers={**ALINEA, "range": "bytes=0-3"})
    assert (got.status_code, got.content) == (206, PDF[:4])  # resumes and PDF viewers
    assert got.headers["content-disposition"].startswith("attachment;")


@pytest.mark.parametrize(
    ("kind", "how"),
    [
        ("application/pdf", "inline"),
        ("image/png", "inline"),
        ("text/html", "attachment"),
        ("image/svg+xml", "attachment"),
    ],
)
async def test_only_images_and_pdfs_open_in_the_browser(client, office, kind, how):
    await office.version(await office.file("Arquivo", "bin"), kind=kind)
    link = await client.get(f"{PAGE}/{await key_of(client)}?inline=true", headers=ALINEA)
    got = await client.get(link.headers["location"], headers=ALINEA)
    assert got.headers["content-disposition"].startswith(how)


async def test_a_file_hidden_after_the_page_loaded_no_longer_opens(client, office):
    plan = await office.file()
    await office.version(plan)
    key = await key_of(client)
    plan.hidden_at = datetime.now(UTC)
    await office.db.flush()
    assert (await client.get(f"{PAGE}/{key}", headers=ALINEA)).status_code == 404


async def test_a_key_opens_only_its_own_project_and_access(client, office, owner):
    await office.version(await office.file())
    key = await key_of(client)
    other = await client.get(f"/api/pages/projeto-padrao/files/{key}", headers=ALINEA)
    assert other.status_code == 404
    await office.db.execute(
        update(Project)
        .where(Project.id == office.project)
        .values(access_version=Project.access_version + 1)
    )
    assert (await client.get(f"{PAGE}/{key}", headers=ALINEA)).status_code == 404


async def test_a_key_from_before_the_switch_asks_to_reload(client, db_session, owner, files):
    key = await key_of(client)
    await db_session.execute(
        update(Tenant).where(Tenant.slug == "alinea").values(file_store=FileStore.BUCKET)
    )
    assert (await client.get(f"{PAGE}/{key}", headers=ALINEA)).status_code == 404


async def test_the_bucket_failing_shows_a_page_with_the_code(client, office, monkeypatch, caplog):
    await office.version(await office.file())
    key = await key_of(client)

    async def down(_app):
        raise StorageError(StorageProblem.UNAVAILABLE, "Google's own words")

    monkeypatch.setattr(page_files, "files_bucket", down)
    response = await client.get(f"{PAGE}/{key}", headers=ALINEA)
    assert response.status_code == 503
    assert "Google" not in response.text
    assert "Google's own words" in caplog.text


async def test_what_works_only_in_drive_is_refused(client, office, owner, files):
    """Nothing may reach the folder the office has left."""
    await office.version(await office.file("Planta"))
    row = (await client.get("/api/pages/casa-jardim", headers=owner)).json()["staff"]["row_version"]
    before = sorted(files.rglob("*"))
    body = {
        "row_version": row,
        "title": "Sala",
        "before": {"name": "a.jpg", "size": 3, "mime_type": "image/jpeg"},
        "after": {"name": "b.jpg", "size": 3, "mime_type": "image/jpeg"},
    }
    response = await client.post(
        f"/api/projects/{office.project}/stages/1/comparisons", json=body, headers=owner
    )
    assert (response.status_code, response.json()["error"]) == (503, "files_moving")
    assert sorted(files.rglob("*")) == before


async def test_the_background_scan_never_reads_the_old_folder(app, client, db_session, owner):
    """The scan's own session, as `scan.py` opens it: Alinea has a folder to read
    until its switch, and none after."""
    alinea = await tenant_id(db_session, "alinea")

    async def view():
        async with app.state.sessionmaker() as db:
            scope_to_tenant(db.sync_session, alinea)
            return await page_files.storage_view(db, app.state.settings, None)

    assert await view() is not None
    await db_session.execute(
        update(Tenant).where(Tenant.id == alinea).values(file_store=FileStore.BUCKET)
    )
    assert await view() is None


async def test_an_office_on_drive_never_touches_the_bucket(client, owner, files, monkeypatch):
    async def never(*_args, **_kwargs):
        raise AssertionError("an office on Drive reached for the bucket")

    monkeypatch.setattr(page_files, "files_bucket", never)
    monkeypatch.setattr(page_files.listing, "stage_files", never)
    monkeypatch.setattr(page_files.listing, "shown_version", never)
    key = await key_of(client)
    assert (await client.get(f"{PAGE}/{key}", headers=ALINEA)).status_code == 200


async def test_local_objects_are_never_served_when_deployed(app, client, office, monkeypatch):
    await office.version(await office.file())
    link = await client.get(f"{PAGE}/{await key_of(client)}", headers=ALINEA)
    monkeypatch.setattr(type(app.state.settings), "deployed", property(lambda _self: True))
    got = await client.get(link.headers["location"], headers=ALINEA)
    assert got.status_code == 404
    with pytest.raises(StorageError):  # nor does a missing setting fall back to the disk
        await files_bucket(app)


async def test_the_page_may_reach_the_bucket(client):
    """Shown, and read by the page itself (the portfolio, sharing on a phone): only
    a deployed office's links leave the app's address, so no local use tells."""
    from backend.web.painel import CONTENT_SECURITY_POLICY

    rules = {r.split()[0]: r.split()[1:] for r in CONTENT_SECURITY_POLICY.split("; ") if r}
    for rule in ("img-src", "connect-src"):
        assert "https://storage.googleapis.com" in rules[rule]
