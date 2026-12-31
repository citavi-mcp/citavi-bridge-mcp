> Historischer Entwicklungsstand. Für die aktuelle Version gelten die [Installationsanleitung](KI-EINRICHTUNG.md), die [Zugriffsregeln](ZUGRIFF.md) und der [Werkzeugkatalog](WERKZEUGE.md).

# Aktualisierung 0.1.1 nach Claude-Review

Aktuell empfohlen ist v9.3; v9.2 bleibt nur mit explizit darauf gebundener `implementation_version` kompatibel. Der Bindungswert wird aus dem geprüften Manifest übernommen und bei jedem Auftrag exakt verglichen. Kein stilles Upgrade. Brückenwurzel maximal 130 UTF-16-Codeeinheiten.

Fehler verlangen genau ein skalares `<error>`-Kind; kein Attributfallback. Unerwartete Verarbeitungsfehler behalten pro Aufruf den tatsächlich veröffentlichten Auftragskontext. Fehler vor atomarer Publikation werden davon unterschieden. Unbekannte/fehlende/falsch typisierte Toolargumente werden vor Ausführung verworfen. Ausgabeschemata sind vorhanden.

Word-Vorprüfung dekomprimiert und CRC-prüft alle vom Planer gelesenen XML-Teile vor einem Snapshotauftrag. Validator und Planer verwenden dieselben UTF-8-Bytes. Vollständige temporäre Word-/Snapshotkopien entfallen. Pläne enthalten Snapshotquelle und gegebenenfalls Request-/Attempt-/Session-IDs. Importierte Moduldateihashes nennt `bridge_status` mit `verbose=true` unter `control.adapter_code`; Host und privater Binder starten gelockt über uv. uvx bleibt unterstützt, nutzt das Lockfile aber nicht automatisch.

Die folgende Beschreibung der Protokollgrundlage gilt mit diesen Ergänzungen. Die alte Beschränkung ausschließlich auf Implementierung 9.2 ist überholt; exakte Versionsbindung und alle übrigen Sperren bleiben bestehen.

---

# Dateiprotokoll und Grenzen des MCP-Prototyps

Der Adapter setzt v9.2 mit `version=6` und `attemptProtocol=1` voraus. Beide Protokollmarker und `implementationVersion=9.2` werden geprüft. Bei einer späteren Makrofassung muss die Kompatibilität bewusst neu geprüft werden; der Adapter akzeptiert sie nicht stillschweigend.

## Auftragsablauf

1. Fixierte Konfiguration laden, absolute existierende Ein-/Ausgabewurzeln prüfen. Keine Auswahl einer neuesten Sitzung. Keine Konfigurationsänderung durch Werkzeuge.
2. Sitzungsmanifest auf exakte Sitzung, Schlüssel, Name, Typ, Prozess-ID, Startzeit und Projektidentität prüfen. Cloud-IDs sind ordinal und unterscheiden Groß-/Kleinschreibung; lokale Windows-Projektpfade folgen Windows-Pfadvergleich.
3. Die bestehende `client.lock` exklusiv erwerben und das Manifest erneut prüfen. Im MCP-Prozess werden parallele Werkzeugaufrufe über eine Prozesssperre serialisiert; auf eine fremde `client.lock` wird vor Veröffentlichung begrenzt gewartet (standardmäßig bis zu 10 Sekunden, begrenzt durch das Timeout), danach folgt `client-lock-unavailable`. Request-ID, Attempt-ID und Ablaufzeit entstehen erst nach Sperrerwerb; bereits veröffentlichte Aufträge werden niemals wiederholt.
4. Neue Request- und Attempt-ID erzeugen, bestehende Beweisdateien ausschließen, Ablaufzeit setzen und ausschließlich einen der vier Leseaufträge atomar veröffentlichen. Das Makro bleibt für seine eigene Projektprüfung verantwortlich.
5. Auf Antwort oder separaten Duplikatbeleg warten. Die Identitäten werden vollständig geprüft; eine frühere Antwort mit anderer Attempt-ID ist kein Erfolg. Antwortbytes werden einmal in ein geprüftes XML-Objekt geparst und daraus übernommen. DTD/Entities und fremde Kodierungen sind gesperrt.
6. Bei Timeout nur eine atomare Verschiebung des noch nicht übernommenen Auftrags als nachgewiesenen Abbruch melden. Ist die Übernahme bereits erfolgt, bleibt der Ausgang unbekannt. Keine Wiederholung. Auf Plattformen ohne unterstützte atomare No-Replace-Verschiebung wird kein Abbruch behauptet.
7. Vor erfolgreicher Rückgabe das Manifest erneut prüfen. Snapshotdaten ausschließlich aus der an die Request-ID gebundenen Datei derselben Sitzung übernehmen und deren Projektbindung validieren. Lokale Ausgabe immer unter neuem Namen, niemals überschreiben.

Die Betriebsumgebung für echte Citavi-Interoperabilität ist Windows. Der dortige Client benutzt `CreateFileW` mit `FileShare.None`; die gegenseitige Sperre mit Windows PowerShell 5.1 wird in beide Richtungen getestet. Die POSIX-Sperre ist für Entwicklungs-/Simulatortests vorgesehen und behauptet keine plattformübergreifende Sperrkompatibilität mit einem Windows-Netzlaufwerk.

## Ergebnisse

