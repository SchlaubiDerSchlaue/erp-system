"""Separate demo database: python demo_app.py (port 5001)."""
from pathlib import Path
from erp import create_app, get_db
from erp.demo import seed

app = create_app({'DATABASE': str(Path(__file__).parent / 'instance' / 'demo.sqlite3')})
with app.app_context():
    if not get_db().execute('SELECT 1 FROM partners LIMIT 1').fetchone():
        seed()

if __name__ == '__main__':
    app.run(host='127.0.0.1',port=5001,debug=False)
