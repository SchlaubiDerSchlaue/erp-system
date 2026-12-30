"""Cost center reporting from frozen, issued document lines, net of VAT."""
from datetime import date
from . import get_db
from .domain import iso_date, line_net


def cost_center_report(start_date=None,end_date=None,group_by='both',kost1=None,kost2=None):
    start_date = iso_date(start_date or date.today().replace(month=1,day=1).isoformat())
    end_date = iso_date(end_date or date.today().isoformat())
    if start_date>end_date or group_by not in ('kost1','kost2','both'):
        raise ValueError('Bitte einen gültigen Zeitraum und eine Gruppierung wählen.')
    where,params = ["d.status='issued'","d.kind IN ('invoice','purchase')",'d.issue_date BETWEEN ? AND ?'],[start_date,end_date]
    for key,value in (('kost1',kost1),('kost2',kost2)):
        if value is not None:
            if len(value)>64:
                raise ValueError('Kostenstellencodes dürfen höchstens 64 Zeichen enthalten.')
            where.append('l.'+key+'=?')
            params.append(value)
    groups = {}
    for row in get_db().execute('SELECT l.*,d.kind FROM document_lines l JOIN documents d ON d.id=l.document_id WHERE '+' AND '.join(where),params):
        key = (row['kost1'] if group_by in ('kost1','both') else None,row['kost2'] if group_by in ('kost2','both') else None)
        item = groups.setdefault(key,dict(kost1=key[0],kost2=key[1],revenue_cents=0,cost_cents=0,margin_cents=0,line_count=0))
        item['revenue_cents' if row['kind']=='invoice' else 'cost_cents'] += line_net(row)
        item['line_count'] += 1
    rows = sorted(groups.values(),key=lambda r:((r['kost1'] or ''),(r['kost2'] or '')))
    for row in rows:
        row['margin_cents'] = row['revenue_cents']-row['cost_cents']
    total = {key:sum(row[key] for row in rows) for key in ('revenue_cents','cost_cents','margin_cents','line_count')}
    return dict(start_date=start_date,end_date=end_date,group_by=group_by,items=rows,totals=total,
                basis='Belegdatum; festgeschriebene Ausgangs- und Eingangsrechnungen; Nettowerte. Keine periodengerechte Ergebnisrechnung.')
