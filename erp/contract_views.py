import json
import io
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for, send_file
from . import get_db
from .contracts import (CONTRACT_STATUSES, CONTRACT_TYPES, NOTICE_UNITS, bill_contract, contract_value, expired, notice,
                        save_contract, snapshot, term_end)
from .exports import Text, csv_file, euro
from .domain import iso_date, required
from .views import mutation, record, log

bp = Blueprint('contracts',__name__)


INTERVALS = {0:'Einmalig',1:'Monatlich',3:'Quartalsweise',12:'Jährlich'}
DEADLINES = {'now':'Heute oder verstrichen','30':'In den nächsten 30 Tagen','60':'In den nächsten 60 Tagen','90':'In den nächsten 90 Tagen','expired':'Laufzeit abgelaufen'}
SORTS = {'id':lambda c:c['id'],'title':lambda c:c['title'].casefold(),'partner':lambda c:c['partner_name'].casefold(),'start':lambda c:c['start_date'],
         'end':lambda c:c['effective_end'],'deadline':lambda c:c['notice']['deadline'],'status':lambda c:CONTRACT_STATUSES[c['status']],
         'value':lambda c:c['value'],'next':lambda c:c['next_date']}


def contract_rows():
    """Contracts of the requested direction with applied search, filters and sorting."""
    args = request.args
    selected = {'direction':args.get('direction','sale'),'q':args.get('q','').strip(),'status':args.get('status',''),'due':args.get('due',''),
                'sort':args.get('sort','id'),'order':args.get('order','desc')}
    if (selected['direction'] not in CONTRACT_TYPES or selected['status'] not in ('',*CONTRACT_STATUSES) or selected['due'] not in ('',*DEADLINES)
            or selected['sort'] not in SORTS or selected['order'] not in ('asc','desc')):
        abort(404)
    today = date.today()
    rows = []
    for row in get_db().execute('SELECT c.*,p.name AS partner_name FROM contracts c JOIN partners p ON p.id=c.partner_id WHERE c.direction=? AND (c.title LIKE ? OR c.number LIKE ? OR p.name LIKE ?) ORDER BY c.id',(selected['direction'],*[f"%{selected['q']}%"]*3)).fetchall():
        item = dict(row,notice=notice(row),effective_end=term_end(row),expired=expired(row),value=contract_value(row['id']))
        deadline = item['notice']['deadline'] if row['status'] in ('active','paused') else None
        if selected['status'] and row['status']!=selected['status']:
            continue
        if selected['due']=='expired' and not item['expired']:
            continue
        if selected['due']=='now' and not (deadline and deadline<=today.isoformat()):
            continue
        if selected['due'].isdigit() and not (deadline and today.isoformat()<=deadline<=(today+timedelta(days=int(selected['due']))).isoformat()):
            continue
        rows.append(item)
    key = SORTS[selected['sort']]
    known = sorted((row for row in rows if key(row) is not None),key=key,reverse=selected['order']=='desc')
    return known+[row for row in rows if key(row) is None],selected  # Empty dates always last.


@bp.get('/contracts')
def index():
    rows,selected = contract_rows()
    return render_template('contracts.html',title='Verkaufsverträge' if selected['direction']=='sale' else 'Einkaufsverträge',direction=selected['direction'],rows=rows,selected=selected,
                           contract_statuses=CONTRACT_STATUSES,deadlines=DEADLINES,intervals=INTERVALS)


@bp.get('/contracts/export.csv')
def export_contracts():
    rows,selected = contract_rows()
    return csv_file(f"erp-vertraege-{'verkauf' if selected['direction']=='sale' else 'einkauf'}.csv",
        ['Nummer','Titel','Geschäftspartner','Status','Beginn','Ende','Automatische Verlängerung','Kündigungsfrist','Kündigungsstichtag','Stichtag berechnet','Kündigung erklärt','Wirksames Kündigungsende','Intervall','Netto je Periode EUR','Nächste Periode','Notizen'],
        ([c['number'],Text(c['title']),Text(c['partner_name']),CONTRACT_STATUSES[c['status']],c['start_date'],c['end_date'],f"{c['renewal_months']} Monate" if c['auto_renew'] else 'nein',
          f"{c['notice_days']} {NOTICE_UNITS[c['notice_unit']]}" if c['notice_days'] else '',c['notice']['deadline'],'ja' if c['notice']['computed'] else '',c['cancellation_date'],c['termination_date'],
          INTERVALS[c['interval_months']],euro(c['value']),c['next_date'],Text(c['notes'])] for c in rows))


