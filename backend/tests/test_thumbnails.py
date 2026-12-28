"""The small images of an office's files in Unio's bucket (A50)."""

import hashlib
import io
import os
import sys
import uuid

import anyio
import pytest
from fpdf import FPDF
from PIL import Image
from sqlalchemy import update

from backend.commands import make_thumbnails
from backend.files import thumbnails
from backend.files.models import File
from backend.files.thumbnails import Source, Thumbnails
from backend.storage.base import StorageError, StorageProblem
from backend.storage.bucket import files_bucket, local_objects
from backend.storage.objects import THUMBNAIL_SIZES, thumbnail_key
from backend.tests import test_bucket_pages, test_office, test_page_files
from backend.tests.test_bucket_pages import PAGE, groups
from backend.tests.test_office import ALINEA
from backend.web import page_files

owner = test_office.owner  # fixtures
fresh_attempts = test_page_files.fresh_attempts
files = test_page_files.files
office = test_bucket_pages.office

pytestmark = pytest.mark.anyio


def picture(size=(3000, 1500), kind="JPEG", **options) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, kind, **options)
    return out.getvalue()


def sheet() -> bytes:
    pdf = FPDF(orientation="L", format="A3")
    pdf.add_page()
    pdf.rect(20, 20, 200, 100, style="F")
    pdf.add_page()
    return bytes(pdf.output())


async def shown(client, office, data, kind, name="Vista", extension="jpg"):
    """One file on the page, and its thumbnail's address."""
    version = await office.version(await office.file(name, extension), data=data, kind=kind)
    (card,) = (await groups(client))[0]["files"]
    return version, f"{PAGE}/{card['key']}/thumb"


async def seen(client, address) -> Image.Image:
    response = await client.get(address, headers=ALINEA)
    assert response.status_code == 302, response.text
    assert response.headers["cache-control"] == "private, no-store"
    opened = await client.get(response.headers["location"], headers=ALINEA)
    assert opened.headers["content-type"] == "image/webp"
    return Image.open(io.BytesIO(opened.content))


