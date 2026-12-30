"""Audit trail with old/new values, written by triggers inside the changing transaction.

The triggers are temporary and belong to each connection opened by get_db(). They cover
every write of the web app, REST API, MCP and CLI without instrumenting single queries.
Direct edits of the SQLite file with other programs are not recorded.
"""
import json
from flask import g
from . import get_db

RESOURCES = {
    'company': 'Unternehmen', 'partners': 'Geschäftspartner', 'products': 'Produkt',
    'product_account_rules': 'Kontierungsregel', 'contracts': 'Vertrag', 'contract_lines': 'Vertragsposten',
    'contract_line_prices': 'Preisgültigkeit', 'contract_attachments': 'Vertragsanhang', 'data_rights': 'Datenrecht',
    'documents': 'Beleg', 'document_lines': 'Belegposition', 'payments': 'Zahlung',
    'users': 'Benutzer', 'api_tokens': 'Zugriffstoken',
}
PARENTS = {
    'product_account_rules': ('products', 'product_id'), 'contract_lines': ('contracts', 'contract_id'),
    'contract_line_prices': ('contract_lines', 'line_id'), 'contract_attachments': ('contracts', 'contract_id'),
    'document_lines': ('documents', 'document_id'), 'payments': ('documents', 'document_id'), 'api_tokens': ('users', 'user_id'),
}
ACTIONS = {'create': 'Erstellt', 'update': 'Geändert', 'delete': 'Gelöscht', 'login': 'Anmeldung', 'logout': 'Abmeldung',
           'login_failed': 'Anmeldung fehlgeschlagen', 'denied': 'Zugriff verweigert', 'backup': 'Sicherung heruntergeladen'}
SOURCES = {'web': 'Web', 'api': 'API', 'mcp': 'MCP', 'cli': 'Kommandozeile', 'system': 'System'}
IGNORED = {'contract_attachments': {'content'}, 'users': {'session_key', 'last_login_at'}, 'api_tokens': {'token_hash', 'last_used_at'}}
SECRET = {'users': {'password_hash'}}


def context(key):
    identity = g.get('identity') or {}
    defaults = {'actor': 'System', 'source': 'system'}
    return identity.get(key, defaults.get(key))


def changed(old, new, want_new):
    """Reduce two JSON objects to the fields that differ."""
    old, new = json.loads(old), json.loads(new)
    source = new if want_new else old
    return json.dumps({key: source[key] for key in new if old[key] != new[key]}, ensure_ascii=False)


def trigger_sql(db):
    statements = []
    for table in RESOURCES:
        columns = [row['name'] for row in db.execute(f'PRAGMA table_info({table})') if row['name'] not in IGNORED.get(table, ())]
        secret = SECRET.get(table, ())

        def values(side):
            parts = []
            for name in columns:
                value = f'{side}.{name}'
                if name in secret:
                    # The hash itself never reaches the log, only the fact of a change.
                    value = "CASE WHEN OLD.{0} IS NOT NEW.{0} THEN '*** neu gesetzt' ELSE '***' END".format(name) if side == 'NEW*' else "'***'"
                parts.append(f"'{name}',{value.replace('NEW*', 'NEW')}")
            return f"json_object({','.join(parts)})"

        parent, parent_key = PARENTS.get(table, (None, None))
        differs = ' OR '.join(f'OLD.{name} IS NOT NEW.{name}' for name in columns)
        for action, event, side, old, new in (
            ('create', 'INSERT', 'NEW', 'NULL', values('NEW')),
            ('update', 'UPDATE', 'NEW', f"audit_changed({values('OLD')},{values('NEW*')},0)", f"audit_changed({values('OLD')},{values('NEW*')},1)"),
            ('delete', 'DELETE', 'OLD', values('OLD'), 'NULL'),
        ):
            condition = f' WHEN {differs}' if action == 'update' else ''
            parent_values = f"'{parent}',{side}.{parent_key}" if parent else 'NULL,NULL'
            statements.append(
                f'CREATE TEMP TRIGGER audit_{table}_{action} AFTER {event} ON main.{table}{condition} BEGIN '
                'INSERT INTO audit_trail(action,resource,resource_id,parent,parent_id,actor,user_id,token_id,token_name,source,request_id,ip,old_values,new_values) '
                f"VALUES ('{action}','{table}',{side}.id,{parent_values},audit_context('actor'),audit_context('user_id'),audit_context('token_id'),"
                f"audit_context('token_name'),audit_context('source'),audit_context('request_id'),audit_context('ip'),{old},{new}); END;")
    return '\n'.join(statements)


def install(db, triggers):
    db.create_function('audit_context', 1, context)
    db.create_function('audit_changed', 3, changed)
    db.execute('PRAGMA temp_store = MEMORY')
    db.executescript(triggers)


def record(action, resource, resource_id=None, message=''):
    """Events without a data change, e.g. logins. The caller owns the transaction."""
    get_db().execute('INSERT INTO audit_trail(action,resource,resource_id,actor,user_id,token_id,token_name,source,request_id,ip,message) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                     (action, resource, resource_id, *(context(key) for key in ('actor', 'user_id', 'token_id', 'token_name', 'source', 'request_id', 'ip')), message))


def search(limit=50, offset=0, **filters):
    where, params = [], []
    for key in ('action', 'resource', 'source'):
        if filters.get(key):
            where.append(f'{key}=?')
            params.append(filters[key])
    if filters.get('resource_id'):
        # A contract or document also shows changes of its lines, payments and attachments.
        record_id = int(filters['resource_id'])
        if filters.get('resource'):
            where[where.index('resource=?')] = '((resource=? AND resource_id=?) OR (parent=? AND parent_id=?))'
            position = [key for key in ('action', 'resource', 'source') if filters.get(key)].index('resource')
            params[position:position+1] = [filters['resource'], record_id, filters['resource'], record_id]
        else:
            where.append('resource_id=?')
            params.append(record_id)
    if filters.get('start_date'):
        where.append('created_at>=?')
        params.append(filters['start_date'])
    if filters.get('end_date'):
        where.append('created_at<?')
        params.append(filters['end_date'] + 'T99')
    if filters.get('q'):
        term = '%' + filters['q'].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        fields = ('actor', 'token_name', 'message', 'old_values', 'new_values', 'request_id', 'ip')
        where.append('(' + ' OR '.join(f"{field} LIKE ? ESCAPE '\\'" for field in fields) + ')')
        params.extend([term] * len(fields))
    clause = ' WHERE ' + ' AND '.join(where) if where else ''
    db = get_db()
    total = db.execute(f'SELECT COUNT(*) FROM audit_trail{clause}', params).fetchone()[0]
    items = []
    for row in db.execute(f'SELECT * FROM audit_trail{clause} ORDER BY id DESC LIMIT ? OFFSET ?', (*params, limit, offset)):
        item = dict(row)
        for key in ('old_values', 'new_values'):
            item[key] = json.loads(item[key]) if item[key] else {}
        items.append(item)
    return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'next_offset': offset+limit if offset+limit < total else None}
