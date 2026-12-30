"""The move to Unio's bucket, dry run (A50, phase 2): a tenant's Drive read into the rows
the move would make, by the page's own rules, with what is renamed and what is
not copied reported, and nothing written."""

import uuid

import pytest

from backend.commands import migrate_storage
from backend.commands.migrate_storage import (
    ProjectSource,
    SkipReason,
    StageSource,
    TenantSource,
    load_tenant,
    plan_tenant,
    read_tenant,
    report,
    settle_names,
)
from backend.files.models import FilePurpose
from backend.office.models import LogoType, OfficeProfile
from backend.portfolio.models import Portfolio
from backend.projects.enums import CoverType
from backend.projects.models import ProjectStage
from backend.settings import Settings
from backend.storage.base import SHORTCUT_TYPE, StorageError, StorageItem, StorageProblem
from backend.storage.folder import FolderStorage
from backend.storage.memory import MemoryStorage
from backend.storage.models import StorageConnection, StorageKind
from backend.tests.test_database_rules import a_work, photo, video
from backend.tests.test_project_models import add_project
from backend.tests.test_tenancy_models import add_tenant

pytestmark = pytest.mark.anyio

PROJECT = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
STUDY = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000001")
GONE = uuid.UUID("bbbbbbbb-0000-4000-8000-000000000002")
PDF, JPEG, DWG = "application/pdf", "image/jpeg", "application/acad"


def drive() -> MemoryStorage:
    """Casa Jardim as Drive holds it: one stage with everything the walk meets."""
    d = MemoryStorage()
    d.add_folder("p", "Casa Jardim")
    d.add_file("meta", "_project.json", "p", b"{}", "application/json")
    d.add_file("notes", "Notas.txt", "p", b"x", "text/plain")
    d.add_folder("s1", "1 Estudo preliminar", "p")
    for item_id, name in (
        ("pl1", "Planta.pdf"),
        ("pl2", "Planta v2.pdf"),
        ("pl3", "Planta v3.pdf"),
    ):
        d.add_file(item_id, name, "s1", b"x" * 10, PDF)
    d.add_file("dwg", "Planta.dwg", "s1", b"d", DWG)
    d.add_file("m1", "Memorial.pdf", "s1", b"m", PDF)
    d.add_file("m2", "Memorial.pdf", "s1", b"mm", PDF)  # Drive allows two of one name
    d.add_file("old-hidden", "_Fachada.jpg", "s1", b"f", JPEG)  # hidden before 21 Nov
    d.add_file("before", "Cozinha (antes).jpg", "s1", b"a", JPEG)
    d.add_file("after", "Cozinha (depois - Obra).jpg", "s1", b"b", JPEG)
    d.add_file("doc", "Caderno", "s1", b"", "application/vnd.google-apps.document")
    d._add(StorageItem("link", "Atalho", SHORTCUT_TYPE, None, d._items["p"].modified_at), "s1")
    d.add_folder("renders", "Renders", "s1")
    d.add_file("sala", "Sala.jpg", "renders", b"s", JPEG)
    d.add_folder("deeper", "Antigos", "renders")
    d.add_folder("renders-arq", "_arquivados", "renders")
    d.add_file("quarto", "Quarto.jpg", "renders-arq", b"q", JPEG)
    d.add_folder("arq", "_arquivados", "s1")
    d.add_file("detalhe", "Detalhe.pdf", "arq", b"d", PDF)
    d.add_folder("hidden-section", "Renders", "arq")  # "Ocultar seção": its name is free
    d.add_file("terreo", "Térreo.pdf", "hidden-section", b"t", PDF)
    d.add_folder("old-section", "_Mobiliário", "s1")
    d.add_file("mesa", "Mesa.pdf", "old-section", b"m", PDF)
    d.add_folder("capa", "_capa", "p")
    d.add_file("cover", "capa.jpg", "capa", b"c", JPEG)
    d.add_file("old-cover", "capa-antiga.jpg", "capa", b"o", JPEG)
    d.add_folder("marca", "_marca")
    d.add_file("logo", "logo.svg", "marca", b"<svg/>", "image/svg+xml")
    d.add_file("old-logo", "logo-velho.png", "marca", b"p", "image/png")
    d.add_folder("portfolio", "_portfolio")
    d.add_file("photo", "foto-1.jpg", "portfolio", b"f", JPEG)
    return d


