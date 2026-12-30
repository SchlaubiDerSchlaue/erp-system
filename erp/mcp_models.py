"""Typed MCP inputs. Currency values are decimal strings in EUR, never floats."""
from copy import deepcopy
from datetime import date
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, create_model

Text = Annotated[str, Field(max_length=5000)]
Code = Annotated[str, Field(max_length=64)]
Amount = Annotated[str, Field(min_length=1,max_length=32,description='Dezimalzahl als Text; EUR bei Preisen, z. B. "49.90". Mengen maximal 3 Nachkommastellen.')]
ID = Annotated[int, Field(gt=0)]
TaxCase = Literal['standard','eu_b2b','eu_b2c','third_country','reverse_charge','exempt']


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)


class PartnerInput(Input):
    name: Text
    role: Literal['customer','supplier','both']
    address: Text = ''
    street: Text = ''
    house_number: Text = ''
    address_extra: Text = ''
    postal_code: Text = ''
    city: Text = ''
    region: Text = ''
    country_code: Annotated[str,Field(max_length=2)] = ''
    debtor_skr03: Code = ''
    debtor_skr04: Code = ''
    creditor_skr03: Code = ''
    creditor_skr04: Code = ''
    email: Text = ''
    phone: Text = ''
    vat_id: Text = ''
    notes: Text = ''


class AccountRuleInput(Input):
    chart: Literal['SKR03','SKR04']
    direction: Literal['sale','purchase']
    country_code: Annotated[str,Field(max_length=2)] = ''
    tax_case: TaxCase = 'standard'
    account: Code
    vat: Amount
    tax_code: Code = ''


class ProductInput(Input):
    name: Text
    kind: Literal['software','data','service']
    price: Amount
    cost: Amount = '0'
    vat: Amount = '19'
    unit: Text = 'Lizenz'
    source: Literal['own','purchased'] = 'own'
    supplier_id: ID | None = None
    kost1: Code = ''
    kost2: Code = ''
    revenue_skr03: Code = ''
    revenue_skr04: Code = ''
    expense_skr03: Code = ''
    expense_skr04: Code = ''
    account_rules: Annotated[list[AccountRuleInput],Field(max_length=100)] = []


class RightInput(Input):
    product_id: ID
    name: Text
    supplier_id: ID | None = None
    purchase_contract_id: ID | None = None
    reference: Text = ''
    start_date: date | None = None
    end_date: date | None = None
    redistribution: bool = False
    scope: Text = ''
    active: bool = True


class DocumentLineInput(Input):
    product_id: ID
    quantity: Amount
    price: Amount


class PricePeriodInput(Input):
    valid_from: date
    valid_to: date | None = None
    price: Amount


class ContractLineInput(DocumentLineInput):
    kost1: Code | None = None
    kost2: Code | None = None
    line_key: Annotated[str,Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')] | None = None
    start_date: date | None = None
    end_date: date | None = None
    price_periods: Annotated[list[PricePeriodInput],Field(max_length=100)] = []


class ContractInput(Input):
    direction: Literal['sale','purchase']
    tax_case: TaxCase = 'standard'
    title: Text
    partner_id: ID
    status: Literal['draft','active','paused','terminated'] = 'draft'
    start_date: date
    signed_date: date | None = None
    end_date: date | None = None
    cancellation_date: date | None = None
    termination_date: date | None = None
    notice_deadline: date | None = None
    notice_days: Annotated[int, Field(ge=0,le=3650,description='Zahlenwert der Kündigungsfrist in notice_unit.')] = 0
    notice_unit: Literal['days','weeks','months'] = 'days'
    renewal_months: Annotated[int, Field(ge=0,le=120)] = 0
    auto_renew: bool = False
    interval_months: Literal[0,1,3,12] = 1
    notes: Text = ''
    lines: Annotated[list[ContractLineInput], Field(min_length=1,max_length=100)]


class DocumentInput(Input):
    kind: Literal['quote','invoice','purchase']
    tax_case: TaxCase = 'standard'
    partner_id: ID
    issue_date: date
    due_date: date
    service_start: date | None = None
    service_end: date | None = None
    reference: Text = ''
    notes: Text = ''
    lines: Annotated[list[DocumentLineInput], Field(min_length=1,max_length=100)]


def patch_model(model):
    fields = {}
    for name, field in model.model_fields.items():
        optional = deepcopy(field)
        optional.default = None
        fields[name] = (field.annotation | None, optional)
    return create_model(model.__name__.replace('Input','Patch'),__base__=Input,**fields)


PartnerPatch = patch_model(PartnerInput)
ProductPatch = patch_model(ProductInput)
RightPatch = patch_model(RightInput)
ContractPatch = patch_model(ContractInput)
