"""Uploads, new versions and sections of an office on Unio's bucket (A50)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from backend.files import uploads
from backend.files.models import File, FileSection, FileVersion
from backend.notifications.models import EventKind, ProjectEvent
from backend.notifications.scan import run_maintenance
from backend.projects.models import Project
from backend.storage.base import StorageError, StorageProblem
from backend.storage.bucket import files_bucket, local_objects
from backend.storage.models import StorageConnection
from backend.tests import test_bucket_pages, test_office, test_page_files
from backend.tests.test_bucket_pages import PDF, groups, names
from backend.web import bucket_uploads

owner = test_office.owner  # fixtures
fresh_attempts = test_page_files.fresh_attempts
files = test_page_files.files
office = test_bucket_pages.office

pytestmark = pytest.mark.anyio


async def row_version(client, owner):
    return (await client.get("/api/pages/casa-jardim", headers=owner)).json()["staff"][
        "row_version"
    ]


async def post(client, owner, office, path, body, stage=1):
    return await client.post(
        f"/api/projects/{office.project}/stages/{stage}/{path}",
        json={"row_version": await row_version(client, owner)} | body,
        headers=owner,
    )


async def start(client, owner, office, name="Planta.pdf", data=PDF, stage=1, **extra):
    body = {"name": name, "size": len(data), "mime_type": "application/pdf"} | extra
    return await post(client, owner, office, "uploads", body, stage)


async def send(client, owner, opened, data=PDF):
    return await client.put(
        opened.json()["upload_url"], content=data, headers={"host": owner["host"]}
    )


async def done(client, owner, office, opened, stage=1):
    return await client.post(
        f"/api/projects/{office.project}/stages/{stage}/uploads/done",
        json={"upload": opened.json()["upload"]},
        headers=owner,
    )


async def upload(client, owner, office, name="Planta.pdf", data=PDF, **extra):
    opened = await start(client, owner, office, name, data, **extra)
    assert opened.status_code == 200, opened.text
    assert (await send(client, owner, opened, data)).status_code == 201
    finished = await done(client, owner, office, opened)
    assert finished.status_code == 204, finished.text
    return opened


async def key_of(client, name="Planta.pdf"):
    found = [f for g in await groups(client) for f in g["files"] if f["name"] == name]
    return found[0]["key"]


async def events(db, office):
    return list(
        await db.scalars(
            select(ProjectEvent).where(
                ProjectEvent.project_id == office.project,
                ProjectEvent.kind == EventKind.FILE_PUBLISHED,
            )
        )
    )


async def test_an_upload_shows_once_it_is_all_there(client, office, owner, files, db_session):
    def in_drive():
        return sorted(p for p in files.rglob("*") if "_bucket" not in p.parts)

    before = in_drive()
    opened = await start(client, owner, office)
    assert await groups(client) == []
    assert (await done(client, owner, office, opened)).status_code == 409  # nothing arrived
    assert (await send(client, owner, opened)).status_code == 201
    assert await groups(client) == []  # not said to be done yet
    assert (await done(client, owner, office, opened)).status_code == 204
    assert names(await groups(client)) == [(None, ["Planta.pdf"])]
    (event,) = await events(db_session, office)
    version = await db_session.scalar(select(FileVersion))
    assert (event.item_id, event.title, event.stage_position) == (str(version.id), "Planta.pdf", 1)
    # Asked again (a lost answer): the same, and told once.
    assert (await done(client, owner, office, opened)).status_code == 204
    assert len(await events(db_session, office)) == 1
    assert in_drive() == before  # the old Drive folder isn't touched
    found = await client.get(f"/api/pages/casa-jardim/files/{await key_of(client)}", headers=owner)
    assert (await client.get(found.headers["location"], headers=owner)).content == PDF


async def test_a_part_of_a_file_is_never_shown(client, office, owner, app, db_session):
    opened = await start(client, owner, office)
    version = await db_session.scalar(select(FileVersion))
    local_objects(app.state.settings).write(version.object_key, PDF[:4], "application/pdf")
    assert (await done(client, owner, office, opened)).status_code == 409
    assert await groups(client) == []


async def test_a_new_version_takes_the_next_number(client, office, owner):
    await upload(client, owner, office)
    checked = await post(client, owner, office, "uploads/check", {"names": ["Planta.PDF", "X.pdf"]})
    (match,) = checked.json()["matches"]
    assert {k: match[k] for k in match if k != "key"} == {
        "name": "Planta.PDF",
        "document": "Planta.pdf",
        "current": "Planta.pdf",
        "current_version": 1,
        "saved_as": "Planta v2.pdf",
        "next_version": 2,
    }
    await upload(client, owner, office, "Outro nome.pdf", b"%PDF nova", version_of=match["key"])
    ((_folder, [name]),) = names(await groups(client))
    (card,) = (await groups(client))[0]["files"]
    assert (name, card["version"], [o["name"] for o in card["older"]]) == (
        "Planta.pdf",
        2,
        ["Planta.pdf"],
    )


async def test_names_compare_exactly_but_for_how_an_accent_is_written(client, office, owner):
    await upload(client, owner, office, "Térreo A.pdf")
    asked = ["Térreo-A.pdf", "térreo A.pdf", "Te\u0301rreo A.pdf"]
    checked = await post(client, owner, office, "uploads/check", {"names": asked})
    assert [m["name"] for m in checked.json()["matches"]] == asked[2:]
    await upload(client, owner, office, "Térreo-A.pdf")  # a file of its own, its name kept
    ((_folder, found),) = names(await groups(client))
    assert sorted(found) == ["Térreo A.pdf", "Térreo-A.pdf"]


async def test_a_version_of_another_type_is_refused(client, office, owner):
    await upload(client, owner, office)
    response = await start(client, owner, office, "Planta.dwg", version_of=await key_of(client))
    assert (response.status_code, response.json()["error"]) == (422, "version_type_mismatch")


async def test_the_same_file_sent_again_after_a_break_keeps_its_number(
    client, office, owner, db_session
):
    await upload(client, owner, office)
    key = await key_of(client)
    broke = await start(client, owner, office, version_of=key)  # nothing arrives
    again = broke.json()["upload"]
    await upload(client, owner, office, version_of=key, again=again)
    numbers = sorted(await db_session.scalars(select(FileVersion.number)))
    assert numbers == [1, 2]


async def test_two_different_files_of_one_size_are_two_versions(client, office, owner):
    await upload(client, owner, office)
    key = await key_of(client)
    first = await start(client, owner, office, data=b"%PDF um..", version_of=key)
    second = await start(client, owner, office, data=b"%PDF dois", version_of=key)
    for opened, data in ((first, b"%PDF um.."), (second, b"%PDF dois")):
        assert (await send(client, owner, opened, data)).status_code == 201
        assert (await done(client, owner, office, opened)).status_code == 204
    (card,) = (await groups(client))[0]["files"]
    assert (card["version"], len(card["older"])) == (3, 2)


async def test_a_version_that_arrived_unreported_is_not_sent_over(
    client, office, owner, db_session
):
    """Its key is taken: the same file sent again is a version of its own."""
    await upload(client, owner, office)
    key = await key_of(client)
    lost = await start(client, owner, office, version_of=key)
    await send(client, owner, lost)  # and the tab closes
    await upload(client, owner, office, version_of=key, again=lost.json()["upload"])
    (card,) = (await groups(client))[0]["files"]
    assert (card["version"], len(card["older"])) == (3, 2)
    assert len(await events(db_session, office)) == 3


async def test_two_versions_at_once_take_two_numbers(client, office, owner, db_session):
    await upload(client, owner, office)
    key = await key_of(client)
    first = await start(client, owner, office, data=b"um", version_of=key)
    second = await start(client, owner, office, data=b"dois", version_of=key)
    for opened, data in ((second, b"dois"), (first, b"um")):  # arriving in the other order
        await send(client, owner, opened, data)
        assert (await done(client, owner, office, opened)).status_code == 204
    (card,) = (await groups(client))[0]["files"]
    assert (card["version"], len(card["older"])) == (3, 2)


async def test_a_file_kept_apart_gets_a_name_of_its_own(client, office, owner):
    for _n in range(3):
        await upload(client, owner, office)
    ((_folder, shown),) = names(await groups(client))
    assert sorted(shown) == ["Planta (2).pdf", "Planta (3).pdf", "Planta.pdf"]


async def test_a_name_as_long_as_they_get_still_gets_one_of_its_own(client, office, owner):
    long = "a" * 200
    for _n in range(2):
        await upload(client, owner, office, f"{long}.pdf")
    ((_folder, shown),) = names(await groups(client))
    assert sorted(shown) == ["a" * 196 + " (2).pdf", f"{long}.pdf"]


async def test_an_upload_that_never_ends_holds_no_name(client, office, owner):
    await start(client, owner, office)
    await upload(client, owner, office)
    assert names(await groups(client)) == [(None, ["Planta.pdf"])]


async def test_up_to_500_mb(client, office, owner):
    async def of(size):
        body = {"name": "Vídeo.mp4", "size": size, "mime_type": "video/mp4"}
        return await post(client, owner, office, "uploads", body)

    assert (await of(500_000_000)).status_code == 200
    response = await of(500_000_001)
    assert (response.status_code, response.json()["error"]) == (422, "file_too_large")
    page = (await client.get("/api/pages/casa-jardim", headers=owner)).json()
    assert page["staff"]["upload_max_mb"] == 500


async def test_only_staff_upload_and_finish(client, office, owner):
    opened = await start(client, owner, office)
    await send(client, owner, opened)
    visitor = {"host": owner["host"]}
    assert (await done(client, visitor, office, opened)).status_code in (401, 403)
    # A key of another kind (a file's, to download it) finishes nothing.
    await done(client, owner, office, opened)
    response = await client.post(
        f"/api/projects/{office.project}/stages/1/uploads/done",
        json={"upload": await key_of(client)},
        headers=owner,
    )
    assert response.status_code == 404


async def test_the_bucket_failing_is_said_without_its_words(client, office, owner, monkeypatch):
    async def broken(_app):
        raise StorageError(StorageProblem.UNAVAILABLE, "Google's own words")

    monkeypatch.setattr(bucket_uploads, "files_bucket", broken)
    response = await start(client, owner, office)
    assert (response.status_code, response.json()["error"]) == (503, "files_unavailable")
    assert "Google" not in response.text


# -- arrived, never reported ----------------------------------------------------------


async def aged(db, minutes):
    await db.execute(
        update(FileVersion).values(created_at=datetime.now(UTC) - timedelta(minutes=minutes))
    )


async def test_the_maintenance_pass_finishes_what_arrived_unreported(
    app, client, office, owner, db_session
):
    opened = await start(client, owner, office)
    await send(client, owner, opened)
    settings = app.state.settings

    async def run():
        return await run_maintenance(
            app.state.sessionmaker, settings, None, bucket=lambda: files_bucket(app)
        )

    assert (await run()).new_files == 0  # the browser may be about to say so
    await aged(db_session, 10)
    assert (await run()).new_files == 1
    assert names(await groups(client)) == [(None, ["Planta.pdf"])]
    assert (await run()).new_files == 0
    assert len(await events(db_session, office)) == 1


async def test_the_bucket_failing_never_holds_the_maintenance_pass(
    app, client, office, owner, db_session
):
    opened = []

    async def broken():
        opened.append(1)
        raise StorageError(StorageProblem.UNAVAILABLE, "Google's own words")

    async def failed():
        report = await run_maintenance(
            app.state.sessionmaker, app.state.settings, None, bucket=broken
        )
        return report.failed

    usual = await failed()  # other offices' projects here have no folder
    assert opened == []  # nothing waits: the bucket isn't asked
    await send(client, owner, await start(client, owner, office))
    await aged(db_session, 10)
    assert (await failed(), opened) == (usual, [1])


async def test_one_upload_going_wrong_leaves_the_others_and_the_pass(
    app, client, office, owner, db_session, monkeypatch, caplog
):
    for name in ("Um.pdf", "Dois.pdf"):
        await send(client, owner, await start(client, owner, office, name))
    await aged(db_session, 10)
    real, asked = uploads.finish, []

    async def first_breaks(*args):
        asked.append(1)
        if len(asked) == 1:
            raise RuntimeError("a bug")
        return await real(*args)

    monkeypatch.setattr(uploads, "finish", first_breaks)

    async def opener():
        return await files_bucket(app)

    assert await uploads.finish_unreported(db_session, opener, office.project) == 1
    assert "a bug" in caplog.text
    assert len(names(await groups(client))[0][1]) == 1


async def test_a_proposals_unreported_upload_is_finished_too(
    app, client, office, owner, db_session
):
    await send(client, owner, await start(client, owner, office))
    await aged(db_session, 10)
    await db_session.execute(
        update(Project).where(Project.id == office.project).values(status="proposal")
    )
    report = await run_maintenance(
        app.state.sessionmaker, app.state.settings, None, bucket=lambda: files_bucket(app)
    )
    assert report.new_files == 1
    assert (await db_session.scalar(select(FileVersion))).ready_at is not None
    assert await events(db_session, office) == []  # no news before it is published


async def test_news_of_a_bucket_file_is_in_the_update_email(app, client, office, owner, db_session):
    from backend.notifications import digest
    from backend.notifications.office import office_of

    await upload(client, owner, office)
    project = await db_session.scalar(select(Project).where(Project.id == office.project))
    told = await events(db_session, office)
    about = await office_of(db_session, app.state.settings, office.tenant)
    now = datetime.now(UTC)
    summary = await digest.summarize(db_session, None, project, told, about, now)
    assert [news.files for news in summary.news] == [1]
    await db_session.execute(update(File).values(archived_at=now))  # taken down since
    assert not await digest.summarize(db_session, None, project, told, about, now)


async def test_a_disconnected_drive_leaves_the_page_up(client, office, owner, db_session):
    """Its files aren't there any more."""
    await upload(client, owner, office)
    await db_session.execute(
        update(StorageConnection)
        .where(StorageConnection.tenant_id == office.tenant)
        .values(
            kind="google",
            writer_status="none",
            reader_identity="leitor@exemplo.com",
            root_id="pasta",
        )
    )
    connection = await db_session.scalar(
        select(StorageConnection)
        .where(StorageConnection.tenant_id == office.tenant)
        .execution_options(populate_existing=True)
    )
    assert connection.disconnected
    visitor = {"host": owner["host"]}
    assert (await client.get("/api/pages/casa-jardim", headers=visitor)).status_code == 200
    assert names(await groups(client)) == [(None, ["Planta.pdf"])]


