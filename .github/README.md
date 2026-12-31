<p align="center">
  <img src="./citavi-bridge.svg" width="96" height="96" alt="Türkisfarbene Bogenbrücke auf dunkelblauem Grund">
</p>

<h1 align="center">Citavi Bridge</h1>

> **Unabhängiges Drittprojekt**
>
> Citavi Bridge ist eine inoffizielle Erweiterung für Citavi. Es besteht keine organisatorische oder geschäftliche Partnerschaft mit Lumivero, dem Hersteller von Citavi. Das Projekt wird von Lumivero weder offiziell unterstützt noch empfohlen. Der Name «Citavi» bezeichnet die Software, mit der die Brücke kompatibel ist.

<p align="center">
  Durchsuche deine juristische Literatur mit KI. Du entscheidest in Citavi, was die KI lesen oder ändern darf.
</p>

<p align="center">
  <a href="https://github.com/citavi-mcp/citavi-bridge-mcp/releases/latest"><strong>Downloads</strong></a> ·
  <a href="../docs/KI-EINRICHTUNG.md">Einrichtung</a> ·
  <a href="../docs/WERKZEUGE.md">Alle Werkzeuge</a> ·
  <a href="../docs/ZUGRIFF.md">Datenschutz</a> ·
  <a href="#hilfe-und-fehlermeldungen">Hilfe</a>
</p>

