"""Protocol smoke check; reads server info only and never changes business data."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from mcp import Client, StdioServerParameters


async def check(parameters):
    async with Client(parameters,mode='legacy') as client:
        catalog = await client.list_tools()
        result = await client.call_tool('erp_info',{})
        if result.is_error or result.structured_content is None:
            raise RuntimeError('MCP-Server liefert keine gültige Info-Antwort.')
        info = result.structured_content
        print(json.dumps({'status':'ok','database':info['database'],'write_enabled':info['write_enabled'],'user':info['user'],'role':info['role'],
                          'tools':len(catalog.tools)},ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description='MCP-Handshake und Werkzeugkatalog prüfen (ohne Geschäftsdaten zu ändern).')
    parser.add_argument('--configured',metavar='NAME',help='Gespeicherten Codex-Eintrag verwenden.')
    parser.add_argument('--demo',action='store_true')
    args = parser.parse_args()
    if args.configured:
        executable = shutil.which('codex')
        if not executable:
            parser.error('Codex CLI fehlt im PATH.')
        result = subprocess.run([executable,'mcp','get',args.configured,'--json'],check=True,capture_output=True,text=True,encoding='utf-8')
        entry = json.loads(result.stdout)
        transport = entry.get('transport',entry)
        if transport.get('type')!='stdio':
            parser.error('Dieser Prüfaufruf erwartet einen lokalen STDIO-Eintrag.')
        parameters = StdioServerParameters(command=transport['command'],args=transport.get('args',[]),env=transport.get('env'),cwd=transport.get('cwd'))
    else:
        root = Path(__file__).resolve().parent.parent
        command = ['-X','utf8',str(root/'mcp_server.py'),'--allow-write']
        if args.demo:
            command.append('--demo')
        parameters = StdioServerParameters(command=sys.executable,args=command,cwd=str(root),env={'PYTHONUTF8':'1'}|({'SIGNAL_ERP_TOKEN':os.environ['SIGNAL_ERP_TOKEN']} if os.environ.get('SIGNAL_ERP_TOKEN') else {}))
    asyncio.run(check(parameters))


if __name__=='__main__':
    main()
