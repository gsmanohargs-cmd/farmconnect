"""Run once: python seed_demo.py  -> creates demo farmers, products and a buyer.
All farmer coordinates are FAKE village-level demo locations (no real addresses)."""
from werkzeug.security import generate_password_hash
from app import nid, now, col

PW = "demo123"
FARMERS = [  # name, email, village, district, lat, lng, radius
    ("Ravi Gowda", "farmer1@demo.com", "Demo Village A", "Hassan", 13.0050, 76.1000, 20),
    ("Lakshmi Devi", "farmer2@demo.com", "Demo Village B", "Mysuru", 12.3000, 76.6500, 25),
    ("Mahesh Kumar", "farmer3@demo.com", "Demo Village C", "Mandya", 12.5200, 76.9000, 15),
    ("Savitha Naik", "farmer4@demo.com", "Demo Village D", "Chikkamagaluru", 13.3200, 75.7700, 30),
]
PRODUCTS = [  # farmer index, name, category, qty, unit, price, description
    (0, "Tomato", "Vegetables", 20, "kg", 25, "Fresh red tomatoes harvested this morning."),
    (0, "Beans", "Vegetables", 12, "kg", 40, "Tender green beans."),
    (1, "Tomato", "Vegetables", 30, "kg", 28, "Juicy farm tomatoes."),
    (1, "Banana", "Fruits", 25, "kg", 35, "Sweet Nendran bananas."),
    (2, "Ragi", "Grains", 50, "kg", 45, "Stone-ground quality ragi."),
    (2, "Onion", "Vegetables", 40, "kg", 30, "Dry onions, well stored."),
    (3, "Coffee Beans", "Spices", 15, "kg", 220, "Locally grown coffee beans."),
    (3, "Milk", "Dairy", 20, "litre", 55, "Fresh cow milk."),
]

def make_user(role, name, email, extra):
    if list(col("users").where("email", "==", email).limit(1).stream()):
        return int(list(col("users").where("email", "==", email).limit(1).stream())[0].id)
    uid = nid(); u = {"role": role, "name": name, "email": email, "pw": generate_password_hash(PW), "phone": "9876543210", "created": now()}
    if role == "buyer": u.update(extra)
    else: col("farmers").document(str(uid)).set({**extra, "ratingAvg": 0, "ratingCount": 0, "demo": True, "created": now()})
    col("users").document(str(uid)).set(u); return uid

ids = [make_user("farmer", n, e, {"village": v, "district": d, "lat": la, "lng": ln, "radius": float(r)}) for n, e, v, d, la, ln, r in FARMERS]
make_user("buyer", "Anu Buyer", "buyer@demo.com", {"village": "", "district": "Hassan", "lat": None, "lng": None})
if not list(col("products").limit(1).stream()):
    for i, n, c, q, u, p, d in PRODUCTS:
        col("products").document(str(nid())).set({"farmer_id": ids[i], "name": n, "category": c, "description": d, "qty": float(q), "unit": u, "price": float(p), "image": "", "available": True, "created": now()})
print("Seeded. Demo logins (password demo123): farmer1@demo.com ... farmer4@demo.com, buyer@demo.com")
