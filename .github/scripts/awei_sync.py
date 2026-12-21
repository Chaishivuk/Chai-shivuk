#!/usr/bin/env python3
"""סנכרון קטלוג AWEI (ארקה מובייל) לאתר.

מושך את ה-API, מאחד דגמים בכמה צבעים למוצר אחד, ממיר תמונות AVIF ל-WebP,
וכותב את awei.json. המחיר שלנו מהספק (dealer_price) לא נכתב לקובץ – המאגר ציבורי.
"""
import base64, hashlib, io, json, os, re, sys, time, urllib.request
from PIL import Image

API = "https://awei-il.co.il/wp-json/arca-feed/v1/products"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "awei.json")
IMG_DIR = "images/awei"
DATA = os.path.join(ROOT, "data.json")
ENC = os.path.join(ROOT, "prices.json")  # המחירים מוצפנים בסיסמת הלקוחות – נפתחים בדפדפן אחרי הקלדת הסיסמה
ENC_SALT, ENC_ITER = b"chai-shivuk-prices-v1", 120000
PRICE_API = "https://chai-stats.ys0533126330.workers.dev/p"  # המחירים נשמרים גם שם (לנעילת מחירים ללקוחות)
PRICE_FIELDS = ("price", "sale", "tier", "msrp")
NEW_DAYS = 7
NOTE = "זמן אספקה: עד 3 ימי עסקים"  # מוצג בדף המוצר, בסל ובהודעת ההזמנה
MAX_IMGS = 3
COLORS = {"שחור", "לבן", "כחול", "ורוד", "אפור", "ירוק", "אדום", "סגול", "זהב", "כסוף", "כסף", "בז'", "בורדו",
          "כתום", "צהוב", "תכלת", "חום", "קרם", "נייבי", "שמנת", "טורקיז", "חאקי"}

CAT = {  # קטגוריה אצל ארקה -> (קטגוריה, תת-קטגוריה) באתר
    "אוזניות Bluetooth": ("headsets", "s-bt"), "אוזניות קשת": ("headsets", "s-bt"),
    "אוזניות קוויות": ("headsets", "s-wired"),
    "Power Banks בקיבולות שונות": ("powerbanks", "pb-bank"),
    "רמקולים Bluetooth": ("speakers", "sp-port"), "רמקולים Soundbar": ("speakers", "sp-port"),
    "כבלים טעינה והעברת נתונים": ("cables", "c-charge"),
    "מטעני קיר מהירים": ("cables", "c-heads"), "מטעני רכב": ("cables", "c-charger"),
    "מטענים אלחוטיים": ("cables", "c-charger"),
    "שעונים חכמים": ("misc", "sh-clock"), "תיקי מחשב": ("misc", "sh-pc"),
    "תחנות עגינה": ("misc", "sh-pc"), "עטים דיגיטליים": ("misc", "sh-pc"),
    "מוצרי חשמל ביתיים": ("misc", "sh-home"),
}


def get(url, headers=None, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "chai-shivuk-sync/1.0", **(headers or {})})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise last


def split_color(name):
    parts = [x.strip() for x in re.split(r"\s+[–-]\s+", name)]
    if len(parts) > 1 and parts[-1] in COLORS:
        return " – ".join(parts[:-1]), parts[-1]
    return name, None


PC = re.compile(r"HDMI|OTG|קורא כרטיסים|גיימינג|תיק למחשב|תחנת עגינה|\bHub", re.I)  # שייך לאביזרי מחשב


def category(item):
    if PC.search(item["name"]):
        return ("misc", "sh-pc")
    for c in item.get("categories") or []:
        if c == "מעמדים":
            return ("misc", "sh-car") if "רכב" in item["name"] else ("misc", "sh-home")
        if c in CAT:
            return CAT[c]
    return ("misc", None)


