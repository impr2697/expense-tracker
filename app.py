"""Monthly Expense Tracker - Flask backend with JSON file storage."""
import csv
import io
import json
import os
import secrets
import threading
import uuid
from datetime import datetime, timedelta
from functools import wraps

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import Flask, Response, g, jsonify, request, session
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE, "data.json")
KEY_FILE = os.path.join(BASE, ".secret_key")
NEAR_LIMIT = 0.8  # warn when 80% of a category's limit is used
REGISTRATION_OPEN = os.environ.get("REGISTRATION_OPEN", "true").lower() != "false"
ON_VERCEL = bool(os.environ.get("VERCEL"))
lock = threading.RLock()

CONFIG_ERRORS = []


def _clean_url(url):
    """Drop provider-specific query params that libpq rejects (supa, pgbouncer)."""
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if k not in ("supa", "pgbouncer")]
    return urlunsplit(p._replace(query=urlencode(q)))


DB_URL = None
for _n in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_URL_NON_POOLING", "POSTGRES_PRISMA_URL"):
    if os.environ.get(_n):
        DB_URL = _clean_url(os.environ[_n])
        break

psycopg = Jsonb = None
if DB_URL:
    try:
        import psycopg
        from psycopg.types.json import Jsonb
    except Exception as exc:
        CONFIG_ERRORS.append(f"Could not load the Postgres driver: {type(exc).__name__}: {exc}")
elif ON_VERCEL:
    CONFIG_ERRORS.append("DATABASE_URL environment variable is missing. Add your Postgres connection string, then redeploy.")


def _secret_key():
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    if ON_VERCEL:
        CONFIG_ERRORS.append("SECRET_KEY environment variable is missing. Add it, then redeploy.")
        return secrets.token_hex(32)
    if not os.path.exists(KEY_FILE):
        with open(KEY_FILE, "w") as f:
            f.write(secrets.token_hex(32))
    with open(KEY_FILE) as f:
        return f.read().strip()


app = Flask(__name__, static_folder="public", static_url_path="")
app.secret_key = _secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=ON_VERCEL,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)


class Err(Exception):
    def __init__(self, msg, code=400):
        self.msg, self.code = msg, code


@app.errorhandler(Err)
def _err(e):
    return jsonify(error=e.msg), e.code


@app.errorhandler(Exception)
def _any(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception(e)
    return jsonify(error=f"Server error: {type(e).__name__}: {e}"), 500


@app.before_request
def _guard():
    if CONFIG_ERRORS and request.path.startswith("/api/") and request.path != "/api/health":
        raise Err("Setup problem: " + " ".join(CONFIG_ERRORS), 500)


@app.get("/api/health")
def health():
    problems = list(CONFIG_ERRORS)
    if psycopg and DB_URL and not problems:
        try:
            _conn().execute("SELECT 1")
        except Exception as exc:
            problems.append(f"Cannot reach Postgres: {type(exc).__name__}: {exc}")
    return jsonify(ok=not problems, storage="postgres" if DB_URL else "file",
                   vercel=ON_VERCEL, problems=problems), (500 if problems else 200)


# ---------- storage ----------
_ready = False


def _conn():
    """One connection per request, committed when the request ends."""
    if "db" not in g:
        g.db = psycopg.connect(DB_URL, connect_timeout=10)
    return g.db


def _init(conn):
    global _ready
    if _ready:
        return
    conn.execute("CREATE TABLE IF NOT EXISTS ledger (id INT PRIMARY KEY, data JSONB NOT NULL)")
    conn.execute("INSERT INTO ledger (id, data) VALUES (1, %s) ON CONFLICT (id) DO NOTHING",
                 (Jsonb({"users": {}}),))
    conn.commit()
    _ready = True


@app.teardown_request
def _close_db(exc):
    conn = g.pop("db", None)
    if conn is None:
        return
    try:
        conn.rollback() if exc else conn.commit()
    finally:
        conn.close()


def load(write=False):
    """write=True locks the row until the request ends, so two writes can't overwrite each other."""
    if psycopg and DB_URL:
        conn = _conn()
        _init(conn)
        row = conn.execute("SELECT data FROM ledger WHERE id = 1" + (" FOR UPDATE" if write else "")).fetchone()
        return row[0]
    if not os.path.exists(DATA_FILE):
        return {"users": {}}
    with open(DATA_FILE, encoding="utf-8") as f:
        return json.load(f)


def save(db):
    if psycopg and DB_URL:
        _conn().execute("UPDATE ledger SET data = %s WHERE id = 1", (Jsonb(db),))
        return
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DATA_FILE)  # atomic: never leaves a half-written file


