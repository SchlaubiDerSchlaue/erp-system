"""Lokales ERP für Software- und Marktdatenanbieter."""
import os
import re
import secrets
import sqlite3
from decimal import Decimal
from datetime import date, timedelta
from pathlib import Path

import click
from flask import Flask, g, session, request, abort
from werkzeug.exceptions import HTTPException


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    if test_config:
        app.config.update(test_config)
    secret_path = Path(app.instance_path) / "secret.key"
    if not app.config.get("SECRET_KEY"):
        if not secret_path.exists():
            secret_path.write_text(secrets.token_hex(32), encoding="utf-8")
        app.config["SECRET_KEY"] = secret_path.read_text(encoding="utf-8").strip()
    app.config.setdefault("DATABASE", str(Path(app.instance_path) / "erp.sqlite3"))
    app.config.update(MAX_CONTENT_LENGTH=12 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
                      SESSION_COOKIE_SECURE=os.environ.get("SIGNAL_ERP_HTTPS") == "1",
                      # Demo and work database share host and key; keep their logins apart.
                      SESSION_COOKIE_NAME="signal_" + re.sub(r"\W", "_", Path(app.config["DATABASE"]).stem))

    @app.teardown_appcontext
    def close_db(error=None):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.before_request
    def csrf_protection():
        if request.path.startswith("/api/"):
            return  # Bearer tokens only; the API never accepts the session cookie.
        session.setdefault("csrf_token", secrets.token_hex(32))
        if request.method == "POST":
            token = request.form.get("csrf_token", "")
            if not token.isascii() or not secrets.compare_digest(token, session["csrf_token"]):
                abort(400, "Die Sitzung ist abgelaufen. Bitte die Seite neu laden.")

    from . import auth
    app.before_request(auth.web_gate)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; form-action 'self'; frame-ancestors 'self'"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.template_filter("money")
    def money(cents):
        return f"{Decimal(cents or 0) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"

    @app.template_filter("date_de")
    def date_de(value):
        return date.fromisoformat(value).strftime("%d.%m.%Y") if value else "–"

    @app.context_processor
    def common():
        from .domain import company, document_totals, document_status
        from .accounting import TAX_CASES
        return dict(today=date.today().isoformat(), company=company(), totals=document_totals,
                    doc_status=document_status, current_user=g.get("user"), can_write=auth.allows("write"),
                    can_admin=auth.allows("admin"), roles=auth.ROLES, csrf_token=session.get("csrf_token", ""),tax_cases=TAX_CASES)

    from .views import bp
    app.register_blueprint(bp)
    from .contract_views import bp as contracts_bp
    app.register_blueprint(contracts_bp)
    from .admin_views import auth_bp, admin_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    from .api import bp as api_bp, http_error
    app.register_blueprint(api_bp)
    with app.app_context():
        from .migrations import initialize
        from .audit import trigger_sql
        initialize()
        # From here on every connection of this app records its data changes.
        app.extensions["audit_triggers"] = trigger_sql(get_db())
    auth.register_cli(app)

    @app.errorhandler(HTTPException)
    def unknown_api_path(error):
        # Unmatched API paths never reach the blueprint; clients still expect JSON.
        return http_error(error) if request.path.startswith("/api/") else error

    @app.cli.command("seed-demo")
    def seed_demo():
        """Fügt Beispieldaten nur in eine leere Datenbank ein."""
        from .demo import seed
        seed()
        click.echo("Beispieldaten angelegt.")

    return app


def get_db():
    if "db" not in g:
        from flask import current_app
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode = WAL")
        if triggers := current_app.extensions.get("audit_triggers"):
            from .audit import install
            install(g.db, triggers)
    return g.db
