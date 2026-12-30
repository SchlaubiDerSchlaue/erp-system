import hashlib
import io
import json
import sqlite3
from erp import get_db, create_app
from erp.domain import document_totals
from erp.contracts import snapshot, contract_value
from erp.reports import cost_center_report
import test_erp


class ExtensionTest(test_erp.ERPTest):
    def edit_contract(self, cid, **changes):
        values = dict(title='Testvertrag',partner_id='1',status='active',product_id='1',quantity='1',price='100',interval_months='1',
                      start_date='2024-01-01',version=str(self.query('SELECT version FROM contracts WHERE id=?',(cid,))[0]['version']),change_reason='Vereinbarung geändert')
        return self.post(f'/contracts/{cid}/edit',dict(values,**changes))

    def test_structured_address_and_frozen_print(self):
        address = dict(name='Struktur GmbH',role='customer',street='Hauptstraße',house_number='8a',address_extra='Hinterhaus',
                       postal_code='00123',city='Berlin',region='Berlin',country_code='de',debtor_skr03='10001',debtor_skr04='10002')
        response = self.post('/partners/1/edit',address)
        self.assertEqual(response.status_code,302)
        partner = self.query('SELECT * FROM partners WHERE id=1')[0]
        self.assertEqual(partner['postal_code'],'00123')
        self.assertEqual(partner['country_code'],'DE')
        self.assertEqual(partner['address'],'Hauptstraße 8a\nHinterhaus\n00123 Berlin\nBerlin\nDE')
        doc = self.document()
        self.issue(doc)
        self.post('/partners/1/edit',dict(address,street='Neu',postal_code='99999'))
        page = self.client.get(f'/documents/{doc}').data.decode()
        self.assertIn('00123 Berlin',page)
        self.assertIn('10001',page)
        self.assertEqual(self.post('/partners/new',dict(name='Fehler',role='customer',street='X',city='Ort',country_code='Deutschland')).status_code,400)
        self.assertEqual(self.query('SELECT address FROM partners WHERE id=2')[0]['address'],'Lieferstraße 1')

    def test_daily_line_lifetime_and_price_segments(self):
        cid = self.subscription(start_date='2024-01-01',end_date='2024-01-31',price='310',line_key='days',line_start='2024-01-11',line_end='2024-01-25',
                                schedule_present_days='1',price_from_days=['2024-01-15'],price_to_days=['2024-01-20'],period_price_days=['620'])
        self.assertEqual(self.bill(cid).status_code,302)
        lines = self.query('SELECT * FROM document_lines ORDER BY id')
        self.assertEqual([(r['billing_days'],r['period_days'],r['price_cents']) for r in lines],[(4,31,31000),(6,31,62000),(5,31,31000)])
        with self.app.app_context():
            self.assertEqual(document_totals(1)['net'],21000)
            self.assertEqual(contract_value(cid,'2024-01-16'),62000)
            self.assertEqual(contract_value(cid,'2024-01-26'),0)
        self.assertIn('6/31 Kalendertage',self.client.get('/documents/1').data.decode())
        first = json.loads(self.query('SELECT snapshot FROM contract_history WHERE version=1')[0]['snapshot'])
        self.assertEqual(first['lines'][0]['price_periods'][0]['price_cents'],62000)

    def test_leap_year_and_truncated_contract_use_nominal_days(self):
        cid = self.subscription(start_date='2024-02-01',termination_date='2024-02-10',price='290')
        self.assertEqual(self.bill(cid).status_code,302)
        with self.app.app_context():
            self.assertEqual(document_totals(1)['net'],10000)
        line = self.query('SELECT * FROM document_lines')[0]
        self.assertEqual((line['billing_days'],line['period_days']),(10,29))

    def test_oneoff_is_prorated_across_finite_contract(self):
        cid = self.subscription(start_date='2024-01-01',end_date='2024-01-31',interval_months='0',price='310',line_start='2024-01-16')
        self.bill(cid)
        with self.app.app_context():
            self.assertEqual(document_totals(1)['net'],16000)
        self.assertIsNone(self.query('SELECT next_date FROM contracts')[0]['next_date'])

    def test_overlapping_prices_roll_back_and_stable_lines_reorder(self):
        cid = self.subscription(start_date='2024-01-01',product_id=['1','1'],quantity=['1','2'],price=['100','200'],line_key=['alpha','beta'],
                                schedule_present_alpha='1',price_from_alpha=['2024-01-15'],price_to_alpha=['2024-01-20'],period_price_alpha=['150'])
        before = self.query('SELECT id,line_key FROM contract_lines ORDER BY position')
        bad = self.edit_contract(cid,product_id=['1','1'],quantity=['1','2'],price=['100','200'],line_key=['alpha','beta'],schedule_present_alpha='1',
                                 price_from_alpha=['2024-01-15','2024-01-20'],price_to_alpha=['2024-01-20',''],period_price_alpha=['150','200'])
        self.assertEqual(bad.status_code,400)
        self.assertEqual(len(self.query('SELECT * FROM contract_history')),1)
        self.assertEqual(self.edit_contract(cid,product_id=['1','1'],quantity=['2','1'],price=['200','100'],line_key=['beta','alpha']).status_code,302)
        self.assertEqual(self.query('SELECT id,line_key FROM contract_lines ORDER BY position'),list(reversed(before)))
        self.assertEqual(len(self.query('SELECT * FROM contract_line_prices')),1)
        self.assertEqual(self.client.get(f'/contracts/{cid}/edit').status_code,200)

    def test_empty_period_advances_without_document_and_survives_edit(self):
        cid = self.subscription(start_date='2024-01-01',line_start='2024-03-01',line_end='2024-03-15',price='310')
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.query('SELECT * FROM documents'),[])
        self.assertEqual(self.query('SELECT next_date FROM contracts')[0]['next_date'],'2024-02-01')
        self.assertEqual(self.edit_contract(cid,price='310').status_code,302)
        self.assertEqual(self.query('SELECT next_date FROM contracts')[0]['next_date'],'2024-02-01')
        self.bill(cid)
        self.bill(cid)
        with self.app.app_context():
            self.assertEqual(document_totals(1)['net'],15000)
        self.assertEqual(self.query('SELECT period_start FROM documents')[0]['period_start'],'2024-03-01')

    def test_contract_attachments_history_download_and_backup(self):
        cid = self.subscription()
        content = b'%PDF-1.4\ncontract test'
        result = self.post(f'/contracts/{cid}/attachments',dict(version='1',attachment=(io.BytesIO(content),'../Vertrag.pdf'),description='Unterschrieben'))
        self.assertEqual(result.status_code,302)
        metadata = self.query('SELECT id,filename,sha256,contract_version FROM contract_attachments')[0]
        self.assertEqual(metadata['filename'],'Vertrag.pdf')
        self.assertEqual(metadata['sha256'],hashlib.sha256(content).hexdigest())
        self.assertEqual(metadata['contract_version'],2)
        with self.client.get(f'/contracts/{cid}/attachments/1') as download:
            self.assertEqual(download.data,content)
            self.assertIn('attachment',download.headers['Content-Disposition'])
        self.assertEqual(self.client.get('/contracts/999/attachments/1').status_code,404)
        old = json.loads(self.query('SELECT snapshot FROM contract_history WHERE version=1')[0]['snapshot'])
        new = json.loads(self.query('SELECT snapshot FROM contract_history WHERE version=2')[0]['snapshot'])
        self.assertEqual(old['attachments'],[])
        self.assertEqual(new['attachments'][0]['filename'],'Vertrag.pdf')
        self.assertNotIn('content',new['attachments'][0])
        for version,name in [('1','Stale.pdf'),('2','Invalid.exe')]:
            self.assertEqual(self.post(f'/contracts/{cid}/attachments',dict(version=version,attachment=(io.BytesIO(b'x'),name))).status_code,400)
        self.assertEqual(len(self.query('SELECT id FROM contract_attachments')),1)
        with self.post('/backup',{}) as response:
            backup = sqlite3.connect(':memory:')
            try:
                backup.deserialize(response.data)
                self.assertEqual(backup.execute('SELECT content FROM contract_attachments').fetchone()[0],content)
            finally:
                backup.close()
        self.assertEqual(self.client.get(f'/contracts/{cid}').status_code,200)

    def test_attachment_size_limit(self):
        cid = self.subscription()
        response = self.post(f'/contracts/{cid}/attachments',dict(version='1',attachment=(io.BytesIO(b'x'*(10*1024*1024+1)),'large.pdf')))
        self.assertEqual(response.status_code,400)
        response.close()
        response.request.environ['wsgi.input'].close()
        self.assertEqual(self.query('SELECT id FROM contract_attachments'),[])
        self.assertEqual(self.query('SELECT version FROM contracts')[0]['version'],1)

    def test_skr_switching_country_rule_and_frozen_coding(self):
        self.post('/partners/1/edit',dict(name='Kunde',role='customer',street='Straße',house_number='1',postal_code='10000',city='Berlin',country_code='DE',debtor_skr03='10001',debtor_skr04='10004'))
        values = self.product(revenue_skr03='8400',revenue_skr04='4400',expense_skr03='3100',expense_skr04='5900',rules_present='1',
                              rule_chart=['SKR03','SKR04','SKR04'],rule_direction=['sale','sale','sale'],rule_country=['','DE',''],
                              rule_tax_case=['standard','standard','standard'],rule_account=['8401','4401','4402'],rule_vat=['19','19','7'],rule_tax_code=['S3','S4-DE','S4'])
        self.assertEqual(self.post('/products/1/edit',values).status_code,302)
        first = self.document()
        self.issue(first)
        self.post('/settings',dict(name='Test GmbH',address='Adresse',payment_days='14',account_chart='SKR04'))
        second = self.document()
        self.issue(second)
        records = self.query('SELECT account,account_chart,tax_code,vat_bp FROM document_lines ORDER BY id')
        self.assertEqual([(r['account'],r['account_chart'],r['tax_code'],r['vat_bp']) for r in records],[('8401','SKR03','S3',1900),('4401','SKR04','S4-DE',1900)])
        self.assertEqual(self.query('SELECT partner_account FROM documents ORDER BY id'),[{'partner_account':'10001'},{'partner_account':'10004'}])
        purchase = self.document(kind='purchase',partner_id='2')
        self.assertEqual(self.query('SELECT account FROM document_lines WHERE document_id=?',(purchase,))[0]['account'],'5900')
        self.post('/products/1/edit',self.product(revenue_skr04='9999'))
        self.assertEqual(self.query('SELECT account FROM document_lines WHERE document_id=?',(second,))[0]['account'],'4401')

    def test_nonstandard_tax_needs_explicit_rule_and_country(self):
        fields = dict(kind='invoice',partner_id='1',product_id='1',quantity='1',price='100',issue_date=self.today,due_date=self.due,tax_case='eu_b2b')
        self.assertEqual(self.post('/documents/new',fields).status_code,400)
        self.post('/partners/1/edit',dict(name='Kunde',role='customer',street='Ring',city='Wien',country_code='AT'))
        self.assertEqual(self.post('/documents/new',fields).status_code,400)
        values = self.product(rules_present='1',rule_chart='SKR03',rule_direction='sale',rule_country='AT',rule_tax_case='eu_b2b',rule_account='8336',rule_vat='0',rule_tax_code='RC')
        self.assertEqual(self.post('/products/1/edit',values).status_code,302)
        self.assertEqual(self.post('/documents/new',fields).status_code,302)
        self.assertEqual(self.query('SELECT vat_bp FROM document_lines')[0]['vat_bp'],0)
        cid = self.subscription(tax_case='eu_b2b')
        self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.query('SELECT account FROM document_lines ORDER BY id DESC')[0]['account'],'8336')

    def test_draft_keeps_partner_country_consistent_with_coding(self):
        self.post('/partners/1/edit',dict(name='Kunde',role='customer',street='Ring',city='Wien',country_code='AT'))
        self.post('/products/1/edit',self.product(rules_present='1',rule_chart='SKR03',rule_direction='sale',rule_country='AT',rule_tax_case='eu_b2b',rule_account='8336',rule_vat='0',rule_tax_code='RC'))
        doc = self.document(tax_case='eu_b2b')
        self.post('/partners/1/edit',dict(name='Kunde',role='customer',street='Platz',city='Berlin',country_code='DE'))
        self.assertEqual(self.issue(doc).status_code,302)
        result = self.query('SELECT partner_snapshot FROM documents WHERE id=?',(doc,))[0]
        self.assertEqual(json.loads(result['partner_snapshot'])['country_code'],'AT')
        self.assertEqual(self.query('SELECT vat_bp FROM document_lines')[0]['vat_bp'],0)

    def test_data_right_covers_actual_line_lifetime_not_price_fragments(self):
        self.post('/products/new',self.product(name='Daten',kind='data',source='purchased'))
        self.rights(start_date='2024-01-11',end_date='2024-01-20')
        self.rights(start_date='2024-01-21',end_date='2024-01-25')
        cid = self.subscription(start_date='2024-01-01',product_id='2',line_start='2024-01-11',line_end='2024-01-25',line_key='right-window',
                                **{'schedule_present_right-window':'1','price_from_right-window':'2024-01-21','price_to_right-window':'','period_price_right-window':'200'})
        self.assertEqual(self.bill(cid).status_code,400)
        self.assertEqual(self.query('SELECT * FROM documents'),[])
        self.post('/data-rights/1/edit',dict(product_id='2',name='Volles Recht',start_date='2024-01-11',end_date='2024-01-25',redistribution='on',active='on'))
        self.assertEqual(self.bill(cid).status_code,302)

    def test_cost_report_uses_issued_snapshots_and_exports(self):
        self.post('/products/1/edit',self.product(kost1='SW',kost2='API'))
        sale = self.document(price=['100'])
        self.issue(sale)
        self.document(price=['999'])  # Draft is excluded.
        quote = self.document(kind='quote',price=['888'])
        self.issue(quote)
        purchase = self.document(kind='purchase',partner_id='2',price=['25'])
        self.issue(purchase)
        void = self.document(price=['777'])
        self.issue(void)
        self.post(f'/documents/{void}/action',dict(action='void',reason='Test'))
        self.post('/products/1/edit',self.product(kost1='=SUM(1)',kost2='NEW'))
        other = self.document(price=['10'])
        self.issue(other)
        with self.app.app_context():
            report = cost_center_report(kost1='SW')
            self.assertEqual(report['totals'],dict(revenue_cents=10000,cost_cents=2500,margin_cents=7500,line_count=2))
            all_rows = cost_center_report(group_by='kost1')
            self.assertEqual(all_rows['totals']['revenue_cents'],11000)
        self.assertEqual(self.client.get('/reports/cost-centers').status_code,200)
        self.assertEqual(self.client.get('/reports/cost-centers?group_by=invalid').status_code,400)
        self.assertEqual(self.client.get('/reports/cost-centers?start_date=2025-01-01&end_date=2024-01-01').status_code,400)
        with self.client.get('/reports/cost-centers?format=csv') as response:
            self.assertEqual(response.status_code,200)
            self.assertIn("'=SUM(1)",response.data.decode('utf-8-sig'))
        self.assertEqual(self.client.get('/reports/cost-centers?filter_kost1=1&kost1=SW').status_code,200)

    def test_version_two_upgrade_is_idempotent_and_preserves_issued_amount(self):
        cid = self.subscription(start_date='2024-01-01',end_date='2024-01-10')
        # Simulate an already issued pre-extension full-price line.
        doc = self.document()
        self.issue(doc)
        original = self.query('SELECT partner_snapshot FROM documents')[0]
        with self.app.app_context():
            db = get_db()
            db.execute('PRAGMA user_version=2')
            db.commit()
        for _ in range(2):
            restarted = create_app(dict(TESTING=True,SECRET_KEY='test',DATABASE=self.app.config['DATABASE']))
            with restarted.app_context():
                self.assertEqual(get_db().execute('PRAGMA user_version').fetchone()[0],4)
                self.assertEqual(document_totals(doc)['net'],10000)
                self.assertEqual(get_db().execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.query('SELECT partner_snapshot FROM documents')[0],original)
        self.assertEqual(len(self.query('SELECT * FROM contract_history WHERE contract_id=?',(cid,))),1)


for name in list(vars(test_erp.ERPTest)):
    if name.startswith('test_'):
        setattr(ExtensionTest,name,None)
