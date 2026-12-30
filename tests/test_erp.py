import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from erp import create_app, get_db
from erp.auth import has_users
from erp.domain import add_months, document_totals, number


PASSWORD = 'test-passwort-1'


def sign_in(client, username='admin'):
    """Create the first administrator if needed, log in and return the CSRF token."""
    client.get('/login',follow_redirects=True)
    with client.session_transaction() as session:
        token = session['csrf_token']
    with client.application.app_context():
        path = '/login' if has_users() else '/setup'
    response = client.post(path,data=dict(username=username,password=PASSWORD,password_repeat=PASSWORD,csrf_token=token))
    assert response.status_code==302, response.data.decode()
    with client.session_transaction() as session:
        return session['csrf_token']


class ERPTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test-only', 'DATABASE': str(Path(self.directory.name)/'test.sqlite3')})
        self.client = self.app.test_client()
        self.csrf = sign_in(self.client)
        self.today = date.today().isoformat()
        self.due = (date.today()+timedelta(days=14)).isoformat()
        self.post('/settings', dict(name='Test GmbH',address='Teststraße 1\n10115 Berlin',payment_days='14'))
        self.post('/partners/new', dict(name='Kunde',role='customer',address='Kundenstraße 1',email='kunde@example.test'))
        self.post('/partners/new', dict(name='Lieferant',role='supplier',address='Lieferstraße 1'))
        self.post('/products/new', self.product())

    def tearDown(self):
        self.directory.cleanup()

    def post(self, path, data):
        return self.client.post(path, data=dict(data,csrf_token=self.csrf))

    def product(self, **changes):
        values = dict(name='Software',kind='software',source='own',price='100',cost='20',vat='19',unit='Lizenz')
        return dict(values,**changes)

    def query(self, sql, params=()):
        with self.app.app_context():
            return [dict(row) for row in get_db().execute(sql,params)]

    def document(self, **changes):
        values = dict(kind='invoice',partner_id='1',product_id=['1'],quantity=['1'],price=['100'],issue_date=self.today,due_date=self.due)
        response = self.post('/documents/new',dict(values,**changes))
        self.assertEqual(response.status_code,302,response.data.decode())
        return self.query('SELECT MAX(id) AS id FROM documents')[0]['id']

    def issue(self, doc_id):
        return self.post(f'/documents/{doc_id}/action',dict(action='issue'))

    def subscription(self, **changes):
        values = dict(direction='sale',title='Testvertrag',status='active',partner_id='1',product_id='1',quantity='1',price='100',interval_months='1',start_date=self.today)
        response = self.post('/contracts/new',dict(values,**changes))
        self.assertEqual(response.status_code,302,response.data.decode())
        return self.query('SELECT MAX(id) AS id FROM contracts')[0]['id']

    def bill(self, contract_id):
        version = self.query('SELECT version FROM contracts WHERE id=?',(contract_id,))[0]['version']
        return self.post(f'/contracts/{contract_id}/bill',dict(version=str(version)))

    def rights(self, **changes):
        values = dict(product_id='2',name='Datenlizenz',redistribution='on',active='on')
        response = self.post('/data-rights/new',dict(values,**changes))
        self.assertEqual(response.status_code,302,response.data.decode())

    def test_empty_and_populated_pages_render(self):
        doc_id = self.document()
        self.subscription()
        paths = ['/', '/partners','/partners/1/edit','/products','/products/1/edit','/products/new','/documents','/documents?kind=quote','/documents?kind=purchase','/documents/new','/documents/new?kind=purchase',f'/documents/{doc_id}','/contracts','/contracts?direction=purchase','/contracts/new','/contracts/1','/contracts/1/edit','/data-rights','/data-rights/new','/settings','/static/app.js','/static/app.css']
        for path in paths:
            with self.subTest(path=path):
                with self.client.get(path) as response:
                    self.assertEqual(response.status_code,200)

    def test_invoice_rounding_and_partial_payment(self):
        doc_id = self.document(quantity=['1.005'],price=['19.99'])
        self.assertEqual(self.issue(doc_id).status_code,302)
        with self.app.app_context():
            totals = document_totals(doc_id)
            self.assertEqual((totals['net'],totals['tax'],totals['gross']),(2009,382,2391))
        result = self.post(f'/documents/{doc_id}/payments',dict(amount='10',payment_date=self.today))
        self.assertEqual(result.status_code,302)
        page = self.client.get(f'/documents/{doc_id}').data.decode()
        self.assertIn('Teilbezahlt',page)
        self.assertIn('13,91 €',page)
        self.assertEqual(self.post(f'/documents/{doc_id}/payments',dict(amount='13.92',payment_date=self.today)).status_code,400)
        self.assertEqual(len(self.query('SELECT * FROM payments')),1)
        self.post(f'/documents/{doc_id}/payments',dict(amount='13.91',payment_date=self.today))
        self.assertIn('Bezahlt',self.client.get(f'/documents/{doc_id}').data.decode())

    def test_multiple_lines_tax_group_rounding(self):
        doc_id = self.document(product_id=['1','1'],quantity=['1','1'],price=['0.03','0.03'])
        with self.app.app_context():
            self.assertEqual(document_totals(doc_id)['tax'],1)

    def test_frozen_snapshots_and_duplicate_issue(self):
        doc_id = self.document()
        self.issue(doc_id)
        original = self.query('SELECT * FROM documents WHERE id=?',(doc_id,))[0]
        self.post('/partners/1/edit',dict(name='Neuer Name',role='customer',address='Andere Adresse'))
        self.post('/products/1/edit',self.product(name='Andere Software',price='999'))
        self.post('/settings',dict(name='Neuer Firmenname',address='Neue Firmenadresse',payment_days='30'))
        page = self.client.get(f'/documents/{doc_id}').data.decode()
        self.assertIn('Kundenstraße 1',page)
        self.assertIn('Teststraße 1',page)
        self.assertIn('100,00 €',page)
        self.assertEqual(self.issue(doc_id).status_code,400)
        self.assertEqual(self.query('SELECT * FROM counters')[0]['value'],1)
        self.assertEqual(self.query('SELECT number FROM documents')[0]['number'],original['number'])

    def test_quote_conversion_is_unique(self):
        doc_id = self.document(kind='quote')
        self.issue(doc_id)
        self.post(f'/documents/{doc_id}/action',dict(action='accepted'))
        first = self.post(f'/documents/{doc_id}/action',dict(action='convert'))
        second = self.post(f'/documents/{doc_id}/action',dict(action='convert'))
        self.assertEqual(first.location,second.location)
        self.assertEqual(len(self.query("SELECT * FROM documents WHERE kind='invoice'")),1)

    def test_purchase_supplier_role_and_payment(self):
        wrong = self.post('/documents/new',dict(kind='purchase',partner_id='1',product_id='1',quantity='1',price='20',issue_date=self.today,due_date=self.due))
        self.assertEqual(wrong.status_code,400)
        doc_id = self.document(kind='purchase',partner_id='2',price=['20'])
        self.assertEqual(self.issue(doc_id).status_code,302)
        self.assertEqual(self.post(f'/documents/{doc_id}/payments',dict(amount='23.80',payment_date=self.today)).status_code,302)

    def test_data_license_blocks_sales_and_allows_purchase(self):
        self.post('/products/new',self.product(name='Datensatz',kind='data',source='purchased',supplier_id='2'))
        doc_id = self.document(product_id=['2'])
        self.assertEqual(self.issue(doc_id).status_code,400)
        self.assertEqual(self.query('SELECT status FROM documents WHERE id=?',(doc_id,))[0]['status'],'draft')
        self.assertEqual(self.query('SELECT * FROM counters'),[])
        purchase = self.document(kind='purchase',partner_id='2',product_id=['2'])
        self.assertEqual(self.issue(purchase).status_code,302)

    def test_expiring_license_rolls_back_subscription(self):
        self.post('/products/new',self.product(name='Datensatz',kind='data',source='purchased',supplier_id='2',redistribution='on',license_end=self.today))
        self.rights(end_date=self.today)
        sub_id = self.subscription(product_id='2')
        response = self.bill(sub_id)
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.query('SELECT * FROM documents'),[])
        self.assertEqual(self.query('SELECT next_date FROM contracts')[0]['next_date'],self.today)

    def test_subscription_issues_once_and_advances(self):
        sub_id = self.subscription()
        first = self.bill(sub_id)
        self.assertEqual(first.status_code,302)
        second = self.bill(sub_id)
        self.assertEqual(second.status_code,400)
        docs = self.query('SELECT * FROM documents')
        self.assertEqual(len(docs),1)
        self.assertEqual(docs[0]['status'],'issued')
        self.assertEqual(docs[0]['service_start'],self.today)
        self.assertEqual(self.query('SELECT next_date FROM contracts')[0]['next_date'],add_months(self.today,1))

    def test_subscription_pause_and_cancel(self):
        sub_id = self.subscription()
        values = dict(title='Testvertrag',partner_id='1',product_id='1',quantity='1',price='100',interval_months='1',start_date=self.today,version='1',status='paused',change_reason='Pause vereinbart')
        self.assertEqual(self.post(f'/contracts/{sub_id}/edit',values).status_code,302)
        self.assertEqual(self.bill(sub_id).status_code,400)
        values.update(version='2',status='active',change_reason='Fortsetzung')
        self.assertEqual(self.post(f'/contracts/{sub_id}/edit',values).status_code,302)
        values.update(version='3',status='terminated',change_reason='Sofort beendet')
        self.assertEqual(self.post(f'/contracts/{sub_id}/edit',values).status_code,302)
        self.assertEqual(self.bill(sub_id).status_code,400)

    def test_month_end_and_leap_year(self):
        self.assertEqual(add_months('2024-01-31',1),'2024-02-29')
        self.assertEqual(add_months('2024-02-29',1,31),'2024-03-31')
        self.assertEqual(add_months('2024-02-29',12),'2025-02-28')

    def test_invalid_money_is_rejected(self):
        for value in ['NaN','Infinity','-1','1.001','1e999','1e99999999','abc']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                number(value)
        self.assertEqual(number('12,34'),1234)

    def test_csrf_and_invalid_dates(self):
        self.assertEqual(self.client.post('/partners/new',data={'name':'X'}).status_code,400)
        self.assertEqual(self.client.get('/not-found').status_code,404)
        self.assertEqual(self.client.get('/documents?kind=invalid').status_code,404)
        response = self.post('/documents/new',dict(kind='invoice',partner_id='1',product_id='1',quantity='1',price='100',issue_date=self.today,due_date='2020-01-01'))
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.query('SELECT * FROM documents'),[])

    def test_archive_preserves_existing_document_and_blocks_new(self):
        doc_id = self.document()
        self.issue(doc_id)
        self.post('/products/1/archive',{})
        self.assertEqual(self.client.get(f'/documents/{doc_id}').status_code,200)
        response = self.post('/documents/new',dict(kind='invoice',partner_id='1',product_id='1',quantity='1',price='100',issue_date=self.today,due_date=self.due))
        self.assertEqual(response.status_code,400)

    def test_void_unpaid_invoice_and_reject_paid_void(self):
        first = self.document()
        self.issue(first)
        self.assertEqual(self.post(f'/documents/{first}/action',dict(action='void',reason='Fehler')).status_code,302)
        self.assertEqual(self.post(f'/documents/{first}/payments',dict(amount='1',payment_date=self.today)).status_code,400)
        second = self.document()
        self.issue(second)
        self.post(f'/documents/{second}/payments',dict(amount='1',payment_date=self.today))
        self.assertEqual(self.post(f'/documents/{second}/action',dict(action='void',reason='Fehler')).status_code,400)

    def test_backup_is_consistent_and_csv_formula_safe(self):
        self.post('/partners/1/edit',dict(name='=HYPERLINK("bad")',role='customer',address='Adresse'))
        self.document()
        csv = self.client.get('/export/documents.csv')
        self.assertIn("'=HYPERLINK",csv.data.decode('utf-8-sig'))
        backup = self.post('/backup',{})
        self.assertEqual(backup.status_code,200)
        connection = sqlite3.connect(':memory:')
        try:
            connection.deserialize(backup.data)
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM documents').fetchone()[0],1)
        finally:
            connection.close()

    def test_demo_guard(self):
        result = self.app.test_cli_runner().invoke(args=['seed-demo'])
        self.assertNotEqual(result.exit_code,0)
        self.assertEqual(len(self.query('SELECT * FROM partners')),2)

    def test_non_ascii_csrf_rejected(self):
        response = self.client.post('/settings',data={'csrf_token':'ä'})
        self.assertEqual(response.status_code,400)

    def test_archived_customer_blocks_issue(self):
        doc_id = self.document()
        self.post('/partners/1/archive',{})
        self.assertEqual(self.issue(doc_id).status_code,400)
        self.assertEqual(self.query('SELECT * FROM counters'),[])

    def test_empty_database_and_demo_seed(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app({'TESTING':True,'SECRET_KEY':'test','DATABASE':str(Path(directory)/'empty.sqlite3')})
            with app.test_client() as client:
                sign_in(client)
                response = client.get('/')
                self.assertEqual(response.status_code,200)
                self.assertIn('Willkommen',response.data.decode())
                result = app.test_cli_runner().invoke(args=['seed-demo'])
                self.assertEqual(result.exit_code,0,result.output)
                for path in ['/','/documents/1','/contracts','/contracts/1','/products','/data-rights']:
                    with client.get(path) as response:
                        self.assertEqual(response.status_code,200)
                self.assertNotEqual(app.test_cli_runner().invoke(args=['seed-demo']).exit_code,0)


if __name__ == '__main__':
    unittest.main()
