import asyncio
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import archive
import pull


class DeviceFixture:
    def __init__(self, files, interrupted_name=None):
        self.files = files
        self.interrupted_name = interrupted_name
        self.modified = datetime(2025, 11, 5, 12)
        self.downloads = []
        self.stats = []

    async def stat(self, remote):
        self.stats.append(remote)
        return {"st_ifmt": "S_IFREG", "st_size": len(self.files[remote]), "st_mtime": self.modified}

    async def fopen(self, remote):
        self.downloads.append(remote)
        return remote

    async def fread(self, remote, size):
        if remote == self.interrupted_name:
            raise ConnectionResetError(remote)
        return self.files[remote]

    async def fclose(self, handle):
        pass


class USBPullTests(unittest.TestCase):
    def test_retries_keep_completed_files_and_never_publish_partial_file(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder)
            remote = "Documents/导入"
            names = ["a.jpg", "b.jpg"]
            device = DeviceFixture({f"{remote}/a.jpg": b"123", f"{remote}/b.jpg": b"456"}, f"{remote}/b.jpg")
            stats = pull.PullStats()
            with self.assertRaises(ConnectionResetError):
                asyncio.run(pull.pull_tree(device, remote, dest, names, stats))
            self.assertEqual(sorted(p.name for p in dest.iterdir()), ["a.jpg"])
            device.interrupted_name = None
            asyncio.run(pull.pull_tree(device, remote, dest, names, stats))
            self.assertEqual(device.downloads.count(f"{remote}/a.jpg"), 1)
            self.assertEqual(device.stats, [f"{remote}/a.jpg", f"{remote}/b.jpg"] * 2)
            self.assertEqual((dest / "b.jpg").read_bytes(), b"456")
            self.assertEqual(stats.copied, 2)

    def test_sanitized_name_does_not_hide_a_second_original(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder)
            names = ["a:b.jpg", "a_b.jpg"]
            device = DeviceFixture({"root/a:b.jpg": b"one", "root/a_b.jpg": b"two"})
            asyncio.run(pull.pull_tree(device, "root", dest, names, pull.PullStats()))
            self.assertEqual((dest / "a_b.jpg").read_bytes(), b"two")
            self.assertEqual((dest / "a_b (1).jpg").read_bytes(), b"one")

    def test_same_size_with_different_timestamp_preserves_existing_file(self):
        with TemporaryDirectory() as folder:
            dest = Path(folder)
            (dest / "x.jpg").write_bytes(b"old")
            device = DeviceFixture({"root/x.jpg": b"new"})
            asyncio.run(pull.pull_tree(device, "root", dest, ["x.jpg"], pull.PullStats()))
            self.assertEqual((dest / "x.jpg").read_bytes(), b"old")
            self.assertEqual((dest / "x (1).jpg").read_bytes(), b"new")


