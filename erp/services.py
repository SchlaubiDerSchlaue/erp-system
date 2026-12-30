"""Shared writes for the web UI and MCP; callers own the transaction."""
from datetime import date, timedelta
from . import get_db
from .domain import NotFound, company, document_totals, iso_date, issue_document, log, number, required


def fetch(table, item_id):
    if table not in ('partners','products','data_rights','documents','contracts'):
        raise ValueError('Unbekannter Datensatztyp.')
    row = get_db().execute(f'SELECT * FROM {table} WHERE id=?',(item_id,)).fetchone()
    if row is None:
        raise NotFound('Der Datensatz wurde nicht gefunden.')
    return row


def save_partner(f, item_id=None):
    from .accounting import ADDRESS_FIELDS, PARTNER_ACCOUNTS, country, account_code
    if item_id:
        fetch('partners',item_id)
    role = f.get('role')
    if role not in ('customer','supplier','both'):
        raise ValueError('Bitte eine gültige Rolle wählen.')
    previous = dict(fetch('partners',item_id)) if item_id else {}
    address = {key:f.get(key,previous.get(key,'')).strip() for key in ADDRESS_FIELDS}
    address['country_code'] = country(address['country_code'])
    if any(address.values()):
        for key,label in [('street','Straße'),('city','Ort'),('country_code','Land')]:
            required(address[key],label)
        formatted = '\n'.join(value for value in (' '.join(v for v in (address['street'],address['house_number']) if v),
                               address['address_extra'],' '.join(v for v in (address['postal_code'],address['city']) if v),
                               address['region'],address['country_code']) if value)
    else:
        formatted = required(f.get('address',previous.get('address')),'Anschrift')
    values = (required(f.get('name'),'Name'),role,formatted,f.get('email','').strip(),f.get('phone','').strip(),f.get('vat_id','').strip(),f.get('notes','').strip())
    db = get_db()
    if item_id:
        db.execute('UPDATE partners SET name=?,role=?,address=?,email=?,phone=?,vat_id=?,notes=? WHERE id=?',(*values,item_id))
    else:
        item_id = db.execute('INSERT INTO partners(name,role,address,email,phone,vat_id,notes) VALUES (?,?,?,?,?,?,?)',values).lastrowid
    columns = (*ADDRESS_FIELDS,*PARTNER_ACCOUNTS)
    db.execute('UPDATE partners SET '+','.join(key+'=?' for key in columns)+' WHERE id=?',
               (*address.values(),*(account_code(f.get(key,previous.get(key,''))) for key in PARTNER_ACCOUNTS),item_id))
    log('Geschäftspartner gespeichert',f'{item_id}: {values[0]}')
    return item_id


def save_product(f, item_id=None):
    from .accounting import ACCOUNT_FIELDS, account_code, save_rules
    if item_id:
        fetch('products',item_id)
    kind,source = f.get('kind'),f.get('source')
    if kind not in ('software','data','service') or source not in ('own','purchased'):
        raise ValueError('Bitte Produktart und Herkunft prüfen.')
    supplier = f.get('supplier_id') or None
    if supplier and not get_db().execute("SELECT 1 FROM partners WHERE id=? AND role IN ('supplier','both') AND active=1",(supplier,)).fetchone():
        raise ValueError('Bitte einen aktiven Lieferanten auswählen.')
    kost1,kost2 = f.get('kost1','').strip(),f.get('kost2','').strip()
    if max(len(kost1),len(kost2))>64:
        raise ValueError('Kost1 und Kost2 dürfen höchstens 64 Zeichen haben.')
    values = (required(f.get('name'),'Produktname'),kind,number(f.get('price')),number(f.get('cost')),number(f.get('vat'),100,0,10000),required(f.get('unit'),'Einheit'),source,supplier,kost1,kost2)
    if item_id:
        get_db().execute('UPDATE products SET name=?,kind=?,price_cents=?,cost_cents=?,vat_bp=?,unit=?,source=?,supplier_id=?,kost1=?,kost2=? WHERE id=?',(*values,item_id))
    else:
        item_id = get_db().execute('INSERT INTO products(name,kind,price_cents,cost_cents,vat_bp,unit,source,supplier_id,kost1,kost2) VALUES (?,?,?,?,?,?,?,?,?,?)',values).lastrowid
    current = fetch('products',item_id)
    get_db().execute('UPDATE products SET '+','.join(key+'=?' for key in ACCOUNT_FIELDS)+' WHERE id=?',
                     (*(account_code(f.get(key,current[key])) for key in ACCOUNT_FIELDS),item_id))
    save_rules(item_id,f)
    log('Produkt gespeichert',f'{item_id}: {values[0]}')
    return item_id


def set_active(entity, item_id, active):
    if entity not in ('partners','products','data_rights'):
        raise ValueError('Diese Datensatzart kann nicht archiviert werden.')
    fetch(entity,item_id)
    get_db().execute(f'UPDATE {entity} SET active=? WHERE id=?',(int(active),item_id))
    log('Datensatz aktiviert/archiviert',f'{entity} {item_id}: active={int(active)}')


