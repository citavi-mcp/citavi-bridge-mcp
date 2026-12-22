"""Fixed German operational hints placed exclusively under control.hint (AP-17).

Hints are strictly static adapter strings (plus optionally the operator-configured
project name from machine.json for no-active-bridge-session). Untrusted bridge,
document, or error text must NEVER be interpolated into control.hint.
"""
from __future__ import annotations

START_HINT = (
    "Empfohlen ist das Add-on über „Extras → Citavi Bridge verbinden…“, "
    "Nur als Ausweichweg das Makro-ZIP mit CitaviBridge-Makro.cs oder Agenteninstallation mit Citavi-Verbinden.cs "
    "(Makros über Alt+F11 → Öffnen → F5). Bei Nachfrage die eigene machine.json wählen. "
    "Auf „Verbunden“ warten und das Fenster offen lassen."
)


def launch_steps(connection, mode: str) -> list[str]:
    """Present only the relevant folder and keep the three launch methods distinct."""
    return [
        "2. Starte die Brücke über das Add-on. Verwende genau einen Startweg.",
        "Add-on-ZIP mit installiertem Add-on – Extras → Citavi Bridge verbinden…",
        f"Ausweichweg Makro-ZIP – Alt+F11 → Datei → Öffnen → {mode}\\CitaviBridge-Makro.cs → F5.",
        f"Ausweichweg Agenteninstallation – Alt+F11 → Datei → Öffnen → {connection / 'Citavi-Verbinden.cs'} → F5.",
        f"3. Wähle bei Nachfrage {connection / 'machine.json'}. Warte auf „Verbunden“ "
        "und lasse das Brückenfenster offen. PDF-Inhalte sind zuerst aus.",
    ]


