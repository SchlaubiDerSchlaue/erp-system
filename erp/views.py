import csv
import io
import json
import sqlite3
import tempfile
from pathlib import Path
from datetime import date, timedelta
from decimal import Decimal
from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from . import get_db
from .domain import (KINDS, STATUSES, company, create_document,
                     document_status, document_totals, iso_date, issue_document, number, required, rounded, line_net)

bp = Blueprint("web", __name__)


def mutation(handler):
    """Serialize read/validate/write operations and roll back the entire action on error."""
    @wraps(handler)
    def wrapped(*args, **kwargs):
        db = get_db()
        try:
            db.execute("BEGIN IMMEDIATE")
            response = handler(*args, **kwargs)
            db.commit()
            return response
        except (ValueError, sqlite3.IntegrityError) as exc:
            db.rollback()
            message = str(exc) if isinstance(exc, ValueError) else "Die Aktion kollidiert mit bestehenden Daten. Bitte die Eingaben prüfen."
            flash(message, "error")
            return render_template("error.html", message=message), 400
        except Exception:
            db.rollback()
            raise
    return wrapped


def record(table, record_id):
    # Only hardcoded table names are passed by application routes.
    item = get_db().execute(f"SELECT * FROM {table} WHERE id=?", (record_id,)).fetchone()
    if item is None:
        abort(404)
    return item


def log(event, detail):
    from .domain import log as write_log
    write_log(event,detail)


@bp.get("/")
def dashboard():
    db = get_db()
    docs = db.execute("SELECT d.*,p.name AS partner_name FROM documents d JOIN partners p ON p.id=d.partner_id ORDER BY d.id DESC").fetchall()
    invoices = [d for d in docs if d["kind"] == "invoice" and d["status"] == "issued"]
    purchases = [d for d in docs if d["kind"] == "purchase" and d["status"] == "issued"]
    open_invoices = [d for d in invoices if document_totals(d["id"])["open"] > 0]
    month = date.today().isoformat()[:7]
    revenue = sum(document_totals(d["id"])["net"] for d in invoices if d["issue_date"].startswith(month))
    costs = sum(document_totals(d["id"])["net"] for d in purchases if d["issue_date"].startswith(month))
    from .contracts import contract_value, expired, notice, term_end
    all_contracts = db.execute("SELECT c.*,p.name AS partner_name FROM contracts c JOIN partners p ON p.id=c.partner_id WHERE c.status='active' ORDER BY c.next_date").fetchall()
    upcoming = [c for c in all_contracts if c['next_date'] and (not term_end(c) or c['next_date']<=term_end(c))]
    current_contracts = [c for c in all_contracts if c['start_date']<=date.today().isoformat() and (not term_end(c) or term_end(c)>=date.today().isoformat())]
    mrr = sum(rounded(Decimal(contract_value(c['id']))/c['interval_months']) for c in current_contracts if c['direction']=='sale' and c['interval_months'])
    horizon = (date.today() + timedelta(days=30)).isoformat()
    licenses = db.execute("SELECT r.*,p.name AS product_name FROM data_rights r JOIN products p ON p.id=r.product_id WHERE r.active=1 AND r.end_date<=? ORDER BY r.end_date", (horizon,)).fetchall()
    running = db.execute("SELECT c.*,p.name AS partner_name FROM contracts c JOIN partners p ON p.id=c.partner_id WHERE c.status IN ('active','paused')").fetchall()
    deadlines = sorted((dict(c,**notice(c)) for c in running if (notice(c)['deadline'] or '9999')<=horizon),key=lambda c:c['deadline'])
    ended = [c for c in running if expired(c)]
    return render_template("dashboard.html", title="Überblick", docs=docs[:6], open_invoices=open_invoices,
        revenue=revenue, costs=costs, mrr=mrr, active_contract_count=len(current_contracts), receivables=sum(document_totals(d["id"])["open"] for d in invoices),
        payables=sum(document_totals(d["id"])["open"] for d in purchases), contracts=upcoming[:5], licenses=licenses,deadlines=deadlines,ended=ended,
        kinds=KINDS, statuses=STATUSES, empty=not docs and not db.execute("SELECT 1 FROM partners LIMIT 1").fetchone())


