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
MARGIN_MULTIPLIER = 1.30  # 30% margin
MIN_DEPOSIT = 50.0
SUPPORT_WHATSAPP = "https://wa.me/8801791110761"

# --- হোম স্ক্রিনে দেখানোর জন্য বেস সংখ্যা (পরে চাইলে কমিয়ে 0 করবেন) ---
CUSTOMER_DISPLAY_OFFSET = 1720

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
    balance REAL DEFAULT 0.0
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
conn.commit()

# --- Helper Functions ---
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID

def ensure_user(user_id: int, full_name: str = ""):
    cur.execute("INSERT OR IGNORE INTO users (user_id, full_name, balance) VALUES (?, ?, 0.0)", (user_id, full_name))
    if full_name:
        cur.execute("UPDATE users SET full_name = ? WHERE user_id = ?", (full_name, user_id))
    conn.commit()

def get_real_customers() -> int:
    row = cur.execute("SELECT COUNT(*) FROM users").fetchone()
    return int(row[0]) if row else 0

def get_total_customers() -> int:
    return get_real_customers() + CUSTOMER_DISPLAY_OFFSET

def get_balance(user_id: int) -> float:
    ensure_user(user_id)
    cur.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
    return float(cur.fetchone()[0])

def change_balance(user_id: int, delta: float):
    ensure_user(user_id)
    cur.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (delta, user_id))
    conn.commit()

def smm_api(payload: dict):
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

    include_keywords = [
        "website traffic", "web traffic", "site traffic", "organic traffic",
        "direct traffic", "referral traffic", "website visitors", "web visitors",
        "traffic"
    ]
    exclude_keywords = [
        "tiktok", "instagram", "youtube", "reels", "shorts", "followers",
        "likes", "comments", "subscribers", "story", "live", "discord",
        "telegram", "spotify", "soundcloud", "twitch", "snapchat", "pinterest"
    ]

    if not any(k in combined for k in include_keywords):
        return None
    if any(k in combined for k in exclude_keywords) and "from facebook" not in combined and "referral" not in combined:
        return None

    source_label = "Website Traffic"
    source_rules = [
        ("from facebook", "Traffic from Facebook"),
        ("facebook", "Traffic from Facebook"),
        ("google", "Traffic from Google"),
        ("bing", "Traffic from Bing"),
        ("yahoo", "Traffic from Yahoo"),
        ("twitter", "Traffic from X / Twitter"),
        ("x.com", "Traffic from X / Twitter"),
        ("linkedin", "Traffic from LinkedIn"),
        ("reddit", "Traffic from Reddit"),
        ("direct", "Direct Website Traffic"),
        ("referral", "Referral Website Traffic"),
        ("organic", "Organic Website Traffic"),
    ]
    for key, label in source_rules:
        if key in combined:
            source_label = label
            break

    countries = [
        "Worldwide", "USA", "United States", "UK", "United Kingdom", "Bangladesh",
        "India", "Canada", "Germany", "France", "Brazil", "Australia", "Pakistan",
        "Indonesia", "Turkey", "UAE", "Saudi Arabia", "Spain", "Italy", "Japan"
    ]
    country_label = "Worldwide"
    for c in countries:
        if re.search(rf"\b{re.escape(c.lower())}\b", combined):
            if c == "United States":
                country_label = "USA"
            elif c == "United Kingdom":
                country_label = "UK"
            else:
                country_label = c
            break

    try:
        raw_rate = float(service.get("rate", 0))
    except (TypeError, ValueError):
        return None

    if raw_rate <= 0:
        return None

    return {
        "id": str(service.get("service")),
        "raw_name": name,
        "source": source_label,
        "country": country_label,
        "rate": raw_rate * MARGIN_MULTIPLIER,
        "min": int(float(service.get("min", 10))),
        "max": int(float(service.get("max", 10000))),
    }

