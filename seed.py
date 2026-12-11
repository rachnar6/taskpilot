"""Idempotent SYNTHETIC demo data. Demo owner password comes from DEMO_PASSWORD (default below, demo only)."""
import os, db, agent
from db import conn, now
PW = os.environ.get("DEMO_PASSWORD", "DemoOwner#2026"); EMAIL = "owner@sweetcrumbs.demo"
INQ = [("Priya Nair", "priya.demo@example.com", "Hi, I'm Priya Nair. I want to order 3 chocolate cakes for Saturday. Please let me know whether delivery is available. My email is priya.demo@example.com."),
       ("", "", "Hello, I would like to order some brownies for the weekend."),
       ("Arjun Das", "arjun.demo@example.com", "This is Arjun Das, I want 2 red velvet cakes for tomorrow. arjun.demo@example.com"),
       ("Meena K", "meena.demo@example.com", "I'm Meena K. My cupcakes arrived late and stale. I am not happy and want a refund."),
       ("Ravi S", "ravi.demo@example.com", "I'm Ravi S. Do you have vegan options and what is the price of a vanilla cake?")]
def seed():
    db.init(); c = conn()
    if c.execute("SELECT 1 FROM users WHERE email=?", (EMAIL,)).fetchone(): c.close(); return "already seeded"
    b = c.execute("INSERT INTO businesses(name,is_demo,created) VALUES('Sweet Crumbs Bakery (SYNTHETIC DEMO)',1,?)", (now(),)).lastrowid
    c.execute("INSERT INTO users(business_id,email,name,pw,role,created) VALUES(?,?,?,?,'owner',?)", (b, EMAIL, "Demo Owner", db.hash_pw(PW), now()))
    for n, sku, pr, st in [("Chocolate Cake", "CC-1", 24, 5), ("Vanilla Cake", "VC-1", 22, 4), ("Red Velvet Cake", "RV-1", 28, 0), ("Brownie Box", "BB-1", 15, 10), ("Cupcake Box", "CB-1", 18, 1)]:
        c.execute("INSERT INTO products(business_id,name,sku,price,stock,min_stock,description) VALUES(?,?,?,?,?,?,'Synthetic demo product')", (b, n, sku, pr, st, 2))
    c.execute("INSERT INTO customers(business_id,name,email,phone,notes,created) VALUES(?,?,?,?,?,?)", (b, "Meena K", "meena.demo@example.com", None, "Synthetic demo customer", now()))
    ids = []
    for n, e, m in INQ:
        ids.append(c.execute("INSERT INTO inquiries(business_id,name,email,message,msg_hash,is_demo,created) VALUES(?,?,?,?,?,1,?)", (b, n or None, e or None, m, f"seed{len(ids)}", now())).lastrowid)
    c.close()
    for i in ids: agent.process(i, b)
    return f"seeded business id {b}"
if __name__ == "__main__": print(seed())
