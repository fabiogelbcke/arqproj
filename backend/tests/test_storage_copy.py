"""The move to Unio's bucket, the copy (A50, phase 2): the plan made real in the tables and
the bucket, checked, as the owner login, and the same however often it runs."""

import dataclasses
import hashlib
import uuid
from datetime import UTC, datetime

import httpx2
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.commands.migrate_storage import (
    ProjectSource,
    SkipReason,
    StageSource,
    TenantSource,
    plan_tenant,
    refuse_if_switched,
    settle_names,
)
from backend.commands.storage_copy import copy_tenant
from backend.files.models import File, FileComparison, FileSection, FileVersion
from backend.projects.models import ProjectStage
from backend.storage.base import StorageError, StorageItem, StorageProblem
from backend.storage.memory import MemoryStorage
from backend.storage.objects import ObjectStore, version_key
from backend.tenancy.models import FileStore, Tenant
from backend.tests.test_object_store import BUCKET, FakeBucket, no_wait, token
from backend.tests.test_project_models import add_project
from backend.tests.test_tenancy_models import add_tenant

pytestmark = pytest.mark.anyio

PDF, JPEG = "application/pdf", "image/jpeg"


@pytest.fixture
async def store():
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(FakeBucket())) as client:
        yield ObjectStore(client, token, BUCKET, sleep=no_wait)


@pytest.fixture
async def jardim(db_session):
    """Alinea's Casa Jardim, its stage bound to Drive's folder "s1"."""
    tenant = await add_tenant(db_session, "alinea")
    project = await add_project(db_session, tenant, folder_id="p")
    stage = ProjectStage(
        tenant_id=tenant.id, project_id=project.id, position=1, title="Estudo", folder_id="s1"
    )
    db_session.add(stage)
    await db_session.flush()
    source = TenantSource(
        [
            ProjectSource(
                project.id, "Casa Jardim", "p", None, None, [StageSource(stage.id, "Estudo", "s1")]
            )
        ]
    )
    return tenant, stage, source


def drive() -> MemoryStorage:
    d = MemoryStorage()
    d.add_folder("p", "Casa Jardim")
    d.add_folder("s1", "Estudo", "p")
    d.add_file("pl1", "Planta.pdf", "s1", b"planta 1", PDF)
    d.add_file("pl2", "Planta v2.pdf", "s1", b"planta 2", PDF)
    d.add_file("before", "Cozinha (antes).jpg", "s1", b"antes", JPEG)
    d.add_file("after", "Cozinha (depois).jpg", "s1", b"depois", JPEG)
    d.add_folder("renders", "Renders", "s1")
    d.add_file("sala", "Sala.jpg", "renders", b"sala", JPEG)
    return d


class _AsOwner:
    """A session as the owner login the command uses (`MIGRATION_DATABASE_URL`),
    on the test's rolled-back connection."""

    def __init__(self, connection):
        self.session = AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        await self.session.close()


async def copy(db_session, store, d, jardim):
    tenant, _stage, source = jardim
    plan = await plan_tenant(d, source)
    settle_names(plan)
    connection = await db_session.connection()
    return await copy_tenant(plan, d, store, lambda: _AsOwner(connection), tenant.id)


def refuse(d: MemoryStorage, *folders: str) -> None:
    """Drive fails to list these folders, though they are there."""
    listing = d.list_folder

    async def list_folder(folder_id):
        if folder_id in folders:
            raise StorageError(StorageProblem.UNAVAILABLE)
        return await listing(folder_id)

    d.list_folder = list_folder


def rename(d: MemoryStorage, item_id: str, name: str) -> None:
    d._items[item_id] = dataclasses.replace(d._items[item_id], name=name)


async def shown(db, tenant) -> dict[str, list[str]]:
    """What the tables show: each file not archived, with its versions' Drive ids."""
    found = {}
    for file in await rows(db, File, tenant):
        if file.archived_at is None and file.hidden_at is None:
            versions = [v for v in await rows(db, FileVersion, tenant) if v.file_id == file.id]
            name = f"{file.name}.{file.extension}"
            assert name not in found
            found[name] = [v.drive_id for v in sorted(versions, key=lambda v: v.number)]
    return found


async def rows(db, model, tenant):
    return list(await db.scalars(select(model).where(model.tenant_id == tenant.id)))