# --- Keyboards ---
def main_menu_kb(user_id: int):
    rows = [
        [InlineKeyboardButton("🌐 ওয়েব ট্রাফিক নিন", callback_data="traffic_sources")],
        [InlineKeyboardButton("💰 ব্যালেন্স ও অ্যাকাউন্ট", callback_data="account"),
         InlineKeyboardButton("➕ ব্যালেন্স যোগ করুন", callback_data="deposit_methods")],
        [InlineKeyboardButton("📦 আমার অর্ডার", callback_data="my_orders")],
        [InlineKeyboardButton("💬 WhatsApp সাপোর্ট (Abhishap Noctis)", url=SUPPORT_WHATSAPP)],
    ]
    if is_admin(user_id):
        rows.append([InlineKeyboardButton("🛡️ Admin Panel", callback_data="admin_panel")])
    return InlineKeyboardMarkup(rows)

def admin_panel_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 সবাইকে SMS পাঠান", callback_data="adm_broadcast"),
         InlineKeyboardButton("⏳ Pending Deposits", callback_data="adm_pending")],
        [InlineKeyboardButton("📊 Stats", callback_data="adm_stats"),
         InlineKeyboardButton("🏦 Panel Balance", callback_data="adm_panel_bal")],
        [InlineKeyboardButton("💾 DB Status", callback_data="adm_db")],
        [InlineKeyboardButton("⬅️ পেছনে", callback_data="home"),
         InlineKeyboardButton("🏠 হোম", callback_data="home")]
    ])

def back_home_kb(back_cb="home"):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ পেছনে", callback_data=back_cb),
         InlineKeyboardButton("🏠 হোম", callback_data="home")],
        [InlineKeyboardButton("💬 WhatsApp সাপোর্ট", url=SUPPORT_WHATSAPP)]
    ])

# --- Clean Screen Helper ---
async def show_screen(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, kb: InlineKeyboardMarkup):
    query = update.callback_query
    if query:
        try:
            await query.edit_message_text(
                text=text, reply_markup=kb, parse_mode="Markdown", disable_web_page_preview=True
            )
            return
        except Exception:
            pass
    target = update.effective_message
    if target:
        await target.reply_text(
            text=text, reply_markup=kb, parse_mode="Markdown", disable_web_page_preview=True
        )

