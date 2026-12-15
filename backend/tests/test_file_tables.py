"""The file tables' rules (A50, 0061), held by the database: where each kind of
file sits, one name per place, version keys made from the tenant and the
version only, nothing pointing into another tenant, pairs inside one stage, and
an app that never deletes a file or rewrites a version."""

import uuid

import pytest
from sqlalchemy import delete, text, update

from backend.files.models import File as StoredFile
from backend.files.models import FileComparison, FilePurpose, FileSection, FileVersion
from backend.projects.models import ProjectStage
from backend.tenancy.models import FileStore
from backend.tests.test_project_models import add_project
from backend.tests.test_tenancy_models import add_tenant, assert_refused

pytestmark = pytest.mark.anyio


@pytest.fixture
async def alinea(db_session):
    return await add_tenant(db_session, "alinea")


@pytest.fixture
async def norte(db_session):
    return await add_tenant(db_session, "norte", "Estúdio Norte")


async def checked_now(session):
    """Deferred rules are checked at commit; this checks them at once."""
    await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


async def a_stage(session, tenant, project, position=1, title="Estudo preliminar"):
    stage = ProjectStage(tenant_id=tenant.id, project_id=project.id, position=position, title=title)
    session.add(stage)
    await session.flush()
    return stage


async def a_section(session, tenant, stage, name="Plantas", position=1, **values):
    section = FileSection(
        tenant_id=tenant.id, stage_id=stage.id, name=name, position=position, **values
    )
    session.add(section)
    await session.flush()
    return section


def project_file(tenant, stage, name="Planta", extension="pdf", section=None, **values):
    fields = {
        "tenant_id": tenant.id,
        "purpose": FilePurpose.PROJECT,
        "project_id": stage.project_id,
        "stage_id": stage.id,
        "section_id": section.id if section else None,
        "name": name,
        "extension": extension,
    }
    return StoredFile(**(fields | values))


async def added(session, row):
    session.add(row)
    await session.flush()
    return row


def version(tenant, file, number=1, key_tenant=None, **values):
    version_id = uuid.uuid4()
    key_tenant = key_tenant or tenant
    return FileVersion(
        id=version_id,
        tenant_id=tenant.id,
        file_id=file.id,
        number=number,
        object_key=f"t/{key_tenant.id}/v/{version_id}",
        size=1024,
        content_type="application/pdf",
        **values,
    )


@pytest.fixture
async def place(db_session, alinea):
    """Alinea's project with one stage."""
    project = await add_project(db_session, alinea)
    return project, await a_stage(db_session, alinea, project)


# -- where each kind of file sits ---------------------------------------------------


async def test_a_project_file_sits_in_a_stage_of_its_project(db_session, alinea, place):
    _project, stage = place
    await added(db_session, project_file(alinea, stage))
    db_session.add(project_file(alinea, stage, name="Corte", stage_id=None))
    await assert_refused(db_session, db_session.flush(), "ck_files_place_matches_purpose")


async def test_a_cover_belongs_to_a_project_and_no_stage(db_session, alinea, place):
    project, stage = place
    cover = dict(tenant_id=alinea.id, purpose=FilePurpose.COVER, name="Capa", extension="jpg")
    await added(db_session, StoredFile(project_id=project.id, **cover))
    db_session.add(StoredFile(project_id=project.id, stage_id=stage.id, **cover))
    await assert_refused(db_session, db_session.flush(), "ck_files_place_matches_purpose")


@pytest.mark.parametrize("purpose", [FilePurpose.LOGO, FilePurpose.PORTFOLIO])
async def test_logos_and_portfolio_media_belong_to_the_tenant_alone(
    db_session, alinea, place, purpose
):
    project, _stage = place
    tenant_file = dict(tenant_id=alinea.id, purpose=purpose, name="Marca", extension="png")
    await added(db_session, StoredFile(**tenant_file))
    db_session.add(StoredFile(project_id=project.id, **tenant_file))
    await assert_refused(db_session, db_session.flush(), "ck_files_place_matches_purpose")


