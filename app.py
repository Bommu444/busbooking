import os, sqlite3, secrets, smtplib
from datetime import datetime, date, timedelta, timezone
from email.message import EmailMessage
from flask import Flask, g, request, session, redirect, abort, flash, render_template
from werkzeug.security import generate_password_hash as hpw, check_password_hash

DATA = os.getenv("DATA_DIR","data"); os.makedirs(DATA, exist_ok=True)
app = Flask(__name__); app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
IST = timezone(timedelta(hours=5, minutes=30))
TYPES = ["AC Seater","Non-AC Seater","AC Sleeper","Non-AC Sleeper"]
PAYS = ["UPI","Credit/Debit card","Net banking","Wallet"]

def now(): return datetime.now(IST).replace(tzinfo=None)
def db():
    if "db" not in g:
        g.db = sqlite3.connect(os.path.join(DATA,"bus.db"), timeout=10); g.db.row_factory = sqlite3.Row
    return g.db
def q(s,*a): return db().execute(s,a).fetchall()
def one(s,*a): return db().execute(s,a).fetchone()
def run(s,*a):
    c = db().execute(s,a); db().commit(); return c.lastrowid
@app.teardown_appcontext
def close(_):
    if "db" in g: g.db.close()

with app.app_context():
    db().executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name,email UNIQUE,pw,role,phone,business,gst,address,hours INT DEFAULT 24,early INT DEFAULT 10,late INT DEFAULT 50);
    CREATE TABLE IF NOT EXISTS routes(id INTEGER PRIMARY KEY,op,src,dst,stops,start,dep,arr,duration,fare REAL,bustype,freq,active DEFAULT 1);
    CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY,uid,rid,day,pnr,status,amount REAL,refund REAL DEFAULT 0,expires,method,email,phone);
    CREATE TABLE IF NOT EXISTS seats(id INTEGER PRIMARY KEY,bid,rid,day,seat INT,pname,age INT,gender,active DEFAULT 1);
    CREATE UNIQUE INDEX IF NOT EXISTS one_seat ON seats(rid,day,seat) WHERE active=1;
    """)

def me(): return one("SELECT * FROM users WHERE id=?", session.get("uid"))
def need(role=None):
    u = me()
    if not u: abort(redirect("/login"))
    if role and u["role"] != role: abort(403)
    return u
def csrf():
    session.setdefault("csrf", secrets.token_hex(16)); return session["csrf"]
def expire():
    for b in q("SELECT id FROM bookings WHERE status='Held' AND expires<?", now().isoformat()):
        run("UPDATE seats SET active=0 WHERE bid=?", b["id"]); run("UPDATE bookings SET status='Expired' WHERE id=?", b["id"])
@app.before_request
def guard():
    if request.method == "POST" and not secrets.compare_digest(request.form.get("csrf",""), session.get("csrf") or "-"): abort(400)
    expire()
@app.context_processor
def ctx(): return dict(me=me(), csrf=csrf, TYPES=TYPES, PAYS=PAYS, today=now().date().isoformat())

def runs(r, day):
    try: d, s = date.fromisoformat(day), date.fromisoformat(r["start"])
    except ValueError: return False
    return d >= s and (r["freq"]=="Daily" or d.weekday()==s.weekday()) and datetime.fromisoformat(f"{day}T{r['dep']}") > now()
def trip(rid, day):
    r = one("SELECT routes.*,business FROM routes JOIN users ON users.id=op WHERE routes.id=? AND active=1", rid)
    if not r or not runs(r, day): abort(404)
    return r

@app.route("/register", methods=["GET","POST"])
def register():
    f = request.form
    if request.method == "POST":
        role = "operator" if f.get("role")=="operator" else "customer"
        need_ok = len(f["password"])>=8 and f["name"].strip() and (role=="customer" or (f["business"].strip() and f["phone"].strip()))
        if not need_ok: flash("Fill all required details; password needs 8+ characters")
        else:
            try:
                uid = run("INSERT INTO users(name,email,pw,role,phone,business,gst,address) VALUES(?,?,?,?,?,?,?,?)", f["name"],f["email"].lower().strip(),hpw(f["password"]),role,f["phone"],f["business"],f["gst"],f["address"])
                session.clear(); session["uid"]=uid; return redirect("/operator" if role=="operator" else "/")
            except sqlite3.IntegrityError: flash("That email is already registered")
    return render_template("register.html")
@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        u = one("SELECT * FROM users WHERE email=?", request.form["email"].lower().strip())
        if u and check_password_hash(u["pw"], request.form["password"]):
            session.clear(); session["uid"]=u["id"]; return redirect("/")
        flash("Wrong email or password")
    return render_template("login.html")
@app.post("/logout")
def logout(): session.clear(); return redirect("/")

@app.get("/")
def home():
    a = request.args; found = []; day = a.get("day","")
    if day:
        for r in q("SELECT routes.*,business FROM routes JOIN users ON users.id=op WHERE active=1"):
            path = [x.strip().lower() for x in [r["src"],*r["stops"].split(","),r["dst"]] if x.strip()]
            s, d = a.get("src","").strip().lower(), a.get("dst","").strip().lower()
            if (s in path and d in path and path.index(s)<path.index(d) and runs(r,day) and r["dep"]>=a.get("after","")
                and a.get("type","") in ("",r["bustype"]) and a.get("operator","").lower() in r["business"].lower()): found.append(r)
    return render_template("home.html", found=found, day=day, a=a)

@app.route("/trip/<int:rid>/<day>", methods=["GET","POST"])
def seatmap(rid, day):
    r = trip(rid, day); total = 30 if "Sleeper" in r["bustype"] else 40
    if request.method == "POST":
        u = need(); f = request.form
        picked = sorted(set(f.getlist("seat", type=int)))
        if not picked or len(picked)>6 or any(not 1<=s<=total for s in picked): flash("Choose 1 to 6 seats"); return redirect(request.path)
        if u["role"]=="operator":
            if u["id"] != r["op"]: abort(403)
            for s in picked: run("INSERT OR IGNORE INTO seats(rid,day,seat) VALUES(?,?,?)", rid, day, s)
            return redirect(request.path)
        people = [(s,f.get(f"name{s}","").strip(),f.get(f"age{s}",0,type=int),f.get(f"gender{s}","")) for s in picked]
        if any(not n or not 1<=a<=120 or x not in ("Female","Male","Other") for _,n,a,x in people):
            flash("Enter name, age and gender for every selected seat"); return redirect(request.path)
        try:
            c = db().execute("INSERT INTO bookings(uid,rid,day,pnr,status,amount,expires,email,phone) VALUES(?,?,?,?,'Held',?,?,?,?)",
                (u["id"],rid,day,secrets.token_hex(4).upper(),r["fare"]*len(people),(now()+timedelta(minutes=10)).isoformat(),f["email"],f["phone"]))
            for p in people: db().execute("INSERT INTO seats(bid,rid,day,seat,pname,age,gender) VALUES(?,?,?,?,?,?,?)",(c.lastrowid,rid,day,*p))
            db().commit()
        except sqlite3.IntegrityError:
            db().rollback(); flash("A seat was just taken. Choose again"); return redirect(request.path)
        return redirect(f"/booking/{c.lastrowid}")
    state = {x["seat"]: "blocked" if not x["bid"] else "booked" if x["status"]=="Confirmed" else "reserved"
             for x in q("SELECT seat,bid,status FROM seats LEFT JOIN bookings ON bookings.id=bid WHERE active=1 AND seats.rid=? AND seats.day=?", rid, day)}
    return render_template("seats.html", r=r, day=day, total=total, state=state)

def mine(bid):
    u = need("customer"); b = one("SELECT * FROM bookings WHERE id=? AND uid=?", bid, u["id"])
    return b or abort(404)
def send(b):
    if not os.getenv("SMTP_HOST"): return
    m = EmailMessage(); m["Subject"]=f"Bus ticket invoice {b['pnr']}"; m["From"]=os.getenv("SMTP_USER"); m["To"]=b["email"]
    m.set_content(f"PNR {b['pnr']}\nTravel date {b['day']}\nPaid Rs {b['amount']:.2f} by {b['method']}")
    try:
        with smtplib.SMTP(os.getenv("SMTP_HOST"),587,timeout=10) as s:
            s.starttls(); s.login(os.getenv("SMTP_USER"),os.getenv("SMTP_PASS")); s.send_message(m)
    except (OSError, smtplib.SMTPException) as e: app.logger.warning("Email failed: %s", e)

def policy(b):
    r = one("SELECT dep,hours,early,late FROM routes JOIN users ON users.id=op WHERE routes.id=?", b["rid"])
    left = (datetime.fromisoformat(f"{b['day']}T{r['dep']}")-now()).total_seconds()/3600
    cut = r["early"] if left >= r["hours"] else r["late"]
    return left > 0, round(b["amount"]*(100-cut)/100, 2)

@app.get("/booking/<int:bid>")
def booking(bid):
    b = mine(bid); can, refund = policy(b)
    return render_template("booking.html", b=b, can=can, refund=refund, r=one("SELECT routes.*,business FROM routes JOIN users ON users.id=op WHERE routes.id=?", b["rid"]), seats=q("SELECT * FROM seats WHERE bid=?", bid))
@app.post("/booking/<int:bid>/pay")
def pay(bid):
    b = mine(bid); m = request.form.get("method")
    if b["status"]!="Held" or m not in PAYS: abort(400)
    run("UPDATE bookings SET status='Confirmed',method=? WHERE id=?", m, bid); send(mine(bid)); return redirect(f"/booking/{bid}")
@app.post("/booking/<int:bid>/cancel")
def cancel(bid):
    b = mine(bid); can, refund = policy(b)
    if b["status"]!="Confirmed" or not can: abort(400)
    run("UPDATE bookings SET status='Cancelled',refund=? WHERE id=?", refund, bid); run("UPDATE seats SET active=0 WHERE bid=?", bid)
    return redirect(f"/booking/{bid}")
@app.get("/trips")
def trips():
    u = need("customer"); return render_template("trips.html", rows=q("SELECT * FROM bookings WHERE uid=? ORDER BY id DESC", u["id"]))

@app.route("/operator", methods=["GET","POST"])
def operator():
    u = need("operator"); f = request.form
    if request.method == "POST":
        if f.get("do")=="policy":
            h,e,l = (f.get(k,-1,type=int) for k in ("hours","early","late"))
            if h<0 or not (0<=e<=100 and 0<=l<=100): abort(400)
            run("UPDATE users SET hours=?,early=?,late=? WHERE id=?", h,e,l,u["id"])
        elif f.get("do")=="remove": run("UPDATE routes SET active=0 WHERE id=? AND op=?", f["id"], u["id"])
        else:
            fare = f.get("fare",type=float)
            if not fare or fare<=0 or f["bustype"] not in TYPES or f["freq"] not in ("Daily","Weekly"): abort(400)
            date.fromisoformat(f["start"])
            run("INSERT INTO routes(op,src,dst,stops,start,dep,arr,duration,fare,bustype,freq) VALUES(?,?,?,?,?,?,?,?,?,?,?)", u["id"], *(f[k].strip() for k in ("src","dst","stops","start","dep","arr","duration")), fare, f["bustype"], f["freq"])
        return redirect("/operator")
    return render_template("operator.html", rows=q("SELECT * FROM routes WHERE op=? AND active=1", u["id"]))

CITIES = sorted(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"cities.txt")).read().strip().split(","))
@app.context_processor
def city_list(): return dict(CITIES=CITIES)

def seed():
    with app.app_context():
        if one("SELECT 1 FROM users WHERE email='demo@operator.invalid'"): return
        op = run("INSERT INTO users(name,email,pw,role,business) VALUES('Demo','demo@operator.invalid',?,'operator','Demo Travels')", hpw(secrets.token_hex(16)))
        for r in [("Hyderabad","Visakhapatnam","Vijayawada,Rajahmundry","20:00","08:00","12h",1100,"AC Sleeper"),
                  ("Bengaluru","Chennai","Vellore","07:00","13:00","6h",600,"AC Seater"),
                  ("Mumbai","Panaji","Pune,Kolhapur","19:00","07:00","12h",1200,"AC Sleeper"),
                  ("Delhi","Manali","Chandigarh","18:00","08:00","14h",1400,"Non-AC Sleeper"),
                  ("Kolkata","Siliguri","Durgapur","21:00","09:00","12h",900,"Non-AC Seater")]:
            run("INSERT INTO routes(op,src,dst,stops,dep,arr,duration,fare,bustype,start,freq) VALUES(?,?,?,?,?,?,?,?,?,?,'Daily')", op, *r, now().date().isoformat())
if os.getenv("SEED_DEMO")=="1": seed()
