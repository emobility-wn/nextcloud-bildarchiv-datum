#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

EXIF_TAGS = ("DateTimeOriginal", "CreateDate", "ModifyDate")
DEFAULT_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".tif", ".tiff", ".png", ".webp", ".heic", ".heif", ".dng"}
)
FULL_DATE_PREFIX = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})(?!\d)"
)
MONTH_DATE_PREFIX = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})(?!\d)(?!-\d)"
)
YEAR_MONTH_VALUE = re.compile(r"^\s*(?P<year>\d{4})[:-](?P<month>\d{2})")
TIME_VALUE = re.compile(r"[ T](?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})")


class ExifToolError(RuntimeError):
    pass


class ImageTool(Protocol):
    def read(self, paths: Sequence[Path]) -> dict[Path, dict[str, Any]]:
        ...

    def write(self, path: Path, changes: Mapping[str, str]) -> None:
        ...


@dataclass
class Summary:
    found: int = 0
    unchanged: int = 0
    would_update: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0


@dataclass(frozen=True)
class PendingImage:
    path: Path
    folder_date: date


class ExifTool:
    def __init__(
        self,
        executable: str = "exiftool",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self.executable = executable
        self.runner = runner or subprocess.run

    def run(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return self.runner(
            list(arguments),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def read(self, paths: Sequence[Path]) -> dict[Path, dict[str, Any]]:
        if not paths:
            return {}
        command = [
            self.executable,
            "-json",
            "-G1",
            *(f"-{tag}" for tag in EXIF_TAGS),
            *(str(path.resolve()) for path in paths),
        ]
        completed = self.run(command)
        output = completed.stdout.strip()
        if not output:
            message = completed.stderr.strip() or "ExifTool lieferte keine Metadaten."
            raise ExifToolError(message)
        try:
            raw_entries = json.loads(output)
        except json.JSONDecodeError as error:
            raise ExifToolError(f"Ungültige ExifTool-JSON-Ausgabe: {error}") from error
        if not isinstance(raw_entries, list):
            raise ExifToolError("ExifTool-JSON-Ausgabe ist keine Liste.")

        entries_by_path: dict[Path, dict[str, Any]] = {}
        for entry in raw_entries:
            if isinstance(entry, dict) and entry.get("SourceFile"):
                entries_by_path[Path(entry["SourceFile"]).resolve()] = entry

        result: dict[Path, dict[str, Any]] = {}
        general_error = completed.stderr.strip() or "ExifTool konnte die Datei nicht lesen."
        for path in paths:
            resolved = path.resolve()
            result[resolved] = entries_by_path.get(
                resolved,
                {"SourceFile": str(resolved), "Error": general_error},
            )
        return result

    def write(self, path: Path, changes: Mapping[str, str]) -> None:
        command = [self.executable, "-P"]
        for tag in EXIF_TAGS:
            if tag in changes:
                command.append(f"-EXIF:{tag}={changes[tag]}")
        command.append(str(path.resolve()))
        completed = self.run(command)
        message = "\n".join(
            part for part in (completed.stdout.strip(), completed.stderr.strip()) if part
        )
        if completed.returncode != 0 or "1 image files updated" not in message:
            raise ExifToolError(message or "ExifTool hat die Datei nicht aktualisiert.")


def parse_folder_date(folder_name: str) -> date | None:
    match = FULL_DATE_PREFIX.match(folder_name)
    day = int(match.group("day")) if match else 1
    if match is None:
        match = MONTH_DATE_PREFIX.match(folder_name)
    if match is None:
        return None
    try:
        return date(int(match.group("year")), int(match.group("month")), day)
    except ValueError as error:
        raise ValueError(f"Ungültiges Datum im Ordnernamen '{folder_name}': {error}") from error


def find_folder_date(image_path: Path, archive_root: Path) -> date | None:
    root = archive_root.resolve()
    current = image_path.resolve().parent
    while True:
        folder_date = parse_folder_date(current.name)
        if folder_date is not None:
            return folder_date
        if current == root or current.parent == current:
            return None
        current = current.parent


def metadata_value(metadata: Mapping[str, Any], tag: str) -> Any:
    value = metadata.get(f"EXIF:{tag}")
    return metadata.get(tag) if value is None else value


def value_year_month(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = YEAR_MONTH_VALUE.match(value)
    if match is None:
        return None
    year = int(match.group("year"))
    month = int(match.group("month"))
    try:
        date(year, month, 1)
    except ValueError:
        return None
    return year, month


def value_time(value: Any) -> str:
    if isinstance(value, str):
        match = TIME_VALUE.search(value)
        if match is not None:
            hour = int(match.group("hour"))
            minute = int(match.group("minute"))
            second = int(match.group("second"))
            try:
                time(hour, minute, second)
            except ValueError:
                pass
            else:
                return f"{hour:02d}:{minute:02d}:{second:02d}"
    return "00:00:00"


def plan_changes(metadata: Mapping[str, Any], folder_date: date) -> dict[str, str]:
    changes: dict[str, str] = {}
    expected_year_month = (folder_date.year, folder_date.month)
    for tag in EXIF_TAGS:
        value = metadata_value(metadata, tag)
        if value_year_month(value) == expected_year_month:
            continue
        changes[tag] = (
            f"{folder_date.year:04d}:{folder_date.month:02d}:{folder_date.day:02d} "
            f"{value_time(value)}"
        )
    return changes


def iter_image_files(archive_root: Path, extensions: frozenset[str]) -> list[Path]:
    return sorted(
        path
        for path in archive_root.rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.lower() in extensions
    )


def batches(items: Sequence[PendingImage], size: int) -> list[Sequence[PendingImage]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def format_changes(changes: Mapping[str, str]) -> str:
    return ", ".join(f"{tag}={value}" for tag, value in changes.items())


def process_archive(
    archive_root: Path,
    tool: ImageTool,
    extensions: frozenset[str] = DEFAULT_EXTENSIONS,
    apply: bool = False,
    batch_size: int = 100,
    verbose: bool = False,
    output: Callable[[str], None] = print,
) -> Summary:
    root = archive_root.resolve()
    summary = Summary()
    pending: list[PendingImage] = []

    for path in iter_image_files(root, extensions):
        summary.found += 1
        try:
            folder_date = find_folder_date(path, root)
        except ValueError as error:
            summary.errors += 1
            output(f"FEHLER {path}: {error}")
            continue
        if folder_date is None:
            summary.skipped += 1
            if verbose:
                output(f"ÜBERSPRUNGEN {path}: kein Datumsordner gefunden")
            continue
        pending.append(PendingImage(path=path, folder_date=folder_date))

    for batch in batches(pending, batch_size):
        paths = [item.path for item in batch]
        try:
            metadata_by_path = tool.read(paths)
        except ExifToolError as error:
            summary.errors += len(batch)
            for path in paths:
                output(f"FEHLER {path}: {error}")
            continue

        for item in batch:
            path = item.path
            metadata = metadata_by_path.get(path.resolve())
            if metadata is None:
                summary.errors += 1
                output(f"FEHLER {path}: keine Metadaten zurückgegeben")
                continue
            if metadata.get("Error"):
                summary.errors += 1
                output(f"FEHLER {path}: {metadata['Error']}")
                continue

            changes = plan_changes(metadata, item.folder_date)
            if not changes:
                summary.unchanged += 1
                if verbose:
                    output(f"UNVERÄNDERT {path}: Jahr und Monat passen bereits")
                continue

            detail = f"{item.folder_date.isoformat()} | {format_changes(changes)}"
            if not apply:
                summary.would_update += 1
                output(f"DRY-RUN {path}: {detail}")
                continue
            try:
                tool.write(path, changes)
            except ExifToolError as error:
                summary.errors += 1
                output(f"FEHLER {path}: {error}")
            else:
                summary.updated += 1
                output(f"AKTUALISIERT {path}: {detail}")

    return summary


def parse_extensions(value: str) -> frozenset[str]:
    extensions = frozenset(
        part.strip().lower() if part.strip().startswith(".") else f".{part.strip().lower()}"
        for part in value.split(",")
        if part.strip()
    )
    if not extensions:
        raise argparse.ArgumentTypeError("Mindestens eine Dateiendung angeben.")
    return extensions


def positive_integer(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("Der Wert muss größer als 0 sein.")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Gleicht EXIF-DateTimeOriginal, CreateDate und ModifyDate mit dem nächsten "
            "datierten Elternordner ab. Standardmäßig wird nichts verändert."
        )
    )
    parser.add_argument("archive_root", type=Path, help="Wurzelverzeichnis des Bildarchivs")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Änderungen schreiben; ohne diese Option läuft nur ein Dry-Run",
    )
    parser.add_argument(
        "--extensions",
        type=parse_extensions,
        default=DEFAULT_EXTENSIONS,
        help=(
            "Kommagetrennte Dateiendungen (Standard: .jpg, .jpeg, .tif, .tiff, "
            ".png, .webp, .heic, .heif, .dng)"
        ),
    )
    parser.add_argument(
        "--exiftool",
        default="exiftool",
        help="Pfad zum ExifTool-Programm (Standard: %(default)s)",
    )
    parser.add_argument(
        "--batch-size",
        type=positive_integer,
        default=100,
        help="Dateien pro ExifTool-Lesezugriff (Standard: %(default)s)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Auch unveränderte und übersprungene Dateien ausgeben",
    )
    return parser


def format_summary(summary: Summary) -> str:
    return (
        f"Gefunden: {summary.found} | Unverändert: {summary.unchanged} | "
        f"Zu ändern: {summary.would_update} | Aktualisiert: {summary.updated} | "
        f"Übersprungen: {summary.skipped} | Fehler: {summary.errors}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = args.archive_root.expanduser()
    if not root.is_dir():
        parser.error(f"Archivverzeichnis nicht gefunden: {root}")
    executable = shutil.which(args.exiftool)
    if executable is None:
        print(
            f"FEHLER: ExifTool wurde nicht gefunden: {args.exiftool}. "
            "Bitte installieren oder mit --exiftool den Pfad angeben.",
            file=sys.stderr,
        )
        return 2

    summary = process_archive(
        archive_root=root,
        tool=ExifTool(executable),
        extensions=args.extensions,
        apply=args.apply,
        batch_size=args.batch_size,
        verbose=args.verbose,
    )
    print(format_summary(summary))
    if not args.apply:
        print("Dry-Run: Es wurden keine Dateien verändert.")
    return 1 if summary.errors else 0


if __name__ == "__main__":
    sys.exit(main())