CONTROL_HINTS: dict[str, str] = {
    "pdf-gate-version-mismatch": (
        "Die aktive Citavi-Brücke passt nicht zum Adapter. Sitzung beenden und die passende Version "
        "des Add-ons oder Makros laden. Die PDF-Freigabe muss am Citavi-Fenster sichtbar sein."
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
    "index-not-built": (
        "Kein lokaler Snapshot-Index vorhanden. Bitte zuerst bei offenem Citavi-Brueckenfenster "
        "'sync_index' aufrufen (oder einen lokalen Snapshot uebergeben)."
    ),
    "write-mode-not-authorized": (
        "Schreiboperationen sind nicht freigegeben. Fuer geplante Schreibvorgaenge muessen sowohl "
        "CITAVI_MCP_TOOLSETS='...,write' als auch ein freigegebener write_mode in machine.json "
        "(mit read_only=false) konfiguriert sein."
    ),
    "archive-evidence-missing": (
        "Fuer Cloud-Schreibplaene ist ein gepruefter Archivbeleg (< 24 Stunden alt) erforderlich. "
        "Bitte zuerst in Citavi eine lokale Sicherung (.ctv6archive) in Inputs/ erstellen und daraus mit "
        "'verify_archive_evidence' die XML-Belegdatei erzeugen. Innerhalb derselben Citavi-Sitzung (< 24 h) "
        "reicht dieser eine Session-Start-Beleg auch fuer verkettete Schreibplaene und Saves."
    ),
    "archive-evidence-stale": (
        "Der angegebene Archivbeleg ist aelter als 24 Stunden oder ungueltig. "
        "Bitte eine frische Citavi-Sicherung (.ctv6archive) in Inputs/ erstellen und mit "
        "'verify_archive_evidence' neu pruefen."
    ),
    "no-snapshot-or-plan-found": (
        "Kein aktueller Snapshot oder Schreibplan in der aktiven Sitzung gefunden. "
        "Bitte zuerst 'compare_write_state', 'export_snapshot' oder einen 'prepare_*'-Schritt ausfuehren "
        "und danach 'verify_archive_evidence' aufrufen."
    ),
    "archive-zip-crc-mismatch": (
        "CRC-32-Prueffehler in der .ctv6archive-Datei: mindestens ein Eintrag ist beschaedigt. "
        "Kein Beleg erzeugt; bitte das Archiv in Citavi neu erstellen."
    ),
    "archive-reference-ids-mismatch": (
        "Die Titel-IDs in der .ctv6archive-Datenbank stimmen nicht exakt mit dem aktuellen Snapshot ueberein. "
        "Bitte zuerst in Citavi speichern und eine aktuelle Sicherung (.ctv6archive) erstellen."
    ),
    "archive-attachment-missing-in-zip": (
        "Ein in der Datenbank gefuehrter Dateianhang fehlt oder ist leer im ZIP-Archiv. "
        "Kein Beleg erzeugt (fail closed); bitte das Archiv in Citavi vollstaendig neu erstellen."
    ),
    "archive-extra-unclaimed-attachment": (
        "Das ZIP-Archiv enthaelt unter 'Citavi Attachments/' mindestens eine Datei ohne Datenbank-Zuordnung. "
        "Kein Beleg erzeugt (fail closed)."
    ),
    "permanent-save-blocked": (
        "Dauersperre (permanentSaveBlocked) aktiv. Zum geprueften Aufheben: zuerst Zustand in Citavi pruefen "
        "(keine offenen Uploads, keine Dublette), frische .ctv6archive-Sicherung (< 24 h) in Inputs/ erstellen, "
        "mit 'verify_archive_evidence' pruefen und dann 'rebaseline_write_state' mit "
        "clear_permanent_save_block=true (bei gesetzter Schreibfreigabe) ausfuehren."
    ),
    "plan-drift-detected": (
        "Der aktuelle Projektstand weicht vom letzten geprueften Stand ab. Ursache offen, auch ein "
        "abgebrochener Plan kann Aenderungen hinterlassen. Zuerst drift und Journale pruefen. Erst nach Freigabe die Schreibfreigabe "
        "setzen und 'rebaseline_write_state' ohne archive_evidence_path aufrufen (erstellt die .ctv6archive-Sicherung "
        "im Hintergrund). Bei running mit bridge_status Phase und Ergebnis unter data.rebaseline_job prüfen."
    ),
    "person-name-not-unique": (
        "Zielname existiert in Citavi bereits fuer eine andere Person (outcome='rejected-before-mutation', nichts "
        "veraendert). Statt Umbenennung bitte 'prepare_merge_persons' (optional mit delete_empty_source=true) verwenden."
    ),
    "clean-rollback-preserved-baseline": (
        "Der Schreibplan wurde vollstaendig und verifiziert zurueckgenommen. "
        "Der fachliche Ausgangsstand und die Gueltigkeitsdauer des Archivbelegs bleiben erhalten. Ursache beheben und neuen Plan "
        "ohne Neuabgleich ausfuehren."
    ),
    "import-duplicates-detected": (
        "Moegliche Dubletten im lokalen Index gefunden (outcome='rejected-before-mutation', kein Plan erzeugt). "
        "Fuer echte Dubletten nutze prepare_import_record mit allow_new_despite und allow_new_reason; "
        "fuer falsche Index-Treffer kann allow_duplicates=true verwendet werden."
    ),
    "archive-file-not-readable": (
        "Die angegebene .ctv6archive-Datei oder der Ordner konnte nicht gelesen werden. "
        "Bitte Pfad pruefen oder 'rebaseline_write_state' ohne archive_evidence_path fuer automatische Sicherung nutzen."
    ),
    "bridge-rejected-before-mutation": (
        "Auftrag vor jeder Projektmutation abgewiesen (outcome='rejected-before-mutation', nichts veraendert, "
        "Schreibfreigabe wurde nicht verbraucht). Ursache beheben (z. B. Schreibfreigabe wählen oder Rebaseline ausfuehren) "
        "und danach sicher erneut aufrufen."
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
        "Das laufende Citavi-Brueckenmakro stimmt nicht mit dem konfigurierten Schreibmodus "
        "(cloudMode/planProtocol) ueberein. Bitte das passende Makro aus dem Verbindungsordner starten."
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
    "original-writes-confirmation-required": (
        "Der Wechsel auf CloudOriginalWrites oder ein Projektwechsel im Original-Schreibmodus erfordert eine "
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
