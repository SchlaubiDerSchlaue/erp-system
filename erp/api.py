"""REST API v1. Bearer tokens only; same services, checks and audit trail as web and MCP."""
from datetime import date
from typing import Literal
from uuid import UUID, uuid4
from flask import Blueprint, current_app, g, jsonify, request
from pydantic import ValidationError
from werkzeug.exceptions import HTTPException
from . import auth, get_db, mcp_access as access, services
from .contracts import bill_contract
from .domain import AccessDenied, Conflict, NotFound
from .mcp_models import (Amount, ContractInput, ContractPatch, DocumentInput, Input, PartnerInput, PartnerPatch,
                         ProductInput, ProductPatch, RightInput, RightPatch, Text)

bp = Blueprint('api', __name__, url_prefix='/api/v1')
INPUTS = {'partners': PartnerInput, 'products': ProductInput, 'data_rights': RightInput, 'contracts': ContractInput, 'documents': DocumentInput}
PATCHES = {'partners': PartnerPatch, 'products': ProductPatch, 'data_rights': RightPatch, 'contracts': ContractPatch}
ENTITY = '<any(partners,products,contracts,data_rights,documents):entity>'


class ActiveInput(Input):
    active: bool


class ActionInput(Input):
    action: Literal['issue', 'accepted', 'rejected', 'convert', 'void']
    reason: Text = ''
    supplier_reference: Text = ''


class PaymentInput(Input):
    amount: Amount
    payment_date: date
    reference: Text = ''


def error(status, code, message, **extra):
    return jsonify(error=dict(code=code, message=message, **extra)), status


@bp.before_request
def authenticate():
    scheme, _, raw = request.headers.get('Authorization', '').partition(' ')
    if scheme.lower() != 'bearer' or not raw.strip():
        return error(401, 'unauthorized', 'Bitte den Header „Authorization: Bearer <API-Token>“ senden.')
    try:
        auth.set_identity(auth.token_identity(raw.strip(), 'api', ip=request.remote_addr))
    except AccessDenied as exc:
        return error(401, 'unauthorized', str(exc))
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        need('write')
    else:
        get_db().execute('BEGIN')  # Consistent snapshot; released when the request ends.


def need(role):
    if not auth.allows(role):
        raise AccessDenied(f'Dieses Token hat nicht die erforderliche Rolle „{auth.ROLES[role]}“.')


@bp.errorhandler(ValueError)
def invalid(exc):
    if isinstance(exc, ValidationError):
        details = [dict(field='.'.join(map(str, item['loc'])), message=item['msg']) for item in exc.errors()]
        return error(422, 'validation_error', 'Die Eingaben sind ungültig.', details=details)
    for kind, status, code in ((AccessDenied, 403, 'forbidden'), (NotFound, 404, 'not_found'), (Conflict, 409, 'conflict')):
        if isinstance(exc, kind):
            return error(status, code, str(exc))
    return error(400, 'bad_request', str(exc))


@bp.errorhandler(HTTPException)
def http_error(exc):
    return error(exc.code, exc.name.lower().replace(' ', '_'), exc.description)


def integer(name, default, low, high):
    value = request.args.get(name, str(default))
    if not value.isdecimal() or len(value) > 9 or not low <= int(value) <= high:
        raise ValueError(f'{name} muss eine ganze Zahl zwischen {low} und {high} sein.')
    return int(value)


def flag(name, default=None):
    value = request.args.get(name)
    if value is None:
        return default
    if value not in ('true', 'false'):
        raise ValueError(f'{name} muss true oder false sein.')
    return value == 'true'


def body():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError('Bitte ein JSON-Objekt senden.')
    return data


def etag():
    value = request.headers.get('If-Match', '').strip().removeprefix('W/').strip('"')
    if not value:
        raise ValueError('Bitte die zuletzt gelesene etag im Header If-Match senden.')
    return value


def write(name, payload, operation, status=200):
    """Idempotency-Key (UUID) makes a repeated request return the first result."""
    key = request.headers.get('Idempotency-Key')
    try:
        request_id = UUID(key) if key else uuid4()
    except ValueError:
        raise ValueError('Idempotency-Key muss eine UUID sein.') from None
    # The payload is tied to the user, so nobody receives the stored answer of someone else.
    payload = dict(payload, user_id=g.identity['user_id'])
    return respond(access.write(current_app._get_current_object(), True, name, request_id, payload, operation, g.identity), status)


