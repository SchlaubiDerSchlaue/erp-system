import calendar
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from . import get_db
from flask import g

KINDS = {"quote": "Angebot", "invoice": "Rechnung", "purchase": "Eingangsrechnung"}
STATUSES = {"draft": "Entwurf", "issued": "Offen", "partial": "Teilbezahlt", "paid": "Bezahlt", "overdue": "Überfällig", "void": "Storniert", "sent": "Versendet", "accepted": "Angenommen", "rejected": "Abgelehnt"}


class NotFound(ValueError):
    pass


class Conflict(ValueError):
    pass


class AccessDenied(ValueError):
    pass


def number(value, scale=100, minimum=0, maximum=10**12):
    try:
        amount = Decimal(str(value).strip().replace(",", "."))
        if not amount.is_finite() or amount < 0 or amount > Decimal(maximum) / scale:
            raise ValueError()
        scaled = amount * scale
        if not amount.is_finite() or scaled != scaled.to_integral_value() or not minimum <= scaled <= maximum:
            raise ValueError()
        return int(scaled)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Bitte einen gültigen Betrag bzw. eine gültige Menge mit passender Dezimalzahl eingeben.")


def iso_date(value, optional=False):
    if not value and optional:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise ValueError("Bitte ein gültiges Datum eingeben.")


def required(value, label):
    value = (value or "").strip()
    if not value:
        raise ValueError(f"{label} ist erforderlich.")
    if len(value) > 5000:
        raise ValueError(f"{label} ist zu lang.")
    return value


def company():
    return get_db().execute("SELECT * FROM company WHERE id=1").fetchone()


def log(event, detail):
    if g.get('audit_actor'):
        detail = f"[{g.audit_actor}] {detail}"
    get_db().execute("INSERT INTO audit_log(event,detail) VALUES (?,?)", (event, detail))


def lines(document_id):
    return get_db().execute("SELECT * FROM document_lines WHERE document_id=? ORDER BY id", (document_id,)).fetchall()


def rounded(value):
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def line_net(line):
    return rounded(Decimal(line['quantity_milli'])*line['price_cents']*line['billing_days']/1000/line['period_days'])


def document_totals(document_id):
    net = tax = 0
    groups = {}
    for line in lines(document_id):
        subtotal = line_net(line)
        net += subtotal
        groups[line["vat_bp"]] = groups.get(line["vat_bp"], 0) + subtotal
    taxes = {rate: rounded(Decimal(base) * rate / 10000) for rate, base in groups.items()}
    tax = sum(taxes.values())
    paid = get_db().execute("SELECT COALESCE(SUM(amount_cents),0) FROM payments WHERE document_id=?", (document_id,)).fetchone()[0]
    return dict(net=net, tax=tax, gross=net+tax, paid=paid, balance=net+tax-paid, open=max(0,net+tax-paid), taxes=taxes)


def document_status(doc):
    if doc["status"] != "issued":
        return doc["status"]
    total = document_totals(doc["id"])
    if total["balance"] <= 0:
        return "paid"
    if doc["due_date"] < date.today().isoformat():
        return "overdue"
    return "partial" if total["paid"] else "issued"


def validate_rights(product, service_end, service_start=None):
    if product["kind"] == "data" and product["source"] == "purchased":
        rights = get_db().execute("SELECT 1 FROM data_rights WHERE product_id=? AND active=1 AND redistribution=1 AND (start_date IS NULL OR start_date<=?) AND (end_date IS NULL OR end_date>=?) LIMIT 1", (product['id'],service_start or service_end,service_end)).fetchone()
        if not rights:
            raise ValueError(f"Für {product['name']} fehlt ein aktives Datenrecht mit Weiterverkaufserlaubnis für den gesamten Leistungszeitraum.")


