import os, re, math, time, json, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone
from dotenv import load_dotenv
load_dotenv()
from flask import Flask, request, jsonify
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer
from google.cloud.firestore_v1 import transactional
from firebase_client import fs

app = Flask(__name__, static_folder="../frontend", static_url_path="")
app.config["MAX_CONTENT_LENGTH"] = 4_000_000
ser = URLSafeTimedSerializer(os.environ.get("SECRET_KEY", "dev-change-me"))
FARMER_NEXT = {"Pending": ["Accepted", "Rejected"], "Accepted": ["Out for Delivery"], "Out for Delivery": ["Delivered"]}

class ApiError(Exception):
    def __init__(s, m, c=400): super().__init__(m); s.code = c

@app.errorhandler(ApiError)
def _api(e): return jsonify(error=str(e)), e.code
@app.errorhandler(Exception)
def _any(e):
    if isinstance(e, HTTPException): return jsonify(error=e.description), e.code
    app.logger.exception(e); return jsonify(error="Server error"), 500
@app.get("/")
def index(): return app.send_static_file("index.html")

# ---------- helpers ----------
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
_last = 0
def nid():  # numeric, time-based, unique ids (kept as Firestore doc ids)
    global _last; _last = max(_last + 1, int(time.time() * 1e6)); return _last
def col(n): return fs.collection(n)
def get(n, i):
    d = col(n).document(str(i)).get()
    if not d.exists: return None
    r = d.to_dict(); r["id"] = int(d.id); return r
def rows(q): return [dict(d.to_dict(), id=int(d.id)) for d in q.stream()]
def body(): return request.get_json(silent=True) or {}

def txt(b, k, mx=200, req=True):
    v = str(b.get(k) or "").strip()
    if req and not v: raise ApiError(f"{k} is required")
    if len(v) > mx: raise ApiError(f"{k} is too long")
    return v
def num(v, name, mn=0.0):
    try: x = float(v)
    except (TypeError, ValueError): raise ApiError(f"{name} must be a number")
    if x < mn or x != x: raise ApiError(f"{name} must be at least {mn:g}")
    return x
def coord(b):
    lat, lng = b.get("lat"), b.get("lng")
    if lat in (None, "") or lng in (None, ""): return None, None
    try: lat, lng = float(lat), float(lng)
    except (TypeError, ValueError): raise ApiError("Invalid coordinates")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180): raise ApiError("Invalid coordinates")
    return lat, lng
def dist(a, b, c, d):
    if None in (a, b, c, d): return None
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return round(12742 * math.asin(math.sqrt(h)), 1)
def qloc():
    try: return float(request.args["lat"]), float(request.args["lng"])
    except (KeyError, ValueError): return None, None

def user_view(uid):
    d = get("users", uid)
    if not d: return None
    d.pop("pw", None)
    if d["role"] == "farmer": d.update(get("farmers", uid) or {}); d["id"] = int(uid)
    return d
def me():
    try: uid = ser.loads(request.headers.get("Authorization", "")[7:], max_age=7 * 86400)
    except Exception: return None
    return user_view(uid)
def need(role=None):
    u = me()
    if not u: raise ApiError("Please log in", 401)
    if role and u["role"] != role: raise ApiError(f"Only {role}s can do this", 403)
    return u
def fmap():
    m = {u["id"]: {"farmer_name": u["name"]} for u in rows(col("users").where("role", "==", "farmer"))}
    for f in rows(col("farmers")):
        if f["id"] in m: m[f["id"]].update({k: f.get(k) for k in ("village", "district", "lat", "lng", "ratingAvg", "ratingCount", "demo")}, radius=f.get("radius", 25))
    return m