async def test_a_file_never_sits_in_another_projects_stage(db_session, alinea, place):
    project, _stage = place
    other = await add_project(db_session, alinea, "casa-praia", name="Casa Praia")
    other_stage = await a_stage(db_session, alinea, other)
    db_session.add(project_file(alinea, other_stage, project_id=project.id))
    await db_session.flush()
    await assert_refused(db_session, checked_now(db_session), "fk_files_stage")


async def test_a_file_never_sits_in_another_stages_section(db_session, alinea, place):
    project, stage = place
    second = await a_stage(db_session, alinea, project, position=2, title="Anteprojeto")
    section = await a_section(db_session, alinea, second)
    await added(db_session, project_file(alinea, second, section=section))  # its own stage's
    db_session.add(project_file(alinea, stage, name="Corte", section=section))
    await db_session.flush()
    await assert_refused(db_session, checked_now(db_session), "fk_files_section")


async def test_a_section_belongs_to_a_stage_of_its_tenant(db_session, alinea, norte, place):
    _project, stage = place
    db_session.add(FileSection(tenant_id=norte.id, stage_id=stage.id, name="Plantas", position=1))
    await assert_refused(db_session, db_session.flush(), "fk_file_sections_stage")


async def test_a_stage_with_files_is_not_removed_with_them(db_session, alinea, place):
    """Removing a stage leaves its files in Drive today; on the bucket the stage stays
    until its files are dealt with, rather than losing them."""
    _project, stage = place
    await added(db_session, project_file(alinea, stage))
    await db_session.execute(delete(ProjectStage).where(ProjectStage.id == stage.id))
    await assert_refused(db_session, checked_now(db_session), "fk_files_stage")


# -- names ---------------------------------------------------------------------------


async def test_two_files_of_one_name_never_sit_side_by_side(db_session, alinea, place):
    _project, stage = place
    await added(db_session, project_file(alinea, stage))
    db_session.add(project_file(alinea, stage))
    await assert_refused(db_session, db_session.flush(), "uq_files_name_in_place")


async def test_a_name_is_free_in_another_place_or_with_another_extension(db_session, alinea, place):
    project, stage = place
    section = await a_section(db_session, alinea, stage)
    second = await a_stage(db_session, alinea, project, position=2, title="Anteprojeto")
    await added(db_session, project_file(alinea, stage))
    await added(db_session, project_file(alinea, stage, extension="dwg"))  # another file
    await added(db_session, project_file(alinea, stage, section=section))
    await added(db_session, project_file(alinea, second))
    db_session.add(project_file(alinea, stage, section=section))
    await assert_refused(db_session, db_session.flush(), "uq_files_name_in_place")


async def test_an_archived_files_name_can_be_used_again(db_session, alinea, place):
    _project, stage = place
    old = await added(db_session, project_file(alinea, stage))
    await db_session.execute(
        update(StoredFile).where(StoredFile.id == old.id).values(archived_at=text("now()"))
    )
    await added(db_session, project_file(alinea, stage))  # no error


async def test_tenant_files_may_share_a_name(db_session, alinea):
    """Names are unique per place; logos and portfolio photos have none."""
    for _ in range(2):
        db_session.add(
            StoredFile(tenant_id=alinea.id, purpose=FilePurpose.LOGO, name="Logo", extension="svg")
        )
    await db_session.flush()  # no error


@pytest.mark.parametrize("extension", ["PDF", ".pdf", "tar.gz", "x" * 17])
async def test_an_extension_is_lowercase_without_its_dot(db_session, alinea, place, extension):
    _project, stage = place
    db_session.add(project_file(alinea, stage, extension=extension))
    await assert_refused(db_session, db_session.flush(), "ck_files_extension_format")


async def test_a_file_without_an_extension_is_allowed(db_session, alinea, place):
    _project, stage = place
    await added(db_session, project_file(alinea, stage, name="LEIAME", extension=""))


async def test_two_shown_sections_of_a_stage_never_share_a_name(db_session, alinea, place):
    _project, stage = place
    await a_section(db_session, alinea, stage)
    db_session.add(FileSection(tenant_id=alinea.id, stage_id=stage.id, name="Plantas", position=2))
    await assert_refused(db_session, db_session.flush(), "uq_file_sections_shown_name")


