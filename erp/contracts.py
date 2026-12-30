"""Contract validation, immutable revision snapshots, and period billing."""
import json
import re
from uuid import uuid4
from flask import g
from datetime import date, timedelta
from decimal import Decimal
from . import get_db
from .domain import add_months, company, iso_date, issue_document, log, number, required, rounded, validate_rights

CONTRACT_TYPES = {'sale':'Verkaufsvertrag','purchase':'Einkaufsvertrag'}
CONTRACT_STATUSES = {'draft':'Entwurf','active':'Aktiv','paused':'Pausiert','terminated':'Beendet'}
NOTICE_UNITS = {'days':'Tage','weeks':'Wochen','months':'Monate'}


def snapshot(contract_id):
    db = get_db()
    contract = dict(db.execute('SELECT * FROM contracts WHERE id=?',(contract_id,)).fetchone())
    items = [dict(row) for row in db.execute('SELECT * FROM contract_lines WHERE contract_id=? ORDER BY position',(contract_id,))]
    for item in items:
        item['price_periods'] = [dict(row) for row in db.execute('SELECT valid_from,valid_to,price_cents FROM contract_line_prices WHERE line_id=? ORDER BY valid_from',(item['id'],))]
    attachments = [dict(row) for row in db.execute('SELECT id,filename,description,byte_size,sha256,uploaded_at,actor,contract_version FROM contract_attachments WHERE contract_id=? ORDER BY id',(contract_id,))]
    return {'contract':contract,'lines':items,'attachments':attachments}


def history(contract_id, reason, new_version=True):
    db = get_db()
    if new_version:
        db.execute('UPDATE contracts SET version=version+1 WHERE id=?',(contract_id,))
    data = snapshot(contract_id)
    db.execute('INSERT INTO contract_history(contract_id,version,actor,reason,snapshot) VALUES (?,?,?,?,?)',
               (contract_id,data['contract']['version'],g.get('audit_actor','Lokaler Benutzer'),required(reason,'Änderungsgrund'),json.dumps(data,ensure_ascii=False)))
    log('Vertrag geändert',f"{data['contract']['number']} / Version {data['contract']['version']}: {reason}")


def term_end(contract):
    dates = [contract[key] for key in ('end_date','termination_date') if contract[key]]
    return min(dates) if dates else None


def shift_term(end, months, anchor_day):
    """Move an inclusive end date by whole months, e.g. 30 June - 3 months = 31 March."""
    following = (date.fromisoformat(end)+timedelta(days=1)).isoformat()
    return (date.fromisoformat(add_months(following,months,anchor_day))-timedelta(days=1)).isoformat()


def notice(contract, today=None):
    """Applicable notice deadline: a maintained date wins, otherwise term end minus notice period.

    With automatic renewal, the next term whose deadline has not passed is relevant.
    """
    today = today or date.today().isoformat()
    result = {'deadline':None,'computed':False,'term_end':contract['end_date']}
    if contract['cancellation_date'] or contract['termination_date'] or contract['status']=='terminated':
        return result
    if contract['notice_deadline']:
        return result|{'deadline':contract['notice_deadline']}
    end, value = contract['end_date'], contract['notice_days']
    if not end or not value:
        return result

    def deadline(term):
        if contract['notice_unit']=='months':
            return shift_term(term,-value,(date.fromisoformat(term)+timedelta(days=1)).day)
        return (date.fromisoformat(term)-timedelta(days=value*(7 if contract['notice_unit']=='weeks' else 1))).isoformat()

    renews = contract['auto_renew'] and contract['renewal_months']
    if end<today and not renews:
        return result  # The term is over; the contract is reported as expired instead.
    anchor = (date.fromisoformat(end)+timedelta(days=1)).day
    term, count = end, 0
    while renews and deadline(term)<today and count<1200:
        count += 1
        term = shift_term(end,count*contract['renewal_months'],anchor)
    return {'deadline':deadline(term),'computed':True,'term_end':term}


def expired(contract, today=None):
    """Active or paused although the maintained term is over: extend or terminate it."""
    end = term_end(contract)
    return bool(end and end<(today or date.today().isoformat()) and contract['status'] in ('active','paused'))


