# Neu installieren und Daten sichern

## Was liegt wo?

| Inhalt | Wiederherstellung |
| --- | --- |
| Brücke, Add-on, Makro, MCP-Server, Tests, Dokumentation und Lizenztexte | Beide Git-Repositories und die passenden Tags |
| Fertige Installationspakete und Prüfsummen | [GitHub-Releases](https://github.com/citavi-mcp/citavi-bridge-mcp/releases) oder eigener Build |
| Citavi, Windows, SDK, Python, Node, uv und Build-Werkzeuge | Separat installieren. Abhängigkeiten stehen in `uv.lock`. |
| Eigene Literatur, Anhänge und Sicherungen | Geschützte Projektsicherung und Citavi. GitHub enthält keine Projektkopie. |
| Private Verbindung und lokale Arbeitsdaten | Eigene verschlüsselte Sicherung. Nie in ein Repository übernehmen. |

**Vor dem Aufräumen** alle offenen Schreibvorgänge klären und die Sitzung beenden. Eine unabhängige Projektsicherung inklusive Anhängen prüfen. Die privaten Verbindungsordner samt `machine.json`, `bridge-data`, `Inputs`, `Sessions`, `Logs`, `Index` und verwendeten Ausgaben sichern, soweit vorhanden. Auch den separaten Sicherheitsordner unter `%LOCALAPPDATA%\CitaviFileBridge`, Journale, Archive, Word-Dokumente und die Clientkonfiguration berücksichtigen. Diese Dateien können vertraulich sein.

Teste die Wiederherstellung in einer getrennten Umgebung. Die bestehende Verbindung kann absolute Pfade zum Quellordner und zu Laufzeiten enthalten. Einen aktiven Installationsordner beibehalten, bis die neue Installation funktioniert. Die Prüfung der Laufzeit auf einem neuen Gerät neu durchführen. Alte Zustände und offene Journale niemals ungeprüft in ein anderes Projekt übernehmen.

## Als Anwender neu starten

1. Auf dem neuen Rechner die [Einrichtung](KI-EINRICHTUNG.md) durchführen. Nur eine Version und einen Startweg verwenden.
2. Projektidentität, Verbindung, Modus und PDF-Sperre prüfen. Bei bestehenden ungeklärten Vorgängen vor dem nächsten Schreiben die ursprünglichen Sicherheitsdateien und Sicherungen prüfen.
3. Bei einer neuen Leseverbindung kann der lokale Suchindex über `sync_index` neu aufgebaut werden.

## Alle fünf Dateien aus Git neu bauen

Verwende für Version 1.1.0 ein leeres Arbeitsverzeichnis unter Windows. Benötigt werden Git, uv, verwaltetes CPython 3.12, Citavi 7.5 mit lokalen SDK-Dateien, Windows PowerShell 5.1 und PowerShell 7 für den Paketbau. Für exakte Binärvergleiche auch die Compiler- und Laufzeitversionen abgleichen. Der Referenzbuild verwendet CPython 3.12.15, PowerShell 7.7.0 und Roslyn 5.9.0.0.

```powershell
git clone --branch bruecke-10.1-v1.1.0 https://github.com/citavi-mcp/citavi-file-bridge.git
git clone --branch v1.1.0 https://github.com/citavi-mcp/citavi-bridge-mcp.git
Set-Location citavi-bridge-mcp
uv sync --locked --python 3.12 --python-preference only-managed
$py = '.\.venv\Scripts\python.exe'
$bundle = '..\citavi-bridge-mcp-1.1.0.mcpb'
$out = '..\Release-v1.1.0'
& $py -B tools/document_tools.py --check
& $py -B tools/build.py --bridge-repo ..\citavi-file-bridge --output $bundle
& $py -B distribution/build_packages.py $bundle $out
& $py -B distribution/verify_packages.py $bundle $out
Get-ChildItem $out -File | Get-FileHash -Algorithm SHA256
git status --short
git -C ..\citavi-file-bridge status --short
```

Bei einem Fehler anhalten. Der gemeinsame [Versionsnachweis](BRIDGE-HERKUNFT.json) bindet den C#-Commit und die Modulprüfsummen. Der Paketbau verlangt den festgelegten MCPB-Hash und einen freien Zielordner. Stimmen Prüfsummen nicht, die Quelle und das Build-System untersuchen. Beim Wiederaufbau keine Pins oder Manifeste anpassen, um Unterschiede zu verdecken.

Erwartet werden das Add-on-ZIP, das Makro-ZIP, das separate MCPB, `KI-EINRICHTUNG.md` und `SHA256SUMS-1.1.0.txt`. Prüfe die vier Einträge und vergleiche die Ergebnisse mit der Release-Quelle. Beide Git-Arbeitsverzeichnisse sollen sauber bleiben. Die Pakete enthalten `LICENSE` und `NOTICE.md` einschliesslich des vollständigen MIT-Hinweises zu ClaudeCitavi von Dennis Hertell.

Weitere Prüfungen stehen im [Paketbau](../distribution/README.md) und im [C#-Repository](https://github.com/citavi-mcp/citavi-file-bridge/tree/bruecke-10.1-v1.1.0).
