# Kontenrahmen, Steuerfälle und Kostenstellen

## Wo gehören Konten hin?

| Zuordnung | Stelle im ERP |
| --- | --- |
| Aktiver Kontenrahmen | Unternehmen / Einstellungen: SKR03 oder SKR04 |
| Erlös- und Aufwandskonto | Produkt: getrennte Vorgaben für beide Kontenrahmen |
| Debitor und Kreditor | Geschäftspartner: getrennte Vorgaben für beide Kontenrahmen |
| Abweichende Kontierung und Steuersatz | Produktregel: Kontenrahmen + Richtung + Land + gewählter Steuerfall |
| Kost1 / Kost2 | Produktvorschlag → Vertragsposten → gespeicherte Belegposition |
| Endgültige Zuordnung dieses Vorgangs | Gespeicherter Belegkopf und seine Positionen |

Beide Kontenrahmen können gleichzeitig am Produkt und Partner gepflegt werden. Die aktive Auswahl beim Unternehmen gilt für neu erzeugte Belege. Ein Wechsel rechnet bestehende Belege nicht um. Kontonummern werden als Text gespeichert, damit führende Nullen erhalten bleiben. Das MVP prüft das Format, nicht die fachliche Bedeutung oder die Existenz des Kontos in einer Kontenrahmenversion. Es enthält keinen vollständigen Kontenplan. Standardkonten und Regeln sind zunächst leer.

## Regelauflösung

1. Der Benutzer wählt den fachlich geprüften Steuerfall am Vertrag oder freien Beleg: Standard/Inland, EU-B2B, EU-B2C/OSS, Drittland, Reverse-Charge-Einkauf oder Steuerbefreiung.
2. Für jedes Produkt werden Regeln des aktiven Kontenrahmens, der Richtung und dieses Steuerfalls gesucht.
3. Eine Regel für das konkrete Partnerland hat Vorrang vor einer Regel mit leerem Land („alle Länder“). Regeln mit derselben Kombination sind nicht erlaubt.
4. Die gefundene Regel liefert Konto, Steuersatz und internen Steuerschlüssel. Ohne Regel im Standardfall gelten Produktvorgaben; ohne Erlös-/Aufwandskonto bleibt die Kontenzuordnung sichtbar leer. Abweichende Steuerfälle erfordern ein strukturiertes Partnerland und eine passende Regel.
5. Die Auswahl und die zugehörige Partneranschrift werden schon beim Erzeugen auf dem Beleg gespeichert. Partneränderungen zwischen Entwurf und Festschreibung ändern diese steuerliche Grundlage nicht. Angenommene Angebote geben diesen Stand an den Rechnungsentwurf weiter. Bei Vertragsabrechnungen gilt ohne Standardregel die vereinbarte Steuersatzvorgabe des Postens. Spätere Änderungen am Produkt oder an Regeln verändern bestehende Belege nicht.

Steuerschlüssel sind frei gepflegte interne Codes; daraus entstehen noch keine Buchungssätze. Regeln haben derzeit keine zeitliche Gültigkeit: Eine Regeländerung betrifft den nächsten neu erzeugten Beleg, auch wenn dessen Leistungszeitraum in der Vergangenheit liegt. Änderungen im Steuerrecht müssen für solche Abrechnungen vorab fachlich berücksichtigt werden. Für Preisänderungen gibt es dagegen datierte Preisgültigkeiten am Vertragsposten.

## Warum Produkt und Land allein nicht ausreichen

Bei sonstigen Leistungen unterscheiden die gesetzlichen Ortsregeln unter anderem nach Art der Leistung und dem unternehmerischen oder privaten Leistungsbezug des Empfängers. Für elektronische Leistungen an Privatkunden gelten besondere Ortsregeln und Voraussetzungen. Deshalb sind Softwareentwicklung, elektronisch erbrachte Softwareleistungen und Datenüberlassung fachlich einzuordnen; eine ausländische Adresse führt nicht automatisch zu 0 % Umsatzsteuer. Siehe [§ 3a UStG, insbesondere Absätze 2, 4 und 5](https://www.gesetze-im-internet.de/ustg_1980/__3a.html).

Das MVP speichert die bewusste Auswahl, ermittelt sie nicht automatisch. USt-IdNr.-Prüfung, Nachweise zum Kundenstatus/Leistungsort, Schwellenwerte, Steuerkonten, Vorsteuerabzug und Reverse-Charge-Gegenbuchungen, Meldungen sowie gesetzlich notwendige Rechnungshinweise sind nicht automatisiert. Erforderliche Hinweise können im Belegtext erfasst werden. Die Auswahl „Reverse Charge Einkauf“ reduziert lediglich den auf dem Lieferantenbeleg angesetzten Steuersatz gemäß der gepflegten Regel; sie berechnet keine eigene Steuerschuld und keinen Vorsteueranspruch.

Für einen späteren Ausbau empfiehlt sich eine freigegebene Steuerregelverwaltung mit zeitlicher Gültigkeit und Kunden-/Leistungsklassifikation. Wiederverwendbare Buchungsgruppen können anschließend die gleichen Kontierungsregeln mehrerer Produkte bündeln.

## Kostenstellenauswertung

Die Auswertung verwendet das Belegdatum und ausschließlich festgeschriebene Rechnungen (`issued`), unabhängig von Zahlungen. Die gespeicherten Nettowerte inklusive Tagesanteilen werden nach Kost1, Kost2 oder beiden gruppiert. Einkaufswerte ergeben sich aus erfassten Eingangsrechnungen; ein Produkt-Einkaufspreis allein erzeugt keine Kostenbuchung. Leere Codes werden explizit ausgewiesen.

Die Differenz ist keine periodengerechte Gewinnermittlung und kein automatisch berechneter Produktdeckungsbeitrag. Insbesondere werden jährliche Einkaufsrechnungen nicht auf Monate verteilt. CSV und MCP verwenden dieselbe Berechnung wie die Oberfläche.
