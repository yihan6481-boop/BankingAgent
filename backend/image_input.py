"""Bounded image decoding shared by uploads and payments."""

import hashlib
import io
import warnings

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000


class VisionError(Exception):
    def __init__(self, code, message, status=422):
        self.code, self.message, self.status = code, message, status
        super().__init__(code)


def decode_image(data):
    if not data or len(data) > MAX_BYTES:
        raise VisionError("image_size_unsupported", "图片须在10MiB以内", 413)
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError:
        raise VisionError("image_decoder_unavailable", "图片解码组件暂不可用", 503) from None

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in {"JPEG", "PNG"}:
                    raise VisionError("image_format_unsupported", "仅支持JPEG/PNG实际图片", 415)
                mime = "image/png" if im.format == "PNG" else "image/jpeg"
                width, height = im.size
                if width * height > MAX_PIXELS or getattr(im, "n_frames", 1) != 1:
                    raise VisionError(
                        "image_pixels_unsupported", "仅支持单张、2000万像素以内图片", 413
                    )
                im.verify()
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                clean = ImageOps.exif_transpose(im).convert("RGB")
                output = io.BytesIO()
                clean.save(output, format="JPEG", quality=92)
        return dict(
            mime=mime,
            width=width,
            height=height,
            sha256=hashlib.sha256(data).hexdigest(),
            provider_bytes=output.getvalue(),
        )
    except VisionError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise VisionError("image_invalid", "图片损坏、伪装或无法安全解码", 415) from None
