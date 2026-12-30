# ERP mit Codex / ChatGPT verbinden

Signal ERP stellt einen lokalen MCP-Server über **STDIO** bereit. Der lokale Client startet ihn als Prozess; Webapp und MCP verwenden dieselbe SQLite-Datenbank und dieselben fachlichen Schreibfunktionen. Die Flask-Webapp muss dafür nicht laufen.

Die Anbindung verwendet das [offizielle MCP Python SDK](https://py.sdk.modelcontextprotocol.io/). Für die Einrichtung von Codex und lokalen ChatGPT-Clients gilt die [offizielle OpenAI-Dokumentation zu MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

## Anmeldung mit MCP-Token

Sobald das ERP Benutzer hat, benötigt MCP ein Token. Unter **Mein Konto → Token anlegen** die Verwendung **MCP** und die Rolle wählen. Das Token wird nur einmal angezeigt und als Umgebungsvariable `SIGNAL_ERP_TOKEN` übergeben, nie als Startargument.

- Jeder Aufruf prüft Token, Ablaufdatum, Benutzerstatus und Rolle neu. Ein Widerruf wirkt sofort.
- **Lesen**: Lesewerkzeuge. **Schreiben**: zusätzlich Schreibwerkzeuge, sofern der Server mit `--allow-write` startet. **Administrator**: zusätzlich `erp_audit_log` und `erp_audit_trail`.
- Änderungen erscheinen im Audit-Log unter dem Namen des Token-Benutzers mit Quelle MCP.
- Ohne jeden Benutzer gilt der bisherige lokale Betrieb ohne Token.

Der MCP-Server greift direkt auf die SQLite-Datei zu und muss auf dem ERP-Rechner laufen. Wer diese Datei öffnen darf, kann die Rollen technisch umgehen; sie ist über Windows-Dateirechte zu schützen.

## Einrichtung

Im Projektordner:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
$env:SIGNAL_ERP_TOKEN = 'erp_mcp_…'
.\.venv\Scripts\python.exe scripts/register_mcp.py
```

Das Skript speichert das Token im Klartext in der lokalen Codex-Konfiguration. Ein älterer Eintrag ohne Token muss zuerst mit `codex mcp remove signal-erp` entfernt werden.

Das zweite Kommando registriert **signal-erp** mit Lese- und Schreibwerkzeugen in der lokalen Codex-Konfiguration. Ein gleichnamiger abweichender Eintrag wird nicht überschrieben. Alle Startpfade sind absolut, sodass Leerzeichen im Projektpfad und ein anderer Arbeitsordner funktionieren.

Die lokale ChatGPT-Desktop-App, Codex CLI und IDE-Erweiterung verwenden laut OpenAI dieselbe MCP-Konfiguration für denselben Codex-Host. Nach der Registrierung die MCP-Serverliste aktualisieren bzw. den Client neu starten. Je nach Client lässt sich die Verbindung unter „MCP servers“ oder über `/mcp` prüfen. Bestehende Client-Freigaben und Organisationsvorgaben gelten weiterhin. [Offizielle OpenAI-Dokumentation](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

Die Browser-Version von ChatGPT liest diese lokale Konfiguration nicht; dort erfolgen Remote-MCP-Verbindungen über Plugins. Diese Implementierung richtet die lokale Verbindung ein. Ein öffentlich erreichbarer HTTP-Server oder Tunnel wird nicht eingerichtet. [MCP-Zugriff nach Client](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

Verbindung ohne Änderung von Geschäftsdaten prüfen:

```powershell
.\.venv\Scripts\python.exe scripts/check_mcp.py --configured signal-erp
```

Das Ergebnis nennt Datenbank, Schreibmodus und Anzahl der Werkzeuge. Der Serverstart initialisiert bei Bedarf das Datenbankschema; der Check führt keine fachlichen Schreibaufrufe aus.

## Demo und Lesemodus

Die Demo zunächst einmal mit `demo_app.py` starten und wieder beenden, falls sie noch nicht existiert. Anschließend separat registrieren:

```powershell
.\.venv\Scripts\python.exe scripts/register_mcp.py --name signal-erp-demo --demo
```

Nur Lesezugriff registrieren:

```powershell
.\.venv\Scripts\python.exe scripts/register_mcp.py --name signal-erp-readonly --read-only
```

Der Server selbst registriert ohne `--allow-write` ausschließlich die neun Lesewerkzeuge. Ein Lesemodus ist damit serverseitig umgesetzt, unabhängig von Hinweisen an den Client. Der lokale Prozess hat technisch Dateizugriff auf seine konfigurierte SQLite-Datei; dies ist keine Betriebssystem-Sandbox.

Eine Verbindung entfernen:

```powershell
codex mcp remove signal-erp
```

## Manuelle STDIO-Einstellungen

Falls die CLI nicht im PATH ist, kann derselbe Server in einem lokalen Client eingerichtet werden:

- Name: `signal-erp`
- Transport: `STDIO`
- Programm: absoluter Pfad zur `.venv/Scripts/python.exe` dieses Projekts
- Argumente einzeln: `-X`, `utf8`, absoluter Pfad zu `mcp_server.py`, `--allow-write`
- Umgebungsvariable: `SIGNAL_ERP_TOKEN` mit dem MCP-Token
- Optional zusätzlich `--demo` für die separate Demo-Datenbank

Der manuelle Aufruf `python mcp_server.py --allow-write` wartet auf MCP-Nachrichten über stdin; er öffnet keine Webseite. stdout ist ausschließlich für das Protokoll reserviert. Diagnosemeldungen gehen nach stderr. Es wird weder ein OpenAI-API-Schlüssel noch der Flask-Sitzungsschlüssel zur Anmeldung benötigt.

## Werkzeuge

| Bereich | Werkzeuge |
| --- | --- |
| Lesen | `erp_info`, `erp_list`, `erp_get`, `erp_overview`, `erp_contract_history`, `erp_audit_log`, `erp_audit_trail`, `erp_cost_center_report`, `erp_planning` |
| Geschäftspartner | `erp_create_partner`, `erp_update_partner` |
| Produkte | `erp_create_product`, `erp_update_product` |
| Datenrechte | `erp_create_data_right`, `erp_update_data_right` |
| Verträge | `erp_create_contract`, `erp_update_contract`, `erp_bill_contract` |
| Belege und Zahlungen | `erp_create_document`, `erp_document_action`, `erp_add_payment` |
| Archivierung | `erp_set_active` für Partner, Produkte und Datenrechte |

Zusätzlich beschreibt die Ressource `erp://guide` Datenformate und Arbeitsabläufe. Der Server enthält 22 Werkzeuge bei Schreibzugriff und neun im Lesemodus.

`erp_list` und `erp_get` verwenden die Entitäten `partners`, `products`, `contracts`, `data_rights`, `documents`. Listen sind paginiert, höchstens 100 Datensätze pro Aufruf. Die Vertragshistorie ist separat paginiert. Vertragsrichtung: `sale` oder `purchase`.

## Schreibablauf und Formate

1. Bestehenden Datensatz mit `erp_get` lesen und dessen `etag` übernehmen.
2. Einen neuen Schreibauftrag mit einer neuen UUID als `request_id` ausführen. Bei Änderungen `expected_etag` angeben; Vertragsänderungen benötigen zusätzlich `change_reason`.
3. Aktualisierte Antwort prüfen. Wird ein Datensatz zwischen Lesen und Schreiben verändert, wird der Schreibaufruf abgelehnt und muss nach erneutem Lesen geprüft werden.
4. Bei einem unveränderten Wiederholungsversuch dieselbe `request_id` und dieselben Argumente verwenden. Dann wird das gespeicherte Ergebnis zurückgegeben, ohne nochmals zu buchen. Eine andere Nutzlast unter derselben ID wird abgewiesen.

Geldwerte in Eingaben sind **EUR-Dezimalstrings**, z. B. `"49.90"`. Mengen sind ebenfalls Strings mit höchstens drei Nachkommastellen. Ausgaben verwenden ganzzahlige Cent und `quantity_milli` für Tausendstel. Datumsformat: `YYYY-MM-DD`.

Updates sind **Patches**: nicht übergebene Felder bleiben erhalten. Ein explizites `null` entfernt optionale Datums-/Lieferanten-/Vertragszuordnungen; bei Pflichtfeldern wird es zurückgewiesen. Eine übergebene `lines`-Liste ersetzt sämtliche Vertragsposten. Beim Anlegen eines Vertrags werden nicht gesetzte Kost1/Kost2 vom Produkt übernommen; explizit leere Codes bleiben leer.

Beispiel für ein Werkzeugargument zum Anlegen eines Produkts:

```json
{
  "data": {
    "name": "Portfolio API",
    "kind": "software",
    "price": "49.90",
    "cost": "0",
    "vat": "19",
    "unit": "Zugang",
    "kost1": "SOFTWARE",
    "kost2": "API"
  },
  "request_id": "67cb8914-1aa6-4c27-a834-37f078085956"
}
```

Die Beispiel-UUID für eigene neue Aufträge ersetzen. Für Updates muss die tatsächliche, zuletzt gelesene etag eingesetzt werden.

## Adressen, Kontierung und Postenkonditionen

Geschäftspartner unterstützen `street`, `house_number`, `address_extra`, `postal_code`, `city`, `region`, `country_code` (zweistelliger ISO-Code) sowie `debtor_skr03`, `debtor_skr04`, `creditor_skr03`, `creditor_skr04`. Bei strukturierter Adresse sind Straße, Ort und Land erforderlich. `address` bleibt für bestehende Freitextadressen und ältere Clients verfügbar; strukturierte Felder bestimmen die formatierte Anschrift, sobald sie befüllt sind. Alte Anschriften werden nicht automatisch zerlegt.

Produkte unterstützen `revenue_skr03`, `revenue_skr04`, `expense_skr03`, `expense_skr04` und `account_rules`. Eine übergebene Regelliste ersetzt sämtliche Regeln; eine leere Liste entfernt sie. Bei Patches ohne `account_rules` bleiben die Regeln erhalten. Jede Regel enthält `chart` (`SKR03`/`SKR04`), `direction` (`sale`/`purchase`), `country_code` (leer = alle Länder), `tax_case`, `account`, `vat` als Prozent-Dezimalstring und optional `tax_code`. Der aktive Kontenrahmen wird in der Webapp unter Einstellungen gepflegt. Es gibt kein Werkzeug zum Ändern der Unternehmenseinstellungen.

Verträge und freie Belege akzeptieren `tax_case`: `standard`, `eu_b2b`, `eu_b2c`, `third_country`, `reverse_charge`, `exempt`. Der Steuerfall muss fachlich ausdrücklich gewählt werden. Die gespeicherten Belegpositionen enthalten Konto, Kontenrahmen, Steuersatz und Steuerschlüssel; das System erzeugt daraus noch keine Buchungssätze oder Steuermeldungen. Regeln und fachliche Grenzen: [ACCOUNTING.md](ACCOUNTING.md).

Vertragsposten akzeptieren zusätzlich `line_key`, `start_date`, `end_date` und `price_periods`. Beim Anlegen kann `line_key` entfallen; bei bestehenden Posten dessen gelesene Kennung beibehalten. Preiszeiträume verwenden `valid_from`, optional `valid_to` (einschließlich) und `price` als EUR-Dezimalstring. Überschneidungen werden abgewiesen. Der Grundpreis des Postens gilt außerhalb der Zeiträume. Beispiel für einen Posten:

```json
{
  "product_id": 1,
  "quantity": "1",
  "price": "310.00",
  "start_date": "2027-01-11",
  "end_date": "2027-01-25",
  "kost1": "SOFTWARE",
  "price_periods": [
    {"valid_from": "2027-01-15", "valid_to": "2027-01-20", "price": "620.00"}
  ]
}
```

Bei einem Vertrag mit Beginn 2027-01-01 und monatlichem Intervall ergeben diese Konditionen für Januar 210,00 EUR netto: 9 Tage zu 310/31 EUR und 6 Tage zu 620/31 EUR. Die Abrechnung erstellt dafür drei datierte Positionen mit `billing_days`, `period_days`, `service_start` und `service_end`. Geldbeträge werden je Position auf Cent gerundet. `period_net_cents` bezeichnet den vollen Periodenwert der heute aktiven Posten zum heute gültigen Preis; er ist keine Vorschau des zeitanteiligen Rechnungsbetrags.

Vertragsanhänge werden in der Webapp hochgeladen/heruntergeladen. `erp_get` und die Vertragshistorie liefern ihre Metadaten einschließlich Prüfsumme und zugehöriger Version, keine Dateiinhalte und keine lokalen Pfade. Ein Upload ändert Vertragsversion und etag.

Kündigungsfristen: `notice_days` ist der Zahlenwert, `notice_unit` die Einheit (`days`, `weeks`, `months`). `notice` in der Antwort nennt den geltenden Stichtag und ob er berechnet ist. `auto_renew` benötigt `end_date` und `renewal_months`; es wirkt in Fristen und Planung, nicht in der Abrechnung.

`erp_planning` liefert Monatssummen (`months`) und paginierte Planungszeilen (`items`) in Cent netto. Parameter: `start_date`, `end_date`, `direction`, `kost1`, `kost2`, `include_drafts`, `limit`, `offset`.

`erp_cost_center_report` liefert paginierte Gruppen mit `revenue_cents`, `cost_cents`, `margin_cents` und Positionsanzahl. Parameter: `start_date`, `end_date`, `group_by` (`kost1`, `kost2`, `both`), optionale exakte Filter `kost1`/`kost2` sowie `limit`/`offset`. Ein leerer Filtercode wählt nicht zugeordnete Positionen. Gesamtsummen beziehen sich auf alle gefilterten Gruppen; `items` ist paginiert. Ohne Datumsangaben gilt das laufende Jahr bis heute. Grundlage sind Belegdatum und festgeschriebene Rechnungen; dies ist keine periodengerechte Ergebnisrechnung.

Die Tabelle `mcp_requests` speichert erfolgreiche Aufträge und ihre Antworten zusammen mit der Buchung in derselben Transaktion. Die gespeicherte Antwort beschreibt den damaligen Stand; nach späteren Änderungen bei Bedarf mit `erp_get` aktualisieren. Diese Daten gehören zur SQLite-Sicherung. Bei einer Wiederherstellung eines älteren Backups ist auch der Schutz gegen Wiederholungen auf dessen Stand zurückgesetzt. Es erfolgt derzeit keine automatische Löschung dieser Einträge.

## Fachliche Regeln

- Belege werden zuerst als Entwurf angelegt. `issue` schreibt sie fest. `accepted`/`rejected` ändern einen Angebotsstatus, `convert` übernimmt ein angenommenes Angebot in einen Rechnungsentwurf. `void` ist nur die bestehende interne Stornomarkierung für unbezahlte freie Belege.
- `erp_bill_contract` übernimmt genau eine fällige Periode. Verkauf erzeugt eine festgeschriebene Rechnung; Einkauf einen Entwurf. Teilzeiträume und Preiswechsel werden nach Kalendertagen berechnet. Eine Periode ohne aktive Posten wird mit Historieneintrag übersprungen; die Antwort enthält dann `document: null`. Dessen Festschreibung verlangt `supplier_reference`.
- `erp_add_payment` erfasst eine bereits erfolgte Zahlung; es löst keinen Banktransfer aus. Überzahlungen werden abgewiesen. Erfasste Zahlungen sind im MVP nicht editierbar.
- Rechteprüfung, Archivstatus, Laufzeiten, Vertragsversionen und Kostenstellenübernahme entsprechen den Webfunktionen. Die bekannten MVP-Grenzen aus der README gelten weiter.
- MCP-Vertragsänderungen und -Abrechnungen tragen in der Historie den Akteur `Benutzer (MCP: Token-Name)`. Das allgemeine Protokoll enthält dieselbe Kennzeichnung und einen Eintrag zur Anfrage-ID.
- Der Zugriff ist auf die bereitgestellten ERP-Werkzeuge beschränkt. Es gibt kein frei ausführbares SQL, keinen allgemeinen Dateizugriff und kein Werkzeug zum Überschreiben der Historie oder zum dauerhaften Löschen von Belegen.

Beispielaufträge im verbundenen lokalen Client: „Zeige alle aktiven Einkaufsverträge“, „Lege das Produkt Portfolio API mit Kost1 SOFTWARE an“ oder „Ändere im Verkaufsvertrag VK-00003 die Kündigungsfrist auf 60 Tage und dokumentiere den Grund“.
