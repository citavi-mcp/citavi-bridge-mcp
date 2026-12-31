"""Fixed German operational hints placed exclusively under control.hint (AP-17).

Hints are strictly static adapter strings (plus optionally the operator-configured
project name from machine.json for no-active-bridge-session). Untrusted bridge,
document, or error text must NEVER be interpolated into control.hint.
"""
from __future__ import annotations

# For the instructions of every server: the person reads the answers, not the codes.
PLAIN_LANGUAGE = (
    "Sprich mit der Person in einfachem Deutsch. Sage nach jedem Auftrag in kurzen Sätzen, was passiert ist, ob in Citavi etwas "
    "geändert wurde und was als Nächstes kommt. Sage Neuabgleich statt Rebaseline. Nenne Werkzeugnamen, Codes, Prüfsummen und Pfade "
    "nur, wenn die Person sie braucht oder danach fragt. "
)
START_HINT = (
    "Empfohlen ist das Add-on über „Extras → Citavi Bridge verbinden…“, "
    "Nur als Ausweichweg das Makro-ZIP mit CitaviBridge-Makro.cs oder Agenteninstallation mit Citavi-Verbinden.cs "
    "(Makros über Alt+F11 → Öffnen → F5). Bei Nachfrage die eigene machine.json wählen. "
    "Auf „Verbunden“ warten und das Fenster offen lassen."
)


# Only shown if the environment differs from the last confirmed start. Citavi-Verbinden.cs does not ask.
ENVIRONMENT_CHANGED_STEP = (
    "Beim nächsten Verbinden über Add-on oder Makro-ZIP meldet Citavi einmal, dass sich die Python-Umgebung geändert hat. Das ist nach einem Update normal. "
    "Vergleiche im Dialog die Angaben und wähle «Neue Umgebung bestätigen»."
)


def launch_steps(connection, mode: str) -> list[str]:
    """Present only the relevant folder and keep the three launch methods distinct."""
    return [
        "2. Starte die Brücke über das Add-on. Verwende genau einen Startweg.",
        "Add-on-ZIP mit installiertem Add-on – Extras → Citavi Bridge verbinden…",
        f"Ausweichweg Makro-ZIP – Alt+F11 → Datei → Öffnen → {mode}\\CitaviBridge-Makro.cs → F5.",
        f"Ausweichweg Agenteninstallation – Alt+F11 → Datei → Öffnen → {connection / 'Citavi-Verbinden.cs'} → F5.",
        f"3. Wähle «Bestehende Verbindung öffnen» und in der Liste dieses Projekt, sonst {connection / 'machine.json'}. Warte auf „Verbunden“ "
        "und lasse das Brückenfenster offen. PDF-Inhalte sind zuerst aus.",
        f"Diese Verbindung hat den Modus {mode}. Meldet Citavi, dass Verbindung und Add-on oder Makro nicht zusammenpassen: "
        "Citavi beenden, Installieren.ps1 aus dem Add-on-ZIP starten, «Bestehende Verbindung aktualisieren» und diese machine.json wählen. "
        f"Beim Makro die Datei aus dem Ordner {mode} öffnen.",
    ]