async def stored_bytes(store, key) -> bytes:
    return b"".join([chunk async for chunk in store.chunks(key)])


# -- the first run ------------------------------------------------------------------


async def test_every_version_is_copied_checked_and_ready(db_session, store, jardim):
    tenant, stage, _source = jardim
    d = drive()
    done = await copy(db_session, store, d, jardim)
    assert (done.copied, done.already, done.failed) == (5, 0, [])
    assert list(done.places) == ["Casa Jardim"]
    assert done.places["Casa Jardim"] == [5, 0, 0, done.bytes]
    versions = await rows(db_session, FileVersion, tenant)
    assert len(versions) == 5
    for version in versions:
        assert version.ready_at is not None
        assert version.object_key == version_key(tenant.id, version.id)
        data = await stored_bytes(store, version.object_key)
        assert data == d._content[version.drive_id]
        assert version.sha256 == hashlib.sha256(data).hexdigest()
    planta = next(f for f in await rows(db_session, File, tenant) if f.name == "Planta")
    numbers = {v.number: v.drive_id for v in versions if v.file_id == planta.id}
    assert numbers == {1: "pl1", 2: "pl2"}
    assert (planta.stage_id, planta.section_id, planta.extension) == (stage.id, None, "pdf")


async def test_sections_and_pairs_are_written(db_session, store, jardim):
    tenant, stage, _source = jardim
    await copy(db_session, store, drive(), jardim)
    (section,) = await rows(db_session, FileSection, tenant)
    assert (section.stage_id, section.name, section.position) == (stage.id, "Renders", 1)
    sala = next(f for f in await rows(db_session, File, tenant) if f.name == "Sala")
    assert sala.section_id == section.id
    (pair,) = await rows(db_session, FileComparison, tenant)
    files = {f.id: f.name for f in await rows(db_session, File, tenant)}
    assert (files[pair.before_file_id], files[pair.after_file_id], pair.title) == (
        "Cozinha (antes)",
        "Cozinha (depois)",
        "Cozinha",
    )


# -- running again ------------------------------------------------------------------


