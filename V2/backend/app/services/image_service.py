import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_IMAGE_FORMATS: frozenset[str] = frozenset({"PNG", "JPEG", "WEBP"})
DEFAULT_MAX_IMAGE_PIXELS: int = 4_000_000
DEFAULT_MAX_IMAGE_DIMENSION: int = 4096


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails size, format, or integrity checks."""


@dataclass(frozen=True)
class PreprocessedImage:
    """Safe, metadata-stripped image bytes ready for in-memory inference."""

    data: bytes
    mime_type: str
    width: int
    height: int


def preprocess_circuit_image(
    raw_bytes: bytes,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
    max_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION,
) -> PreprocessedImage:
    """Validate image bytes with Pillow, enforce pixel bounds, strip EXIF, and re-encode to PNG.

    Never relies on filename extensions, never writes to disk, and never logs raw bytes.
    """
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) == 0:
        raise ImageValidationError("Uploaded image is empty.")

    if len(raw_bytes) > max_bytes:
        raise ImageValidationError(
            f"Uploaded image exceeds maximum allowed size ({len(raw_bytes)} > {max_bytes} bytes)."
        )

    # First pass: inspect header dimensions & verify structural integrity before full pixel decode
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw_bytes)) as img_check:
                img_format = (img_check.format or "").upper()
                if img_format not in ALLOWED_IMAGE_FORMATS:
                    raise ImageValidationError(
                        f"Unsupported image format '{img_format or 'unknown'}'. "
                        f"Allowed: {sorted(ALLOWED_IMAGE_FORMATS)}."
                    )
                width, height = img_check.size
                if width <= 0 or height <= 0:
                    raise ImageValidationError("Image has invalid zero or negative dimensions.")
                if width > max_dimension or height > max_dimension or (width * height) > max_pixels:
                    raise ImageValidationError(
                        f"Image dimensions ({width}x{height}) exceed maximum allowed limit "
                        f"({max_dimension}px max edge, {max_pixels} total pixels)."
                    )
                img_check.verify()
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "Uploaded image exceeds safe decompression pixel limits."
        ) from exc
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Warning) as exc:
        raise ImageValidationError(f"Corrupted or invalid image file: {exc}") from exc

    # Second pass: decode, apply EXIF orientation if present, and re-encode without metadata
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw_bytes)) as img:
                transposed = ImageOps.exif_transpose(img)
                tw, th = transposed.size
                if tw <= 0 or th <= 0 or tw > max_dimension or th > max_dimension or (tw * th) > max_pixels:
                    raise ImageValidationError(
                        f"Image dimensions ({tw}x{th}) exceed maximum allowed limit "
                        f"({max_dimension}px max edge, {max_pixels} total pixels)."
                    )
                target_mode = "RGBA" if transposed.mode in ("RGBA", "LA") else "RGB"
                converted = transposed.convert(target_mode)

                # Reconstruct from raw pixel bytes so no EXIF/info chunks carry over
                clean = Image.frombytes(target_mode, converted.size, converted.tobytes())

                out_buf = io.BytesIO()
                clean.save(out_buf, format="PNG")
                encoded_bytes = out_buf.getvalue()
                width, height = clean.size
    except ImageValidationError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageValidationError(
            "Uploaded image exceeds safe decompression pixel limits."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError, Warning) as exc:
        raise ImageValidationError(f"Failed to decode or re-encode image: {exc}") from exc

    return PreprocessedImage(
        data=encoded_bytes,
        mime_type="image/png",
        width=width,
        height=height,
    )