def jardim_source() -> TenantSource:
    return TenantSource(
        [
            ProjectSource(
                PROJECT,
                "Casa Jardim",
                "p",
                "capa",
                "cover",
                [
                    StageSource(STUDY, "Estudo preliminar", "s1"),
                    StageSource(GONE, "Anteprojeto", "deleted-in-drive"),
                ],
            )
        ],
        brand_folder_id="marca",
        logo_ids={"logo", "vanished"},
        portfolio_folder_id="portfolio",
        portfolio_ids={"photo"},
    )


@pytest.fixture
async def plan():
    planned = await plan_tenant(drive(), jardim_source())
    settle_names(planned)
    return planned


def named(plan, shown, **where):
    found = [
        f
        for f in plan.files
        if f.shown == shown and all(getattr(f, k) == v for k, v in where.items())
    ]
    assert len(found) == 1, (shown, [f.shown for f in plan.files])
    return found[0]


def skipped(plan, reason):
    return sorted(s.name for s in plan.skipped if s.reason is reason)


# -- what the page shows becomes rows as it shows them -------------------------------


async def test_a_documents_versions_become_one_file(plan):
    planta = named(plan, "Planta.pdf")
    assert [v.number for v in planta.versions] == [1, 2, 3]
    assert [v.item.id for v in planta.versions] == ["pl1", "pl2", "pl3"]
    assert (planta.purpose, planta.project_id, planta.stage_id) == (
        FilePurpose.PROJECT,
        PROJECT,
        STUDY,
    )
    assert not planta.archived and not planta.hidden and planta.section is None


async def test_another_extension_is_another_file(plan):
    assert named(plan, "Planta.dwg").versions[0].item.id == "dwg"


async def test_two_files_of_one_name_keep_both_the_second_renamed(plan):
    first, second = named(plan, "Memorial.pdf"), named(plan, "Memorial (2).pdf")
    assert {first.versions[0].item.id, second.versions[0].item.id} == {"m1", "m2"}
    assert second.renamed_from == "Memorial.pdf"
    line = "Casa Jardim / Estudo preliminar: Memorial.pdf → Memorial (2).pdf"
    assert line in report(plan, "alinea")


async def test_files_claiming_one_version_are_listed_to_fix_before_the_switch():
    d = drive()
    for item_id, name, folder in (
        ("c1", "Corte.pdf", "renders"),
        ("c2", "Corte v2.pdf", "renders"),
        ("c3", "corte-v2.pdf", "renders"),
        ("h1", "Forro.pdf", "arq"),  # archived: nobody misses their history
        ("h2", "Forro.pdf", "arq"),
    ):
        d.add_file(item_id, name, folder, b"c", PDF)
    found = await plan_tenant(d, jardim_source())
    settle_names(found)
    place = "Casa Jardim / Estudo preliminar"
    assert sorted(found.clashes) == [
        (place, ["Memorial.pdf", "Memorial.pdf"]),
        (f"{place} / Renders", ["Corte v2.pdf", "Corte.pdf", "corte-v2.pdf"]),
    ]
    for name in ("Corte.pdf", "Corte v2.pdf", "corte-v2.pdf"):  # each a file of its own
        assert [v.number for v in named(found, name).versions] == [1]
    assert f"  {place} / Renders: Corte v2.pdf, Corte.pdf, corte-v2.pdf" in report(found, "alinea")


async def test_a_before_and_after_pair_keeps_its_title_and_labels(plan):
    (pair,) = plan.pairs
    assert (pair.before.shown, pair.after.shown) == (
        "Cozinha (antes).jpg",
        "Cozinha (depois - Obra).jpg",
    )
    assert (pair.title, pair.before_label, pair.after_label) == ("Cozinha", None, "Obra")