async def test_a_photo_gets_its_small_images_the_first_time_it_is_asked_for(
    app, client, office, db_session
):
    data = picture()
    version, address = await shown(client, office, data, "image/jpeg")
    assert (await seen(client, address)).size == (480, 240)
    bucket = await files_bucket(app)
    for size in THUMBNAIL_SIZES:
        path = bucket.path(thumbnail_key(office.tenant, version.id, size))
        assert Image.open(path).size == (size, size // 2)
    await db_session.refresh(version)
    assert version.sha256 == hashlib.sha256(data).hexdigest()


async def test_it_is_drawn_once(app, client, office, monkeypatch):
    _version, address = await shown(client, office, picture(), "image/jpeg")
    await seen(client, address)

    async def never(*_args):
        raise AssertionError("drawn again")

    monkeypatch.setattr(thumbnails, "_draw", never)
    await seen(client, address)
    app.state.thumbnails = Thumbnails()  # another server
    await seen(client, address)


async def test_a_pdf_shows_its_first_page(client, office):
    _version, address = await shown(client, office, sheet(), "application/pdf", extension="pdf")
    image = await seen(client, address)
    assert image.width == 480 and 330 <= image.height <= 345  # an A3 on its side
    assert image.convert("L").getextrema()[0] < 40  # what is drawn on it is there


async def test_a_photo_is_turned_as_the_camera_was_held(client, office):
    exif = Image.Exif()
    exif[0x0112] = 6  # turned a quarter
    data = picture((1200, 600), exif=exif)
    _version, address = await shown(client, office, data, "image/jpeg")
    assert (await seen(client, address)).size == (240, 480)


async def test_a_small_transparent_image_is_neither_enlarged_nor_filled(client, office):
    out = io.BytesIO()
    Image.new("RGBA", (100, 50), (255, 0, 0, 0)).save(out, "PNG")
    data = out.getvalue()
    _version, address = await shown(client, office, data, "image/png", extension="png")
    image = await seen(client, address)
    assert (image.size, image.convert("RGBA").getpixel((5, 5))[3]) == ((100, 50), 0)


async def test_what_cannot_be_drawn_keeps_its_icon_and_is_not_tried_each_time(
    client, office, monkeypatch, caplog
):
    _version, address = await shown(client, office, b"not an image", "image/jpeg")
    assert (await client.get(address, headers=ALINEA)).status_code == 404
    assert "can't be drawn" in caplog.text

    async def never(*_args):
        raise AssertionError("tried again")

    monkeypatch.setattr(thumbnails, "_make", never)
    assert (await client.get(address, headers=ALINEA)).status_code == 404


@pytest.mark.parametrize(
    ("mode", "size", "drawn"),
    [("L", (6000, 4990), True), ("L", (6000, 5010), False), ("LA", (5000, 3010), False)],
)
async def test_an_image_of_too_many_pixels_is_not_opened(tmp_path, mode, size, drawn):
    """The server has 512 MB; transparency takes twice the memory."""
    source = tmp_path / "image.png"
    Image.new(mode, size).save(source)
    done = await anyio.run_process(
        [sys.executable, "-I", str(thumbnails._RENDER), str(source), str(tmp_path), "480"],
        check=False,
    )
    assert (done.returncode == 0) is drawn
    assert drawn or b"too many pixels" in done.stderr


async def test_other_kinds_and_very_large_files_are_never_read(app, monkeypatch):
    async def never(*_args):
        raise AssertionError("read")

    monkeypatch.setattr(thumbnails, "_make", never)
    bucket = await files_bucket(app)
    for size, kind in ((10, "application/acad"), (thumbnails.MAX_SOURCE + 1, "image/png")):
        source = Source(uuid.uuid4(), uuid.uuid4(), "t/x", size, kind)
        assert await Thumbnails().ensure(bucket, source) == (False, None)


async def test_a_drawing_that_never_ends_is_stopped(app, office, monkeypatch, tmp_path):
    pid = tmp_path / "pid"
    stuck = tmp_path / "stuck.py"
    stuck.write_text(
        f"import os, time\nopen({str(pid)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    )
    monkeypatch.setattr(thumbnails, "_RENDER", stuck)
    monkeypatch.setattr(thumbnails, "DRAW_SECONDS", 2)
    version = await office.version(await office.file(), data=picture(), kind="image/jpeg")
    source = Source(office.tenant, version.id, version.object_key, version.size, "image/jpeg")
    with anyio.fail_after(10):
        assert await Thumbnails().ensure(await files_bucket(app), source) == (False, None)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)


async def test_two_asking_at_once_draw_it_once(app, office, monkeypatch):
    version = await office.version(await office.file(), data=picture(), kind="image/jpeg")
    source = Source(office.tenant, version.id, version.object_key, version.size, "image/jpeg")
    drawn, real = [], thumbnails._make

    async def counted(*args):
        drawn.append(1)
        return await real(*args)

    monkeypatch.setattr(thumbnails, "_make", counted)
    one, bucket, answers = Thumbnails(), await files_bucket(app), []

    async def ask():
        answers.append((await one.ensure(bucket, source))[0])

    async with anyio.create_task_group() as both:
        both.start_soon(ask)
        both.start_soon(ask)
    assert (answers, drawn) == ([True, True], [1])


async def test_a_file_taken_down_shows_no_picture(client, office, db_session):
    _version, address = await shown(client, office, picture(), "image/jpeg")
    await seen(client, address)
    await db_session.execute(update(File).values(hidden_at=File.created_at))
    assert (await client.get(address, headers=ALINEA)).status_code == 404


async def test_the_bucket_failing_is_said_without_its_words(client, office, monkeypatch):
    _version, address = await shown(client, office, picture(), "image/jpeg")

    async def down(_app):
        raise StorageError(StorageProblem.UNAVAILABLE, "Google's own words")

    monkeypatch.setattr(page_files, "files_bucket", down)
    response = await client.get(address, headers=ALINEA)
    assert response.status_code == 503
    assert "Google" not in response.text


async def test_the_command_makes_an_offices_before_its_switch(app, office, capsys):
    photo = await office.version(
        await office.file("Vista", "jpg"), data=picture(), kind="image/jpeg"
    )
    await office.version(await office.file("Ruim", "jpg"), data=b"x", kind="image/jpeg")
    await office.version(await office.file("Planta", "dwg"), data=b"x", kind="application/acad")
    bucket = local_objects(app.state.settings)
    for _twice in range(2):
        assert await make_thumbnails.make(app.state.sessionmaker, bucket, "alinea")
        assert "alinea: 1 with thumbnails, 1 keep the icon, 0 failed" in capsys.readouterr().out
    assert bucket.path(thumbnail_key(office.tenant, photo.id, 480)).is_file()
    assert not await make_thumbnails.make(app.state.sessionmaker, bucket, "nobody")
    await office.db.refresh(photo)
    assert photo.sha256 == hashlib.sha256(picture()).hexdigest()