# ---------- auth / profile ----------
@app.post("/api/register")
def register():
    b = body(); role = b.get("role")
    if role not in ("farmer", "buyer"): raise ApiError("Choose farmer or buyer")
    email = txt(b, "email", 100).lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email): raise ApiError("Invalid email")
    pw = txt(b, "password", 100)
    if len(pw) < 6: raise ApiError("Password must be at least 6 characters")
    phone = txt(b, "phone", 15)
    if not re.match(r"^\d{10}$", phone): raise ApiError("Phone must be 10 digits")
    village, district = txt(b, "village", 60, role == "farmer"), txt(b, "district", 60, role == "farmer")
    lat, lng = coord(b)
    if list(col("users").where("email", "==", email).limit(1).stream()): raise ApiError("Email already registered", 409)
    uid = nid(); u = {"role": role, "name": txt(b, "name", 80), "email": email, "pw": generate_password_hash(pw), "phone": phone, "created": now()}
    loc = {"village": village, "district": district, "lat": lat, "lng": lng}
    if role == "farmer": col("farmers").document(str(uid)).set({**loc, "radius": 25.0, "ratingAvg": 0, "ratingCount": 0, "demo": False, "created": now()})
    else: u.update(loc)
    col("users").document(str(uid)).set(u)
    return jsonify(token=ser.dumps(uid), user=user_view(uid)), 201

@app.post("/api/login")
def login():
    b = body(); r = list(col("users").where("email", "==", str(b.get("email", "")).lower()).limit(1).stream())
    if not r or not check_password_hash(r[0].to_dict()["pw"], str(b.get("password", ""))): raise ApiError("Wrong email or password", 401)
    return jsonify(token=ser.dumps(int(r[0].id)), user=user_view(r[0].id))

@app.get("/api/me")
def whoami(): return jsonify(need())

@app.put("/api/me")
def update_me():
    u = need(); b = body(); lat, lng = coord(b)
    col("users").document(str(u["id"])).update({"name": txt(b, "name", 80), "phone": txt(b, "phone", 15)})
    loc = {"village": txt(b, "village", 60, False), "district": txt(b, "district", 60, False), "lat": lat, "lng": lng}
    if u["role"] == "farmer": loc["radius"] = num(b.get("radius", 25), "radius", 1)
    col("farmers" if u["role"] == "farmer" else "users").document(str(u["id"])).update(loc)
    return jsonify(user_view(u["id"]))

# ---------- products ----------
def pfields(b):
    img = b.get("image") or ""
    if img and (not img.startswith("data:image/") or len(img) > 700_000): raise ApiError("Image must be a small image file")
    return {"name": txt(b, "name", 80), "category": txt(b, "category", 30), "description": txt(b, "description", 600, False),
            "qty": num(b.get("qty"), "quantity"), "unit": txt(b, "unit", 15), "price": num(b.get("price"), "price", 0.01), "image": img}

@app.get("/api/products")
def list_products():
    a, fm, (bl, bg) = request.args, fmap(), qloc(); out = []
    for p in rows(col("products").where("available", "==", True)):
        f = fm.get(p["farmer_id"])
        if not f: continue
        p.update(f); p["distance"] = dist(bl, bg, f.get("lat"), f.get("lng"))
        p["in_radius"] = None if p["distance"] is None else p["distance"] <= f["radius"]
        ql = a.get("q", "").lower()
        if ql and ql not in p["name"].lower() and ql not in (p.get("description") or "").lower(): continue
        if a.get("category") and p["category"] != a["category"]: continue
        if a.get("min") and p["price"] < num(a["min"], "min"): continue
        if a.get("max") and p["price"] > num(a["max"], "max"): continue
        if a.get("radius") and bl is not None and (p["distance"] is None or p["distance"] > num(a["radius"], "radius")): continue
        out.append(p)
    s = a.get("sort")
    if s == "price_asc": out.sort(key=lambda r: r["price"])
    elif s == "price_desc": out.sort(key=lambda r: -r["price"])
    elif s == "distance": out.sort(key=lambda r: (r["distance"] is None, r["distance"] or 0))
    else: out.sort(key=lambda r: -r["id"])
    return jsonify(out)

