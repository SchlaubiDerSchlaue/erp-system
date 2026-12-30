"""Monthly preview of contract revenue and cost, using the billing rules of the contracts."""
from datetime import date, timedelta
from decimal import Decimal
from . import get_db
from .accounting import posting
from .contracts import period, segments, snapshot, term_end
from .domain import add_months, iso_date, rounded

MAX_MONTHS = 120


def planning_limit(contract):
    """Automatic renewal continues in the plan until a notice takes effect; billing still ends at end_date."""
    return contract['termination_date'] if contract['auto_renew'] else term_end(contract)


def plan(start_date=None, end_date=None, direction=None, kost1=None, kost2=None, include_drafts=False):
    first = iso_date(start_date or date.today().isoformat())[:7]+'-01'
    last = iso_date(end_date)[:7]+'-01' if end_date else add_months(first,11)
    if last<first or last>=add_months(first,MAX_MONTHS):
        raise ValueError(f'Bitte einen gültigen Zeitraum von höchstens {MAX_MONTHS} Monaten wählen.')
    if direction not in (None,'sale','purchase'):
        raise ValueError('Unbekannte Vertragsrichtung.')
    range_end = (date.fromisoformat(add_months(last,1))-timedelta(days=1)).isoformat()
    months = {}
    current = first
    while current<=last:
        months[current[:7]] = dict(month=current[:7],revenue_cents=0,cost_cents=0,margin_cents=0)
        current = add_months(current,1)
    db = get_db()
    statuses = ('active','paused','draft') if include_drafts else ('active','paused')
    items = []
    for row in db.execute(f"SELECT c.*,p.name AS partner_name FROM contracts c JOIN partners p ON p.id=c.partner_id WHERE c.status IN ({','.join('?'*len(statuses))}) AND c.start_date<=? ORDER BY c.id",(*statuses,range_end)).fetchall():
        if direction and row['direction']!=direction:
            continue
        limit = planning_limit(row)
        lines = [line for line in snapshot(row['id'])['lines'] if (kost1 is None or line['kost1']==kost1) and (kost2 is None or line['kost2']==kost2)]
        partner = db.execute('SELECT * FROM partners WHERE id=?',(row['partner_id'],)).fetchone()
        accounts = {}
        for line in lines:
            product = db.execute('SELECT * FROM products WHERE id=?',(line['product_id'],)).fetchone()
            try:
                accounts[line['id']] = posting(product,partner,row['direction'],row['tax_case'],line['vat_bp'])['account']
            except ValueError:
                accounts[line['id']] = ''  # A missing posting rule must not hide the planned amount.
        start = row['start_date']
        while start and start<=range_end and (not limit or start<=limit):
            end, following, period_days = period(row,start,limit)
            if start>=first:
                for line in lines:
                    # One amount per price segment, rounded exactly like an invoice line.
                    cents = sum(rounded(Decimal(line['quantity_milli'])*price*days/1000/period_days) for _,_,price,days in segments(line,start,end))
                    if not cents:
                        continue
                    items.append(dict(month=start[:7],contract_id=row['id'],contract_number=row['number'],contract_title=row['title'],status=row['status'],
                                      partner=row['partner_name'],direction=row['direction'],description=line['description'],service_start=start,service_end=end,
                                      kost1=line['kost1'],kost2=line['kost2'],account=accounts[line['id']],net_cents=cents))
                    months[start[:7]]['revenue_cents' if row['direction']=='sale' else 'cost_cents'] += cents
            start = following
    items.sort(key=lambda item:(item['month'],item['direction']!='sale',item['contract_id']))
    for month in months.values():
        month['margin_cents'] = month['revenue_cents']-month['cost_cents']
    return dict(start_date=first,end_date=range_end,include_drafts=include_drafts,months=list(months.values()),items=items,
                totals={key:sum(month[key] for month in months.values()) for key in ('revenue_cents','cost_cents','margin_cents')},
                basis='Vertragswerte netto im Monat, in dem die Abrechnungsperiode beginnt. Aktive und pausierte Verträge; automatische Verlängerungen laufen weiter.')
