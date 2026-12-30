import json
import asyncio
import sys
import tempfile
import unittest
from functools import wraps
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

from mcp import Client, StdioServerParameters
from erp import auth, create_app, get_db
from erp.mcp_server import create_mcp_server
from test_erp import PASSWORD, sign_in


def connected(test):
    """AnyIO connection scopes must be entered/exited inside the same test task."""
    @wraps(test)
    async def run(self):
        async with Client(self.server,raise_exceptions=True) as client:
            self.client = client
            await test(self)
    return run


class MCPTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 5.0
        self.tmp = tempfile.TemporaryDirectory()
        self.database = Path(self.tmp.name)/'mcp-test.sqlite3'
        self.app = create_app({'TESTING':True,'SECRET_KEY':'test-only','DATABASE':str(self.database)})
        seeded = self.app.test_cli_runner().invoke(args=['seed-demo'])
        self.assertEqual(seeded.exit_code,0,seeded.output)
        with self.app.app_context(), get_db():
            auth.create_user('admin',PASSWORD,'admin')
            self.token = auth.create_token(1,'Test','mcp','admin')
        self.server = create_mcp_server(self.app,allow_write=True,token=self.token)
        self.today = date.today().isoformat()

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def call(self, name, **args):
        result = await self.client.call_tool(name,args)
        self.assertFalse(result.is_error, str(result.content))
        return result.structured_content

    async def get(self,entity,record_id):
        return await self.call('erp_get',entity=entity,record_id=record_id)

    def query(self,sql,args=()):
        with self.app.app_context():
            return [dict(row) for row in get_db().execute(sql,args)]

    @connected
    async def test_catalog_and_readonly_mode(self):
        tools = (await self.client.list_tools()).tools
        self.assertEqual(len(tools),22)
        for tool in tools:
            self.assertFalse(tool.annotations.open_world_hint)
            if tool.name.startswith(('erp_create_','erp_update_')):
                self.assertFalse(tool.annotations.read_only_hint)
                self.assertTrue(tool.annotations.idempotent_hint)
        async with Client(create_mcp_server(self.app,token=self.token)) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            self.assertEqual(len(names),9)
            self.assertNotIn('erp_create_partner',names)
            info = await client.call_tool('erp_info',{})
            self.assertFalse(info.structured_content['write_enabled'])

    @connected
    async def test_reads_pagination_and_filter_validation(self):
        first = await self.call('erp_list',entity='products',limit=2)
        second = await self.call('erp_list',entity='products',limit=2,offset=first['next_offset'])
        self.assertEqual(first['total'],5)
        self.assertNotEqual(first['items'][0]['id'],second['items'][0]['id'])
        result = await self.call('erp_list',entity='partners',query="%' OR 1=1 --")
        self.assertEqual(result['total'],0)
        result = await self.client.call_tool('erp_list',dict(entity='partners',direction='sale'))
        self.assertTrue(result.is_error)
        result = await self.client.call_tool('erp_list',dict(entity='products',limit=1000))
        self.assertTrue(result.is_error)
        for entity in ('partners','products','contracts','documents','data_rights'):
            one = await self.get(entity,1)
            two = await self.get(entity,1)
            self.assertEqual(one['etag'],two['etag'])
        overview = await self.call('erp_overview')
        self.assertEqual(overview['currency'],'EUR')
        self.assertGreater(overview['receivables_cents'],0)

    @connected
    async def test_create_retry_and_conflicting_request_id(self):
        request = str(uuid4())
        args = dict(data=dict(name='MCP Kunde',role='customer',address='Berlin'),request_id=request)
        first = await self.call('erp_create_partner',**args)
        replay = await self.call('erp_create_partner',**args)
        self.assertEqual(first,replay)
        self.assertEqual(len(self.query("SELECT * FROM partners WHERE name='MCP Kunde'")),1)
        args['data']['name']='Anderer Kunde'
        conflict = await self.client.call_tool('erp_create_partner',args)
        self.assertTrue(conflict.is_error)
        self.assertEqual(len(self.query("SELECT * FROM partners WHERE name='Anderer Kunde'")),0)

    @connected
    async def test_partial_product_update_and_web_conflict(self):
        current = await self.get('products',1)
        updated = await self.call('erp_update_product',product_id=1,changes=dict(kost1='SW',price='599.95'),expected_etag=current['etag'],request_id=str(uuid4()))
        self.assertEqual(updated['record']['name'],current['record']['name'])
        self.assertEqual(updated['record']['price_cents'],59995)
        self.assertEqual(updated['record']['kost1'],'SW')
        stale = await self.client.call_tool('erp_update_product',dict(product_id=1,changes=dict(name='Soll nicht gespeichert werden'),expected_etag=current['etag'],request_id=str(uuid4())))
        self.assertTrue(stale.is_error)
        self.assertNotEqual(self.query('SELECT name FROM products WHERE id=1')[0]['name'],'Soll nicht gespeichert werden')
        invalid = await self.client.call_tool('erp_update_product',dict(product_id=1,changes=dict(price='-5'),expected_etag=updated['etag'],request_id=str(uuid4())))
        self.assertTrue(invalid.is_error)
        self.assertEqual(self.query('SELECT price_cents FROM products WHERE id=1')[0]['price_cents'],59995)
        # A web UI edit must also invalidate a previously read MCP etag.
        with self.app.test_client() as web:
            token = sign_in(web)
            web.post('/products/1/archive',data={'csrf_token':token})
        conflict = await self.client.call_tool('erp_update_product',dict(product_id=1,changes=dict(kost2='X'),expected_etag=updated['etag'],request_id=str(uuid4())))
        self.assertTrue(conflict.is_error)

    @connected
    async def test_partner_patch_and_archive(self):
        original = await self.get('partners',1)
        result = await self.call('erp_update_partner',partner_id=1,changes=dict(notes='Via MCP'),expected_etag=original['etag'],request_id=str(uuid4()))
        self.assertEqual(result['record']['name'],original['record']['name'])
        archived = await self.call('erp_set_active',entity='partners',record_id=1,active=False,expected_etag=result['etag'],request_id=str(uuid4()))
        self.assertEqual(archived['record']['active'],0)

    @connected
    async def test_contract_history_and_billing(self):
        created = await self.call('erp_create_contract',request_id=str(uuid4()),data=dict(direction='sale',title='MCP Vertrag',partner_id=1,status='active',start_date=self.today,lines=[dict(product_id=1,quantity='1',price='20',kost1='A'),dict(product_id=4,quantity='2',price='15',kost2='B')]))
        cid = created['record']['id']
        changed = await self.call('erp_update_contract',contract_id=cid,changes=dict(title='Neuer Titel',notice_days=30),change_reason='Konditionen ergänzt',expected_etag=created['etag'],request_id=str(uuid4()))
        self.assertEqual(changed['record']['version'],2)
        self.assertEqual(len(changed['lines']),2)
        request = str(uuid4())
        args = dict(contract_id=cid,expected_etag=changed['etag'],request_id=request)
        billed = await self.call('erp_bill_contract',**args)
        replay = await self.call('erp_bill_contract',**args)
        self.assertEqual(billed,replay)
        self.assertEqual(billed['document']['record']['status'],'issued')
        self.assertEqual(billed['document']['totals_cents']['net'],5000)
        self.assertEqual(billed['document']['lines'][0]['kost1'],'A')
        self.assertEqual(len(self.query('SELECT * FROM documents WHERE contract_id=?',(cid,))),1)
        history = await self.call('erp_contract_history',contract_id=cid,limit=2)
        self.assertEqual(history['total'],3)
        self.assertTrue(all(row['actor']=='admin (MCP: Test)' for row in history['items']))
        self.assertEqual(history['items'][0]['snapshot']['contract']['version'],3)
        events = await self.call('erp_audit_log')
        self.assertTrue(any('[admin (MCP: Test)]' in item['detail'] for item in events['items']))

    @connected
    async def test_rights_checks_and_transaction_rollback(self):
        data = await self.call('erp_create_product',request_id=str(uuid4()),data=dict(name='MCP Daten',kind='data',source='purchased',price='10'))
        pid = data['record']['id']
        contract = await self.call('erp_create_contract',request_id=str(uuid4()),data=dict(direction='sale',title='Datenvertrag',partner_id=1,status='active',start_date=self.today,lines=[dict(product_id=pid,quantity='1',price='10')]))
        cid = contract['record']['id']
        ledger_before = len(self.query('SELECT * FROM mcp_requests'))
        failed = await self.client.call_tool('erp_bill_contract',dict(contract_id=cid,expected_etag=contract['etag'],request_id=str(uuid4())))
        self.assertTrue(failed.is_error)
        self.assertEqual(len(self.query('SELECT * FROM documents WHERE contract_id=?',(cid,))),0)
        self.assertEqual(len(self.query('SELECT * FROM mcp_requests')),ledger_before)
        right = await self.call('erp_create_data_right',request_id=str(uuid4()),data=dict(product_id=pid,name='Lizenz',supplier_id=3,redistribution=True))
        changed = await self.call('erp_update_data_right',right_id=right['record']['id'],changes=dict(scope='EWR',end_date='2030-12-31'),expected_etag=right['etag'],request_id=str(uuid4()))
        self.assertEqual(changed['record']['scope'],'EWR')
        self.assertEqual((await self.call('erp_bill_contract',contract_id=cid,expected_etag=contract['etag'],request_id=str(uuid4())))['document']['record']['status'],'issued')

    @connected
    async def test_document_flow_payment_retry_and_overpayment(self):
        doc = await self.call('erp_create_document',request_id=str(uuid4()),data=dict(kind='quote',partner_id=1,issue_date=self.today,due_date=self.today,lines=[dict(product_id=1,quantity='1',price='100')]))
        async def action(current,verb):
            return await self.call('erp_document_action',document_id=current['record']['id'],action=verb,expected_etag=current['etag'],request_id=str(uuid4()))
        doc = await action(doc,'issue')
        self.assertEqual(doc['record']['status'],'sent')
        doc = await action(doc,'accepted')
        invoice = await action(doc,'convert')
        invoice = await action(invoice,'issue')
        request = str(uuid4())
        args = dict(document_id=invoice['record']['id'],amount='50',payment_date=self.today,expected_etag=invoice['etag'],request_id=request,reference='MCP Test')
        paid = await self.call('erp_add_payment',**args)
        replay = await self.call('erp_add_payment',**args)
        self.assertEqual(paid,replay)
        self.assertEqual(len(paid['payments']),1)
        self.assertEqual(paid['totals_cents']['open'],6900)
        excess = await self.client.call_tool('erp_add_payment',dict(document_id=invoice['record']['id'],amount='69.01',payment_date=self.today,expected_etag=paid['etag'],request_id=str(uuid4())))
        self.assertTrue(excess.is_error)
        self.assertEqual(len(self.query('SELECT * FROM payments WHERE document_id=?',(invoice['record']['id'],))),1)

    @connected
    async def test_purchase_contract_reference_and_null_patch(self):
        contract = await self.call('erp_create_contract',request_id=str(uuid4()),data=dict(direction='purchase',title='MCP Einkauf',partner_id=3,status='active',start_date=self.today,end_date='2030-01-01',lines=[dict(product_id=2,quantity='1',price='220')]))
        changed = await self.call('erp_update_contract',contract_id=contract['record']['id'],changes=dict(end_date=None),change_reason='Unbefristet vereinbart',expected_etag=contract['etag'],request_id=str(uuid4()))
        self.assertIsNone(changed['record']['end_date'])
        billed = await self.call('erp_bill_contract',contract_id=contract['record']['id'],expected_etag=changed['etag'],request_id=str(uuid4()))
        doc = billed['document']
        self.assertEqual(doc['record']['status'],'draft')
        issued = await self.call('erp_document_action',document_id=doc['record']['id'],action='issue',supplier_reference='MCP-L-123',expected_etag=doc['etag'],request_id=str(uuid4()))
        self.assertEqual(issued['record']['reference'],'MCP-L-123')

    @connected
    async def test_stdio_process_legacy_protocol(self):
        root = Path(__file__).resolve().parent.parent
        parameters = StdioServerParameters(command=sys.executable,args=['-X','utf8',str(root/'mcp_server.py'),'--database',str(self.database),'--allow-write'],cwd=str(root),env={'PYTHONUTF8':'1','SIGNAL_ERP_TOKEN':self.token})
        async with Client(parameters,mode='legacy') as client:
            tools = await client.list_tools()
            self.assertIn('erp_create_partner',[tool.name for tool in tools.tools])
            result = await client.call_tool('erp_create_partner',dict(data=dict(name='STDIO Kunde',role='customer',address='München'),request_id=str(uuid4())))
            self.assertFalse(result.is_error,str(result.content))
            self.assertEqual(result.structured_content['record']['address'],'München')
        self.assertEqual(len(self.query("SELECT * FROM partners WHERE name='STDIO Kunde'")),1)

    @connected
    async def test_dated_lines_patch_and_report(self):
        created = await self.call('erp_create_contract',request_id=str(uuid4()),data=dict(direction='sale',title='Zeitanteile',partner_id=1,status='active',
                                  start_date='2024-01-01',lines=[dict(product_id=1,quantity='1',price='310',start_date='2024-01-11',end_date='2024-01-25',
                                  kost1='MCP-REPORT',price_periods=[dict(valid_from='2024-01-15',valid_to='2024-01-20',price='620')])]))
        cid = created['record']['id']
        changed = await self.call('erp_update_contract',contract_id=cid,changes=dict(notes='Nur Notiz'),change_reason='Dokumentation',expected_etag=created['etag'],request_id=str(uuid4()))
        self.assertEqual(changed['lines'],created['lines'])
        result = await self.call('erp_bill_contract',contract_id=cid,expected_etag=changed['etag'],request_id=str(uuid4()))
        self.assertEqual(result['document']['totals_cents']['net'],21000)
        report = await self.call('erp_cost_center_report',kost1='MCP-REPORT',limit=1)
        self.assertEqual(report['totals']['revenue_cents'],21000)
        self.assertEqual(report['items'][0]['kost1'],'MCP-REPORT')
        self.assertEqual(report['total'],1)
        async with Client(create_mcp_server(self.app,token=self.token)) as reader:
            read = await reader.call_tool('erp_cost_center_report',dict(kost1='MCP-REPORT'))
            self.assertEqual(read.structured_content['totals']['revenue_cents'],21000)
        empty = await self.call('erp_bill_contract',contract_id=cid,expected_etag=result['contract']['etag'],request_id=str(uuid4()))
        self.assertIsNone(empty['document'])
        self.assertEqual(empty['contract']['record']['next_date'],'2024-03-01')

    @connected
    async def test_address_and_account_rules_survive_patches(self):
        partner = await self.get('partners',1)
        partner = await self.call('erp_update_partner',partner_id=1,changes=dict(street='Ring',house_number='2',postal_code='00100',city='Wien',country_code='AT',debtor_skr03='10001'),
                                  expected_etag=partner['etag'],request_id=str(uuid4()))
        changed = await self.call('erp_update_partner',partner_id=1,changes=dict(notes='Strukturiert'),expected_etag=partner['etag'],request_id=str(uuid4()))
        self.assertEqual(changed['record']['postal_code'],'00100')
        product = await self.get('products',1)
        product = await self.call('erp_update_product',product_id=1,changes=dict(revenue_skr03='8400',revenue_skr04='4400',account_rules=[dict(chart='SKR03',direction='sale',country_code='AT',tax_case='eu_b2b',account='8336',vat='0',tax_code='RC')]),
                                  expected_etag=product['etag'],request_id=str(uuid4()))
        patched = await self.call('erp_update_product',product_id=1,changes=dict(name='Gleiche Kontierung'),expected_etag=product['etag'],request_id=str(uuid4()))
        self.assertEqual(patched['account_rules'][0]['account'],'8336')
        self.assertEqual(patched['record']['revenue_skr04'],'4400')
        doc = await self.call('erp_create_document',request_id=str(uuid4()),data=dict(kind='quote',partner_id=1,issue_date=self.today,due_date=self.today,tax_case='eu_b2b',lines=[dict(product_id=1,quantity='1',price='100')]))
        self.assertEqual(doc['lines'][0]['vat_bp'],0)
        self.assertEqual(doc['lines'][0]['account'],'8336')
        self.assertEqual(doc['record']['partner_account'],'10001')

    @connected
    async def test_attachment_metadata_changes_contract_etag(self):
        import io
        previous = await self.get('contracts',1)
        with self.app.test_client() as web:
            token = sign_in(web)
            response = web.post('/contracts/1/attachments',data=dict(csrf_token=token,version=str(previous['record']['version']),attachment=(io.BytesIO(b'contract'),'vertrag.txt')))
            self.assertEqual(response.status_code,302)
        current = await self.get('contracts',1)
        self.assertNotEqual(current['etag'],previous['etag'])
        self.assertEqual(current['attachments'][0]['filename'],'vertrag.txt')
        self.assertNotIn('content',current['attachments'][0])
        stale = await self.client.call_tool('erp_update_contract',dict(contract_id=1,changes=dict(title='Veraltet'),change_reason='Test',expected_etag=previous['etag'],request_id=str(uuid4())))
        self.assertTrue(stale.is_error)


if __name__=='__main__':
    unittest.main()
