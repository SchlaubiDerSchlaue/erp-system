"""Explicit posting rules; tax treatment is selected, never inferred from country alone."""
import re
from . import get_db
from .domain import company, number

TAX_CASES = {
    'standard': 'Standard / Inland',
    'eu_b2b': 'EU B2B / Reverse Charge (geprüft)',
    'eu_b2c': 'EU B2C / OSS (geprüft)',
    'third_country': 'Drittland (geprüft)',
    'reverse_charge': 'Reverse Charge Einkauf (geprüft)',
    'exempt': 'Steuerbefreiung (geprüft)',
}


ACCOUNT_FIELDS = ('revenue_skr03','revenue_skr04','expense_skr03','expense_skr04')
PARTNER_ACCOUNTS = ('debtor_skr03','debtor_skr04','creditor_skr03','creditor_skr04')
ADDRESS_FIELDS = ('street','house_number','address_extra','postal_code','city','region','country_code')


def account_code(value):
    value = (value or '').strip()
    if value and not re.fullmatch(r'[0-9]{1,12}', value):
        raise ValueError('Kontonummern bestehen aus höchstens zwölf Ziffern.')
    return value


def country(value):
    value = (value or '').strip().upper()
    if value and not re.fullmatch(r'[A-Z]{2}', value):
        raise ValueError('Das Land bitte als zweistelligen ISO-Code angeben, z. B. DE, AT oder US.')
    return value


def tax_case(value):
    value = value or 'standard'
    if value not in TAX_CASES:
        raise ValueError('Unbekannter Steuerfall.')
    return value


def rules(product_id):
    return [dict(row) for row in get_db().execute('SELECT * FROM product_account_rules WHERE product_id=? ORDER BY chart,direction,tax_case,country_code',(product_id,))]


def save_rules(product_id, form):
    if 'rules_present' not in form:
        return  # Preserve rules for legacy callers.
    fields = ('rule_chart','rule_direction','rule_country','rule_tax_case','rule_account','rule_vat','rule_tax_code')
    arrays = [form.getlist(key) for key in fields]
    if len({len(a) for a in arrays}) != 1 or len(arrays[0])>100:
        raise ValueError('Bitte vollständige Kontierungsregeln eingeben (höchstens 100).')
    items, seen = [], set()
    for chart,direction,land,case,account,vat,code in zip(*arrays):
        if not account.strip() and not code.strip() and not land.strip() and not vat.strip():
            continue
        if chart not in ('SKR03','SKR04') or direction not in ('sale','purchase'):
            raise ValueError('Kontenrahmen oder Richtung der Regel ist ungültig.')
        land,case,account = country(land),tax_case(case),account_code(account)
        if not account or len(code)>64:
            raise ValueError('Eine Kontierungsregel benötigt ein Konto; Steuerschlüssel höchstens 64 Zeichen.')
        key = (chart,direction,land,case)
        if key in seen:
            raise ValueError('Doppelte Kontierungsregel für Kontenrahmen, Richtung, Land und Steuerfall.')
        seen.add(key)
        items.append((product_id,*key,account,code.strip(),number(vat,100,0,10000)))
    db = get_db()
    db.execute('DELETE FROM product_account_rules WHERE product_id=?',(product_id,))
    db.executemany('INSERT INTO product_account_rules(product_id,chart,direction,country_code,tax_case,account,tax_code,vat_bp) VALUES (?,?,?,?,?,?,?,?)',items)


def posting(product, partner, direction, case='standard', default_vat=None):
    """A country-specific explicit rule wins over a generic rule for this tax case."""
    chart = company()['account_chart']
    case = tax_case(case)
    land = partner['country_code']
    match = get_db().execute("SELECT * FROM product_account_rules WHERE product_id=? AND chart=? AND direction=? AND tax_case=? AND country_code IN ('',?) ORDER BY (country_code!='') DESC LIMIT 1",
                             (product['id'],chart,direction,case,land)).fetchone()
    if case!='standard' and (not land or not match):
        raise ValueError('Für diesen Steuerfall sind ein Partnerland und eine passende Kontierungsregel im gewählten Kontenrahmen erforderlich.')
    prefix = 'revenue' if direction=='sale' else 'expense'
    return dict(account=match['account'] if match else product[f'{prefix}_{chart.lower()}'],account_chart=chart,
                tax_case=case,tax_code=match['tax_code'] if match else '',
                vat_bp=match['vat_bp'] if match else (product['vat_bp'] if default_vat is None else default_vat))


def partner_account(partner, direction):
    return partner[f"{'debtor' if direction=='sale' else 'creditor'}_{company()['account_chart'].lower()}"]
