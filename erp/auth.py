"""Users, roles and personal access tokens shared by web, REST API and MCP."""
import hashlib
import ipaddress
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import click
from flask import abort, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import get_db
from .domain import AccessDenied, iso_date, required

ROLES = {'read': 'Lesen', 'write': 'Schreiben', 'admin': 'Administrator'}
LEVELS = {'read': 1, 'write': 2, 'admin': 3}
TOKEN_KINDS = {'api': 'REST-API', 'mcp': 'MCP'}
MIN_PASSWORD = 10
LOGIN_WINDOW_MINUTES, LOGIN_ATTEMPTS = 15, 10

# Access is denied by default: every other endpoint needs a login, every POST the write role.
PUBLIC = {'static', 'auth.login', 'auth.setup'}
OWN_ACCOUNT = {'auth.logout', 'auth.account', 'auth.change_password', 'auth.create_own_token', 'auth.revoke_own_token'}
ADMIN_ONLY = {'web.settings', 'web.backup'}
WRITE_PAGES = {'contracts.form', 'web.document_form', 'web.subscription_form'}
MASTER_FORMS = {'web.partner_form', 'web.product_form', 'contracts.right_form'}


def role_at_least(role, needed):
    return LEVELS.get(role, 0) >= LEVELS[needed]


def allows(needed):
    return role_at_least((g.get('identity') or {}).get('role'), needed)


def has_users():
    return get_db().execute('SELECT 1 FROM users LIMIT 1').fetchone() is not None


def set_identity(identity):
    g.identity = identity
    # Domain log and contract history store this readable name.
    g.audit_actor = identity['label']


def identity_for(user, source, token=None, role=None, request_id=None, ip=None):
    label = user['username'] + (f" ({source.upper()}: {token['name']})" if token else '')
    return dict(actor=user['username'], label=label, user_id=user['id'], role=role or user['role'], source=source,
                token_id=token['id'] if token else None, token_name=token['name'] if token else None,
                request_id=request_id or str(uuid4()), ip=ip)


# --- Users -----------------------------------------------------------------

def check_password(password):
    if len(password or '') < MIN_PASSWORD:
        raise ValueError(f'Das Passwort muss mindestens {MIN_PASSWORD} Zeichen lang sein.')
    if len(password) > 200:
        raise ValueError('Das Passwort darf höchstens 200 Zeichen lang sein.')
    return password


def check_role(role):
    if role not in ROLES:
        raise ValueError('Bitte eine gültige Rolle wählen.')
    return role


def check_username(username):
    username = required(username, 'Benutzername')
    if len(username) > 80 or not username.isprintable():
        raise ValueError('Der Benutzername darf höchstens 80 druckbare Zeichen enthalten.')
    return username


def create_user(username, password, role):
    username = check_username(username)
    if get_db().execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
        raise ValueError('Dieser Benutzername ist bereits vergeben.')
    return get_db().execute('INSERT INTO users(username,password_hash,role,session_key) VALUES (?,?,?,?)',
                            (username, generate_password_hash(check_password(password)), check_role(role), secrets.token_hex(16))).lastrowid


def set_password(user_id, password):
    """A new session key signs out every existing browser session of this user."""
    get_db().execute('UPDATE users SET password_hash=?,session_key=? WHERE id=?',
                     (generate_password_hash(check_password(password)), secrets.token_hex(16), user_id))


def update_user(user_id, username, role, active, password=''):
    db = get_db()
    user = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
    if not user:
        raise ValueError('Der Benutzer wurde nicht gefunden.')
    username, role = check_username(username), check_role(role)
    if db.execute('SELECT 1 FROM users WHERE username=? AND id!=?', (username, user_id)).fetchone():
        raise ValueError('Dieser Benutzername ist bereits vergeben.')
    if user['role'] == 'admin' and user['active'] and (role != 'admin' or not active):
        if db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0] <= 1:
            raise ValueError('Der letzte aktive Administrator kann nicht herabgestuft oder deaktiviert werden.')
    db.execute('UPDATE users SET username=?,role=?,active=? WHERE id=?', (username, role, int(active), user_id))
    if password:
        set_password(user_id, password)


# --- Tokens ----------------------------------------------------------------

