import os
from erp import create_app

app = create_app()

if __name__ == "__main__":
    # Other hosts only behind an HTTPS reverse proxy, see docs/BENUTZER_UND_API.md.
    app.run(host=os.environ.get("SIGNAL_ERP_HOST", "127.0.0.1"), port=int(os.environ.get("SIGNAL_ERP_PORT", "5000")), debug=False)