# --- Handlers ---
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.full_name)
    context.user_data.clear()
    bal = get_balance(user.id)
    total_customers = get_total_customers()
    text = (
        f"👋 স্বাগতম, *{user.first_name}*!\n"
        f"👥 মোট গ্রাহক: *{total_customers} জন*\n"
        f"🆔 অ্যাকাউন্ট ID: `{user.id}`\n"
        f"💰 বর্তমান ব্যালেন্স: *৳{bal:.2f}*\n\n"
        f"শুধুমাত্র ওয়েবসাইট ভিজিট / ওয়েব ট্রাফিক সার্ভিস চালু আছে। নিচের বাটন থেকে অপশন বেছে নিন।"
    )
    await show_screen(update, context, text, main_menu_kb(user.id))

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user
    ensure_user(user.id, user.full_name)

    if data == "home":
        await start_cmd(update, context)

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
        await show_screen(update, context, text, kb)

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
        await show_screen(update, context, text, kb)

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
        await show_screen(update, context, text, kb)

    elif data.startswith("dep_amt:"):
        amount = float(data.split(":", 1)[1])
        method = context.user_data.get("dep_method", "bKash")
        context.user_data["flow"] = "dep_trx"
        context.user_data["dep_amount"] = amount
        text = (
            f"📤 *{method} Personal* এ *৳{amount:.0f}* Send Money করুন।\n"
            f"নম্বর: `{ADMIN_PAYMENT_NUMBER}`\n\n"
            f"টাকা পাঠানোর পর নিচে *Transaction ID (TrxID)* পাঠান।"
        )
        await show_screen(update, context, text, back_home_kb("deposit_methods"))

    elif data == "traffic_sources":
        try:
            raw_services = smm_api({"action": "services"})
            parsed = [p for s in raw_services if (p := parse_web_traffic_service(s)) is not None]
        except Exception as e:
            await show_screen(update, context, f"❌ সার্ভিস লোড করা যায়নি: `{e}`", back_home_kb("home"))
            return

        if not parsed:
            await show_screen(update, context, "❌ প্যানেলে কোনো ওয়েব ট্রাফিক সার্ভিস পাওয়া যায়নি।", back_home_kb("home"))
            return

        context.user_data["traffic_cache"] = parsed
        sources = sorted({p["source"] for p in parsed})
        context.user_data["sources_list"] = sources

        buttons = [[InlineKeyboardButton(f"🌐 {src}", callback_data=f"src_idx:{idx}")] for idx, src in enumerate(sources)]
        buttons.append([InlineKeyboardButton("🏠 হোম", callback_data="home")])

        await show_screen(
            update, context,
            "🚀 *ওয়েব ট্রাফিক সার্ভিস*\nওয়েবসাইটে কোন সোর্স থেকে ট্রাফিক নিতে চান তা নির্বাচন করুন:",
            InlineKeyboardMarkup(buttons)
        )

    elif data.startswith("src_idx:"):
        idx = int(data.split(":", 1)[1])
        sources = context.user_data.get("sources_list", [])
        parsed = context.user_data.get("traffic_cache", [])
        if idx >= len(sources):
            await show_screen(update, context, "⚠️ সেশন মেয়াদোত্তীর্ণ। আবার শুরু করুন।", back_home_kb("home"))
            return
        selected_source = sources[idx]

        by_country = {}
        for item in parsed:
            if item["source"] == selected_source:
                c = item["country"]
                if c not in by_country or item["rate"] < by_country[c]["rate"]:
                    by_country[c] = item

        buttons = []
        for country, srv in by_country.items():
            label = f"🏳️ {country} — ৳{srv['rate']:.2f}/1k"
            buttons.append([InlineKeyboardButton(label, callback_data=f"srv_pick:{srv['id']}")])
        buttons.append([InlineKeyboardButton("⬅️ পেছনে", callback_data="traffic_sources"),
                        InlineKeyboardButton("🏠 হোম", callback_data="home")])

        await show_screen(
            update, context,
            f"🌐 সোর্স: *{selected_source}*\nকোন দেশের ট্রাফিক চান তা সিলেক্ট করুন:",
            InlineKeyboardMarkup(buttons)
        )

    elif data.startswith("srv_pick:"):
        srv_id = data.split(":", 1)[1]
        parsed = context.user_data.get("traffic_cache", [])
        srv = next((x for x in parsed if x["id"] == srv_id), None)
        if not srv:
            await show_screen(update, context, "⚠️ সার্ভিস পাওয়া যায়নি। আবার চেষ্টা করুন।", back_home_kb("traffic_sources"))
            return

        context.user_data["flow"] = "order_link"
        context.user_data["selected_srv"] = srv
        text = (
            f"📌 *সার্ভিস নির্বাচিত*\n"
            f"• সোর্স: {srv['source']}\n"
            f"• দেশ: {srv['country']}\n"
            f"• রেট: *৳{srv['rate']:.2f}* / 1000\n"
            f"• সর্বনিম্ন: `{srv['min']}` | সর্বোচ্চ: `{srv['max']}`\n\n"
            f"এখন আপনার ওয়েবসাইটের *Link* পাঠান:"
        )
        await show_screen(update, context, text, back_home_kb("traffic_sources"))

    elif data == "my_orders":
        cur.execute(
            "SELECT id, panel_order_id, service_name, quantity, charge, status FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 8",
            (user.id,)
        )
        rows = cur.fetchall()
        if not rows:
            await show_screen(update, context, "📦 আপনার কোনো অর্ডার নেই।", back_home_kb("home"))
            return
        lines = ["📦 *আপনার সাম্প্রতিক অর্ডারসমূহ:*\n"]
        for oid, poid, sname, qty, charge, status in rows:
            lines.append(f"• #{oid} (Panel `{poid}`) — {sname[:24]} | Qty: {qty} | ৳{charge:.2f} | *{status}*")
        await show_screen(update, context, "\n".join(lines), back_home_kb("home"))

    # --- Admin Only Panel ---
    elif data == "admin_panel":
        if not is_admin(user.id):
            await query.answer("শুধুমাত্র Admin ব্যবহার করতে পারবেন।", show_alert=True)
            return
        context.user_data.pop("flow", None)
        await show_screen(update, context, "🛡️ *Admin Panel*\nনিচের বাটন থেকে অপশন বেছে নিন:", admin_panel_kb())

    elif data == "adm_broadcast":
        if not is_admin(user.id):
            return
        context.user_data["flow"] = "admin_broadcast_msg"
        await show_screen(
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
            await show_screen(update, context, "✅ কোনো Pending ডিপোজিট নেই।", admin_panel_kb())
            return
        for dep_id, uid, method, amt, trx in rows:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Approve", callback_data=f"dep_approve:{dep_id}"),
                 InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject:{dep_id}")]
            ])
            await query.message.reply_text(
                f"⏳ *Pending #{dep_id}*\nUser: `{uid}` | {method} | *৳{amt:.2f}* | TrxID: `{trx}`",
                reply_markup=kb,
                parse_mode="Markdown"
            )

    elif data == "adm_stats":
        if not is_admin(user.id):
            return
        real_users = get_real_customers()
        total_bal = cur.execute("SELECT COALESCE(SUM(balance), 0) FROM users").fetchone()[0]
        orders_cnt = cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        approved_dep = cur.execute("SELECT COALESCE(SUM(amount), 0) FROM deposits WHERE status = 'approved'").fetchone()[0]
        text = (
            f"📊 *Bot Stats (Real)*\n\n"
            f"• আসল গ্রাহক: `{real_users}` (Home Display Offset: `+{CUSTOMER_DISPLAY_OFFSET}`)\n"
            f"• ইউজারদের মোট ব্যালেন্স: *৳{total_bal:.2f}*\n"
            f"• Approved ডিপোজিট: *৳{approved_dep:.2f}*\n"
            f"• মোট অর্ডার: `{orders_cnt}`"
        )
        await show_screen(update, context, text, admin_panel_kb())

    elif data == "adm_panel_bal":
        if not is_admin(user.id):
            return
        try:
            res = smm_api({"action": "balance"})
            bal = res.get("balance", "N/A")
            cur_code = res.get("currency", "")
            await show_screen(update, context, f"🏦 *SMM Panel Balance:* `{bal} {cur_code}`", admin_panel_kb())
        except Exception as e:
            await show_screen(update, context, f"❌ ব্যালেন্স আনা যায়নি: `{e}`", admin_panel_kb())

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
        await show_screen(update, context, text, admin_panel_kb())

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
        await query.edit_message_text(f"✅ Approved! Deposit #{dep_id} — User `{target_uid}` কে *৳{amount:.2f}* দেওয়া হয়েছে।", parse_mode="Markdown")
        try:
            await context.bot.send_message(
                chat_id=target_uid,
                text=f"✅ আপনার *৳{amount:.2f}* ডিপোজিট অ্যাপ্রুভ হয়েছে! ব্যালেন্স যোগ করা হয়েছে।",
                parse_mode="Markdown"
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
        await query.edit_message_text(f"❌ Rejected! Deposit #{dep_id} বাতিল করা হয়েছে।")
        try:
            await context.bot.send_message(
                chat_id=target_uid,
                text=f"❌ দুঃখিত, আপনার *৳{amount:.2f}* ডিপোজিট রিকোয়েস্ট বাতিল করা হয়েছে।",
                parse_mode="Markdown"
            )
        except Exception:
            pass

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.full_name)
    text = (update.message.text or "").strip()
    flow = context.user_data.get("flow")

    if flow == "admin_broadcast_msg" and is_admin(user.id):
        context.user_data.pop("flow", None)
        user_ids = [r[0] for r in cur.execute("SELECT user_id FROM users").fetchall()]
        sent = 0
        failed = 0
        status_msg = await update.message.reply_text(f"📤 `{len(user_ids)}` জন গ্রাহককে মেসেজ পাঠানো হচ্ছে...", parse_mode="Markdown")
        for uid in user_ids:
            try:
                await context.bot.send_message(
                    chat_id=uid,
                    text=f"📢 *Admin Notice:*\n\n{text}",
                    parse_mode="Markdown",
                    disable_web_page_preview=True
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
                await update.message.reply_text(f"⚠️ সর্বনিম্ন ডিপোজিট *৳{MIN_DEPOSIT:.0f}*।", parse_mode="Markdown")
                return
        except ValueError:
            await update.message.reply_text("⚠️ সঠিক টাকার পরিমাণ লিখুন।")
            return
        method = context.user_data.get("dep_method", "bKash")
        context.user_data["flow"] = "dep_trx"
        context.user_data["dep_amount"] = amount
        await update.message.reply_text(
            f"📤 *{method} Personal* এ *৳{amount:.0f}* Send Money করুন।\n"
            f"নম্বর: `{ADMIN_PAYMENT_NUMBER}`\n\n"
            f"টাকা পাঠানোর পর *TrxID* পাঠান।",
            parse_mode="Markdown"
        )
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

        await update.message.reply_text(
            f"⏳ আপনার ডিপোজিট রিকোয়েস্ট (#{dep_id}) জমা হয়েছে। অ্যাডমিন চেক করে ব্যালেন্স যোগ করবেন।",
            reply_markup=main_menu_kb(user.id)
        )

        admin_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Approve", callback_data=f"dep_approve:{dep_id}"),
             InlineKeyboardButton("❌ Reject", callback_data=f"dep_reject:{dep_id}")]
        ])
        try:
            await context.bot.send_message(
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
        except Exception:
            pass
        return

    if flow == "order_link":
        srv = context.user_data.get("selected_srv")
        if not srv:
            await update.message.reply_text("⚠️ আবার শুরু করতে হোমে যান।", reply_markup=main_menu_kb(user.id))
            return
        context.user_data["order_link"] = text
        context.user_data["flow"] = "order_qty"
        await update.message.reply_text(
            f"🔢 কত Quantity চান? (Min: `{srv['min']}`, Max: `{srv['max']}`)",
            parse_mode="Markdown"
        )
        return

    if flow == "order_qty":
        srv = context.user_data.get("selected_srv")
        link = context.user_data.get("order_link")
        if not text.isdigit():
            await update.message.reply_text("⚠️ সঠিক সংখ্যা লিখুন।")
            return
        qty = int(text)
        if qty < srv["min"] or qty > srv["max"]:
            await update.message.reply_text(f"⚠️ Quantity অবশ্যই `{srv['min']}` থেকে `{srv['max']}` এর মধ্যে হতে হবে।", parse_mode="Markdown")
            return

        charge = (qty / 1000.0) * srv["rate"]
        bal = get_balance(user.id)
        if bal < charge:
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ ব্যালেন্স যোগ করুন", callback_data="deposit_methods")],
                [InlineKeyboardButton("🏠 হোম", callback_data="home")]
            ])
            await update.message.reply_text(
                f"❌ ব্যালেন্স অপর্যাপ্ত!\nপ্রয়োজন: *৳{charge:.2f}*\nআপনার আছে: *৳{bal:.2f}*",
                reply_markup=kb,
                parse_mode="Markdown"
            )
            context.user_data.clear()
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
            await update.message.reply_text(f"❌ অর্ডার প্লেস হয়নি: `{e}`", reply_markup=main_menu_kb(user.id), parse_mode="Markdown")
            context.user_data.clear()
            return

        change_balance(user.id, -charge)
        cur.execute(
            "INSERT INTO orders (user_id, panel_order_id, service_id, service_name, link, quantity, charge, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending')",
            (user.id, panel_oid, srv["id"], f"{srv['source']} - {srv['country']}", link, qty, charge)
        )
        conn.commit()
        context.user_data.clear()

        await update.message.reply_text(
            f"✅ *অর্ডার সফল হয়েছে!*\n"
            f"• Panel Order ID: `{panel_oid}`\n"
            f"• সার্ভিস: {srv['source']} ({srv['country']})\n"
            f"• Quantity: {qty}\n"
            f"• কেটে নেওয়া হয়েছে: *৳{charge:.2f}*",
            reply_markup=main_menu_kb(user.id),
            parse_mode="Markdown"
        )
        return

    await update.message.reply_text("বাটন ব্যবহার করতে নিচের মেনু দেখুন:", reply_markup=main_menu_kb(user.id))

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
