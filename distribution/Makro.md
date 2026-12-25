# Citavi Bridge 1.3.1 als Makro

> **Inoffizielle Erweiterung** · Citavi Bridge wird unabhängig von Lumivero entwickelt. Es besteht keine Partnerschaft mit dem Hersteller von Citavi. Eine offizielle Unterstützung oder Empfehlung durch Lumivero liegt nicht vor.

Für den Start pro Sitzung ohne Installation einer DLL im Citavi-Programmordner. Du brauchst keine Administratorrechte.

## Einmalig verbinden

Prüfe vor dem Entpacken die SHA-256-Prüfsumme des ZIPs. Du brauchst Windows, Citavi 7.5, Claude Desktop und uv. Bei einer vorhandenen Verbindung prüfe zuerst `setup_status`.

0. Installiere einmalig das kostenlose Hilfsprogramm **uv**. Öffne dazu im Startmenü **Windows PowerShell** und führe `winget install --id astral-sh.uv -e` aus. uv richtet Python für die Brücke ein. Node.js brauchst du nicht zu installieren, Claude Desktop bringt es mit.
1. Öffne das enthaltene MCPB in Claude Desktop. Öffne das Projekt in Citavi. Drücke **Alt+F11**, öffne **Projekt-waehlen.cs** aus dem ZIP und drücke **F5**.
2. Kontrolliere Projekt und Speicherort. Klicke **Projektauswahl speichern → Ordnerpfad kopieren**. Der neue Ordner ist privat.
3. Gib diesen Ordner in Claude Desktop als Verbindungsordner an. Trage für Suche und Prüflisten im Feld **Werkzeuggruppen (optional)** `search,analysis` ein. Starte einen neuen Chat.

> Prüfe die Verbindung zu Citavi. Richte sie mit meiner gespeicherten Projektauswahl ein, falls sie neu ist. Zeige mir den Modus und den Pfad zur machine.json. Lass vorhandene Verbindungen unverändert.

Beim ersten Mal lädt uv Python und weitere Bausteine aus dem Internet. Das kann einige Minuten dauern, ohne dass du einen Fortschritt siehst. Lass Claude Desktop so lange offen.

Aktiviere die Erweiterung erneut. [Vollständige Anleitung mit typischen Pfaden und Hilfe](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/v1.3.1/docs/KI-EINRICHTUNG.md)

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

## Pro Sitzung starten

1. Öffne das konfigurierte Projekt in Citavi 7.
2. Öffne **Extras → Makro-Editor** mit **Alt+F11**. Wähle **Datei → Öffnen** und lade `CitaviBridge-Makro.cs` aus dem passenden Modusordner.
3. Wähle **Ausführen** oder drücke **F5**.

Wähle deine Verbindung in der Liste oder über **Andere Verbindung wählen…** die eigene `machine.json` im Verbindungsordner. Prüfe den Projektnamen, den Modus und die angezeigten Pfade. Bestätige nur, wenn du der dort installierten Python-Umgebung und dem Kit vertraust. Warte auf **Verbunden** im Brückenfenster. In der Zeile **Lesen** steht dann **Bereit**. Lass das Fenster geöffnet. Zum Beenden schliesst du dieses Fenster.

Bei falscher Projektwahl kannst du die Verbindung erneut auswählen. Nach einer erfolgreichen Bindung ist für einen Verbindungswechsel ein Neustart von Citavi nötig.

Bei der ersten Bestätigung wird ein SHA-256-Prüfwert für die lokale Python-Umgebung unter `%LOCALAPPDATA%\CitaviBridge\RuntimeTrust` abgelegt. Bei jedem weiteren Start sagt der Dialog, dass die Umgebung unverändert ist. Hat sie sich geändert, zeigt der Dialog, was neu ist. Nach einem Update von Citavi Bridge, uv oder Python ist das normal. Vergleiche die Angaben und wähle **Neue Umgebung bestätigen**. Weisst du von keinem Update, wähle **Abbrechen** und frage deine IT. Ohne deine Bestätigung startet nichts. Eine beschädigte Prüfdatei lässt sich nicht per Klick ersetzen. Der Prüfwert schützt vor späteren Änderungen. Vertraue beim ersten Start nur deiner eigenen Einrichtung.

**Vorschau für Citavi 7.5 unter Windows.** Die Startvariante wurde kompiliert und mit synthetischen Daten geprüft. Ein Test der Bedienung in einer laufenden Citavi-Sitzung steht aus. Verwende immer nur eine Variante gleichzeitig.

Zum Entfernen genügt es, das Brückenfenster zu schließen und die entpackte Makrodatei zu entfernen. Die private Verbindung und die Claude-Erweiterung bleiben erhalten.

## PDF-Schutz

Die Freigabe für **PDF-Inhalte** ist bei jedem Start aus. Nur bei Bedarf einschalten. Sie erlaubt auch Datei-Exporte und Sicherungen mit Anhängen. Bereits in Citavi gespeicherte Wissenselemente und frühere Kopien bleiben lesbar. Die Schreibfreigabe ist davon getrennt. Sie erlaubt der KI, geprüfte Pläne auszuführen. Mit dem Häkchen **Jede Änderung einzeln bestätigen** zeigt das Fenster vorher alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Das Häkchen ist am Anfang aus, und das Fenster merkt sich deine Wahl. Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt es immer. Beim Start werden entbehrliche Exporte abgeschlossener Sitzungen nach 48 Stunden aufgeräumt.

[Werkzeuge und Argumente](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/v1.3.1/docs/WERKZEUGE.md) · [MIT und Hinweise zu ClaudeCitavi von Dennis Hertell](../NOTICE.md)

## Hilfe zur Brücke

Fragen zur Brücke und Fehlermeldungen gehören ins [GitHub-Projekt](https://github.com/citavi-mcp/citavi-file-bridge/issues). Ohne Zugriff wende dich an die Person, die dir das Paket gegeben hat. Gib nur die Versionen, den betroffenen Schritt und einen bereinigten Fehlercode weiter.