async def test_a_draft_projects_uploads_are_no_news(client, office, owner, db_session):
    await db_session.execute(
        update(Project).where(Project.id == office.project).values(status="draft")
    )
    await upload(client, owner, office)
    assert await events(db_session, office) == []


# -- sections ---------------------------------------------------------------------------


async def test_sections_are_made_renamed_and_hidden(client, office, owner, db_session):
    async def section(path, **body):
        return await post(client, owner, office, path, body)

    assert (await section("folders", name="Plantas")).status_code == 204
    again = await section("folders", name="plantas")
    assert (again.status_code, again.json()["error"]) == (409, "folder_exists")
    await section("folders", name="Fotos")
    await upload(client, owner, office, folder="Plantas")
    assert names(await groups(client, headers=owner)) == [
        ("Plantas", ["Planta.pdf"]),
        ("Fotos", []),
    ]
    taken = await section("folders/rename", name="Plantas", new_name="Fotos")
    assert (taken.status_code, taken.json()["error"]) == (409, "folder_exists")
    assert (
        await section("folders/rename", name="Plantas", new_name="Plantas baixas")
    ).status_code == 204
    assert (await section("folders/hide", name="Plantas baixas")).status_code == 204
    assert names(await groups(client, headers=owner)) == [("Fotos", [])]
    # Its name is free again, and its files are kept.
    assert (await section("folders", name="Plantas baixas")).status_code == 204
    assert len(list(await db_session.scalars(select(FileSection)))) == 3
    assert (await db_session.scalar(select(File))).archived_at is None
    gone = await start(client, owner, office, folder="Plantas")
    assert (gone.status_code, gone.json()["error"]) == (404, "folder_not_found")


async def test_a_stage_changed_meanwhile_refuses(client, office, owner):
    response = await client.post(
        f"/api/projects/{office.project}/stages/1/uploads",
        json={"row_version": 0, "name": "Planta.pdf", "size": 3},
        headers=owner,
    )
    assert (response.status_code, response.json()["error"]) == (409, "project_changed")


async def test_another_offices_upload_is_out_of_reach(client, office, owner, app, db_session):
    assert not await uploads.finish(
        db_session, await files_bucket(app), office.project, uuid.uuid4()
    )