@bp.get('/contracts/lines.csv')
def export_lines():
    rows,selected = contract_rows()
    return csv_file(f"erp-vertragsposten-{'verkauf' if selected['direction']=='sale' else 'einkauf'}.csv",
        ['Vertrag','Titel','Geschäftspartner','Vertragsstatus','Position','Bezeichnung','Menge','Einheit','Grundpreis netto EUR','USt %','Beginn','Ende','Kost1','Kost2','Abweichende Preise'],
        ([c['number'],Text(c['title']),Text(c['partner_name']),CONTRACT_STATUSES[c['status']],line['position'],Text(line['description']),f"{Decimal(line['quantity_milli'])/1000:f}".replace('.',','),Text(line['unit']),
          euro(line['price_cents']),euro(line['vat_bp']),line['start_date'] or c['start_date'],line['end_date'] or c['effective_end'],Text(line['kost1']),Text(line['kost2']),
          '; '.join(f"{p['valid_from']} bis {p['valid_to'] or 'offen'}: {euro(p['price_cents'])}" for p in line['price_periods'])]
         for c in rows for line in snapshot(c['id'])['lines']))


@bp.get('/planning')
def planning():
    from .planning import plan
    args = request.args
    try:
        report = plan(args.get('start_date'),args.get('end_date'),args.get('direction') or None,
                      args.get('kost1','').strip() or None,args.get('kost2','').strip() or None,args.get('include_drafts')=='1')
    except ValueError as exc:
        abort(400,str(exc))
    if args.get('format')=='csv':
        return csv_file('erp-planung.csv',['Monat','Vertrag','Titel','Geschäftspartner','Art','Status','Posten','Leistung von','Leistung bis','Kost1','Kost2','Konto','Netto EUR'],
            ([r['month'],r['contract_number'],Text(r['contract_title']),Text(r['partner']),'Erlös' if r['direction']=='sale' else 'Kosten',CONTRACT_STATUSES[r['status']],Text(r['description']),
              r['service_start'],r['service_end'],Text(r['kost1']),Text(r['kost2']),r['account'],euro(r['net_cents'] if r['direction']=='sale' else -r['net_cents'])] for r in report['items']))
    return render_template('planning.html',title='Vertragsplanung',report=report,contract_statuses=CONTRACT_STATUSES)


@bp.route('/contracts/new',methods=['GET','POST'])
@bp.route('/contracts/<int:contract_id>/edit',methods=['GET','POST'])
def form(contract_id=None):
    item = record('contracts',contract_id) if contract_id else None
    direction = item['direction'] if item else request.values.get('direction','sale')
    if direction not in CONTRACT_TYPES:
        abort(404)
    if request.method=='POST':
        return save(contract_id)
    role = 'customer' if direction=='sale' else 'supplier'
    partners = get_db().execute("SELECT * FROM partners WHERE (active=1 AND role IN (?,'both')) OR id=? ORDER BY name",(role,item['partner_id'] if item else None)).fetchall()
    items = snapshot(contract_id)['lines'] if item else []
    products = get_db().execute('SELECT * FROM products WHERE active=1 OR id IN (SELECT product_id FROM contract_lines WHERE contract_id=?) ORDER BY name',(contract_id,)).fetchall()
    return render_template('contract_form.html',title=f"{CONTRACT_TYPES[direction]} {'bearbeiten' if item else 'anlegen'}",item=item,items=items,partners=partners,products=products,direction=direction,notice_units=NOTICE_UNITS,contract_statuses=CONTRACT_STATUSES,new_line_key=str(uuid4()))


@mutation
def save(contract_id):
    contract_id = save_contract(request.form,contract_id)
    flash('Vertrag und Historienstand gespeichert.','success')
    return redirect(url_for('contracts.detail',contract_id=contract_id))