@bp.get("/partners")
def partners():
    query = request.args.get("q", "").strip()
    rows = get_db().execute("SELECT * FROM partners WHERE name LIKE ? OR email LIKE ? ORDER BY active DESC,name", (f"%{query}%", f"%{query}%")).fetchall()
    return render_template("partners.html", title="Geschäftspartner", rows=rows, query=query)


@bp.route("/partners/new", methods=["GET", "POST"])
@bp.route("/partners/<int:item_id>/edit", methods=["GET", "POST"])
def partner_form(item_id=None):
    item = record("partners", item_id) if item_id else None
    if request.method == "POST":
        return save_partner(item_id)
    return render_template("partner_form.html", title="Geschäftspartner bearbeiten" if item else "Neuer Geschäftspartner", item=item)


@mutation
def save_partner(item_id):
    from .services import save_partner as save
    save(request.form, item_id)
    flash("Geschäftspartner gespeichert.", "success")
    return redirect(url_for("web.partners"))


@bp.post("/partners/<int:item_id>/archive")
@mutation
def archive_partner(item_id):
    item = record("partners", item_id)
    get_db().execute("UPDATE partners SET active=? WHERE id=?", (0 if item["active"] else 1, item_id))
    log("Geschäftspartner archiviert/aktiviert", str(item_id))
    return redirect(url_for("web.partners"))


@bp.get("/products")
def products():
    query = request.args.get("q", "").strip()
    rows = get_db().execute("SELECT r.*,p.name AS supplier_name FROM products r LEFT JOIN partners p ON p.id=r.supplier_id WHERE r.name LIKE ? ORDER BY r.active DESC,r.name", (f"%{query}%",)).fetchall()
    return render_template("products.html", title="Produkte", rows=rows, query=query)


@bp.route("/products/new", methods=["GET", "POST"])
@bp.route("/products/<int:item_id>/edit", methods=["GET", "POST"])
def product_form(item_id=None):
    item = record("products", item_id) if item_id else None
    if request.method == "POST":
        return save_product(item_id)
    suppliers = get_db().execute("SELECT * FROM partners WHERE role IN ('supplier','both') AND active=1 ORDER BY name").fetchall()
    rules = [dict(row) for row in get_db().execute('SELECT * FROM product_account_rules WHERE product_id=? ORDER BY chart,direction,country_code,tax_case',(item_id,))] if item else []
    return render_template("product_form.html", title="Produkt bearbeiten" if item else "Neues Produkt", item=item, suppliers=suppliers,account_rules=rules)


@mutation
def save_product(item_id):
    from .services import save_product as save
    save(request.form, item_id)
    flash("Produkt gespeichert.", "success")
    return redirect(url_for("web.products"))


@bp.post("/products/<int:item_id>/archive")
@mutation
def archive_product(item_id):
    item = record("products", item_id)
    get_db().execute("UPDATE products SET active=? WHERE id=?", (0 if item["active"] else 1, item_id))
    log("Produkt archiviert/aktiviert", str(item_id))
    return redirect(url_for("web.products"))


@bp.get("/documents")
def documents():
    kind = request.args.get("kind", "invoice")
    if kind not in KINDS:
        abort(404)
    q = request.args.get("q", "").strip()
    rows = get_db().execute("SELECT d.*,p.name AS partner_name FROM documents d JOIN partners p ON p.id=d.partner_id WHERE d.kind=? AND (p.name LIKE ? OR COALESCE(d.number,'Entwurf') LIKE ?) ORDER BY d.id DESC", (kind, f"%{q}%", f"%{q}%")).fetchall()
    status = request.args.get("status", "")
    if status:
        rows = [r for r in rows if document_status(r) == status]
    return render_template("documents.html", title={"invoice": "Rechnungen", "quote": "Angebote", "purchase": "Einkauf"}[kind], rows=rows, kind=kind, kinds=KINDS, statuses=STATUSES, query=q, selected_status=status)