def save_image(url, base):
    """מוריד תמונה (AVIF) ושומר WebP בגודל 500 ותמונה ממוזערת 320. מחזיר נתיבים יחסיים."""
    key = hashlib.sha1(url.encode()).hexdigest()[:10]
    main, th = f"{IMG_DIR}/{base}-{key}.webp", f"{IMG_DIR}/th/{base}-{key}.webp"
    if os.path.exists(os.path.join(ROOT, main)) and os.path.exists(os.path.join(ROOT, th)):
        return main, th
    im = Image.open(io.BytesIO(get(url))).convert("RGBA")
    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    im = Image.alpha_composite(bg, im).convert("RGB")
    side = max(im.size)
    sq = Image.new("RGB", (side, side), (255, 255, 255))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    os.makedirs(os.path.join(ROOT, IMG_DIR, "th"), exist_ok=True)
    sq.resize((500, 500), Image.LANCZOS).save(os.path.join(ROOT, main), "WEBP", quality=84, method=6)
    sq.resize((320, 320), Image.LANCZOS).save(os.path.join(ROOT, th), "WEBP", quality=80, method=6)
    return main, th


def promo_of(s):
    m = re.fullmatch(r"\s*(\d+)\s*\+\s*(\d+)\s*", s or "")
    return {"buy": int(m.group(1)), "free": int(m.group(2)), "label": f"{m.group(1)}+{m.group(2)}"} if m else None


def ex_vat(incl, rate):
    return round(incl / (1 + rate / 100), 2)


def lock_on():
    try:
        return bool((json.load(open(DATA, encoding="utf-8")).get("settings") or {}).get("lock"))
    except Exception:  # noqa: BLE001
        return False


