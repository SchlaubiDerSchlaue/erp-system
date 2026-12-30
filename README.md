# Signal ERP – MVP

Lokales ERP für Softwareentwicklung und den Handel mit Börsen- und Wertpapierdaten. Python 3.12+, Flask, Jinja und SQLite; deutsche Oberfläche, EUR, mehrere Benutzer mit den Rollen Lesen, Schreiben und Administrator.

Eine lokale **MCP-Anbindung mit Lese- und Schreibwerkzeugen für Codex / ChatGPT Desktop** ist enthalten. Einrichtung, Werkzeuge und Beispiele stehen in [docs/MCP.md](docs/MCP.md).

## Start

```powershell
.\.venv\Scripts\python.exe app.py
```

**http://127.0.0.1:5000** öffnen. Mit `Strg+C` beenden. Nach Codeänderungen den laufenden Server neu starten. Die Anwendung bindet ausschließlich an `127.0.0.1`.

Beim ersten Aufruf legst du den ersten Administrator an. Benutzer, Tokens, REST-API, Audit-Log und Netzwerkbetrieb: [docs/BENUTZER_UND_API.md](docs/BENUTZER_UND_API.md).

Separate Demo mit fiktiven Kunden, Produkten, Datenrechten und Verträgen:

```powershell
.\.venv\Scripts\python.exe demo_app.py
```

Die Demo läuft auf **http://127.0.0.1:5001** und verwendet `instance/demo.sqlite3`. Eure Arbeitsdaten liegen separat in `instance/erp.sqlite3`. Weitere Starts behalten den jeweiligen Datenbestand bei. Auch die Demo verlangt beim ersten Start einen eigenen Administrator. Bereits bestehende Demo-Abonnements werden ebenfalls migriert; neu erzeugte Demos enthalten zusätzlich einen Einkaufsvertrag.

