"""Computed notice deadlines, contract lists and monthly planning."""
from datetime import date, timedelta
from erp.contracts import expired, notice
from erp.domain import add_months, document_totals
from erp.planning import plan
import test_erp


def contract(**changes):
    return dict(dict(status='active',end_date='2027-06-30',notice_deadline=None,notice_days=3,notice_unit='months',cancellation_date=None,
                     termination_date=None,auto_renew=0,renewal_months=0),**changes)


class PlanningTest(test_erp.ERPTest):
    def plan(self, *args, **kwargs):
        with self.app.app_context():
            return plan(*args,**kwargs)

    def revenue(self, *args, **kwargs):
        return [month['revenue_cents'] for month in self.plan(*args,**kwargs)['months']]

    def test_notice_deadline(self):
        for changes,expected in [({},'2027-03-31'),(dict(end_date='2027-06-15'),'2027-03-15'),(dict(end_date='2028-05-31'),'2028-02-29'),(dict(end_date='2027-12-31',notice_days=1),'2027-11-30'),
                                 (dict(notice_days=30,notice_unit='days'),'2027-05-31'),(dict(notice_days=6,notice_unit='weeks'),'2027-05-19'),(dict(notice_deadline='2027-01-15'),'2027-01-15'),
                                 (dict(end_date=None),None),(dict(notice_days=0),None),(dict(termination_date='2027-06-30'),None),(dict(status='terminated'),None)]:
            with self.subTest(**changes):
                self.assertEqual(notice(contract(**changes),'2027-01-01')['deadline'],expected)
        self.assertEqual(notice(contract(),'2027-05-01')['deadline'],'2027-03-31')  # Missed, but still visible.
        self.assertIsNone(notice(contract(),'2027-07-01')['deadline'])

    def test_notice_follows_automatic_renewal(self):
        item = contract(auto_renew=1,renewal_months=12)
        self.assertEqual(notice(item,'2027-03-31'),dict(deadline='2027-03-31',computed=True,term_end='2027-06-30'))
        self.assertEqual(notice(item,'2027-04-01'),dict(deadline='2028-03-31',computed=True,term_end='2028-06-30'))
        self.assertEqual(notice(item,'2030-01-01')['term_end'],'2030-06-30')
        monthly = contract(end_date='2027-01-31',notice_days=1,renewal_months=1,auto_renew=1)
        self.assertEqual(notice(monthly,'2027-02-15')['deadline'],'2027-02-28')
        self.assertTrue(expired(item,'2027-07-01'))

    def test_auto_renew_needs_term(self):
        base = dict(direction='sale',title='T',status='active',partner_id='1',product_id='1',quantity='1',price='1',interval_months='1',start_date='2026-01-01',auto_renew='on')
        self.assertEqual(self.post('/contracts/new',base).status_code,400)
        self.assertEqual(self.post('/contracts/new',dict(base,end_date='2026-12-31')).status_code,400)
        self.assertEqual(self.post('/contracts/new',dict(base,end_date='2026-12-31',renewal_months='12',notice_unit='jahre')).status_code,400)
        self.assertEqual(self.post('/contracts/new',dict(base,end_date='2026-12-31',renewal_months='12')).status_code,302)

    def test_plan_matches_billing(self):
        cid = self.subscription(start_date='2024-01-15',end_date='2024-04-30',price='310',line_key='x',schedule_present_x='1',
                                price_from_x=['2024-02-20'],price_to_x=['2024-03-05'],period_price_x=['620'])
        planned = self.revenue('2024-01-01','2024-06-30')
        for _ in range(4):
            self.assertEqual(self.bill(cid).status_code,302)
        self.assertEqual(self.bill(cid).status_code,400)
        with self.app.app_context():
            billed = [document_totals(row['id'])['net'] for row in self.query('SELECT id FROM documents ORDER BY period_start')]
        self.assertEqual(planned,billed+[0,0])

    def test_intervals_renewal_drafts_and_direction(self):
        self.subscription(start_date='2024-02-10',interval_months='3',price='300')
        self.assertEqual(self.revenue('2024-01-01','2024-08-01'),[0,30000,0,0,30000,0,0,30000])
        self.subscription(start_date='2024-01-01',end_date='2024-02-29',price='10',auto_renew='on',renewal_months='2')
        self.assertEqual(self.revenue('2024-01-01','2024-04-01'),[1000,31000,1000,1000])
        self.subscription(start_date='2024-01-20',interval_months='0',price='7',status='draft')
        self.assertEqual(self.revenue('2024-01-01','2024-01-01'),[1000])
        self.assertEqual(self.revenue('2024-01-01','2024-01-01',include_drafts=True),[1700])
        self.subscription(direction='purchase',partner_id='2',start_date='2024-01-01',price='4',kost1='EK')
        report = self.plan('2024-01-01','2024-01-01')
        self.assertEqual(report['totals'],dict(revenue_cents=1000,cost_cents=400,margin_cents=600))
        self.assertEqual(self.plan('2024-01-01','2024-01-01',direction='purchase')['totals']['revenue_cents'],0)
        self.assertEqual(len(self.plan('2024-01-01','2024-12-01',kost1='EK')['items']),12)
        for bad in [('2024-02-01','2024-01-01'),('2024-01-01','2034-01-01'),('quatsch',None)]:
            with self.assertRaises(ValueError):
                self.plan(*bad)

    def test_planning_page_and_csv(self):
        self.subscription(title='=Formel')
        self.assertIn('=Formel',self.client.get('/planning').data.decode())
        with self.client.get('/planning?format=csv') as response:
            text = response.data.decode('utf-8-sig')
        self.assertIn("'=Formel",text)
        self.assertEqual(len(text.strip().splitlines()),13)
        self.assertEqual(self.client.get('/planning?start_date=2024-02-01&end_date=2024-01-01').status_code,400)

    def test_contract_list_filters_sorting_and_exports(self):
        soon = (date.today()+timedelta(days=50)).isoformat()
        self.subscription(title='Beta',end_date=soon,notice_days='30')
        self.subscription(title='alpha',status='paused')
        self.subscription(title='Alt',start_date='2020-01-01',end_date='2020-12-31')
        def titles(query):
            page = self.client.get('/contracts?'+query)
            self.assertEqual(page.status_code,200)
            text = page.data.decode()
            return [t for t in sorted(('Beta','alpha','Alt'),key=lambda t:text.find(f'· {t}<')) if f'· {t}<' in text]
        self.assertEqual(titles('sort=title&order=asc'),['alpha','Alt','Beta'])
        self.assertEqual(titles('sort=end&order=asc'),['Alt','Beta','alpha'])
        self.assertEqual(titles('sort=end&order=desc'),['Beta','Alt','alpha'])
        self.assertEqual(titles('status=paused'),['alpha'])
        self.assertEqual(titles('due=30'),['Beta'])
        self.assertEqual(titles('due=now'),[])
        self.assertEqual(titles('due=expired'),['Alt'])
        for bad in ['due=x','sort=x','status=x','direction=x','order=x']:
            self.assertEqual(self.client.get('/contracts?'+bad).status_code,404)
        for path,count in [('export.csv?due=30',2),('lines.csv',4)]:
            with self.client.get('/contracts/'+path) as response:
                self.assertEqual(len(response.data.decode('utf-8-sig').strip().splitlines()),count)
        page = self.client.get('/').data.decode()
        self.assertIn('berechnet',page)
        self.assertIn('Laufzeit abgelaufen',page)
        self.assertIn('berechnet zum Laufzeitende',self.client.get('/contracts/1').data.decode())

    def test_add_months_backwards(self):
        self.assertEqual(add_months('2027-01-31',-1),'2026-12-31')


for name in list(vars(test_erp.ERPTest)):
    if name.startswith('test_'):
        setattr(PlanningTest,name,None)
