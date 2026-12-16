import asyncio
import os
import re
import uuid
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)
from telegram.request import HTTPXRequest

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

(
    CONFIRM_START,
    WAIT_VIDEO,
    WAIT_PHOTO,
    WAIT_TEXT,
    WAIT_SHAPE,
    WAIT_POS,
    WAIT_LOOK,
    WAIT_AUDIO,
    WAIT_BGM,
    WAIT_QUALITY,
    WAIT_THUMB_CHOICE,
) = range(11)

TEMP_DIR = "temp_media"
os.makedirs(TEMP_DIR, exist_ok=True)

BOT_TOKEN = os.getenv("BOT_TOKEN")
TIMEOUT_SECONDS = 300.0
MAX_VIDEO_BYTES = 50 * 1024 * 1024

URL_REGEX = re.compile(r"https?://[^\s]+", re.IGNORECASE)


def extract_error_reason(stderr_text: str) -> str:
    if not stderr_text:
        return "FFmpeg কোনো বিস্তারিত এরর আউটপুট দেয়নি।"

    lines = [ln.strip() for ln in stderr_text.splitlines() if ln.strip()]
    priority_keywords = [
        "error",
        "invalid",
        "no such file",
        "not found",
        "permission denied",
        "conversion failed",
        "unrecognized",
        "impossible to convert",
        "filter",
        "codec",
    ]
    matched = [ln for ln in lines if any(k in ln.lower() for k in priority_keywords)]
    target_lines = matched[-3:] if matched else lines[-3:]
    reason = "\n".join(target_lines)
    return reason[:600] if len(reason) > 600 else reason


def sanitize_text(text: str) -> str:
    return (
        text.replace(":", " ")
        .replace("'", "")
        .replace('"', "")
        .replace("\\", "")
        .replace("%", "")
    )


def build_progress_bar(percent: int) -> str:
    percent = max(0, min(100, percent))
    filled = round(percent / 10)
    empty = 10 - filled
    return "█" * filled + "░" * empty


def track_msg(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int):
    tracked = context.user_data.setdefault("tracked_messages", [])
    entry = (chat_id, message_id)
    if entry not in tracked:
        tracked.append(entry)


async def cleanup_paths(paths):
    for path in paths:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass


async def clear_previous_work(update: Update, context: ContextTypes.DEFAULT_TYPE):
    old_paths = [
        context.user_data.get("video_path"),
        context.user_data.get("photo_path"),
        context.user_data.get("thumb_source_video"),
        context.user_data.get("thumb_photo_path"),
    ]
    await cleanup_paths(old_paths)

    tracked = context.user_data.get("tracked_messages", [])
    current_msg_id = None
    if update.callback_query and update.callback_query.message:
        current_msg_id = update.callback_query.message.message_id
    elif update.message:
        current_msg_id = update.message.message_id

    for chat_id, msg_id in tracked:
        if msg_id == current_msg_id:
            continue
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass

    context.user_data.clear()
    context.user_data["tracked_messages"] = []


def get_home_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")]]
    )


