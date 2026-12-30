import json
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from erp import create_app, get_db
import test_erp


class ContractTest(test_erp.ERPTest):
    # Reuse the fixture and helpers without re-running inherited base tests.
    def test_multiple_posts_costs_and_history_freeze(self):
        self.post('/products/1/edit',self.product(kost1='SW',kost2='TEAM-1'))
        self.post('/products/new',self.product(name='Support',price='25',kost1='SUP'))
        contract_id = self.subscription(product_id=['1','2'],quantity=['2','3'],price=['100','25'])
        first = self.query('SELECT * FROM contract_history')[0]
        old = json.loads(first['snapshot'])
        self.assertEqual(len(old['lines']),2)
        self.assertEqual(old['lines'][0]['kost1'],'SW')
        self.assertEqual(self.bill(contract_id).status_code,302)
        self.assertEqual(len(self.query('SELECT * FROM document_lines')),2)
        doc = self.query('SELECT * FROM documents')[0]
        self.assertEqual(doc['contract_version'],1)
        self.assertEqual(self.query('SELECT * FROM document_lines ORDER BY id')[0]['kost2'],'TEAM-1')
        self.post('/products/1/edit',self.product(kost1='NEU',kost2='NEU'))
        self.assertEqual(json.loads(self.query('SELECT * FROM contract_history WHERE version=1')[0]['snapshot'])['lines'][0]['kost1'],'SW')
        self.assertEqual(self.query('SELECT * FROM document_lines ORDER BY id')[0]['kost1'],'SW')
        self.assertEqual(self.client.get(f'/contracts/{contract_id}').status_code,200)

    def test_edit_history_and_stale_version(self):
        cid = self.subscription()
        values = dict(title='Neuer Vertragstitel',partner_id='1',status='active',product_id='1',quantity='1',price='150',interval_months='1',start_date=self.today,version='1',change_reason='Preisanpassung vereinbart',kost1='A',kost2='B')
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,302)
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,400)
        rows = self.query('SELECT * FROM contract_history ORDER BY version')
        self.assertEqual(len(rows),2)
        self.assertEqual(json.loads(rows[0]['snapshot'])['lines'][0]['price_cents'],10000)
        self.assertEqual(json.loads(rows[1]['snapshot'])['lines'][0]['price_cents'],15000)
        self.assertIn('Preisanpassung',rows[1]['reason'])
        self.assertEqual(self.post(f'/contracts/{cid}/bill',dict(version='1')).status_code,400)
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.query('SELECT price_cents FROM document_lines')[0]['price_cents'],15000)

    def test_purchase_contract_creates_draft_and_requires_reference(self):
        cid = self.subscription(direction='purchase',partner_id='2',price='20')
        self.assertEqual(self.bill(cid).status_code,302)
        doc = self.query('SELECT * FROM documents')[0]
        self.assertEqual((doc['kind'],doc['status']),('purchase','draft'))
        self.assertEqual(self.issue(doc['id']).status_code,400)
        self.assertEqual(self.post(f"/documents/{doc['id']}/action",dict(action='issue',supplier_reference='L-123')).status_code,302)
        self.assertEqual(self.query('SELECT reference FROM documents')[0]['reference'],'L-123')
        self.assertEqual(self.post(f"/documents/{doc['id']}/action",dict(action='delete')).status_code,400)

    def test_effective_cancellation_caps_service_period(self):
        end = (date.today()+timedelta(days=4)).isoformat()
        cid = self.subscription(termination_date=end,cancellation_date=self.today,notice_deadline=self.today)
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.query('SELECT service_end FROM documents')[0]['service_end'],end)
        self.assertEqual(self.bill(cid).status_code,400)
        self.assertEqual(self.client.get('/').status_code,200)

    def test_ended_and_future_contract_not_billed(self):
        cid = self.subscription(end_date='2020-01-02',start_date='2020-01-01',status='terminated')
        self.assertEqual(self.bill(cid).status_code,400)
        cid2 = self.subscription(start_date=self.due)
        self.assertEqual(self.bill(cid2).status_code,400)

    def test_one_time_and_repeated_stale_request(self):
        cid = self.subscription(interval_months='0')
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertIsNone(self.query('SELECT next_date FROM contracts')[0]['next_date'])
        self.assertEqual(self.bill(cid).status_code,400)
        # A repeated request for an overdue contract must not bill another period.
        old = (date.today()-timedelta(days=100)).isoformat()
        other = self.subscription(start_date=old)
        self.assertEqual(self.post(f'/contracts/{other}/bill',dict(version='1')).status_code,302)
        self.assertEqual(self.post(f'/contracts/{other}/bill',dict(version='1')).status_code,400)
        self.assertEqual(len(self.query('SELECT * FROM documents WHERE contract_id=?',(other,))),1)

    def test_edit_cannot_rewind_billed_contract(self):
        cid = self.subscription()
        self.bill(cid)
        values = dict(title='Test',partner_id='1',status='active',product_id='1',quantity='1',price='100',interval_months='3',start_date=self.today,version='2',change_reason='Intervall ändern')
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,400)
        values.update(interval_months='1',end_date=self.today)
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,400)

    def test_rights_cover_full_period_and_can_be_deactivated(self):
        self.post('/products/new',self.product(name='Daten',kind='data',source='purchased'))
        self.rights(start_date=self.due)
        cid = self.subscription(product_id='2')
        self.assertEqual(self.bill(cid).status_code,400)
        self.post('/data-rights/1/edit',dict(product_id='2',name='Recht',start_date=self.today,end_date=(date.today()+timedelta(days=366)).isoformat(),redistribution='on',active='on'))
        self.assertEqual(self.client.get('/data-rights/1/edit').status_code,200)
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.client.get('/data-rights').status_code,200)

    def test_rights_contract_partner_and_product_validation(self):
        self.post('/products/new',self.product(name='Daten',kind='data',source='purchased'))
        cid = self.subscription(direction='purchase',partner_id='2',product_id='2')
        self.rights(purchase_contract_id=str(cid),supplier_id='2')
        bad = self.post('/data-rights/new',dict(product_id='2',name='Falsch',purchase_contract_id=str(cid),supplier_id='1',active='on'))
        self.assertEqual(bad.status_code,400)
        values = dict(title='Test',partner_id='2',status='active',product_id='1',quantity='1',price='100',interval_months='1',start_date=self.today,version='1',change_reason='Produkt ersetzen')
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,400)