@bp.route("/documents/new", methods=["GET", "POST"])
def document_form():
    if request.method == "POST":
        return save_document()
    kind = request.args.get("kind", "invoice")
    if kind not in KINDS:
        abort(404)
    role = "supplier" if kind == "purchase" else "customer"
    partners = get_db().execute("SELECT * FROM partners WHERE active=1 AND role IN (?, 'both') ORDER BY name", (role,)).fetchall()
    products = get_db().execute("SELECT * FROM products WHERE active=1 ORDER BY name").fetchall()
    due = (date.today() + timedelta(days=company()["payment_days"])).isoformat()
    return render_template("document_form.html", title=f"{KINDS[kind]} erstellen", kind=kind, partners=partners, products=products, due=due)


@mutation
def save_document():
    doc_id = create_document(request.form)
    flash("Entwurf angelegt. Bitte prüfen und anschließend festschreiben.", "success")
    return redirect(url_for("web.document_detail", doc_id=doc_id))


@bp.get("/documents/<int:doc_id>")
def document_detail(doc_id):
    doc = record("documents", doc_id)
    partner = json.loads(doc["partner_snapshot"]) if doc["partner_snapshot"] else dict(record("partners", doc["partner_id"]))
    profile = json.loads(doc["company_snapshot"]) if doc["company_snapshot"] else company()
    lines = [dict(row) for row in get_db().execute("SELECT * FROM document_lines WHERE document_id=? ORDER BY id", (doc_id,))]
    for line in lines:
        line['net_cents'] = line_net(line)
    payments = get_db().execute("SELECT * FROM payments WHERE document_id=? ORDER BY payment_date,id", (doc_id,)).fetchall()
    linked = get_db().execute("SELECT * FROM documents WHERE source_quote_id=?", (doc_id,)).fetchone()
    return render_template("document_detail.html", title=doc["number"] or f"Entwurf #{doc_id}", doc=doc, partner=partner, profile=profile, lines=lines, payments=payments, linked=linked, kinds=KINDS, statuses=STATUSES, total=document_totals(doc_id), status=document_status(doc))


@bp.post("/documents/<int:doc_id>/action")
@mutation
def document_action(doc_id):
    from .services import document_action as apply_action
    doc = record("documents", doc_id)
    result_id = apply_action(doc_id, request.form.get("action"), request.form)
    if result_id is None:
        return redirect(url_for("web.documents",kind=doc["kind"]))
    flash("Beleg aktualisiert.", "success")
    return redirect(url_for("web.document_detail",doc_id=result_id))


@bp.post("/documents/<int:doc_id>/payments")
@mutation
def payment(doc_id):
    from .services import add_payment
    record("documents", doc_id)
    add_payment(doc_id,request.form)
    flash("Zahlung erfasst.", "success")
    return redirect(url_for("web.document_detail",doc_id=doc_id))


@bp.get("/subscriptions")
def subscriptions():
    return redirect(url_for('contracts.index', direction='sale'))


@bp.get("/subscriptions/new")
def subscription_form():
    return redirect(url_for('contracts.form', direction='sale'))

@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        return save_settings()
    events = get_db().execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT 30").fetchall()
    return render_template("settings.html", title="Einstellungen", events=events)


@mutation
def save_settings():
    f = request.form
    days = number(f.get("payment_days"), 1, 0, 365)
    chart = f.get('account_chart',company()['account_chart'])
    if chart not in ('SKR03','SKR04'):
        raise ValueError('Bitte SKR03 oder SKR04 wählen.')
    get_db().execute("UPDATE company SET name=?,address=?,email=?,tax_id=?,vat_id=?,iban=?,payment_days=?,invoice_note=? WHERE id=1", (required(f.get("name"), "Firmenname"), required(f.get("address"), "Anschrift"), f.get("email", "").strip(), f.get("tax_id", "").strip(), f.get("vat_id", "").strip(), f.get("iban", "").strip(), days, f.get("invoice_note", "").strip()))
    log("Firmeneinstellungen geändert", f["name"])
    get_db().execute('UPDATE company SET account_chart=? WHERE id=1',(chart,))
    flash("Einstellungen gespeichert.", "success")
    return redirect(url_for("web.settings"))


