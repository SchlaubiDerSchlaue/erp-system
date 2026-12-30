"""Opt-in demo data. Never overwrite an existing business database."""
from datetime import date, timedelta
import click
from werkzeug.datastructures import MultiDict
from . import get_db
from .domain import create_document, issue_document, log
from .contracts import save_contract, bill_contract


def seed():
    db = get_db()
    if any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in ('partners','products','documents','subscriptions','contracts','data_rights','audit_log')) or db.execute('SELECT name FROM company WHERE id=1').fetchone()[0]:
        raise click.ClickException('Die Datenbank enthält bereits Daten. Beispieldaten werden nur in eine leere Datenbank eingefügt.')
    today = date.today()
    with db:
        db.execute("UPDATE company SET name='Signalwerk GmbH · DEMO',address='Musterstraße 12\n10115 Berlin',email='team@example.test',invoice_note='Beispieldaten – keine echten Geschäftsvorgänge.' WHERE id=1")
        db.executemany('INSERT INTO partners(name,role,address,email) VALUES (?,?,?,?)', [
            ('Nordstern Asset Management · DEMO','customer','Hafenstraße 8\n20457 Hamburg','office@nordstern.example.test'),
            ('Rhein Digital GmbH · DEMO','customer','Medienallee 24\n50667 Köln','einkauf@rhein.example.test'),
            ('MarketSource Europe · DEMO','supplier','Börsenplatz 3\n60313 Frankfurt','billing@marketsource.example.test')])
        db.executemany('INSERT INTO products(name,kind,price_cents,cost_cents,unit,source,supplier_id,rights,redistribution,license_end) VALUES (?,?,?,?,?,?,?,?,?,?)',[
            ('Portfolio Analytics Cloud','software',49000,0,'Zugang / Monat','own',None,'SaaS-Nutzung gemäß Vertrag',0,None),
            ('Equity Reference API','data',79000,22000,'Datenfeed / Monat','purchased',3,'DEMO: Weiterverkauf im EWR; professionelle Kunden; keine öffentliche Verteilung.',1,(today+timedelta(days=365)).isoformat()),
            ('Historical Prices EOD','data',125000,0,'Datensatz','own',None,'Eigene Erzeugung; historische Tageskurse',1,None),
            ('Softwareentwicklung','service',12000,0,'Stunde','own',None,'Projektleistung gemäß Angebot',0,None),
            ('Corporate Actions Feed','data',35000,15000,'Datenfeed / Monat','purchased',3,'DEMO: Lizenzverlängerung prüfen',1,(today+timedelta(days=18)).isoformat())])
        db.execute("UPDATE products SET kost1='DATEN',kost2='API' WHERE kind='data'")
        db.execute("UPDATE products SET kost1='SOFTWARE',kost2='CLOUD' WHERE kind='software'")
        db.execute("INSERT INTO data_rights(product_id,supplier_id,name,end_date,redistribution,scope) SELECT id,supplier_id,'Lizenz: '||name,license_end,redistribution,rights FROM products WHERE kind='data'")
        def document(kind,partner,product,price,quantity='1',offset=0):
            issue = (today+timedelta(days=offset)).isoformat()
            due = (today+timedelta(days=offset+14)).isoformat()
            return create_document(MultiDict(dict(kind=kind,partner_id=str(partner),product_id=str(product),price=price,quantity=quantity,issue_date=issue,due_date=due,reference='DEMO',notes='Beispielbeleg')))
        first = document('invoice',1,3,'1250',offset=-25)
        issue_document(first)
        db.execute('INSERT INTO payments(document_id,amount_cents,payment_date,reference) VALUES (?,?,?,?)',(first,50000,today.isoformat(),'DEMO Teilzahlung'))
        quote = document('quote',2,4,'120','40')
        issue_document(quote)
        purchase = document('purchase',3,2,'220')
        issue_document(purchase)
        document('invoice',2,1,'490')
        first_contract = save_contract(MultiDict(dict(direction='sale',title='Portfolio-Plattform',partner_id='1',status='active',start_date=today.isoformat(),product_id='1',quantity='1',price='490',interval_months='1',notice_days='30',renewal_months='12')))
        save_contract(MultiDict(dict(direction='sale',title='Referenzdatenversorgung',partner_id='2',status='active',start_date=today.isoformat(),product_id='2',quantity='1',price='790',interval_months='1',notice_days='30',renewal_months='12',notice_deadline=(today+timedelta(days=20)).isoformat())))
        purchase_contract = save_contract(MultiDict(dict(direction='purchase',title='Einkauf Referenzdaten',partner_id='3',status='active',start_date=today.isoformat(),product_id='2',quantity='1',price='220',interval_months='1',notice_days='60',renewal_months='12')))
        db.execute('UPDATE data_rights SET purchase_contract_id=? WHERE product_id=2',(purchase_contract,))
        bill_contract(first_contract,1)
        log('Demodaten angelegt','Alle Geschäftsvorgänge sind fiktiv.')
