import asyncio
import os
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

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

CONFIRM_START, WAIT_VIDEO, WAIT_PHOTO, WAIT_TEXT, WAIT_THUMB_CHOICE = range(5)

TEMP_DIR = "temp_media"
os.makedirs(TEMP_DIR, exist_ok=True)

BOT_TOKEN = os.getenv("BOT_TOKEN")

# ৫ মিনিট (300 সেকেন্ড) টাইমআউট
TIMEOUT_SECONDS = 300.0


def extract_error_reason(stderr_text: str) -> str:
    """FFmpeg stderr থেকে সবচেয়ে কাজের/আসল এরর লাইনটি বের করে।"""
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

    matched = []
    for ln in lines:
        low = ln.lower()
        if any(k in low for k in priority_keywords):
            matched.append(ln)

    target_lines = matched[-3:] if matched else lines[-3:]
    reason = "\n".join(target_lines)
    return reason[:600] if len(reason) > 600 else reason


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
            [
                InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart"),
            ],
        ]
    )


def get_thumbnail_choice_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Yes", callback_data="thumb_yes"),
                InlineKeyboardButton("❌ No", callback_data="thumb_no"),
            ],
            [
                InlineKeyboardButton("🔄 নতুন কাজ শুরু করুন", callback_data="restart"),
            ],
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
    """ভিডিওতে অডিও আছে কি না চেক করে এবং সমস্যা হলে কারণ জানায়।"""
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
        return False, "সার্ভারে ffprobe ইনস্টল করা নেই (nixpacks.toml চেক করুন)।"
    except Exception as e:
        logger.warning(f"ffprobe check failed, assuming no audio: {e}")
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
        "🎬 দারুণ! এখন আপনার **ভিডিওটি** পাঠান:",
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
    if not video:
        err_msg = await update.message.reply_text(
            "⚠️ দয়া করে একটি ভিডিও ফাইল পাঠান।",
            reply_markup=get_home_keyboard(),
        )
        if err_msg:
            track_msg(context, err_msg.chat_id, err_msg.message_id)
        return WAIT_VIDEO

    if video.file_size and video.file_size > 50 * 1024 * 1024:
        err_msg = await update.message.reply_text(
            "⚠️ ভিডিওটি ৫০MB-এর বেশি। দয়া করে একটু ছোট সাইজের ভিডিও দিন।",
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
            f"❌ ভিডিও ডাউনলোড করতে সমস্যা হয়েছে:\nকারণ: `{str(e)[:300]}`",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )
        return ConversationHandler.END

    context.user_data["job_id"] = job_id
    context.user_data["video_path"] = video_path

    await msg.edit_text(
        "✅ ভিডিও পাওয়া গেছে!\n\n📸 এবার এক কোণে বসানোর জন্য আপনার **ছবিটি (Photo)** পাঠান:",
        parse_mode="Markdown",
        reply_markup=get_home_keyboard(),
    )
    return WAIT_PHOTO


async def receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)

    if not update.message.photo:
        err_msg = await update.message.reply_text(
            "⚠️ দয়া করে একটি ছবি (Photo) পাঠান।",
            reply_markup=get_home_keyboard(),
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
            f"❌ ছবি ডাউনলোড করতে সমস্যা হয়েছে:\nকারণ: `{str(e)[:300]}`",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )
        return ConversationHandler.END

    context.user_data["photo_path"] = photo_path

    await msg.edit_text(
        "✍️ ওপরের কালো ব্যানারে কোন লেখা দেবেন? নিচের বাটন থেকে সিলেক্ট করুন:",
        reply_markup=get_banner_buttons(),
    )
    return WAIT_TEXT