CONTROL_HINTS: dict[str, str] = {
    "pdf-gate-version-mismatch": (
        "Die aktive Citavi-Brücke passt nicht zum Adapter. Offene Änderungen speichert die Person zuerst in Citavi. Dann Sitzung "
        "beenden und die passende Version des Add-ons oder Makros laden. Die PDF-Freigabe muss am Citavi-Fenster sichtbar sein."
    ),
    "pdf-read-disabled": (
        "PDF-Inhalte sind für diese Sitzung gesperrt. Die Freigabe erfolgt ausschliesslich durch die Person "
        "am Citavi-Fenster. Keine Ausweichzugriffe über Dateien, Anhänge oder Sicherungen versuchen."
    ),
    "no-active-bridge-session": (
        "Keine aktive Citavi-Brueckensitzung vorhanden. Bitte das konfigurierte Projekt in Citavi 7 "
        "öffnen. " + START_HINT
    ),
    "other-session-active": (
        "Die bisherige Citavi-Brueckensitzung ist noch offen (oder ihr Prozesszustand ist unklar), "
        "waehrend bereits eine neuere Aktivierung vorliegt. Kein automatischer Wechsel: Bitte das alte "
        "Brueckenfenster in Citavi schliessen und erneut versuchen."
    ),
    "client-lock-unavailable": (
        "Ein anderer Citavi-Brueckenclient haelt derzeit die exklusive Sperre (client.lock). "
        "Bitte kurz warten, bis der laufende Auftrag beendet ist, und dann erneut versuchen."
    ),
    "manifest-binding-mismatch": (
        "Das Sitzungsmanifest passt nicht mehr zur gebundenen Sitzung oder das Brueckenfenster wurde "
        "geschlossen. Prüfe das Brückenfenster vor einem Neustart. " + START_HINT
    ),
    "machine-settings-mismatch": (
        "Die Datei machine.json im Verbindungsordner passt nicht zur aktuellen MCP-Kit-Version oder "
        "den Projekteinstellungen. Bitte 'setup.py update --connection-dir <Verbindungsordner>' ausfuehren."
    ),
    "request-timeout": (
        "Zeitueberschreitung beim Warten auf die Antwort des Citavi-Makros. Bei outcome='failed-or-unknown' "
        "den Auftrag NICHT automatisch wiederholen, sondern den Nutzer informieren, damit er den Zustand "
        "im Citavi-Brueckenfenster prueft."
    ),
}

