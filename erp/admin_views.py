"""Login, personal account and administration of users, tokens and the audit trail."""
import json
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from . import auth, audit, get_db
from .domain import iso_date
from .exports import Text, csv_file
from .views import mutation, record

auth_bp = Blueprint('auth', __name__)
admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@auth_bp.route('/setup', methods=['GET', 'POST'])
def setup():
    """First administrator; only on the ERP computer and only while no user exists."""
    if auth.has_users():
        return redirect(url_for('auth.login'))
    if not auth.is_local():
        abort(403, 'Die Ersteinrichtung ist nur direkt am ERP-Rechner möglich. Alternativ: flask --app app create-user NAME --role admin')
    if request.method == 'POST':
        return create_first_admin()
    return render_template('setup.html', title='Ersteinrichtung', min_password=auth.MIN_PASSWORD)


@mutation
def create_first_admin():
    if auth.has_users():
        raise ValueError('Es gibt bereits einen Benutzer. Bitte anmelden.')
    matching_passwords()
    user_id = auth.create_user(request.form.get('username'), request.form.get('password'), 'admin')
    sign_in(record('users', user_id))
    flash('Administrator angelegt. Weitere Benutzer unter „Benutzer & Tokens“ einrichten.', 'success')
    return redirect(url_for('web.dashboard'))


def matching_passwords():
    if request.form.get('password') != request.form.get('password_repeat'):
        raise ValueError('Die beiden Passwörter stimmen nicht überein.')


def sign_in(user):
    """The caller owns the transaction."""
    auth.start_session(user)
    auth.set_identity(auth.identity_for(user, 'web', ip=request.remote_addr, request_id=g.identity['request_id']))
    get_db().execute('UPDATE users SET last_login_at=CURRENT_TIMESTAMP WHERE id=?', (user['id'],))
    audit.record('login', 'users', user['id'])


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if not auth.has_users():
        return redirect(url_for('auth.setup'))
    target = auth.safe_next(request.args.get('next'))
    if g.user:
        return redirect(target)
    if request.method == 'POST':
        if auth.login_blocked(request.remote_addr):
            flash(f'Zu viele fehlgeschlagene Anmeldungen. Bitte in {auth.LOGIN_WINDOW_MINUTES} Minuten erneut versuchen.', 'error')
            return render_template('login.html', title='Anmelden'), 429
        user, valid = auth.verify_login(request.form.get('username', '').strip(), request.form.get('password', ''))
        with get_db():
            if valid:
                sign_in(user)
                return redirect(target)
            # Unknown names are not stored: people sometimes type a password there.
            audit.record('login_failed', 'users', user['id'] if user else None, f"Benutzer {user['username']}" if user else 'Unbekannter Benutzername')
        flash('Benutzername oder Passwort ist ungültig.', 'error')
        return render_template('login.html', title='Anmelden'), 401
    return render_template('login.html', title='Anmelden')


@auth_bp.post('/logout')
def logout():
    with get_db():
        audit.record('logout', 'users', g.user['id'])
    session.clear()
    return redirect(url_for('auth.login'))


@auth_bp.get('/account')
def account():
    tokens = get_db().execute('SELECT * FROM api_tokens WHERE user_id=? ORDER BY active DESC,id DESC', (g.user['id'],)).fetchall()
    return render_template('account.html', title='Mein Konto', tokens=tokens, kinds=auth.TOKEN_KINDS, min_password=auth.MIN_PASSWORD,
                           token_roles={key: label for key, label in auth.ROLES.items() if auth.role_at_least(g.user['role'], key)})


@auth_bp.post('/account/password')
@mutation
def change_password():
    _, valid = auth.verify_login(g.user['username'], request.form.get('current_password', ''))
    if not valid:
        raise ValueError('Das aktuelle Passwort ist nicht richtig.')
    matching_passwords()
    auth.set_password(g.user['id'], request.form.get('password'))
    auth.start_session(record('users', g.user['id']))
    flash('Passwort geändert. Andere Sitzungen wurden abgemeldet.', 'success')
    return redirect(url_for('auth.account'))


def issue_token(user_id, back):
    f = request.form
    raw = auth.create_token(user_id, f.get('name'), f.get('kind'), f.get('role'), f.get('expires_at'))
    # Rendered directly instead of flashed: the session cookie is signed, not encrypted.
    return render_template('token_created.html', title='Token angelegt', token=raw, kind=f.get('kind'), back=back)