@bp.post("/backup")
def backup():
    source = get_db()
    # A standalone backup must use rollback journaling rather than a WAL header.
    # SQLite's in-memory deserialize API cannot reopen a WAL-mode snapshot.
    with tempfile.TemporaryDirectory(prefix="signal-backup-") as directory:
        path = Path(directory) / "backup.sqlite3"
        target = sqlite3.connect(path)
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            data = target.serialize()
        finally:
            target.close()
    from .audit import record as audit_event
    with source:
        audit_event("backup", "company", 1)
    return send_file(io.BytesIO(data), mimetype="application/vnd.sqlite3", as_attachment=True, download_name=f"erp-backup-{date.today().isoformat()}.sqlite3")


@bp.get("/export/documents.csv")
def export_documents():
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(["Belegart", "Nummer", "Geschäftspartner", "Datum", "Fälligkeit", "Status", "Netto EUR", "USt EUR", "Brutto EUR", "Bezahlt EUR", "Offen EUR"])
    for doc in get_db().execute("SELECT d.*,p.name AS partner_name FROM documents d JOIN partners p ON p.id=d.partner_id ORDER BY d.id"):
        values = document_totals(doc["id"])
        # Prevent spreadsheet formula evaluation of user-supplied cells.
        cells = [KINDS[doc["kind"]], doc["number"] or f"Entwurf {doc['id']}", doc["partner_name"], doc["issue_date"], doc["due_date"], STATUSES[document_status(doc)]]
        cells = ["'" + c if c.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else c for c in cells]
        writer.writerow(cells + [f"{Decimal(values[k])/100:.2f}".replace(".", ",") for k in ("net", "tax", "gross", "paid", "open")])
    return send_file(io.BytesIO(stream.getvalue().encode("utf-8-sig")), mimetype="text/csv; charset=utf-8", as_attachment=True, download_name="erp-belege.csv")


@bp.app_errorhandler(404)
def missing(error):
    if request.path.startswith("/api/"):
        from .api import http_error
        return http_error(error)
    return render_template("error.html", message="Dieser Datensatz oder diese Seite wurde nicht gefunden."), 404


@bp.app_errorhandler(403)
def forbidden(error):
    return render_template("error.html", message=error.description, heading="Zugriff nicht erlaubt."), 403


@bp.app_errorhandler(400)
def bad_request(error):
    return render_template("error.html", message=error.description), 400


@bp.app_errorhandler(413)
def too_large(error):
    return render_template('error.html',message='Die Übertragung ist zu groß. Ein einzelner Anhang darf höchstens 10 MiB groß sein.'),413


@bp.get('/reports/cost-centers')
def cost_centers():
    from .reports import cost_center_report
    try:
        report = cost_center_report(request.args.get('start_date'),request.args.get('end_date'),request.args.get('group_by','both'),
                                    request.args.get('kost1') if 'kost1' in request.args and request.args.get('filter_kost1') else None,
                                    request.args.get('kost2') if 'kost2' in request.args and request.args.get('filter_kost2') else None)
    except ValueError as exc:
        abort(400,str(exc))
    if request.args.get('format')=='csv':
        stream = io.StringIO(newline='')
        writer = csv.writer(stream,delimiter=';')
        writer.writerow(['Kost1','Kost2','Nettoerlöse EUR','Nettoeinkauf EUR','Differenz EUR','Positionen'])
        for row in report['items']:
            codes = [row[k] or '' for k in ('kost1','kost2')]
            codes = ["'"+v if v.lstrip().startswith(('=','+','-','@','\t','\r')) else v for v in codes]
            writer.writerow(codes+[f"{Decimal(row[k])/100:.2f}".replace('.',',') for k in ('revenue_cents','cost_cents','margin_cents')]+[row['line_count']])
        return send_file(io.BytesIO(stream.getvalue().encode('utf-8-sig')),mimetype='text/csv; charset=utf-8',as_attachment=True,download_name='erp-kostenstellen.csv')
    return render_template('cost_centers.html',title='Kostenstellenauswertung',report=report)
