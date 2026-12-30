CREATE TABLE IF NOT EXISTS company (
 id INTEGER PRIMARY KEY CHECK(id=1), name TEXT NOT NULL DEFAULT '', address TEXT NOT NULL DEFAULT '',
 email TEXT NOT NULL DEFAULT '', tax_id TEXT NOT NULL DEFAULT '', vat_id TEXT NOT NULL DEFAULT '',
 iban TEXT NOT NULL DEFAULT '', payment_days INTEGER NOT NULL DEFAULT 14 CHECK(payment_days BETWEEN 0 AND 365),
 invoice_note TEXT NOT NULL DEFAULT ''
);
INSERT OR IGNORE INTO company(id) VALUES (1);
CREATE TABLE IF NOT EXISTS partners (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('customer','supplier','both')),
 phone TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', address TEXT NOT NULL,
 vat_id TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS products (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('software','data','service')),
 price_cents INTEGER NOT NULL CHECK(price_cents>=0), cost_cents INTEGER NOT NULL DEFAULT 0 CHECK(cost_cents>=0),
 vat_bp INTEGER NOT NULL DEFAULT 1900 CHECK(vat_bp BETWEEN 0 AND 10000), unit TEXT NOT NULL DEFAULT 'Lizenz',
 source TEXT NOT NULL DEFAULT 'own' CHECK(source IN ('own','purchased')),
 supplier_id INTEGER REFERENCES partners(id), rights TEXT NOT NULL DEFAULT '',
 redistribution INTEGER NOT NULL DEFAULT 0, license_end TEXT, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS subscriptions (
 id INTEGER PRIMARY KEY, partner_id INTEGER NOT NULL REFERENCES partners(id),
 product_id INTEGER NOT NULL REFERENCES products(id), quantity_milli INTEGER NOT NULL CHECK(quantity_milli>0),
 price_cents INTEGER NOT NULL CHECK(price_cents>=0), interval_months INTEGER NOT NULL CHECK(interval_months IN (1,3,12)),
 start_date TEXT NOT NULL, end_date TEXT, next_date TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused','cancelled')),
 notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('quote','invoice','purchase')),
 number TEXT UNIQUE, partner_id INTEGER NOT NULL REFERENCES partners(id), issue_date TEXT NOT NULL,
 due_date TEXT NOT NULL, service_start TEXT, service_end TEXT, status TEXT NOT NULL DEFAULT 'draft',
 reference TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
 partner_snapshot TEXT, company_snapshot TEXT,
 source_quote_id INTEGER UNIQUE REFERENCES documents(id),
 subscription_id INTEGER REFERENCES subscriptions(id), period_start TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(subscription_id, period_start)
);
CREATE TABLE IF NOT EXISTS document_lines (
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 product_id INTEGER NOT NULL REFERENCES products(id), description TEXT NOT NULL,
 quantity_milli INTEGER NOT NULL CHECK(quantity_milli>0), price_cents INTEGER NOT NULL CHECK(price_cents>=0),
 vat_bp INTEGER NOT NULL CHECK(vat_bp BETWEEN 0 AND 10000)
);
CREATE TABLE IF NOT EXISTS payments (
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0), payment_date TEXT NOT NULL, reference TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS counters (
 kind TEXT NOT NULL, year TEXT NOT NULL, value INTEGER NOT NULL, PRIMARY KEY(kind,year)
);
CREATE TABLE IF NOT EXISTS audit_log (
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, event TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_partner ON documents(partner_id);
CREATE INDEX IF NOT EXISTS idx_payments_document ON payments(document_id);
CREATE TABLE IF NOT EXISTS contracts (
 id INTEGER PRIMARY KEY, direction TEXT NOT NULL CHECK(direction IN ('sale','purchase')),
 number TEXT UNIQUE, title TEXT NOT NULL, partner_id INTEGER NOT NULL REFERENCES partners(id),
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','active','paused','terminated')),
 signed_date TEXT, start_date TEXT NOT NULL, end_date TEXT,
 cancellation_date TEXT, termination_date TEXT, notice_deadline TEXT,
 notice_days INTEGER NOT NULL DEFAULT 0 CHECK(notice_days>=0), renewal_months INTEGER NOT NULL DEFAULT 0,
 interval_months INTEGER NOT NULL CHECK(interval_months IN (0,1,3,12)), next_date TEXT,
 notes TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1,
 legacy_subscription_id INTEGER UNIQUE REFERENCES subscriptions(id)
);
CREATE TABLE IF NOT EXISTS contract_lines (
 id INTEGER PRIMARY KEY, contract_id INTEGER NOT NULL REFERENCES contracts(id), position INTEGER NOT NULL,
 product_id INTEGER NOT NULL REFERENCES products(id), description TEXT NOT NULL,
 quantity_milli INTEGER NOT NULL CHECK(quantity_milli>0), price_cents INTEGER NOT NULL CHECK(price_cents>=0),
 vat_bp INTEGER NOT NULL CHECK(vat_bp BETWEEN 0 AND 10000), unit TEXT NOT NULL,
 kost1 TEXT NOT NULL DEFAULT '', kost2 TEXT NOT NULL DEFAULT '',
 UNIQUE(contract_id,position)
);
CREATE TABLE IF NOT EXISTS contract_history (
 id INTEGER PRIMARY KEY, contract_id INTEGER NOT NULL REFERENCES contracts(id), version INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, actor TEXT NOT NULL DEFAULT 'Lokaler Benutzer',
 reason TEXT NOT NULL, snapshot TEXT NOT NULL, UNIQUE(contract_id,version)
);
CREATE TABLE IF NOT EXISTS data_rights (
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
 supplier_id INTEGER REFERENCES partners(id), purchase_contract_id INTEGER REFERENCES contracts(id),
 name TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', start_date TEXT, end_date TEXT,
 redistribution INTEGER NOT NULL DEFAULT 0, scope TEXT NOT NULL DEFAULT '',
 active INTEGER NOT NULL DEFAULT 1, legacy_product_id INTEGER UNIQUE REFERENCES products(id)
);
CREATE INDEX IF NOT EXISTS idx_contract_lines_contract ON contract_lines(contract_id);
CREATE INDEX IF NOT EXISTS idx_data_rights_product ON data_rights(product_id);
CREATE TABLE IF NOT EXISTS contract_line_prices (
 id INTEGER PRIMARY KEY, line_id INTEGER NOT NULL REFERENCES contract_lines(id) ON DELETE CASCADE,
 valid_from TEXT NOT NULL, valid_to TEXT, price_cents INTEGER NOT NULL CHECK(price_cents>=0)
);
CREATE INDEX IF NOT EXISTS idx_line_prices ON contract_line_prices(line_id,valid_from);
CREATE TABLE IF NOT EXISTS contract_attachments (
 id INTEGER PRIMARY KEY, contract_id INTEGER NOT NULL REFERENCES contracts(id),
 filename TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', content BLOB NOT NULL,
 byte_size INTEGER NOT NULL, sha256 TEXT NOT NULL, uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 actor TEXT NOT NULL, contract_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS product_account_rules (
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
 chart TEXT NOT NULL CHECK(chart IN ('SKR03','SKR04')),
 direction TEXT NOT NULL CHECK(direction IN ('sale','purchase')), country_code TEXT NOT NULL DEFAULT '',
 tax_case TEXT NOT NULL, account TEXT NOT NULL, tax_code TEXT NOT NULL DEFAULT '',
 vat_bp INTEGER NOT NULL CHECK(vat_bp BETWEEN 0 AND 10000),
 UNIQUE(product_id,chart,direction,country_code,tax_case)
);
CREATE TABLE IF NOT EXISTS mcp_requests (
 request_id TEXT PRIMARY KEY, tool TEXT NOT NULL, payload_hash TEXT NOT NULL,
 response_json TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('read','write','admin')), active INTEGER NOT NULL DEFAULT 1,
 session_key TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS api_tokens (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('api','mcp')), role TEXT NOT NULL CHECK(role IN ('read','write','admin')),
 token_hash TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL, expires_at TEXT, active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_used_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_trail (
 id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 action TEXT NOT NULL, resource TEXT NOT NULL, resource_id INTEGER, parent TEXT, parent_id INTEGER,
 actor TEXT NOT NULL, user_id INTEGER, token_id INTEGER, token_name TEXT, source TEXT NOT NULL,
 request_id TEXT, ip TEXT, old_values TEXT, new_values TEXT, message TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_resource ON audit_trail(resource,resource_id);
CREATE INDEX IF NOT EXISTS idx_audit_login ON audit_trail(ip,action,created_at);
CREATE TRIGGER IF NOT EXISTS audit_trail_no_update BEFORE UPDATE ON audit_trail
BEGIN SELECT RAISE(ABORT,'Das Audit-Log ist unveränderlich.'); END;
CREATE TRIGGER IF NOT EXISTS audit_trail_no_delete BEFORE DELETE ON audit_trail
BEGIN SELECT RAISE(ABORT,'Das Audit-Log ist unveränderlich.'); END;
