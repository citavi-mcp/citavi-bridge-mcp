# Citavi Bridge 1.3.1 als Add-on

> **Inoffizielle Erweiterung** · Citavi Bridge wird unabhängig von Lumivero entwickelt. Es besteht keine Partnerschaft mit dem Hersteller von Citavi. Eine offizielle Unterstützung oder Empfehlung durch Lumivero liegt nicht vor.

Für eine dauerhaft verfügbare Funktion im Menü **Extras**. Das Add-on öffnet kein Projekt und startet keine Verbindung im Hintergrund.

## Empfohlen für Citavi 7.5 unter Windows

0. Installiere einmalig das kostenlose Hilfsprogramm **uv**. Öffne dazu im Startmenü **Windows PowerShell** und führe `winget install --id astral-sh.uv -e` aus. uv richtet Python für die Brücke ein. Node.js brauchst du nicht zu installieren, Claude Desktop bringt es mit.
1. Lade das **Add-on-ZIP** und die Prüfsummen aus den [Downloads](https://github.com/citavi-mcp/citavi-bridge-mcp/releases). Prüfe das ZIP, entpacke es und lies `START.md`. Schliesse Citavi und starte `Installieren.ps1` über das Kontextmenü **Mit PowerShell ausführen**. Das Skript prüft zuerst, ob du in den Citavi-Ordner schreiben darfst und ob Citavi geschlossen ist. Fehlt etwas, nennt es den nächsten Schritt. Falls deine Hochschule Skripte oder Add-ons sperrt, wende dich an die IT.
2. Eine neue Verbindung beginnt immer mit **Nur lesen**.
   - **2a im Installationsfenster:** Klicke auf **Neues Projekt einrichten**. Wähle, ob dein Projekt in der Citavi Cloud oder als lokale Datei auf deinem Rechner liegt. Klicke auf **Jetzt installieren**.
   - **2b in Citavi:** Öffne dein Projekt und wähle **Extras → Citavi Bridge verbinden…**. Klicke auf **Neues Projekt einrichten**, danach auf **Projektauswahl speichern** und **Ordnerpfad kopieren**.
3. Öffne die `.mcpb` aus demselben Paket in Claude Desktop und gib diesen Verbindungsordner an. Schreibe Claude in einem neuen Chat: «Prüfe die Verbindung zu Citavi. Richte sie mit meiner gespeicherten Projektauswahl ein, falls sie neu ist.» Beim ersten Mal lädt uv Python und weitere Bausteine aus dem Internet. Das kann einige Minuten dauern, ohne dass du einen Fortschritt siehst. Lass Claude Desktop so lange offen. Wähle erneut den Menüpunkt in Citavi und klicke jetzt auf **Bestehende Verbindung öffnen**. Wähle dein Projekt in der Liste. Fehlt es dort, klicke auf **Andere Verbindung wählen…** und öffne die `machine.json` in deinem Verbindungsordner.
4. Bitte Claude um `bridge_status`. Kontrolliere im Brückenfenster die vier Prüfpunkte. Lade die Erweiterung einmal neu, damit der Einrichtungsmodus durch die vollständige Werkzeugliste ersetzt wird. Später reicht pro Sitzung der Menüpunkt in Citavi.

[Schritt für Schritt](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/docs/KI-EINRICHTUNG.md) · [Makro als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/distribution/Makro.md) · [Agenteninstallation als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/AGENTS.md)

## Installation und Update

Voraussetzungen sind Citavi 7.5 unter Windows, Claude Desktop und uv. Die vollständige Anleitung liegt im ZIP als `KI-EINRICHTUNG.md`. Bei einem Update Citavi vollständig schliessen und `Installieren.ps1` erneut starten. Mit **Bestehende Verbindung aktualisieren** die bisherige Verbindung auswählen. Die Installation prüft die DLL für den angegebenen Modus und legt die Vorgängerdatei als Sicherung ab. Ist Citavi in einem anderen Ordner installiert, kann deine IT `-CitaviBin` mit dem tatsächlichen bin-Ordner angeben. Die neue Erweiterung aus dem ZIP installieren und bei Bedarf `setup_update` ausführen. Für Suche und Prüflisten im Feld **Werkzeuggruppen (optional)** `search,analysis` eintragen. Nach dem Neustart lädt das Menü die installierte Version.

## Falls die IT die DLL manuell installiert

Prüfe mit `setup_status` den konfigurierten Wert `write_mode`. Öffne im ZIP ausschließlich den gleichnamigen Ordner. Die bestehende Verbindung kann unverändert weiterverwendet werden.

| Ordner | Modus |
|---|---|
| `LocalReadOnly` | Lokale Datei nur lesen |
| `LocalWrites` | Änderungen an der eingerichteten lokalen Datei. **Experimentell**, nur mit einer Kopie |
| `readonly` | Nur lesen |
| `CloudTestWrites` | Schreiben im Testmodus |
| `CloudOriginalWrites` | Schreiben im Originalmodus |

Die Schreibrechte sind in der Startdatei festgelegt. Die Verbindung muss denselben Modus angeben. Für Schreibwerkzeuge muss zusätzlich das Toolset `write` aktiv sein. Die manuelle Freigabe in Citavi bleibt erhalten. Bei einem Moduswechsel Citavi schließen und die passende Startdatei wählen.

### Manuelle Installation

1. Schließe Citavi vollständig. Prüfe die Datei `CitaviBridge.dll` anhand der beiliegenden Prüfsumme. Die DLL ist nicht digital signiert. Wenn Windows die Datei sperrt, entsperre nach der Prüfung ausschließlich diese Datei in ihren Eigenschaften, sofern deine IT-Richtlinie dies zulässt.
2. Kopiere nur die `CitaviBridge.dll` aus dem passenden Modusordner in den Ordner `AddOns` der Citavi-7-Installation, neben `bin`. Ermittle zuerst den Installationsordner über die Eigenschaften der Citavi-Verknüpfung. Liegt das Programm unter `bin`, gehe eine Ebene nach oben. Fehlt dort `AddOns`, lege den Ordner dort an. Dafür können Administratorrechte nötig sein. Starte Citavi selbst mit normalen Benutzerrechten.
3. Öffne das konfigurierte Projekt und wähle in der Literaturverwaltung **Extras → Citavi Bridge verbinden…**. Wiederhole diesen Schritt pro Sitzung.

Wähle deine Verbindung in der Liste oder über **Andere Verbindung wählen…** die eigene `machine.json` im Verbindungsordner. Prüfe den Projektnamen, den Modus und die angezeigten Pfade. Bestätige nur, wenn du der dort installierten Python-Umgebung und dem Kit vertraust. Warte auf **Verbunden** im Brückenfenster. In der Zeile **Lesen** steht dann **Bereit**. Lass das Fenster geöffnet. Zum Beenden schliesst du dieses Fenster.

Bei falscher Projektwahl kannst du die Verbindung erneut auswählen. Nach einer erfolgreichen Bindung ist für einen Verbindungswechsel ein Neustart von Citavi nötig.

Bei der ersten Bestätigung wird ein SHA-256-Prüfwert für die lokale Python-Umgebung unter `%LOCALAPPDATA%\CitaviBridge\RuntimeTrust` abgelegt. Bei jedem weiteren Start sagt der Dialog, dass die Umgebung unverändert ist. Hat sie sich geändert, zeigt der Dialog, was neu ist. Nach einem Update von Citavi Bridge, uv oder Python ist das normal. Vergleiche die Angaben und wähle **Neue Umgebung bestätigen**. Weisst du von keinem Update, wähle **Abbrechen** und frage deine IT. Ohne deine Bestätigung startet nichts. Eine beschädigte Prüfdatei lässt sich nicht per Klick ersetzen. Der Prüfwert schützt vor späteren Änderungen. Vertraue beim ersten Start nur deiner eigenen Einrichtung.

**Vorschau für Citavi 7.5 unter Windows.** Die Startvariante wurde kompiliert und mit synthetischen Daten geprüft. Ein Test der Bedienung in einer laufenden Citavi-Sitzung steht aus. Verwende immer nur eine Variante gleichzeitig.

## Deinstallieren

Schließe Citavi. Entferne nur die zuvor kopierte `CitaviBridge.dll` aus `AddOns`. Die Claude-Erweiterung und deine private Verbindung bleiben erhalten. Du kannst damit zum Makro wechseln.

## PDF-Schutz

Die Freigabe für **PDF-Inhalte** ist bei jedem Start aus. Nur bei Bedarf einschalten. Sie erlaubt auch Datei-Exporte und Sicherungen mit Anhängen. Bereits in Citavi gespeicherte Wissenselemente und frühere Kopien bleiben lesbar. Die Schreibfreigabe ist davon getrennt. Sie erlaubt der KI, geprüfte Pläne auszuführen. Mit dem Häkchen **Jede Änderung einzeln bestätigen** zeigt das Fenster vorher alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Das Häkchen ist am Anfang aus, und das Fenster merkt sich deine Wahl. Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt es immer. Beim Start werden entbehrliche Exporte abgeschlossener Sitzungen nach 48 Stunden aufgeräumt.

[Werkzeuge und Argumente](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/v1.3.1/docs/WERKZEUGE.md) · [MIT und Hinweise zu ClaudeCitavi von Dennis Hertell](../NOTICE.md)

## Hilfe zur Brücke

Fragen zur Brücke und Fehlermeldungen gehören ins [GitHub-Projekt](https://github.com/citavi-mcp/citavi-file-bridge/issues). Ohne Zugriff wende dich an die Person, die dir das Paket gegeben hat. Gib nur die Versionen, den betroffenen Schritt und einen bereinigten Fehlercode weiter.

## Optional im Add-on · In Citavi weiterarbeiten

Standardmässig bleibt Citavi während der Verbindung gesperrt. Zum Testen halte im Menü **Extras** beim Klick auf **Citavi Bridge verbinden…** die **Umschalttaste (Shift)** gedrückt. Prüfe, ob im Bestätigungsfenster «Testmodus · In Citavi weiterarbeiten» steht. Die Wahl gilt nur für diesen Start. Öffne zum Ausprobieren ein entbehrliches Testprojekt. Das Makro startet immer im bisherigen Modus.

Im Testmodus kannst du zwischen Aufträgen in Citavi arbeiten. Bei einer Änderung von Hand nach der Planerstellung den alten Plan verwerfen und neu planen. Während des Schreibens und Speicherns sind die Citavi-Fenster gesperrt. Warte die Speicherbestätigung ab, bevor du wieder Änderungen eingibst. Bei einem Konflikt den Stand vergleichen und die Ursache klären. Wechsle das Projekt erst nach dem Beenden der Verbindung. Die Freigaben für Schreiben und PDF-Inhalte bleiben getrennt und sind beim Start aus.
