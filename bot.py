import os
import re
import asyncio
import sqlite3
import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# --- Railway-তে শুধু এই ৩টা Env Variable রাখবেন ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
SMM_API_URL = os.getenv("SMM_API_URL", "").strip()
SMM_API_KEY = os.getenv("SMM_API_KEY", "").strip()

# --- বাকি সব কনফিগ কোডের ভেতরেই ফিক্সড ---
ADMIN_ID = 5293614793
ADMIN_PAYMENT_NUMBER = "01911198221"
DEFAULT_MARGIN_PERCENT = 30.0     # ডিফল্ট ৩০% লাভ (Admin Panel থেকে বদলানো যাবে)
DEFAULT_USD_TO_BDT = 96.0         # API rate USD হলে BDT-তে আনার fallback rate
PANEL_RATE_CURRENCY = "auto"      # "auto" | "usd" | "bdt"
MIN_DEPOSIT = 50.0
SUPPORT_WHATSAPP = "https://wa.me/8801791110761"
DEFAULT_DISPLAY_OFFSET = 1720

WELCOME_SMS = (
    "👋 স্বাগতম! এখানে ওয়েবসাইট ভিজিট / ওয়েব ট্রাফিক সার্ভিস পাবেন।\n"
    "• সার্ভিস দেখতে *🌐 ওয়েব ট্রাফিক নিন* চাপুন\n"
    "• রিচার্জের জন্য *➕ ব্যালেন্স যোগ করুন*\n"
    "• অর্ডার করার আগে *📜 নিয়ম ও শর্তাবলি* দেখে নিন।"
)

RULES_TEXT = (
    "📜 *নিয়মাবলি ও শর্তাবলি — Apex Traffic Bot*\n\n"
    "• *সঠিক ও শর্ট লিংক:* অর্ডারের সময় অবশ্যই সঠিক ও সচল লিংক দেবেন; সম্ভব হলে শর্ট/ক্লিন লিংক ব্যবহার করুন। ভুল লিংকে অর্ডার হলে রিফান্ড বা ক্যান্সেল সম্ভব নয়।\n"
    "• *ডিপোজিট ও TrxID সতর্কতা:* টাকা না পাঠিয়ে ভুয়া বা বারবার TrxID জমা দিলে অ্যাকাউন্ট সরাসরি *ব্লক* করা হবে।\n"
    "• *ব্যালেন্স ও রেট:* লাইভ প্যানেল রেট ও কারেন্সি অনুযায়ী দাম আপডেট হয়; ব্যালেন্স যোগ হওয়ার পর ডিপোজিট ফেরতযোগ্য নয়।\n"
    "• *অর্ডার ও ডেলিভারি:* ট্রাফিক শুরু হতে কিছুটা সময় লাগতে পারে; অর্ডার প্লেস হয়ে গেলে মাঝপথে থামানো বা বাতিল করা যায় না।\n"
    "• *সাপোর্ট নীতি:* অযথা অ্যাডমিনকে নক করবেন না। Order ID বা Deposit ID-সহ শুধু জরুরি বিষয়ে WhatsApp সাপোর্টে যোগাযোগ করুন।"
)

# --- সার্ভিস সোর্স ও দেশের সুন্দর লোগো / পতাকা ---
SOURCE_ICONS = {
    "Search Traffic (Naver)": "🟢",
    "Traffic from Google": "🔍",
    "Traffic from YouTube": "▶️",
    "Traffic from Facebook": "📘",
    "Popup / Ads Traffic": "💥",
    "Direct / Redirect Traffic": "⚡",
    "Direct Website Traffic": "🔗",
    "Exchange / PTC Traffic": "🔄",
    "Mobile Traffic (iPhone)": "🍎",
    "Mobile Traffic (Android)": "🤖",
    "Mobile Website Traffic": "📱",
    "Niche Traffic (Crypto)": "🪙",
    "Niche Traffic (Betting/Casino)": "🎰",
    "Website Traffic": "🌐",
}

COUNTRY_FLAGS = {
    "South Korea": "🇰🇷",
    "USA": "🇺🇸",
    "UK": "🇬🇧",
    "Bangladesh": "🇧🇩",
    "India": "🇮🇳",
    "Indonesia": "🇮🇩",
    "Brazil": "🇧🇷",
    "France": "🇫🇷",
    "Russia": "🇷🇺",
    "Germany": "🇩🇪",
    "China": "🇨🇳",
    "Canada": "🇨🇦",
    "Thailand": "🇹🇭",
    "Worldwide": "🌍",
}

# --- Railway Volume / SQLite ---
DEFAULT_DB_PATH = "/data/traffic_bot.db" if os.path.isdir("/data") else "traffic_bot.db"
if os.path.dirname(DEFAULT_DB_PATH):
    os.makedirs(os.path.dirname(DEFAULT_DB_PATH), exist_ok=True)
DB_PATH = DEFAULT_DB_PATH

conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cur = conn.cursor()

