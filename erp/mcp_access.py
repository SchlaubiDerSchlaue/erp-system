"""Bounded reads and transactional, retry-safe writes shared by MCP and the REST API."""
import hashlib
import json
import sqlite3
from uuid import uuid4
from datetime import date
from decimal import Decimal
from werkzeug.datastructures import MultiDict
from . import get_db
from .auth import set_identity
from .contracts import contract_value, notice, save_contract, term_end, snapshot
from .domain import AccessDenied, Conflict, company, create_document, document_status, document_totals, log
from .mcp_models import ContractInput, DocumentInput, PartnerInput, ProductInput, RightInput
from .services import fetch, save_partner, save_product, save_right

ENTITIES = ('partners','products','contracts','data_rights','documents')
HIDDEN = {'products':{'rights','redistribution','license_end'},'contracts':{'legacy_subscription_id'},'documents':{'subscription_id'}}


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def state(entity, item_id):
    if entity not in ENTITIES:
        raise ValueError('Unbekannte Datensatzart.')
    row = dict(fetch(entity,item_id))
    for key in HIDDEN.get(entity,set()):
        row.pop(key,None)
    result = {'record':row}
    if entity=='products':
        from .accounting import rules
        result['account_rules'] = rules(item_id)
    if entity in ('documents','contracts'):
        table,key = ('document_lines','document_id') if entity=='documents' else ('contract_lines','contract_id')
        result['lines'] = [dict(item) for item in get_db().execute(f'SELECT * FROM {table} WHERE {key}=? ORDER BY id',(item_id,))]
    if entity=='contracts':
        data = snapshot(item_id)
        result['lines'],result['attachments'] = data['lines'],data['attachments']
    if entity=='documents':
        result['payments'] = [dict(item) for item in get_db().execute('SELECT * FROM payments WHERE document_id=? ORDER BY id',(item_id,))]
        for key in ('partner_snapshot','company_snapshot'):
            if row[key]:
                row[key] = json.loads(row[key])
        result['partner'] = row['partner_snapshot'] or dict(fetch('partners',row['partner_id']))
        result['company'] = row['company_snapshot'] or dict(company())
    return result


def get_record(entity, item_id):
    result = state(entity,item_id)
    result['etag'] = digest(result)
    if entity=='documents':
        result['totals_cents'] = document_totals(item_id)
        result['current_status'] = document_status(result['record'])
    if entity=='contracts':
        result['period_net_cents'] = contract_value(item_id)
        result['effective_end'] = term_end(result['record'])
        result['notice'] = notice(result['record'])
    return result


def expect(entity, item_id, etag):
    current = get_record(entity,item_id)
    if current['etag']!=etag:
        raise Conflict('Der Datensatz wurde inzwischen geändert. Mit erp_get bzw. GET neu lesen und Änderungen erneut prüfen.')
    return current


def list_records(entity, query='', limit=25, offset=0, direction=None, status=None, kind=None, active=None):
    if entity not in ENTITIES:
        raise ValueError('Unbekannte Datensatzart.')
    search_fields = {'partners':['name','email'],'products':['name'],'contracts':['number','title'],'data_rights':['name','reference'],'documents':['number','reference']}[entity]
    where, params = [],[]
    if query:
        # LIKE wildcards from input are escaped so a search remains a literal search.
        term = '%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        where.append('('+' OR '.join(f"{field} LIKE ? ESCAPE '\\'" for field in search_fields)+')')
        params.extend([term]*len(search_fields))
    for field,value,allowed in [('direction',direction,('contracts',)),('kind',kind,('products','documents')),('active',active,('partners','products','data_rights'))]:
        if value is not None:
            if entity not in allowed:
                raise ValueError(f'Filter {field} gilt nicht für {entity}.')
            where.append(f'{field}=?')
            params.append(value)
    if status is not None and entity not in ('contracts','documents'):
        raise ValueError('Statusfilter gilt nur für Verträge und Belege.')
    if status is not None and entity=='contracts':
        where.append('status=?')
        params.append(status)
    clause = ' WHERE '+' AND '.join(where) if where else ''
    db = get_db()
    if status is not None and entity=='documents':
        # Payment-derived statuses cannot be filtered using the stored status alone.
        rows = [row for row in db.execute(f'SELECT * FROM documents{clause} ORDER BY id DESC',params) if document_status(row)==status]
        total = len(rows)
        rows = rows[offset:offset+limit]
    else:
        total = db.execute(f'SELECT COUNT(*) FROM {entity}{clause}',params).fetchone()[0]
        rows = db.execute(f'SELECT * FROM {entity}{clause} ORDER BY id DESC LIMIT ? OFFSET ?',(*params,limit,offset)).fetchall()
    items = []
    for row in rows:
        value = get_record(entity,row['id'])
        item = dict(value['record'])
        item.pop('partner_snapshot',None)
        item.pop('company_snapshot',None)
        item['etag'] = value['etag']
        if entity=='documents':
            item.update(current_status=value['current_status'],totals_cents=value['totals_cents'])
        if entity=='contracts':
            item.update(period_net_cents=value['period_net_cents'],effective_end=value['effective_end'],notice=value['notice'])
        items.append(item)
    return {'items':items,'total':total,'offset':offset,'limit':limit,'next_offset':offset+limit if offset+limit<total else None}