async def test_a_hidden_sections_name_can_be_used_again(db_session, alinea, place):
    """As on Drive, where "Ocultar seção" moved the folder into `_arquivados`."""
    _project, stage = place
    await a_section(db_session, alinea, stage, hidden_at=text("now()"))
    await a_section(db_session, alinea, stage, position=2)  # no error


async def test_sections_swap_places_in_one_change(db_session, alinea, place):
    _project, stage = place
    first = await a_section(db_session, alinea, stage, "Plantas", 1)
    second = await a_section(db_session, alinea, stage, "Renders", 2)
    await db_session.execute(
        update(FileSection).where(FileSection.id == first.id).values(position=2)
    )
    await db_session.execute(
        update(FileSection).where(FileSection.id == second.id).values(position=1)
    )
    await checked_now(db_session)  # no error


# -- versions -------------------------------------------------------------------------


async def test_a_files_versions_have_distinct_numbers(db_session, alinea, place):
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    await added(db_session, version(alinea, file, 1))
    await added(db_session, version(alinea, file, 2))
    db_session.add(version(alinea, file, 2))
    await assert_refused(db_session, db_session.flush(), "uq_file_versions_file_id_number")


async def test_a_versions_key_is_made_from_its_tenant_and_its_id(db_session, alinea, norte, place):
    """Never from a name or a path: the key a browser could not choose."""
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    await added(db_session, version(alinea, file))
    db_session.add(version(alinea, file, 2, key_tenant=norte))
    await assert_refused(db_session, db_session.flush(), "ck_file_versions_object_key_format")


async def test_a_key_naming_a_path_is_refused(db_session, alinea, place):
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    row = version(alinea, file)
    row.object_key = f"t/{alinea.id}/v/{row.id}/../../outra"
    db_session.add(row)
    await assert_refused(db_session, db_session.flush(), "ck_file_versions_object_key_format")


async def test_a_version_belongs_to_a_file_of_its_tenant(db_session, alinea, norte, place):
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    db_session.add(version(norte, file))
    await assert_refused(db_session, db_session.flush(), "fk_file_versions_file")


@pytest.mark.parametrize("sha256", ["ABC", "0" * 63, "G" * 64])
async def test_a_fingerprint_is_a_sha256_in_lowercase_hex(db_session, alinea, place, sha256):
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    await added(db_session, version(alinea, file, 1, sha256="0f" * 32))
    db_session.add(version(alinea, file, 2, sha256=sha256))
    await assert_refused(db_session, db_session.flush(), "ck_file_versions_sha256_format")


async def test_a_drive_file_is_copied_once_per_tenant(db_session, alinea, norte, place):
    """The migration finds what it copied already by the Drive file's id."""
    _project, stage = place
    file = await added(db_session, project_file(alinea, stage))
    await added(db_session, version(alinea, file, 1, drive_id="drive-1"))
    norte_project = await add_project(db_session, norte)
    norte_file = await added(
        db_session, project_file(norte, await a_stage(db_session, norte, norte_project))
    )
    await added(db_session, version(norte, norte_file, 1, drive_id="drive-1"))  # its own Drive
    db_session.add(version(alinea, file, 2, drive_id="drive-1"))
    await assert_refused(db_session, db_session.flush(), "uq_file_versions_drive_id")


# -- before-and-after pairs -----------------------------------------------------------


def pair(tenant, stage, before, after, **values):
    return FileComparison(
        tenant_id=tenant.id,
        stage_id=stage.id,
        before_file_id=before.id,
        after_file_id=after.id,
        title="Cozinha",
        **values,
    )


async def two_images(session, tenant, stage):
    before = await added(session, project_file(tenant, stage, "Cozinha (antes)", "jpg"))
    after = await added(session, project_file(tenant, stage, "Cozinha (depois)", "jpg"))
    return before, after


async def test_a_pairs_files_are_in_its_stage(db_session, alinea, place):
    project, stage = place
    before, _after = await two_images(db_session, alinea, stage)
    second = await a_stage(db_session, alinea, project, position=2, title="Anteprojeto")
    elsewhere = await added(db_session, project_file(alinea, second, "Sala", "jpg"))
    db_session.add(pair(alinea, stage, before, elsewhere))
    await db_session.flush()
    await assert_refused(db_session, checked_now(db_session), "fk_file_comparisons_after")