def period(contract, start, limit):
    """Return (end, next start, nominal days) of the billing period beginning at start."""
    if contract['interval_months']:
        following = add_months(start,contract['interval_months'],date.fromisoformat(contract['start_date']).day)
        full_end = (date.fromisoformat(following)-timedelta(days=1)).isoformat()
        days = (date.fromisoformat(following)-date.fromisoformat(start)).days
        return (min(full_end,limit) if limit else full_end),following,days
    end = limit or start
    return end,None,(date.fromisoformat(end)-date.fromisoformat(start)).days+1


def contract_value(contract_id, reference_date=None):
    reference_date = reference_date or date.today().isoformat()
    data = snapshot(contract_id)
    if reference_date<data['contract']['start_date'] or (term_end(data['contract']) and reference_date>term_end(data['contract'])):
        return 0
    value = 0
    for row in data['lines']:
        if (row['start_date'] and reference_date<row['start_date']) or (row['end_date'] and reference_date>row['end_date']):
            continue
        price = next((p['price_cents'] for p in row['price_periods'] if p['valid_from']<=reference_date and (not p['valid_to'] or reference_date<=p['valid_to'])),row['price_cents'])
        value += rounded(Decimal(row['quantity_milli'])*price/1000)
    return value


def segments(line, start, end):
    """Inclusive dates. Base price fills gaps between non-overlapping overrides."""
    start = max(start,line.get('start_date') or start)
    end = min(end,line.get('end_date') or end)
    if start>end:
        return []
    boundaries = {date.fromisoformat(start),date.fromisoformat(end)+timedelta(days=1)}
    for p in line['price_periods']:
        if start<p['valid_from']<=end:
            boundaries.add(date.fromisoformat(p['valid_from']))
        if p['valid_to'] and start<=p['valid_to']<end:
            boundaries.add(date.fromisoformat(p['valid_to'])+timedelta(days=1))
    dates = sorted(boundaries)
    result = []
    for left,right in zip(dates,dates[1:]):
        first,last = left.isoformat(),(right-timedelta(days=1)).isoformat()
        price = next((p['price_cents'] for p in line['price_periods'] if p['valid_from']<=first and (not p['valid_to'] or first<=p['valid_to'])),line['price_cents'])
        result.append((first,last,price,(right-left).days))
    return result


