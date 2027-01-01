from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

from nextcloud_bildarchiv_datum import (
    ExifTool,
    ExifToolError,
    find_folder_date,
    parse_extensions,
    parse_folder_date,
    plan_changes,
    process_archive,
)


class FakeTool:
    def __init__(self, metadata=None, read_error: Exception | None = None) -> None:
        self.metadata = metadata or {}
        self.read_error = read_error
        self.read_batches = []
        self.writes = []

    def read(self, paths):
        self.read_batches.append(list(paths))
        if self.read_error is not None:
            raise self.read_error
        return {
            path.resolve(): self.metadata.get(path.resolve(), {})
            for path in paths
        }

    def write(self, path, changes) -> None:
        self.writes.append((path, dict(changes)))


def make_image(root: Path, relative_path: str) -> Path:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test")
    return path


def correct_metadata(year: int = 2024, month: int = 3) -> dict[str, str]:
    value = f"{year:04d}:{month:02d}:20 10:11:12"
    return {f"EXIF:{tag}": value for tag in ("DateTimeOriginal", "CreateDate", "ModifyDate")}


class FolderDateTests(unittest.TestCase):
    def test_full_date_prefix_with_suffix(self) -> None:
        self.assertEqual(parse_folder_date("2024-03-15 Urlaub"), date(2024, 3, 15))

    def test_month_prefix_defaults_to_first_day(self) -> None:
        self.assertEqual(parse_folder_date("2024-03"), date(2024, 3, 1))
        self.assertEqual(parse_folder_date("2024-03_Urlaub"), date(2024, 3, 1))

    def test_invalid_date_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_folder_date("2024-02-30")
        with self.assertRaises(ValueError):
            parse_folder_date("2024-13")

    def test_non_date_folder_returns_none(self) -> None:
        self.assertIsNone(parse_folder_date("Urlaub"))
        self.assertIsNone(parse_folder_date("2024-03-153"))

    def test_nearest_dated_parent_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = make_image(root, "2024/2024-03/2024-03-15/bild.jpg")
            self.assertEqual(find_folder_date(image, root), date(2024, 3, 15))

    def test_month_parent_is_used(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = make_image(root, "2024/2024-03/bild.jpg")
            self.assertEqual(find_folder_date(image, root), date(2024, 3, 1))


class PlanChangesTests(unittest.TestCase):
    def test_matching_year_and_month_preserve_existing_day_and_time(self) -> None:
        metadata = correct_metadata()
        self.assertEqual(plan_changes(metadata, date(2024, 3, 1)), {})

    def test_only_year_and_month_are_compared(self) -> None:
        metadata = correct_metadata()
        metadata["EXIF:DateTimeOriginal"] = "2024:03:99 10:11:12"
        self.assertEqual(plan_changes(metadata, date(2024, 3, 1)), {})

    def test_wrong_and_missing_values_are_replaced(self) -> None:
        metadata = {
            "EXIF:DateTimeOriginal": "2025:01:02 03:04:05",
            "EXIF:CreateDate": "2024:02:02 06:07:08",
        }
        self.assertEqual(
            plan_changes(metadata, date(2024, 3, 1)),
            {
                "DateTimeOriginal": "2024:03:01 03:04:05",
                "CreateDate": "2024:03:01 06:07:08",
                "ModifyDate": "2024:03:01 00:00:00",
            },
        )

    def test_invalid_existing_time_is_replaced_with_midnight(self) -> None:
        metadata = {"EXIF:DateTimeOriginal": "2025:01:02 25:61:61"}
        changes = plan_changes(metadata, date(2024, 3, 1))
        self.assertEqual(changes["DateTimeOriginal"], "2024:03:01 00:00:00")


class ProcessArchiveTests(unittest.TestCase):
    def test_dry_run_reports_changes_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = make_image(root, "2024/2024-03/bild.jpg")
            tool = FakeTool()
            messages = []
            summary = process_archive(root, tool, output=messages.append)
            self.assertEqual(summary.found, 1)
            self.assertEqual(summary.would_update, 1)
            self.assertEqual(summary.updated, 0)
            self.assertEqual(tool.writes, [])
            self.assertIn("DRY-RUN", messages[0])
            self.assertTrue(any(str(image) in message for message in messages))

    def test_apply_writes_only_incorrect_tags(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = make_image(root, "2024/2024-03-15/bild.jpg")
            metadata = correct_metadata()
            metadata["EXIF:CreateDate"] = "2025:01:01 00:00:00"
            del metadata["EXIF:ModifyDate"]
            tool = FakeTool({image.resolve(): metadata})
            summary = process_archive(root, tool, apply=True, output=lambda message: None)
            self.assertEqual(summary.updated, 1)
            self.assertEqual(summary.errors, 0)
            self.assertEqual(len(tool.writes), 1)
            written_path, changes = tool.writes[0]
            self.assertEqual(written_path, image)
            self.assertNotIn("DateTimeOriginal", changes)
            self.assertEqual(changes["CreateDate"], "2024:03:15 00:00:00")
            self.assertEqual(changes["ModifyDate"], "2024:03:15 00:00:00")

    def test_unchanged_file_is_not_written(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = make_image(root, "2024/2024-03/bild.jpg")
            tool = FakeTool({image.resolve(): correct_metadata()})
            summary = process_archive(root, tool, apply=True, output=lambda message: None)
            self.assertEqual(summary.unchanged, 1)
            self.assertEqual(tool.writes, [])

    def test_file_without_dated_folder_is_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_image(root, "2024/Urlaub/bild.jpg")
            tool = FakeTool()
            summary = process_archive(root, tool, output=lambda message: None)
            self.assertEqual(summary.skipped, 1)
            self.assertEqual(tool.read_batches, [])

    def test_invalid_folder_date_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_image(root, "2024/2024-02-30/bild.jpg")
            tool = FakeTool()
            summary = process_archive(root, tool, output=lambda message: None)
            self.assertEqual(summary.errors, 1)
            self.assertEqual(tool.read_batches, [])

    def test_read_error_is_reported_per_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            make_image(root, "2024/2024-03/bild.jpg")
            tool = FakeTool(read_error=ExifToolError("Kaputte Datei"))
            summary = process_archive(root, tool, output=lambda message: None)
            self.assertEqual(summary.errors, 1)

    def test_batch_size_limits_read_operations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(3):
                make_image(root, f"2024/2024-03/bild-{index}.jpg")
            tool = FakeTool()
            process_archive(root, tool, batch_size=2, output=lambda message: None)
            self.assertEqual([len(batch) for batch in tool.read_batches], [2, 1])


class ExifToolTests(unittest.TestCase):
    def test_read_builds_grouped_json_command(self) -> None:
        path = Path("/archive/2024-03/bild.jpg")
        commands = []

        def runner(command, **kwargs):
            commands.append(command)
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=json.dumps(
                    [{"SourceFile": str(path), "EXIF:DateTimeOriginal": "2024:03:01 00:00:00"}]
                ),
                stderr="",
            )

        result = ExifTool(runner=runner).read([path])
        self.assertIn("-json", commands[0])
        self.assertIn("-G1", commands[0])
        self.assertEqual(
            result[path.resolve()]["EXIF:DateTimeOriginal"], "2024:03:01 00:00:00"
        )

    def test_read_without_output_raises(self) -> None:
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="Lesen fehlgeschlagen")

        with self.assertRaisesRegex(ExifToolError, "Lesen fehlgeschlagen"):
            ExifTool(runner=runner).read([Path("/archive/bild.jpg")])

    def test_write_preserves_file_time_and_keeps_exiftool_backup(self) -> None:
        path = Path("/archive/2024-03/bild.jpg")
        commands = []

        def runner(command, **kwargs):
            commands.append(command)
            return subprocess.CompletedProcess(command, 0, stdout="1 image files updated\n", stderr="")

        ExifTool(runner=runner).write(path, {"DateTimeOriginal": "2024:03:01 00:00:00"})
        self.assertIn("-P", commands[0])
        self.assertIn("-EXIF:DateTimeOriginal=2024:03:01 00:00:00", commands[0])
        self.assertNotIn("-overwrite_original", commands[0])

    def test_write_failure_raises(self) -> None:
        def runner(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="Schreiben fehlgeschlagen")

        with self.assertRaisesRegex(ExifToolError, "Schreiben fehlgeschlagen"):
            ExifTool(runner=runner).write(Path("/archive/bild.jpg"), {"CreateDate": "2024:03:01 00:00:00"})


class ArgumentTests(unittest.TestCase):
    def test_extensions_accept_values_with_or_without_dot(self) -> None:
        self.assertEqual(parse_extensions("jpg,.PNG"), frozenset({".jpg", ".png"}))


if __name__ == "__main__":
    unittest.main()