**[Version 1.4.2](https://github.com/citavi-mcp/citavi-bridge-mcp/releases/tag/v1.4.2) · Citavi 7.5 für Windows · [Neu in dieser Version](../docs/HISTORIE.md#neu-in-142)**

## Empfohlen für Citavi 7.5 unter Windows

0. Installiere einmalig das kostenlose Hilfsprogramm **uv**. Öffne dazu im Startmenü **Windows PowerShell** und führe `winget install --id astral-sh.uv -e` aus. uv richtet Python für die Brücke ein. Node.js brauchst du nicht zu installieren, Claude Desktop bringt es mit.
1. Lade das **Add-on-ZIP** und die Prüfsummen aus den [Downloads](https://github.com/citavi-mcp/citavi-bridge-mcp/releases/latest). Prüfe das ZIP, entpacke es und lies `START.md`. Schliesse Citavi und starte `Installieren.ps1` über das Kontextmenü **Mit PowerShell ausführen**. Das Skript prüft zuerst, ob du in den Citavi-Ordner schreiben darfst und ob Citavi geschlossen ist. Fehlt etwas, nennt es den nächsten Schritt. Falls deine Hochschule Skripte oder Add-ons sperrt, wende dich an die IT.
2. Eine neue Verbindung beginnt immer mit **Nur lesen**.
   - **2a im Installationsfenster:** Klicke auf **Neues Projekt einrichten**. Wähle, ob dein Projekt in der Citavi Cloud oder als lokale Datei auf deinem Rechner liegt. Klicke auf **Jetzt installieren**.
   - **2b in Citavi:** Öffne dein Projekt und wähle **Extras → Citavi Bridge verbinden…**. Klicke auf **Neues Projekt einrichten**, danach auf **Projektauswahl speichern** und **Ordnerpfad kopieren**.
3. Öffne die `.mcpb` aus demselben Paket in Claude Desktop und gib diesen Verbindungsordner an. Schreibe Claude in einem neuen Chat: «Prüfe die Verbindung zu Citavi. Richte sie mit meiner gespeicherten Projektauswahl ein, falls sie neu ist.» Beim ersten Mal lädt uv Python und weitere Bausteine aus dem Internet. Das kann einige Minuten dauern, ohne dass du einen Fortschritt siehst. Lass Claude Desktop so lange offen. Wähle erneut den Menüpunkt in Citavi und klicke jetzt auf **Bestehende Verbindung öffnen**. Wähle dein Projekt in der Liste. Fehlt es dort, klicke auf **Andere Verbindung wählen…** und öffne die `machine.json` in deinem Verbindungsordner.
4. Bitte Claude um `bridge_status`. Kontrolliere im Brückenfenster die vier Prüfpunkte. Alle Werkzeuge sind in diesem Chat sofort benutzbar; die Erweiterung musst du nicht aus- und einschalten. Später reicht pro Sitzung der Menüpunkt in Citavi.

[Schritt für Schritt](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/docs/KI-EINRICHTUNG.md) · [Makro als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/distribution/Makro.md) · [Agenteninstallation als Ausweichweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/AGENTS.md)

## So sieht eine erfolgreiche Verbindung aus

Prüfe den Projektnamen oben und die vier grünen Häkchen unten. Im Beispiel ist **Literatur und Recht** verbunden. Die KI kann bereits nach Titeln suchen. **PDF-Inhalte** und **Schreiben** sind aus.

<p align="center">
  <img src="../docs/brueckenfenster.png" alt="Citavi Bridge 1.3.1 im Modus Nur lesen. Der Lesetest ist bestanden, die PDF-Freigabe ist aus und die Schreibfreigabe steht auf Nein.">
</p>

- **PDF-Inhalte** · Wähle bei Bedarf **Freigeben** und danach **Ausschalten**. Die Freigabe umfasst auch Dateiexporte und Sicherungen mit Anhängen. Gespeicherte Zitate, Notizen und frühere Kopien können weiterhin lesbar sein.
- **PDF-Index** · Das zusätzliche Häkchen erlaubt die Suche in bereits indexierten PDF-Texten nach dem Schliessen für höchstens 24 Stunden.
- **Schreibfreigabe** · Sie erlaubt der KI, geprüfte Pläne auszuführen. Bei **Nur lesen** bleibt die Auswahl gesperrt. Eine schreibfähige Verbindung startet mit **Nein**. **Bis zum Speichern** endet beim Speichern oder Neuabgleich. **Ganze Sitzung** gilt längstens bis zum Schliessen. Bei einem Fehler kann die Brücke die Freigabe früher zurücksetzen und nennt den Grund.

Mit der Schreibfreigabe führt die KI geprüfte Pläne ohne weitere Rückfrage aus. Änderungen erledigt sie in einem Schritt und nennt danach die alten Feldwerte. Setze das Häkchen **Jede Änderung einzeln bestätigen**, wenn du jeden Plan zuerst sehen willst. Dann zeigt das Brückenfenster alle alten und neuen Werte und wartet auf deinen Klick auf **Anwenden**. Ohne Antwort innert zwei Minuten, mit **Abbrechen** oder mit **Esc** ändert sich nichts, und die Schreibfreigabe steht wieder auf **Nein**. Bis zu zehn Importe können gemeinsam erscheinen und brauchen dann nur eine Antwort. Das Häkchen ist am Anfang aus, und das Fenster merkt sich deine Wahl. Vor dem Löschen eines Anhangs, dem Aufheben einer Speichersperre und dem Schreiben mit einer ungeprüften Citavi-Version fragt es immer.

[Was die Freigaben abdecken](../docs/ZUGRIFF.md)

## Welchen Ordner brauche ich?

| Vorhaben | Ordner im ZIP | Wirkung |
| --- | --- | --- |
| Lokale Literatur prüfen | `LocalReadOnly` | Nur Lesen in der geöffneten lokalen Datei. |
| Lokal bearbeiten | `LocalWrites` | **Experimentell.** Bearbeitet die ausgewählte lokale Datei. Verwende dafür nur eine Kopie, weil der Praxistest mit einer echten `.ctv6` noch aussteht. |
| Cloud-Literatur prüfen | `readonly` | Nur Lesen im geöffneten Cloud-Projekt. |
| In der Cloud üben | `CloudTestWrites` | Ein separates Projekt muss schon bestehen, etwa `CitaviBridgeTest-Mietrecht`. Der Anfang `CitaviBridgeTest-` ist Pflicht. Änderungen werden wirklich synchronisiert. |
| Cloud-Original bearbeiten | `CloudOriginalWrites` | Änderungen betreffen dein echtes Cloud-Projekt. Erst nach dem Test einsetzen. |

Der Assistent richtet immer eine Leseverbindung ein. Die lokale Projektdatei muss auf einer festen lokalen Festplatte liegen, ausserhalb der Verbindungsordner, von Netzlaufwerken und von synchronisierten Verzeichnissen. Bewahre Sicherungen separat auf. `LocalTest` bleibt technischen Tests vorbehalten.

## Fragen aus der juristischen Forschung

- **Kommentare** · «Welche Auflagen des Basler Kommentars zum ZGB habe ich erfasst? Zeige mir die genauen Titel und markiere fehlende Angaben.»
- **Zeitschriften** · «Bei welchen Aufsätzen fehlt die Seitenangabe? Erstelle eine Prüfliste ohne Ergänzungen.»
- **Literaturverzeichnis** · «Welche Titel tragen dieselbe DOI? Zeige die Datensätze paarweise. Führe nichts zusammen.»
- **Dissertation** · «Vergleiche die Gliederung meiner freigegebenen Word-Datei mit meinen Citavi-Kategorien. Liste Abweichungen auf.»

Für diese Fragen trägst du in den Einstellungen der Erweiterung im Feld **Werkzeuggruppen (optional)** `search,analysis` ein. Schalte die Erweiterung danach aus und wieder ein. Ein leeres Feld lässt nur die Grundwerkzeuge zu.

Beginne mit der Leseverbindung. Sage der KI, welche Informationen sie anzeigen darf. Bei fehlenden Daten soll sie nachfragen.

[Funktionsübersicht](../README.md) · [Portable Einrichtung](../PORTABLE.md) · [Wiederherstellung](../docs/WIEDERAUFBAU.md) · [Paketbau](../distribution/README.md) · [C#-Quellen](https://github.com/citavi-mcp/citavi-file-bridge)

## Mit welcher Citavi-Version wurde die Brücke getestet?

Citavi Bridge **1.4.2** wurde mit **Citavi 7.5.0.3 für Windows** entwickelt. Die automatisierten Tests für die lokalen Modi verwenden die Programmierschnittstelle (SDK) dieser Version und eigens erstellte Testdaten. Für andere Citavi-Versionen ist die Kompatibilität nicht bestätigt.

Die Neuerungen von 1.4.2 sind nur mit automatischen Tests geprüft, noch nicht in einem laufenden Citavi. Mit 1.4.1 in Citavi 7.5.0.3 an einem echten Cloud-Projekt erprobt: Verbindung nach dem Update ohne Neustart der Erweiterung aktualisieren, verbinden, Suchindex aufbauen und Stand vergleichen. Die Neuerungen von 1.4.0 sind nur mit automatischen Tests geprüft, noch nicht in einem laufenden Citavi. Version 1.3.1 ist in Citavi 7.5.0.3 mit einem echten Cloud-Projekt im Einsatz erprobt: verbinden, lesen, PDF-Text lesen, sichern sowie Titel, Personen, Reihen und Zeitschriften ändern und speichern. Dort noch nicht erprobt: Änderungen zurücknehmen, PDF anhängen, lokale Projekte, Start über das Makro, der Testmodus und die Nachfrage bei geänderter Python-Umgebung.

**Lokaler Schreibmodus (experimentell)** · Verwende `LocalWrites` nur mit einer Kopie deines Projekts. Im Test für 1.3.1 wurde das Speichern simuliert. Der Praxistest mit einer lokalen Datei (`.ctv6`) steht noch aus. Er umfasst das Speichern, Schliessen, erneute Öffnen und Rückgängigmachen einer Änderung in Citavi.

**In Citavi weiterarbeiten** · Das Hauptfenster bleibt normalerweise gesperrt. Nur das Add-on bietet beim Start mit gedrückter Umschalttaste einen freiwilligen Testmodus. Er ist noch nicht im laufenden Citavi geprüft. Probiere ihn ausschliesslich mit einem Testprojekt aus. [Anleitung zum Testmodus](../docs/KI-EINRICHTUNG.md#optional-im-add-on--in-citavi-weiterarbeiten)

## Tests für die Entwicklung

Im aktuellen `main` führt der parallele Testlauf dieselben Python-Tests aus wie `unittest discover -s tests`. Du brauchst Python 3.12 und die Abhängigkeiten aus `uv.lock`. Führe die Befehle in PowerShell im MCP-Repository aus.

```powershell
uv sync --locked --python 3.12 --python-preference only-managed
.\.venv\Scripts\python.exe -B tools\test_parallel.py
```

Standardmässig laufen bis zu vier Prozesse. Jeder hat eine eigene Quellkopie ohne Git-Verlauf und virtuelle Umgebung. So können Pakettests ihre Manifeste unabhängig voneinander neu erzeugen. Mit `-j 2` reduzierst du die Last, mit `-v` siehst du die einzelnen Testnamen. Der Lauf nennt übersprungene Tests. Für optionale Installationsprüfungen gelten dieselben Voraussetzungen wie beim seriellen Lauf, unter anderem ein vorbereiteter uv-Cache und ein isolierter uvx-Ordner.

Zur Fehlersuche dient der serielle Lauf mit `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v`. Die Desktop-, Node- und Paketprüfungen laufen weiterhin separat. [Übergabe und Testumgebung](../docs/UEBERGABE.md) · [Paketprüfung](../distribution/README.md)

## Aktualisieren und neu abgleichen

[Bestehende Verbindung aktualisieren](../docs/KI-EINRICHTUNG.md#update-und-hilfe) · Verwende Add-on oder Makro und Desktop-Erweiterung aus demselben Paket. Frage die KI mit `index_status` nach der Schemaversion. Bei einem älteren Index als Schema 5 aktualisiert `sync_index` die lokale Suche.

Ein Neustart kann die Reihenfolge der Beiträge im Export ändern. Die Brücke prüft, ob jeder Beitrag noch zum selben Werk gehört. Den automatischen Neuabgleich kannst du mit `rebaseline_write_state` starten. Die Auftragsnummer bestätigt den Start. Frage mit `bridge_status` nach dem Ergebnis, bevor du weiterarbeitest.

## Hilfe und Fehlermeldungen

Melde Probleme mit der Brücke direkt beim Projekt. Wähle [Einrichtung und KI-Verbindung](https://github.com/citavi-mcp/citavi-bridge-mcp/issues) oder [Add-on, Makro und Brückenfenster](https://github.com/citavi-mcp/citavi-file-bridge/issues). Ohne Zugriff auf GitHub kannst du dich an die Person wenden, die dir das Paket gegeben hat.

Nenne die Versionen von Citavi und der Brücke, die Startvariante, den Modus und den Schritt, an dem der Fehler auftritt. Verwende erfundene Beispieldaten. Lass private Pfade, Projektdateien, Protokolle und Chatverläufe weg. Veröffentliche keine Details zu Sicherheitslücken in einem Issue. Dafür gibt es einen [vertraulichen Meldeweg](https://github.com/citavi-mcp/citavi-bridge-mcp/blob/main/SECURITY.md).

## Entwicklung mit KI-Unterstützung

Ausgangspunkt waren Fragen aus der juristischen Forschung. [@citavi-mcp](https://github.com/citavi-mcp) legt die Anforderungen fest, bewertet die Ergebnisse und entscheidet über die Veröffentlichung.

- **Claude** half, Fehler aus der Arbeit mit Citavi zu beschreiben und die Schritte bis zum Fehler festzuhalten.
- **ChatGPT und Codex** unterstützten die Konzeption, die Programmierung, die automatisierten Tests und die Dokumentation.
- **Neon** prüfte die Änderungen in separaten Prüfläufen, suchte gezielt nach Fehlerfällen und verglich neu gebaute Pakete mit den vorgesehenen Downloads.

## Lizenz und Dank

Citavi Bridge ist ein unabhängiges Projekt unter der [MIT-Lizenz](../LICENSE). Es enthält angepasste Teile von [ClaudeCitavi v0.4.1](https://github.com/DennisHertell/ClaudeCitavi/tree/v0.4.1), Copyright (c) 2026 Dennis Hertell. [Vollständige Urheberhinweise](../NOTICE.md)