@app.get("/api/products/<int:pid>")
def one_product(pid):
    p = get("products", pid)
    if not p: raise ApiError("Product not found", 404)
    p.update(fmap().get(p["farmer_id"], {})); return jsonify(p)

@app.get("/api/my/products")
def my_products():
    u = need("farmer"); return jsonify(sorted(rows(col("products").where("farmer_id", "==", u["id"])), key=lambda r: -r["id"]))

@app.post("/api/products")
def add_product():
    u = need("farmer"); pid = nid()
    col("products").document(str(pid)).set({**pfields(body()), "farmer_id": u["id"], "available": True, "created": now()})
    return jsonify(id=pid), 201

@app.route("/api/products/<int:pid>", methods=["PUT", "DELETE"])
def edit_product(pid):
    u = need("farmer"); p = get("products", pid); b = body()
    if not p or p["farmer_id"] != u["id"]: raise ApiError("Not your product", 403)
    ref = col("products").document(str(pid))
    if request.method == "DELETE":
        if any(o["status"] in ("Pending", "Accepted", "Out for Delivery") for o in rows(col("orders").where("product_id", "==", pid))):
            raise ApiError("Product has active orders; hide it instead", 409)
        ref.delete()
    elif "available" in b and len(b) == 1: ref.update({"available": bool(b["available"])})
    else: ref.update(pfields(b))
    return jsonify(ok=True)

# ---------- farmers / map ----------
@app.get("/api/farmers")
def farmers():
    bl, bg = qloc(); out = []
    stock = {}
    for p in rows(col("products").where("available", "==", True)):
        if p["qty"] > 0: stock[p["farmer_id"]] = stock.get(p["farmer_id"], 0) + 1
    for fid, f in fmap().items():
        if f.get("lat") is None: continue
        d = dist(bl, bg, f["lat"], f["lng"])
        if request.args.get("radius") and bl is not None and d > num(request.args["radius"], "radius"): continue
        out.append({"id": fid, "name": f["farmer_name"], **{k: f.get(k) for k in ("village", "district", "lat", "lng", "radius", "ratingAvg", "ratingCount", "demo")},
                    "listings": stock.get(fid, 0), "distance": d, "in_radius": None if d is None else d <= f["radius"]})
    return jsonify(out)

@app.get("/api/farmers/<int:fid>")
def farmer(fid):
    f = user_view(fid)
    if not f or f["role"] != "farmer": raise ApiError("Farmer not found", 404)
    viewer = me(); f = {k: f.get(k) for k in ("id", "name", "village", "district", "radius", "ratingAvg", "ratingCount", "demo")} | {"phone": (user_view(fid)["phone"] if viewer else None)}
    f["products"] = [p for p in rows(col("products").where("farmer_id", "==", fid)) if p["available"]]
    revs = sorted(rows(col("reviews").where("farmer_id", "==", fid)), key=lambda r: -r["id"])
    f["reviews"] = [{"rating": r["rating"], "comment": r.get("comment", ""), "buyer_name": r["buyer_name"], "created": r["created"]} for r in revs]
    return jsonify(f)

# ---------- orders ----------
@app.post("/api/orders")
def place_orders():
    u = need("buyer"); items = body().get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 20: raise ApiError("Cart is empty")
    prepared = []
    for it in items:
        p = get("products", it.get("product_id") or 0)
        if not p or not p["available"]: raise ApiError("A product is no longer available")
        q = num(it.get("qty"), "quantity", 0.01)
        if q > p["qty"]: raise ApiError(f"Only {p['qty']:g} {p['unit']} of {p['name']} left")
        prepared.append((p, q))
    ids = []
    for p, q in prepared:  # stock is reduced when the farmer ACCEPTS (transaction below)
        oid = nid(); ids.append(oid)
        col("orders").document(str(oid)).set({"buyer_id": u["id"], "farmer_id": p["farmer_id"], "product_id": p["id"], "pname": p["name"], "qty": q,
            "unit": p["unit"], "total": round(q * p["price"], 2), "status": "Pending", "created": now(), "updated": now()})
    return jsonify(orders=ids), 201

