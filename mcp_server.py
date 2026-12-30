"""Start the ERP MCP server over local STDIO; stdout is reserved for MCP."""
import argparse
import os
import sys
from pathlib import Path
from erp import create_app
from erp.domain import AccessDenied
from erp.mcp_server import create_mcp_server


def main():
    parser = argparse.ArgumentParser(description='Signal ERP MCP – lokaler STDIO-Server')
    database = parser.add_mutually_exclusive_group()
    database.add_argument('--demo',action='store_true',help='Vorhandene instance/demo.sqlite3 verwenden (keine automatische Befüllung).')
    database.add_argument('--database',type=Path,help='Expliziter Datenbankpfad, z. B. für isolierte Integrationstests.')
    parser.add_argument('--allow-write',action='store_true',help='Lese- und Schreibwerkzeuge aktivieren; standardmäßig nur lesen.')
    args = parser.parse_args()
    path = args.database or Path(__file__).resolve().parent/'instance'/('demo.sqlite3' if args.demo else 'erp.sqlite3')
    app = create_app({'DATABASE':str(path.resolve())})
    try:
        server = create_mcp_server(app,allow_write=args.allow_write,token=os.environ.get('SIGNAL_ERP_TOKEN'))
    except AccessDenied as exc:
        sys.exit(f'Signal ERP MCP: {exc}')
    server.run(transport='stdio')


if __name__=='__main__':
    main()