async def create_thumbnail_image(
    source_video_path: str,
    photo_path: str,
    banner_text: str,
    thumb_output_path: str,
) -> tuple[bool, str]:
    safe_text = (
        banner_text.replace(":", " ")
        .replace("'", "")
        .replace('"', "")
        .replace("\\", "")
    )
    font_option = get_font_clause()

    filter_complex = (
        f"[0:v]scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,"
        f"eq=contrast=1.08:saturation=1.15,"
        f"drawbox=x=0:y=0:w=1280:h=110:color=black@0.85:t=fill,"
        f"drawtext=text='{safe_text}'{font_option}:fontcolor=yellow:fontsize=52:x=(w-text_w)/2:y=28[base];"
        f"[1:v]scale=220:220:force_original_aspect_ratio=increase,crop=220:220[badge];"
        f"[base][badge]overlay=x=W-w-30:y=H-h-30[out]"
    )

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
        filter_complex,
        "-map",
        "[out]",
        "-map_metadata",
        "-1",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        thumb_output_path,
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=90)
        if proc.returncode != 0:
            err_detail = extract_error_reason(stderr.decode(errors="ignore"))
            logger.error(f"Thumbnail FFmpeg Error: {err_detail}")
            return False, err_detail
        if not os.path.exists(thumb_output_path):
            return False, "থাম্বনেল ফাইল তৈরি হয়নি।"
        return True, ""
    except FileNotFoundError:
        return False, "সার্ভারে ffmpeg পাওয়া যায়নি।"
    except Exception as e:
        logger.error(f"Thumbnail generation failed: {e}")
        return False, str(e)