EXTENDED_CONTROL_HINTS: dict[str, str] = {
    "chapter-step-not-saved": (
        "Ein Schritt ist angewendet, aber nicht gespeichert. Zuerst bridge_status, den Plan mit save_project speichern, "
        "dann dieselbe plan_id erneut."
    ),
    "chapter-plan-not-found": "Diese plan_id gibt es nicht. Rufe plan_chapter_category_diff auf und verwende die plan_id der Antwort.",
    "chapter-plan-outdated": "Citavi steht nicht mehr so wie beim Planen. Erneut plan_chapter_category_diff aufrufen.",
    "chapter-plan-undone": "Dieser Plan wurde zurueckgenommen. Fuer einen neuen Lauf erneut plan_chapter_category_diff aufrufen.",
    "chapter-plan-not-applied": "Dieser Plan wurde nicht angewendet. Es gibt nichts zurueckzunehmen.",
    "chapter-undo-incomplete": (
        "Fuer angelegte Kategorien fehlt der Ruecknahmebeleg, weil eine Antwort verloren ging. Sie stehen unter data.categories "
        "und bleiben bestehen, bis die Person sie in Citavi entfernt."
    ),
    "chapter-depth-limit": "Hoechstens sechs Ebenen. Mit kleinerem max_level erneut planen.",
    "chapter-sync-file-damaged": "Ein Vermerk des Kapitelabgleichs ist beschaedigt. Nichts geaendert. Die Person informieren.",
    "chapter-plan-does-not-converge": "Der Abgleich kommt nicht zum Ende. Nicht wiederholen, die Person informieren.",
    "archive-still-running": (
        "Citavi schreibt noch an der Sicherung, deshalb wurde nichts gesendet. Nicht neu verbinden. "
        "Spaeter mit bridge_status pruefen."
    ),
    "index-not-built": (
        "Kein lokaler Snapshot-Index vorhanden. Bitte zuerst bei offenem Citavi-Brueckenfenster "
        "'sync_index' aufrufen (oder einen lokalen Snapshot uebergeben)."
    ),
    "write-mode-not-authorized": (
        "Diese Verbindung ist nicht für Änderungen eingerichtet. Es wurde nichts geändert. Nötig sind eine Verbindung mit "
        "Schreibmodus und der Eintrag write im Feld «Werkzeuggruppen (optional)» der Erweiterung, zum Beispiel all-readonly,write. "
        "Nach einer Änderung an diesem Feld muss die Erweiterung neu starten."
    ),
    "archive-evidence-missing": (
        "Es fehlt eine geprüfte Sicherung, die höchstens 24 Stunden alt ist. Dieser Aufruf hat nichts geändert. Bitte die Person, im "
        "Brückenfenster PDF-Inhalte und Schreiben freizugeben. Rufe dann create_archive und danach verify_archive_evidence auf. "
        "Der Beleg gilt in derselben Citavi-Sitzung auch für weitere Pläne."
    ),
    "archive-evidence-stale": (
        "Die Sicherung ist älter als 24 Stunden, oder ihr Beleg ist ungültig. Dieser Aufruf hat nichts geändert. Erstelle mit "
        "create_archive eine neue Sicherung und prüfe sie mit verify_archive_evidence. Dafür gibt die Person im Brückenfenster "
        "PDF-Inhalte und Schreiben frei."
    ),
    "no-snapshot-or-plan-found": (
        "Kein aktueller Snapshot oder Schreibplan in der aktiven Sitzung gefunden. "
        "Bitte zuerst 'compare_write_state', 'export_snapshot' oder 'prepare_change' ausfuehren "
        "und danach 'verify_archive_evidence' aufrufen."
    ),
    "archive-zip-crc-mismatch": (
        "Die Sicherung (.ctv6archive) ist beschädigt und wird nicht verwendet. Erstelle mit create_archive eine neue und prüfe sie "
        "mit verify_archive_evidence."
    ),
    "archive-reference-ids-mismatch": (
        "Die Sicherung enthält nicht genau die Titel des geöffneten Projekts. Bitte die Person, in Citavi zu speichern. Erstelle dann "
        "mit create_archive eine neue Sicherung und prüfe sie mit verify_archive_evidence."
    ),
    "archive-attachment-missing-in-zip": (
        "In der Sicherung fehlt ein Dateianhang, oder er ist leer. Sie wird deshalb nicht verwendet. Prüfe den Anhang in Citavi, "
        "erstelle dann mit create_archive eine neue Sicherung und prüfe sie mit verify_archive_evidence."
    ),
    "archive-extra-unclaimed-attachment": (
        "Das ZIP-Archiv enthaelt unter 'Citavi Attachments/' mindestens eine Datei ohne Datenbank-Zuordnung. "
        "Kein Beleg erzeugt (fail closed)."
    ),
    "permanent-save-blocked": (
        "Das Speichern über die Brücke ist gesperrt, weil ein früherer Auftrag nicht sicher abgeschlossen wurde. Wiederhole nichts. "
        "Die Person prüft zuerst in Citavi, ob Uploads offen oder Titel doppelt sind. Mit ihrer Freigabe von PDF-Inhalten und Schreiben "
        "folgen create_archive, verify_archive_evidence und der Neuabgleich rebaseline_write_state mit clear_permanent_save_block=true."
    ),
    "plan-drift-detected": (
        "Der Projektstand weicht vom letzten geprüften Stand ab. Die Ursache ist offen, auch ein abgebrochener Plan kann Änderungen "
        "hinterlassen. Zeige der Person zuerst die Unterschiede aus drift und Journalen. Erst wenn sie zustimmt und PDF-Inhalte und "
        "Schreiben freigibt, starte den Neuabgleich: rebaseline_write_state ohne archive_evidence_path, das erstellt auch die Sicherung. "
        "Bei running mit bridge_status Phase und Ergebnis unter data.rebaseline_job prüfen."
    ),
    "attachment-removal-has-its-own-tool": "Einen Anhang entfernt nur prepare_remove_attachment, weil dabei eine Datei verloren geht.",
    "unknown-write-operation": "data.valid_operations nennt die Operationen. describe_write_schemas(operation) zeigt den Aufruf.",
    "change-applied-not-saved": (
        "Die Änderung steht in Citavi, das Speichern ist nicht bestätigt. make_change nicht wiederholen. Rufe bridge_status auf. "
        "Nennt es pending_plan_sha256, prüfe data.verification_warnings und data.save_project, sage der Person, was offen ist, "
        "und speichere mit save_project und diesem Wert. Sonst folge next_step."
    ),
    "write-step-error": "Der Schritt brach unerwartet ab. Nichts wiederholen. Rufe bridge_status auf und prüfe, ob ein Plan offen ist.",
    "user-declined": (
        "Die Änderung wurde im Brückenfenster nicht bestätigt. Am Projekt wurde nichts geändert, und die Schreibfreigabe steht wieder auf "
        "Nein. Wiederhole den Auftrag nicht von selbst. Frage die Person, was sie anders möchte oder ob ihr die Zeit gefehlt hat. Will sie "
        "die Änderung, wählt sie im Fenster zuerst wieder die Schreibfreigabe."
    ),
    "person-name-not-unique": (
        "Zielname existiert in Citavi bereits fuer eine andere Person (outcome='rejected-before-mutation', nichts "
        "veraendert). Statt Umbenennung bitte make_change mit merge_persons (optional delete_empty_source=true) verwenden."
    ),
    "clean-rollback-preserved-baseline": (
        "Der Schreibplan wurde vollstaendig und verifiziert zurueckgenommen. "
        "Der fachliche Ausgangsstand und die Gueltigkeitsdauer des Archivbelegs bleiben erhalten. Ursache beheben und neuen Plan "
        "ohne Neuabgleich ausfuehren."
    ),
    "import-duplicates-detected": (
        "Moegliche Dubletten im lokalen Index gefunden (outcome='rejected-before-mutation', kein Plan erzeugt). "
        "Fuer echte Dubletten nutze import_record mit allow_new_despite und allow_new_reason; "
        "fuer falsche Index-Treffer kann allow_duplicates=true verwendet werden."
    ),
    "archive-file-not-readable": (
        "Die angegebene .ctv6archive-Datei oder der Ordner konnte nicht gelesen werden. "
        "Bitte Pfad pruefen oder 'rebaseline_write_state' ohne archive_evidence_path fuer automatische Sicherung nutzen."
    ),
    "bridge-rejected-before-mutation": (
        "Die Brücke hat den Auftrag abgewiesen, bevor etwas geändert wurde. Die Schreibfreigabe bleibt bestehen. Der Grund steht, falls "
        "vorhanden, unter data.bridge_error. Häufig fehlt die Schreibfreigabe im Brückenfenster, ein Neuabgleich (rebaseline_write_state) "
        "oder eine aktuelle Sicherung (create_archive, verify_archive_evidence, dann denselben Plan mit archive_evidence_path anwenden). "
        "Behebe den Grund und rufe danach erneut auf."
    ),
    "plan-hash-mismatch": (
        "Der SHA-256-Hash der Schreibplan-Datei stimmt nicht mit expected_plan_sha256 ueberein. "
        "Ausfuehrung vor Veroeffentlichung abgebrochen."
    ),
    "index-project-mismatch": (
        "Der lokale Snapshot-Index gehoert nicht zum konfigurierten Projekt und wurde abgewiesen. "
        "Bitte 'sync_index' bei offenem Citavi-Brueckenfenster fuer das konfigurierte Projekt ausfuehren."
    ),
    "write-mode-manifest-mismatch": (
        "Die laufende Brücke hat einen anderen Modus als die Verbindung. setup_status nennt den Modus der Verbindung unter write_mode. "
        "Brückenfenster schliessen und die Startdatei mit genau diesem Modus verwenden. Add-on: Citavi beenden, Installieren.ps1 starten, "
        "«Bestehende Verbindung aktualisieren» wählen. Makro: Datei aus dem Ordner mit diesem Namen öffnen."
    ),
    "invalid-activation": (
        "Die gespeicherte Aktivierungsdatei passt nicht zur aktuellen MCP-Kit-Version oder ist ungueltig. "
        "Verwende die aktuelle Version in Citavi 7. " + START_HINT
    ),
    "index-schema-mismatch": (
        "Der lokale Snapshot-Index stammt aus einer aelteren Schema-Version (z. B. ohne korrigierte "
        "Wissenselement-Kategorien oder normalisierte Volltextsuche). Bitte 'sync_index' bei offenem "
        "Citavi-Brueckenfenster ausfuehren, um den Index neu aufzubauen."
    ),
    "interrupted-setup-transaction": (
        "Ein vorheriger Setup-/Update-Vorgang im Verbindungsordner wurde unterbrochen und ist unvollstaendig. "
        "Bitte 'python setup.py update --connection-dir <Verbindungsordner>' (oder 'recover') ausfuehren, "
        "bevor der MCP-Server erneut gestartet wird."
    ),
    "project-cloud-id-mismatch": (
        "Die Cloud-ID des geoeffneten Citavi-Projekts weicht von der in machine.json gespeicherten Bindung ab. "
        "Bitte die Bindung mit 'setup_rebind' korrigieren. " + START_HINT
    ),
    "project-name-mismatch": (
        "Der Projektname des geoeffneten Citavi-Projekts weicht von der in machine.json gespeicherten Bindung ab. "
        "Bitte das richtige Projekt oeffnen oder die Bindung mit 'setup_rebind' korrigieren."
    ),
    "thought-cannot-have-page-range": (
        "Ein Gedanke gehoert zu keinem Titel und hat keine Seitenangabe. page_range weglassen oder ein Zitat mit reference_id anlegen."
    ),
    "invalid-due-date": (
        "Faelligkeit als JJJJ-MM-TT angeben, zum Beispiel 2026-04-03."
    ),
    "saved-searches-live-only": (
        "Gespeicherte Suchen stehen nicht im Index. Mit source='live' aus dem geoeffneten Projekt abfragen."
    ),
    "extension-outdated": "Eine neuere Version der Erweiterung hat die Verbindung schon übernommen. Schliesse dieses ältere "
                          "Chatfenster oder installiere die neuere Erweiterung. Es wurde nichts geändert.",
    "original-writes-confirmation-required": (
        "Die Einrichtung oder der Wechsel auf CloudOriginalWrites und ein Projektwechsel im Original-Schreibmodus erfordern eine "
        "ausdrueckliche Bestaetigung (confirm_original_writes=true) erst nach bestandener Testabnahme."
    ),
    "bridge-session-state-unverifiable": (
        "Im Verbindungsordner liegt ein unpruefbarer oder laufender Brueckenzustand vor. "
        "Bitte das bestehende Citavi-Brueckenfenster schliessen und den Ordner pruefen, bevor fortgefahren wird."
    ),
    "invalid-compare-write-state-reply": (
        "Die Antwort von compare-write-state war unvollstaendig oder ungueltig (outcome='failed-or-unknown'). "
        "Bitte den Sicherheitszustand im Citavi-Brueckenfenster pruefen."
    ),
}


