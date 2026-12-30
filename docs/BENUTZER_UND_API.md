# Benutzer, Tokens, REST-API und Audit-Log

## Rollen

| Rolle | Rechte |
| --- | --- |
| Lesen | Alles außer Verwaltung ansehen, Planung und CSV-Exporte |
| Schreiben | Zusätzlich Stammdaten, Verträge, Belege, Zahlungen und Anhänge bearbeiten |
| Administrator | Zusätzlich Einstellungen, Sicherung, Benutzer, alle Tokens und Audit-Log |

Der erste Administrator entsteht beim ersten Aufruf der Webseite direkt am ERP-Rechner. Alternativ auf der Kommandozeile:

```powershell
.\.venv\Scripts\python.exe -m flask --app app create-user NAME --role admin
.\.venv\Scripts\python.exe -m flask --app app reset-password NAME
```

Passwörter haben mindestens 10 Zeichen und werden nur als Hash gespeichert. Ein neues Passwort oder die Deaktivierung beendet alle Sitzungen des Benutzers. Nach 10 Fehlversuchen von einer IP-Adresse ist die Anmeldung dort für bis zu 15 Minuten gesperrt. Benutzer werden deaktiviert statt gelöscht. Der letzte aktive Administrator ist geschützt.

## Tokens

Jeder Benutzer legt Tokens unter **Mein Konto** an, Administratoren zusätzlich für andere unter **Benutzer & Tokens**. Ein Token gehört zu einem Benutzer, gilt entweder für die REST-API oder für MCP und hat nie mehr Rechte als sein Benutzer. Es wird nur einmal angezeigt; gespeichert ist eine Prüfsumme. Ablaufdatum und sofortiger Widerruf sind möglich. MCP-Einrichtung: [MCP.md](MCP.md).

## REST-API

Basisadresse `http://127.0.0.1:5000/api/v1`, Format JSON, Anmeldung mit `Authorization: Bearer <Token>`. Felder und Formate entsprechen den MCP-Werkzeugen: Eingaben als EUR-Dezimalstrings, Ausgaben in Cent.

| Aufruf | Zweck |
| --- | --- |
| `GET /me` | Benutzer und Rolle des Tokens |
| `GET /{art}` | Liste; `q`, `limit` (max. 100), `offset`, je nach Art `direction`, `status`, `kind`, `active` |
| `GET /{art}/{id}` | Datensatz mit `etag` |
| `POST /{art}` | Anlegen |
| `PATCH /{art}/{id}` | Nur übergebene Felder ändern, nicht für Belege; Verträge benötigen `change_reason` |
| `POST /{art}/{id}/active` | `{"active": false}` archiviert Partner, Produkte, Datenrechte |
| `POST /documents/{id}/actions` | `{"action": "issue"}`, auch `accepted`, `rejected`, `convert`, `void` |
| `POST /documents/{id}/payments` | `amount`, `payment_date`, `reference` |
| `POST /contracts/{id}/bill` | Nächste fällige Periode übernehmen |
| `GET /planning` | `start_date`, `end_date`, `direction`, `kost1`, `kost2`, `include_drafts=true` |
| `GET /reports/cost-centers` | `start_date`, `end_date`, `group_by`, `kost1`, `kost2` |
| `GET /audit` | Nur Administrator; `resource`, `resource_id`, `action`, `source`, `q`, `start_date`, `end_date` |

`{art}` ist `partners`, `products`, `contracts`, `data_rights` oder `documents`.

- Änderungen an bestehenden Datensätzen verlangen die gelesene `etag` im Header `If-Match`. Hat sich der Datensatz geändert, antwortet die API mit 409.
- `Idempotency-Key` mit einer UUID schützt vor doppelter Ausführung: Eine unveränderte Wiederholung liefert das erste Ergebnis.
- Fehler haben die Form `{"error": {"code": "...", "message": "..."}}` mit Status 400, 401, 403, 404, 409 oder 422.

```powershell
$h = @{ Authorization = "Bearer $env:ERP_API_TOKEN" }
$p = Invoke-RestMethod http://127.0.0.1:5000/api/v1/partners/1 -Headers $h
$h['If-Match'] = $p.etag
Invoke-RestMethod http://127.0.0.1:5000/api/v1/partners/1 -Method Patch -Headers $h -ContentType 'application/json' -Body '{"phone":"030 123"}'
```

## Audit-Log

Unter **Audit-Log** (nur Administrator) steht jede Datenänderung mit Vorher- und Nachher-Werten, Zeitpunkt (UTC), Benutzer, Token, Quelle (Web, API, MCP, Kommandozeile), IP-Adresse und Anfrage-ID. Dazu kommen An- und Abmeldungen, Fehlversuche, verweigerte Zugriffe und heruntergeladene Sicherungen. Filter, Suche und CSV-Export sind vorhanden.

Die Einträge entstehen in derselben Transaktion wie die Änderung: Wird sie zurückgerollt, entsteht auch kein Eintrag. Das Log liegt in der SQLite-Datei und ist in jeder Sicherung enthalten. Passwörter, Tokens und Dateiinhalte werden nicht protokolliert.

Grenzen: Über das ERP lassen sich Einträge weder ändern noch löschen. Wer die SQLite-Datei selbst bearbeiten kann, kann das umgehen; solche Änderungen erscheinen auch nicht im Log. Änderungen vor Einführung des Logs fehlen. Es ersetzt keine GoBD-Archivierung. Einträge werden nicht automatisch gelöscht; Aufbewahrung der personenbezogenen Angaben (Name, IP) bitte festlegen. Reine Lesezugriffe werden nicht protokolliert.

## Zugriff von anderen Rechnern

Standardmäßig ist das ERP nur auf dem eigenen Rechner erreichbar. Für mehrere Arbeitsplätze einen Reverse-Proxy mit HTTPS davorsetzen, sonst gehen Passwörter und Tokens unverschlüsselt durchs Netz.

| Umgebungsvariable | Bedeutung |
| --- | --- |
| `SIGNAL_ERP_HTTPS=1` | Sitzungscookie nur über HTTPS senden (mit Proxy setzen) |
| `SIGNAL_ERP_HOST` | Bind-Adresse, Standard `127.0.0.1`; nur ändern, wenn der Proxy auf einem anderen Rechner läuft |
| `SIGNAL_ERP_PORT` | Port, Standard `5000` |

Vor der Freigabe zuerst den Administrator anlegen. Hinter einem Proxy zeigt das Audit-Log dessen IP-Adresse, und die Anmeldesperre gilt für alle gemeinsam. Der enthaltene Flask-Server ist für kleine interne Nutzung gedacht, kein Produktivserver.