class ArchiveTests(unittest.TestCase):
    def make_image(self, path, note):
        from PIL import Image, PngImagePlugin
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("label", note)
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (12, 12), (5, 15, 25)).save(path, pnginfo=metadata)

    def test_pixel_dedup_clears_exact_live_pairs_and_preserves_other_videos(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source, dest = root / "batch", root / "archive"
            date = source / "photos" / "2025" / "2025-11-05"
            a, b, c = [date / f"{name}.png" for name in ("a", "b", "c")]
            for path, clip in [(a, b"same"), (b, b"same"), (c, b"different")]:
                self.make_image(path, path.stem)
                path.with_suffix(".mov").write_bytes(clip)
            self.assertNotEqual(a.read_bytes(), b.read_bytes())
            keep, duplicate, incomplete = archive.plan(source)
            self.assertEqual(set(duplicate), {b, b.with_suffix(".mov")})
            self.assertEqual(incomplete, 0)
            with patch("send2trash.send2trash", side_effect=lambda paths: [Path(path).unlink() for path in paths]):
                archive.apply(source, dest, keep, duplicate)
            self.assertEqual(sorted(p.name for p in (dest / "2025.11").iterdir()), ["a.mov", "a.png", "c.mov", "c.png"])
            self.assertEqual(list(archive.source_assets(source)), [])

    def test_heic_live_pairs_move_into_separate_years_and_take_priority_over_still(self):
        from PIL import Image
        from pillow_heif import register_heif_opener
        register_heif_opener()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source, dest = root / "PhotoExport", root / "PhotoArchive"
            for year in ("2025", "2026"):
                day = source / "photos" / year / f"{year}-06-15"
                day.mkdir(parents=True)
                Image.new("RGB", (24, 24), (15, 35, 85)).save(day / "IMG_001.HEIC", format="HEIF")
                (day / "IMG_001.MOV").write_bytes(year.encode())
            extra = source / "still.HEIC"
            extra.write_bytes((day / "IMG_001.HEIC").read_bytes())
            keep, duplicate, incomplete = archive.plan(source)
            self.assertEqual(duplicate, [extra])
            self.assertEqual(incomplete, 0)
            with patch("send2trash.send2trash", side_effect=lambda paths: [Path(p).unlink() for p in paths]):
                archive.apply(source, dest, keep, duplicate)
            self.assertFalse(any(p.is_file() for p in source.rglob("*")))
            for year in ("2025", "2026"):
                month = dest / f"{year}.6"
                self.assertTrue((month / "IMG_001.HEIC").is_file())
                self.assertEqual((month / "IMG_001.MOV").read_bytes(), year.encode())

    def test_standalone_movie_does_not_attach_to_unrelated_photo(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source, dest = root / "batch", root / "archive"
            still = source / "a" / "x.png"
            self.make_image(still, "image")
            movie = source / "x.MOV"
            movie.write_bytes(b"unrelated")
            archive.apply(source, dest, [("2026.6", [still]), ("2026.6", [movie])], [])
            self.assertEqual((dest / "2026.6" / "x (1).MOV").read_bytes(), b"unrelated")

    def test_confirm_cancel_and_apply_with_exif_date(self):
        from PIL import Image
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source, dest = root / "batch", root / "archive"
            source.mkdir()
            still = source / "photo.jpg"
            exif = Image.Exif()
            exif[34665] = {36867: "2025:06:25 12:15:00"}
            Image.new("RGB", (16, 16)).save(still, exif=exif)
            original = still.read_bytes()
            args = ["archive.py", "--source", str(source), "--dest", str(dest), "--confirm"]
            with patch("sys.argv", args), patch("builtins.input", return_value=""):
                self.assertEqual(archive.main(), 0)
            self.assertFalse(dest.exists())
            self.assertTrue(still.exists())
            with patch("sys.argv", args), patch("builtins.input", return_value="y"):
                self.assertEqual(archive.main(), 0)
            self.assertFalse(still.exists())
            self.assertEqual((dest / "2025.6" / "photo.jpg").read_bytes(), original)

    def test_interrupted_pair_can_resume_using_its_previous_archive_name(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source, dest = root / "batch", root / "archive"
            source.mkdir()
            month = dest / "2025.11"
            month.mkdir(parents=True)
            still, movie = source / "x.png", source / "x.mov"
            self.make_image(still, "test")
            movie.write_bytes(b"paired")
            (month / still.name).write_bytes(b"older image with the same name")
            actual = archive.verified_copy

            def interrupted(path, target):
                if path == movie:
                    raise OSError("transfer interrupted")
                return actual(path, target)

            with patch("archive.verified_copy", side_effect=interrupted), self.assertRaises(OSError):
                archive.apply(source, dest, [("2025.11", [still, movie])], [])
            self.assertTrue(still.exists())
            self.assertTrue(movie.exists())
            archive.apply(source, dest, [("2025.11", [still, movie])], [])
            self.assertEqual((month / "x (1).mov").read_bytes(), b"paired")
            self.assertTrue((month / "x (1).png").is_file())
            self.assertFalse(still.exists())
            self.assertFalse(movie.exists())


if __name__ == "__main__":
    unittest.main()