@auth_bp.post('/account/tokens')
@mutation
def create_own_token():
    return issue_token(g.user['id'], url_for('auth.account'))


@auth_bp.post('/account/tokens/<int:token_id>/revoke')
@mutation
def revoke_own_token(token_id):
    auth.revoke_token(token_id, g.user['id'])
    flash('Token widerrufen.', 'success')
    return redirect(url_for('auth.account'))


@admin_bp.get('/')
def index():
    db = get_db()
    users = db.execute('SELECT * FROM users ORDER BY active DESC,username').fetchall()
    tokens = db.execute('SELECT t.*,u.username FROM api_tokens t JOIN users u ON u.id=t.user_id ORDER BY t.active DESC,t.id DESC').fetchall()
    return render_template('admin.html', title='Benutzer & Tokens', users=users, tokens=tokens, kinds=auth.TOKEN_KINDS)


@admin_bp.route('/users/new', methods=['GET', 'POST'])
@admin_bp.route('/users/<int:user_id>/edit', methods=['GET', 'POST'])
def user_form(user_id=None):
    item = record('users', user_id) if user_id else None
    if request.method == 'POST':
        return save_user(user_id)
    return render_template('user_form.html', title='Benutzer bearbeiten' if item else 'Benutzer anlegen', item=item, min_password=auth.MIN_PASSWORD)


@mutation
def save_user(user_id):
    f = request.form
    if f.get('password') or not user_id:
        matching_passwords()
    if user_id:
        auth.update_user(user_id, f.get('username'), f.get('role'), f.get('active') == 'on', f.get('password', ''))
        if user_id == g.user['id'] and f.get('password'):
            auth.start_session(record('users', user_id))
    else:
        auth.create_user(f.get('username'), f.get('password'), f.get('role'))
    flash('Benutzer gespeichert.', 'success')
    return redirect(url_for('admin.index'))


@admin_bp.post('/tokens')
@mutation
def create_token():
    user_id = request.form.get('user_id', '')
    if not user_id.isdigit():
        raise ValueError('Bitte einen Benutzer wählen.')
    return issue_token(int(user_id), url_for('admin.index'))


@admin_bp.post('/tokens/<int:token_id>/revoke')
@mutation
def revoke_token(token_id):
    auth.revoke_token(token_id)
    flash('Token widerrufen.', 'success')
    return redirect(url_for('admin.index'))


@admin_bp.get('/audit')
def audit_log():
    args = request.args
    try:
        filters = {key: args.get(key, '').strip() for key in ('q', 'action', 'resource', 'source', 'resource_id')}
        filters.update({key: iso_date(args.get(key), True) for key in ('start_date', 'end_date')})
        if filters['resource_id'] and not (filters['resource_id'].isdecimal() and len(filters['resource_id']) < 16):
            raise ValueError('Bitte eine gültige Datensatznummer eingeben.')
        offset = args.get('offset', '0')
        offset = int(offset) if offset.isdecimal() and len(offset) < 10 else 0
    except ValueError as exc:
        abort(400, str(exc))
    if args.get('format') == 'csv':
        return audit_csv(audit.search(limit=-1, **filters)['items'])
    result = audit.search(limit=50, offset=offset, **filters)
    return render_template('audit.html', title='Audit-Log', result=result, filters=filters, resources=audit.RESOURCES, actions=audit.ACTIONS,
                           sources=audit.SOURCES, active_filters={key: value for key, value in filters.items() if value})


def audit_csv(items):
    def values(data):
        return Text(json.dumps(data, ensure_ascii=False) if data else '')
    return csv_file('erp-audit-log.csv', ['Zeitpunkt (UTC)', 'Aktion', 'Datensatzart', 'ID', 'Gehört zu', 'Benutzer', 'Token', 'Quelle', 'IP', 'Anfrage-ID', 'Hinweis', 'Alt', 'Neu'],
        ([row['created_at'], audit.ACTIONS.get(row['action'], row['action']), audit.RESOURCES.get(row['resource'], row['resource']), row['resource_id'],
          f"{audit.RESOURCES[row['parent']]} {row['parent_id']}" if row['parent'] else '', Text(row['actor']), Text(row['token_name']),
          audit.SOURCES.get(row['source'], row['source']), row['ip'], row['request_id'], Text(row['message']), values(row['old_values']), values(row['new_values'])] for row in items))