def get_banner_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📌 Subscribe", callback_data="txt_Subscribe"),
                InlineKeyboardButton("🔔 Subscribe Now", callback_data="txt_Subscribe Now"),
            ],
            [
                InlineKeyboardButton("➕ Follow", callback_data="txt_Follow"),
                InlineKeyboardButton("✨ Follow Me", callback_data="txt_Follow Me"),
            ],
            [
                InlineKeyboardButton("🔗 Link in Bio", callback_data="txt_Link in Bio"),
                InlineKeyboardButton("👍 Like & Share", callback_data="txt_Like & Share"),
            ],
            [
                InlineKeyboardButton("▶️ Watch Full", callback_data="txt_Watch Full"),
                InlineKeyboardButton("💬 Comment Below", callback_data="txt_Comment Below"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_shape_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚪ Circle + Yellow", callback_data="shp_circle_yellow"),
                InlineKeyboardButton("🔵 Circle + Cyan", callback_data="shp_circle_cyan"),
            ],
            [
                InlineKeyboardButton("🟥 Frame + Red", callback_data="shp_box_red"),
                InlineKeyboardButton("🟨 Frame + Gold", callback_data="shp_box_gold"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_pos_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("↖️ ওপরে বামে", callback_data="pos_top_left"),
                InlineKeyboardButton("↗️ ওপরে ডানে", callback_data="pos_top_right"),
            ],
            [
                InlineKeyboardButton("↙️ নিচে বামে", callback_data="pos_bottom_left"),
                InlineKeyboardButton("↘️ নিচে ডানে", callback_data="pos_bottom_right"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_look_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🌈 Reels Pop + Pan", callback_data="look_vibrant"),
                InlineKeyboardButton("🎬 Cinematic + Zoom", callback_data="look_cinematic"),
            ],
            [
                InlineKeyboardButton("✨ Warm Retro + Intro", callback_data="look_clean"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_audio_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ Slightly Faster", callback_data="aud_faster"),
                InlineKeyboardButton("🎙 Normal", callback_data="aud_normal"),
            ],
            [
                InlineKeyboardButton("🔊 Deep & Crisp", callback_data="aud_deep"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_bgm_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎵 হালকা Ambient BGM", callback_data="bgm_on"),
                InlineKeyboardButton("🔇 শুধু মূল অডিও", callback_data="bgm_off"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_quality_buttons():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🚀 Fast (720p)", callback_data="qual_fast"),
                InlineKeyboardButton("💎 High Quality", callback_data="qual_hq"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_thumbnail_choice_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔥 VIRAL (2 Styles)", callback_data="thumb_VIRAL"),
                InlineKeyboardButton("⚡ MUST WATCH (2 Styles)", callback_data="thumb_MUST WATCH"),
            ],
            [
                InlineKeyboardButton("🎬 PART 1 (2 Styles)", callback_data="thumb_PART 1"),
                InlineKeyboardButton("❌ থাম্বনেল লাগবে না", callback_data="thumb_no"),
            ],
            [InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart")],
        ]
    )


def get_font_clause() -> str:
    if os.path.exists("font.ttf") and os.path.getsize("font.ttf") > 0:
        return ":fontfile=font.ttf"
    for fallback_font in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]:
        if os.path.exists(fallback_font):
            return f":fontfile={fallback_font}"
    return ""


def get_overlay_xy(pos: str, margin: int = 22) -> tuple[str, str]:
    mapping = {
        "top_left": (f"{margin}", f"90+{margin}"),
        "top_right": (f"W-w-{margin}", f"90+{margin}"),
        "bottom_left": (f"{margin}", f"H-h-{margin}"),
        "bottom_right": (f"W-w-{margin}", f"H-h-{margin}"),
    }
    return mapping.get(pos, (f"W-w-{margin}", f"H-h-{margin}"))


def get_thumb_overlay_xy(pos: str, margin: int = 28) -> tuple[str, str]:
    mapping = {
        "top_left": (f"{margin}", f"110+{margin}"),
        "top_right": (f"W-w-{margin}", f"110+{margin}"),
        "bottom_left": (f"{margin}", f"H-h-{margin}"),
        "bottom_right": (f"W-w-{margin}", f"H-h-{margin}"),
    }
    return mapping.get(pos, (f"W-w-{margin}", f"H-h-{margin}"))


def _download_link_sync(url: str, base_out_path: str) -> tuple[bool, str, str]:
    """yt-dlp ব্যবহার করে TikTok/FB/YouTube লিংক থেকে ভিডিও ডাউনলোড করে।"""
    if yt_dlp is None:
        return False, "", "সার্ভারে yt-dlp ইনস্টল করা নেই।"

    ydl_opts = {
        "outtmpl": f"{base_out_path}.%(ext)s",
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": MAX_VIDEO_BYTES,
        "socket_timeout": 30,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                return False, "", "লিংক থেকে ভিডিও তথ্য পাওয়া যায়নি।"

            expected_mp4 = f"{base_out_path}.mp4"
            if os.path.exists(expected_mp4):
                final_path = expected_mp4
            else:
                ext = info.get("ext", "mp4")
                candidate = f"{base_out_path}.{ext}"
                if os.path.exists(candidate):
                    final_path = candidate
                else:
                    matches = [
                        os.path.join(TEMP_DIR, f)
                        for f in os.listdir(TEMP_DIR)
                        if f.startswith(os.path.basename(base_out_path))
                    ]
                    if not matches:
                        return False, "", "ডাউনলোড করা ফাইল সংরক্ষণ করা যায়নি।"
                    final_path = matches[0]

            if os.path.getsize(final_path) > MAX_VIDEO_BYTES:
                try:
                    os.remove(final_path)
                except Exception:
                    pass
                return False, "", "ডাউনলোড হওয়া ভিডিওটি ৫০MB-এর বেশি।"

            return True, final_path, ""
    except Exception as e:
        err_str = str(e).splitlines()[0] if str(e) else "লিংক ডাউনলোড ব্যর্থ হয়েছে।"
        return False, "", err_str[:220]


async def download_video_from_link(url: str, job_id: str) -> tuple[bool, str, str]:
    base_path = os.path.join(TEMP_DIR, f"{job_id}_link")
    loop = asyncio.get_running_loop()
    try:
        ok, downloaded_path, err_reason = await asyncio.wait_for(
            loop.run_in_executor(None, _download_link_sync, url, base_path),
            timeout=150.0,
        )
        if not ok:
            for fname in os.listdir(TEMP_DIR):
                if fname.startswith(f"{job_id}_link"):
                    await cleanup_paths([os.path.join(TEMP_DIR, fname)])
            return False, "", err_reason

        target_mp4 = os.path.join(TEMP_DIR, f"{job_id}_input.mp4")
        if downloaded_path != target_mp4:
            os.replace(downloaded_path, target_mp4)
        return True, target_mp4, ""
    except asyncio.TimeoutError:
        for fname in os.listdir(TEMP_DIR):
            if fname.startswith(f"{job_id}_link"):
                await cleanup_paths([os.path.join(TEMP_DIR, fname)])
        return False, "", "লিংক ডাউনলোড করতে অতিরিক্ত সময় লেগেছে।"
    except Exception as e:
        return False, "", str(e)[:200]


async def get_video_duration(video_path: str) -> float:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
        val = stdout.decode(errors="ignore").strip()
        return float(val) if val else 0.0
    except Exception:
        return 0.0


async def has_audio_stream(video_path: str) -> tuple[bool, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            video_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            return False, extract_error_reason(stderr.decode(errors="ignore"))
        return bool(stdout.decode(errors="ignore").strip()), ""
    except FileNotFoundError:
        return False, "সার্ভারে ffprobe ইনস্টল করা নেই।"
    except Exception as e:
        return False, f"ffprobe চেক ব্যর্থ: {e}"


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await clear_previous_work(update, context)
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("✅ Yes", callback_data="start_yes")]]
    )
    text = "আপনি কি কাজ শুরু করতে চান?"

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        msg = await query.edit_message_text(text, reply_markup=keyboard)
        if msg:
            track_msg(context, msg.chat_id, msg.message_id)
    elif update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)
        msg = await update.message.reply_text(text, reply_markup=keyboard)
        if msg:
            track_msg(context, msg.chat_id, msg.message_id)

    return CONFIRM_START


async def confirm_yes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat_id
    tracked = context.user_data.get("tracked_messages", [])
    for c_id, m_id in tracked:
        if m_id != query.message.message_id:
            try:
                await context.bot.delete_message(chat_id=c_id, message_id=m_id)
            except Exception:
                pass
    context.user_data["tracked_messages"] = [(chat_id, query.message.message_id)]

    msg = await query.edit_message_text(
        "🎬 দারুণ! গ্যালারি থেকে **ভিডিওটি** পাঠান অথবা **TikTok / Facebook / YouTube**-এর লিংক দিন:",
        parse_mode="Markdown",
        reply_markup=get_home_keyboard(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_VIDEO


async def receive_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)

    video = update.message.video or update.message.document

    # ১) গ্যালারি/ফাইল থেকে ভিডিও এলে
    if video:
        if video.file_size and video.file_size > MAX_VIDEO_BYTES:
            err_msg = await update.message.reply_text(
                "⚠️ ভিডিওটি ৫০MB-এর বেশি। দয়া করে ছোট সাইজের ভিডিও দিন।",
                reply_markup=get_home_keyboard(),
            )
            if err_msg:
                track_msg(context, err_msg.chat_id, err_msg.message_id)
            return WAIT_VIDEO

        msg = await update.message.reply_text("⏳ ভিডিও ডাউনলোড হচ্ছে...")
        if msg:
            track_msg(context, msg.chat_id, msg.message_id)

        job_id = str(uuid.uuid4())[:8]
        video_path = os.path.join(TEMP_DIR, f"{job_id}_input.mp4")

        try:
            file = await context.bot.get_file(video.file_id)
            await file.download_to_drive(video_path)
        except Exception as e:
            await cleanup_paths([video_path])
            await msg.edit_text(
                f"❌ ভিডিও ডাউনলোড করতে সমস্যা হয়েছে:\n`{str(e)[:250]}`",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
            return ConversationHandler.END

        context.user_data["job_id"] = job_id
        context.user_data["video_path"] = video_path
        context.user_data["from_link"] = False

        await msg.edit_text(
            "✅ ভিডিও পাওয়া গেছে!\n\n📸 এবার আপনার **ছবিটি (Photo)** পাঠান:",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )
        return WAIT_PHOTO

    # ২) টেক্সটে TikTok/FB/YouTube লিংক এলে
    if update.message.text and not update.message.text.startswith("/"):
        match = URL_REGEX.search(update.message.text.strip())
        if match:
            url = match.group(0)
            msg = await update.message.reply_text(
                "🌐 লিংক থেকে ভিডিও (ওয়াটারমার্কমুক্ত ভার্সন) ডাউনলোড হচ্ছে... একটু অপেক্ষা করুন।"
            )
            if msg:
                track_msg(context, msg.chat_id, msg.message_id)

            job_id = str(uuid.uuid4())[:8]
            ok, downloaded_path, dl_err = await download_video_from_link(url, job_id)
            if not ok:
                await msg.edit_text(
                    f"⚠️ লিংক থেকে ভিডিও ডাউনলোড করা যাচ্ছে না!\n"
                    f"📌 কারণ: `{dl_err}`\n\n"
                    f"📱 দয়া করে **গ্যালারি থেকে ভিডিওটি** পাঠান:",
                    parse_mode="Markdown",
                    reply_markup=get_home_keyboard(),
                )
                return WAIT_VIDEO

            context.user_data["job_id"] = job_id
            context.user_data["video_path"] = downloaded_path
            context.user_data["from_link"] = True

            await msg.edit_text(
                "✅ লিংক থেকে ভিডিও ডাউনলোড হয়েছে!\n\n📸 এবার আপনার **ছবিটি (Photo)** পাঠান:",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
            return WAIT_PHOTO

    err_msg = await update.message.reply_text(
        "⚠️ দয়া করে গ্যালারি থেকে একটি ভিডিও পাঠান অথবা TikTok / Facebook / YouTube-এর লিংক দিন।",
        reply_markup=get_home_keyboard(),
    )
    if err_msg:
        track_msg(context, err_msg.chat_id, err_msg.message_id)
    return WAIT_VIDEO


async def receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)

    if not update.message.photo:
        err_msg = await update.message.reply_text(
            "⚠️ দয়া করে একটি ছবি (Photo) পাঠান।", reply_markup=get_home_keyboard()
        )
        if err_msg:
            track_msg(context, err_msg.chat_id, err_msg.message_id)
        return WAIT_PHOTO

    msg = await update.message.reply_text("⏳ ছবি ডাউনলোড হচ্ছে...")
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)

    job_id = context.user_data["job_id"]
    photo_path = os.path.join(TEMP_DIR, f"{job_id}_photo.jpg")

    try:
        photo = update.message.photo[-1]
        file = await context.bot.get_file(photo.file_id)
        await file.download_to_drive(photo_path)
    except Exception as e:
        await cleanup_paths([photo_path])
        await msg.edit_text(
            f"❌ ছবি ডাউনলোড করতে সমস্যা হয়েছে:\n`{str(e)[:250]}`",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )
        return ConversationHandler.END

    context.user_data["photo_path"] = photo_path

    await msg.edit_text(
        "✍️ ওপরের কালো ব্যানারে কোন লেখা দেবেন?",
        reply_markup=get_banner_buttons(),
    )
    return WAIT_TEXT


async def receive_text_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["banner_text"] = query.data.replace("txt_", "")
    msg = await query.edit_message_text(
        "🖼 ছবি কোন শেপ ও বর্ডার স্টাইলে বসাবেন?",
        reply_markup=get_shape_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_SHAPE


async def receive_shape_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["photo_style"] = query.data.replace("shp_", "")
    msg = await query.edit_message_text(
        "📍 ছবিটি ভিডিওর কোন কোণে বসাবেন?",
        reply_markup=get_pos_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_POS


async def receive_pos_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["photo_pos"] = query.data.replace("pos_", "")
    msg = await query.edit_message_text(
        "🎨 ভিজ্যুয়াল লুক ও অ্যাকশন/মুভমেন্ট কেমন চান?",
        reply_markup=get_look_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_LOOK


async def receive_look_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["video_look"] = query.data.replace("look_", "")
    msg = await query.edit_message_text(
        "🎧 অডিওর প্রিসেট কোনটি নেবেন?",
        reply_markup=get_audio_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_AUDIO


async def receive_audio_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["audio_preset"] = query.data.replace("aud_", "")
    msg = await query.edit_message_text(
        "🎶 ব্যাকগ্রাউন্ডে হালকা সাউন্ড মিক্স করবেন?",
        reply_markup=get_bgm_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_BGM


async def receive_bgm_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["bgm_mode"] = query.data.replace("bgm_", "")
    msg = await query.edit_message_text(
        "⚙️ রেন্ডার কোয়ালিটি ও স্পিড কোনটি নেবেন?",
        reply_markup=get_quality_buttons(),
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return WAIT_QUALITY


async def receive_quality_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    context.user_data["quality_mode"] = query.data.replace("qual_", "")
    msg = await query.edit_message_text("🚀 সব সেটিংস সেট হয়েছে! কাজ শুরু হচ্ছে...")
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return await process_video_task(query.message, context)


def build_avatar_filter(style: str) -> str:
    if style in ("circle_yellow", "circle_cyan"):
        if style == "circle_yellow":
            r_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),255,0)"
            g_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),220,0)"
            b_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),0,0)"
        else:
            r_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),0,0)"
            g_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),255,0)"
            b_expr = "if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),255,0)"

        return (
            f"[1:v]scale=320:320:force_original_aspect_ratio=increase,crop=320:320,"
            f"zoompan=z='1+0.08*sin(2*PI*on/120)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=160x160:fps=30,"
            f"format=yuva420p,"
            f"geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a='if(lte((X-80)*(X-80)+(Y-80)*(Y-80),6084),255,0)',"
            f"format=rgba[circle_img];"
            f"color=c=black@0.0:s=160x160,format=rgba,"
            f"geq=r='{r_expr}':g='{g_expr}':b='{b_expr}':a='if(lte(abs(sqrt((X-80)*(X-80)+(Y-80)*(Y-80))-76),3),255,0)'[ring];"
            f"[ring][circle_img]overlay=0:0:format=auto[avatar]"
        )

    border_color = "red" if style == "box_red" else "gold"
    return (
        f"[1:v]scale=320:320:force_original_aspect_ratio=increase,crop=320:320,"
        f"zoompan=z='1+0.08*sin(2*PI*on/120)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=160x160:fps=30,"
        f"pad=iw+12:ih+12:6:6:{border_color},format=rgba[avatar]"
    )