@bp.get('/contracts/<int:contract_id>')
def detail(contract_id):
    item = record('contracts',contract_id)
    revisions = []
    for row in get_db().execute('SELECT * FROM contract_history WHERE contract_id=? ORDER BY version DESC',(contract_id,)):
        revision = dict(row)
        revision['data'] = json.loads(row['snapshot'])
        revisions.append(revision)
    docs = get_db().execute('SELECT * FROM documents WHERE contract_id=? ORDER BY id DESC',(contract_id,)).fetchall()
    return render_template('contract_detail.html',title=item['number'],item=item,partner=record('partners',item['partner_id']),data=snapshot(contract_id),revisions=revisions,docs=docs,contract_statuses=CONTRACT_STATUSES,contract_types=CONTRACT_TYPES,contract_value=contract_value,term_end=term_end,notice=notice(item),expired=expired(item),notice_units=NOTICE_UNITS)


@bp.post('/contracts/<int:contract_id>/bill')
@mutation
def bill(contract_id):
    record('contracts',contract_id)
    doc_id = bill_contract(contract_id,request.form.get('version'))
    if doc_id is None:
        flash('Periode ohne aktive Posten übersprungen und in der Historie dokumentiert. Es wurde kein Beleg erzeugt.','success')
        return redirect(url_for('contracts.detail',contract_id=contract_id))
    flash('Vertragsperiode übernommen. Einkaufsbelege bitte mit der tatsächlichen Lieferantenrechnung abgleichen und danach festschreiben.','success')
    return redirect(url_for('web.document_detail',doc_id=doc_id))


@bp.post('/contracts/<int:contract_id>/attachments')
@mutation
def upload_attachment(contract_id):
    from .attachments import add_attachment
    record('contracts',contract_id)
    upload = request.files.get('attachment')
    if not upload:
        raise ValueError('Bitte eine Datei auswählen.')
    add_attachment(contract_id,request.form.get('version'),upload,request.form.get('description',''))
    flash('Vertragsanhang mit neuem Historienstand gespeichert.','success')
    return redirect(url_for('contracts.detail',contract_id=contract_id))


@bp.get('/contracts/<int:contract_id>/attachments/<int:attachment_id>')
def download_attachment(contract_id,attachment_id):
    row = get_db().execute('SELECT * FROM contract_attachments WHERE contract_id=? AND id=?',(contract_id,attachment_id)).fetchone()
    if row is None:
        abort(404)
    return send_file(io.BytesIO(row['content']),as_attachment=True,download_name=row['filename'],mimetype='application/octet-stream')


@bp.get('/data-rights')
def rights():
    rows = get_db().execute('SELECT r.*,p.name AS product_name,s.name AS supplier_name,c.number AS contract_number FROM data_rights r JOIN products p ON p.id=r.product_id LEFT JOIN partners s ON s.id=r.supplier_id LEFT JOIN contracts c ON c.id=r.purchase_contract_id ORDER BY r.active DESC,r.end_date,r.id').fetchall()
    return render_template('data_rights.html',title='Datenrechte',rows=rows)


@bp.route('/data-rights/new',methods=['GET','POST'])
@bp.route('/data-rights/<int:right_id>/edit',methods=['GET','POST'])
def right_form(right_id=None):
    item = record('data_rights',right_id) if right_id else None
    if request.method=='POST':
        return save_right(right_id)
    products = get_db().execute("SELECT * FROM products WHERE kind='data' AND (active=1 OR id=?) ORDER BY name",(item['product_id'] if item else None,)).fetchall()
    suppliers = get_db().execute("SELECT * FROM partners WHERE (active=1 AND role IN ('supplier','both')) OR id=? ORDER BY name",(item['supplier_id'] if item else None,)).fetchall()
    contracts = get_db().execute("SELECT c.*,p.name AS partner_name FROM contracts c JOIN partners p ON p.id=c.partner_id WHERE c.direction='purchase' ORDER BY c.id DESC").fetchall()
    return render_template('data_right_form.html',title='Datenrecht bearbeiten' if item else 'Datenrecht anlegen',item=item,products=products,suppliers=suppliers,contracts=contracts)


@mutation
def save_right(right_id):
    from .services import save_right as save
    save(request.form,right_id)
    flash('Datenrecht gespeichert.','success')
    return redirect(url_for('contracts.rights'))