async def test_a_pair_never_takes_another_tenants_file(db_session, alinea, norte, place):
    _project, stage = place
    before, after = await two_images(db_session, alinea, stage)
    db_session.add(pair(norte, stage, before, after))
    await db_session.flush()
    await assert_refused(db_session, checked_now(db_session), "fk_file_comparisons_")


async def test_a_file_is_the_before_of_one_pair_at_most(db_session, alinea, place):
    _project, stage = place
    before, after = await two_images(db_session, alinea, stage)
    other = await added(db_session, project_file(alinea, stage, "Sala (depois)", "jpg"))
    await added(db_session, pair(alinea, stage, before, after))
    db_session.add(pair(alinea, stage, before, other))
    await assert_refused(db_session, db_session.flush(), "uq_file_comparisons_before_file_id")


async def test_a_pair_has_two_files(db_session, alinea, place):
    _project, stage = place
    before, _after = await two_images(db_session, alinea, stage)
    db_session.add(pair(alinea, stage, before, before))
    await assert_refused(db_session, db_session.flush(), "ck_file_comparisons_two_files")


async def test_a_pair_moves_to_another_stage_in_one_change(db_session, alinea, place):
    project, stage = place
    before, after = await two_images(db_session, alinea, stage)
    comparison = await added(db_session, pair(alinea, stage, before, after))
    second = await a_stage(db_session, alinea, project, position=2, title="Anteprojeto")
    for file in (before, after):
        await db_session.execute(
            update(StoredFile).where(StoredFile.id == file.id).values(stage_id=second.id)
        )
    await db_session.execute(
        update(FileComparison).where(FileComparison.id == comparison.id).values(stage_id=second.id)
    )
    await checked_now(db_session)  # no error


# -- what the app may do ------------------------------------------------------------


async def privilege(session, table, privilege, column=None):
    role = await session.scalar(text("SELECT current_database() || '_app'"))
    if column:
        query = "SELECT has_column_privilege(:role, :table, :column, :privilege)"
        values = {"role": role, "table": table, "column": column, "privilege": privilege}
    else:
        query = "SELECT has_table_privilege(:role, :table, :privilege)"
        values = {"role": role, "table": table, "privilege": privilege}
    return await session.scalar(text(query), values)


@pytest.mark.parametrize("table", ["files", "file_versions", "file_sections"])
async def test_the_app_never_deletes_a_file_a_version_or_a_section(db_session, table):
    """Nothing is deleted (A31): archiving and hiding set a date."""
    assert await privilege(db_session, table, "INSERT")  # the check reads grants at all
    assert not await privilege(db_session, table, "DELETE")


@pytest.mark.parametrize("column", ["file_id", "number", "object_key", "size", "content_type"])
async def test_the_app_never_rewrites_a_version(db_session, column):
    assert await privilege(db_session, "file_versions", "UPDATE", "ready_at")
    assert not await privilege(db_session, "file_versions", "UPDATE", column)


# -- where a tenant's files live ---------------------------------------------------


async def test_every_tenant_starts_on_drive_without_a_backup(db_session, alinea):
    await db_session.refresh(alinea)
    assert alinea.file_store is FileStore.DRIVE
    assert alinea.drive_backup is False


@pytest.mark.parametrize("store", list(FileStore))
async def test_the_database_accepts_every_file_store_the_app_knows(db_session, alinea, store):
    await db_session.execute(
        text("UPDATE tenants SET file_store = :store WHERE id = :id"),
        {"store": store.value, "id": alinea.id},
    )
    await db_session.flush()


async def test_the_providers_name_is_no_longer_a_file_store(db_session, alinea):
    """0062 renamed `r2` to `bucket`: the value names no provider (A50)."""
    change = db_session.execute(
        text("UPDATE tenants SET file_store = 'r2' WHERE id = :id"), {"id": alinea.id}
    )
    await assert_refused(db_session, change, "ck_tenants_file_store_known")


async def test_an_unknown_file_store_is_refused(db_session, alinea):
    change = db_session.execute(
        text("UPDATE tenants SET file_store = 'dropbox' WHERE id = :id"), {"id": alinea.id}
    )
    await assert_refused(db_session, change, "ck_tenants_file_store_known")