async def process_video_task(update_obj, context: ContextTypes.DEFAULT_TYPE) -> int:
    job_id = context.user_data.get("job_id")
    video_path = context.user_data.get("video_path")
    photo_path = context.user_data.get("photo_path")
    banner_text = context.user_data.get("banner_text", "Watch Full")
    photo_style = context.user_data.get("photo_style", "circle_yellow")
    photo_pos = context.user_data.get("photo_pos", "bottom_right")
    video_look = context.user_data.get("video_look", "vibrant")
    audio_preset = context.user_data.get("audio_preset", "faster")
    bgm_mode = context.user_data.get("bgm_mode", "off")
    quality_mode = context.user_data.get("quality_mode", "fast")
    from_link = context.user_data.get("from_link", False)

    if not video_path or not photo_path or not os.path.exists(video_path) or not os.path.exists(photo_path):
        err_msg = await update_obj.reply_text(
            "⚠️ প্রসেসিং হয়নি কারণ সেশন বা ফাইল খুঁজে পাওয়া যায়নি। আবার শুরু করুন।",
            reply_markup=get_home_keyboard(),
        )
        if err_msg:
            track_msg(context, err_msg.chat_id, err_msg.message_id)
        return ConversationHandler.END

    output_path = os.path.join(TEMP_DIR, f"{job_id}_output.mp4")
    status_msg = await update_obj.reply_text(
        f"⚙️ কাজ শুরু হচ্ছে...\n[{build_progress_bar(0)}] 0% সম্পন্ন | 100% বাকি"
    )
    if status_msg:
        track_msg(context, status_msg.chat_id, status_msg.message_id)

    safe_text = sanitize_text(banner_text)
    font_option = get_font_clause()

    orig_duration = await get_video_duration(video_path)
    speed_factor = 1.06 if audio_preset == "faster" else 1.0
    expected_duration = (orig_duration / speed_factor) if orig_duration > 0 else 0.0
    audio_exists, probe_err = await has_audio_stream(video_path)

    target_w = 720 if quality_mode == "fast" else 1080
    crf_val = "26" if quality_mode == "fast" else "21"
    preset_val = "veryfast" if quality_mode == "fast" else "medium"

    # প্রান্তের ছোট ওয়াটারমার্ক/লোগো কমাতে সামান্য edge trim + ডাইনামিক প্যান/জুম/কালার লুক
    edge_trim = "crop=iw*0.94:ih*0.94:(iw-ow)/2:(ih-oh)/2," if from_link else ""

    if video_look == "vibrant":
        motion_filter = (
            f"{edge_trim}scale=880:-2,crop=720:ih:'(iw-720)*(0.5+0.5*sin(t*0.7))':0,"
            f"scale={target_w}:-2,eq=contrast=1.12:saturation=1.30:brightness=0.02,"
        )
        pts_expr = f"setpts=PTS/{speed_factor}," if speed_factor != 1.0 else ""
    elif video_look == "cinematic":
        zoom_expr = f"zoompan=z='1.05+0.06*sin(2*PI*on/180)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={target_w}x720:fps=30,"
        motion_filter = (
            f"{edge_trim}{zoom_expr}"
            f"eq=contrast=1.15:saturation=0.92:brightness=-0.02,vignette=PI/6,"
        )
        pts_expr = f"setpts=PTS/{speed_factor}," if speed_factor != 1.0 else ""
    else:
        motion_filter = (
            f"{edge_trim}scale={target_w}:-2,"
            f"eq=contrast=1.08:saturation=1.15:brightness=0.01,vignette=PI/10,"
        )
        pts_expr = (
            f"setpts=if(lt(T\\,2)\\,PTS/{speed_factor}*0.94\\,PTS/{speed_factor}),"
            if speed_factor != 1.0
            else "setpts=if(lt(T\\,2)\\,PTS*0.94\\,PTS),"
        )

    ox, oy = get_overlay_xy(photo_pos)
    avatar_chain = build_avatar_filter(photo_style)

    video_filters = (
        f"[0:v]hflip,{pts_expr}{motion_filter}format=yuv420p,"
        f"pad=iw:ih+90:0:90:black,"
        f"drawtext=text='{safe_text}'{font_option}:fontcolor=white:fontsize=38:x=(w-text_w)/2:y=(90-text_h)/2[bg];"
        f"{avatar_chain};"
        f"[bg][avatar]overlay=x={ox}:y={oy}:shortest=1[outv]"
    )

    inputs = ["-i", video_path, "-loop", "1", "-i", photo_path]

    if audio_exists:
        if audio_preset == "faster":
            base_a = "[0:a]asetrate=44100*1.03,aresample=44100,atempo=1.029[voice]"
        elif audio_preset == "deep":
            base_a = "[0:a]asetrate=44100*0.92,aresample=44100,atempo=1.08,highpass=f=80,equalizer=f=2500:t=q:w=1.5:g=3[voice]"
        else:
            base_a = "[0:a]aformat=sample_rates=44100:channel_layouts=stereo[voice]"
    else:
        base_a = "anullsrc=channel_layout=stereo:sample_rate=44100[voice]"

    if bgm_mode == "on":
        if os.path.exists("bgm.mp3"):
            inputs.extend(["-stream_loop", "-1", "-i", "bgm.mp3"])
            bgm_src = "[2:a]volume=0.12,aformat=sample_rates=44100:channel_layouts=stereo[bgm]"
        else:
            bgm_src = "sine=frequency=110:sample_rate=44100,volume=0.025,aformat=sample_rates=44100:channel_layouts=stereo[bgm]"
        audio_graph = f"{base_a};{bgm_src};[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[outa]"
    else:
        audio_graph = f"{base_a};[voice]acopy[outa]"

    filter_complex = f"{video_filters};{audio_graph}"

    cmd = [
        "ffmpeg",
        "-y",
        "-nostats",
        "-progress",
        "pipe:1",
        "-fflags",
        "+bitexact",
        "-threads",
        "2",
        *inputs,
        "-filter_complex",
        filter_complex,
        "-map",
        "[outv]",
        "-map",
        "[outa]",
        "-map_metadata",
        "-1",
        "-c:v",
        "libx264",
        "-preset",
        preset_val,
        "-crf",
        crf_val,
        "-flags:v",
        "+bitexact",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-flags:a",
        "+bitexact",
        "-movflags",
        "+faststart",
        "-shortest",
        output_path,
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        loop = asyncio.get_running_loop()
        start_time = loop.time()
        last_edit_time = start_time
        last_percent = 0
        current_percent = 0
        processed_sec = 0.0

        while True:
            if loop.time() - start_time >= TIMEOUT_SECONDS:
                proc.kill()
                await proc.wait()
                await status_msg.edit_text(
                    "❌ প্রসেসিং হয়নি কারণ ৫ মিনিটের সময় শেষ হয়ে গেছে। Fast (720p) বা ছোট ভিডিও দিয়ে চেষ্টা করুন।",
                    reply_markup=get_home_keyboard(),
                )
                await cleanup_paths([video_path, photo_path, output_path])
                return ConversationHandler.END

            try:
                line_bytes = await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)
            except asyncio.TimeoutError:
                if proc.returncode is not None:
                    break
                continue

            if not line_bytes:
                break

            line = line_bytes.decode(errors="ignore").strip()
            if "=" not in line:
                continue

            key, val = line.split("=", 1)
            key, val = key.strip(), val.strip()

            if key in ("out_time_us", "out_time_ms"):
                try:
                    us = int(val)
                    if us > 0:
                        processed_sec = us / 1_000_000.0
                        if expected_duration > 0:
                            current_percent = min(
                                99, int((processed_sec / expected_duration) * 100)
                            )
                except ValueError:
                    pass

            now = loop.time()
            if (now - last_edit_time >= 4.0) and (
                current_percent != last_percent or expected_duration == 0
            ):
                last_edit_time = now
                last_percent = current_percent
                rem_percent = max(0, 100 - current_percent)
                elapsed_sec = int(now - start_time)

                if expected_duration > 0:
                    bar = build_progress_bar(current_percent)
                    text_body = (
                        f"⚙️ ভিডিও প্রসেসিং চলছে ({elapsed_sec}s)...\n"
                        f"[{bar}]\n"
                        f"✅ সম্পন্ন: **{current_percent}%** | ⏳ বাকি: **{rem_percent}%**"
                    )
                else:
                    text_body = (
                        f"⚙️ ভিডিও প্রসেসিং চলছে ({elapsed_sec}s)...\n"
                        f"🎬 রেন্ডার হয়েছে: **{processed_sec:.1f}s**"
                    )
                try:
                    await status_msg.edit_text(text_body, parse_mode="Markdown")
                except Exception:
                    pass

        _, stderr_bytes = await proc.communicate()
        if proc.returncode != 0:
            raw_err = stderr_bytes.decode(errors="ignore")
            reason = extract_error_reason(raw_err)
            if probe_err and not audio_exists:
                reason = f"{reason}\n(ffprobe নোট: {probe_err})"
            logger.error(f"FFmpeg Error: {raw_err}")
            await status_msg.edit_text(
                f"❌ ভিডিও প্রসেসিং হয়নি!\n\n📌 **কারণ:**\n`{reason}`",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
            await cleanup_paths([video_path, photo_path, output_path])
            return ConversationHandler.END

        try:
            await status_msg.edit_text(
                f"📤 কাজ ১০০% সম্পন্ন!\n[{build_progress_bar(100)}] 100% সম্পন্ন | 0% বাকি\nভিডিও টেলিগ্রামে আপলোড হচ্ছে..."
            )
        except Exception:
            pass

        with open(output_path, "rb") as vid_file:
            sent_vid = await update_obj.reply_video(
                video=vid_file,
                caption=(
                    f"✅ রেডি! ভিডিও ডাউনলোড করে নিন।\n"
                    f"🏷 ব্যানার: {banner_text} | 🎨 {video_look}\n"
                    f"🎧 {audio_preset} | 🎶 BGM: {bgm_mode} | ⚙️ {quality_mode}"
                ),
                read_timeout=TIMEOUT_SECONDS,
                write_timeout=TIMEOUT_SECONDS,
                connect_timeout=TIMEOUT_SECONDS,
            )
            if sent_vid:
                track_msg(context, sent_vid.chat_id, sent_vid.message_id)

        try:
            await status_msg.delete()
        except Exception:
            pass

        thumb_source_path = os.path.join(TEMP_DIR, f"{job_id}_ready.mp4")
        if os.path.exists(output_path):
            os.replace(output_path, thumb_source_path)

        context.user_data["thumb_source_video"] = thumb_source_path
        context.user_data["thumb_photo_path"] = photo_path
        await cleanup_paths([video_path])
        context.user_data.pop("video_path", None)

        ask_msg = await update_obj.reply_text(
            "🖼 কোন হাইলাইট ট্যাগসহ **২টি স্টাইলের Thumbnail** বানাবেন?",
            parse_mode="Markdown",
            reply_markup=get_thumbnail_choice_keyboard(),
        )
        if ask_msg:
            track_msg(context, ask_msg.chat_id, ask_msg.message_id)

        return WAIT_THUMB_CHOICE

    except FileNotFoundError:
        await status_msg.edit_text(
            "❌ প্রসেসিং হয়নি কারণ সার্ভারে `ffmpeg` পাওয়া যায়নি।",
            reply_markup=get_home_keyboard(),
        )
        await cleanup_paths([video_path, photo_path, output_path])
        return ConversationHandler.END
    except Exception as e:
        logger.error(f"Unexpected Error in process_video_task: {e}", exc_info=True)
        try:
            await status_msg.edit_text(
                f"❌ প্রসেসিং হয়নি!\n\n📌 **কারণ:**\n`{str(e)[:500]}`",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
        except Exception:
            pass
        await cleanup_paths([video_path, photo_path, output_path])
        return ConversationHandler.END


async def create_two_thumbnails(
    source_video_path: str,
    photo_path: str,
    banner_text: str,
    highlight_tag: str,
    photo_pos: str,
    thumb1_path: str,
    thumb2_path: str,
) -> tuple[bool, str]:
    safe_banner = sanitize_text(banner_text)
    safe_tag = sanitize_text(highlight_tag)
    font_option = get_font_clause()
    tx, ty = get_thumb_overlay_xy(photo_pos)

    fc1 = (
        f"[0:v]scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
        f"eq=contrast=1.08:saturation=1.15,"
        f"drawbox=x=0:y=0:w=1280:h=110:color=black@0.85:t=fill,"
        f"drawtext=text='{safe_banner}'{font_option}:fontcolor=yellow:fontsize=50:x=(w-text_w)/2:y=28,"
        f"drawbox=x=30:y=130:w=230:h=52:color=red@0.9:t=fill,"
        f"drawtext=text='{safe_tag}'{font_option}:fontcolor=white:fontsize=28:x=45:y=142[base];"
        f"[1:v]scale=210:210:force_original_aspect_ratio=increase,crop=210:210[badge];"
        f"[base][badge]overlay=x={tx}:y={ty}[out]"
    )

    fc2 = (
        f"[0:v]scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
        f"eq=contrast=1.22:saturation=1.35:brightness=0.03,vignette=PI/7,"
        f"drawbox=x=0:y=0:w=1280:h=115:color=yellow@0.95:t=fill,"
        f"drawtext=text='{safe_banner}'{font_option}:fontcolor=black:fontsize=54:x=(w-text_w)/2:y=28,"
        f"drawbox=x=30:y=132:w=240:h=54:color=black@0.92:t=fill,"
        f"drawtext=text='{safe_tag}'{font_option}:fontcolor=yellow:fontsize=30:x=45:y=144[base];"
        f"[1:v]scale=220:220:force_original_aspect_ratio=increase,crop=220:220,"
        f"pad=iw+10:ih+10:5:5:yellow[badge];"
        f"[base][badge]overlay=x={tx}:y={ty}[out]"
    )

    for fc, out_p in [(fc1, thumb1_path), (fc2, thumb2_path)]:
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            "00:00:01.0",
            "-i",
            source_video_path,
            "-i",
            photo_path,
            "-filter_complex",
            fc,
            "-map",
            "[out]",
            "-map_metadata",
            "-1",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            out_p,
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=90)
            if proc.returncode != 0:
                return False, extract_error_reason(stderr.decode(errors="ignore"))
            if not os.path.exists(out_p):
                return False, "থাম্বনেল ফাইল তৈরি হয়নি।"
        except Exception as e:
            return False, str(e)

    return True, ""


async def handle_thumbnail_choice(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()

    job_id = context.user_data.get("job_id", str(uuid.uuid4())[:8])
    source_video = context.user_data.get("thumb_source_video")
    photo_path = context.user_data.get("thumb_photo_path")
    banner_text = context.user_data.get("banner_text", "Watch Full")
    photo_pos = context.user_data.get("photo_pos", "bottom_right")

    if query.data == "thumb_no":
        await cleanup_paths([source_video, photo_path])
        context.user_data.pop("thumb_source_video", None)
        context.user_data.pop("thumb_photo_path", None)

        done_msg = await query.edit_message_text(
            "👍 ঠিক আছে, কাজ সম্পন্ন হয়েছে। নতুন কাজ শুরু করতে নিচের বাটনে চাপুন:",
            reply_markup=get_home_keyboard(),
        )
        if done_msg:
            track_msg(context, done_msg.chat_id, done_msg.message_id)
        return ConversationHandler.END

    highlight_tag = query.data.replace("thumb_", "")
    making_msg = await query.edit_message_text(
        f"🎨 **{highlight_tag}** ট্যাগসহ ২টি স্টাইলের Thumbnail তৈরি হচ্ছে..."
    )
    if making_msg:
        track_msg(context, making_msg.chat_id, making_msg.message_id)

    thumb1_path = os.path.join(TEMP_DIR, f"{job_id}_thumb1.jpg")
    thumb2_path = os.path.join(TEMP_DIR, f"{job_id}_thumb2.jpg")

    ok, fail_reason = False, "থাম্বনেলের সোর্স ফাইল পাওয়া যায়নি।"
    if source_video and photo_path and os.path.exists(source_video) and os.path.exists(photo_path):
        ok, fail_reason = await create_two_thumbnails(
            source_video_path=source_video,
            photo_path=photo_path,
            banner_text=banner_text,
            highlight_tag=highlight_tag,
            photo_pos=photo_pos,
            thumb1_path=thumb1_path,
            thumb2_path=thumb2_path,
        )

    if ok:
        try:
            with open(thumb1_path, "rb") as f1:
                s1 = await query.message.reply_photo(
                    photo=f1,
                    caption=f"🖼 Thumbnail #1 (Clean Look)\n🏷 {banner_text} | 🔥 {highlight_tag}",
                    read_timeout=TIMEOUT_SECONDS,
                    write_timeout=TIMEOUT_SECONDS,
                    connect_timeout=TIMEOUT_SECONDS,
                )
                if s1:
                    track_msg(context, s1.chat_id, s1.message_id)

            with open(thumb2_path, "rb") as f2:
                s2 = await query.message.reply_photo(
                    photo=f2,
                    caption=f"🖼 Thumbnail #2 (High-Contrast Bold)\n🏷 {banner_text} | 🔥 {highlight_tag}",
                    reply_markup=get_home_keyboard(),
                    read_timeout=TIMEOUT_SECONDS,
                    write_timeout=TIMEOUT_SECONDS,
                    connect_timeout=TIMEOUT_SECONDS,
                )
                if s2:
                    track_msg(context, s2.chat_id, s2.message_id)

            try:
                await making_msg.delete()
            except Exception:
                pass
        except Exception as e:
            await making_msg.edit_text(
                f"⚠️ থাম্বনেল পাঠাতে সমস্যা হয়েছে:\n`{str(e)[:250]}`",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
    else:
        await making_msg.edit_text(
            f"⚠️ থাম্বনেল তৈরি হয়নি!\n\n📌 **কারণ:**\n`{fail_reason}`",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )

    await cleanup_paths([source_video, photo_path, thumb1_path, thumb2_path])
    context.user_data.pop("thumb_source_video", None)
    context.user_data.pop("thumb_photo_path", None)
    return ConversationHandler.END


async def prompt_button_only(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)
        warn = await update.message.reply_text(
            "👇 দয়া করে হাতে না লিখে নিচের বাটনগুলো ব্যবহার করুন:",
            reply_markup=get_home_keyboard(),
        )
        if warn:
            track_msg(context, warn.chat_id, warn.message_id)
    return WAIT_TEXT


def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN environment variable সেট করা নেই!")

    request = HTTPXRequest(
        connection_pool_size=20,
        connect_timeout=TIMEOUT_SECONDS,
        read_timeout=TIMEOUT_SECONDS,
        write_timeout=TIMEOUT_SECONDS,
    )

    app = Application.builder().token(BOT_TOKEN).request(request).build()

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CallbackQueryHandler(start, pattern="^restart$"),
        ],
        states={
            CONFIRM_START: [CallbackQueryHandler(confirm_yes, pattern="^start_yes$")],
            WAIT_VIDEO: [
                MessageHandler(
                    filters.VIDEO | filters.Document.VIDEO | (filters.TEXT & ~filters.COMMAND),
                    receive_video,
                )
            ],
            WAIT_PHOTO: [MessageHandler(filters.PHOTO, receive_photo)],
            WAIT_TEXT: [
                CallbackQueryHandler(receive_text_button, pattern="^txt_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_SHAPE: [
                CallbackQueryHandler(receive_shape_button, pattern="^shp_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_POS: [
                CallbackQueryHandler(receive_pos_button, pattern="^pos_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_LOOK: [
                CallbackQueryHandler(receive_look_button, pattern="^look_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_AUDIO: [
                CallbackQueryHandler(receive_audio_button, pattern="^aud_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_BGM: [
                CallbackQueryHandler(receive_bgm_button, pattern="^bgm_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_QUALITY: [
                CallbackQueryHandler(receive_quality_button, pattern="^qual_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_THUMB_CHOICE: [
                CallbackQueryHandler(handle_thumbnail_choice, pattern="^thumb_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
        },
        fallbacks=[
            CommandHandler("start", start),
            CallbackQueryHandler(start, pattern="^restart$"),
        ],
    )

    app.add_handler(conv_handler)
    logger.info("Advanced Link + Visual + Thumbnail Bot is running...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