def token_digest(raw):
    # 256 random bits need no slow password hash; the digest allows a direct lookup.
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def create_token(user_id, name, kind, role, expires_at=None):
    """Return the raw token. Only its hash is stored, so it can be shown exactly once."""
    user = get_db().execute('SELECT * FROM users WHERE id=? AND active=1', (user_id,)).fetchone()
    if not user:
        raise ValueError('Bitte einen aktiven Benutzer wählen.')
    name = required(name, 'Token-Name')
    if len(name) > 120:
        raise ValueError('Der Token-Name darf höchstens 120 Zeichen enthalten.')
    if kind not in TOKEN_KINDS:
        raise ValueError('Bitte eine gültige Token-Art wählen.')
    if not role_at_least(user['role'], check_role(role)):
        raise ValueError('Ein Token darf nicht mehr Rechte haben als sein Benutzer.')
    expires_at = iso_date(expires_at, True)
    if expires_at and expires_at < date.today().isoformat():
        raise ValueError('Das Ablaufdatum liegt in der Vergangenheit.')
    raw = f'erp_{kind}_{secrets.token_urlsafe(32)}'
    get_db().execute('INSERT INTO api_tokens(user_id,name,kind,role,token_hash,prefix,expires_at) VALUES (?,?,?,?,?,?,?)',
                     (user_id, name, kind, role, token_digest(raw), raw[:14], expires_at))
    return raw


def revoke_token(token_id, user_id=None):
    row = get_db().execute('SELECT * FROM api_tokens WHERE id=?', (token_id,)).fetchone()
    if not row or (user_id is not None and row['user_id'] != user_id):
        raise ValueError('Das Token wurde nicht gefunden.')
    get_db().execute('UPDATE api_tokens SET active=0 WHERE id=?', (token_id,))


