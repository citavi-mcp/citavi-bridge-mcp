> Historischer Entwicklungsstand. Für die aktuelle Version gelten die [Installationsanleitung](KI-EINRICHTUNG.md), die [Zugriffsregeln](ZUGRIFF.md) und der [Werkzeugkatalog](WERKZEUGE.md).

# Nacharbeit des unabhängigen MCP-Reviews – 0.1.1 / Brücke v9.3

Stand: 7. November 2026. MCP 0.1.0 und Brücke v9.2 bleiben unverändert erhalten. Getrennte neue Quellbäume; kein Live-Makro gestartet, kein Auftrag an ein echtes Citavi-Projekt gesendet, keine Hostaktivierung und kein Originalzugriff.

| Befund | Reproduktion und Korrektur |
| --- | --- |
| R-01 | Original-Net-Interop zeigte leeren `bridge_error` trotz `<error>`-Kind. Jetzt genau ein skalares `error`-Kindelement; dessen Text verlustfrei unter `data`. Attribute, doppelte, geschachtelte oder gemischte Fehlerformate werden abgewiesen. Simulatoren korrigiert; zusätzlicher SDK-freier .NET-XmlWriter-Gegenpart und CRLF-Regression. |
| R-02 | Original-Repros erzeugten drei unkontrollierte Ausnahmen und teilweise fehlenden Auftragskontext. Vor Snapshotanforderung alle gelesenen XML-Teile dekomprimieren, CRC-prüfen und identisch dekodieren. Exception-Auffang bei Vorprüfung/Planer und am Werkzeugrand. Auftragskontext pro Aufruf mit `ContextVar`; nach Veröffentlichung ehrlich fehlgeschlagen/unbekannt, vorher abgewiesen. Regressionen für zlib, EOF, Kompression, AttributeError und IndexError. |
| R-03 | Alte Scratch-Kopie bestätigt: reine CLI-Änderung bei unveränderter Projektdatei ließ uvx alten Hilfetext ausführen. Neue Cache-Schlüssel für Quellen; Regression verändert nur eine Python-Datei und verlangt den neuen importierten Hash. MCP-stdio-/uvx-Rundreisen prüfen alle importierten Moduldateihashes. Privater Helfer und Host verwenden `uv run --locked`; uvx bleibt eine ungelockte Alternative. |
| R-04 | Alter Verbatim-Dispatcher stoppt bei U+0001 im Titel. Brücke **v9.3** verwendet je `reference` die vorhandene `WriteScalar`-Kodierung. MCP unterstützt kodierte Titel. Vier Regressionen am echten Dispatcher mit isolierter flüchtiger SDK-Engine: Steuerzeichen, einzelnes Surrogate, U+FFFD, Whitespace; nach jedem Listenabruf funktioniert Status weiter. Dazu SDK-freie .NET-Interop-Probe. Häufigkeit solcher Werte in echten Projekten nicht untersucht. |
| R-05 | Pfadberechnung und MAX_PATH-Bericht nachvollzogen. Config übernimmt die 130-UTF-16-Grenze. Veröffentlichung erfasst, ob der atomare Schritt schon abgeschlossen war: Fehler davor vor Veröffentlichung abgewiesen, Fehler danach unbekannt. Beide Fälle mit IDs geprüft. Kurze Test-Tempwurzeln verwenden. |
| R-06 | Alte Sperrtests konnten beliebige Fehler als Nachweis zählen. Jetzt positive Gegenproben vor/nach dem Halter, konkrete Sharing-Violation-HResult-Prüfung bei PowerShell und Win32-Fehler 32 bei Python. Sperrkompatibilität bleibt bestätigt. |
| R-07 | Original-MCP-Aufruf ignorierte `extra`. Öffentliche SDK-Middleware verwirft unbekannte, fehlende und falsch typisierte Argumente vor Werkzeugausführung. `additionalProperties=false` auch im Eingabeschema. Kein privater SDK-Patch und keine freie Befehlsdurchreiche. |
| R-08 | Latin-1-Deklarationsprobe zuvor fälschlich erfolgreich. Validierer akzeptiert nur UTF-8-Deklarationen und parst dieselben Bytes wie der Planer. Gilt auch für die vorgeprüften Word-XML-Teile; Widersprüche vor dem Auftrag abgewiesen. |

Weitere Reviewhinweise: Pläne enthalten Snapshotquelle und Auftragsprovenienz. Reiner Bytes-Einstieg in die Analyse entfernt vollständige temporäre Word-/Snapshotkopien. Alle fünf Werkzeuge veröffentlichen Ausgabeschemata. Konservatives Verhalten bei erst nach Ablauf eintreffender Antwort bleibt: kein Erfolg, keine unbelegte Stornobehauptung, kein Retry.

## Reproduktionsgrenzen

Unveränderte externe Reprodateien bleiben privat erhalten. Deren Junction-Teilfälle prüfen den Rückgabecode von `mklink` nicht. In der verwalteten Umgebung kam diese Anlage nicht zustande; diese Teilfälle zählen hier nicht als erneut reproduzierter Reparse-Point-Nachweis. Claudes unabhängiger positiver Nachweis zu 0.1.0 bleibt separat dokumentiert. Kanonische Pfadprüfungen wurden nicht entfernt.

Der .NET-Gegenpart stammt aus Claudes Review; markierte Transport-/XmlWriter-Methoden sind übernommen, Projektoperationen synthetisch ohne Citavi-SDK. Für v9.3 wurde die Titelzeile auf denselben `WriteScalar`-Aufruf umgestellt. Acht gemeinsame Methoden wurden mit dem v9.3-Quelltext verglichen: sechs sind bei vereinheitlichten Zeilenenden exakt gleich; zwei unterscheiden sich nur durch ein gleichwertiges Unicode-Literal beziehungsweise einen fehlenden Kommentar. NET-HERKUNFT.json dokumentiert beide Hashes. Zusätzlich läuft die reale v9.3-Dispatcherfunktion in gezielt isolierten SDK-Tests. Dies ist weiterhin kein Live-Test an Citavi oder der Cloud.

Die importierten Moduldateihashes belegen die Paketdateien und erkennen Altbuilds in den Tests. Sie authentisieren keinen fremden Prozess kryptografisch und beweisen keine unveränderten Python-Speicherinhalte. uvx übernimmt trotz Cachekorrektur kein Lockfile; der tatsächliche Hoststart ist daher gelockt vorbereitet.

## Nächster Schritt

Gebundener Live-Lesetest am synthetischen Cloud-Testprojekt mit neuer nur lesender v9.3-Konfiguration und ausdrücklich gebundener neuer Sitzung. Reales SDK-Snapshot-/Word-Cloudformat, Laufzeiten und Hostintegration werden erst dabei belegt. Cloud-Originalschreiben, unabhängige Serverrücklese und Wiederherstellung bleiben offen.
