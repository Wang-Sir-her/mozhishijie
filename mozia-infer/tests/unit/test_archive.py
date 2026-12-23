import tempfile
import unittest
import zipfile
from pathlib import Path

from mozia_infer.artifacts import archive_results
from mozia_infer.validation import verify_archive


class ArchiveTests(unittest.TestCase):
    def test_archive_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "run"
            source.mkdir()
            (source / "run-summary.json").write_text(
                '{"status":"passed"}', encoding="utf-8"
            )
            archive = archive_results(source)
            valid, errors = verify_archive(archive)
            self.assertTrue(valid, errors)

    def test_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "run"
            source.mkdir()
            (source / "stdout.log").write_text("original", encoding="utf-8")
            archive = archive_results(source)
            tampered = Path(tmp) / "tampered.zip"
            with zipfile.ZipFile(archive) as old, zipfile.ZipFile(tampered, "w") as new:
                for info in old.infolist():
                    new.writestr(
                        info,
                        "changed"
                        if info.filename == "stdout.log"
                        else old.read(info.filename),
                    )
            valid, errors = verify_archive(tampered)
            self.assertFalse(valid)
            self.assertTrue(any("sha256 mismatch" in error for error in errors))

    def test_missing_archive_fails(self):
        valid, errors = verify_archive("missing.zip")
        self.assertFalse(valid)
        self.assertTrue(errors)

    def test_archive_inside_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                archive_results(tmp, Path(tmp) / "run.zip")
            self.assertEqual(list(Path(tmp).iterdir()), [])