async def test_a_second_run_copies_nothing_and_adds_no_rows(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    before = [len(await rows(db_session, m, tenant)) for m in (File, FileVersion, FileSection)]
    done = await copy(db_session, store, d, jardim)
    assert (done.copied, done.already, done.failed) == (0, 5, [])
    after = [len(await rows(db_session, m, tenant)) for m in (File, FileVersion, FileSection)]
    assert after == before
    assert len(await rows(db_session, FileComparison, tenant)) == 1


async def test_a_version_added_in_drive_since_joins_its_file(db_session, store, jardim):
    _tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    d.add_file("pl3", "Planta v3.pdf", "s1", b"planta 3", PDF)
    done = await copy(db_session, store, d, jardim)
    assert (done.copied, done.already) == (1, 5)
    new = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl3"))
    old = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert (new.file_id, new.number) == (old.file_id, 3)


async def test_a_file_hidden_in_drive_since_is_archived_in_place(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    d.add_folder("arq", "_arquivados", "s1")
    d._parents["sala"] = "arq"  # "Ocultar do cliente" moved it
    await copy(db_session, store, d, jardim)
    (sala,) = [f for f in await rows(db_session, File, tenant) if f.name == "Sala"]
    assert sala.archived_at is not None and sala.hidden_at is not None
    assert sala.section_id is None
    (section,) = await rows(db_session, FileSection, tenant)
    assert section.hidden_at is None  # still in Drive, now empty


async def test_a_section_gone_from_drive_is_hidden_not_removed(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    d._parents["sala"] = "s1"
    del d._items["renders"]
    await copy(db_session, store, d, jardim)
    (section,) = await rows(db_session, FileSection, tenant)
    assert section.hidden_at is not None


# -- failures ----------------------------------------------------------------------


async def test_a_copy_that_doesnt_match_drive_stays_unready_and_is_reported(
    db_session, store, jardim
):
    tenant, _stage, _source = jardim
    d = drive()
    item = d._items["pl1"]
    d._items["pl1"] = StorageItem(
        item.id, item.name, item.mime_type, item.size, item.modified_at, checksum="0" * 32
    )
    done = await copy(db_session, store, d, jardim)
    assert len(done.failed) == 1 and "Planta.pdf" in done.failed[0]
    version = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert version.ready_at is None and version.sha256 is None
    d._items["pl1"] = item  # put right: the next run copies it
    done = await copy(db_session, store, d, jardim)
    assert (done.copied, done.failed) == (1, [])
    fixed = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    # The first key holds the bytes that didn't match, and a key is written once
    # (the bucket's lock): the version took a new id, and so a new key.
    assert fixed.id != version.id and fixed.ready_at is not None
    assert fixed.object_key == version_key(tenant.id, fixed.id)
    assert await stored_bytes(store, fixed.object_key) == b"planta 1"


async def test_a_file_drive_wont_give_is_reported(db_session, store, jardim):
    d = drive()
    del d._content["sala"]
    done = await copy(db_session, store, d, jardim)
    assert any("Sala.jpg" in line for line in done.failed)
    assert done.copied == 4


async def test_another_tenants_copy_of_a_drive_id_is_never_taken(db_session, store, jardim):
    """Drive ids are unique per jardim only: the copy never finds another's."""
    tenant, _stage, _source = jardim
    norte = await add_tenant(db_session, "norte", "Norte")
    elsewhere = File(tenant_id=norte.id, purpose="logo", name="Logo", extension="png")
    db_session.add(elsewhere)
    await db_session.flush()
    norte_version = uuid.uuid4()
    db_session.add(
        FileVersion(
            id=norte_version,
            tenant_id=norte.id,
            file_id=elsewhere.id,
            number=1,
            object_key=version_key(norte.id, norte_version),
            size=1,
            content_type="image/png",
            drive_id="pl1",
            ready_at=func.now(),
        )
    )
    await db_session.flush()
    done = await copy(db_session, store, drive(), jardim)
    assert done.already == 0
    mine = await db_session.scalar(
        select(FileVersion).where(FileVersion.tenant_id == tenant.id, FileVersion.drive_id == "pl1")
    )
    assert mine is not None and mine.file_id != elsewhere.id


async def test_a_stage_drive_fails_to_list_keeps_its_sections(db_session, store, jardim):
    """Only a stage read whole settles its sections: an error never hides them."""
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    refuse(d, "s1")
    await copy(db_session, store, d, jardim)
    (section,) = await rows(db_session, FileSection, tenant)
    assert section.hidden_at is None


async def test_a_key_already_written_is_never_written_again(db_session, store, jardim):
    """A run stopped after the bytes went in but before the row was marked ready:
    the next run copies under a new id rather than overwriting."""
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    version = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "sala"))
    await db_session.execute(
        update(FileVersion).where(FileVersion.id == version.id).values(ready_at=None)
    )
    written = []
    put = store.put
    store.put = lambda key, *a: written.append(key) or put(key, *a)
    done = await copy(db_session, store, d, jardim)
    assert done.copied == 1
    again = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "sala"))
    assert again.id != version.id
    assert written == [version_key(tenant.id, again.id)]


async def test_the_bucket_failing_is_reported_per_file_not_a_crash(db_session, store, jardim):
    """A Cloud Storage error while checking or copying a version (after the
    store's own retries) lands in the report's failures; the run carries on."""
    d = drive()

    async def unavailable(*_args):
        raise StorageError(StorageProblem.UNAVAILABLE, "Google says no")

    store.size_of = unavailable
    done = await copy(db_session, store, d, jardim)
    assert done.copied == 0 and len(done.failed) == 5
    del store.size_of
    await copy(db_session, store, d, jardim)  # copied now
    store.stat = unavailable
    done = await copy(db_session, store, d, jardim)
    assert done.already == 0 and len(done.failed) == 5
    assert all("armazenamento indisponível" in line for line in done.failed)


async def test_a_file_put_in_drives_trash_since_is_archived(db_session, store, jardim):
    """It stops showing, as on the page today; and a new file of its name, made
    since, is copied beside it."""
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    for item_id in ("pl1", "pl2"):
        del d._items[item_id]
    d.add_file("pl-new", "Planta.pdf", "s1", b"nova", PDF)
    done = await copy(db_session, store, d, jardim)
    assert done.archived == ["Planta.pdf"] and done.failed == []
    plantas = [f for f in await rows(db_session, File, tenant) if f.name == "Planta"]
    assert sorted(f.archived_at is None for f in plantas) == [False, True]


