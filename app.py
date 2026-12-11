import os, re, json, time, hashlib, secrets, sqlite3, datetime as dt
from functools import wraps
import jwt
from flask import Flask, request, jsonify, g, send_from_directory
import db, agent
from db import conn, now
SECRET = os.environ.get("JWT_SECRET") or secrets.token_hex(32)  # set JWT_SECRET to keep sessions across restarts
app = Flask(__name__, static_folder=None)
HITS = {}
PREVIEW_HITS = {}
PREVIEW_PRODUCTS = [
    {"id": 1, "name": "Chocolate Cake", "price": 24.0, "stock": 5},
    {"id": 2, "name": "Vanilla Cake", "price": 22.0, "stock": 4},
    {"id": 3, "name": "Red Velvet Cake", "price": 28.0, "stock": 0},
    {"id": 4, "name": "Brownie Box", "price": 15.0, "stock": 10},
    {"id": 5, "name": "Cupcake Box", "price": 18.0, "stock": 1},
]
def err(m, code=400): return jsonify(error=m), code
def rows(q, a=()):
    c = conn()
    try: return [dict(r) for r in c.execute(q, a)]
    finally: c.close()
def run(q, a=()):
    c = conn()
    try: cur = c.execute(q, a); return cur.lastrowid, cur.rowcount
    finally: c.close()
