import io
import unittest

from PIL import Image

from app.services.image_service import ImageValidationError, preprocess_circuit_image


def _make_png_bytes(width: int = 32, height: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(20, 120, 60)).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif() -> bytes:
    img = Image.new("RGB", (24, 24), color=(100, 100, 100))
    exif = Image.Exif()
    exif[0x010F] = "TestCameraMake"  # Make
    exif[0x0131] = "TestFirmware"    # Software
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


class TestImageService(unittest.TestCase):
    def test_valid_png_preprocessed(self):
        raw = _make_png_bytes(40, 30)
        res = preprocess_circuit_image(raw, max_bytes=1024 * 1024)
        self.assertEqual(res.mime_type, "image/png")
        self.assertEqual(res.width, 40)
        self.assertEqual(res.height, 30)
        self.assertGreater(len(res.data), 0)

    def test_exif_metadata_stripped(self):
        jpeg_with_exif = _make_jpeg_with_exif()
        with Image.open(io.BytesIO(jpeg_with_exif)) as orig:
            self.assertGreater(len(orig.getexif()), 0)

        res = preprocess_circuit_image(jpeg_with_exif)
        self.assertEqual(res.mime_type, "image/png")
        with Image.open(io.BytesIO(res.data)) as clean:
            self.assertEqual(len(clean.getexif()), 0)
            self.assertEqual(clean.info, {})

    def test_oversized_image_rejected(self):
        raw = _make_png_bytes()
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(raw, max_bytes=10)

    def test_empty_and_corrupted_images_rejected(self):
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(b"")
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(b"not-an-image-at-all")

        # Truncated PNG
        raw = _make_png_bytes()
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(raw[: len(raw) // 2])

    def test_unsupported_format_rejected(self):
        buf = io.BytesIO()
        Image.new("RGB", (16, 16), color=(0, 0, 0)).save(buf, format="BMP")
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(buf.getvalue())


if __name__ == "__main__":
    unittest.main()