def authed(fn):
    @wraps(fn)
    def wrapper(*a, **k):
        with lock:
            db = load(write=request.method != "GET")
            user = db["users"].get(session.get("user", ""))
            if not user:
                raise Err("Please log in.", 401)
            res = fn(user, *a, **k)
            if request.method != "GET":
                save(db)
            return res
    return wrapper


# ---------- helpers ----------
uid = lambda: uuid.uuid4().hex[:10]


def num(v, field, allow_zero=False):
    try:
        x = round(float(v), 2)
    except (TypeError, ValueError):
        raise Err(f"{field} must be a number.")
    if x < 0 or (x == 0 and not allow_zero) or x > 1e9:
        raise Err(f"{field} must be {'0 or more' if allow_zero else 'greater than 0'}.")
    return x


def ym(args):
    try:
        y, m = int(args.get("year")), int(args.get("month"))
    except (TypeError, ValueError):
        raise Err("Year and month are required.")
    if not (2000 <= y <= 2100 and 1 <= m <= 12):
        raise Err("Year or month out of range.")
    return y, m


def ensure_year(user, year):
    """Return the year's category list; a new year clones the latest earlier year."""
    years, key = user["years"], str(year)
    if key not in years:
        earlier = [int(k) for k in years if int(k) < year]
        cats = []
        if earlier:
            for c in years[str(max(earlier))]["categories"]:
                cats.append({"id": uid(), "name": c["name"], "thresholds": dict(c["thresholds"])})
        years[key] = {"categories": cats}
    return years[key]["categories"]


def find_cat(cats, cid):
    for c in cats:
        if c["id"] == cid:
            return c
    raise Err("Category not found.", 404)


def month_view(user, year, month):
    cats = ensure_year(user, year)
    exps = [e for e in user["expenses"] if e["year"] == year and e["month"] == month]
    out = []
    for c in cats:
        spent = round(sum(e["amount"] for e in exps if e["category_id"] == c["id"]), 2)
        limit = float(c["thresholds"].get(str(month), 0))
        if limit <= 0:
            status = "none"
        elif spent > limit:
            status = "over"
        elif spent >= NEAR_LIMIT * limit:
            status = "near"
        else:
            status = "ok"
        out.append({"id": c["id"], "name": c["name"], "threshold": limit, "spent": spent,
                    "remaining": round(limit - spent, 2), "status": status})
    names = {c["id"]: c["name"] for c in cats}
    exps = sorted(exps, key=lambda e: (e["date"], e["id"]), reverse=True)
    recent = {}
    for e in sorted(user["expenses"], key=lambda e: e["date"], reverse=True):
        if e["description"]:
            lst = recent.setdefault(e["category_name"].lower(), [])
            if e["description"] not in lst and len(lst) < 15:
                lst.append(e["description"])
    return {
        "year": year, "month": month, "categories": out,
        "expenses": [{**e, "category_name": names.get(e["category_id"], e["category_name"])} for e in exps],
        "totals": {"spent": round(sum(c["spent"] for c in out), 2),
                   "budget": round(sum(c["threshold"] for c in out), 2)},
        "suggestions": recent,
    }


# ---------- auth ----------
@app.post("/api/register")
def register():
    if not REGISTRATION_OPEN:
        raise Err("Registration is closed.", 403)
    d = request.get_json(silent=True) or {}
    name, pw = str(d.get("username", "")).strip().lower(), str(d.get("password", ""))
    if not (3 <= len(name) <= 32) or not name.replace("_", "").replace(".", "").isalnum():
        raise Err("Username must be 3-32 letters, numbers, dots or underscores.")
    if len(pw) < 6:
        raise Err("Password must be at least 6 characters.")
    with lock:
        db = load(write=True)
        if name in db["users"]:
            raise Err("That username is taken.", 409)
        db["users"][name] = {"password_hash": generate_password_hash(pw), "years": {}, "expenses": []}
        save(db)
    session.permanent = True
    session["user"] = name
    return jsonify(user=name)