def form(model):
    values = model.model_dump(mode='json')
    items = values.pop('lines',None)
    rules = values.pop('account_rules',None)
    result = MultiDict()
    for key,value in values.items():
        result[key] = ('on' if value else '') if isinstance(value,bool) else ('' if value is None else str(value))
    if rules is not None:
        result['rules_present']='1'
        for rule in rules:
            for key,field in [('chart','rule_chart'),('direction','rule_direction'),('country_code','rule_country'),('tax_case','rule_tax_case'),('account','rule_account'),('vat','rule_vat'),('tax_code','rule_tax_code')]:
                result.add(field,rule[key])
    if items is not None:
        for item in items:
            for key in ('product_id','quantity','price'):
                result.add(key,str(item[key]))
            if 'kost1' in item:
                product = fetch('products',item['product_id'])
                for key in ('kost1','kost2'):
                    result.add(key,product[key] if item[key] is None else item[key])
                key = item.get('line_key') or str(uuid4())
                result.add('line_key',key)
                result.add('line_start',item.get('start_date') or '')
                result.add('line_end',item.get('end_date') or '')
                result['schedule_present_'+key]='1'
                for period in item['price_periods']:
                    result.add('price_from_'+key,period['valid_from'])
                    result.add('price_to_'+key,period['valid_to'] or '')
                    result.add('period_price_'+key,period['price'])
    return result


def input_values(entity, current):
    row = current['record']
    if entity=='partners':
        from .accounting import ADDRESS_FIELDS, PARTNER_ACCOUNTS
        keys = ('name','role','address','email','phone','vat_id','notes',*ADDRESS_FIELDS,*PARTNER_ACCOUNTS)
        return {key:row[key] for key in keys}
    if entity=='products':
        from .accounting import ACCOUNT_FIELDS
        keys = ('name','kind','unit','source','supplier_id','kost1','kost2',*ACCOUNT_FIELDS)
        value = {key:row[key] for key in keys}
        value.update(price=str(Decimal(row['price_cents'])/100),cost=str(Decimal(row['cost_cents'])/100),vat=str(Decimal(row['vat_bp'])/100))
        value['account_rules'] = [{k:r[k] for k in ('chart','direction','country_code','tax_case','account','tax_code')}|dict(vat=str(Decimal(r['vat_bp'])/100)) for r in current['account_rules']]
        return value
    if entity=='data_rights':
        keys = ('product_id','name','supplier_id','purchase_contract_id','reference','start_date','end_date','redistribution','scope','active')
        return {key:row[key] for key in keys}
    if entity=='contracts':
        keys = ('direction','tax_case','title','partner_id','status','start_date','signed_date','end_date','cancellation_date','termination_date','notice_deadline','notice_days','notice_unit','renewal_months','auto_renew','interval_months','notes')
        value = {key:row[key] for key in keys}
        value['lines'] = [dict(product_id=line['product_id'],quantity=str(Decimal(line['quantity_milli'])/1000),price=str(Decimal(line['price_cents'])/100),kost1=line['kost1'],kost2=line['kost2'],line_key=line['line_key'],start_date=line['start_date'],end_date=line['end_date'],
                               price_periods=[dict(valid_from=p['valid_from'],valid_to=p['valid_to'],price=str(Decimal(p['price_cents'])/100)) for p in line['price_periods']]) for line in current['lines']]
        return value
    raise ValueError('Diese Datensatzart kann nicht direkt bearbeitet werden.')


SAVE = {'partners':(PartnerInput,save_partner),'products':(ProductInput,save_product),'data_rights':(RightInput,save_right),
        'contracts':(ContractInput,save_contract),'documents':(DocumentInput,None)}


def create(entity, data):
    item_id = create_document(form(data)) if entity=='documents' else SAVE[entity][1](form(data))
    return get_record(entity,item_id)


def patch(entity, record_id, etag, changes, change_reason=''):
    """Apply only the given fields to the state identified by etag."""
    current = expect(entity,record_id,etag)
    values = changes.model_dump(mode='json',exclude_unset=True)
    if not values:
        raise ValueError('Bitte mindestens ein zu änderndes Feld angeben.')
    if entity=='contracts' and 'direction' in values and values['direction']!=current['record']['direction']:
        raise ValueError('Die Vertragsrichtung kann nicht geändert werden.')
    model,save = SAVE[entity]
    data = form(model.model_validate(input_values(entity,current)|values))
    if entity=='contracts':
        data['version'] = str(current['record']['version'])
        data['change_reason'] = change_reason
    save(data,record_id)
    return get_record(entity,record_id)


def write(app, enabled, tool, request_id, payload, operation, identity):
    if not enabled:
        raise AccessDenied('Dieser MCP-Server erlaubt nur Lesezugriff.')
    fingerprint = digest({'tool':tool,'payload':payload})
    with app.app_context():
        db = get_db()
        set_identity(identity|{'request_id':str(request_id)})
        try:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT * FROM mcp_requests WHERE request_id=?',(str(request_id),)).fetchone()
            if previous:
                if previous['tool']!=tool or previous['payload_hash']!=fingerprint:
                    raise ValueError('Die request_id wurde bereits für eine andere Anfrage verwendet.')
                result = json.loads(previous['response_json'])
                db.rollback()
                return result
            result = operation()
            result['request_id'] = str(request_id)
            log(f"{identity['source'].upper()}-Schreibaufruf",f'{tool}: {request_id}')
            db.execute('INSERT INTO mcp_requests(request_id,tool,payload_hash,response_json) VALUES (?,?,?,?)',(str(request_id),tool,fingerprint,canonical(result)))
            db.commit()
            return result
        except sqlite3.IntegrityError:
            db.rollback()
            raise ValueError('Die Aktion kollidiert mit vorhandenen Daten. Bitte den aktuellen Stand neu lesen.') from None
        except sqlite3.OperationalError:
            db.rollback()
            raise ValueError('Die Datenbank ist derzeit nicht verfügbar. Bitte später erneut versuchen.') from None
        except BaseException:
            db.rollback()
            raise
