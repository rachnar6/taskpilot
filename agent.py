"""Agent pipeline: RECEIVE > UNDERSTAND > VALIDATE > PLAN > REQUEST APPROVAL > EXECUTE > VERIFY > LOG.
DEMO MODE ONLY: understanding is deterministic rules, NOT an LLM. Tools are a fixed allow-list; customer text
is data and can never add tools, skip approval or change permissions."""
import re, json, os, smtplib, datetime as dt
from email.message import EmailMessage
from db import conn, now
MODE = "DEMO MODE (deterministic rules, no LLM inference)"
NUM = {"a":1,"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10}
DAYS = "monday tuesday wednesday thursday friday saturday sunday tomorrow today".split()
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
TOOLS = {"search_customer","create_customer","update_customer","search_product","check_inventory","create_order",
         "update_order_status","send_customer_email","schedule_followup","create_activity_log"}
def redact(s): return EMAIL.sub(lambda m: m.group()[0] + "***@" + m.group().split("@")[1], s or "")
def log(c, biz, inq, step, tool, detail, status="ok", actor="agent"):
    assert tool is None or tool in TOOLS
    c.execute("INSERT INTO logs(business_id,inquiry_id,step,tool,detail,status,actor,created) VALUES(?,?,?,?,?,?,?,?)",
              (biz, inq, step, tool, redact(detail)[:500], status, actor, now()))
def understand(text, products):
    t = text.lower(); out = {}
    intent = ("complaint" if re.search(r"complain|refund|terrible|disappoint|stale|not happy|unhappy|wrong order|arrived late", t) else
              "order" if re.search(r"\border\b|\bbuy\b|\bwant\b|i'?d like", t) else
              "product_inquiry" if re.search(r"price|cost|do you|available|gluten|vegan|how much|menu", t) else "general")
    m = EMAIL.search(text); out["email"] = m.group().lower() if m else None
    m = re.search(r"(?:my name is|i am|i'm|this is)\s+([A-Z][a-z]+(?: [A-Z][a-z]+)?)", text); out["name"] = m.group(1) if m else None
    m = re.search(r"\+?\d[\d -]{8,13}\d", text); out["phone"] = m.group().strip() if m else None
    out["product_id"] = out["product"] = out["quantity"] = None
    for p in products:
        pat = re.escape(p["name"].lower()) + r"(?:e?s)?\b"
        if re.search(pat, t):
            out["product_id"], out["product"] = p["id"], p["name"]
            q = re.search(r"\b(\d+|" + "|".join(NUM) + r")\s+(?:\w+\s+)?" + pat, t)
            if q: out["quantity"] = int(q.group(1)) if q.group(1).isdigit() else NUM[q.group(1)]
            break
    d = re.search(r"\b(" + "|".join(DAYS) + r"|\d{4}-\d{2}-\d{2})\b", t); out["date"] = d.group(1) if d else None
    out["delivery"] = bool(re.search(r"deliver", t))
    need = ["email", "product", "quantity", "date"] if intent == "order" else ["email"]
    return intent, out, round(sum(bool(out[k]) for k in need) / len(need), 2)
def tpl(name, body): return f"Hello {name or 'there'},\n\n{body}\n\nWarm regards,\nSweet Crumbs Bakery"
def propose(c, biz, inq, kind, payload, reason):
    c.execute("INSERT INTO approvals(business_id,inquiry_id,kind,payload,reason,created) VALUES(?,?,?,?,?,?)",
              (biz, inq, kind, json.dumps(payload), reason, now()))
def process(inq_id, biz):
    c = conn()
    try:
        row = c.execute("SELECT * FROM inquiries WHERE id=? AND business_id=?", (inq_id, biz)).fetchone()
        if not row: return None
        if c.execute("SELECT 1 FROM approvals WHERE inquiry_id=?", (inq_id,)).fetchone(): return "already_processed"
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE inquiries SET status='processing',mode=? WHERE id=?", (MODE, inq_id))
        log(c, biz, inq_id, "RECEIVE", None, "Inquiry received (untrusted text)")
        prods = c.execute("SELECT * FROM products WHERE business_id=?", (biz,)).fetchall()
        intent, ex, conf = understand(row["message"], prods)
        ex["email"] = ex["email"] or row["email"]; ex["name"] = ex["name"] or row["name"]
        log(c, biz, inq_id, "UNDERSTAND", None, f"intent={intent} confidence={conf} mode=DEMO")
        status, cust = "pending_approval", None
        if ex["email"]:
            cust = c.execute("SELECT * FROM customers WHERE business_id=? AND email=?", (biz, ex["email"])).fetchone()
            log(c, biz, inq_id, "PLAN", "search_customer", "found" if cust else "not found")
            if not cust and ex["name"]:
                cur = c.execute("INSERT INTO customers(business_id,name,email,phone,created) VALUES(?,?,?,?,?)", (biz, ex["name"], ex["email"], ex["phone"], now()))
                cust = c.execute("SELECT * FROM customers WHERE id=?", (cur.lastrowid,)).fetchone()
                log(c, biz, inq_id, "EXECUTE", "create_customer", f"customer #{cust['id']} created")
        name = (cust["name"] if cust else ex["name"])
        c.execute("UPDATE inquiries SET intent=?,extracted=?,confidence=?,customer_id=? WHERE id=?", (intent, json.dumps(ex), conf, cust["id"] if cust else None, inq_id))
        def mail(subject, body, why): propose(c, biz, inq_id, "send_email", {"to": ex["email"], "subject": subject, "body": tpl(name, body)}, why)
        if not ex["email"] or (intent == "order" and not (ex["product_id"] and ex["quantity"])) or (not cust):
            missing = [k for k in (["email"] if not ex["email"] else []) + ([] if cust or not ex["email"] else ["name"]) +
                       (["product","quantity"] if intent == "order" and not (ex["product_id"] and ex["quantity"]) else [])]
            status = "awaiting_information"
            log(c, biz, inq_id, "VALIDATE", None, "Missing: " + ", ".join(missing) + ". Nothing invented.", "needs_info")
            if ex["email"]: mail("We need a few more details", "Thanks for contacting us. To continue we still need: " + ", ".join(missing) + ".", "Ask customer for missing information")
        elif intent == "order":
            p = next(x for x in prods if x["id"] == ex["product_id"]); q = ex["quantity"]
            log(c, biz, inq_id, "VALIDATE", "check_inventory", f"{p['name']}: stock {p['stock']}, requested {q}")
            if p["stock"] < q:
                log(c, biz, inq_id, "PLAN", None, "Insufficient stock; no order created", "blocked")
                mail("About your order", f"Sorry, we only have {p['stock']} x {p['name']} available right now (you asked for {q}). We can offer a smaller quantity or another date.", "Product unavailable: propose next step")
            else:
                cur = c.execute("INSERT INTO orders(business_id,customer_id,inquiry_id,product_id,qty,total,due,status,created) VALUES(?,?,?,?,?,?,?,'pending_approval',?)", (biz, cust["id"], inq_id, p["id"], q, p["price"]*q, ex["date"], now()))
                log(c, biz, inq_id, "PLAN", "create_order", f"pending order #{cur.lastrowid} total {p['price']*q:.2f}")
                propose(c, biz, inq_id, "confirm_order", {"order_id": cur.lastrowid, "product": p["name"], "qty": q, "total": p["price"]*q, "due": ex["date"], "delivery_requested": ex["delivery"]}, "Confirming reserves stock and commits the business")
        else:
            body = {"complaint": "We are sorry about your experience. We have logged your complaint and will follow up personally.",
                    "product_inquiry": "Thanks for asking! " + ("; ".join(f"{x['name']} {x['price']:.2f} ({'in stock' if x['stock'] else 'out of stock'})" for x in prods) + "."),
                    "general": "Thanks for getting in touch. We will reply shortly."}[intent]
            mail("Re: your message", body, f"Reply to {intent}")
        log(c, biz, inq_id, "REQUEST APPROVAL", None, "Sensitive actions queued for a human", "pending" if status == "pending_approval" else "ok")
        c.execute("UPDATE inquiries SET status=? WHERE id=?", (status, inq_id))
        c.execute("COMMIT")
        return status
    except Exception as e:
        c.execute("ROLLBACK") if c.in_transaction else None
        c.execute("UPDATE inquiries SET status='failed' WHERE id=?", (inq_id,)); log(c, biz, inq_id, "ERROR", None, type(e).__name__, "failed")
        return "failed"
    finally: c.close()
def smtp_configured(): return bool(os.environ.get("SMTP_HOST") and os.environ.get("SMTP_FROM"))
def deliver(c, biz, inq, to, subject, body):
    st = "not_configured"
    if smtp_configured():
        try:
            m = EmailMessage(); m["From"], m["To"], m["Subject"] = os.environ["SMTP_FROM"], to, subject; m.set_content(body)
            with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 587)), timeout=10) as s:
                s.starttls()
                if os.environ.get("SMTP_USER"): s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
                s.send_message(m)
            st = "sent"
        except Exception: st = "failed"
    c.execute("INSERT INTO emails(business_id,inquiry_id,to_addr,subject,body,status,created) VALUES(?,?,?,?,?,?,?)", (biz, inq, to, subject, body, st, now()))
    return st
