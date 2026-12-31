"""Draws a file's small images: `python -I render.py <source> <folder> <size>...`
writes `<folder>/<size>.webp` for each size, its long side in pixels.

Run as a process of its own by thumbnails.py, never imported by the app: a file
made to break an image or PDF reader can break only this, which holds none of the
app's memory, settings or connections, and is stopped when it takes too long.
Exits with 1 for a file it can't draw.
"""

import sys
from pathlib import Path

FORMATS = ("JPEG", "PNG", "WEBP", "GIF")  # what the page shows as an image
# Pixels an image may have once open: about 200 MB while it is made smaller, which
# takes twice the memory with transparency, so half the pixels. A JPEG opens
# already reduced, so a camera's largest photos still fit.
MAX_PIXELS = 30_000_000
# Of the server's 512 MB, which also holds the app and the original (64 MB at most,
# thumbnails.MAX_SOURCE). Ordinary files at the limits above take 230 MB in all.
# Where the system holds us to it; elsewhere the limits above do.
MAX_MEMORY = 256 * 1024 * 1024


def _limit_memory() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_DATA, (MAX_MEMORY, MAX_MEMORY))
    except (ImportError, OSError, ValueError):
        pass  # not here (a Mac): the size limits still hold


def _pdf(source: Path, longest: int):
    import pypdfium2

    page = pypdfium2.PdfDocument(source)[0]
    width, height = page.get_size()
    return page.render(scale=longest / max(width, height)).to_pil()


def _image(source: Path, longest: int):
    from PIL import Image, ImageOps

    image = Image.open(source, formats=FORMATS)
    image.draft("RGB", (longest, longest))  # a JPEG's own quick reduction; else nothing
    transparent = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    if image.width * image.height > MAX_PIXELS // (2 if transparent else 1):
        raise ValueError("too many pixels")
    ImageOps.exif_transpose(image, in_place=True)  # upright, as the camera was held
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if transparent else "RGB")
    return image


def main(source: Path, folder: Path, sizes: list[int]) -> None:
    _limit_memory()
    longest = max(sizes)
    with source.open("rb") as file:
        is_pdf = file.read(1024).lstrip().startswith(b"%PDF-")
    image = _pdf(source, longest) if is_pdf else _image(source, longest)
    for size in sorted(sizes, reverse=True):
        image.thumbnail((size, size))  # each from the larger one; never enlarged
        image.save(folder / f"{size}.webp", "WEBP", quality=80)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), [int(size) for size in sys.argv[3:]])
    except Exception as error:
        sys.exit(f"{type(error).__name__}: {error}")
