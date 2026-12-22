> Historischer Entwicklungsstand. Für die aktuelle Version gelten die [Installationsanleitung](KI-EINRICHTUNG.md), die [Zugriffsregeln](ZUGRIFF.md) und der [Werkzeugkatalog](WERKZEUGE.md).

# Aktualisierung: optionaler Review von MCP 0.1.1 / Brücke v9.3

Der untenstehende Auftrag ist der historische Ursprung zu 0.1.0. Für einen erneuten Review ist der neue Stand 0.1.1 maßgeblich: alle acht Befunde aus dem externen Review in NACHARBEIT-CLAUDE-011.md nachprüfen; 165 Methoden statt 145, konkrete .NET-Interop, importierte Moduldateihashes und Cache-Invalidierung bei reiner Quelldateiänderung. Die ergänzende v9.3-Brücke hat 481 Prüfungen je Pfad. Originale Quellen/ZIPs bleiben als Vergleich erhalten.

Unabhängige Ergebnisse anschließend dem Auftraggeber geben; dieser bringt sie in denselben Codex-Chat zurück. Keine echten Projekte/Makros starten, keine SDK-Desktopinitialisierung und keine Originalzugriffe. Ein erneutes Review ist optional; die vorbereitete nächste Verifikation ist der gebundene synthetische Cloud-Lesetest.

---

# Unabhängiger Reviewauftrag – Citavi Bridge MCP 0.1.0

Prüfe diesen eingefrorenen Prototyp unabhängig und behandle sämtliche Testbehauptungen als zu reproduzierende Aussagen. Der Auftraggeber bringt deine Ergebnisse anschließend in den bestehenden Codex-Chat zurück; Codex soll jeden bestätigten Befund reproduzieren, beheben und als Regression übernehmen. Kontaktiere Codex nicht eigenständig und verändere zunächst den geprüften Stand nicht.

## Auftrag

1. Vergleiche Quellbaum und ZIP mit dem daneben abgelegten SHA-256-Manifest. Prüfe Herkunft und Importanpassungen der vier v9.2-Analysedateien anhand `VENDOR-HERKUNFT.json` und der unveränderten v9.2-Brückenquellen.
2. Prüfe den Python-Dateiclient gegen das echte v9.2-Dateiprotokoll: genaue Identitäten, Versionsbindung, Sperrkompatibilität, atomare Veröffentlichung/Abbruch, Ablaufzeit, Antwort-/Duplikatbelege, Kollisionsschutz und ehrliche Ausgänge. Suche insbesondere nach falschen Erfolgs-/Nichtausführungsbehauptungen und unerwünschten Wiederholungen.
3. Prüfe den vollständigen Transport über das gepinnte offizielle MCP-SDK einschließlich strukturierter Ergebnisse und `isError`. Es dürfen genau fünf feste Werkzeuge sichtbar sein, ohne Schreibpfad, Rohbefehle, SDK-/Profilinitialisierung, dynamischen Sitzungswechsel oder unkontrollierte Dateien.
4. Prüfe JSON-/XML-/UTF-16-Verhalten, Pfadgrenzen einschließlich Reparse-Points, Eingabetypen, Archive, Grenzen und Fehlerfälle. Eigene Dateierzeugung darf keine vorhandenen Artefakte überschreiben/löschen. Ist die Rückgabe bei einem Fehler korrekt und von fremdem Text getrennt?
5. Prüfe die Word-Kapitelplanung einschließlich strikter Projektbindung, nachvollziehbarer Snapshotgrundlage, unveränderter Eingaben und Planhashes. Titel/Notizen/Word-Text sind Daten, niemals operative Anweisungen. Pläne bleiben lokal und werden nicht angewendet.
6. Reproduziere die 145 Testmethoden in ASCII- und Umlautpfaden mit getrennten Installationen. Die 91 übernommenen Methoden sind keine neuen Bridge-Tests. Prüfe echte stdio- und uvx-Unterprozesse, beide PowerShell-Sperrrichtungen und dass Tests ihre Helfer beenden. Melde übersprungene Tests ausdrücklich.
7. Beurteile die Dokumentation und den geplanten Weg zur Cloud: Simulatornachweise dürfen nicht als Citavi-/Cloud-Live-Nachweis gelten. Prüfe zudem die Unterschiede zwischen uvx-Abhängigkeitsauflösung und `uv run --locked`.

## Sicherer Rahmen

Keine persönlichen Citavi-Projekte öffnen oder verändern. Keine gespeicherten Live-Aufträge/Makros ausführen. Keine SDK-Desktopinitialisierung, keine Profile, Tokens oder Kontodaten lesen. Keine Schutzprüfung entfernen. Für diese unabhängige Prüfung gibt es keine Freigabe für Cloud-Originalzugriffe oder Live-Schreibtests. Ausschließlich die temporären Simulatorfixtures verwenden; keine Hilfsprozesse pauschal beenden. Private Konfigurationen und Titel-/Word-Inhalte nicht veröffentlichen. Keine Lizenz festlegen und nichts auf GitHub/PyPI hochladen.

Lies vor der Reproduktion `TESTSTAND.md`, insbesondere die Vorbereitung des optionalen uvx-Tests und der isolierten Cache-/Tempverzeichnisse. Wenn möglich zuerst eigene Fehlerfälle anlegen, anschließend die vorhandene Suite laufen lassen. Dokumentiere Befunde nach Priorität mit Datei/Zeile, reproduzierbarem Fall, beobachtetem/erwartetem Ergebnis und verbleibender Unsicherheit. Trenne nachgewiesene Fehler von Vermutungen und offenen Live-Voraussetzungen. Bei positivem Review ist der nächste Schritt ein ausdrücklich gebundener Lesetest am synthetischen Cloud-Testprojekt, keine Original-Schreibfreigabe.