def hint_for_code(code: str, *, configured_project_name: str | None = None) -> str | None:
    """Return a fixed German control.hint for known operational error codes."""
    if code == "no-active-bridge-session" and configured_project_name:
        # Keep the instruction below the control-hint limit even with a long title.
        prefix = "Keine aktive Sitzung. Öffne in Citavi 7 das Projekt „"
        suffix = "“. " + START_HINT
        room = 512 - len(prefix) - len(suffix)
        label = configured_project_name
        if len(label) > room:
            label = label[:room - 1] + "…"
        return prefix + label + suffix
    return CONTROL_HINTS.get(code) or EXTENDED_CONTROL_HINTS.get(code)


# The start of a known error from setup.py and what the person can do. Longer starts come before shorter ones.
SETUP_ERROR_HINTS: tuple[tuple[str, str], ...] = (
    ("uv sync failed", "Die Python-Umgebung liess sich nicht einrichten. Meist fehlt die Internetverbindung, oder ein Schutzprogramm "
                       "sperrt den Download. Prüfe beides und starte den Schritt noch einmal."),
    ("Close the existing bridge", "Die Brücke ist noch mit Citavi verbunden. Schliesse das Brückenfenster in Citavi und starte den Schritt noch einmal."),
    ("Previous setup transaction", "Dateien eines früheren Einrichtungsschritts sind noch gesperrt. Schliesse das Brückenfenster und Claude Desktop, "
                                   "öffne Claude Desktop wieder und starte den Schritt noch einmal."),
    ("Existing machine.json required", "In diesem Ordner gibt es noch keine Verbindung. Wähle in den Einstellungen der Erweiterung den richtigen "
                                       "Verbindungsordner oder richte mit setup_initialize eine neue Verbindung ein."),
    ("Existing machine.json", "Die Datei machine.json im Verbindungsordner ist beschädigt. Ändere sie nicht von Hand. Richte die Verbindung in einem "
                              "neuen, leeren Ordner ein."),
    ("Unsupported write_mode", "Diesen Modus gibt es nicht. Möglich sind readonly, CloudTestWrites, CloudOriginalWrites, LocalReadOnly und LocalWrites."),
    ("CloudTestWrites requires", "Der Testmodus CloudTestWrites geht nur mit einem Projekt, dessen Name mit CitaviBridgeTest- beginnt. "
                                 "Wähle ein solches Testprojekt oder den Modus readonly."),
    ("LocalWrites requires", "Der experimentelle Modus LocalWrites braucht die ausdrückliche Zustimmung der Person (confirm_local_writes=true) "
                             "und ist nur für eine Kopie des Projekts gedacht."),
    ("Explicit local .ctv6", "Diese lokale Projektdatei geht nicht. Nötig ist der vollständige Pfad zu einer .ctv6-Datei auf einer festen lokalen "
                             "Festplatte, ausserhalb des Verbindungsordners, von Netzlaufwerken und von synchronisierten Ordnern."),
    ("Explicit exact", "Der genaue Projektname oder die Cloud-ID fehlt. Übernimm beides unverändert aus Citavi."),
    ("Project name", "Der Projektname enthält unsichtbare oder unzulässige Zeichen. Tippe ihn von Hand ein."),
    ("Connection path too long", "Der Pfad des Verbindungsordners ist zu lang. Wähle einen kürzeren Ordner, zum Beispiel C:\\CitaviPrivat."),
    ("Absolute connection directory", "Der Verbindungsordner braucht einen vollständigen Pfad, zum Beispiel C:\\CitaviPrivat."),
    ("Connection directory", "Der Verbindungsordner ist nicht erreichbar oder wird umgeleitet. Wähle einen Ordner auf einer lokalen Festplatte, "
                             "zum Beispiel C:\\CitaviPrivat."),
    ("Keep private connection separate", "Der Verbindungsordner darf nicht im Ordner der Erweiterung liegen. Wähle einen eigenen Ordner, "
                                         "zum Beispiel C:\\CitaviPrivat."),
    ("Retargeting needs", "Dieser Ordner gehört schon zu einem anderen Projekt. Wähle für das neue Projekt einen neuen, leeren Verbindungsordner."),
    ("Use a separate connection", "Dieser Ordner gehört schon zu einem anderen Projekt. Wähle für das neue Projekt einen neuen, leeren Verbindungsordner."),
    ("Python environment", "Die Python-Umgebung im Verbindungsordner passt nicht. Nötig ist Python 3.12, das uv selbst einrichtet. "
                           "Richte die Verbindung in einem neuen, leeren Ordner ein."),
)