Jedes Werkzeug liefert `structuredContent` und eine JSON-Textdarstellung mit denselben Daten. Damit Antworten wenig Tokens brauchen, gilt für erfolgreiche Aufrufe:

- Lesende Werkzeuge lassen leere Felder in Listeneinträgen und in `get_reference_detail` weg. **Ein fehlendes Feld ist leer.** Leere Ergebnislisten, `0` und `false` bleiben stehen.
- In `get_reference_detail` nennt `fields` nur Citavi-Felder, die nicht schon mit demselben Namen und Wert oben stehen. Stammen `year` oder `notes` aus einem anderen Feld, nennt `empty_fields` das leere Citavi-Feld. `semantic_search` lässt einen Ausschnitt weg, der dem Titel entspricht, und die `reference_id`, wenn sie der `id` entspricht.
- `bridge_status`, `index_status`, `sync_index`, `setup_status` und `setup_update` nennen, was der nächste Schritt braucht und was vom Üblichen abweicht. **Fehlt ein Wert, steht er auf dem Üblichen**, zum Beispiel `permanent_save_blocked=false` oder `pdf_read_gate_available=true`. Kennungen, Prüfsummen und Pfade fehlen ebenfalls. Ist ein Vergleich nötig, das Speichern gesperrt oder die Einrichtung nicht fertig, steht alles da. `bridge_status` und `setup_status` nennen mit `verbose=true` immer alles.
- `get_reference_detail` lässt technische Citavi-Felder weg, etwa Textformate, das Sortierdatum und Benutzernamen. `HasLabel1` und `HasLabel2` (rotes und blaues Etikett) stehen nur da, wenn sie gesetzt sind, `ShortTitleUpdateType` nur bei einem von Hand gepflegten Kurztitel.
- Unter `control` fehlen bei lesenden Werkzeugen `request_id`, `attempt_id`, `session`, `adapter_code`, `write_mode` und `index_snapshot_sha256`. Schreibende Werkzeuge nennen weiterhin `request_id` und `session`, weil eine Rücknahme sie brauchen kann. Bei lesenden Werkzeugen fehlen auch `data_freshness`, `index_indexed_utc` und `index_stale_warning`, weil `readScope`, `index_stale` und `index_age_seconds` dasselbe sagen. Jeder Fehler nennt alles. Das lokale Protokoll `audit.ndjson` behält Sitzung und Auftragsnummern in jedem Fall.

 `control.outcome=success` kennzeichnet bestätigte Ausführung des Leseauftrags beziehungsweise erfolgreiche lokale Planung. Fehler setzen zusätzlich das MCP-Feld `isError=true`.

| outcome | Bedeutung |
| --- | --- |
| `rejected-before-publication` | Eine Prüfung verhinderte den Auftrag vor Veröffentlichung. Bei reiner Dateiplanung wurde kein Brückenauftrag veröffentlicht. |
| `not-executed-duplicate` | Ein korrekt gebundener eigener Duplikatbeleg bestätigt die Nichtausführung dieses Versuchs. |
| `cancelled-before-claim` | Der noch ausstehende Auftrag wurde atomar vor der Makroübernahme verschoben. |
| `failed-or-unknown` | Eine Fehlerantwort, unzureichende Evidenz oder ein nicht sicher stornierbarer Auftrag. Keine Aussage, dass nichts ausgeführt wurde. |

Fremder Inhalt steht ausschließlich unter `data`. Das gilt auch für SDK-Fehlertexte, Referenztitel und Planerbefunde. Vom Adapter erzeugte Codes unter `control` sind feste Bezeichner. Eine Prompt Injection in einem Titel kann keine zusätzliche Dateioperation oder einen Schreibbefehl erzeugen. Der MCP-Host muss die Trennung bei seiner eigenen Verarbeitung beachten.

Alle Werkzeuge sind gegenüber Citavi und Word lesend. Snapshotexport und Kapitelplanung erzeugen lokale Artefakte und tragen deshalb ehrliche MCP-Annotationen `readOnlyHint=false`, `destructiveHint=false`; die drei reinen Abfragen tragen `readOnlyHint=true`. Keine Annotation ersetzt die Befehls- und Pfadsperren. Alle fünf Werkzeuge raten von automatischer Wiederholung ab (`idempotentHint=false`).

## Noch offen

Dies ist kein Live-Nachweis für v9.2/Citavi oder für Cloud-Serverdaten. Ein erfolgreicher Simulatorlauf beweist keine Serverpersistenz. Es fehlen insbesondere Live-Bindung, korrekte Cloud-Exportidentität in der realen SDK-Ausgabe, Wiederöffnen, unabhängige PDF-Rücklese und Wiederherstellung. Ein möglicher Unterschied im realen Exportformat führt zur sicheren Ablehnung und muss am Testprojekt geprüft werden.

Der lokale Dateikanal setzt den eigenen Windows-Benutzer und die lokale Makrolaufzeit als vertrauenswürdig voraus. Datei-/PID-Prüfungen sind keine kryptografische Authentisierung gegen andere Prozesse desselben Benutzers. Ein MCP-Hostabbruch zieht einen bereits veröffentlichten Auftrag nicht garantiert zurück; der Arbeiter läuft höchstens bis zum konfigurierten Timeout weiter. Keine Original-Schreibfunktion, keine freie SDK-Ausführung und kein Cloud-PDF-Import sind enthalten.
