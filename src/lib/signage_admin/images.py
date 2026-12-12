"""Upload pipeline: detect type by content, bound pixels, apply EXIF rotation, flatten alpha on
black, keep the first frame, downscale (never upscale) to fit 1920x1080, re-encode JPEG q85 with no
metadata, plus a 320x180 thumbnail. One image at a time (a process-wide lock) to bound memory."""
import io
import threading

from PIL import Image, ImageOps

MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000
TARGET = (1920, 1080)
THUMB = (320, 180)
ALLOWED = {"JPEG", "PNG", "WEBP"}

Image.MAX_IMAGE_PIXELS = MAX_PIXELS
_LANCZOS = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
_lock = threading.Lock()


class Rejected(Exception):
    pass


def _encode(im, size, quality):
    im = im.copy()
    im.thumbnail(size, _LANCZOS)  # only ever shrinks
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
    return out.getvalue(), im.size


def ingest(data):
    """Return (jpeg_bytes, thumb_bytes, width, height) or raise Rejected."""
    if len(data) > MAX_BYTES:
        raise Rejected("The file is larger than 20 MB.")
    with _lock:
        try:
            im = Image.open(io.BytesIO(data))
            fmt = im.format
            if fmt not in ALLOWED:
                raise Rejected("Only JPEG, PNG and WebP images are accepted.")
            w, h = im.size
            if w * h > MAX_PIXELS:
                raise Rejected("The image is too large (%d x %d; max 24 megapixels)." % (w, h))
            if fmt == "JPEG":
                im.draft("RGB", (TARGET[0] * 2, TARGET[1] * 2))
            im.seek(0)  # first frame of animated images
            im.load()
            if im.mode in ("1", "P", "PA"):
                im = im.convert("RGBA" if (im.mode == "PA" or "transparency" in im.info) else "RGB")
            # Shrink first (in place, no full-size copy) so peak memory stays near one decoded image.
            # EXIF rotation may swap the axes, so bound by the longer target side in both directions.
            im.thumbnail((TARGET[0], TARGET[0]), _LANCZOS)
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (0, 0, 0))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                im = bg
            else:
                im = im.convert("RGB")
            im.thumbnail(TARGET, _LANCZOS)
            jpeg, (ow, oh) = _encode(im, TARGET, 85)
            thumb, _ = _encode(im, THUMB, 75)
            return jpeg, thumb, ow, oh
        except Rejected:
            raise
        except Image.DecompressionBombError:
            raise Rejected("The image is too large (max 24 megapixels).")
        except Exception:
            raise Rejected("The file could not be read as an image.")
