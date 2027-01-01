# Nextcloud Bildarchiv Datum

Werkzeug zur Prüfung und Korrektur von EXIF-Aufnahmedaten in datumsbasierten Nextcloud-Bildarchiven.

## Voraussetzungen

- Python 3.10 oder neuer
- [ExifTool](https://exiftool.org/) als ausführbares Programm `exiftool` im `PATH`

## Sicherheit

Das Skript führt standardmäßig einen Dry-Run aus. Änderungen an Bilddateien erfolgen erst nach ausdrücklicher Freigabe mit `--apply`. Vor dem produktiven Einsatz sollte eine aktuelle Sicherung des Bildarchivs vorhanden sein.
