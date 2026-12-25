# Citavi Bridge 1.3.1 – Startpakete für Citavi 7.5

> **Inoffizielle Erweiterung** · Citavi Bridge ist ein unabhängiges Projekt ohne Partnerschaft, offizielle Unterstützung oder Empfehlung durch Lumivero, den Hersteller von Citavi.

Das [Add-on](AddOn.md) und das [Makro](Makro.md) enthalten dasselbe [Desktop-Kit v1.3.1](https://github.com/citavi-mcp/citavi-bridge-mcp/releases/tag/v1.3.1). Der Tag `v1.3.1` enthält die Quellen für alle drei Pakete. Der Offline-Index nutzt [Schema 5](../src/citavi_bridge_mcp/index.py).

Bei einem Update zuerst die laufende Brückensitzung schliessen und die neue MCPB-Erweiterung installieren. Mit `setup_status` prüfen, ob `setup_update` erforderlich ist. Dann die passende neue DLL oder Makrodatei verwenden. Jede Sitzung prüft einen eigenen Statusauftrag. Erst nach einer gültigen Antwort zeigt das Fenster **Verbunden** und die Titelleiste **Verbunden**.

| Variante | Datei pro Modus | Start |
|---|---|---|
| Add-on | `CitaviBridge.dll` | Einmalig installieren, dann **Extras → Citavi Bridge verbinden…** |
| Makro | `CitaviBridge-Makro.cs` | Pro Sitzung mit **Alt+F11** laden und mit **F5** starten |

## Passenden Ordner wählen

Prüfe mit `setup_status` den konfigurierten Wert `write_mode`. Öffne im ZIP ausschließlich den gleichnamigen Ordner. Die bestehende Verbindung kann unverändert weiterverwendet werden.

| Ordner | Modus |
|---|---|
| `LocalReadOnly` | Lokale Datei nur lesen |
| `LocalWrites` | Änderungen an der eingerichteten lokalen Datei. **Experimentell**, nur mit einer Kopie |
| `readonly` | Nur lesen |
| `CloudTestWrites` | Schreiben im Testmodus |
| `CloudOriginalWrites` | Schreiben im Originalmodus |

Die Schreibrechte sind in der Startdatei festgelegt. Die Verbindung muss denselben Modus angeben. Für Schreibwerkzeuge muss zusätzlich das Toolset `write` aktiv sein. Die manuelle Freigabe in Citavi bleibt erhalten. Bei einem Moduswechsel Citavi schließen und die passende Startdatei wählen.

## Was sich geändert hat

- Citavi verarbeitet den Menüeintrag über `OnBeforePerformingCommand`. Andere Befehle bleiben unberührt. Pro Hauptfenster wird das Menü einmal registriert.
- Name und beide Cloud-IDs werden vor der ersten Bindung und nach der Bestätigung mit dem aktiven Fenster abgeglichen. Die bisherige Prüfung im Kern bleibt bestehen. Ein abgewiesener Start bindet das falsche Projekt nicht.
- Für jeden Modus erzeugt der Paketbau eigene feste Schreibschalter. Eine geänderte `machine.json` kann eine lesende Startdatei nicht zum Schreiben befähigen.
- Der erste bestätigte Start speichert einen Prüfwert außerhalb des Verbindungsordners. Er umfasst den Launcher, `pyvenv.cfg`, den Basisinterpreter und `python312.dll`. Vor dem Python-Start werden dieser Wert und alle Kit-Dateien geprüft. Python-Pakete im lokalen Umfeld und der erste Start setzen weiterhin eine vertrauenswürdige Installation voraus. Die DLL ist unsigniert.

Bei falscher Projektwahl kannst du die Verbindung erneut auswählen. Nach einer erfolgreichen Bindung ist für einen Verbindungswechsel ein Neustart von Citavi nötig.

Bei der ersten Bestätigung wird ein SHA-256-Prüfwert für die lokale Python-Umgebung unter `%LOCALAPPDATA%\CitaviBridge\RuntimeTrust` abgelegt. Ändert sich die Umgebung, nennt der Dialog die Änderung, die Angaben der neuen Umgebung und beide Prüfwerte. Er ersetzt den Prüfwert erst nach **Neue Umgebung bestätigen** und nur, wenn in der Datei noch der angezeigte Wert steht. Vorausgewählt ist **Abbrechen**. Eine beschädigte Prüfdatei wird nie ersetzt. Sie muss von Hand gelöscht werden. Neben dem Prüfwert liegen die vier Einzelwerte (`.parts`). Sie dienen nur der Anzeige und zählen nur, wenn sie zusammen den Prüfwert ergeben. Der Prüfwert schützt vor späteren Änderungen. Vertraue beim ersten Start nur deiner eigenen Einrichtung.

## Bauen und prüfen

Windows, Citavi 7.5, Windows PowerShell 5.1, PowerShell 7.2+ mit Roslyn und Python 3.12 mit den Kit-Abhängigkeiten werden für den vollständigen Build benötigt. Für den bytegleichen Abgleich dieselben Compiler und SDK-Referenzen verwenden. Getestet mit Citavi 7.5.0.3, PowerShell 7.7.0 und Roslyn 5.9.0.0.

```powershell
$bundle = 'D:\Release\citavi-bridge-mcp-1.3.1.mcpb'
$out = 'D:\Release\Pakete-1.3.1'
python -B distribution/build_packages.py $bundle $out
python -B distribution/verify_packages.py $bundle $out
python -B tools/pruefe_privatdaten.py --root distribution
```

Beide Python-Skripte unterstützen `--pwsh <Pfad zu pwsh.exe>` und `--citavi-bin <Pfad zum bin-Ordner>`. Fehlt PowerShell im Suchpfad, wird die Standardinstallation unter `Program Files\PowerShell\7` geprüft. Das Zielverzeichnis darf keine gleichnamigen Ausgabedateien enthalten. `verify_packages.py` prüft die fünf Modi gleichzeitig, mit `--mode readonly` nur einen.

Die Prüfsummendatei umfasst beide ZIPs, das separate MCPB und die KI-Anleitung. Die Tests vergleichen alle fünf Modi mit dem Originalgenerator, bauen die DLLs erneut, laden sie mit Citavis AddOnLoader und kompilieren die Makros mit Windows PowerShell 5.1. Sie prüfen auch Moduswechsel, fremde Befehle, Projektidentität und geänderte Laufzeitdateien. Der Dateidialog, die Bestätigung und die Fehleranzeige sind beim Add-on dem auslösenden Citavi-Fenster zugeordnet.

Die Negativtests prüfen leere, verkürzte, überlange und inhaltlich fehlerhafte Prüfdateien vor und nach Bestätigung. Sie prüfen auch, dass nur der angezeigte Prüfwert ersetzt wird und unbelegte Einzelwerte nicht erscheinen. Die Tests verwenden echte Windows-Verzeichnisverknüpfungen im temporären Testverzeichnis. Ein vorhandener uv-Standardalias für CPython 3.12 wird zusätzlich lesend geprüft. Bei fehlendem Alias wird nur diese Zusatzprüfung übersprungen.

## Release nach dem Taggen kontrollieren

Im sauberen MCP-Checkout mit dem passenden C#-Checkout und den fünf Downloads ausführen.

```powershell
python -B distribution/verify_release.py ..\citavi-file-bridge ..\Release-v1.3.1
```

Die Prüfung bindet beide Tags an die lokalen Commits und kontrolliert acht Modul-Hashes, den eingebetteten C#-Code, alle Kit- und Provider-Dateien, die Lizenzen, ZIP-Pfade, CRC und Download-Prüfsummen. Sie ergänzt den SDK-Test der Startpakete.

## Agenteninstallation prüfen

Im MCP-Quellordner mit Python 3.12, den Abhängigkeiten aus `uv.lock` und `uv.exe` im Suchpfad ausführen. `CITAVI_TEST_UV_CACHE` muss auf eine vertrauenswürdige, vollständige Offline-Kopie des uv-Caches für das Projekt verweisen. Ein kurzer lokaler temporärer Pfad ist empfehlenswert.

```powershell
.\.venv\Scripts\python.exe -B tools/test_agent_install.py
```

Der Test prüft die Leseverbindung, den Schutz vor doppelter Einrichtung, eine separate Desktop-Testkonfiguration mit Sicherung, das Update, den tatsächlichen stdio-Start und eine manipulierte Lizenzdatei. Alle Verbindungsdaten sind synthetisch.

## Oberflächentest

Menü und Makro-Editor in einem laufenden Citavi-Fenster sind noch manuell zu prüfen. Bei zwei geöffneten Fenstern den Befehl im aktiven Fenster auswählen. Dateiauswahl und Rückfrage müssen dort erscheinen. Abbrechen und erneut starten. Nach einer falschen Projektwahl muss die Fehlermeldung zum auslösenden Fenster gehören und eine erneute Auswahl möglich bleiben. Das Makro separat mit Alt+F11 und F5 prüfen.
