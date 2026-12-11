import sqlite3, os, hashlib, hmac, secrets, datetime as dt
DB = os.environ.get("TASKPILOT_DB", os.path.join(os.path.dirname(__file__), "taskpilot.db"))
def now(): return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
def conn():
    c = sqlite3.connect(DB, isolation_level=None, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c
def hash_pw(p, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 200_000).hex()
def check_pw(p, stored):
    salt, _ = stored.split("$")
    return hmac.compare_digest(hash_pw(p, salt), stored)
SCHEMA = """
CREATE TABLE IF NOT EXISTS businesses(id INTEGER PRIMARY KEY, name TEXT NOT NULL, is_demo INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id), email TEXT UNIQUE NOT NULL, name TEXT, pw TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('owner','admin','staff')), created TEXT);
CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id), name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT, address TEXT, notes TEXT, created TEXT, UNIQUE(business_id,email));
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id), name TEXT NOT NULL, sku TEXT, description TEXT, price REAL NOT NULL CHECK(price>=0), stock INTEGER NOT NULL CHECK(stock>=0), min_stock INTEGER DEFAULT 2, UNIQUE(business_id,name));
CREATE TABLE IF NOT EXISTS inquiries(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL REFERENCES businesses(id), customer_id INTEGER, name TEXT, email TEXT, message TEXT NOT NULL, msg_hash TEXT, intent TEXT, extracted TEXT, confidence REAL, status TEXT DEFAULT 'new', mode TEXT, is_demo INTEGER DEFAULT 0, created TEXT, UNIQUE(business_id,msg_hash));
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, customer_id INTEGER, inquiry_id INTEGER, product_id INTEGER, qty INTEGER CHECK(qty>0), total REAL, due TEXT, status TEXT DEFAULT 'draft', created TEXT);
CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, inquiry_id INTEGER, kind TEXT, payload TEXT, reason TEXT, status TEXT DEFAULT 'pending', decided_by TEXT, decided_at TEXT, result TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, inquiry_id INTEGER, step TEXT, tool TEXT, detail TEXT, status TEXT, actor TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS followups(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, customer_id INTEGER, inquiry_id INTEGER, due TEXT, purpose TEXT, status TEXT DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS emails(id INTEGER PRIMARY KEY, business_id INTEGER NOT NULL, inquiry_id INTEGER, to_addr TEXT, subject TEXT, body TEXT, status TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_inq ON inquiries(business_id,status); CREATE INDEX IF NOT EXISTS ix_log ON logs(business_id,inquiry_id);
"""
def init():
    c = conn(); c.executescript(SCHEMA); c.close()
