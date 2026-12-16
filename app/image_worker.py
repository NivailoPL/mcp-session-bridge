from __future__ import annotations

import json
import sys
import warnings
from io import BytesIO

from app.image_files import MAX_IMAGE_BYTES, MAX_IMAGE_PIXELS
from app.pdf_worker import _apply_resource_limits


_MIME_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def inspect_image(raw: bytes, formats: tuple[str, ...] = ("JPEG", "PNG")) -> str:
    from PIL import Image, UnidentifiedImageError

    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("Image must not be empty and must be at most 10 MB")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw), formats=list(formats)) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError("Image must be at most 40 megapixels")
                if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Animated images are not supported")
                mime_type = _MIME_TYPES[image.format]
                image.verify()
            # verify checks the container; load also checks the compressed pixels.
            with Image.open(BytesIO(raw), formats=list(formats)) as image:
                image.load()
            return mime_type
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError("Invalid image or image exceeds safety limits") from exc


def make_thumbnail(raw: bytes, max_side: int) -> bytes:
    from PIL import Image, ImageOps

    inspect_image(raw)
    with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as image:
        image = ImageOps.exif_transpose(image)
        image.thumbnail((max_side, max_side))
        if image.mode not in ("RGB", "L"):
            background = Image.new("RGB", image.size, (16, 19, 26))
            rgba = image.convert("RGBA")
            background.paste(rgba, mask=rgba.getchannel("A"))
            image = background
        output = BytesIO()
        image.save(output, format="JPEG", quality=78, optimize=True)
    return output.getvalue()


ICON_FORMATS = ("JPEG", "PNG", "WEBP")


def make_icon(raw: bytes, side: int) -> bytes:
    """A square PNG for a model family icon: centre-cropped, transparency kept."""
    from PIL import Image, ImageOps

    inspect_image(raw, ICON_FORMATS)
    with Image.open(BytesIO(raw), formats=list(ICON_FORMATS)) as image:
        image = ImageOps.exif_transpose(image).convert("RGBA")
        image = ImageOps.fit(image, (side, side), method=Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def main() -> int:
    _apply_resource_limits()
    if len(sys.argv) == 3 and sys.argv[1] == "--icon":
        try:
            side = max(32, min(512, int(sys.argv[2])))
            data = make_icon(sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1), side)
        except (ValueError, MemoryError, OSError):
            return 2
        sys.stdout.buffer.write(data)
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--thumbnail":
        try:
            max_side = max(32, min(1024, int(sys.argv[2])))
            data = make_thumbnail(sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1), max_side)
        except (ValueError, MemoryError, OSError):
            return 2
        sys.stdout.buffer.write(data)
        return 0
    try:
        mime_type = inspect_image(sys.stdin.buffer.read(MAX_IMAGE_BYTES + 1))
    except (ValueError, MemoryError) as exc:
        sys.stdout.write(json.dumps({"error": str(exc) or "Image exceeded memory limit"}))
        return 2
    sys.stdout.write(json.dumps({"mime_type": mime_type}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