async def test_a_version_deleted_in_drive_is_reported_not_removed(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    del d._items["pl2"]
    done = await copy(db_session, store, d, jardim)
    assert done.attention == ["Casa Jardim / Estudo: Planta.pdf v2"]
    assert len(await rows(db_session, FileVersion, tenant)) == 5


async def test_a_pair_made_anew_in_drive_replaces_the_old_one(db_session, store, jardim):
    """The "before" image replaced in Drive: the old pair goes (its files stay),
    and the new one is written, though it holds the same "after"."""
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    del d._items["before"]
    d.add_file("before-2", "Cozinha (antes).jpg", "s1", b"antes 2", JPEG)
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    (pair,) = await rows(db_session, FileComparison, tenant)
    new = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "before-2"))
    after = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "after"))
    assert (pair.before_file_id, pair.after_file_id) == (new.file_id, after.file_id)


async def test_a_pair_moved_to_another_stage_moves_whole(db_session, store, jardim):
    tenant, stage, source = jardim
    second = ProjectStage(
        tenant_id=tenant.id,
        project_id=stage.project_id,
        position=2,
        title="Anteprojeto",
        folder_id="s2",
    )
    db_session.add(second)
    await db_session.flush()
    source.projects[0].stages.append(StageSource(second.id, "Anteprojeto", "s2"))
    d = drive()
    await copy(db_session, store, d, jardim)
    d.add_folder("s2", "Anteprojeto", "p")
    for item_id in ("before", "after"):
        d._parents[item_id] = "s2"
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    (pair,) = await rows(db_session, FileComparison, tenant)
    assert pair.stage_id == second.id


async def test_content_replaced_in_drive_since_is_copied_again(db_session, store, jardim):
    """Same Drive file, new bytes (Drive's "upload new version"): copied again
    under a new key, never left as the old content."""
    _tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    first = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    d._content["pl1"] = b"planta 1, revista"
    d._items["pl1"] = dataclasses.replace(d._items["pl1"], size=len(d._content["pl1"]))
    done = await copy(db_session, store, d, jardim)
    assert (done.changed, done.copied, done.already) == (1, 1, 4)
    again = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert again.id != first.id
    assert await stored_bytes(store, again.object_key) == b"planta 1, revista"
    assert await stored_bytes(store, first.object_key) == b"planta 1"  # written once, kept
    assert again.size == len(b"planta 1, revista")
    done = await copy(db_session, store, d, jardim)  # and settled: nothing more to do
    assert (done.changed, done.copied, done.already) == (0, 0, 5)


async def test_content_of_the_same_size_is_compared_by_md5(db_session, store, jardim):
    d = drive()
    await copy(db_session, store, d, jardim)
    for item_id in ("pl1", "sala"):  # Drive's MD5: one as copied, one changed
        content = d._content[item_id] if item_id == "pl1" else b"SALA"
        d._items[item_id] = dataclasses.replace(
            d._items[item_id], checksum=hashlib.md5(content).hexdigest()
        )
    d._content["sala"] = b"SALA"
    done = await copy(db_session, store, d, jardim)
    assert (done.changed, done.already) == (1, 4)


# -- the office goes on working in Drive between runs ---------------------------------


async def test_the_date_is_drives_not_the_copys(db_session, store, jardim):
    d = drive()
    old = datetime(2025, 3, 1, tzinfo=UTC)
    d._items["pl1"] = dataclasses.replace(d._items["pl1"], modified_at=old)
    await copy(db_session, store, d, jardim)
    version = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert version.created_at == old
    new = datetime(2025, 4, 1, tzinfo=UTC)  # its content replaced: a new row, Drive's new date
    d._content["pl1"] = b"planta 1, revista"
    d._items["pl1"] = dataclasses.replace(d._items["pl1"], size=17, modified_at=new)
    await copy(db_session, store, d, jardim)
    version = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert version.created_at == new