@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    name, pw = str(d.get("username", "")).strip().lower(), str(d.get("password", ""))
    with lock:
        u = load()["users"].get(name)
    if not u or not check_password_hash(u["password_hash"], pw):
        raise Err("Wrong username or password.", 401)
    session.permanent = True
    session["user"] = name
    return jsonify(user=name)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    name = session.get("user")
    with lock:
        if name and name in load()["users"]:
            return jsonify(user=name)
    raise Err("Please log in.", 401)


# ---------- categories ----------
@app.get("/api/month")
@authed
def get_month(user):
    y, m = ym(request.args)
    return jsonify(month_view(user, y, m))


@app.post("/api/categories")
@authed
def add_category(user):
    d = request.get_json(silent=True) or {}
    name = str(d.get("name", "")).strip()
    year = int(d.get("year", 0) or 0)
    if not name or len(name) > 40:
        raise Err("Enter a category name (up to 40 characters).")
    if not 2000 <= year <= 2100:
        raise Err("Year out of range.")
    limit = num(d.get("threshold", 0), "Limit", allow_zero=True)
    cats = ensure_year(user, year)
    if any(c["name"].lower() == name.lower() for c in cats):
        raise Err(f"'{name}' already exists in {year}.", 409)
    # cloned into all 12 months of the year
    cats.append({"id": uid(), "name": name, "thresholds": {str(m): limit for m in range(1, 13)}})
    return jsonify(ok=True)


@app.put("/api/categories/<cid>")
@authed
def edit_category(user, cid):
    d = request.get_json(silent=True) or {}
    y, m = ym(d)
    cat = find_cat(ensure_year(user, y), cid)
    limit = num(d.get("threshold", 0), "Limit", allow_zero=True)
    months = range(1, 13) if d.get("apply_all") else [m]
    for mm in months:
        cat["thresholds"][str(mm)] = limit
    return jsonify(ok=True)


@app.delete("/api/categories/<cid>")
@authed
def delete_category(user, cid):
    year = request.args.get("year", type=int)
    cats = ensure_year(user, year)
    find_cat(cats, cid)
    cats[:] = [c for c in cats if c["id"] != cid]
    before = len(user["expenses"])
    user["expenses"] = [e for e in user["expenses"] if not (e["year"] == year and e["category_id"] == cid)]
    return jsonify(ok=True, removed_expenses=before - len(user["expenses"]))


# ---------- expenses ----------
@app.post("/api/expenses")
@authed
def add_expense(user):
    d = request.get_json(silent=True) or {}
    try:
        dt = datetime.strptime(str(d.get("date", "")), "%Y-%m-%d")
    except ValueError:
        raise Err("Pick a valid date.")
    cat = find_cat(ensure_year(user, dt.year), d.get("category_id"))
    desc = str(d.get("description", "")).strip()[:200]
    user["expenses"].append({
        "id": uid(), "date": dt.strftime("%Y-%m-%d"), "year": dt.year, "month": dt.month,
        "category_id": cat["id"], "category_name": cat["name"],
        "amount": num(d.get("amount"), "Amount"), "description": desc,
    })
    return jsonify(ok=True)


@app.delete("/api/expenses/<eid>")
@authed
def delete_expense(user, eid):
    n = len(user["expenses"])
    user["expenses"] = [e for e in user["expenses"] if e["id"] != eid]
    if len(user["expenses"]) == n:
        raise Err("Expense not found.", 404)
    return jsonify(ok=True)


# ---------- export ----------
@app.get("/api/export")
@authed
def export_csv(user):
    year = request.args.get("year", type=int)
    month = request.args.get("month", type=int)  # omit for the whole year
    rows = [e for e in user["expenses"] if e["year"] == year and (not month or e["month"] == month)]
    rows.sort(key=lambda e: e["date"])
    safe = lambda s: ("'" + s) if s[:1] in "=+-@\t\r" and s else s  # block CSV formula injection
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Category", "Description", "Amount"])
    for e in rows:
        w.writerow([e["date"], safe(e["category_name"]), safe(e["description"]), f"{e['amount']:.2f}"])
    w.writerow(["", "", "Total", f"{sum(e['amount'] for e in rows):.2f}"])
    fname = f"expenses-{year}" + (f"-{month:02d}" if month else "") + ".csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={fname}"})


@app.get("/")
def index():
    return app.send_static_file("index.html")


if __name__ == "__main__":
    # host 0.0.0.0 lets your phone reach it on the same Wi-Fi: http://<computer-ip>:5000
    app.run(host="0.0.0.0", port=5000, debug=False)
