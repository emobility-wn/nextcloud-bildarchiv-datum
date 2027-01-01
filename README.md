# Nextcloud Bildarchiv Datum

Python-Werkzeug zur Prüfung und Korrektur von EXIF-Aufnahmedaten in datumsbasierten Nextcloud-Bildarchiven. Es arbeitet auf einem lokal eingebundenen Verzeichnis; ein Zugriff über die Nextcloud-Weboberfläche ist nicht erforderlich.

## Voraussetzungen

- Python 3.10 oder neuer
- [ExifTool](https://exiftool.org/) als ausführbares Programm `exiftool` im `PATH`
- Schreibzugriff auf das Bildarchiv

Unter Debian/Ubuntu kann ExifTool beispielsweise mit `sudo apt install libimage-exiftool-perl` installiert werden.

## Arbeitsweise

Ausgehend von jeder Bilddatei sucht das Skript im nächsten Elternordner, dessen Name mit einem Datum beginnt:

```text
Bilder admin/archiv-jpg/
└── 2024/
    ├── 2024-03/                 → 2024-03-01
    ├── 2024-03-15/              → 2024-03-15
    └── 2024-03-20 Sommerurlaub/ → 2024-03-20
```

- Bei `JJJJ-MM` wird automatisch der **01.** als Tag verwendet.
- Der jeweils nächste datierte Elternordner hat Vorrang.
- Geprüft werden `EXIF:DateTimeOriginal`, `EXIF:CreateDate` und `EXIF:ModifyDate`.
- Sind **Jahr und Monat** eines vorhandenen Werts korrekt, bleibt dieser Wert einschließlich Tag und Uhrzeit unverändert.
- Fehlende Werte sowie Werte mit abweichendem Jahr oder Monat werden auf das Ordnerdatum gesetzt. Eine vorhandene gültige Uhrzeit bleibt erhalten; andernfalls wird `00:00:00` verwendet.
- Dateien ohne datierten Ordner und symbolische Links werden übersprungen.

Standardmäßig werden `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.png`, `.webp`, `.heic`, `.heif` und `.dng` verarbeitet. Die Auswahl kann mit `--extensions` geändert werden.

## Verwendung

Zuerst immer einen Dry-Run ausführen:

```bash
python3 nextcloud_bildarchiv_datum.py "/pfad/Bilder admin/archiv-jpg" --verbose
```

Die Ausgabe `DRY-RUN` zeigt jede geplante Änderung. Es werden noch keine Bilddateien verändert. Erst nach Prüfung der Ausgabe folgt die Anwendung:

```bash
python3 nextcloud_bildarchiv_datum.py "/pfad/Bilder admin/archiv-jpg" --apply
```

Nur JPEG-Dateien verarbeiten:

```bash
python3 nextcloud_bildarchiv_datum.py "/pfad/Bilder admin/archiv-jpg" --extensions jpg
```

ExifTool an einem abweichenden Ort:

```bash
python3 nextcloud_bildarchiv_datum.py "/pfad/Bilder admin/archiv-jpg" --exiftool "/opt/bin/exiftool"
```

## Sicherheit und Nextcloud

- Ohne `--apply` findet ausschließlich ein Dry-Run statt.
- Vor `--apply` sollte eine aktuelle Sicherung des gesamten Archivs vorhanden sein.
- ExifTool legt beim Schreiben standardmäßig Sicherungsdateien mit der Endung `_original` neben den Bildern an, beispielsweise `bild.jpg_original`.
- Die Dateisystem-Zeitstempel der Bilder bleiben mit der ExifTool-Option `-P` erhalten.
- Wenn Nextcloud die geänderten Metadaten nicht sofort anzeigt, müssen dessen Datei-Cache und Metadaten für das Archiv neu eingelesen werden.
- Das Skript verändert keine Dateinamen und keine Ordnerstruktur.

Der Exit-Code ist `0`, wenn keine Fehler auftraten, `1` bei Datei- oder ExifTool-Fehlern und `2` bei ungültiger Verwendung oder fehlendem ExifTool.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Die Tests verwenden ein simuliertes ExifTool und verändern keine echten Bilddateien.