def token_identity(raw, kind, ip=None, request_id=None):
    """Validate on every call, so revocation and role changes apply immediately."""
    db = get_db()
    row = db.execute('SELECT * FROM api_tokens WHERE token_hash=? AND kind=? AND active=1', (token_digest(raw or ''), kind)).fetchone()
    user = db.execute('SELECT * FROM users WHERE id=? AND active=1', (row['user_id'],)).fetchone() if row else None
    if not user or (row['expires_at'] and row['expires_at'] < date.today().isoformat()):
        raise AccessDenied('Das Zugriffstoken ist ungültig, abgelaufen oder widerrufen.')
    role = min(row['role'], user['role'], key=LEVELS.get)
    now = datetime.now(timezone.utc)
    if not row['last_used_at'] or row['last_used_at'] < (now - timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M:%S'):
        try:
            with db:
                db.execute('UPDATE api_tokens SET last_used_at=? WHERE id=?', (now.strftime('%Y-%m-%d %H:%M:%S'), row['id']))
        except sqlite3.OperationalError:
            pass  # Usage time is informative; a busy database must not block access.
    return identity_for(user, kind, token=row, role=role, ip=ip, request_id=request_id)


def mcp_identity(raw, needed='read', request_id=None):
    """Without any user the local installation stays in its former single-user mode."""
    if not has_users():
        return dict(actor='MCP', label='MCP', role='admin', source='mcp', request_id=request_id)
    if not raw:
        raise AccessDenied('Dieses ERP verwendet Benutzerkonten. Ein MCP-Token unter „Mein Konto“ anlegen und als Umgebungsvariable SIGNAL_ERP_TOKEN übergeben.')
    identity = token_identity(raw, 'mcp', request_id=request_id)
    if not role_at_least(identity['role'], needed):
        raise AccessDenied(f'Dieses MCP-Token hat nicht die erforderliche Rolle „{ROLES[needed]}“.')
    return identity


# --- Web session -----------------------------------------------------------

def login_blocked(ip):
    row = get_db().execute("""SELECT COUNT(*) FROM audit_trail WHERE action='login_failed' AND ip IS ? AND created_at>?
        AND id>COALESCE((SELECT MAX(id) FROM audit_trail WHERE action='login' AND ip IS ?),0)""",
        (ip, (datetime.now(timezone.utc) - timedelta(minutes=LOGIN_WINDOW_MINUTES)).strftime('%Y-%m-%dT%H:%M:%S'), ip)).fetchone()
    return row[0] >= LOGIN_ATTEMPTS


def verify_login(username, password):
    user = get_db().execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
    # Comparable effort for unknown names avoids revealing valid accounts.
    stored = user['password_hash'] if user else generate_password_hash('unbekannt')
    valid = check_password_hash(stored, password[:200])
    return user, bool(user and user['active'] and valid)


def start_session(user):
    session.clear()
    session.permanent = True
    session.update(user_id=user['id'], session_key=user['session_key'], csrf_token=secrets.token_hex(32))


def load_session():
    user = None
    if session.get('user_id'):
        user = get_db().execute('SELECT * FROM users WHERE id=? AND active=1', (session['user_id'],)).fetchone()
        if user and not secrets.compare_digest(user['session_key'], session.get('session_key', '')):
            user = None
        if not user:
            session.clear()
            session['csrf_token'] = secrets.token_hex(32)
    g.user = user
    return user


def is_local():
    try:
        return ipaddress.ip_address(request.remote_addr or '').is_loopback
    except ValueError:
        return False


def safe_next(target):
    """Only paths inside this application; browsers treat backslashes like slashes."""
    if target and target.startswith('/') and not target.startswith('//') and '\\' not in target and target.isprintable():
        return target
    return url_for('web.dashboard')


def needed_role():
    endpoint = request.endpoint
    if endpoint in ADMIN_ONLY or request.blueprint == 'admin':
        return 'admin'
    if endpoint in OWN_ACCOUNT:
        return 'read'
    if request.method not in ('GET', 'HEAD', 'OPTIONS') or endpoint in WRITE_PAGES or (endpoint in MASTER_FORMS and not request.view_args):
        return 'write'
    return 'read'


def web_gate():
    if request.path.startswith('/api/') or request.endpoint == 'static':
        return None
    user = load_session()
    if user:
        set_identity(identity_for(user, 'web', ip=request.remote_addr))
        needed = needed_role()
        if not role_at_least(user['role'], needed):
            from .audit import record
            with get_db():
                record('denied', 'users', user['id'], f'{request.method} {request.path} benötigt {needed}')
            abort(403, f'Für diese Aktion ist die Rolle „{ROLES[needed]}“ erforderlich.')
        return None
    g.identity = dict(actor='Nicht angemeldet', source='web', ip=request.remote_addr, request_id=str(uuid4()))
    if request.endpoint in PUBLIC:
        return None
    if not has_users():
        return redirect(url_for('auth.setup'))
    return redirect(url_for('auth.login', next=request.full_path.rstrip('?') if request.method == 'GET' else None))


# --- Command line ----------------------------------------------------------

def register_cli(app):
    def run(operation):
        set_identity(dict(actor='Kommandozeile', label='Kommandozeile', role='admin', source='cli', request_id=str(uuid4())))
        db = get_db()
        try:
            db.execute('BEGIN IMMEDIATE')
            operation()
            db.commit()
        except ValueError as exc:
            db.rollback()
            raise click.ClickException(str(exc)) from None

    @app.cli.command('create-user')
    @click.argument('username')
    @click.option('--role', type=click.Choice(list(ROLES)), default='read', show_default=True)
    @click.password_option('--password', prompt='Passwort', confirmation_prompt='Passwort wiederholen')
    def create_user_command(username, role, password):
        """Legt einen Benutzer an, z. B. den ersten Administrator."""
        run(lambda: create_user(username, password, role))
        click.echo(f'Benutzer {username} ({ROLES[role]}) angelegt.')

    @app.cli.command('reset-password')
    @click.argument('username')
    @click.password_option('--password', prompt='Neues Passwort', confirmation_prompt='Passwort wiederholen')
    def reset_password_command(username, password):
        """Setzt ein Passwort neu und beendet alle Sitzungen des Benutzers."""
        def operation():
            user = get_db().execute('SELECT id FROM users WHERE username=?', (username,)).fetchone()
            if not user:
                raise ValueError('Der Benutzer wurde nicht gefunden.')
            set_password(user['id'], password)
        run(operation)
        click.echo(f'Passwort für {username} neu gesetzt.')
