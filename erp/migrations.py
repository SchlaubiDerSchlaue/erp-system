"""Additive, repeatable upgrade from the original MVP; preserve legacy identifiers."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from flask import current_app
from . import get_db


def initialize():
    db = get_db()
    version = db.execute('PRAGMA user_version').fetchone()[0]
    existing = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'").fetchone()
    if version < 4 and existing and not current_app.config.get('TESTING'):
        root = Path(current_app.config['DATABASE']).resolve().parent / 'backups'
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
        target = sqlite3.connect(root / f'vor-migration-v{version}-{stamp}.sqlite3')
        try:
            db.backup(target)
            target.execute('PRAGMA journal_mode=DELETE')
        finally:
            target.close()
    db.executescript(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
    if version >= 2:
        upgrade_v3(db)
        upgrade_v4(db)
        return
    with db:
        for table, columns in {
            'products': {'kost1': "TEXT NOT NULL DEFAULT ''", 'kost2': "TEXT NOT NULL DEFAULT ''"},
            'document_lines': {'kost1': "TEXT NOT NULL DEFAULT ''", 'kost2': "TEXT NOT NULL DEFAULT ''"},
            'documents': {'contract_id': 'INTEGER REFERENCES contracts(id)', 'contract_version': 'INTEGER'},
        }.items():
            present = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
            for name, definition in columns.items():
                if name not in present:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_contract_period ON documents(contract_id,period_start)')
        for product in db.execute("SELECT * FROM products WHERE kind='data' AND (source='purchased' OR rights!='')").fetchall():
            db.execute('INSERT OR IGNORE INTO data_rights(product_id,supplier_id,name,end_date,redistribution,scope,active,legacy_product_id) VALUES (?,?,?,?,?,?,?,?)',
                       (product['id'], product['supplier_id'], f"Datenrecht: {product['name']}", product['license_end'], product['redistribution'], product['rights'], product['active'], product['id']))
        for sub in db.execute('SELECT s.*,p.name AS product_name,p.vat_bp,p.unit FROM subscriptions s JOIN products p ON p.id=s.product_id').fetchall():
            db.execute("INSERT OR IGNORE INTO contracts(direction,number,title,partner_id,status,start_date,end_date,interval_months,next_date,notes,legacy_subscription_id) VALUES ('sale',?,?,?,?,?,?,?,?,?,?)",
                       (f"VK-ALT-{sub['id']:05d}", sub['product_name'], sub['partner_id'], 'terminated' if sub['status']=='cancelled' else sub['status'], sub['start_date'], sub['end_date'], sub['interval_months'], sub['next_date'], sub['notes'], sub['id']))
            contract = db.execute('SELECT * FROM contracts WHERE legacy_subscription_id=?',(sub['id'],)).fetchone()
            if not db.execute('SELECT 1 FROM contract_lines WHERE contract_id=?',(contract['id'],)).fetchone():
                db.execute('INSERT INTO contract_lines(contract_id,position,product_id,description,quantity_milli,price_cents,vat_bp,unit) VALUES (?,1,?,?,?,?,?,?)',
                           (contract['id'],sub['product_id'],sub['product_name'],sub['quantity_milli'],sub['price_cents'],sub['vat_bp'],sub['unit']))
            items = [dict(row) for row in db.execute('SELECT * FROM contract_lines WHERE contract_id=?',(contract['id'],))]
            snapshot = json.dumps({'contract':dict(contract),'lines':items},ensure_ascii=False)
            db.execute("INSERT OR IGNORE INTO contract_history(contract_id,version,actor,reason,snapshot) VALUES (?,1,'Migration','Aus bestehendem Abonnement übernommen',?)",(contract['id'],snapshot))
            db.execute('UPDATE documents SET contract_id=?,contract_version=1 WHERE subscription_id=? AND contract_id IS NULL',(contract['id'],sub['id']))
        db.execute('PRAGMA user_version=2')
    upgrade_v3(db)
    upgrade_v4(db)


def upgrade_v3(db):
    """Keep old addresses, snapshots and posted amounts unchanged."""
    if db.execute('PRAGMA user_version').fetchone()[0] >= 3:
        return
    text = "TEXT NOT NULL DEFAULT ''"
    with db:
        additions = {
            'company': {'account_chart': "TEXT NOT NULL DEFAULT 'SKR03'"},
            'partners': {key:text for key in ('street','house_number','address_extra','postal_code','city','region','country_code',
                                              'debtor_skr03','debtor_skr04','creditor_skr03','creditor_skr04')},
            'products': {key:text for key in ('revenue_skr03','revenue_skr04','expense_skr03','expense_skr04')},
            'contracts': {'tax_case': "TEXT NOT NULL DEFAULT 'standard'"},
            'contract_lines': {'line_key':text, 'start_date':'TEXT', 'end_date':'TEXT'},
            'documents': {'tax_case': "TEXT NOT NULL DEFAULT 'standard'", 'account_chart':text, 'partner_account':text},
            'document_lines': {'service_start':'TEXT','service_end':'TEXT','billing_days':'INTEGER NOT NULL DEFAULT 1 CHECK(billing_days>0)',
                               'period_days':'INTEGER NOT NULL DEFAULT 1 CHECK(period_days>0)', 'contract_line_key':text,
                               'account':text,'account_chart':text,'tax_case':"TEXT NOT NULL DEFAULT 'standard'",'tax_code':text},
        }
        for table, columns in additions.items():
            present = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
            for name, definition in columns.items():
                if name not in present:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
        db.execute("UPDATE contract_lines SET line_key='legacy-'||id WHERE line_key=''")
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_contract_line_key ON contract_lines(line_key)')
        db.execute('PRAGMA user_version=3')


def upgrade_v4(db):
    """Notice unit and automatic renewal; users, tokens and audit trail come from schema.sql."""
    if db.execute('PRAGMA user_version').fetchone()[0] >= 4:
        return
    with db:
        present = {row['name'] for row in db.execute('PRAGMA table_info(contracts)')}
        for name, definition in {
            'notice_unit': "TEXT NOT NULL DEFAULT 'days' CHECK(notice_unit IN ('days','weeks','months'))",
            'auto_renew': 'INTEGER NOT NULL DEFAULT 0',
        }.items():
            if name not in present:
                db.execute(f'ALTER TABLE contracts ADD COLUMN {name} {definition}')
        db.execute('PRAGMA user_version=4')