async def test_a_sections_files_sit_in_it(plan):
    renders = next(s for s in plan.sections if s.name == "Renders" and not s.hidden)
    assert named(plan, "Sala.jpg").section is renders
    assert renders.position == 1


# -- what the page shows nobody is kept, archived and hidden ---------------------------


async def test_files_hidden_either_way_are_kept_archived_and_hidden(plan):
    for shown in ("Fachada.jpg", "Detalhe.pdf", "Quarto.jpg"):  # "_", stage's and section's
        file = named(plan, shown)
        assert file.archived and file.hidden, shown
    assert named(plan, "Quarto.jpg").section.name == "Renders"


async def test_sections_hidden_either_way_are_kept_hidden_with_their_files(plan):
    hidden = {s.name: s for s in plan.sections if s.hidden}
    assert set(hidden) == {"Renders", "Mobiliário"}  # a hidden section's name is free
    assert named(plan, "Térreo.pdf").section is hidden["Renders"]
    assert named(plan, "Mesa.pdf").section is hidden["Mobiliário"]
    assert [s.position for s in plan.sections] == [1, 2, 3]


# -- what is not copied is said ------------------------------------------------------


async def test_what_cannot_be_copied_is_reported(plan):
    assert skipped(plan, SkipReason.SHORTCUT) == ["Atalho"]
    assert skipped(plan, SkipReason.GOOGLE_FORMAT) == ["Caderno"]
    assert skipped(plan, SkipReason.DEEPER_FOLDER) == ["Antigos"]
    assert skipped(plan, SkipReason.PROJECT_METADATA) == ["_project.json"]
    assert skipped(plan, SkipReason.OUTSIDE_STAGES) == ["Notas.txt"]
    # A stage bound to a folder no longer in the project's (here, deleted).
    assert skipped(plan, SkipReason.OUTSIDE_PROJECT) == ["Anteprojeto"]
    for shown in ("Atalho", "Caderno", "Antigos", "Notas.txt"):
        assert all(f.shown != shown for f in plan.files)


async def test_a_project_folder_drive_wont_list_is_reported_with_its_stages():
    d = drive()
    del d._items["p"]
    planned = await plan_tenant(d, jardim_source())
    unreadable = [(s.where, s.name) for s in planned.skipped if s.reason is SkipReason.UNREADABLE]
    assert ("Casa Jardim", "Estudo preliminar") in unreadable
    assert all(f.stage_id != STUDY for f in planned.files)


class ListsOnce:
    """Drive answering a folder's first listing, then failing (after its own
    retries) the next."""

    def __init__(self, inner: MemoryStorage, folder: str) -> None:
        self._inner, self._folder, self._listed = inner, folder, 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def list_folder(self, folder_id):
        if folder_id == self._folder:
            self._listed += 1
            if self._listed > 1:
                raise StorageError(StorageProblem.UNAVAILABLE, "Drive says no")
        return await self._inner.list_folder(folder_id)


async def test_a_stage_whose_second_listing_fails_is_reported_and_left_alone():
    planned = await plan_tenant(ListsOnce(drive(), "s1"), jardim_source())
    unreadable = [s.where for s in planned.skipped if s.reason is SkipReason.UNREADABLE]
    assert "Casa Jardim / Estudo preliminar" in unreadable
    assert STUDY not in planned.stages  # so nothing in it is hidden or archived


# -- covers, logos and the portfolio --------------------------------------------------


async def test_the_cover_in_use_stays_and_older_ones_are_archived(plan):
    cover, old = named(plan, "capa.jpg"), named(plan, "capa-antiga.jpg")
    assert (cover.purpose, cover.project_id, cover.stage_id) == (FilePurpose.COVER, PROJECT, None)
    assert not cover.archived and old.archived


async def test_logos_and_portfolio_media_belong_to_the_tenant(plan):
    logo, old = named(plan, "logo.svg"), named(plan, "logo-velho.png")
    assert logo.purpose is FilePurpose.LOGO and logo.project_id is None
    assert not logo.archived and old.archived
    assert named(plan, "foto-1.jpg").purpose is FilePurpose.PORTFOLIO