def save_contract(form, contract_id=None):
    from .accounting import tax_case
    db = get_db()
    previous = db.execute('SELECT * FROM contracts WHERE id=?',(contract_id,)).fetchone() if contract_id else None
    if previous and int(form.get('version','0')) != previous['version']:
        raise ValueError('Der Vertrag wurde inzwischen geändert. Bitte neu laden und Änderungen erneut prüfen.')
    direction = previous['direction'] if previous else form.get('direction')
    if direction not in CONTRACT_TYPES:
        raise ValueError('Unbekannte Vertragsart.')
    role = 'customer' if direction=='sale' else 'supplier'
    partner = db.execute("SELECT * FROM partners WHERE id=? AND active=1 AND role IN (?,'both')",(form.get('partner_id'),role)).fetchone()
    if not partner:
        raise ValueError('Bitte einen passenden aktiven Geschäftspartner wählen.')
    status = form.get('status','draft')
    if status not in CONTRACT_STATUSES:
        raise ValueError('Unbekannter Vertragsstatus.')
    dates = {key:iso_date(form.get(key),key!='start_date') for key in ('signed_date','start_date','end_date','cancellation_date','termination_date','notice_deadline')}
    for key in ('end_date','termination_date'):
        if dates[key] and dates[key] < dates['start_date']:
            raise ValueError('Vertragsende bzw. wirksames Kündigungsende liegt vor Vertragsbeginn.')
    notice_unit = form.get('notice_unit',previous['notice_unit'] if previous else 'days')
    if notice_unit not in NOTICE_UNITS:
        raise ValueError('Bitte eine gültige Einheit der Kündigungsfrist wählen.')
    auto_renew = form.get('auto_renew')=='on'
    if auto_renew and (not dates['end_date'] or number(form.get('renewal_months','0'),1,0,120)==0 or form.get('interval_months')=='0'):
        raise ValueError('Eine automatische Verlängerung benötigt Vertragsende, Verlängerungsdauer und ein wiederkehrendes Abrechnungsintervall.')
    if dates['termination_date'] and dates['end_date'] and dates['termination_date']>dates['end_date'] and not auto_renew:
        raise ValueError('Das wirksame Kündigungsende liegt nach dem Vertragsende.')
    interval = number(form.get('interval_months','1'),1,0,12)
    if interval not in (0,1,3,12):
        raise ValueError('Bitte ein gültiges Abrechnungsintervall wählen.')
    billed = db.execute('SELECT * FROM documents WHERE contract_id=? ORDER BY period_start DESC LIMIT 1',(contract_id,)).fetchone() if previous else None
    progressed = previous and (billed or previous['next_date']!=previous['start_date'])
    if progressed and (interval!=previous['interval_months'] or dates['start_date']!=previous['start_date'] or partner['id']!=previous['partner_id']):
        raise ValueError('Nach der ersten Abrechnung bleiben Partner, Vertragsbeginn und Intervall fest. Dafür einen Folgevertrag anlegen.')
    if billed and any(dates[key] and dates[key]<billed['service_end'] for key in ('end_date','termination_date')):
        raise ValueError('Ein Ende vor dem bereits abgerechneten Leistungsende ist nicht möglich. Zuerst fachlich eine Belegkorrektur klären.')
    product_ids = form.getlist('product_id')
    quantities, prices = form.getlist('quantity'), form.getlist('price')
    if not 1<=len(product_ids)<=100 or len(quantities)!=len(product_ids) or len(prices)!=len(product_ids):
        raise ValueError('Bitte mindestens einen vollständigen Vertragsposten anlegen.')
    items = []
    kost1, kost2 = form.getlist('kost1'), form.getlist('kost2')
    old_lines = snapshot(contract_id)['lines'] if previous else []
    old_products = {row['product_id'] for row in old_lines}
    old_by_key = {row['line_key']:row for row in old_lines}
    keys, starts, ends = (form.getlist(key) for key in ('line_key','line_start','line_end'))
    seen = set()
    for i, product_id in enumerate(product_ids):
        product = db.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone()
        if not product or (not product['active'] and product['id'] not in old_products):
            raise ValueError('Bitte ein aktives Produkt je Posten wählen.')
        code1 = kost1[i].strip() if i<len(kost1) else product['kost1']
        code2 = kost2[i].strip() if i<len(kost2) else product['kost2']
        if max(len(code1),len(code2))>64:
            raise ValueError('Kost1 und Kost2 dürfen höchstens 64 Zeichen haben.')
        # Preserve agreed description, unit and tax on edits of existing products.
        key = keys[i].strip() if i<len(keys) else ''
        old = old_by_key.get(key) if key else next((row for row in old_lines if row['position']==i+1 and row['product_id']==product['id']),None)
        key = key or (old['line_key'] if old else str(uuid4()))
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',key) or key in seen:
            raise ValueError('Ungültige oder doppelte Postenkennung.')
        if key not in old_by_key and db.execute('SELECT 1 FROM contract_lines WHERE line_key=?',(key,)).fetchone():
            raise ValueError('Die Postenkennung gehört zu einem anderen Vertrag.')
        seen.add(key)
        start = iso_date(starts[i],True) if i<len(starts) else (old['start_date'] if old else None)
        end = iso_date(ends[i],True) if i<len(ends) else (old['end_date'] if old else None)
        limit = min(d for d in (dates['end_date'],dates['termination_date']) if d) if any((dates['end_date'],dates['termination_date'])) else None
        if (start and start<dates['start_date']) or (end and end<(start or dates['start_date'])) or (limit and ((end and end>limit) or (start and start>limit))):
            raise ValueError('Die Postenlaufzeit muss innerhalb der Vertragslaufzeit liegen; Ende darf nicht vor Beginn liegen.')
        if interval==0 and not limit and any(value and value!=dates['start_date'] for value in (start,end)):
            raise ValueError('Für zeitverteilte Posten eines einmaligen Vertrags bitte ein Vertragsende festlegen; ohne Ende gilt nur der Beginn-Tag.')
        same = old and old['product_id']==product['id']
        periods = old['price_periods'] if old else []
        if form.get('schedule_present_'+key)=='1':
            pfrom,pto,pprice = (form.getlist(prefix+key) for prefix in ('price_from_','price_to_','period_price_'))
            if len({len(pfrom),len(pto),len(pprice)})!=1 or len(pfrom)>100:
                raise ValueError('Preisgültigkeiten sind unvollständig oder zu zahlreich.')
            periods = []
            for left,right,price in zip(pfrom,pto,pprice):
                if not any((left,right,price)):
                    continue
                left,right = iso_date(left),iso_date(right,True)
                if (right and right<left) or left<(start or dates['start_date']) or (end and (left>end or (right and right>end))):
                    raise ValueError('Preisgültigkeit und Postenlaufzeit passen nicht zusammen.')
                periods.append(dict(valid_from=left,valid_to=right,price_cents=number(price)))
        periods.sort(key=lambda p:p['valid_from'])
        effective_end = end or limit
        for p in periods:
            if p['valid_from']<(start or dates['start_date']) or (effective_end and (p['valid_from']>effective_end or (p['valid_to'] and p['valid_to']>effective_end))):
                raise ValueError('Preisgültigkeit und Postenlaufzeit passen nicht zusammen.')
        for a,b in zip(periods,periods[1:]):
            if not a['valid_to'] or a['valid_to']>=b['valid_from']:
                raise ValueError('Preisgültigkeiten eines Postens dürfen sich nicht überschneiden.')
        items.append(dict(position=i+1,product_id=product['id'],description=old['description'] if same else product['name'],
                          quantity_milli=number(quantities[i],1000,1),price_cents=number(prices[i]),vat_bp=old['vat_bp'] if same else product['vat_bp'],
                          unit=old['unit'] if same else product['unit'],kost1=code1,kost2=code2,line_key=key,start_date=start,end_date=end,price_periods=periods))
    next_date = previous['next_date'] if progressed else dates['start_date']
    values = (required(form.get('title'),'Vertragstitel'),partner['id'],status,dates['signed_date'],dates['start_date'],dates['end_date'],dates['cancellation_date'],dates['termination_date'],dates['notice_deadline'],number(form.get('notice_days','0'),1,0,3650),number(form.get('renewal_months','0'),1,0,120),interval,next_date,form.get('notes','').strip())
    if previous:
        if direction=='purchase':
            linked = db.execute('SELECT product_id FROM data_rights WHERE purchase_contract_id=?',(contract_id,)).fetchall()
            selected = {item['product_id'] for item in items}
            if any(row['product_id'] not in selected for row in linked):
                raise ValueError('Ein Produkt ist noch über Datenrechte mit diesem Einkaufsvertrag verknüpft. Zuerst das Datenrecht neu zuordnen.')
        db.execute('UPDATE contracts SET title=?,partner_id=?,status=?,signed_date=?,start_date=?,end_date=?,cancellation_date=?,termination_date=?,notice_deadline=?,notice_days=?,renewal_months=?,interval_months=?,next_date=?,notes=? WHERE id=?',(*values,contract_id))
    else:
        contract_id = db.execute('INSERT INTO contracts(title,partner_id,status,signed_date,start_date,end_date,cancellation_date,termination_date,notice_deadline,notice_days,renewal_months,interval_months,next_date,notes,direction) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(*values,direction)).lastrowid
        prefix = 'VK' if direction=='sale' else 'EK'
        db.execute('UPDATE contracts SET number=? WHERE id=?',(f'{prefix}-{contract_id:05d}',contract_id))
    db.execute('UPDATE contracts SET tax_case=?,notice_unit=?,auto_renew=? WHERE id=?',(tax_case(form.get('tax_case',previous['tax_case'] if previous else 'standard')),notice_unit,int(auto_renew),contract_id))
    # Keep stable line IDs while permitting reordering and removal.
    # Free the unique positions only when needed; it would clutter the audit trail.
    if any(old_by_key[item['line_key']]['position']!=item['position'] for item in items if item['line_key'] in old_by_key):
        db.execute('UPDATE contract_lines SET position=-id WHERE contract_id=?',(contract_id,))
    for old in old_lines:
        if old['line_key'] not in seen:
            db.execute('DELETE FROM contract_lines WHERE id=?',(old['id'],))
    for item in items:
        periods = item.pop('price_periods')
        old = old_by_key.get(item['line_key'])
        if old:
            line_id = old['id']
            db.execute('UPDATE contract_lines SET '+','.join(k+'=?' for k in item)+' WHERE id=?',(*item.values(),line_id))
        else:
            line_id = db.execute('INSERT INTO contract_lines(contract_id,'+','.join(item)+') VALUES ('+','.join('?' for _ in range(len(item)+1))+')',(contract_id,*item.values())).lastrowid
        if old and old['price_periods']==periods:
            continue
        db.execute('DELETE FROM contract_line_prices WHERE line_id=?',(line_id,))
        db.executemany('INSERT INTO contract_line_prices(line_id,valid_from,valid_to,price_cents) VALUES (?,?,?,?)',
                       [(line_id,p['valid_from'],p['valid_to'],p['price_cents']) for p in periods])
    history(contract_id,required(form.get('change_reason'),'Änderungsgrund') if previous else 'Vertrag angelegt',bool(previous))
    return contract_id


def bill_contract(contract_id, expected_version):
    from .accounting import posting, partner_account
    db = get_db()
    contract = db.execute('SELECT * FROM contracts WHERE id=?',(contract_id,)).fetchone()
    if not contract or contract['status']!='active':
        raise ValueError('Nur aktive Verträge können abgerechnet werden.')
    if contract['version']!=int(expected_version or 0):
        raise ValueError('Der Vertrag wurde inzwischen geändert oder abgerechnet. Bitte die Seite neu laden.')
    start = contract['next_date']
    end_limit = term_end(contract)
    if not start or start>date.today().isoformat() or (end_limit and start>end_limit):
        raise ValueError('Für diesen Vertrag ist keine Abrechnung fällig.')
    end, next_date, period_days = period(contract,start,end_limit)
    items = snapshot(contract_id)['lines']
    if not items:
        raise ValueError('Der Vertrag enthält keine Posten.')
    partner = db.execute('SELECT * FROM partners WHERE id=? AND active=1',(contract['partner_id'],)).fetchone()
    role = 'customer' if contract['direction']=='sale' else 'supplier'
    if not partner or partner['role'] not in (role,'both'):
        raise ValueError('Der Geschäftspartner ist nicht mehr aktiv oder hat keine passende Rolle.')
    billed_lines = []
    for item in items:
        parts = segments(item,start,end)
        if not parts:
            continue
        product = db.execute('SELECT * FROM products WHERE id=?',(item['product_id'],)).fetchone()
        if not product['active']:
            raise ValueError('Ein abzurechnendes Vertragsprodukt wurde archiviert.')
        coding = posting(product,partner,contract['direction'],contract['tax_case'],item['vat_bp'])
        if contract['direction']=='sale':
            validate_rights(product,parts[-1][1],parts[0][0])
        for left,right,price,days in parts:
            billed_lines.append((item['product_id'],item['description'],item['quantity_milli'],price,coding['vat_bp'],item['kost1'],item['kost2'],
                                 left,right,days,period_days,item['line_key'],coding['account'],coding['account_chart'],coding['tax_case'],coding['tax_code']))
    if not billed_lines:
        db.execute('UPDATE contracts SET next_date=? WHERE id=?',(next_date,contract_id))
        history(contract_id,f'Periode {start} bis {end} ohne aktive Posten übersprungen; kein Beleg erzeugt')
        return None
    issue = date.today()
    kind = 'invoice' if contract['direction']=='sale' else 'purchase'
    doc_id = db.execute('INSERT INTO documents(kind,partner_id,issue_date,due_date,service_start,service_end,reference,notes,contract_id,contract_version,period_start) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        (kind,contract['partner_id'],issue.isoformat(),(issue+timedelta(days=company()['payment_days'])).isoformat(),start,end,contract['number'],f"Vertragsstand V{contract['version']}. Zeitanteilig nach Kalendertagen; Einzelpreis je voller Abrechnungsperiode.",contract_id,contract['version'],start)).lastrowid
    db.execute('UPDATE documents SET tax_case=?,account_chart=?,partner_account=?,partner_snapshot=? WHERE id=?',
               (contract['tax_case'],company()['account_chart'],partner_account(partner,contract['direction']),json.dumps(dict(partner)),doc_id))
    db.executemany('INSERT INTO document_lines(document_id,product_id,description,quantity_milli,price_cents,vat_bp,kost1,kost2,service_start,service_end,billing_days,period_days,contract_line_key,account,account_chart,tax_case,tax_code) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   [(doc_id,*line) for line in billed_lines])
    if kind=='invoice':
        issue_document(doc_id)
    db.execute('UPDATE contracts SET next_date=? WHERE id=?',(next_date,contract_id))
    history(contract_id,f"{'Rechnung' if kind=='invoice' else 'Eingangsrechnungsentwurf'} {doc_id} für {start} bis {end} erzeugt")
    return doc_id