async def test_versions_now_two_documents_become_two_files(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    before = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    rename(d, "pl2", "Corte.pdf")
    done = await copy(db_session, store, d, jardim)
    assert (done.failed, done.copied) == ([], 0)  # the bytes are already there
    now = await shown(db_session, tenant)
    assert (now["Planta.pdf"], now["Corte.pdf"]) == (["pl1"], ["pl2"])
    after = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl1"))
    assert after.file_id == before.file_id  # the one still called so keeps the row


async def test_two_files_now_one_document_become_its_versions(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    d.add_file("corte", "Corte.pdf", "s1", b"corte", PDF)
    await copy(db_session, store, d, jardim)
    rename(d, "corte", "Planta v3.pdf")
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    now = await shown(db_session, tenant)
    assert now["Planta.pdf"] == ["pl1", "pl2", "corte"] and "Corte.pdf" not in now


async def test_a_version_renumbered_in_drive_takes_the_new_number(db_session, store, jardim):
    d = drive()
    await copy(db_session, store, d, jardim)
    rename(d, "pl2", "Planta v3.pdf")
    done = await copy(db_session, store, d, jardim)
    version = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl2"))
    assert (done.failed, version.number) == ([], 3)


async def test_versions_that_swap_numbers(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    rename(d, "pl1", "Planta v2.pdf")
    rename(d, "pl2", "Planta.pdf")
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    assert (await shown(db_session, tenant))["Planta.pdf"] == ["pl2", "pl1"]


async def test_a_version_deleted_and_uploaded_again_replaces_it(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    del d._items["pl2"]
    d.add_file("pl2b", "Planta v2.pdf", "s1", b"planta 2, certa", PDF)
    done = await copy(db_session, store, d, jardim)
    assert (done.failed, done.copied) == ([], 1)
    assert (await shown(db_session, tenant))["Planta.pdf"] == ["pl1", "pl2b"]
    old = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "pl2"))
    assert (await db_session.get(File, old.file_id)).archived_at is not None  # kept, aside
    done = await copy(db_session, store, d, jardim)  # settled
    assert (done.failed, done.attention, done.already) == ([], [], 5)


async def test_a_version_deleted_in_drive_is_no_longer_current(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    del d._items["pl2"]
    await copy(db_session, store, d, jardim)
    assert (await shown(db_session, tenant))["Planta.pdf"] == ["pl1"]


async def test_files_that_swap_names(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    d.add_file("a", "A.pdf", "s1", b"a", PDF)
    d.add_file("b", "B.pdf", "s1", b"b", PDF)
    await copy(db_session, store, d, jardim)
    rename(d, "a", "B.pdf")
    rename(d, "b", "A.pdf")
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    now = await shown(db_session, tenant)
    assert (now["A.pdf"], now["B.pdf"]) == (["b"], ["a"])


async def test_a_name_reused_after_hiding_needs_one_run(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    d.add_folder("arq", "_arquivados", "s1")
    d._parents["pl1"] = d._parents["pl2"] = "arq"
    d.add_file("nova", "Planta.pdf", "s1", b"nova", PDF)
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    assert (await shown(db_session, tenant))["Planta.pdf"] == ["nova"]


async def test_a_file_hidden_beside_an_old_one_of_its_name_is_hidden(db_session, store, jardim):
    """In `_arquivados` its v1 clashes with the old file's, so its versions become
    documents apart: whatever they are called now, clients see none of them."""
    tenant, _stage, _source = jardim
    d = drive()
    d.add_folder("arq", "_arquivados", "s1")
    d.add_file("velha", "Planta.pdf", "arq", b"velha", PDF)
    await copy(db_session, store, d, jardim)
    d._parents["pl1"] = d._parents["pl2"] = "arq"
    done = await copy(db_session, store, d, jardim)
    assert done.failed == []
    seen = [i for ids in (await shown(db_session, tenant)).values() for i in ids]
    assert not {"pl1", "pl2", "velha"} & set(seen)


@pytest.mark.parametrize("how", ["trashed", "moved"])
async def test_a_stage_whose_folder_left_the_project_shows_nothing(db_session, store, jardim, how):
    tenant, _stage, _source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    if how == "trashed":
        del d._items["s1"]
    else:
        d._parents["s1"] = None
    await copy(db_session, store, d, jardim)
    assert await shown(db_session, tenant) == {}
    assert all(s.hidden_at for s in await rows(db_session, FileSection, tenant))
    assert len(await rows(db_session, FileVersion, tenant)) == 5  # kept


async def test_a_subfolder_drive_fails_to_list_archives_nothing(db_session, store, jardim):
    tenant, _stage, _source = jardim
    d = drive()
    d.add_folder("arq", "_arquivados", "s1")
    d._parents["renders"] = "arq"  # "Ocultar seção"
    await copy(db_session, store, d, jardim)
    refuse(d, "arq")
    done = await copy(db_session, store, d, jardim)
    assert done.unread and done.archived == []
    assert any("Rode de novo" in line for line in done.lines())
    sala = next(f for f in await rows(db_session, File, tenant) if f.name == "Sala")
    assert sala.archived_at is None


async def test_a_pair_survives_a_run_that_couldnt_write_one_side(db_session, store, jardim):
    tenant, _stage, source = jardim
    d = drive()
    await copy(db_session, store, d, jardim)
    plan = await plan_tenant(d, source)
    settle_names(plan)
    next(f for f in plan.files if f.name == "Cozinha (antes)").extension = "não cabe"
    connection = await db_session.connection()
    done = await copy_tenant(plan, d, store, lambda: _AsOwner(connection), tenant.id)
    assert any("não coube" in line for line in done.failed)
    assert len(await rows(db_session, FileComparison, tenant)) == 1


async def test_a_failed_new_copy_keeps_the_one_before(db_session, store, jardim):
    d = drive()
    await copy(db_session, store, d, jardim)
    first = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "sala"))
    d._items["sala"] = dataclasses.replace(d._items["sala"], size=9)
    content = d._content.pop("sala")  # Drive won't give it
    done = await copy(db_session, store, d, jardim)
    assert any("Sala.jpg" in line for line in done.failed)
    now = await db_session.scalar(select(FileVersion).where(FileVersion.drive_id == "sala"))
    assert (now.id, now.ready_at is not None) == (first.id, True)
    assert await stored_bytes(store, now.object_key) == content


def with_cover(d, source, cover="capa"):
    if "capa-f" not in d._items:
        d.add_folder("capa-f", "_capa", "p")
    d.add_file(cover, f"{cover}.jpg", "capa-f", cover.encode(), JPEG)
    source.projects[0].cover_folder_id = "capa-f"
    source.projects[0].cover_file_id = cover


async def covers(db, tenant) -> dict[str, bool]:
    files = {f.id: f for f in await rows(db, File, tenant) if f.purpose == "cover"}
    return {
        v.drive_id: files[v.file_id].archived_at is None
        for v in await rows(db, FileVersion, tenant)
        if v.file_id in files
    }


async def test_a_replaced_cover_is_archived(db_session, store, jardim):
    tenant, _stage, source = jardim
    d = drive()
    with_cover(d, source)
    await copy(db_session, store, d, jardim)
    del d._items["capa"]  # the app puts the old one in Drive's trash
    with_cover(d, source, "capa-nova")
    done = await copy(db_session, store, d, jardim)
    assert await covers(db_session, tenant) == {"capa": False, "capa-nova": True}
    assert done.archived == ["capa.jpg"]


async def test_a_cover_drive_fails_to_give_stays(db_session, store, jardim):
    tenant, _stage, source = jardim
    d = drive()
    with_cover(d, source)
    await copy(db_session, store, d, jardim)
    refuse(d, "capa-f")

    async def unavailable(_item_id):
        raise StorageError(StorageProblem.UNAVAILABLE)

    d.get = unavailable
    done = await copy(db_session, store, d, jardim)
    assert done.unread and await covers(db_session, tenant) == {"capa": True}


async def test_a_cover_in_a_stages_folder_stays_in_the_stage(db_session, store, jardim):
    tenant, _stage, source = jardim
    d = drive()
    with_cover(d, source)
    d._parents["capa"] = "s1"
    plan = await plan_tenant(d, source)
    assert [(s.name, s.reason) for s in plan.skipped] == [("capa.jpg", SkipReason.ELSEWHERE)]
    for _run in range(2):
        done = await copy(db_session, store, d, jardim)
        assert done.failed == []
        assert (await shown(db_session, tenant))["capa.jpg"] == ["capa"]


async def test_no_copy_once_the_tenant_is_switched(db_session, jardim):
    tenant, _stage, _source = jardim
    connection = await db_session.connection()
    await refuse_if_switched(lambda: _AsOwner(connection), "alinea")
    await db_session.execute(
        update(Tenant).where(Tenant.id == tenant.id).values(file_store=FileStore.BUCKET)
    )
    with pytest.raises(SystemExit):
        await refuse_if_switched(lambda: _AsOwner(connection), "alinea")