@app.get("/api/orders")
def my_orders():
    u = need(); mine, other = ("farmer_id", "buyer_id") if u["role"] == "farmer" else ("buyer_id", "farmer_id")
    reviewed = {r["order_id"] for r in rows(col("reviews").where("buyer_id", "==", u["id"]))} if u["role"] == "buyer" else set()
    names = {}
    out = sorted(rows(col("orders").where(mine, "==", u["id"])), key=lambda r: -r["id"])
    for o in out:
        x = names.setdefault(o[other], get("users", o[other]) or {})
        o.update(other_name=x.get("name", "?"), other_phone=x.get("phone") if u["role"] == "farmer" else None, reviewed=o["id"] in reviewed)
    return jsonify(out)

@transactional
def _accept(tx, oref, pref):
    o, p = oref.get(transaction=tx).to_dict(), pref.get(transaction=tx).to_dict()
    if o["status"] != "Pending": raise ApiError("Order is no longer pending", 409)
    if not p or p["qty"] < o["qty"]: raise ApiError(f"Not enough stock: only {(p or {}).get('qty', 0):g} left", 409)
    tx.update(pref, {"qty": p["qty"] - o["qty"]}); tx.update(oref, {"status": "Accepted", "updated": now()})

@app.put("/api/orders/<int:oid>/status")
def order_status(oid):
    u = need(); st = body().get("status"); o = get("orders", oid)
    if not o or u["id"] not in (o["farmer_id"], o["buyer_id"]): raise ApiError("Order not found", 404)
    ok = (u["role"] == "farmer" and st in FARMER_NEXT.get(o["status"], [])) or (u["role"] == "buyer" and st == "Cancelled" and o["status"] == "Pending")
    if not ok: raise ApiError(f"Cannot change {o['status']} to {st}", 409)
    ref = col("orders").document(str(oid))
    if st == "Accepted": _accept(fs.transaction(), ref, col("products").document(str(o["product_id"])))
    else: ref.update({"status": st, "updated": now()})
    return jsonify(ok=True)

# ---------- reviews ----------
@app.post("/api/reviews")
def review():
    u = need("buyer"); b = body(); o = get("orders", b.get("order_id") or 0)
    if not o or o["buyer_id"] != u["id"]: raise ApiError("Order not found", 404)
    if o["status"] != "Delivered": raise ApiError("You can review only after delivery", 409)
    if get("reviews", o["id"]): raise ApiError("Already reviewed", 409)
    r = int(num(b.get("rating"), "rating", 1))
    if r > 5: raise ApiError("Rating must be 1 to 5")
    col("reviews").document(str(o["id"])).set({"order_id": o["id"], "farmer_id": o["farmer_id"], "buyer_id": u["id"], "buyer_name": u["name"], "rating": r, "comment": txt(b, "comment", 500, False), "created": now()})
    allr = rows(col("reviews").where("farmer_id", "==", o["farmer_id"]))
    col("farmers").document(str(o["farmer_id"])).update({"ratingAvg": round(sum(x["rating"] for x in allr) / len(allr), 1), "ratingCount": len(allr)})
    return jsonify(ok=True), 201

# ---------- dashboard ----------
@app.get("/api/stats")
def stats():
    u = need("farmer"); ps = rows(col("products").where("farmer_id", "==", u["id"])); os_ = rows(col("orders").where("farmer_id", "==", u["id"]))
    c = lambda s: sum(o["status"] == s for o in os_)
    return jsonify(products=len(ps), active=sum(p["available"] and p["qty"] > 0 for p in ps), stock=round(sum(p["qty"] for p in ps), 2), orders=len(os_),
                   pending=c("Pending"), accepted=c("Accepted") + c("Out for Delivery"), completed=c("Delivered"), sales=round(sum(o["total"] for o in os_ if o["status"] == "Delivered"), 2))