def save_right(f, right_id=None):
    if right_id:
        fetch('data_rights',right_id)
    product = get_db().execute("SELECT * FROM products WHERE id=? AND kind='data'",(f.get('product_id'),)).fetchone()
    if not product:
        raise ValueError('Bitte ein Datenprodukt auswählen.')
    supplier = f.get('supplier_id') or None
    contract_id = f.get('purchase_contract_id') or None
    if supplier and not get_db().execute("SELECT 1 FROM partners WHERE id=? AND role IN ('supplier','both')",(supplier,)).fetchone():
        raise ValueError('Bitte einen passenden Lieferanten wählen.')
    if contract_id:
        contract = get_db().execute("SELECT * FROM contracts WHERE id=? AND direction='purchase'",(contract_id,)).fetchone()
        if not contract or (supplier and str(contract['partner_id'])!=str(supplier)):
            raise ValueError('Einkaufsvertrag und Lieferant passen nicht zusammen.')
        if not get_db().execute('SELECT 1 FROM contract_lines WHERE contract_id=? AND product_id=?',(contract_id,product['id'])).fetchone():
            raise ValueError('Das Datenprodukt ist kein Posten des ausgewählten Einkaufsvertrags.')
        supplier = contract['partner_id']
    start,end = iso_date(f.get('start_date'),True),iso_date(f.get('end_date'),True)
    if start and end and end<start:
        raise ValueError('Das Rechteende liegt vor dem Rechtebeginn.')
    values = (product['id'],supplier,contract_id,required(f.get('name'),'Bezeichnung'),f.get('reference','').strip(),start,end,int(f.get('redistribution')=='on'),f.get('scope','').strip(),int(f.get('active')=='on'))
    if right_id:
        get_db().execute('UPDATE data_rights SET product_id=?,supplier_id=?,purchase_contract_id=?,name=?,reference=?,start_date=?,end_date=?,redistribution=?,scope=?,active=? WHERE id=?',(*values,right_id))
    else:
        right_id = get_db().execute('INSERT INTO data_rights(product_id,supplier_id,purchase_contract_id,name,reference,start_date,end_date,redistribution,scope,active) VALUES (?,?,?,?,?,?,?,?,?,?)',values).lastrowid
    log('Datenrecht gespeichert',f'{right_id}: {values[3]}')
    return right_id


def add_payment(doc_id, f):
    doc = fetch('documents',doc_id)
    if doc['kind']=='quote' or doc['status']!='issued':
        raise ValueError('Zahlungen sind nur für festgeschriebene Rechnungen möglich.')
    amount = number(f.get('amount'),100,1)
    if amount>document_totals(doc_id)['open']:
        raise ValueError('Der Betrag übersteigt den offenen Rechnungsbetrag.')
    paid_date = iso_date(f.get('payment_date'))
    if paid_date>date.today().isoformat():
        raise ValueError('Das Zahlungsdatum darf nicht in der Zukunft liegen.')
    payment_id = get_db().execute('INSERT INTO payments(document_id,amount_cents,payment_date,reference) VALUES (?,?,?,?)',(doc_id,amount,paid_date,f.get('reference','').strip())).lastrowid
    log('Zahlung erfasst',f"{doc['number']}: {amount} Cent")
    return payment_id


def document_action(doc_id, action, f):
    """Return affected document ID (new invoice for convert, None for delete)."""
    doc = fetch('documents',doc_id)
    if action=='issue':
        if doc['contract_id'] and doc['kind']=='purchase':
            reference = required(f.get('supplier_reference'),'Lieferanten-Rechnungsnummer')
            get_db().execute('UPDATE documents SET reference=? WHERE id=?',(reference,doc_id))
        issue_document(doc_id)
    elif action=='delete' and doc['status']=='draft' and not doc['subscription_id'] and not doc['contract_id']:
        get_db().execute('DELETE FROM documents WHERE id=?',(doc_id,))
        log('Entwurf gelöscht',str(doc_id))
        return None
    elif action in ('accepted','rejected') and doc['kind']=='quote' and doc['status']=='sent':
        get_db().execute('UPDATE documents SET status=? WHERE id=?',(action,doc_id))
        log('Angebotsstatus geändert',f"{doc['number']}: {action}")
    elif action=='convert' and doc['kind']=='quote' and doc['status']=='accepted':
        existing = get_db().execute('SELECT id FROM documents WHERE source_quote_id=?',(doc_id,)).fetchone()
        if existing:
            return existing['id']
        issue = date.today()
        due = issue+timedelta(days=company()['payment_days'])
        new_id = get_db().execute("INSERT INTO documents(kind,partner_id,issue_date,due_date,service_start,service_end,reference,notes,source_quote_id) VALUES ('invoice',?,?,?,?,?,?,?,?)",(doc['partner_id'],issue.isoformat(),due.isoformat(),doc['service_start'],doc['service_end'],doc['number'],doc['notes'],doc_id)).lastrowid
        get_db().execute('UPDATE documents SET tax_case=?,account_chart=?,partner_account=?,partner_snapshot=? WHERE id=?',
                         (doc['tax_case'],doc['account_chart'],doc['partner_account'],doc['partner_snapshot'],new_id))
        columns = 'product_id,description,quantity_milli,price_cents,vat_bp,kost1,kost2,service_start,service_end,billing_days,period_days,contract_line_key,account,account_chart,tax_case,tax_code'
        get_db().execute(f'INSERT INTO document_lines(document_id,{columns}) SELECT ?,{columns} FROM document_lines WHERE document_id=?',(new_id,doc_id))
        log('Angebot in Rechnungsentwurf übernommen',doc['number'])
        return new_id
    elif action=='void' and doc['status']=='issued' and not doc['subscription_id'] and not doc['contract_id']:
        if document_totals(doc_id)['paid']:
            raise ValueError('Bezahlte oder teilbezahlte Belege können im MVP nicht storniert werden.')
        reason = required(f.get('reason'),'Stornogrund')
        get_db().execute("UPDATE documents SET status='void' WHERE id=?",(doc_id,))
        log('Beleg storniert',f"{doc['number']}: {reason}")
    else:
        raise ValueError('Diese Aktion ist für den aktuellen Belegstatus nicht möglich.')
    return doc_id