def setup_error_hint(exc: Exception) -> str:
    """Fixed German text for a failed setup step. The raw text belongs under data.error_detail."""
    text = getattr(exc, "details", {}).get("hint") or hint_for_code(getattr(exc, "code", ""))
    if text:
        return text
    if isinstance(exc, OSError):
        text = ("Eine Datei im Verbindungsordner ist gesperrt oder nicht erreichbar, weil ein anderes Programm sie offen hält "
                "(etwa das Brückenfenster oder ein zweites Chatfenster). Schliesse es und starte den Schritt noch einmal. "
                "Die bisherige Umgebung bleibt benutzbar.")
    else:
        text = next((hint for start, hint in SETUP_ERROR_HINTS if str(exc).startswith(start)),
                    "Der Einrichtungsschritt wurde abgebrochen. Rufe setup_status auf, bevor du ihn wiederholst. "
                    "Die technische Meldung für die IT steht unter data.error_detail.")
    return text + " Am Projekt in Citavi wurde nichts geändert."


_KIT_CHANGED = ("Dateien der Erweiterung wurden verändert.", "Installiere die Erweiterung in Claude Desktop neu. Bitte Claude danach, "
                "die Verbindung zu prüfen und zu aktualisieren (setup_status, setup_update).")
_OLD_CONNECTION = ("Die Verbindung passt nicht zur Erweiterung.", "Bitte Claude, die Verbindung zu prüfen und zu aktualisieren "
                   "(setup_status, setup_update). Verbinde danach das Projekt erneut.")