# ---------- AI assistant (OpenRouter, key stays on the server) ----------







@app.post("/api/ai")
def ai():
    need()
    b = body()

    key = os.environ.get("GEMINI_API_KEY")

    if not key:
        raise ApiError("Gemini API key is not configured.", 503)

    mode = b.get("mode", "chat")
    user_text = txt(b, "text", 2000)

    if not user_text.strip():
        raise ApiError("Please enter a message.", 400)

    if mode == "describe":
        task = (
            "Create an attractive, ready-to-use FarmConnect product "
            "description in 2-3 sentences. Use simple language. "
            "Mention only details supplied by the user. "
            "Never invent organic certification or other facts."
        )
    elif mode == "to_kn":
        task = (
            "Translate the following text into natural, correct Kannada. "
            "Use Kannada script. Preserve names and numbers. "
            "Return only the Kannada translation."
        )
    elif mode == "to_en":
        task = (
            "Translate the following text into clear, natural English. "
            "Preserve the exact meaning, names and numbers. "
            "Return only the English translation."
        )
    else:
        task = (
            "Answer the user's question with practical, accurate and "
            "easy-to-understand farming advice. Use short points. "
            "Never invent prices, yields or diagnoses."
        )

    prompt = (
        "You are FarmConnect AI, an assistant for farmers and buyers "
        "in Karnataka, India. Be friendly, accurate and concise.\n\n"
        + task + "\n\nUser message:\n" + user_text
    )

    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt}
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 1200
        }
    }

    url = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.5-flash-lite:generateContent"
)

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": key
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            result = json.loads(
                response.read().decode("utf-8")
            )

        candidates = result.get("candidates") or []

        if candidates:
            parts = (
                candidates[0]
                .get("content", {})
                .get("parts", [])
            )

            answer = "".join(
                p.get("text", "")
                for p in parts
                if isinstance(p.get("text"), str)
            ).strip()

            if answer:
                return jsonify(reply=answer)

        print("Gemini returned no text:", result)

        raise ApiError(
            "Gemini returned an empty response. Please try again.",
            502
        )

    except urllib.error.HTTPError as e:
        details = e.read().decode("utf-8", errors="replace")
        print("Gemini API Error:", e.code, details[:1500])

        if e.code == 429:
            raise ApiError(
                "Gemini free usage limit reached. Please try again later.",
                429
            )

        raise ApiError(
            f"Gemini API error ({e.code}): {details[:500]}",
            502
        )

    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print("Gemini connection error:", repr(e))
        raise ApiError(
            "Could not connect to Gemini. Please try again.",
            502
        )

    except ApiError:
        raise

    except Exception as e:
        print("Unexpected Gemini error:", repr(e))
        raise ApiError(
            "Unexpected Gemini error. Please check the backend terminal.",
            502
        )

@app.get("/api/market-prices")
def market_prices():
    state = request.args.get("state", "Karnataka").strip()
    district = request.args.get("district", "").strip()
    commodity = request.args.get("commodity", "").strip()
    market = request.args.get("market", "").strip()

    params = {
        "state": state,
        "limit": 1000
    }

    if district:
        params["district"] = district

    if commodity:
        params["commodity"] = commodity

    if market:
        params["market"] = market

    url = "https://api.dharun.dev/v1/mandi?" + urllib.parse.urlencode(params)

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "FarmConnect/1.0"}
        )

        with urllib.request.urlopen(req, timeout=20) as response:
            result = json.loads(response.read().decode("utf-8"))

        return jsonify(result)

    except urllib.error.HTTPError as e:
        app.logger.exception("Mandi API HTTP error")
        raise ApiError("Mandi price service is temporarily unavailable.", 502)

    except Exception as e:
        app.logger.exception("Mandi API error")
        raise ApiError("Could not fetch mandi prices. Please try again.", 502)




if __name__ == "__main__":
    app.run(debug=True, port=5000)
