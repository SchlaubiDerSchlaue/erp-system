"""Register this checkout with the local Codex MCP configuration."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parent.parent


def codex_entry(executable, name):
    result = subprocess.run([executable,'mcp','get',name,'--json'],capture_output=True,text=True,encoding='utf-8')
    if result.returncode==0:
        return json.loads(result.stdout)
    if 'No MCP server named' in result.stderr:
        return None
    raise RuntimeError(result.stderr.strip() or 'Codex-Konfiguration konnte nicht gelesen werden.')


def matches(entry, python, arguments, token=None):
    transport = entry.get('transport',entry)
    return (os.path.normcase(transport.get('command',''))==os.path.normcase(str(python))
            and transport.get('args')==arguments and entry.get('enabled',True)
            and (transport.get('env') or {}).get('SIGNAL_ERP_TOKEN')==token)


def main():
    parser = argparse.ArgumentParser(description='Signal ERP in der lokalen Codex-Konfiguration registrieren.')
    parser.add_argument('--name',default='signal-erp')
    parser.add_argument('--demo',action='store_true',help='Separate Demo-Datenbank verbinden.')
    parser.add_argument('--read-only',action='store_true',help='Nur Lesewerkzeuge registrieren.')
    args = parser.parse_args()
    token = os.environ.get('SIGNAL_ERP_TOKEN')
    executable = shutil.which('codex')
    python = ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if not executable:
        parser.error('Codex CLI wurde nicht im PATH gefunden. Alternativ die STDIO-Einstellungen aus docs/MCP.md verwenden.')
    if not python.is_file():
        parser.error('Die virtuelle Projektumgebung fehlt. Zuerst Abhängigkeiten installieren.')
    arguments = ['-X','utf8',str(ROOT/'mcp_server.py')]
    if args.demo:
        arguments.append('--demo')
    if not args.read_only:
        arguments.append('--allow-write')
    entry = codex_entry(executable,args.name)
    if entry is not None:
        if not matches(entry,python,arguments,token):
            parser.error(f"Der MCP-Name {args.name!r} ist bereits anders konfiguriert (Pfad, Rechte oder Token). Den Eintrag mit 'codex mcp remove' entfernen oder einen anderen --name wählen; nichts wurde überschrieben.")
        print(f'{args.name}: bereits passend registriert.')
        return
    environment = ['--env',f'SIGNAL_ERP_TOKEN={token}'] if token else []
    subprocess.run([executable,'mcp','add',args.name,*environment,'--',str(python),*arguments],check=True)
    entry = codex_entry(executable,args.name)
    if not entry or not matches(entry,python,arguments,token):
        raise RuntimeError('Der gespeicherte Codex-Eintrag entspricht nicht der angeforderten Konfiguration.')
    print(f"{args.name}: {'Lesezugriff' if args.read_only else 'Lese- und Schreibzugriff'} registriert.")
    if not token:
        print('Hinweis: Ohne SIGNAL_ERP_TOKEN funktioniert der Zugriff nur, solange das ERP keine Benutzer hat.')
    print('Die MCP-Serverliste im lokalen Client aktualisieren bzw. den Client neu starten.')


if __name__=='__main__':
    main()