def auth(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            try: g.u = jwt.decode(request.headers.get("Authorization", "")[7:], SECRET, algorithms=["HS256"])
            except Exception: return err("Unauthorized", 401)
            if roles and g.u["role"] not in roles: return err("Forbidden for your role", 403)
            return f(*a, **k)
        return w
    return deco
def token(u): return jwt.encode({"uid": u["id"], "biz": u["business_id"], "role": u["role"], "name": u["name"], "exp": int(time.time()) + 8*3600}, SECRET, algorithm="HS256")
EM = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
@app.errorhandler(Exception)
def boom(e):
    code = getattr(e, "code", 500)
    return err("Request failed" if code == 500 else str(getattr(e, "description", "Error")), code if isinstance(code, int) else 500)
@app.post("/api/auth/register")
def register():
    d = request.get_json(silent=True) or {}
    email = (d.get("email") or "").strip().lower()
    if not EM.match(email) or len(d.get("password") or "") < 8 or not d.get("business") or not d.get("name"): return err("Business, name, valid email and a password of 8+ characters are required")
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone(): c.execute("ROLLBACK"); return err("Email already registered", 409)
        b = c.execute("INSERT INTO businesses(name,created) VALUES(?,?)", (d["business"], now())).lastrowid
        c.execute("INSERT INTO users(business_id,email,name,pw,role,created) VALUES(?,?,?,?,'owner',?)", (b, email, d["name"], db.hash_pw(d["password"]), now())); c.execute("COMMIT")
    finally: c.close()
    return jsonify(ok=True), 201
@app.post("/api/auth/login")
def login():
    d = request.get_json(silent=True) or {}
    r = rows("SELECT * FROM users WHERE email=?", ((d.get("email") or "").strip().lower(),))
    if not r or not db.check_pw(d.get("password") or "", r[0]["pw"]): return err("Invalid email or password", 401)
    return jsonify(token=token(r[0]), role=r[0]["role"], name=r[0]["name"])
@app.post("/api/users")
@auth("owner")
def add_user():
    d = request.get_json(silent=True) or {}
    if d.get("role") not in ("admin", "staff") or not EM.match(d.get("email") or "") or len(d.get("password") or "") < 8: return err("role (admin|staff), valid email, password 8+ required")
    try: run("INSERT INTO users(business_id,email,name,pw,role,created) VALUES(?,?,?,?,?,?)", (g.u["biz"], d["email"].lower(), d.get("name", ""), db.hash_pw(d["password"]), d["role"], now()))
    except sqlite3.IntegrityError: return err("Email already registered", 409)
    return jsonify(ok=True), 201
def submit(biz, name, email, msg, demo=0):
    msg = (msg or "").strip(); email = (email or "").strip().lower() or None
    if not msg or len(msg) > 4000: return err("Message is required (max 4000 characters)")
    if email and not EM.match(email): return err("Email address is not valid")
    h = hashlib.sha256((str(email) + msg.lower()).encode()).hexdigest()
    ex = rows("SELECT id FROM inquiries WHERE business_id=? AND msg_hash=?", (biz, h))
    if ex: return jsonify(id=ex[0]["id"], duplicate=True), 200
    i, _ = run("INSERT INTO inquiries(business_id,name,email,message,msg_hash,is_demo,created) VALUES(?,?,?,?,?,?,?)", (biz, name, email, msg, h, demo, now()))
    return jsonify(id=i, status=agent.process(i, biz)), 201
@app.post("/api/public/inquiry/<int:biz>")
def public_inquiry(biz):
    ip = request.remote_addr; t = time.time(); HITS[ip] = [x for x in HITS.get(ip, []) if t - x < 60]
    if len(HITS[ip]) >= 5: return err("Too many requests. Try again in a minute.", 429)
    HITS[ip].append(t)
    if not rows("SELECT 1 FROM businesses WHERE id=?", (biz,)): return err("Unknown business", 404)
    d = request.get_json(silent=True) or {}
    r = submit(biz, d.get("name"), d.get("email"), d.get("message"))
    return (jsonify(received=True), 201) if r[1] < 300 else r
@app.post("/api/public/preview")
def public_preview():
    ip = request.remote_addr; t = time.time(); PREVIEW_HITS[ip] = [x for x in PREVIEW_HITS.get(ip, []) if t - x < 60]
    if len(PREVIEW_HITS[ip]) >= 20: return err("Too many preview requests. Try again in a minute.", 429)
    PREVIEW_HITS[ip].append(t)
    d = request.get_json(silent=True) or {}
    msg = (d.get("message") or "").strip()
    if not msg or len(msg) > 4000: return err("Message is required (max 4000 characters)")
    intent, extracted, confidence = agent.understand(msg, PREVIEW_PRODUCTS)
    return jsonify(intent=intent, extracted=extracted, confidence=confidence, mode="DEMO MODE (deterministic rules, no LLM)", catalog=PREVIEW_PRODUCTS)
@app.post("/api/inquiries")
@auth()
def new_inquiry():
    d = request.get_json(silent=True) or {}
    return submit(g.u["biz"], d.get("name"), d.get("email"), d.get("message"))
@app.get("/api/inquiries")
@auth()
def inquiries(): return jsonify(rows("SELECT id,name,email,intent,confidence,status,mode,is_demo,created,substr(message,1,90) AS preview FROM inquiries WHERE business_id=? ORDER BY id DESC", (g.u["biz"],)))
@app.get("/api/inquiries/<int:i>")
@auth()
def inquiry(i):
    r = rows("SELECT * FROM inquiries WHERE id=? AND business_id=?", (i, g.u["biz"]))
    if not r: return err("Not found", 404)
    r = r[0]; r["extracted"] = json.loads(r["extracted"] or "{}")
    ap = rows("SELECT * FROM approvals WHERE inquiry_id=? ORDER BY id", (i,))
    for a in ap: a["payload"] = json.loads(a["payload"])
    return jsonify(inquiry=r, logs=rows("SELECT * FROM logs WHERE inquiry_id=? AND business_id=? ORDER BY id", (i, g.u["biz"])), approvals=ap)
@app.post("/api/inquiries/<int:i>/retry")
@auth("owner", "admin")
def retry(i):
    r = rows("SELECT status FROM inquiries WHERE id=? AND business_id=?", (i, g.u["biz"]))
    if not r: return err("Not found", 404)
    if r[0]["status"] not in ("failed", "new"): return err("Only failed or new inquiries can be retried", 409)
    return jsonify(status=agent.process(i, g.u["biz"]))
TABLES = {"customers": ["name", "email", "phone", "address", "notes"], "products": ["name", "sku", "description", "price", "stock", "min_stock"]}
def clean(t, d):
    d = {k: d[k] for k in TABLES[t] if k in d}
    if t == "customers":
        if "email" in d: d["email"] = str(d["email"]).strip().lower()
        if d.get("email") is not None and not EM.match(d["email"]): raise ValueError("Valid email required")
        if "name" in d and not str(d["name"]).strip(): raise ValueError("Name required")
    else:
        for k, ty in (("price", float), ("stock", int), ("min_stock", int)):
            if k in d:
                try: d[k] = ty(d[k])
                except (TypeError, ValueError): raise ValueError(f"{k} must be a number")
                if d[k] < 0: raise ValueError(f"{k} cannot be negative")
    return d
for _t in TABLES:
    def mk(t):
        @app.get(f"/api/{t}", endpoint=f"l_{t}")
        @auth()
        def lst(): return jsonify(rows(f"SELECT * FROM {t} WHERE business_id=? ORDER BY id DESC", (g.u["biz"],)))
        @app.post(f"/api/{t}", endpoint=f"c_{t}")
        @auth("owner", "admin")
        def create():
            try:
                d = clean(t, request.get_json(silent=True) or {})
                need = ["name", "email"] if t == "customers" else ["name", "price", "stock"]
                if any(k not in d for k in need): return err("Required: " + ", ".join(need))
                d["business_id"] = g.u["biz"]
                i, _ = run(f"INSERT INTO {t}({','.join(d)}) VALUES({','.join('?'*len(d))})", list(d.values()))
                return jsonify(id=i), 201
            except ValueError as e: return err(str(e))
            except sqlite3.IntegrityError: return err("Duplicate record (email or product name already exists)", 409)
        @app.put(f"/api/{t}/<int:i>", endpoint=f"u_{t}")
        @auth("owner", "admin")
        def update(i):
            try:
                d = clean(t, request.get_json(silent=True) or {})
                if not d: return err("Nothing to update")
                _, n = run(f"UPDATE {t} SET {','.join(k+'=?' for k in d)} WHERE id=? AND business_id=?", list(d.values()) + [i, g.u["biz"]])
                return jsonify(ok=True) if n else err("Not found", 404)
            except ValueError as e: return err(str(e))
            except sqlite3.IntegrityError: return err("Duplicate record", 409)
        @app.delete(f"/api/{t}/<int:i>", endpoint=f"d_{t}")
        @auth("owner", "admin")
        def delete(i):
            try: _, n = run(f"DELETE FROM {t} WHERE id=? AND business_id=?", (i, g.u["biz"]))
            except sqlite3.IntegrityError: return err("Cannot delete: record is used by other data", 409)
            return jsonify(ok=True) if n else err("Not found", 404)
    mk(_t)
@app.get("/api/customers/<int:i>/history")
@auth()
def cust_hist(i): return jsonify(inquiries=rows("SELECT id,status,intent,created FROM inquiries WHERE customer_id=? AND business_id=?", (i, g.u["biz"])), orders=rows("SELECT * FROM orders WHERE customer_id=? AND business_id=?", (i, g.u["biz"])))
@app.get("/api/orders")
@auth()
def orders(): return jsonify(rows("SELECT o.*,c.name AS customer,p.name AS product FROM orders o LEFT JOIN customers c ON c.id=o.customer_id LEFT JOIN products p ON p.id=o.product_id WHERE o.business_id=? ORDER BY o.id DESC", (g.u["biz"],)))
@app.post("/api/orders/<int:i>/cancel")
@auth("owner", "admin")
def cancel(i):
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE"); o = c.execute("SELECT * FROM orders WHERE id=? AND business_id=?", (i, g.u["biz"])).fetchone()
        if not o: c.execute("ROLLBACK"); return err("Not found", 404)
        if o["status"] in ("cancelled", "completed"): c.execute("ROLLBACK"); return err("Order is already " + o["status"], 409)
        if o["status"] in ("confirmed", "processing"): c.execute("UPDATE products SET stock=stock+? WHERE id=?", (o["qty"], o["product_id"]))
        c.execute("UPDATE orders SET status='cancelled' WHERE id=?", (i,)); agent.log(c, g.u["biz"], o["inquiry_id"], "ORDER", "update_order_status", f"order #{i} cancelled; stock restored if confirmed", "ok", g.u["name"]); c.execute("COMMIT")
    finally: c.close()
    return jsonify(ok=True)
@app.post("/api/orders/<int:i>/status")
@auth("owner", "admin", "staff")
def ostatus(i):
    s = (request.get_json(silent=True) or {}).get("status")
    cur = rows("SELECT status FROM orders WHERE id=? AND business_id=?", (i, g.u["biz"]))
    if not cur: return err("Not found", 404)
    if (cur[0]["status"], s) not in (("confirmed", "processing"), ("processing", "completed"), ("confirmed", "completed")): return err("Invalid status transition", 409)
    run("UPDATE orders SET status=? WHERE id=?", (s, i)); return jsonify(ok=True)
@app.get("/api/approvals")
@auth()
def approvals():
    a = rows("SELECT a.*,i.name AS customer,i.email FROM approvals a JOIN inquiries i ON i.id=a.inquiry_id WHERE a.business_id=? ORDER BY (a.status='pending') DESC,a.id DESC", (g.u["biz"],))
    for x in a: x["payload"] = json.loads(x["payload"])
    return jsonify(a)
@app.post("/api/approvals/<int:i>/<act>")
@auth("owner", "admin")
def decide(i, act):
    if act not in ("approve", "reject"): return err("Unknown action", 404)
    code, r = agent.decide(g.u["biz"], i, g.u["name"], act == "approve")
    return (jsonify(r), code) if isinstance(r, dict) else err(r, code)
@app.get("/api/logs")
@auth()
def logs():
    q, a = "SELECT * FROM logs WHERE business_id=?", [g.u["biz"]]
    for k in ("status", "tool"):
        if request.args.get(k): q += f" AND {k}=?"; a.append(request.args[k])
    if request.args.get("from"): q += " AND created>=?"; a.append(request.args["from"])
    return jsonify(rows(q + " ORDER BY id DESC LIMIT 300", a))
@app.get("/api/followups")
@auth()
def followups():
    today = dt.date.today().isoformat()
    return jsonify(rows("SELECT f.*,c.name AS customer,CASE WHEN f.status='pending' AND f.due<? THEN 'overdue' ELSE f.status END AS display_status FROM followups f LEFT JOIN customers c ON c.id=f.customer_id WHERE f.business_id=? ORDER BY f.due", (today, g.u["biz"])))
@app.post("/api/followups/<int:i>/complete")
@auth()
def fu_done(i):
    _, n = run("UPDATE followups SET status='completed' WHERE id=? AND business_id=?", (i, g.u["biz"])); return jsonify(ok=True) if n else err("Not found", 404)
@app.get("/api/emails")
@auth()
def emails(): return jsonify(rows("SELECT * FROM emails WHERE business_id=? ORDER BY id DESC", (g.u["biz"],)))
@app.get("/api/settings")
@auth()
def settings():
    b = rows("SELECT id,name FROM businesses WHERE id=?", (g.u["biz"],))[0]
    return jsonify(business=b, smtp_configured=agent.smtp_configured(), ai_mode=agent.MODE, llm_configured=False, public_form_url=f"/app?inquire={b['id']}")
@app.get("/api/dashboard")
@auth()
def dashboard():
    b = g.u["biz"]; one = lambda q: rows(q, (b,))[0]["n"]
    s = {r["status"]: r["n"] for r in rows("SELECT status,COUNT(*) n FROM inquiries WHERE business_id=? GROUP BY status", (b,))}
    return jsonify(customers=one("SELECT COUNT(*) n FROM customers WHERE business_id=?"), inquiries=sum(s.values()), by_status=s,
        pending_approvals=one("SELECT COUNT(*) n FROM approvals WHERE business_id=? AND status='pending'"), orders=one("SELECT COUNT(*) n FROM orders WHERE business_id=?"),
        completed=s.get("completed", 0), failed=s.get("failed", 0), minutes_saved_estimate=s.get("completed", 0) * 8,
        low_stock=rows("SELECT name,stock,min_stock FROM products WHERE business_id=? AND stock<=min_stock", (b,)), recent=rows("SELECT * FROM logs WHERE business_id=? ORDER BY id DESC LIMIT 8", (b,)))
FE = os.path.join(os.path.dirname(__file__), "..", "frontend")
DIST = os.path.join(FE, "dist")
@app.get("/")
def home():
    if os.path.isfile(os.path.join(DIST, "index.html")): return send_from_directory(DIST, "index.html")
    return send_from_directory(FE, "home.html")
@app.get("/app")
@app.get("/app/<path:subpath>")
def index(subpath=None):
    if os.path.isfile(os.path.join(DIST, "index.html")): return send_from_directory(DIST, "index.html")
    return send_from_directory(FE, "index.html")
@app.get("/assets/<path:filename>")
def dist_assets(filename): return send_from_directory(os.path.join(DIST, "assets"), filename)
@app.get("/<path:filename>")
def spa_fallback(filename):
    if filename.startswith("api/"): return err("Not found", 404)
    fp = os.path.join(DIST, filename)
    if os.path.isfile(fp): return send_from_directory(DIST, filename)
    if os.path.isfile(os.path.join(DIST, "index.html")): return send_from_directory(DIST, "index.html")
    return err("Not found", 404)
@app.after_request
def hdr(r): r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:"; return r
if __name__ == "__main__":
    db.init(); app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8000)))