async def test_a_reference_with_no_file_is_reported(plan):
    assert plan.missing == ["Marca: vanished"]


async def test_files_in_use_are_found_without_their_folder_kept():
    """A cover whose `_capa` folder id was never kept, and a logo kept by its id
    alone: the folder is found by name, the logo fetched by its id."""
    d = MemoryStorage()
    d.add_folder("p", "Casa")
    d.add_folder("capa", "_capa", "p")
    d.add_file("cover", "capa.jpg", "capa", b"c", JPEG)
    d.add_folder("marca", "_marca")
    d.add_file("logo", "logo.png", "marca", b"l", "image/png")
    source = TenantSource(
        [ProjectSource(PROJECT, "Casa", "p", None, "cover", [])], logo_ids={"logo"}
    )
    planned = await plan_tenant(d, source)
    assert not named(planned, "capa.jpg").archived
    assert named(planned, "logo.png").purpose is FilePurpose.LOGO
    assert planned.skipped == [] and planned.missing == []


# -- names that don't fit the new rules -----------------------------------------------


def test_a_name_is_split_as_the_page_reads_it():
    split = migrate_storage._split
    assert split("Planta Térreo.PDF") == ("Planta Térreo", "pdf", False)
    assert split("LEIAME") == ("LEIAME", "", False)
    assert split("modelo.skp.bak") == ("modelo.skp", "bak", False)
    assert split("arquivo.ção") == ("arquivo.ção", "", False)  # not the table's rule
    assert split("x" * 300 + ".pdf") == ("x" * 200, "pdf", True)  # cut to fit


async def test_a_name_cut_to_fit_is_reported_as_renamed():
    d = MemoryStorage()
    d.add_folder("p", "Casa")
    d.add_folder("s", "Etapa", "p")
    d.add_file("long", "x" * 300 + ".pdf", "s", b"x", PDF)
    d.add_folder("sec", "S" * 90, "s")
    stage = StageSource(STUDY, "Etapa", "s")
    planned = await plan_tenant(
        d, TenantSource([ProjectSource(PROJECT, "Casa", "p", None, None, [stage])])
    )
    settle_names(planned)
    (file,) = planned.files
    assert (file.name, file.renamed_from) == ("x" * 200, "x" * 300 + ".pdf")
    (section,) = planned.sections
    assert (section.name, section.renamed_from) == ("S" * 80, "S" * 90)
    assert "x" * 300 + ".pdf →" in report(planned, "alinea")


async def test_a_stage_folder_moved_out_of_its_project_is_not_copied():
    """The page doesn't show a stage whose folder was moved elsewhere in Drive."""
    d = drive()
    d.add_folder("elsewhere", "Outro projeto")
    d._parents["s1"] = "elsewhere"
    planned = await plan_tenant(d, jardim_source())
    assert all(f.stage_id != STUDY for f in planned.files)
    assert skipped(planned, SkipReason.OUTSIDE_PROJECT) == ["Anteprojeto", "Estudo preliminar"]


async def test_two_shown_sections_of_one_name_are_told_apart():
    d = MemoryStorage()
    d.add_folder("p", "Casa")
    d.add_folder("s", "Etapa", "p")
    for folder in ("a", "b"):
        d.add_folder(folder, "Plantas", "s")
        d.add_file(f"f{folder}", f"{folder}.pdf", folder, b"x", PDF)
    source = TenantSource(
        [ProjectSource(PROJECT, "Casa", "p", None, None, [StageSource(STUDY, "Etapa", "s")])]
    )
    planned = await plan_tenant(d, source)
    assert sorted(s.name for s in planned.sections) == ["Plantas", "Plantas (2)"]


def test_a_free_name_counts_on_past_the_taken_ones():
    taken = {"Planta", "Planta (2)"}
    assert migrate_storage._free("Planta", taken, 200) == "Planta (3)"
    assert migrate_storage._free("x" * 200, {"x" * 200}, 200) == "x" * 196 + " (2)"