def respond(result, status=200):
    response = jsonify(result)
    response.status_code = status
    if result.get('etag'):
        response.headers['ETag'] = f"\"{result['etag']}\""
    return response


@bp.get('/me')
def me():
    return jsonify(user=g.identity['actor'], token=g.identity['token_name'], role=g.identity['role'])


@bp.get(f'/{ENTITY}')
def list_entity(entity):
    args = request.args
    active = flag('active')
    return jsonify(access.list_records(entity, args.get('q', ''), integer('limit', 25, 1, 100), integer('offset', 0, 0, 1000000),
                                       args.get('direction'), args.get('status'), args.get('kind'), None if active is None else int(active)))


@bp.get(f'/{ENTITY}/<int:record_id>')
def get_entity(entity, record_id):
    return respond(access.get_record(entity, record_id))


@bp.post(f'/{ENTITY}')
def create_entity(entity):
    data = INPUTS[entity].model_validate(body())
    return write(f'api_create_{entity}', data.model_dump(mode='json'), lambda: access.create(entity, data), 201)


@bp.patch('/<any(partners,products,contracts,data_rights):entity>/<int:record_id>')
def patch_entity(entity, record_id):
    values = body()
    reason = values.pop('change_reason', '') if entity == 'contracts' else ''
    if entity == 'contracts' and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError('Vertragsänderungen benötigen change_reason.')
    changes, expected = PATCHES[entity].model_validate(values), etag()
    payload = dict(id=record_id, changes=changes.model_dump(mode='json', exclude_unset=True), etag=expected, reason=reason)
    return write(f'api_update_{entity}', payload, lambda: access.patch(entity, record_id, expected, changes, reason))


@bp.post('/<any(partners,products,data_rights):entity>/<int:record_id>/active')
def set_active(entity, record_id):
    data, expected = ActiveInput.model_validate(body()), etag()

    def operation():
        access.expect(entity, record_id, expected)
        services.set_active(entity, record_id, data.active)
        return access.get_record(entity, record_id)
    return write('api_set_active', dict(entity=entity, id=record_id, active=data.active, etag=expected), operation)


@bp.post('/documents/<int:record_id>/actions')
def document_action(record_id):
    data, expected = ActionInput.model_validate(body()), etag()

    def operation():
        access.expect('documents', record_id, expected)
        return access.get_record('documents', services.document_action(record_id, data.action, data.model_dump()))
    return write('api_document_action', dict(data.model_dump(), id=record_id, etag=expected), operation)


@bp.post('/documents/<int:record_id>/payments')
def add_payment(record_id):
    data, expected = PaymentInput.model_validate(body()), etag()
    values = data.model_dump(mode='json')

    def operation():
        access.expect('documents', record_id, expected)
        services.add_payment(record_id, values)
        return access.get_record('documents', record_id)
    return write('api_add_payment', dict(values, id=record_id, etag=expected), operation, 201)


@bp.post('/contracts/<int:record_id>/bill')
def bill(record_id):
    expected = etag()

    def operation():
        current = access.expect('contracts', record_id, expected)
        doc_id = bill_contract(record_id, current['record']['version'])
        return {'document': access.get_record('documents', doc_id) if doc_id else None, 'contract': access.get_record('contracts', record_id)}
    return write('api_bill_contract', dict(id=record_id, etag=expected), operation)


@bp.get('/planning')
def planning():
    from .planning import plan
    args = request.args
    return jsonify(plan(args.get('start_date'), args.get('end_date'), args.get('direction'), args.get('kost1'), args.get('kost2'), flag('include_drafts', False)))


@bp.get('/reports/cost-centers')
def cost_centers():
    from .reports import cost_center_report
    args = request.args
    return jsonify(cost_center_report(args.get('start_date'), args.get('end_date'), args.get('group_by', 'both'), args.get('kost1'), args.get('kost2')))


@bp.get('/audit')
def audit_trail():
    from .audit import search
    from .domain import iso_date
    need('admin')
    args = request.args
    filters = {key: args.get(key) for key in ('q', 'action', 'resource', 'source')}
    filters.update({key: iso_date(args.get(key), True) for key in ('start_date', 'end_date')})
    if 'resource_id' in args:
        filters['resource_id'] = integer('resource_id', 0, 1, 999999999)
    return jsonify(search(integer('limit', 25, 1, 100), integer('offset', 0, 0, 1000000), **filters))
