"""Users, roles, tokens, REST API and audit trail."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from mcp import Client
from erp import auth, create_app, get_db
from erp.domain import AccessDenied
from erp.mcp_server import create_mcp_server
import test_erp
from test_erp import PASSWORD, sign_in


class AccessTest(test_erp.ERPTest):
    def user(self, name, role):
        response = self.post('/admin/users/new',dict(username=name,role=role,password=PASSWORD,password_repeat=PASSWORD))
        self.assertEqual(response.status_code,302,response.data.decode())
        client = self.app.test_client()
        csrf = sign_in(client,name)
        return client,lambda path,data=(): client.post(path,data=dict(data,csrf_token=csrf))

    def token(self, role='write', kind='api', user_id=1, **changes):
        with self.app.app_context(), get_db():
            return auth.create_token(user_id,changes.get('name','Skript'),kind,role,changes.get('expires_at'))

    def api(self, method, path, token, body=None, **headers):
        headers = {key.replace('_','-'):value for key,value in headers.items()}
        # A separate client proves that no session cookie is involved.
        return self.app.test_client().open('/api/v1'+path,method=method,json=body,headers={'Authorization':f'Bearer {token}',**headers})

    def trail(self, **where):
        clause = ' AND '.join(f'{key}=?' for key in where) or '1'
        rows = self.query(f'SELECT * FROM audit_trail WHERE {clause} ORDER BY id',tuple(where.values()))
        return [dict(row,old=json.loads(row['old_values'] or '{}'),new=json.loads(row['new_values'] or '{}')) for row in rows]

    def test_every_page_requires_login(self):
        anonymous = self.app.test_client()
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint in auth.PUBLIC:
                continue
            path = rule.rule
            for name,value in {'<path:filename>':'app.js','<int:':'1','<any(':'partners'}.items():
                while name in path:
                    start = path.index(name)
                    path = path[:start]+value+path[path.index('>',start)+1:]
            with self.subTest(path=path):
                if 'GET' in rule.methods:
                    response = anonymous.get(path)
                    self.assertEqual(response.status_code,401 if path.startswith('/api/') else 302)
                    if response.status_code==302:
                        self.assertIn('/login',response.location)
        self.assertEqual(anonymous.get('/setup').location,'/login')

    def test_roles_in_web(self):
        cid,doc = self.subscription(),self.document()
        reader,read_post = self.user('leser','read')
        for path in ['/','/partners','/partners/1/edit','/products/1/edit','/contracts',f'/contracts/{cid}',f'/documents/{doc}','/planning','/contracts/export.csv','/account']:
            with reader.get(path) as response:
                self.assertEqual(response.status_code,200,path)
        page = reader.get('/partners/1/edit').data.decode()
        self.assertNotIn('Geschäftspartner speichern',page)
        for path in ['/partners/new','/products/new','/contracts/new',f'/contracts/{cid}/edit','/documents/new','/settings','/admin/','/admin/audit','/admin/users/new']:
            self.assertEqual(reader.get(path).status_code,403,path)
        for path in ['/partners/new','/partners/1/archive',f'/contracts/{cid}/bill',f'/documents/{doc}/action','/backup','/settings','/admin/tokens']:
            self.assertEqual(read_post(path).status_code,403,path)
        self.assertEqual(self.query('SELECT active FROM partners WHERE id=1')[0]['active'],1)
        self.assertTrue(self.trail(action='denied',actor='leser'))
        writer,write_post = self.user('schreiber','write')
        self.assertEqual(write_post('/partners/new',dict(name='Neu',role='customer',address='A')).status_code,302)
        self.assertEqual(write_post('/backup').status_code,403)
        self.assertEqual(writer.get('/admin/').status_code,403)
        # A writer must not mint an admin token for itself.
        self.assertEqual(write_post('/account/tokens',dict(name='X',kind='api',role='admin')).status_code,400)

    def test_login_failures_are_limited_and_logged(self):
        client = self.app.test_client()
        client.get('/login')
        with client.session_transaction() as session:
            csrf = session['csrf_token']
        attempt = lambda password,name='admin': client.post('/login',data=dict(username=name,password=password,csrf_token=csrf))
        self.assertEqual(attempt('falsch','Mein-Geheimes-Passwort').status_code,401)
        self.assertNotIn('Geheimes',json.dumps(self.trail(action='login_failed')))
        for _ in range(auth.LOGIN_ATTEMPTS-1):
            self.assertEqual(attempt('falsch').status_code,401)
        self.assertEqual(attempt(PASSWORD).status_code,429)

    def test_redirect_target_stays_local(self):
        client = self.app.test_client()
        sign_in(client)
        for target in ['https://example.test/','//example.test','/\\example.test','/\t/example.test']:
            self.assertEqual(client.get('/login',query_string={'next':target}).location,'/')
        self.assertEqual(client.get('/login?next=/contracts').location,'/contracts')

    def test_password_change_and_deactivation_end_sessions(self):
        client,post = self.user('anna','write')
        second = self.app.test_client()
        sign_in(second,'anna')
        self.assertEqual(post('/account/password',dict(current_password='falsch',password='neues-passwort-2',password_repeat='neues-passwort-2')).status_code,400)
        self.assertEqual(post('/account/password',dict(current_password=PASSWORD,password='neues-passwort-2',password_repeat='neues-passwort-2')).status_code,302)
        self.assertEqual(client.get('/').status_code,200)
        self.assertEqual(second.get('/').status_code,302)
        self.post('/admin/users/2/edit',dict(username='anna',role='write'))
        self.assertEqual(client.get('/').status_code,302)
        change = self.trail(resource='users',action='update')
        self.assertEqual(change[0]['new'],{'password_hash':'*** neu gesetzt'})
        self.assertEqual((change[1]['actor'],change[1]['new']),('admin',{'active':0}))
        self.assertNotIn('scrypt',json.dumps(self.trail()))

    def test_last_admin_is_protected(self):
        self.assertEqual(self.post('/admin/users/1/edit',dict(username='admin',role='read',active='on')).status_code,400)
        self.assertEqual(self.post('/admin/users/1/edit',dict(username='admin',role='admin')).status_code,400)
        self.user('zweiter','admin')
        self.assertEqual(self.post('/admin/users/1/edit',dict(username='admin',role='read',active='on')).status_code,302)
        self.assertEqual(self.client.get('/settings').status_code,403)

    def test_session_is_not_valid_in_another_database(self):
        with tempfile.TemporaryDirectory() as directory:
            other = create_app({'TESTING':True,'SECRET_KEY':'test-only','DATABASE':str(Path(directory)/'test.sqlite3')})
            sign_in(other.test_client())
            cookie = self.client.get_cookie('signal_test')
            stranger = other.test_client()
            stranger.set_cookie('signal_test',cookie.value)
            self.assertEqual(stranger.get('/').status_code,302)

    def test_setup_only_local_and_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app({'TESTING':True,'SECRET_KEY':'x','DATABASE':str(Path(directory)/'neu.sqlite3')})
            client = app.test_client()
            self.assertEqual(client.get('/').location,'/setup')
            self.assertEqual(client.get('/setup',environ_base={'REMOTE_ADDR':'192.168.1.5'}).status_code,403)
            runner = app.test_cli_runner()
            self.assertNotEqual(runner.invoke(args=['create-user','chef','--role','admin','--password','kurz']).exit_code,0)
            result = runner.invoke(args=['create-user','chef','--role','admin','--password',PASSWORD])
            self.assertEqual(result.exit_code,0,result.output)
            sign_in(client,'chef')
            self.assertEqual(client.get('/admin/').status_code,200)
            result = runner.invoke(args=['reset-password','chef','--password','anderes-passwort'])
            self.assertEqual(result.exit_code,0,result.output)
            self.assertEqual(client.get('/').status_code,302)

    def test_token_page_shows_secret_once_and_revokes(self):
        page = self.post('/account/tokens',dict(name='Skript',kind='api',role='read')).data.decode()
        raw = page.split('value="erp_')[1].split('"')[0]
        self.assertEqual(self.api('GET','/me','erp_'+raw).get_json()['role'],'read')
        self.assertNotIn(raw,self.client.get('/account').data.decode())
        self.assertNotIn(raw,json.dumps(self.query('SELECT * FROM api_tokens')))
        self.assertEqual(self.post('/admin/tokens',dict(user_id='1',name='B',kind='mcp',role='read')).status_code,200)
        self.assertEqual(self.client.get('/admin/').status_code,200)
        _,foreign = self.user('fremd','read')
        self.assertEqual(foreign('/account/tokens/1/revoke').status_code,400)
        self.post('/account/tokens/1/revoke',{})
        self.assertEqual(self.api('GET','/me','erp_'+raw).status_code,401)

    def test_api_authentication_and_roles(self):
        self.assertEqual(self.client.get('/api/v1/partners').status_code,401)  # Web session is not enough.
        self.assertEqual(self.api('GET','/partners','falsch').status_code,401)
        self.assertEqual(self.api('GET','/partners',self.token(kind='mcp')).status_code,401)
        reader = self.token('read')
        self.assertEqual(self.api('GET','/partners',reader).get_json()['total'],2)
        self.assertEqual(self.api('POST','/partners',reader,dict(name='X',role='customer',address='A')).status_code,403)
        self.assertEqual(self.api('GET','/audit',self.token('write')).status_code,403)
        self.assertEqual(self.api('GET','/audit?resource=partners&resource_id=1',self.token('admin')).get_json()['total'],1)
        with self.app.app_context(), get_db() as db:
            db.execute("UPDATE api_tokens SET expires_at='2020-01-01'")
        self.assertEqual(self.api('GET','/partners',reader).status_code,401)

    def test_api_token_follows_role_of_its_user(self):
        self.user('anna','write')
        raw = self.token('write',user_id=2)
        body = dict(name='X',role='customer',address='A')
        self.assertEqual(self.api('POST','/partners',raw,body).status_code,201)
        self.post('/admin/users/2/edit',dict(username='anna',role='read',active='on'))
        self.assertEqual(self.api('POST','/partners',raw,body).status_code,403)
        self.post('/admin/users/2/edit',dict(username='anna',role='read'))
        self.assertEqual(self.api('GET','/partners',raw).status_code,401)

    def test_api_write_flow(self):
        raw,key = self.token(),str(uuid4())
        body = dict(direction='sale',title='API',partner_id=1,status='active',start_date='2024-01-01',end_date='2024-12-31',notice_days=3,notice_unit='months',lines=[dict(product_id=1,quantity='1',price='50')])
        first = self.api('POST','/contracts',raw,body,Idempotency_Key=key)
        self.assertEqual(first.status_code,201,first.data)
        self.assertEqual(self.api('POST','/contracts',raw,body,Idempotency_Key=key).get_json(),first.get_json())
        cid,etag = first.get_json()['record']['id'],first.headers['ETag']
        self.assertEqual(self.api('PATCH',f'/contracts/{cid}',raw,dict(title='Neu',change_reason='Test')).status_code,400)
        self.assertEqual(self.api('PATCH',f'/contracts/{cid}',raw,dict(title='Neu'),If_Match=etag).status_code,400)
        changed = self.api('PATCH',f'/contracts/{cid}',raw,dict(title='Neu',auto_renew=True,renewal_months=12,change_reason='Test'),If_Match=etag)
        self.assertEqual(changed.status_code,200,changed.data)
        self.assertEqual((changed.get_json()['record']['title'],changed.get_json()['record']['auto_renew']),('Neu',1))
        self.assertEqual(self.api('PATCH',f'/contracts/{cid}',raw,dict(title='Alt',change_reason='Test'),If_Match=etag).status_code,409)
        billed = self.api('POST',f'/contracts/{cid}/bill',raw,If_Match=changed.headers['ETag']).get_json()['document']
        paid = self.api('POST',f"/documents/{billed['record']['id']}/payments",raw,dict(amount='10',payment_date=self.today),If_Match=billed['etag'])
        self.assertEqual(paid.get_json()['totals_cents']['paid'],1000)
        partner = self.api('GET','/partners/1',raw)
        self.assertEqual(self.api('POST','/partners/1/active',raw,dict(active=False),If_Match=partner.headers['ETag']).get_json()['record']['active'],0)
        self.assertEqual(self.api('GET','/partners/999',raw).status_code,404)
        self.assertEqual(self.api('POST','/partners',raw,dict(name='X',unbekannt=1)).status_code,422)
        self.assertEqual(self.api('POST','/partners',raw,[1]).status_code,400)
        self.assertEqual(self.api('GET','/partners?limit=1000',raw).status_code,400)
        self.assertEqual(self.api('GET','/gibtsnicht',raw).get_json()['error']['code'],'not_found')
        self.assertEqual(self.api('DELETE','/partners/1',raw).status_code,405)
        self.assertEqual(self.api('GET','/planning?start_date=2024-01-01&end_date=2024-03-01',raw).get_json()['totals']['revenue_cents'],15000)
        self.assertEqual(self.api('GET','/reports/cost-centers',raw).status_code,200)
        entry = self.trail(resource='contracts',action='create')[0]
        self.assertEqual((entry['actor'],entry['source'],entry['token_name'],entry['request_id']),('admin','api','Skript',key))
        self.assertEqual(self.query('SELECT actor FROM contract_history')[0]['actor'],'admin (API: Skript)')

    def test_audit_records_values_and_rolls_back(self):
        self.post('/partners/1/edit',dict(name='Kunde Neu',role='customer',address='Kundenstraße 1',email='kunde@example.test'))
        entry = self.trail(resource='partners',action='update')[-1]
        self.assertEqual((entry['old'],entry['new']),({'name':'Kunde'},{'name':'Kunde Neu'}))
        self.assertEqual((entry['actor'],entry['source'],entry['ip']),('admin','web','127.0.0.1'))
        before = len(self.trail())
        self.post('/partners/1/edit',dict(name='Kunde Neu',role='customer',address='Kundenstraße 1',email='kunde@example.test'))
        self.assertEqual(len(self.trail()),before)  # Saving without a change is not a change.
        self.assertEqual(self.post('/partners/1/edit',dict(name='Nie',role='customer',address='A',country_code='zu lang')).status_code,400)
        self.assertEqual(len(self.trail()),before)
        doc = self.document()
        self.post(f'/documents/{doc}/action',dict(action='delete'))
        self.assertEqual(self.trail(resource='document_lines',action='delete')[0]['old']['price_cents'],10000)
        self.assertEqual(self.trail(resource='documents',action='delete')[0]['old']['kind'],'invoice')

    def test_unchanged_contract_lines_stay_out_of_the_trail(self):
        cid = self.subscription()
        key = self.query('SELECT line_key FROM contract_lines')[0]['line_key']
        values = dict(title='Neuer Titel',partner_id='1',status='active',product_id='1',quantity='1',price='100',interval_months='1',start_date=self.today,version='1',change_reason='Titel',line_key=key)
        self.assertEqual(self.post(f'/contracts/{cid}/edit',values).status_code,302)
        self.assertEqual(self.trail(resource='contract_lines',action='update'),[])
        self.assertEqual([row['new'] for row in self.trail(resource='contracts',action='update')][-2:],[{'title':'Neuer Titel'},{'version':2}])

    def test_audit_is_immutable_and_page_filters(self):
        with self.app.app_context():
            for statement in ("UPDATE audit_trail SET actor='x'",'DELETE FROM audit_trail'):
                with self.assertRaises(sqlite3.IntegrityError):
                    get_db().execute(statement)
        cid = self.subscription()
        page = self.client.get(f'/admin/audit?resource=contracts&resource_id={cid}').data.decode()
        self.assertIn('zu Vertrag #1',page)
        for path in ['/admin/audit?action=update&q=Test&source=web','/admin/audit?offset=50',f'/admin/audit?start_date={self.today}&end_date={self.today}']:
            self.assertEqual(self.client.get(path).status_code,200)
        for query in ['resource_id=abc','start_date=heute']:
            self.assertEqual(self.client.get('/admin/audit?'+query).status_code,400)
        self.post('/partners/new',dict(name='=1+1',role='customer',address='A'))
        with self.client.get('/admin/audit?format=csv&resource=partners') as response:
            self.assertIn('=1+1',response.data.decode('utf-8-sig'))
        self.post('/backup',{})
        self.assertEqual(len(self.trail(action='backup')),1)


for name in list(vars(test_erp.ERPTest)):
    if name.startswith('test_'):
        setattr(AccessTest,name,None)


class MCPAccessTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app({'TESTING':True,'SECRET_KEY':'x','DATABASE':str(Path(self.tmp.name)/'mcp.sqlite3')})

    async def test_mcp_tokens_and_roles(self):
        partner = lambda: dict(data=dict(name='P',role='customer',address='A'),request_id=str(uuid4()))
        # Without users the former local mode keeps working; the first user ends it at once.
        async with Client(create_mcp_server(self.app,allow_write=True)) as client:
            self.assertFalse((await client.call_tool('erp_create_partner',partner())).is_error)
            with self.app.app_context(), get_db():
                auth.create_user('admin',PASSWORD,'admin')
                reader,writer = (auth.create_token(1,role,'mcp',role) for role in ('read','write'))
                api = auth.create_token(1,'api','api','admin')
            for call in [('erp_info',{}),('erp_list',{'entity':'partners'}),('erp_create_partner',partner())]:
                self.assertTrue((await client.call_tool(*call)).is_error,call)
        for bad in (None,'falsch',api):
            with self.assertRaises(AccessDenied):
                create_mcp_server(self.app,token=bad)
        async with Client(create_mcp_server(self.app,allow_write=True,token=reader)) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            self.assertNotIn('erp_create_partner',names)
            self.assertFalse((await client.call_tool('erp_planning',{})).is_error)
            self.assertTrue((await client.call_tool('erp_audit_trail',{})).is_error)
        async with Client(create_mcp_server(self.app,allow_write=True,token=writer)) as client:
            self.assertFalse((await client.call_tool('erp_create_partner',partner())).is_error)
            with self.app.app_context(), get_db():
                auth.revoke_token(2)
            self.assertTrue((await client.call_tool('erp_create_partner',partner())).is_error)
        with self.app.app_context():
            rows = [tuple(row) for row in get_db().execute("SELECT actor,source,token_name FROM audit_trail WHERE resource='partners'")]
        self.assertEqual(rows,[('MCP','mcp',None),('admin','mcp','write')])


if __name__=='__main__':
    unittest.main()