# -- the report and the command ------------------------------------------------------


async def test_the_report_counts_each_project_and_writes_nothing(plan):
    text = report(plan, "alinea")
    assert text.startswith(
        "Escritório alinea: o que a mudança de armazenamento faria (nada foi escrito)."
    )
    assert "Casa Jardim: 14 arquivos (4 arquivados), 16 versões" in text
    assert "3 seções, 1 comparações" in text
    assert "[shortcut] Casa Jardim / Estudo preliminar / Atalho" in text


@pytest.mark.parametrize("flags", [[], ["--dry-run", "--copy"]])
def test_the_command_asks_for_a_dry_run_or_a_copy(capsys, flags):
    with pytest.raises(SystemExit) as stopped:
        migrate_storage.main(["alinea", *flags])
    assert stopped.value.code == 2
    assert "--dry-run" in capsys.readouterr().err


async def test_the_database_says_where_the_tenant_keeps_its_files(db_session):
    alinea = await add_tenant(db_session, "alinea")
    project = await add_project(
        db_session,
        alinea,
        folder_id="p",
        cover_folder_id="capa",
        cover_file_id="cover",
        cover_type=CoverType.JPEG,
    )
    db_session.add(
        ProjectStage(
            tenant_id=alinea.id, project_id=project.id, position=1, title="Estudo", folder_id="s1"
        )
    )
    db_session.add(
        OfficeProfile(
            tenant_id=alinea.id,
            display_name="Alinea",
            logo_file_id="logo",
            logo_type=LogoType.SVG,
            brand_folder_id="marca",
        )
    )
    db_session.add(Portfolio(tenant_id=alinea.id, folder_id="portfolio"))
    work = await a_work(db_session, alinea)
    db_session.add_all([photo(alinea, work, 1, "foto"), video(alinea, work, 1, "filme")])
    await db_session.flush()
    norte = await add_tenant(db_session, "norte", "Norte")  # never read with alinea's
    await add_project(db_session, norte, name="Casa Norte", folder_id="n")
    db_session.add(OfficeProfile(tenant_id=norte.id, display_name="Norte"))
    db_session.add(Portfolio(tenant_id=norte.id, folder_id="norte-portfolio"))
    await db_session.flush()
    loaded = await load_tenant(db_session, alinea.id)  # as the owner: no row security
    (casa,) = loaded.projects
    assert (casa.folder_id, casa.cover_folder_id, casa.cover_file_id) == ("p", "capa", "cover")
    assert [(s.title, s.folder_id) for s in casa.stages] == [("Estudo", "s1")]
    assert (loaded.brand_folder_id, loaded.logo_ids) == ("marca", {"logo"})
    assert loaded.portfolio_folder_id == "portfolio"
    assert loaded.portfolio_ids == {"foto", "filme", "capa-1"}  # the video's poster too


async def test_the_tenant_is_read_alone_as_the_apps_login(app, db_session):
    """Read as the app's login, which row-level security binds: only the tenant
    asked for comes in, never another's (and its own does, which a session
    scoped too late would hide)."""
    for slug in ("alinea", "norte"):
        tenant = await add_tenant(db_session, slug, slug.title())
        await add_project(db_session, tenant, name=f"Casa {slug}")
        db_session.add(
            StorageConnection(tenant_id=tenant.id, kind=StorageKind.FOLDER, root_id=slug)
        )
    await db_session.flush()
    settings = Settings(environment="test")
    _tenant, storage, tenant = await read_tenant(
        app.state.sessionmaker, "alinea", settings, google=None
    )
    assert [p.name for p in tenant.projects] == ["Casa alinea"]
    assert isinstance(storage, FolderStorage)


async def test_an_unknown_tenant_stops_the_command(app):
    with pytest.raises(SystemExit, match="no tenant"):
        await read_tenant(app.state.sessionmaker, "ninguem", Settings(environment="test"), None)