_OTHER_PROJECT = ("Das geöffnete Projekt passt nicht zur Verbindung.", "Schliesse dieses Fenster. Öffne das eingerichtete Projekt und "
                  "verbinde es erneut.")
# Text for the bridge window when the start fails: one short line and what to do, by the fixed code of bootstrap.py.
ACTIVATION_HINTS: dict[str, tuple[str, str]] = {
    "kit-file-changed": _KIT_CHANGED,
    "kit-id-mismatch": _KIT_CHANGED,
    "invalid-kit-manifest": _KIT_CHANGED,
    "imported-provider-mismatch": _KIT_CHANGED,
    "machine-settings-missing": _OLD_CONNECTION,
    "machine-settings-mismatch": _OLD_CONNECTION,
    "interrupted-setup-transaction": ("Eine Einrichtung wurde unterbrochen.", "Öffne Claude Desktop und bitte Claude, die Einrichtung zu "
                                      "prüfen (setup_status). Verbinde danach das Projekt erneut."),
    "write-mode-manifest-mismatch": ("Der Modus passt nicht zur Verbindung.", "Lass dir von Claude mit setup_status den Modus der Verbindung "
                                     "nennen. Verwende das Add-on oder Makro aus dem Ordner mit genau diesem Namen."),
    "client-lock-unavailable": ("Ein anderer Auftrag läuft noch.", "Warte einen Moment. Schliesse dann dieses Fenster und verbinde das "
                                "Projekt erneut."),
    "request-timeout": ("Citavi hat nicht rechtzeitig geantwortet.", "Schliesse offene Dialoge in Citavi und danach dieses Fenster. "
                        "Verbinde das Projekt erneut."),
    "activation-probe-mismatch": _OTHER_PROJECT,
    "launch-receipt-mismatch": _OTHER_PROJECT,
    "manifest-binding-mismatch": _OTHER_PROJECT,
}


def activation_report(code: str) -> str:
    """Lines for the bridge window (macro_addon.cs.in). The prefixes are a contract with the macro."""
    short, action = ACTIVATION_HINTS.get(code, ("Die Verbindung liess sich nicht prüfen.", (
        "Schliesse dieses Fenster und verbinde das Projekt erneut. Bleibt der Fehler, gib Claude oder deiner IT den Fehlercode weiter.")))
    return f"Citavi activation failed: {code}\nKurz: {short}\nHinweis: {action} Am Projekt in Citavi wurde nichts geändert."