def post_p(payload):
    req = urllib.request.Request(PRICE_API, data=json.dumps(payload).encode(), method="POST",
                                 headers={"User-Agent": "chai-shivuk-sync/1.0", "Content-Type": "text/plain"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def write_encrypted(token):
    """מושך מה-Worker את כל המחירים והסיסמה ושומר prices.json מוצפן (AES-GCM, מפתח PBKDF2 מהסיסמה).
    ההצפנה דטרמיניסטית – אם שום דבר לא השתנה, הקובץ זהה ואין עדכון מיותר."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        ex = post_p({"act": "export", "key": token})
    except Exception as e:  # noqa: BLE001
        print("export failed:", e, file=sys.stderr)
        return
    pw = ex.get("pw") or ""
    if not pw or len(ex.get("own") or {}) < 10:
        print("export incomplete – keeping prices.json", file=sys.stderr)
        return
    plain = json.dumps({"own": ex["own"], "awei": ex.get("awei") or {}}, ensure_ascii=False,
                       separators=(",", ":"), sort_keys=True).encode()
    key = hashlib.pbkdf2_hmac("sha256", pw.encode(), ENC_SALT, ENC_ITER, 32)
    iv = hashlib.sha256(pw.encode() + b"|" + plain).digest()[:12]
    ct = AESGCM(key).encrypt(iv, plain, None)
    b = lambda x: base64.b64encode(x).decode()
    doc = json.dumps({"v": 1, "it": ENC_ITER, "salt": b(ENC_SALT), "iv": b(iv), "ct": b(ct)}, separators=(",", ":"))
    old = open(ENC, encoding="utf-8").read() if os.path.exists(ENC) else None
    if old != doc:
        open(ENC, "w", encoding="utf-8").write(doc)
        print("prices.json updated")


def push_prices(products, token):
    """שולח את המחירים ל-Worker. מחזיר True אם הצליח."""
    m = {p["id"]: {k: p.get(k) for k in PRICE_FIELDS if k in p} for p in products if p.get("price") is not None}
    body = json.dumps({"act": "awei", "key": token, "awei": m}).encode()
    for i in range(3):
        try:
            req = urllib.request.Request(PRICE_API, data=body, method="POST",
                                         headers={"User-Agent": "chai-shivuk-sync/1.0", "Content-Type": "text/plain"})
            with urllib.request.urlopen(req, timeout=30) as r:
                print("prices pushed:", r.read().decode()[:80])
                return True
        except Exception as e:  # noqa: BLE001
            print("price push failed:", e, file=sys.stderr)
            time.sleep(3 * (i + 1))
    return False


def strip(p):
    """כשהנעילה דולקת – בקובץ הציבורי אין מחירים; מסמנים רק שיש מבצע."""
    o = {k: v for k, v in p.items() if k not in PRICE_FIELDS}
    if p.get("sale") is not None:
        o["onsale"] = True
    return o


def main():
    token = os.environ.get("AWEI_TOKEN")
    if not token:
        print("AWEI_TOKEN is not set yet – skipping sync (add it in GitHub: Settings → Secrets and variables → Actions)")
        return
    feed = json.loads(get(API, {"X-API-Key": token}))
    items = feed.get("items") or []
    if len(items) < 10:
        sys.exit(f"suspiciously small feed ({len(items)} items) – not overwriting")
    rate = feed.get("vat_rate") or 18

    prev = {}
    if os.path.exists(OUT):
        try:
            prev = {p["id"]: p for p in json.load(open(OUT, encoding="utf-8")).get("products", [])}
        except Exception:  # noqa: BLE001
            prev = {}
    now = int(time.time() * 1000)

    groups = {}
    for it in items:
        base, color = split_color(it["name"])
        price = ex_vat(it["consumer_price_incl_vat"], rate)
        key = (base, price, it.get("promo") or "") if color else (it["sku"],)
        groups.setdefault(key, []).append((it, color, base))

    products = []
    for key, members in groups.items():
        members.sort(key=lambda m: m[0]["sku"])
        it0, _, base = members[0]
        pid = "aw-" + re.sub(r"[^A-Za-z0-9]", "", it0["sku"]).lower()
        cat, sub = category(it0)
        price = ex_vat(it0["consumer_price_incl_vat"], rate)
        reg = ex_vat(it0.get("regular_consumer_price_incl_vat") or it0["consumer_price_incl_vat"], rate)
        imgs = []
        for u in (it0.get("images") or [])[:MAX_IMGS]:
            try:
                imgs.append(save_image(u, re.sub(r"[^A-Za-z0-9]", "", it0["sku"]).lower()))
            except Exception as e:  # noqa: BLE001
                print("image failed", it0["sku"], u, e, file=sys.stderr)
        specs = list(dict.fromkeys(f"{s.get('label')}: {s.get('value')}" for s in (it0.get("specs") or []) if s.get("label") and s.get("value")))
        desc = "\n".join([x for x in [it0.get("short_description") or ""] + specs[:10] if x])
        multi = len(members) > 1
        colors = [{"n": c or it["sku"], "s": it.get("stock_status") != "out", "sku": it["sku"]} for it, c, _ in members] if multi else []
        in_stock = any(it.get("stock_status") != "out" for it, _, _ in members)
        first = (prev.get(pid) or {}).get("firstSeen") or now
        kw = " ".join(filter(None, ["AWEI אוואי אווי", it0.get("name_en") or "",
                                     " ".join(i["sku"] for i, _, _ in members), " ".join(i.get("barcode") or "" for i, _, _ in members)]))
        p = {
            "id": pid, "awei": True, "name": base if multi else it0["name"], "sku": it0["sku"], "cat": cat, "sub": sub,
            "price": reg, "sale": price if price < reg else None, "tier": None,
            "img": imgs[0][0] if imgs else "", "th": imgs[0][1] if imgs else "", "imgs": [m for m, _ in imgs[1:]],
            "stock": in_stock, "colors": colors, "desc": desc, "kw": kw,
            "novat": False, "vatIncl": False,
            "promo": promo_of(it0.get("promo")),
            "note": NOTE,
            "firstSeen": first, "newUntil": first + NEW_DAYS * 864e5,
        }
        if multi:
            p["optLabel"], p["optRequired"] = "צבע", True
        products.append(p)

    products.sort(key=lambda p: (-p["firstSeen"], p["sku"]))
    push_prices(products, token)
    if lock_on():
        products = [strip(p) for p in products]
        write_encrypted(token)
    elif os.path.exists(ENC):
        os.remove(ENC)
    out = {"source": "AWEI / ARCA Mobile", "count": len(products), "products": products}
    old = None
    if os.path.exists(OUT):
        old = open(OUT, encoding="utf-8").read()
    new = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    if old == new:
        print("no changes")
        return
    open(OUT, "w", encoding="utf-8").write(new)
    print(f"wrote {len(products)} products from {len(items)} items")


if __name__ == "__main__":
    main()