def refresh(c, inq):
    s = [r[0] for r in c.execute("SELECT status FROM approvals WHERE inquiry_id=?", (inq,))]
    if s and "pending" not in s:
        c.execute("UPDATE inquiries SET status=? WHERE id=? AND status='pending_approval'", ("failed" if "failed" in s else "rejected" if set(s) == {"rejected"} else "completed", inq))
def decide(biz, aid, who, approve):
    c = conn()
    try:
        c.execute("BEGIN IMMEDIATE")
        a = c.execute("SELECT * FROM approvals WHERE id=? AND business_id=?", (aid, biz)).fetchone()
        if not a: c.execute("ROLLBACK"); return 404, "Not found"
        if a["status"] != "pending": c.execute("ROLLBACK"); return 409, f"Already {a['status']}"
        P = json.loads(a["payload"]); inq = a["inquiry_id"]; res = ""
        if not approve:
            c.execute("UPDATE approvals SET status='rejected',decided_by=?,decided_at=?,result='Not executed' WHERE id=?", (who, now(), aid))
            if a["kind"] == "confirm_order": c.execute("UPDATE orders SET status='cancelled' WHERE id=?", (P["order_id"],))
            log(c, biz, inq, "APPROVAL", None, f"#{aid} {a['kind']} rejected", "rejected", who)
        elif a["kind"] == "confirm_order":
            o = c.execute("SELECT * FROM orders WHERE id=? AND business_id=?", (P["order_id"], biz)).fetchone()
            ok = o and o["status"] == "pending_approval" and c.execute("UPDATE products SET stock=stock-? WHERE id=? AND stock>=?", (o["qty"], o["product_id"], o["qty"])).rowcount == 1
            if not ok:
                c.execute("UPDATE approvals SET status='failed',decided_by=?,decided_at=?,result='Insufficient stock or order changed; nothing executed' WHERE id=?", (who, now(), aid))
                log(c, biz, inq, "EXECUTE", "update_order_status", f"#{aid} failed: insufficient stock", "failed", who)
            else:
                c.execute("UPDATE orders SET status='confirmed' WHERE id=?", (o["id"],))
                c.execute("UPDATE approvals SET status='approved',decided_by=?,decided_at=?,result=? WHERE id=?", (who, now(), f"Order #{o['id']} confirmed, stock reduced by {o['qty']}", aid))
                cu = c.execute("SELECT * FROM customers WHERE id=?", (o["customer_id"],)).fetchone()
                log(c, biz, inq, "EXECUTE", "update_order_status", f"order #{o['id']} confirmed; stock -{o['qty']}", "ok", who)
                propose(c, biz, inq, "send_email", {"to": cu["email"], "subject": f"Order #{o['id']} confirmed", "body": tpl(cu["name"], f"Your order of {o['qty']} x {P['product']} (total {o['total']:.2f}) for {o['due'] or 'the requested date'} is confirmed.")}, "Customer commitment: confirmation email needs approval")
                c.execute("INSERT INTO followups(business_id,customer_id,inquiry_id,due,purpose) VALUES(?,?,?,?,?)", (biz, cu["id"], inq, (dt.date.today()+dt.timedelta(days=2)).isoformat(), f"Check order #{o['id']} went well"))
                log(c, biz, inq, "EXECUTE", "schedule_followup", "follow-up in 2 days", "ok", who)
        else:  # send_email
            st = deliver(c, biz, inq, P["to"], P["subject"], P["body"])
            fin = "failed" if st == "failed" else "approved"
            c.execute("UPDATE approvals SET status=?,decided_by=?,decided_at=?,result=? WHERE id=?", (fin, who, now(), f"Email status: {st}" + (" (SMTP not configured; saved, NOT delivered)" if st == "not_configured" else ""), aid))
            log(c, biz, inq, "EXECUTE", "send_customer_email", f"to {P['to']} status={st}", "ok" if st == "sent" else st, who)
            if P["subject"].startswith("Re: your message") or P["subject"].startswith("About"):
                c.execute("INSERT INTO followups(business_id,customer_id,inquiry_id,due,purpose) SELECT ?,customer_id,id,?,? FROM inquiries WHERE id=? AND customer_id IS NOT NULL", (biz, (dt.date.today()+dt.timedelta(days=3)).isoformat(), "Check customer got what they needed", inq))
        refresh(c, inq); c.execute("COMMIT")
        r = c.execute("SELECT status,result FROM approvals WHERE id=?", (aid,)).fetchone()
        return 200, dict(r)
    except Exception:
        if c.in_transaction: c.execute("ROLLBACK")
        return 500, "Internal error; nothing was changed"
    finally: c.close()