# unittest otherwise discovers inherited ERPTest methods twice.
for name in list(vars(test_erp.ERPTest)):
    if name.startswith('test_'):
        setattr(ContractTest,name,None)


class MigrationTest(unittest.TestCase):
    def test_legacy_data_migration_and_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'legacy.sqlite3'
            connection = sqlite3.connect(path)
            schema = Path('erp/schema.sql').read_text(encoding='utf-8').split('CREATE TABLE IF NOT EXISTS contracts')[0]
            connection.executescript(schema)
            connection.execute("INSERT INTO partners(name,role,address) VALUES ('Alt','both','Adresse')")
            connection.execute("INSERT INTO products(name,kind,price_cents,source,supplier_id,redistribution,rights,license_end) VALUES ('Altdaten','data',10000,'purchased',1,1,'Alter Lizenztext','2030-12-31')")
            connection.execute("INSERT INTO subscriptions(partner_id,product_id,quantity_milli,price_cents,interval_months,start_date,next_date) VALUES (1,1,1000,10000,1,'2026-01-01','2026-12-01')")
            connection.execute("INSERT INTO documents(kind,partner_id,issue_date,due_date,service_start,service_end,subscription_id,period_start,status,number) VALUES ('invoice',1,'2026-11-01','2026-11-15','2026-11-01','2026-11-30',1,'2026-11-01','issued','RE-2026-00001')")
            connection.commit()
            connection.close()
            for _ in range(2):
                app = create_app({'TESTING':True,'SECRET_KEY':'test','DATABASE':str(path)})
                with app.app_context():
                    db = get_db()
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM contracts').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM contract_history').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM data_rights').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT contract_id FROM documents').fetchone()[0],1)
                    self.assertEqual(db.execute('SELECT scope FROM data_rights').fetchone()[0],'Alter Lizenztext')
                    self.assertEqual(db.execute('SELECT next_date FROM contracts').fetchone()[0],'2026-12-01')
                    self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
                client = app.test_client()
                test_erp.sign_in(client)
                self.assertEqual(client.get('/contracts/1').status_code,200)