cur.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    full_name TEXT,
    balance REAL DEFAULT 0.0,
    welcomed INTEGER DEFAULT 0
)
""")
user_cols = {row[1] for row in cur.execute("PRAGMA table_info(users)").fetchall()}
if "welcomed" not in user_cols:
    cur.execute("ALTER TABLE users ADD COLUMN welcomed INTEGER DEFAULT 0")

cur.execute("""
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS deposits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    method TEXT,
    amount REAL,
    trx_id TEXT,
    status TEXT DEFAULT 'pending'
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    panel_order_id TEXT,
    service_id TEXT,
    service_name TEXT,
    link TEXT,
    quantity INTEGER,
    charge REAL,
    status TEXT DEFAULT 'Pending'
)
""")
cur.execute("""
CREATE TABLE IF NOT EXISTS chat_messages (
    chat_id INTEGER,
    message_id INTEGER,
    PRIMARY KEY (chat_id, message_id)
)
""")
cur.execute(
    "INSERT OR IGNORE INTO settings (key, value) VALUES ('display_offset', ?)",
    (str(DEFAULT_DISPLAY_OFFSET),)
)
cur.execute(
    "INSERT OR IGNORE INTO settings (key, value) VALUES ('usd_to_bdt', ?)",
    (str(DEFAULT_USD_TO_BDT),)
)
cur.execute(
    "INSERT OR IGNORE INTO settings (key, value) VALUES ('margin_percent', ?)",
    (str(DEFAULT_MARGIN_PERCENT),)
)
conn.commit()

# --- Helper Functions ---
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID

def get_display_offset() -> int:
    row = cur.execute("SELECT value FROM settings WHERE key = 'display_offset'").fetchone()
    try:
        return int(row[0]) if row else DEFAULT_DISPLAY_OFFSET
    except (TypeError, ValueError):
        return DEFAULT_DISPLAY_OFFSET

def set_display_offset(val: int):
    val = max(0, int(val))
    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('display_offset', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(val),)
    )
    conn.commit()

def get_usd_to_bdt() -> float:
    row = cur.execute("SELECT value FROM settings WHERE key = 'usd_to_bdt'").fetchone()
    try:
        val = float(row[0]) if row else DEFAULT_USD_TO_BDT
        return val if val > 0 else DEFAULT_USD_TO_BDT
    except (TypeError, ValueError):
        return DEFAULT_USD_TO_BDT

def set_usd_to_bdt(val: float):
    val = max(1.0, float(val))
    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('usd_to_bdt', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(val),)
    )
    conn.commit()

def get_margin_percent() -> float:
    row = cur.execute("SELECT value FROM settings WHERE key = 'margin_percent'").fetchone()
    try:
        val = float(row[0]) if row else DEFAULT_MARGIN_PERCENT
        return max(0.0, val)
    except (TypeError, ValueError):
        return DEFAULT_MARGIN_PERCENT

def set_margin_percent(val: float):
    val = max(0.0, float(val))
    cur.execute(
        "INSERT INTO settings (key, value) VALUES ('margin_percent', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(val),)
    )
    conn.commit()

def get_margin_multiplier() -> float:
    return 1.0 + (get_margin_percent() / 100.0)

def raw_panel_rate_to_bdt(raw_rate: float) -> float:
    raw_rate = float(raw_rate)
    fx = get_usd_to_bdt()
    if PANEL_RATE_CURRENCY == "bdt":
        return raw_rate
    if PANEL_RATE_CURRENCY == "usd":
        return raw_rate * fx
    return raw_rate * fx if raw_rate < 5.0 else raw_rate

def calc_customer_bdt_rate(raw_rate: float) -> float:
    return raw_panel_rate_to_bdt(raw_rate) * get_margin_multiplier()

def ensure_user(user_id: int, full_name: str = ""):
    cur.execute(
        "INSERT OR IGNORE INTO users (user_id, full_name, balance, welcomed) VALUES (?, ?, 0.0, 0)",
        (user_id, full_name)
    )
    if full_name:
        cur.execute("UPDATE users SET full_name = ? WHERE user_id = ?", (full_name, user_id))
    conn.commit()

def is_welcomed(user_id: int) -> bool:
    row = cur.execute("SELECT welcomed FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return bool(row and row[0])

def mark_welcomed(user_id: int):
    cur.execute("UPDATE users SET welcomed = 1 WHERE user_id = ?", (user_id,))
    conn.commit()

def get_real_customers() -> int:
    row = cur.execute("SELECT COUNT(*) FROM users").fetchone()
    return int(row[0]) if row else 0

def get_total_customers() -> int:
    return get_real_customers() + get_display_offset()

def get_balance(user_id: int) -> float:
    ensure_user(user_id)
    cur.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
    return float(cur.fetchone()[0])

def change_balance(user_id: int, delta: float):
    ensure_user(user_id)
    cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (delta, user_id))
    conn.commit()

def record_chat_msg(chat_id: int, msg_id: int):
    cur.execute("INSERT OR IGNORE INTO chat_messages (chat_id, message_id) VALUES (?, ?)", (chat_id, msg_id))
    conn.commit()

def smm_api(payload: dict):
    if not SMM_API_URL.startswith(("http://", "https://")):
        raise RuntimeError("SMM_API_URL অবশ্যই https:// দিয়ে শুরু হতে হবে।")
    resp = requests.post(SMM_API_URL, data={"key": SMM_API_KEY, **payload}, timeout=25)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data

def parse_web_traffic_service(service: dict):
    name = str(service.get("name", "")).strip()
    category = str(service.get("category", "")).strip()
    combined = f"{category} {name}".lower()

    social_junk = [
        "followers", "likes", "comments", "subscribers", "views",
        "reels", "shorts", "live stream", "watch time", "members",
        "reactions", "shares", "saves", "retweets", "story"
    ]
    if any(w in combined for w in social_junk) and "traffic" not in combined:
        return None
    if "video views" in combined or "reels views" in combined or "live stream views" in combined:
        return None

    traffic_markers = [
        "traffic", "redirection", "visits", "popup", "popunder",
        "ptc", "web clicks", "visitors", "referrer"
    ]
    if not any(m in combined for m in traffic_markers):
        return None

    source_rules = [
        ("naver", "Search Traffic (Naver)"),
        ("google", "Traffic from Google"),
        ("youtube", "Traffic from YouTube"),
        ("facebook", "Traffic from Facebook"),
        ("popup", "Popup / Ads Traffic"),
        ("redirection", "Direct / Redirect Traffic"),
        ("direct", "Direct Website Traffic"),
        ("ptc", "Exchange / PTC Traffic"),
        ("iphone", "Mobile Traffic (iPhone)"),
        ("android", "Mobile Traffic (Android)"),
        ("mobile", "Mobile Website Traffic"),
        ("cryptocurrency", "Niche Traffic (Crypto)"),
        ("betting", "Niche Traffic (Betting/Casino)"),
        ("gambling", "Niche Traffic (Betting/Casino)"),
    ]
    source_label = "Website Traffic"
    for key, label in source_rules:
        if key in combined:
            source_label = label
            break

    country_rules = [
        ("south korea", "South Korea"),
        ("united states", "USA"),
        ("usa", "USA"),
        ("united kingdom", "UK"),
        ("uk", "UK"),
        ("bangladesh", "Bangladesh"),
        ("india", "India"),
        ("indonesia", "Indonesia"),
        ("brazil", "Brazil"),
        ("france", "France"),
        ("russia", "Russia"),
        ("germany", "Germany"),
        ("china", "China"),
        ("canada", "Canada"),
        ("thailand", "Thailand"),
        ("worldwide", "Worldwide"),
    ]
    country_label = "Worldwide"
    for key, label in country_rules:
        if re.search(rf"\b{re.escape(key)}\b", combined):
            country_label = label
            break

    try:
        raw_rate = float(service.get("rate", 0))
        min_qty = int(float(service.get("min", 10)))
        max_qty = int(float(service.get("max", 10000)))
    except (TypeError, ValueError):
        return None

    if raw_rate <= 0:
        return None

    return {
        "id": str(service.get("service")),
        "raw_name": name,
        "source": source_label,
        "country": country_label,
        "rate": calc_customer_bdt_rate(raw_rate),
        "min": min_qty,
        "max": max_qty,
    }

def get_live_service_rate(service_id: str, fallback_rate: float) -> float:
    try:
        services = smm_api({"action": "services"})
        for s in services:
            if str(s.get("service")) == str(service_id):
                r = float(s.get("rate", 0))
                if r > 0:
                    return calc_customer_bdt_rate(r)
    except Exception:
        pass
    return fallback_rate

# --- Keyboards ---
def main_menu_kb(user_id: int):
    rows = [
        [InlineKeyboardButton("🌐 ওয়েব ট্রাফিক নিন", callback_data="traffic_sources")],
        [InlineKeyboardButton("💰 ব্যালেন্স ও অ্যাকাউন্ট", callback_data="account"),
         InlineKeyboardButton("➕ ব্যালেন্স যোগ করুন", callback_data="deposit_methods")],
        [InlineKeyboardButton("📦 আমার অর্ডার", callback_data="my_orders"),
         InlineKeyboardButton("📜 নিয়ম ও শর্তাবলি", callback_data="rules")],
        [InlineKeyboardButton("💬 WhatsApp সাপোর্ট (Abhishap Noctis)", url=SUPPORT_WHATSAPP)],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton("🛡️ Admin Panel", callback_data="admin_panel")])
    return InlineKeyboardMarkup(rows)

def admin_panel_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 সবাইকে SMS পাঠান", callback_data="adm_broadcast"),
         InlineKeyboardButton("👥 Counter Control", callback_data="adm_counter")],
        [InlineKeyboardButton("📈 Profit Margin %", callback_data="adm_margin"),
         InlineKeyboardButton("💱 USD->BDT Rate", callback_data="adm_fx")],
        [InlineKeyboardButton("⏳ Pending Deposits", callback_data="adm_pending"),
         InlineKeyboardButton("📊 Stats", callback_data="adm_stats")],
        [InlineKeyboardButton("🏦 Panel Balance", callback_data="adm_panel_bal"),
         InlineKeyboardButton("💾 DB Status", callback_data="adm_db")],
        [InlineKeyboardButton("🏠 হোম", callback_data="home")]
    ])

def margin_control_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("-5%", callback_data="mrg_add:-5"),
         InlineKeyboardButton("-1%", callback_data="mrg_add:-1"),
         InlineKeyboardButton("+1%", callback_data="mrg_add:1"),
         InlineKeyboardButton("+5%", callback_data="mrg_add:5")],
        [InlineKeyboardButton("25%", callback_data="mrg_set:25"),
         InlineKeyboardButton("30%", callback_data="mrg_set:30"),
         InlineKeyboardButton("35%", callback_data="mrg_set:35")],
        [InlineKeyboardButton("✏️ কাস্টম % দিন (যেমন 31, 35)", callback_data="mrg_custom")],
        [InlineKeyboardButton("⬅️ পেছনে", callback_data="admin_panel"),
         InlineKeyboardButton("🏠 হোম", callback_data="home")]
    ])

def counter_control_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("-100", callback_data="cnt_add:-100"),
         InlineKeyboardButton("-10", callback_data="cnt_add:-10"),
         InlineKeyboardButton("+10", callback_data="cnt_add:10"),
         InlineKeyboardButton("+100", callback_data="cnt_add:100")],
        [InlineKeyboardButton("✏️ কাস্টম সংখ্যা দিন", callback_data="cnt_custom"),
         InlineKeyboardButton("Reset (0)", callback_data="cnt_set:0")],
        [InlineKeyboardButton("⬅️ পেছনে", callback_data="admin_panel"),
         InlineKeyboardButton("🏠 হোম", callback_data="home")]
    ])

def fx_control_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("-5", callback_data="fx_add:-5"),
         InlineKeyboardButton("-1", callback_data="fx_add:-1"),
         InlineKeyboardButton("+1", callback_data="fx_add:1"),
         InlineKeyboardButton("+5", callback_data="fx_add:5")],
        [InlineKeyboardButton("✏️ কাস্টম USD->BDT দিন", callback_data="fx_custom")],
        [InlineKeyboardButton("⬅️ পেছনে", callback_data="admin_panel"),
         InlineKeyboardButton("🏠 হোম", callback_data="home")]
    ])

def back_home_kb(back_cb="home"):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ পেছনে", callback_data=back_cb),
         InlineKeyboardButton("🏠 হোম", callback_data="home")],
        [InlineKeyboardButton("💬 WhatsApp সাপোর্ট", url=SUPPORT_WHATSAPP)]
    ])

# --- Clean Chat Helpers ---
async def delete_msg_safe(context: ContextTypes.DEFAULT_TYPE, chat_id: int, msg_id: int):
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except Exception as e:
        print(f"[DELETE_FAIL] chat={chat_id} msg={msg_id}: {e}")

async def wipe_chat_clean(context: ContextTypes.DEFAULT_TYPE, chat_id: int, keep_msg_id: int | None = None):
    rows = cur.execute("SELECT message_id FROM chat_messages WHERE chat_id = ?", (chat_id,)).fetchall()
    for (mid,) in rows:
        if keep_msg_id is not None and mid == keep_msg_id:
            continue
        await delete_msg_safe(context, chat_id, mid)
    if keep_msg_id is None:
        cur.execute("DELETE FROM chat_messages WHERE chat_id = ?", (chat_id,))
    else:
        cur.execute("DELETE FROM chat_messages WHERE chat_id = ? AND message_id != ?", (chat_id, keep_msg_id))
    conn.commit()

async def show_clean_screen(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, kb: InlineKeyboardMarkup, full_wipe: bool = False):
    chat_id = update.effective_chat.id
    query = update.callback_query

    if full_wipe:
        await wipe_chat_clean(context, chat_id)
        sent = await context.bot.send_message(
            chat_id=chat_id, text=text, reply_markup=kb, parse_mode="Markdown", disable_web_page_preview=True
        )
        record_chat_msg(chat_id, sent.message_id)
        context.user_data["bot_msg_ids"] = [sent.message_id]
        return

    if query and query.message:
        await wipe_chat_clean(context, chat_id, keep_msg_id=query.message.message_id)
        try:
            await query.edit_message_text(
                text=text, reply_markup=kb, parse_mode="Markdown", disable_web_page_preview=True
            )
            record_chat_msg(chat_id, query.message.message_id)
            context.user_data["bot_msg_ids"] = [query.message.message_id]
            return
        except Exception:
            pass

    await wipe_chat_clean(context, chat_id)
    sent = await context.bot.send_message(
        chat_id=chat_id, text=text, reply_markup=kb, parse_mode="Markdown", disable_web_page_preview=True
    )
    record_chat_msg(chat_id, sent.message_id)
    context.user_data["bot_msg_ids"] = [sent.message_id]

async def send_notice_clean(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, reply_markup=None):
    await wipe_chat_clean(context, chat_id)
    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=reply_markup,
        parse_mode="Markdown",
        disable_web_page_preview=True
    )
    record_chat_msg(chat_id, sent.message_id)
    return sent

# --- Handlers ---
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.full_name)
    first_time = not is_welcomed(user.id)

    context.user_data.clear()
    chat_id = update.effective_chat.id
    await wipe_chat_clean(context, chat_id)
    if update.message:
        await delete_msg_safe(context, chat_id, update.message.message_id)

    if first_time:
        w = await context.bot.send_message(
            chat_id=chat_id,
            text=WELCOME_SMS,
            parse_mode="Markdown",
            disable_web_page_preview=True
        )
        record_chat_msg(chat_id, w.message_id)
        mark_welcomed(user.id)

    bal = get_balance(user.id)
    total_customers = get_total_customers()
    text = (
        f"👋 স্বাগতম, *{user.first_name}*!\n"
        f"👥 মোট গ্রাহক: *{total_customers} জন*\n"
        f"🆔 অ্যাকাউন্ট ID: `{user.id}`\n"
        f"💰 বর্তমান ব্যালেন্স: *৳{bal:.2f}*\n\n"
        f"শুধুমাত্র ওয়েবসাইট ভিজিট / ওয়েব ট্রাফিক সার্ভিস চালু আছে। নিচের বাটন থেকে অপশন বেছে নিন।"
    )
    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=text,
        reply_markup=main_menu_kb(user.id),
        parse_mode="Markdown",
        disable_web_page_preview=True
    )
    record_chat_msg(chat_id, sent.message_id)
    context.user_data["bot_msg_ids"] = [sent.message_id]

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user
    ensure_user(user.id, user.full_name)

    if data == "home":
        context.user_data.clear()
        await wipe_chat_clean(context, query.message.chat_id)
        bal = get_balance(user.id)
        total_customers = get_total_customers()
        text = (
            f"👋 স্বাগতম, *{user.first_name}*!\n"
            f"👥 মোট গ্রাহক: *{total_customers} জন*\n"
            f"🆔 অ্যাকাউন্ট ID: `{user.id}`\n"
            f"💰 বর্তমান ব্যালেন্স: *৳{bal:.2f}*\n\n"
            f"শুধুমাত্র ওয়েবসাইট ভিজিট / ওয়েব ট্রাফিক সার্ভিস চালু আছে। নিচের বাটন থেকে অপশন বেছে নিন।"
        )
        sent = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=text,
            reply_markup=main_menu_kb(user.id),
            parse_mode="Markdown",
            disable_web_page_preview=True
        )
        record_chat_msg(query.message.chat_id, sent.message_id)
        context.user_data["bot_msg_ids"] = [sent.message_id]
        return

    elif data == "rules":
        await show_clean_screen(update, context, RULES_TEXT, back_home_kb("home"))

    elif data == "account":
        bal = get_balance(user.id)
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("➕ ব্যালেন্স যোগ করুন", callback_data="deposit_methods")],
            [InlineKeyboardButton("⬅️ পেছনে", callback_data="home"),
             InlineKeyboardButton("🏠 হোম", callback_data="home")],
            [InlineKeyboardButton("💬 WhatsApp সাপোর্ট", url=SUPPORT_WHATSAPP)]
        ])
        text = (
            f"👤 *আপনার অ্যাকাউন্ট*\n\n"
            f"• নাম: {user.full_name}\n"
            f"• ID: `{user.id}`\n"
            f"• ব্যালেন্স: *৳{bal:.2f}*"
        )
        await show_clean_screen(update, context, text, kb)

    elif data == "deposit_methods":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📱 bKash (Personal)", callback_data="dep_method:bKash"),
             InlineKeyboardButton("📲 Nagad (Personal)", callback_data="dep_method:Nagad")],
            [InlineKeyboardButton("⬅️ পেছনে", callback_data="home"),
             InlineKeyboardButton("🏠 হোম", callback_data="home")]
        ])
        text = (
            f"💳 *ব্যালেন্স রিচার্জ / ডিপোজিট*\n\n"
            f"সর্বনিম্ন ডিপোজিট: *৳{MIN_DEPOSIT:.0f}*\n"
            f"কোন মাধ্যমে টাকা পাঠাতে চান তা নির্বাচন করুন:"
        )
        await show_clean_screen(update, context, text, kb)

    elif data.startswith("dep_method:"):
        method = data.split(":", 1)[1]
        context.user_data["flow"] = "dep_amount"
        context.user_data["dep_method"] = method
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("৳৫০", callback_data="dep_amt:50"),
             InlineKeyboardButton("৳১০০", callback_data="dep_amt:100"),
             InlineKeyboardButton("৳২০০", callback_data="dep_amt:200")],
            [InlineKeyboardButton("৳৫০০", callback_data="dep_amt:500"),
             InlineKeyboardButton("৳১০০০", callback_data="dep_amt:1000")],
            [InlineKeyboardButton("⬅️ পেছনে", callback_data="deposit_methods"),
             InlineKeyboardButton("🏠 হোম", callback_data="home")]
        ])
        text = (
            f"✅ মাধ্যম: *{method} Personal*\n"
            f"নম্বর: `{ADMIN_PAYMENT_NUMBER}`\n\n"
            f"কত টাকা পাঠাতে চান তা নিচের বাটন থেকে সিলেক্ট করুন (অথবা সংখ্যা লিখুন, সর্বনিম্ন ৳{MIN_DEPOSIT:.0f}):"
        )
        await show_clean_screen(update, context, text, kb)

    elif data.startswith("dep_amt:"):
        amount = float(data.split(":", 1)[1])
        method = context.user_data.get("dep_method", "bKash")
        context.user_data["flow"] = "dep_trx"
        context.user_data["dep_amount"] = amount
        text = (
            f"📤 *{method} Personal* এ *৳{amount:.0f}* Send Money করুন।\n"
            f"নম্বর: `{ADMIN_PAYMENT_NUMBER}`\n\n"
            f"টাকা পাঠানোর পর নিচে *Transaction ID (TrxID)* পাঠান।\n"
            f"⚠️ _ভুয়া TrxID দিলে অ্যাকাউন্ট ব্লক করা হবে।_"
        )
        await show_clean_screen(update, context, text, back_home_kb("deposit_methods"))

    elif data == "traffic_sources":
        try:
            raw_services = smm_api({"action": "services"})
            parsed = [p for s in raw_services if (p := parse_web_traffic_service(s)) is not None]
        except Exception as e:
            await show_clean_screen(update, context, f"❌ সার্ভিস লোড করা যায়নি: `{e}`", back_home_kb("home"))
            return

        if not parsed:
            await show_clean_screen(update, context, "❌ প্যানেলে কোনো ওয়েব ট্রাফিক সার্ভিস পাওয়া যায়নি।", back_home_kb("home"))
            return

        context.user_data["traffic_cache"] = parsed
        sources = sorted({p["source"] for p in parsed})
        context.user_data["sources_list"] = sources

        buttons = []
        for idx, src in enumerate(sources):
            icon = SOURCE_ICONS.get(src, "🌐")
            buttons.append([InlineKeyboardButton(f"{icon} {src}", callback_data=f"src_idx:{idx}")])
        buttons.append([InlineKeyboardButton("🏠 হোম", callback_data="home")])

        await show_clean_screen(
            update, context,
            "🚀 *ওয়েব ট্রাফিক সার্ভিস*\nওয়েবসাইটে কোন সোর্স থেকে ট্রাফিক নিতে চান তা নির্বাচন করুন:",
            InlineKeyboardMarkup(buttons)
        )

    elif data.startswith("src_idx:"):
        idx = int(data.split(":", 1)[1])
        sources = context.user_data.get("sources_list", [])
        parsed = context.user_data.get("traffic_cache", [])
        if idx >= len(sources):
            await show_clean_screen(update, context, "⚠️ সেশন মেয়াদোত্তীর্ণ। আবার শুরু করুন।", back_home_kb("home"))
            return
        selected_source = sources[idx]
        src_icon = SOURCE_ICONS.get(selected_source, "🌐")

        by_country = {}
        for item in parsed:
            if item["source"] == selected_source:
                c = item["country"]
                if c not in by_country or item["rate"] < by_country[c]["rate"]:
                    by_country[c] = item

        buttons = []
        for country, srv in by_country.items():
            flag = COUNTRY_FLAGS.get(country, "🏳️")
            label = f"{flag} {country} — ৳{srv['rate']:.2f}/1k"
            buttons.append([InlineKeyboardButton(label, callback_data=f"srv_pick:{srv['id']}")])
        buttons.append([InlineKeyboardButton("⬅️ পেছনে", callback_data="traffic_sources"),
                        InlineKeyboardButton("🏠 হোম", callback_data="home")])

        await show_clean_screen(
            update, context,
            f"{src_icon} সোর্স: *{selected_source}*\nকোন দেশের ট্রাফিক চান তা সিলেক্ট করুন:",
            InlineKeyboardMarkup(buttons)
        )

    elif data.startswith("srv_pick:"):
        srv_id = data.split(":", 1)[1]
        parsed = context.user_data.get("traffic_cache", [])
        srv = next((x for x in parsed if x["id"] == srv_id), None)
        if not srv:
            await show_clean_screen(update, context, "⚠️ সার্ভিস পাওয়া যায়নি। আবার চেষ্টা করুন।", back_home_kb("traffic_sources"))
            return

        srv["rate"] = get_live_service_rate(srv["id"], srv["rate"])
        src_icon = SOURCE_ICONS.get(srv["source"], "🌐")
        flag = COUNTRY_FLAGS.get(srv["country"], "🏳️")
        context.user_data["flow"] = "order_link"
        context.user_data["selected_srv"] = srv
        text = (
            f"📌 *সার্ভিস নির্বাচিত*\n"
            f"• সোর্স: {src_icon} {srv['source']}\n"
            f"• দেশ: {flag} {srv['country']}\n"
            f"• রেট: *৳{srv['rate']:.2f}* / 1000\n"
            f"• সর্বনিম্ন: `{srv['min']}` | সর্বোচ্চ: `{srv['max']}`\n\n"
            f"এখন আপনার ওয়েবসাইটের *Link* পাঠান (সম্ভব হলে শর্ট/ক্লিন লিংক দিন):"
        )
        await show_clean_screen(update, context, text, back_home_kb("traffic_sources"))

    elif data == "my_orders":
        cur.execute(
            "SELECT id, panel_order_id, service_name, quantity, charge, status FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 8",
            (user.id,)
        )
        rows = cur.fetchall()
        if not rows:
            await show_clean_screen(update, context, "📦 আপনার কোনো অর্ডার নেই।", back_home_kb("home"))
            return
        lines = ["📦 *আপনার সাম্প্রতিক অর্ডারসমূহ:*\n"]
        for oid, poid, sname, qty, charge, status in rows:
            lines.append(f"• #{oid} (Panel `{poid}`) — {sname[:24]} | Qty: {qty} | ৳{charge:.2f} | *{status}*")
        await show_clean_screen(update, context, "\n".join(lines), back_home_kb("home"))

    # --- Admin Only Panel ---
    elif data == "admin_panel":
        if not is_admin(user.id):
            await query.answer("শুধুমাত্র Admin ব্যবহার করতে পারবেন।", show_alert=True)
            return
        context.user_data.pop("flow", None)
        await show_clean_screen(update, context, "🛡️ *Admin Panel*\nনিচের বাটন থেকে অপশন বেছে নিন:", admin_panel_kb())

    elif data == "adm_margin":
        if not is_admin(user.id):
            return
        context.user_data.pop("flow", None)
        mrg = get_margin_percent()
        text = (
            f"📈 *Profit Margin Control*\n\n"
            f"• বর্তমান Margin: *{mrg:.2f}%* (`{get_margin_multiplier():.4f}x`)\n"
            f"• উদাহরণ: প্যানেলের ৳100 সার্ভিস বটে দেখাবে *৳{100 * get_margin_multiplier():.2f}*"
        )
        await show_clean_screen(update, context, text, margin_control_kb())

    elif data == "mrg_custom":
        if not is_admin(user.id):
            return
        context.user_data["flow"] = "admin_set_margin"
        await show_clean_screen(
            update, context,
            "✏️ *কাস্টম Profit Margin % দিন*\nযেমন `31`, `35`, `40`, বা `12.5` লিখুন:",
            margin_control_kb()
        )

    elif data.startswith("mrg_add:"):
        if not is_admin(user.id):
            return
        delta = float(data.split(":", 1)[1])
        set_margin_percent(get_margin_percent() + delta)
        mrg = get_margin_percent()
        text = (
            f"✅ Margin আপডেট হয়েছে!\n\n"
            f"• বর্তমান Margin: *{mrg:.2f}%* (`{get_margin_multiplier():.4f}x`)"
        )
        await show_clean_screen(update, context, text, margin_control_kb())

    elif data.startswith("mrg_set:"):
        if not is_admin(user.id):
            return
        val = float(data.split(":", 1)[1])
        set_margin_percent(val)
        mrg = get_margin_percent()
        text = (
            f"✅ Margin সেট হয়েছে!\n\n"
            f"• বর্তমান Margin: *{mrg:.2f}%* (`{get_margin_multiplier():.4f}x`)"
        )
        await show_clean_screen(update, context, text, margin_control_kb())

    elif data == "adm_fx":
        if not is_admin(user.id):
            return
        context.user_data.pop("flow", None)
        fx = get_usd_to_bdt()
        text = (
            f"💱 *USD -> BDT Rate Control*\n\n"
            f"• বর্তমান FX Rate: *৳{fx:.2f}* / USD\n"
            f"• Mode: `{PANEL_RATE_CURRENCY}`\n"
            f"• Margin: *{get_margin_percent():.2f}%*"
        )
        await show_clean_screen(update, context, text, fx_control_kb())

    elif data == "fx_custom":
        if not is_admin(user.id):
            return
        context.user_data["flow"] = "admin_set_fx"
        await show_clean_screen(
            update, context,
            "✏️ *কাস্টম USD -> BDT রেট দিন*\nনতুন রেট লিখুন (যেমন `96.5` বা `120`):",
            fx_control_kb()
        )

    elif data.startswith("fx_add:"):
        if not is_admin(user.id):
            return
        delta = float(data.split(":", 1)[1])
        new_fx = max(1.0, get_usd_to_bdt() + delta)
        set_usd_to_bdt(new_fx)
        text = (
            f"✅ FX Rate আপডেট হয়েছে!\n\n"
            f"• বর্তমান FX Rate: *৳{get_usd_to_bdt():.2f}* / USD\n"
            f"• Margin: *{get_margin_percent():.2f}%*"
        )
        await show_clean_screen(update, context, text, fx_control_kb())

    elif data == "adm_counter":
        if not is_admin(user.id):
            return
        context.user_data.pop("flow", None)
        text = (
            f"👥 *Home Counter Control*\n\n"
            f"• হোমে দেখাচ্ছে: *{get_total_customers()} জন*\n"
            f"• আসল ইউজার: `{get_real_customers()}`\n"
            f"• অ্যাডজাস্টমেন্ট: `{get_display_offset()}`"
        )
        await show_clean_screen(update, context, text, counter_control_kb())

    elif data == "cnt_custom":
        if not is_admin(user.id):
            return
        context.user_data["flow"] = "admin_set_offset"
        await show_clean_screen(
            update, context,
            "✏️ *কাস্টম অ্যাডজাস্টমেন্ট সংখ্যা দিন*\nহোমের কাউন্টারে যে অ্যাডজাস্টমেন্ট সংখ্যা বসাতে চান তা লিখুন (যেমন `1500` বা `0`):",
            counter_control_kb()
        )

    elif data.startswith("cnt_add:"):
        if not is_admin(user.id):
            return
        delta = int(data.split(":", 1)[1])
        set_display_offset(get_display_offset() + delta)
        text = (
            f"✅ আপডেট হয়েছে!\n\n"
            f"• হোমে দেখাচ্ছে: *{get_total_customers()} জন*\n"
            f"• আসল ইউজার: `{get_real_customers()}`\n"
            f"• অ্যাডজাস্টমেন্ট: `{get_display_offset()}`"
        )
        await show_clean_screen(update, context, text, counter_control_kb())

    elif data.startswith("cnt_set:"):
        if not is_admin(user.id):
            return
        val = int(data.split(":", 1)[1])
        set_display_offset(val)
        text = (
            f"✅ Reset হয়েছে!\n\n"
            f"• হোমে দেখাচ্ছে: *{get_total_customers()} জন*\n"
            f"• আসল ইউজার: `{get_real_customers()}`\n"
            f"• অ্যাডজাস্টমেন্ট: `{get_display_offset()}`"
        )
        await show_clean_screen(update, context, text, counter_control_kb())

    elif data == "adm_broadcast":
        if not is_admin(user.id):
            return
        context.user_data["flow"] = "admin_broadcast_msg"
        await show_clean_screen(
            update, context,
            "📢 *সবাইকে SMS / মেসেজ পাঠান*\nযে মেসেজটি সব ইউজারকে পাঠাতে চান তা এখন টাইপ করে পাঠান:",
            admin_panel_kb()
        )

    elif data == "adm_pending":
        if not is_admin(user.id):
            return
        cur.execute("SELECT id, user_id, method, amount, trx_id FROM deposits WHERE status = 'pending' ORDER BY id DESC LIMIT 10")
        rows = cur.fetchall()
        if not rows:
            await show_clean_screen(update, context, "✅ কোনো Pending ডিপোজিট নেই।", admin_panel_kb())
            return
        await wipe_chat_clean(context, query.message.chat_id)
        for dep_id, uid, method, amt, trx in rows:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Approve", callback_data=f"dep_approve:{dep_id}"),
                 InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject:{dep_id}")]
            ])
            m = await query.message.reply_text(
                f"⏳ *Pending #{dep_id}*\nUser: `{uid}` | {method} | *৳{amt:.2f}* | TrxID: `{trx}`",
                reply_markup=kb,
                parse_mode="Markdown"
            )
            record_chat_msg(query.message.chat_id, m.message_id)

    elif data == "adm_stats":
        if not is_admin(user.id):
            return
        real_users = get_real_customers()
        total_bal = cur.execute("SELECT COALESCE(SUM(balance), 0) FROM users").fetchone()[0]
        orders_cnt = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        approved_dep = cur.execute("SELECT COALESCE(SUM(amount), 0) FROM deposits WHERE status = 'approved'").fetchone()[0]
        text = (
            f"📊 *Bot Stats (Real)*\n\n"
            f"• আসল গ্রাহক: `{real_users}` (Adjustment: `{get_display_offset()}`)\n"
            f"• Margin: *{get_margin_percent():.2f}%*\n"
            f"• USD->BDT: `৳{get_usd_to_bdt():.2f}`\n"
            f"• ইউজারদের মোট ব্যালেন্স: *৳{total_bal:.2f}*\n"
            f"• Approved ডিপোজিট: *৳{approved_dep:.2f}*\n"
            f"• মোট অর্ডার: `{orders_cnt}`"
        )
        await show_clean_screen(update, context, text, admin_panel_kb())

    elif data == "adm_panel_bal":
        if not is_admin(user.id):
            return
        try:
            res = smm_api({"action": "balance"})
            bal = res.get("balance", "N/A")
            cur_code = res.get("currency", "")
            await show_clean_screen(update, context, f"🏦 *SMM Panel Balance:* `{bal} {cur_code}`", admin_panel_kb())
        except Exception as e:
            await show_clean_screen(update, context, f"❌ ব্যালেন্স আনা যায়নি: `{e}`", admin_panel_kb())

    elif data == "adm_db":
        if not is_admin(user.id):
            return
        exists = os.path.exists(DB_PATH)
        size_kb = (os.path.getsize(DB_PATH) / 1024) if exists else 0
        mode = "Railway Volume (/data)" if DB_PATH.startswith("/data/") else "Local Fallback"
        text = (
            f"💾 *Database Status*\n\n"
            f"• Path: `{DB_PATH}`\n"
            f"• Mode: *{mode}*\n"
            f"• Exists: `{exists}`\n"
            f"• Size: `{size_kb:.1f} KB`"
        )
        await show_clean_screen(update, context, text, admin_panel_kb())

    elif data.startswith("dep_approve:"):
        if not is_admin(user.id):
            return
        dep_id = int(data.split(":", 1)[1])
        cur.execute("SELECT user_id, amount, status FROM deposits WHERE id = ?", (dep_id,))
        row = cur.fetchone()
        if not row:
            await query.edit_message_text("❌ ডিপোজিট রেকর্ড পাওয়া যায়নি।")
            return
        target_uid, amount, status = row
        if status != "pending":
            await query.edit_message_text(f"⚠️ এটি ইতিমধ্যে `{status}` হয়েছে।", parse_mode="Markdown")
            return
        cur.execute("UPDATE deposits SET status = 'approved' WHERE id = ?", (dep_id,))
        conn.commit()
        change_balance(target_uid, amount)
        await query.edit_message_text(
            f"✅ Approved! Deposit #{dep_id} — User `{target_uid}` কে *৳{amount:.2f}* দেওয়া হয়েছে।",
            reply_markup=admin_panel_kb(),
            parse_mode="Markdown"
        )
        try:
            await send_notice_clean(
                context,
                target_uid,
                f"✅ আপনার *৳{amount:.2f}* ডিপোজিট অ্যাপ্রুভ হয়েছে! ব্যালেন্স যোগ করা হয়েছে।",
                main_menu_kb(target_uid)
            )
        except Exception:
            pass

    elif data.startswith("dep_reject:"):
        if not is_admin(user.id):
            return
        dep_id = int(data.split(":", 1)[1])
        cur.execute("SELECT user_id, amount, status FROM deposits WHERE id = ?", (dep_id,))
        row = cur.fetchone()
        if not row:
            return
        target_uid, amount, status = row
        if status != "pending":
            return
        cur.execute("UPDATE deposits SET status = 'rejected' WHERE id = ?", (dep_id,))
        conn.commit()
        await query.edit_message_text(
            f"❌ Rejected! Deposit #{dep_id} বাতিল করা হয়েছে।",
            reply_markup=admin_panel_kb()
        )
        try:
            await send_notice_clean(
                context,
                target_uid,
                f"❌ দুঃখিত, আপনার *৳{amount:.2f}* ডিপোজিট রিকোয়েস্ট বাতিল করা হয়েছে।",
                main_menu_kb(target_uid)
            )
        except Exception:
            pass

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.full_name)
    chat_id = update.effective_chat.id

    if update.message:
        record_chat_msg(chat_id, update.message.message_id)
        await delete_msg_safe(context, chat_id, update.message.message_id)

    text = (update.message.text or "").strip()
    flow = context.user_data.get("flow")

    if flow == "admin_set_margin" and is_admin(user.id):
        try:
            val = float(text.replace("%", "").strip())
            if val < 0:
                raise ValueError()
        except ValueError:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ সঠিক সংখ্যা লিখুন (যেমন `31`, `35`, বা `12.5`)।",
                reply_markup=margin_control_kb(),
                parse_mode="Markdown"
            )
            record_chat_msg(chat_id, m.message_id)
            return
        set_margin_percent(val)
        context.user_data.pop("flow", None)
        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ Margin আপডেট হয়েছে!\n• বর্তমান Margin: *{get_margin_percent():.2f}%* (`{get_margin_multiplier():.4f}x`)",
            reply_markup=margin_control_kb(),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    if flow == "admin_set_fx" and is_admin(user.id):
        try:
            val = float(text)
            if val <= 0:
                raise ValueError()
        except ValueError:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ সঠিক সংখ্যা লিখুন (যেমন `96.5` বা `120`)।",
                reply_markup=fx_control_kb(),
                parse_mode="Markdown"
            )
            record_chat_msg(chat_id, m.message_id)
            return
        set_usd_to_bdt(val)
        context.user_data.pop("flow", None)
        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ FX Rate আপডেট হয়েছে!\n• বর্তমান USD->BDT: *৳{get_usd_to_bdt():.2f}*",
            reply_markup=fx_control_kb(),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    if flow == "admin_set_offset" and is_admin(user.id):
        if not text.isdigit():
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ শুধু ধনাত্মক সংখ্যা লিখুন (যেমন `1500` বা `0`)।",
                reply_markup=counter_control_kb(),
                parse_mode="Markdown"
            )
            record_chat_msg(chat_id, m.message_id)
            return
        set_display_offset(int(text))
        context.user_data.pop("flow", None)
        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=f"✅ আপডেট হয়েছে!\n• হোমে দেখাচ্ছে: *{get_total_customers()} জন*\n• অ্যাডজাস্টমেন্ট: `{get_display_offset()}`",
            reply_markup=counter_control_kb(),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    if flow == "admin_broadcast_msg" and is_admin(user.id):
        context.user_data.pop("flow", None)
        await wipe_chat_clean(context, chat_id)
        user_ids = [r[0] for r in cur.execute("SELECT user_id FROM users").fetchall()]
        sent = 0
        failed = 0
        status_msg = await context.bot.send_message(
            chat_id=chat_id,
            text=f"📤 `{len(user_ids)}` জন গ্রাহককে মেসেজ পাঠানো হচ্ছে...",
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, status_msg.message_id)
        for uid in user_ids:
            try:
                await send_notice_clean(
                    context,
                    uid,
                    f"📢 *Admin Notice:*\n\n{text}",
                    main_menu_kb(uid)
                )
                sent += 1
                await asyncio.sleep(0.05)
            except Exception:
                failed += 1
        await status_msg.edit_text(
            f"✅ Broadcast সম্পন্ন!\n• সফল: `{sent}`\n• ব্যর্থ/ব্লকড: `{failed}`",
            reply_markup=admin_panel_kb(),
            parse_mode="Markdown"
        )
        return

    if flow == "dep_amount":
        try:
            amount = float(text)
            if amount < MIN_DEPOSIT:
                await wipe_chat_clean(context, chat_id)
                m = await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"⚠️ সর্বনিম্ন ডিপোজিট *৳{MIN_DEPOSIT:.0f}*।",
                    reply_markup=back_home_kb("deposit_methods"),
                    parse_mode="Markdown"
                )
                record_chat_msg(chat_id, m.message_id)
                return
        except ValueError:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ সঠিক টাকার পরিমাণ লিখুন।",
                reply_markup=back_home_kb("deposit_methods"),
                parse_mode="Markdown"
            )
            record_chat_msg(chat_id, m.message_id)
            return
        method = context.user_data.get("dep_method", "bKash")
        context.user_data["flow"] = "dep_trx"
        context.user_data["dep_amount"] = amount
        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"📤 *{method} Personal* এ *৳{amount:.0f}* Send Money করুন।\n"
                f"নম্বর: `{ADMIN_PAYMENT_NUMBER}`\n\n"
                f"টাকা পাঠানোর পর *TrxID* পাঠান।\n"
                f"⚠️ _ভুয়া TrxID দিলে অ্যাকাউন্ট ব্লক করা হবে।_"
            ),
            reply_markup=back_home_kb("deposit_methods"),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    if flow == "dep_trx":
        method = context.user_data.get("dep_method", "bKash")
        amount = float(context.user_data.get("dep_amount", MIN_DEPOSIT))
        cur.execute(
            "INSERT INTO deposits (user_id, method, amount, trx_id, status) VALUES (?, ?, ?, ?, 'pending')",
            (user.id, method, amount, text)
        )
        conn.commit()
        dep_id = cur.lastrowid
        context.user_data.clear()

        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=f"⏳ আপনার ডিপোজিট রিকোয়েস্ট (#{dep_id}) জমা হয়েছে। অ্যাডমিন চেক করে ব্যালেন্স যোগ করবেন।",
            reply_markup=main_menu_kb(user.id)
        )
        record_chat_msg(chat_id, m.message_id)

        admin_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Approve", callback_data=f"dep_approve:{dep_id}"),
             InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject:{dep_id}")]
        ])
        try:
            adm_msg = await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    f"🔔 *নতুন ডিপোজিট রিকোয়েস্ট #{dep_id}*\n"
                    f"• User: `{user.id}` ({user.full_name})\n"
                    f"• মাধ্যম: {method}\n"
                    f"• পরিমাণ: *৳{amount:.2f}*\n"
                    f"• TrxID: `{text}`"
                ),
                reply_markup=admin_kb,
                parse_mode="Markdown"
            )
            record_chat_msg(ADMIN_ID, adm_msg.message_id)
        except Exception:
            pass
        return

    if flow == "order_link":
        srv = context.user_data.get("selected_srv")
        if not srv:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ আবার শুরু করতে হোমে যান।",
                reply_markup=main_menu_kb(user.id)
            )
            record_chat_msg(chat_id, m.message_id)
            return
        context.user_data["order_link"] = text
        context.user_data["flow"] = "order_qty"
        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=f"🔢 কত Quantity চান? (Min: `{srv['min']}`, Max: `{srv['max']}`)",
            reply_markup=back_home_kb("traffic_sources"),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    if flow == "order_qty":
        srv = context.user_data.get("selected_srv")
        link = context.user_data.get("order_link")
        if not text.isdigit():
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text="⚠️ সঠিক সংখ্যা লিখুন।",
                reply_markup=back_home_kb("traffic_sources")
            )
            record_chat_msg(chat_id, m.message_id)
            return
        qty = int(text)
        if qty < srv["min"] or qty > srv["max"]:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text=f"⚠️ Quantity অবশ্যই `{srv['min']}` থেকে `{srv['max']}` এর মধ্যে হতে হবে।",
                reply_markup=back_home_kb("traffic_sources"),
                parse_mode="Markdown"
            )
            record_chat_msg(chat_id, m.message_id)
            return

        live_rate = get_live_service_rate(srv["id"], srv["rate"])
        charge = (qty / 1000.0) * live_rate
        bal = get_balance(user.id)
        if bal < charge:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ ব্যালেন্স যোগ করুন", callback_data="deposit_methods")],
                [InlineKeyboardButton("🏠 হোম", callback_data="home")]
            ])
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text=f"❌ ব্যালেন্স অপর্যাপ্ত!\nপ্রয়োজন: *৳{charge:.2f}*\nআপনার আছে: *৳{bal:.2f}*",
                reply_markup=kb,
                parse_mode="Markdown"
            )
            context.user_data.clear()
            record_chat_msg(chat_id, m.message_id)
            return

        try:
            res = smm_api({
                "action": "add",
                "service": srv["id"],
                "link": link,
                "quantity": qty
            })
            panel_oid = str(res.get("order", ""))
            if not panel_oid:
                raise RuntimeError("Panel order ID missing")
        except Exception as e:
            await wipe_chat_clean(context, chat_id)
            m = await context.bot.send_message(
                chat_id=chat_id,
                text=f"❌ অর্ডার প্লেস হয়নি: `{e}`",
                reply_markup=main_menu_kb(user.id),
                parse_mode="Markdown"
            )
            context.user_data.clear()
            record_chat_msg(chat_id, m.message_id)
            return

        change_balance(user.id, -charge)
        cur.execute(
            "INSERT INTO orders (user_id, panel_order_id, service_id, service_name, link, quantity, charge, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending')",
            (user.id, panel_oid, srv["id"], f"{srv['source']} - {srv['country']}", link, qty, charge)
        )
        conn.commit()
        context.user_data.clear()

        await wipe_chat_clean(context, chat_id)
        m = await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"✅ *অর্ডার সফল হয়েছে!*\n"
                f"• Panel Order ID: `{panel_oid}`\n"
                f"• সার্ভিস: {SOURCE_ICONS.get(srv['source'], '🌐')} {srv['source']} ({COUNTRY_FLAGS.get(srv['country'], '🏳️')} {srv['country']})\n"
                f"• Quantity: {qty}\n"
                f"• কেটে নেওয়া হয়েছে: *৳{charge:.2f}*"
            ),
            reply_markup=main_menu_kb(user.id),
            parse_mode="Markdown"
        )
        record_chat_msg(chat_id, m.message_id)
        return

    await wipe_chat_clean(context, chat_id)
    m = await context.bot.send_message(
        chat_id=chat_id,
        text="বাটন ব্যবহার করতে নিচের মেনু দেখুন:",
        reply_markup=main_menu_kb(user.id)
    )
    record_chat_msg(chat_id, m.message_id)

def main():
    if not BOT_TOKEN or not SMM_API_URL or not SMM_API_KEY:
        raise RuntimeError("Railway Variables-এ BOT_TOKEN, SMM_API_URL, এবং SMM_API_KEY সেট করুন।")

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