async def process_video_task(
    update_obj, context: ContextTypes.DEFAULT_TYPE, banner_text: str
) -> int:
    job_id = context.user_data.get("job_id")
    video_path = context.user_data.get("video_path")
    photo_path = context.user_data.get("photo_path")

    if not video_path or not photo_path:
        err_msg = await update_obj.reply_text(
            "⚠️ প্রসেসিং হয়নি কারণ সেশন ডাটা বা ইনপুট ফাইল (ভিডিও/ছবি) পাওয়া যায়নি। আবার শুরু করুন।",
            reply_markup=get_home_keyboard(),
        )
        if err_msg:
            track_msg(context, err_msg.chat_id, err_msg.message_id)
        return ConversationHandler.END

    if not os.path.exists(video_path):
        await cleanup_paths([photo_path])
        err_msg = await update_obj.reply_text(
            "⚠️ প্রসেসিং হয়নি কারণ আপলোড করা ভিডিও ফাইলটি সার্ভারে খুঁজে পাওয়া যায়নি।",
            reply_markup=get_home_keyboard(),
        )
        if err_msg:
            track_msg(context, err_msg.chat_id, err_msg.message_id)
        return ConversationHandler.END

    if not os.path.exists(photo_path):
        await cleanup_paths([video_path])
        err_msg = await update_obj.reply_text(
            "⚠️ প্রসেসিং হয়নি কারণ আপলোড করা ছবিটি সার্ভারে খুঁজে পাওয়া যায়নি।",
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

    safe_text = (
        banner_text.replace(":", " ")
        .replace("'", "")
        .replace('"', "")
        .replace("\\", "")
    )
    font_option = get_font_clause()

    orig_duration = await get_video_duration(video_path)
    expected_duration = (orig_duration / 1.06) if orig_duration > 0 else 0.0
    audio_exists, probe_err = await has_audio_stream(video_path)

    video_filters = (
        f"[0:v]hflip,setpts=PTS/1.06,scale=720:-2,format=yuv420p,"
        f"pad=iw:ih+90:0:90:black,"
        f"drawtext=text='{safe_text}'{font_option}:fontcolor=white:fontsize=38:x=(w-text_w)/2:y=(90-text_h)/2[bg];"
        f"[1:v]scale=320:320:force_original_aspect_ratio=increase,crop=320:320,format=rgba,"
        f"zoompan=z='1+0.08*sin(2*PI*on/120)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=160x160:fps=30[avatar];"
        f"[bg][avatar]overlay=x=W-w-20:y=H-h-20:shortest=1[outv]"
    )

    if audio_exists:
        filter_complex = (
            f"{video_filters};"
            f"[0:a]asetrate=44100*1.03,aresample=44100,atempo=1.029[outa]"
        )
    else:
        filter_complex = (
            f"{video_filters};anullsrc=channel_layout=stereo:sample_rate=44100[outa]"
        )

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
        "-i",
        video_path,
        "-loop",
        "1",
        "-i",
        photo_path,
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
        "veryfast",
        "-crf",
        "26",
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
                    "❌ প্রসেসিং হয়নি কারণ ৫ মিনিটের (300s) নির্ধারিত সময় শেষ হয়ে গেছে। ছোট ভিডিও দিয়ে চেষ্টা করুন।",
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
            key = key.strip()
            val = val.strip()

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
                        f"🎬 রেন্ডার হয়েছে: **{processed_sec:.1f}s**\n"
                        f"⏳ কাজ শেষ হওয়া পর্যন্ত অপেক্ষা করুন..."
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

        audio_note = " (অডিও প্রসেসড)" if audio_exists else " (মূল ভিডিওতে অডিও ছিল না)"

        with open(output_path, "rb") as vid_file:
            sent_vid = await update_obj.reply_video(
                video=vid_file,
                caption=f"✅ রেডি! ভিডিও ডাউনলোড করে নিন।\n🏷 ব্যানার: {banner_text}{audio_note}",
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

        context.user_data["banner_text"] = banner_text
        context.user_data["thumb_source_video"] = thumb_source_path
        context.user_data["thumb_photo_path"] = photo_path

        await cleanup_paths([video_path])
        context.user_data.pop("video_path", None)

        ask_msg = await update_obj.reply_text(
            "🖼 আপনার কি এই ভিডিওর জন্য **Thumbnail** প্রয়োজন?",
            parse_mode="Markdown",
            reply_markup=get_thumbnail_choice_keyboard(),
        )
        if ask_msg:
            track_msg(context, ask_msg.chat_id, ask_msg.message_id)

        return WAIT_THUMB_CHOICE

    except FileNotFoundError:
        await status_msg.edit_text(
            "❌ প্রসেসিং হয়নি কারণ সার্ভারে `ffmpeg` পাওয়া যায়নি। `nixpacks.toml` ঠিক আছে কি না দেখুন।",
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


async def handle_thumbnail_choice(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> int:
    query = update.callback_query
    await query.answer()

    job_id = context.user_data.get("job_id", str(uuid.uuid4())[:8])
    source_video = context.user_data.get("thumb_source_video")
    photo_path = context.user_data.get("thumb_photo_path")
    banner_text = context.user_data.get("banner_text", "Subscribe")

    if query.data == "thumb_no":
        await cleanup_paths([source_video, photo_path])
        context.user_data.pop("thumb_source_video", None)
        context.user_data.pop("thumb_photo_path", None)

        done_msg = await query.edit_message_text(
            "👍 ঠিক আছে, থাম্বনেল ছাড়াই কাজ সম্পন্ন হয়েছে। নতুন কাজ করতে নিচের বাটনে চাপুন:",
            reply_markup=get_home_keyboard(),
        )
        if done_msg:
            track_msg(context, done_msg.chat_id, done_msg.message_id)
        return ConversationHandler.END

    making_msg = await query.edit_message_text(
        "🎨 সুন্দর একটি Thumbnail তৈরি হচ্ছে... একটু অপেক্ষা করুন।"
    )
    if making_msg:
        track_msg(context, making_msg.chat_id, making_msg.message_id)

    thumb_path = os.path.join(TEMP_DIR, f"{job_id}_thumb.jpg")
    ok = False
    fail_reason = "থাম্বনেল তৈরির সোর্স ফাইল পাওয়া যায়নি।"
    if source_video and photo_path and os.path.exists(source_video) and os.path.exists(photo_path):
        ok, fail_reason = await create_thumbnail_image(
            source_video_path=source_video,
            photo_path=photo_path,
            banner_text=banner_text,
            thumb_output_path=thumb_path,
        )

    if ok and os.path.exists(thumb_path):
        try:
            with open(thumb_path, "rb") as img_file:
                sent_img = await query.message.reply_photo(
                    photo=img_file,
                    caption=f"🖼 আপনার ভিডিওর Thumbnail তৈরি হয়ে গেছে!\n🏷 টেক্সট: {banner_text}",
                    reply_markup=get_home_keyboard(),
                    read_timeout=TIMEOUT_SECONDS,
                    write_timeout=TIMEOUT_SECONDS,
                    connect_timeout=TIMEOUT_SECONDS,
                )
                if sent_img:
                    track_msg(context, sent_img.chat_id, sent_img.message_id)
            try:
                await making_msg.delete()
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Error sending thumbnail: {e}")
            await making_msg.edit_text(
                f"⚠️ থাম্বনেল তৈরি হলেও টেলিগ্রামে পাঠাতে সমস্যা হয়েছে:\nকারণ: `{str(e)[:300]}`",
                parse_mode="Markdown",
                reply_markup=get_home_keyboard(),
            )
    else:
        await making_msg.edit_text(
            f"⚠️ থাম্বনেল তৈরি হয়নি!\n\n📌 **কারণ:**\n`{fail_reason}`",
            parse_mode="Markdown",
            reply_markup=get_home_keyboard(),
        )

    await cleanup_paths([source_video, photo_path, thumb_path])
    context.user_data.pop("thumb_source_video", None)
    context.user_data.pop("thumb_photo_path", None)

    return ConversationHandler.END


async def receive_text_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    banner_text = query.data.replace("txt_", "")
    msg = await query.edit_message_text(
        f"সিলেক্ট করা হয়েছে: **{banner_text}**", parse_mode="Markdown"
    )
    if msg:
        track_msg(context, msg.chat_id, msg.message_id)
    return await process_video_task(query.message, context, banner_text)


async def prompt_button_only(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)
        warn = await update.message.reply_text(
            "👇 দয়া করে হাতে না লিখে নিচের বাটনগুলো ব্যবহার করুন:",
            reply_markup=get_banner_buttons(),
        )
        if warn:
            track_msg(context, warn.chat_id, warn.message_id)
    return WAIT_TEXT


async def prompt_thumb_button_only(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if update.message:
        track_msg(context, update.message.chat_id, update.message.message_id)
        warn = await update.message.reply_text(
            "👇 দয়া করে নিচের **Yes** অথবা **No** বাটনে চাপুন:",
            parse_mode="Markdown",
            reply_markup=get_thumbnail_choice_keyboard(),
        )
        if warn:
            track_msg(context, warn.chat_id, warn.message_id)
    return WAIT_THUMB_CHOICE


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
            CONFIRM_START: [
                CallbackQueryHandler(confirm_yes, pattern="^start_yes$")
            ],
            WAIT_VIDEO: [
                MessageHandler(filters.VIDEO | filters.Document.VIDEO, receive_video)
            ],
            WAIT_PHOTO: [MessageHandler(filters.PHOTO, receive_photo)],
            WAIT_TEXT: [
                CallbackQueryHandler(receive_text_button, pattern="^txt_"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_button_only),
            ],
            WAIT_THUMB_CHOICE: [
                CallbackQueryHandler(handle_thumbnail_choice, pattern="^thumb_(yes|no)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, prompt_thumb_button_only),
            ],
        },
        fallbacks=[
            CommandHandler("start", start),
            CallbackQueryHandler(start, pattern="^restart$"),
        ],
    )

    app.add_handler(conv_handler)
    logger.info("Bot is running with clear failure reason reporting...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