Frische Installation:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe app.py
```

`requirements.txt` enthält die direkten Flask- und MCP-Abhängigkeiten, `requirements.lock.txt` die geprüften Versionen. Alternativ kann `start.ps1` Einrichtung und Start übernehmen, sofern lokale PowerShell-Skripte erlaubt sind.

## Struktur und erster Ablauf

1. **Einstellungen:** Unternehmen, Anschrift, Steuerangaben, Zahlungsziel, Bankverbindung und aktiven Kontenrahmen **SKR03 / SKR04** hinterlegen.
2. **Geschäftspartner:** Kunden, Lieferanten oder beides mit Straße, Hausnummer, Adresszusatz, Postleitzahl, Ort, Region und Land (ISO-Code) anlegen. Debitoren-/Kreditorenkonten können für beide Kontenrahmen gepflegt werden.
3. **Produkte:** Software, Daten und Dienstleistungen mit Standardpreisen, Steuersatz, Einheit, Herkunft und optionalen Kostenstellencodes **Kost1 / Kost2** erfassen.
4. **Einkaufsverträge:** Lieferant, Laufzeit und mehrere Produktposten mit vereinbarten Einkaufspreisen erfassen.
5. **Datenrechte:** Datenprodukt, Rechtegeber, optional passenden Einkaufsvertrag, Gültigkeit, Weiterverkaufserlaubnis und Nutzungsumfang hinterlegen. Ein Produkt kann mehrere Rechte haben.
6. **Verkaufsverträge:** Kunde, Laufzeit und mehrere Produktposten mit vereinbarten Verkaufspreisen erfassen.
7. **Belege:** Angebote, Ausgangs- und Eingangsrechnungen erstellen, prüfen, festschreiben, drucken und Zahlungen erfassen. Angenommene Angebote lassen sich in Rechnungsentwürfe übernehmen.

Die Struktur ist **Vertrag → mehrere Vertragsposten → jeweils ein Produkt**. Dasselbe Produkt kann in vielen Verträgen oder mehrfach mit unterschiedlichen Konditionen vorkommen. Mengen, Preise, Steuersatz, Bezeichnung, Einheit und Kostenstellen liegen zusätzlich als vereinbarter Stand am Posten. Spätere Produktänderungen ändern bestehende Vertragsposten und festgeschriebene Belege nicht.

## Verträge, Termine und Historie

Verkaufs- und Einkaufsverträge verwenden dasselbe Datenmodell mit unterschiedlicher Richtung und eigenem Menü. Der Vertragskopf enthält:

- Nummer, Titel, Geschäftspartner und Status: Entwurf, aktiv, pausiert oder beendet.
- Unterzeichnungsdatum, Beginn und optionales Ende.
- Kündigungsfrist in Tagen, Wochen oder Monaten und optional einen abweichenden Kündigungsstichtag.
- Datum der erklärten/eingegangenen Kündigung und ihr wirksames Ende.
- Vereinbarte Verlängerung in Monaten (manuell oder automatisch), Abrechnungsintervall und nächste Periode.

Der Kündigungsstichtag wird aus Vertragsende und Frist berechnet (30.06. minus 3 Monate = 31.03.); ein abweichend eingetragener Stichtag hat Vorrang. Vereinbarte Sonderregeln, Zugangsfristen und Feiertage prüft das System nicht. Bei automatischer Verlängerung laufen Fristen und Planung weiter. **Abgerechnet wird nur bis zum eingetragenen Vertragsende**; es ist nach einer Verlängerung fortzuschreiben. Dashboard und Vertragsansicht weisen darauf hin. Bei Status „Aktiv“ endet die Abrechnung am früheren Datum aus Vertragsende und wirksamem Kündigungsende. „Beendet“ stoppt die weitere Abrechnung sofort. Eine Pause erlässt keine ausstehenden Perioden und verschiebt keine Termine.

Jede Vertragsänderung benötigt einen Grund und speichert einen vollständigen Historienstand mit Kopf, Posten, Versionsnummer, Zeitpunkt (UTC) und angemeldetem Benutzer. Alte Stände sind in der Vertragsansicht aufklappbar und über die Oberfläche nicht editierbar. Auch Periodenübernahmen werden historisiert. Die Historie ist kein manipulationssicheres externes Archiv.

Posten haben einen eigenen optionalen Beginn und ein Ende sowie datierte Preisgültigkeiten. Leere Postendaten übernehmen die Vertragslaufzeit. Ein Grundpreis gilt außerhalb ausdrücklich erfasster Preiszeiträume; Preiszeiträume dürfen sich nicht überschneiden. Alle Posten teilen weiterhin das Abrechnungsintervall: einmalig, monatlich, quartalsweise oder jährlich.

**Zeitanteilige Abrechnung nach Kalendertagen:** Menge × Periodenpreis × aktive Tage / Tage der vollständigen Vertragsperiode. Perioden beginnen am Vertragsbeginn und seinen Intervall-Folgeterminen. Bei Monatsanfang entspricht dies Kalendermonaten; bei Beginn am 15. läuft die Monatsperiode vom 15. bis zum 14. des Folgemonats. Ein vorzeitiges Vertragsende verkürzt den Zähler, nicht den Nenner. Preiswechsel teilen eine Position in datierte Belegpositionen; jede wird auf Cent gerundet. Bei einmaliger Abrechnung ist der vereinbarte Preis der Gesamtpreis über die endliche Vertragslaufzeit; ohne Ende gilt nur der Beginn-Tag. Eine Periode ohne aktive Posten wird mit Historieneintrag übersprungen und erzeugt keinen Beleg. Jeder Aufruf übernimmt oder überspringt genau eine Periode.

**Listen und Export:** Die Vertragsliste filtert nach Status und Kündigungsstichtag (verstrichen, 30/60/90 Tage, Laufzeit abgelaufen), ist sortierbar und exportiert Verträge oder Posten mit den gewählten Filtern als CSV.

**Planung:** Unter **Planung** stehen erwartete Erlöse und Kosten je Monat für bis zu 120 Monate, mit Filter nach Art und Kostenstelle und CSV-Export. Beträge folgen denselben Regeln wie die Abrechnung und stehen im Monat, in dem die Abrechnungsperiode beginnt. Aktive und pausierte Verträge zählen, Entwürfe auf Wunsch.

**Vertragsanhänge:** Dateien bis 10 MiB (PDF, Office, Text, EML, Bilder) direkt am Vertrag hochladen und herunterladen. Jeder Upload erzeugt einen Historienstand mit Dateiname, Beschreibung, SHA-256-Prüfsumme und Akteur. Dateien werden unveränderlich in SQLite gespeichert; eine neue Fassung wird als weiterer Anhang hochgeladen. Frühere Historienstände zeigen die damals vorhandenen Anhänge. Anhänge sind in der Datenbanksicherung enthalten.

Verkaufsperioden erzeugen manuell ausgelöst eine festgeschriebene Rechnung. Einkaufsperioden erzeugen einen **zu prüfenden Eingangsrechnungsentwurf**. Dessen Festschreibung verlangt die tatsächliche Lieferanten-Rechnungsnummer. Preise und Termine sind zunächst Vertragswerte; ein vollständiger Rechnungsabgleich und die Bearbeitung abweichender Lieferantenrechnungen sind noch nicht enthalten.

Vertragsbelege speichern Vertrags-ID und verwendete Version. Kost1/Kost2 werden in Belegpositionen übernommen und intern angezeigt, nicht auf dem Kundenausdruck. Einmalige Verträge werden nur einmal übernommen. Ein eindeutiger Periodenschlüssel, eine gesperrte Schreibtransaktion und die Versionsprüfung verhindern doppelte Perioden und wiederholte Klicks aus einem veralteten Formular.

Nach der ersten Übernahme bleiben Partner, Beginn und Intervall fest. Preise und Posten können mit Historie für kommende Perioden geändert werden. Ein Ende vor einem bereits übernommenen Leistungsende wird abgewiesen. Vertragsbelege können nicht einfach gelöscht oder intern storniert werden; eine vollständige Korrektur über Gutschriften ist eine spätere Erweiterung.

## Datenrechte

Datenrechte sind eigenständige Datensätze und ein separater Menüpunkt. Produkt, Lieferant und optionaler Einkaufsvertrag müssen zueinander passen. Für den Verkauf eingekaufter Daten muss **mindestens ein aktives Recht** die ganze Leistungsperiode abdecken und den Weiterverkauf erlauben. Beginn und Ende dürfen offen sein. Abgelaufene Rechte und anstehende Kündigungsstichtage erscheinen im Dashboard.

Mehrere Rechte werden derzeit als alternative Berechtigungen betrachtet. Zusammengesetzte Datenprodukte, die gleichzeitig mehrere Quellrechte benötigen, werden noch nicht als Abhängigkeitsmodell geprüft. Regionen, Endkundenarten, Börsenauflagen und andere Freitextbedingungen werden dokumentiert, aber nicht automatisch ausgewertet. Vertragsverknüpfung und Rechtegültigkeit sind eigene Angaben; aus einem Einkaufsvertrag entstehen keine automatisch erteilten Rechte.

## Weitere Grundfunktionen

- Kunden/Lieferanten und Produkte bearbeiten oder archivieren; vorhandene Bezüge bleiben erhalten.
- Angebote und Rechnungen mit mehreren Positionen, Mengen bis drei und Preise bis zwei Nachkommastellen. Decimal-Berechnung und ganzzahlige Cent; kaufmännische Rundung der Positionsnettos und der Steuer je Steuersatzgruppe.
- Nummernkreise `AN`, `RE`, `ER` je Belegjahr. Die Partneranschrift wird zusammen mit der Kontierung schon beim Erzeugen gespeichert; die Firmenanschrift wird beim Festschreiben eingefroren.
- Zahlungen, Teilzahlungen, Überfälligkeit und Überzahlungsschutz. Erfasste Zahlungen sind im MVP nicht nachträglich editierbar.
- Browser-Druck/PDF, CSV-Export aller Belegköpfe, lokale SQLite-Sicherung und Änderungsprotokoll.
- Dashboard mit fakturierten Netto-Beträgen, offenen Forderungen/Verbindlichkeiten und monatlich normalisiertem wiederkehrendem Verkaufsvertragswert. Keine Gewinnrechnung.
- CSRF-Schutz, serverseitige Validierung, parametrisierte SQL-Abfragen und atomare Schreibtransaktionen.

## Kontierung und Kostenstellen

Beide Kontenrahmen können parallel gepflegt werden. **Einstellungen → Aktiver Kontenrahmen** bestimmt die Auswahl für neue Belege. Am Produkt stehen je Kontenrahmen Erlös- und Aufwandskonten; beim Geschäftspartner stehen Debitoren- und Kreditorenkonten. Zusätzlich können Produkte Regeln für Kontenrahmen, Verkauf/Einkauf, Partnerland und ausdrücklich gewählten Steuerfall enthalten. Die Regel legt Konto, Steuerschlüssel und Steuersatz fest; konkrete Länder haben Vorrang vor einer Regel für alle Länder. Ohne Standardregel gelten Produktsteuersatz und Standardkonto. Abweichende Steuerfälle benötigen Partnerland und eine passende Regel. Es werden keine ungeprüften Standardkonten vorbelegt.

Der Steuerfall wird am Vertrag bzw. freien Beleg ausgewählt. **Land allein reicht nicht:** Leistungsart, unternehmerischer oder privater Leistungsbezug und Leistungsort sind unter anderem relevant. Das MVP entscheidet den Steuerfall nicht automatisch, prüft keine USt-IdNr. und erstellt keine OSS-, Reverse-Charge- oder Umsatzsteuerbuchungen. Steuerschlüssel dienen als gespeicherte Kontierungsvorgabe. Grundlage für das Datenmodell: [§ 3a UStG](https://www.gesetze-im-internet.de/ustg_1980/__3a.html). Konto, Kontenrahmen, Personenkonto, Steuersatz und Schlüssel werden beim Erzeugen des Belegs gespeichert. Bestehende Belege ändern sich durch einen Kontenrahmenwechsel nicht. Details und Grenzen: [docs/ACCOUNTING.md](docs/ACCOUNTING.md).

Unter **Kostenstellen** gibt es eine Auswertung nach Kost1, Kost2 oder beiden: Zeitraum nach Belegdatum, exakte Kostenstellenfilter, Nettoerlöse, Nettoeinkauf und Differenz, inklusive CSV-Download. Sie verwendet die gespeicherten Positionen festgeschriebener Ausgangs- und Eingangsrechnungen einschließlich Tagesanteilen. Entwürfe, Angebote und interne Stornierungen zählen nicht. Leere Codes erscheinen als „Nicht zugeordnet“. Es handelt sich um fakturierte Werte und keine periodengerechte Gewinnrechnung oder verursachungsgerechte Kostenverteilung.

## Migration und Sicherung

Die bisherige MVP-Datenbank wird beim Start automatisch auf Schema-Version 4 aktualisiert. Vor der Migration einer bestehenden Arbeits- oder Demo-Datenbank entsteht eine konsistente Sicherung unter **`instance/backups/vor-migration-*.sqlite3`**. Bestehende Freitextadressen werden erhalten und können im Partnerformular in die einzelnen Felder übertragen werden; es wird keine Anschrift oder Länderzuordnung geraten. Bereits erzeugte Belegbeträge, Adress-Snapshots und Historieneinträge bleiben erhalten. Neue Abrechnungen verwenden die Kalendertagsberechnung.

Bestehende Abonnements werden jeweils als Verkaufsvertrag mit einem Posten und initialer Historie übernommen. Vorhandene Abrechnungen bleiben verknüpft. Bisherige Produkt-Datenrechte werden in eigenständige Datenrechte kopiert. Alte Tabellen/Felder bleiben intern für Referenzen erhalten; die alten `/subscriptions`-Leselinks leiten zu Verkaufsverträgen weiter. Alte Schreibendpunkte sind nicht mehr verfügbar. Wiederholte Starts erzeugen keine Duplikate.

Unter **Einstellungen → SQLite-Sicherung herunterladen** wird eine konsistente Sicherung über die SQLite-Backup-API erstellt. `instance/secret.key` enthält den lokalen Sitzungsschlüssel. Die ganze `instance/` ist von Git ausgeschlossen; Sicherungen enthalten Geschäftsdaten und müssen geschützt aufbewahrt werden.

Wiederherstellung: Anwendung stoppen, vorhandene Datenbank und etwaige `-wal`/`-shm`-Dateien gemeinsam separat sichern, die Sicherung als `instance/erp.sqlite3` einsetzen und neu starten. Kein Restore über die Oberfläche.

## Prüfung

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Die Tests nutzen temporäre Datenbanken. Sie prüfen unter anderem Vertragsversionen, mehrere Posten, Kostenstellen, Einkaufsbelege, Kündigung, Einmalabrechnung, Datenrechte, Altbestandsmigration und die bisherigen Rechnungsfunktionen.

## Sinnvolle nächste Erweiterungen

1. **Abrechnungstakt je Posten:** Monatliche und jährliche Leistungen im selben Vertragskopf kombinieren.
2. **Steuer- und Buchhaltungsintegration:** Freigegebene Steuerfindung, geprüfte Kontenvorlagen, Buchungssätze und DATEV-Export.
3. **Datenquellen und abgeleitete Produkte:** Herkunftskette mit allen erforderlichen Quellrechten sowie Abhängigkeiten zwischen Einkaufs- und Verkaufsverträgen.
4. **Rechteumfang strukturieren:** Region, Kundengruppe, Echtzeit/EOD, Redistribution, API/Download und Nutzer-/Abruflimits als prüfbare Felder.
5. **Deckungsbeitrag nach Produkt und Kost1/Kost2:** Einkaufs- und Verkaufswerte sinnvoll zuordnen; ergänzend CSV-Export auf Positionsebene.
6. **Vertragsfristen-Workflow:** Zuständigkeit, Wiedervorlage und E-Mail-Erinnerungen für Kündigungen und Verlängerungen.

## MVP-Grenzen

Kein Produktivserver, keine Zwei-Faktor-Anmeldung, keine Rechte je Datensatz, keine E-Rechnungen, DATEV-Anbindung, GoBD-Archivierung, Gutschriften, Bankanbindung oder zugesicherte rechtliche Konformität. Der Belegdruck erstellt ein Browser-PDF, keine strukturierte E-Rechnung. Keine Lagerverwaltung, Projektzeiterfassung oder technische Auslieferung der eigentlichen Börsendaten. Für den produktiven Rechnungs- und Netzwerkbetrieb sind die benötigten fachlichen, steuerlichen und technischen Prozesse gesondert umzusetzen.