def create_document(form):
    from .accounting import posting, tax_case, partner_account
    db = get_db()
    kind = form.get("kind")
    if kind not in KINDS:
        raise ValueError("Unbekannte Belegart.")
    partner = db.execute("SELECT * FROM partners WHERE id=? AND active=1", (form.get("partner_id"),)).fetchone()
    roles = ("supplier", "both") if kind == "purchase" else ("customer", "both")
    if not partner or partner["role"] not in roles:
        raise ValueError("Bitte einen passenden aktiven Geschäftspartner wählen.")
    issue = iso_date(form.get("issue_date"))
    due = iso_date(form.get("due_date"))
    start = iso_date(form.get("service_start"), True)
    end = iso_date(form.get("service_end"), True)
    if due < issue or bool(start) != bool(end) or (start and end < start):
        raise ValueError("Fälligkeit oder Leistungszeitraum ist ungültig.")
    product_ids = form.getlist("product_id")
    quantities, prices = form.getlist("quantity"), form.getlist("price")
    if not product_ids or len(product_ids) > 100 or len(quantities) != len(product_ids) or len(prices) != len(product_ids):
        raise ValueError("Bitte mindestens eine vollständige Position erfassen.")
    items = []
    case = tax_case(form.get('tax_case'))
    direction = 'purchase' if kind=='purchase' else 'sale'
    for index, product_id in enumerate(product_ids):
        product = db.execute("SELECT * FROM products WHERE id=? AND active=1", (product_id,)).fetchone()
        if not product:
            raise ValueError("Bitte für jede Position ein aktives Produkt wählen.")
        quantity = number(quantities[index], 1000, 1)
        price = number(prices[index])
        coding = posting(product,partner,direction,case)
        items.append((product['id'],product['name'],quantity,price,coding['vat_bp'],product['kost1'],product['kost2'],
                      coding['account'],coding['account_chart'],case,coding['tax_code']))
    doc_id = db.execute("INSERT INTO documents(kind,partner_id,issue_date,due_date,service_start,service_end,reference,notes) VALUES (?,?,?,?,?,?,?,?)",
                        (kind, partner["id"], issue, due, start, end, form.get("reference", "").strip(), form.get("notes", "").strip())).lastrowid
    db.execute('UPDATE documents SET tax_case=?,account_chart=?,partner_account=?,partner_snapshot=? WHERE id=?',
               (case,company()['account_chart'],partner_account(partner,direction),json.dumps(dict(partner)),doc_id))
    db.executemany("INSERT INTO document_lines(document_id,product_id,description,quantity_milli,price_cents,vat_bp,kost1,kost2,account,account_chart,tax_case,tax_code) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [(doc_id, *item) for item in items])
    log("Beleg erstellt", f"{KINDS[kind]} / Entwurf {doc_id}")
    return doc_id


def issue_document(doc_id):
    db = get_db()
    doc = db.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not doc or doc["status"] != "draft":
        raise ValueError("Nur Entwürfe können festgeschrieben werden.")
    profile = dict(company())
    profile['account_chart'] = doc['account_chart'] or profile['account_chart']
    if not profile["name"] or not profile["address"]:
        raise ValueError("Bitte zuerst Firmenname und Anschrift unter Einstellungen ergänzen.")
    if not lines(doc_id):
        raise ValueError("Der Beleg enthält keine Positionen.")
    partner = db.execute("SELECT * FROM partners WHERE id=? AND active=1", (doc["partner_id"],)).fetchone()
    allowed_roles = ("supplier", "both") if doc["kind"] == "purchase" else ("customer", "both")
    if not partner or partner["role"] not in allowed_roles:
        raise ValueError("Der Geschäftspartner ist nicht mehr aktiv oder hat keine passende Rolle.")
    if doc["kind"] != "purchase":
        for item in lines(doc_id):
            product = db.execute("SELECT * FROM products WHERE id=?", (item["product_id"],)).fetchone()
            if not product["active"]:
                raise ValueError("Ein Produkt wurde archiviert. Bitte den Entwurf neu anlegen.")
            validate_rights(product, item['service_end'] or doc['service_end'] or doc['issue_date'],item['service_start'] or doc['service_start'] or doc['issue_date'])
    year = doc["issue_date"][:4]
    db.execute("INSERT INTO counters(kind,year,value) VALUES (?,?,1) ON CONFLICT(kind,year) DO UPDATE SET value=value+1", (doc["kind"], year))
    sequence = db.execute("SELECT value FROM counters WHERE kind=? AND year=?", (doc["kind"], year)).fetchone()[0]
    prefix = {"quote": "AN", "invoice": "RE", "purchase": "ER"}[doc["kind"]]
    code = f"{prefix}-{year}-{sequence:05d}"
    # Country and address must remain consistent with the posting rules selected
    # when the draft was generated. Legacy drafts take their first snapshot here.
    partner = json.loads(doc['partner_snapshot']) if doc['partner_snapshot'] else dict(partner)
    status = "sent" if doc["kind"] == "quote" else "issued"
    db.execute("UPDATE documents SET number=?,status=?,partner_snapshot=?,company_snapshot=? WHERE id=?", (code, status, json.dumps(partner), json.dumps(profile), doc_id))
    log("Beleg festgeschrieben", code)


def add_months(value, months, anchor_day=None):
    current = date.fromisoformat(value)
    month_index = current.year * 12 + current.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    return date(year, month, min(anchor_day or current.day, calendar.monthrange(year, month)[1])).isoformat()


