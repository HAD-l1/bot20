import logging
import os
import re
import sys
import uuid
from typing import Optional

from aiogram import Router, F, Bot
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery
from aiogram.exceptions import TelegramBadRequest

from config.settings import settings
from database.database import get_database
from workers.queue import JobQueue, Job, JobStatus
from workers.worker import JobWorker
from bot.keyboards import (
    get_download_type_keyboard,
    get_image_mode_keyboard,
    get_cancel_keyboard,
    get_job_keyboard,
    get_admin_keyboard,
    get_language_keyboard,
    get_admin_downloader_keyboard,
    get_extension_keyboard,
    get_allusers_keyboard,
    SOURCE_NAMES,
)
from bot.translations import get_text

logger = logging.getLogger(__name__)

router = Router()

job_queue: Optional[JobQueue] = None
worker: Optional[JobWorker] = None
bot_instance: Optional[Bot] = None


class DownloadStates(StatesGroup):
    WAITING_FOR_URL = State()
    WAITING_FOR_DOWNLOAD_TYPE = State()
    WAITING_FOR_IMAGE_MODE = State()
    WAITING_FOR_SINGLE_CHAPTER = State()
    WAITING_FOR_CHAPTER_RANGE = State()


class ReportStates(StatesGroup):
    WAITING_FOR_REPORT = State()


class LanguageStates(StatesGroup):
    WAITING_FOR_LANGUAGE = State()


def set_bot(bot: Bot):
    global bot_instance
    bot_instance = bot


def set_worker(w: JobWorker):
    global worker
    worker = w


def set_job_queue(q: JobQueue):
    global job_queue
    job_queue = q


def _get_admin_id() -> Optional[int]:
    try:
        return int(settings.ADMIN_ID) if settings.ADMIN_ID else None
    except (ValueError, TypeError):
        return None


def _is_admin(user_id: int) -> bool:
    admin_id = _get_admin_id()
    return admin_id is not None and user_id == admin_id


async def _get_source_list_text(lang: str, db=None) -> str:
    if db is None:
        db = get_database()
    source_settings = await db.get_all_source_settings()
    lines = []
    for key, name in SOURCE_NAMES.items():
        enabled = source_settings.get(key, True)
        if not enabled:
            suffix = " (غیرفعال)" if lang == "fa" else " (unavailable)"
        else:
            suffix = ""
        lines.append(f"🔹 {name}{suffix}")
    return "\n".join(lines)


async def _get_user_lang(user_id: int) -> str:
    db = get_database()
    lang = await db.get_user_language(user_id)
    return lang if lang else "fa"


async def _check_access(message: Message) -> bool:
    db = get_database()
    if await db.is_bot_public():
        return True
    if await db.is_user_approved(message.from_user.id):
        return True
    lang = await _get_user_lang(message.from_user.id)
    await message.answer(get_text("access_denied", lang))
    return False


async def notify_job_status(job: Job, message: str):
    if bot_instance:
        try:
            await bot_instance.send_message(
                chat_id=job.user_id,
                text=message,
                reply_markup=get_job_keyboard(job.job_id)
            )
        except Exception as e:
            logger.error(f"Failed to send status to {job.user_id}: {e}")


def parse_chapter_input(text: str, max_range: int) -> tuple[Optional[int], Optional[int], Optional[str]]:
    text = text.strip()

    single_match = re.match(r"^(\d+)$", text)
    if single_match:
        ch = int(single_match.group(1))
        return ch, ch, None

    range_match = re.match(r"^(\d+)\s*-\s*(\d+)$", text)
    if range_match:
        start = int(range_match.group(1))
        end = int(range_match.group(2))

        if start > end:
            return None, None, "Start chapter must be less than or equal to end chapter."

        if end - start + 1 > max_range:
            return None, None, f"Range too large. Maximum is {max_range} chapters."

        return start, end, None

    return None, None, "Invalid format. Use: 125 or 100-120"


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    db = get_database()
    await db.get_or_create_user(message.from_user.id, message.from_user.username,
                                    message.from_user.first_name)

    if not await _check_access(message):
        return

    lang = await db.get_user_language(message.from_user.id)
    if not lang:
        await state.set_state(LanguageStates.WAITING_FOR_LANGUAGE)
        await message.answer(
            get_text("choose_language", "fa"),
            reply_markup=get_language_keyboard()
        )
        return

    source_list = await _get_source_list_text(lang, db)
    await message.answer(get_text("welcome", lang).format(source_list=source_list))


@router.callback_query(F.data.startswith("set_language:"))
async def handle_set_language(callback: CallbackQuery, state: FSMContext):
    lang = callback.data.split(":")[1]
    if lang not in ("en", "fa"):
        await callback.answer("Invalid language", show_alert=True)
        return

    db = get_database()
    await db.set_user_language(callback.from_user.id, lang)
    await state.clear()

    source_list = await _get_source_list_text(lang, db)
    await callback.message.edit_text(get_text("welcome", lang).format(source_list=source_list))
    await callback.answer()


@router.message(Command("lang"))
async def cmd_lang(message: Message):
    if not await _check_access(message):
        return
    await message.answer(
        get_text("choose_language", "en"),
        reply_markup=get_language_keyboard()
    )


@router.message(Command("tutorial"))
async def cmd_tutorial(message: Message):
    if not await _check_access(message):
        return
    lang = await _get_user_lang(message.from_user.id)
    await message.answer(get_text("tutorial", lang))


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    if not await _check_access(message):
        return

    lang = await _get_user_lang(message.from_user.id)
    current_state = await state.get_state()
    if current_state:
        await state.clear()
        await message.answer(get_text("cancel", lang))
        return

    user_jobs = job_queue.get_user_jobs(message.from_user.id)
    cancelled = False
    for job in user_jobs:
        if job.status in (JobStatus.QUEUED, JobStatus.DOWNLOADING, JobStatus.PROCESSING):
            if job_queue.cancel_job(job.job_id):
                db = get_database()
                await db.update_job_status(job.job_id, JobStatus.CANCELLED.value)
                cancelled = True

    if cancelled:
        await message.answer(get_text("active_jobs_cancelled", lang))
    else:
        await message.answer(get_text("no_active_jobs", lang))


@router.message(Command("status"))
async def cmd_status(message: Message):
    if not await _check_access(message):
        return

    lang = await _get_user_lang(message.from_user.id)
    db = get_database()
    jobs = await db.get_user_jobs(message.from_user.id, limit=5)

    if not jobs:
        await message.answer(get_text("no_jobs_found", lang))
        return

    status_emojis = {
        "queued": "⏳",
        "downloading": "⬇️",
        "processing": "🖼",
        "compressing": "📦",
        "uploading": "📤",
        "completed": "✅",
        "failed": "❌",
        "cancelled": "🚫"
    }

    lines = [get_text("job_status_header", lang)]
    for job in jobs:
        emoji = status_emojis.get(job["status"], "❓")
        lines.append(
            f"{emoji} {job['id'][:12]}... | "
            f"Ch {job['start_chapter']}-{job['end_chapter']} | "
            f"{job['status']}"
        )

    await message.answer("\n".join(lines))


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()

    total_users = await db.get_total_users()
    total_jobs = await db.get_total_jobs()
    completed = await db.get_completed_jobs()
    failed = await db.get_failed_jobs()
    active = await db.get_active_jobs()
    total_chapters = await db.get_total_downloaded_chapters()
    approved = await db.get_all_approved_users()
    multi_enabled = await db.is_multi_chapter_enabled()
    merge_enabled = await db.is_merged_images_enabled()
    bot_public = await db.is_bot_public()

    multi_status = "✅ Enabled" if multi_enabled else "❌ Disabled"
    merge_status = "✅ Enabled" if merge_enabled else "❌ Disabled"
    mode_status = "🌍 PUBLIC" if bot_public else "🔒 PRIVATE"

    recent = await db.get_recent_completed_downloads(limit=10)
    recent_text = ""
    if recent:
        recent_text = "\n\n📋 Recent Downloads (Last 10):\n"
        for i, dl in enumerate(recent, 1):
            title = dl.get("manga_title") or "Unknown"
            ch_start = dl.get("start_chapter", "?")
            ch_end = dl.get("end_chapter", "?")
            user_id = dl.get("user_id", "?")
            if ch_start == ch_end:
                ch_text = f"Chapter {ch_start}"
            else:
                ch_text = f"Chapters {ch_start}-{ch_end}"
            recent_text += f"\n{i}. {ch_text} - \"{title}\"\n   User ID: {user_id}"
    else:
        recent_text = "\n\n📋 No completed downloads found."

    stats_text = (
        "📊 Bot Statistics\n\n"
        f"👥 Total users: {total_users}\n"
        f"📋 Total jobs: {total_jobs}\n"
        f"✅ Completed: {completed}\n"
        f"❌ Failed: {failed}\n"
        f"⏳ Active: {active}\n"
        f"📖 Total chapters downloaded: {total_chapters}\n"
        f"🔐 Approved users: {len(approved)}\n\n"
        "⚙️ Settings:\n"
        f"📚 Multi Chapter: {multi_status}\n"
        f"🖼 Merged Images: {merge_status}\n"
        f"🌐 Bot Mode: {mode_status}\n\n"
        "Admin Commands:\n"
        "/togglemulti - Enable/Disable multi chapter\n"
        "/togglemerge - Enable/Disable merged images\n"
        "/togglemode - Switch PUBLIC/PRIVATE\n"
        "/toggledownloader - Per-source multi-chapter toggle\n"
        "/extension - Enable/Disable download sources\n"
        "/adduser <id> - Approve user\n"
        "/removeuser <id> - Remove user\n"
        "/listusers - List approved users"
        f"{recent_text}"
    )

    await message.answer(stats_text, reply_markup=get_admin_keyboard())


@router.callback_query(F.data == "restart_bot")
async def handle_restart_bot(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        await callback.answer("Access denied. Admin only.", show_alert=True)
        return

    await callback.message.edit_text("🔄 Restarting bot...")
    await callback.answer()

    logger.info("[ADMIN] Bot restart triggered by admin")
    os.execv(sys.executable, [sys.executable] + sys.argv)


@router.message(Command("adduser"))
async def cmd_adduser(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Usage: /adduser <telegram_id>")
        return

    try:
        target_user_id = int(parts[1])
    except ValueError:
        await message.answer("Invalid Telegram ID. Must be a number.")
        return

    db = get_database()
    await db.add_approved_user(target_user_id, message.from_user.id)
    await message.answer(f"✅ User {target_user_id} has been approved.")


@router.message(Command("removeuser"))
async def cmd_removeuser(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    parts = message.text.split()
    if len(parts) != 2:
        await message.answer("Usage: /removeuser <telegram_id>")
        return

    try:
        target_user_id = int(parts[1])
    except ValueError:
        await message.answer("Invalid Telegram ID. Must be a number.")
        return

    db = get_database()
    removed = await db.remove_approved_user(target_user_id)
    if removed:
        await message.answer(f"✅ User {target_user_id} has been removed.")
    else:
        await message.answer(f"User {target_user_id} was not in the approved list.")


@router.message(Command("listusers"))
async def cmd_listusers(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    users = await db.get_all_approved_users()

    if not users:
        await message.answer("No approved users found.")
        return

    lines = ["🔐 Approved Users:\n"]
    for u in users:
        lines.append(f"• {u['user_id']} (added by {u['added_by']})")

    await message.answer("\n".join(lines))


ALLUSERS_PER_PAGE = 10


def _format_allusers_page(users: list[dict], page: int, total_pages: int) -> str:
    lines = [f"All Users (Page {page}/{total_pages}):\n"]
    start_num = (page - 1) * ALLUSERS_PER_PAGE + 1
    for i, u in enumerate(users):
        num = start_num + i
        username = f"@{u['username']}" if u.get("username") else "No username"
        first_name = u.get("first_name") or "N/A"
        uid = u["user_id"]
        lines.append(f"{num}. {username}\n   ID: {uid}\n   Name: {first_name}")
    return "\n".join(lines)


async def _send_allusers_page(message: Message, page: int):
    db = get_database()
    total = await db.get_all_users_count()
    if total == 0:
        await message.answer("No users found.")
        return

    total_pages = max(1, (total + ALLUSERS_PER_PAGE - 1) // ALLUSERS_PER_PAGE)
    page = max(1, min(page, total_pages))
    offset = (page - 1) * ALLUSERS_PER_PAGE

    users = await db.get_all_users(limit=ALLUSERS_PER_PAGE, offset=offset)
    text = _format_allusers_page(users, page, total_pages)
    keyboard = get_allusers_keyboard(page, total_pages)
    await message.answer(text, reply_markup=keyboard)


@router.message(Command("allusers"))
async def cmd_allusers(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return
    await _send_allusers_page(message, 1)


@router.callback_query(F.data.startswith("allusers_page:"))
async def handle_allusers_page(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    page = int(callback.data.split(":")[1])
    db = get_database()
    total = await db.get_all_users_count()
    total_pages = max(1, (total + ALLUSERS_PER_PAGE - 1) // ALLUSERS_PER_PAGE)
    page = max(1, min(page, total_pages))
    offset = (page - 1) * ALLUSERS_PER_PAGE

    users = await db.get_all_users(limit=ALLUSERS_PER_PAGE, offset=offset)
    text = _format_allusers_page(users, page, total_pages)
    keyboard = get_allusers_keyboard(page, total_pages)
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data == "noop")
async def handle_noop(callback: CallbackQuery):
    await callback.answer()


@router.message(Command("togglemulti"))
async def cmd_togglemulti(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    current = await db.is_multi_chapter_enabled()
    new_value = "0" if current else "1"
    await db.set_setting("multi_chapter_enabled", new_value)

    if current:
        await message.answer("❌ Multi Chapter mode has been DISABLED.\n\nUsers can no longer select Multiple Chapters.")
    else:
        await message.answer("✅ Multi Chapter mode has been ENABLED.\n\nUsers can now select Multiple Chapters.")


@router.message(Command("togglemerge"))
async def cmd_togglemerge(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    current = await db.is_merged_images_enabled()
    new_value = "0" if current else "1"
    await db.set_setting("merged_images_enabled", new_value)

    if current:
        await message.answer("❌ Merged Images mode has been DISABLED.\n\nUsers can only use Original Images.")
    else:
        await message.answer("✅ Merged Images mode has been ENABLED.\n\nUsers can choose Merged or Original Images.")


@router.message(Command("togglemode"))
async def cmd_togglemode(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    current = await db.is_bot_public()
    new_value = "private" if current else "public"
    await db.set_setting("bot_mode", new_value)

    if current:
        await message.answer("🔒 Bot mode changed to PRIVATE.\n\nOnly approved users can use the bot.")
    else:
        await message.answer("🌍 Bot mode changed to PUBLIC.\n\nEveryone can use the bot.")


@router.message(Command("toggledownloader"))
async def cmd_toggledownloader(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    settings_dict = await db.get_all_downloader_settings()
    await message.answer(
        get_text("admin_downloaders_header", "en"),
        reply_markup=get_admin_downloader_keyboard(settings_dict)
    )


@router.callback_query(F.data.startswith("toggle_dl:"))
async def handle_toggle_dl(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    downloader_name = callback.data.split(":", 1)[1]
    db = get_database()
    current = await db.is_downloader_multi_enabled(downloader_name)
    await db.set_downloader_multi(downloader_name, not current)

    new_state = "disabled" if current else "enabled"
    await callback.answer(get_text("downloader_toggled", "en").format(
        name=downloader_name,
        status=new_state
    ), show_alert=True)

    settings_dict = await db.get_all_downloader_settings()
    await callback.message.edit_reply_markup(reply_markup=get_admin_downloader_keyboard(settings_dict))


@router.message(Command("extension"))
async def cmd_extension(message: Message):
    if not _is_admin(message.from_user.id):
        await message.answer("Access denied. Admin only.")
        return

    db = get_database()
    source_settings = await db.get_all_source_settings()
    await message.answer(
        get_text("admin_extension_header", "en"),
        reply_markup=get_extension_keyboard(source_settings)
    )


@router.callback_query(F.data.startswith("toggle_source:"))
async def handle_toggle_source(callback: CallbackQuery):
    if not _is_admin(callback.from_user.id):
        await callback.answer("Access denied.", show_alert=True)
        return

    source_name = callback.data.split(":", 1)[1]
    db = get_database()
    current = await db.is_source_enabled(source_name)
    await db.set_source_enabled(source_name, not current)

    new_state = "enabled" if current else "disabled"
    source_display = SOURCE_NAMES.get(source_name, source_name)
    await callback.answer(
        get_text("source_toggled", "en").format(
            name=source_display,
            status=new_state
        ),
        show_alert=True
    )

    source_settings = await db.get_all_source_settings()
    await callback.message.edit_reply_markup(reply_markup=get_extension_keyboard(source_settings))


@router.message(Command("rep"))
async def cmd_rep(message: Message, state: FSMContext):
    if not await _check_access(message):
        return

    lang = await _get_user_lang(message.from_user.id)
    await state.set_state(ReportStates.WAITING_FOR_REPORT)
    await message.answer(get_text("report_prompt", lang))


@router.message(ReportStates.WAITING_FOR_REPORT)
async def handle_report(message: Message, state: FSMContext):
    report_text = message.text
    user_id = message.from_user.id
    username = message.from_user.username or "N/A"
    admin_id = _get_admin_id()
    lang = await _get_user_lang(user_id)

    if admin_id:
        admin_report = (
            "🐛 Bug Report\n\n"
            f"User ID: {user_id}\n"
            f"Username: @{username}\n\n"
            f"Report:\n{report_text}"
        )
        try:
            await bot_instance.send_message(chat_id=admin_id, text=admin_report)
        except Exception as e:
            logger.error(f"Failed to send report to admin: {e}")

    await state.clear()
    await message.answer(get_text("report_sent", lang))


@router.message(F.text.contains("comic.naver.com") | F.text.contains("templetoons.com") | F.text.contains("webtoons.com") | F.text.contains("nyxscans.com") | F.text.contains("rokaricomics.com") | F.text.contains("bbato.com") | F.text.contains("luacomic.org") | F.text.contains("ezmanga.org") | F.text.contains("mangadex.org") | F.text.contains("divascans.org") | F.text.contains("erisscans.com") | F.text.contains("mangafire.to") | F.text.contains("mangalib.me") | F.text.contains("heavenmanga.com") | F.text.contains("remanga.org") | F.text.contains("azorafly.com") | F.text.contains("manhuaplus.com") | F.text.contains("coffeemanga.net") | F.text.contains("violetscans.org") | F.text.contains("rinkocomics.com") | F.text.contains("valirscans.org") | F.text.contains("kaliscan.com") | F.text.contains("mangaball.net"))
async def handle_url(message: Message, state: FSMContext):
    if not await _check_access(message):
        return

    url = message.text.strip()
    db = get_database()
    await db.get_or_create_user(message.from_user.id, message.from_user.username,
                                    message.from_user.first_name)

    lang = await _get_user_lang(message.from_user.id)

    user_jobs = job_queue.get_user_jobs(message.from_user.id)
    active_jobs = [j for j in user_jobs if j.status not in (
        JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED
    )]
    if len(active_jobs) >= settings.MAX_ACTIVE_JOBS_PER_USER:
        await message.answer(get_text("still_processing", lang))
        return

    downloader_name = _detect_downloader(url)
    if downloader_name:
        source_enabled = await db.is_source_enabled(downloader_name)
        if not source_enabled:
            await message.answer(get_text("source_disabled", lang))
            return

    await state.update_data(manga_url=url)
    await state.set_state(DownloadStates.WAITING_FOR_DOWNLOAD_TYPE)

    multi_enabled = await db.is_multi_chapter_enabled()
    if multi_enabled and downloader_name:
        multi_enabled = await db.is_downloader_multi_enabled(downloader_name)

    keyboard = get_download_type_keyboard(multi_enabled=multi_enabled)

    await message.answer(
        f"URL received:\n{url}\n\n{get_text('choose_download_type', lang)}",
        reply_markup=keyboard
    )


def _detect_downloader(url: str) -> Optional[str]:
    url = url.lower()
    mapping = {
        "comic.naver.com": "naver_com",
        "templetoons.com": "temple_com",
        "webtoons.com": "webtoons_com",
        "nyxscans.com": "nyxscans_com",
        "rokaricomics.com": "rokaricomics_com",
        "bbato.com": "bbato_com",
        "luacomic.org": "luacomic_org",
        "ezmanga.org": "ezmanga_org",
        "mangadex.org": "mangadex_org",
        "divascans.org": "divascans_org",
        "erisscans.com": "erisscans_com",
        "mangafire.to": "mangafire_to",
        "mangalib.me": "mangalib_me",
        "heavenmanga.com": "heavenmanga_com",
        "remanga.org": "remanga_org",
        "azorafly.com": "azorafly_com",
        "manhuaplus.com": "manhuaplus_com",
        "coffeemanga.net": "coffeemanga_net",
        "violetscans.org": "violetscans_org",
        "rinkocomics.com": "rinkocomics_com",
        "valirscans.org": "valirscans_org",
        "kaliscan.com": "kaliscan_com",
        "mangaball.net": "mangaball_net",
    }
    for domain, name in mapping.items():
        if domain in url:
            return name
    return None


@router.callback_query(F.data.startswith("dl_type:"))
async def handle_download_type(callback: CallbackQuery, state: FSMContext):
    download_type = callback.data.split(":")[1]
    lang = await _get_user_lang(callback.from_user.id)

    if download_type == "multi":
        db = get_database()
        multi_enabled = await db.is_multi_chapter_enabled()
        if not multi_enabled:
            await callback.answer(
                get_text("multi_disabled", lang),
                show_alert=True
            )
            return

        data = await state.get_data()
        url = data.get("manga_url", "")
        downloader_name = _detect_downloader(url)
        if downloader_name:
            dl_multi = await db.is_downloader_multi_enabled(downloader_name)
            if not dl_multi:
                await callback.answer(
                    get_text("multi_disabled_for_source", lang),
                    show_alert=True
                )
                return

    await state.update_data(download_type=download_type)

    db = get_database()
    merge_enabled = await db.is_merged_images_enabled()

    if not merge_enabled:
        await state.update_data(image_mode="original")
        if download_type == "single":
            await state.set_state(DownloadStates.WAITING_FOR_SINGLE_CHAPTER)
            await callback.message.edit_text(get_text("enter_chapter", lang))
        else:
            await state.set_state(DownloadStates.WAITING_FOR_CHAPTER_RANGE)
            await callback.message.edit_text(get_text("enter_chapter_range", lang))
    else:
        await state.set_state(DownloadStates.WAITING_FOR_IMAGE_MODE)
        await callback.message.edit_text(
            get_text("choose_image_mode", lang),
            reply_markup=get_image_mode_keyboard()
        )

    await callback.answer()


@router.callback_query(F.data.startswith("img_mode:"))
async def handle_image_mode(callback: CallbackQuery, state: FSMContext):
    image_mode = callback.data.split(":")[1]
    lang = await _get_user_lang(callback.from_user.id)

    if image_mode == "merged":
        db = get_database()
        merge_enabled = await db.is_merged_images_enabled()
        if not merge_enabled:
            await callback.answer(
                get_text("merge_disabled", lang),
                show_alert=True
            )
            return

    await state.update_data(image_mode=image_mode)

    data = await state.get_data()
    download_type = data.get("download_type", "single")

    if download_type == "single":
        await state.set_state(DownloadStates.WAITING_FOR_SINGLE_CHAPTER)
        await callback.message.edit_text(get_text("enter_chapter", lang))
    else:
        await state.set_state(DownloadStates.WAITING_FOR_CHAPTER_RANGE)
        await callback.message.edit_text(get_text("enter_chapter_range", lang))

    await callback.answer()


@router.message(DownloadStates.WAITING_FOR_SINGLE_CHAPTER)
async def handle_single_chapter(message: Message, state: FSMContext):
    data = await state.get_data()
    url = data.get("manga_url", "")
    image_mode = data.get("image_mode", "merged")

    start, end, error = parse_chapter_input(message.text, settings.MAX_CHAPTER_RANGE)
    if error:
        await message.answer(f"❌ {error}")
        return

    await create_job(message, state, url, start, end, image_mode)


@router.message(DownloadStates.WAITING_FOR_CHAPTER_RANGE)
async def handle_chapter_range(message: Message, state: FSMContext):
    data = await state.get_data()
    url = data.get("manga_url", "")
    image_mode = data.get("image_mode", "merged")

    start, end, error = parse_chapter_input(message.text, 5)
    if error:
        lang = await _get_user_lang(message.from_user.id)
        await message.answer(get_text("max_chapters_exceeded", lang).format(max=5))
        return

    await create_job(message, state, url, start, end, image_mode)


async def create_job(message: Message, state: FSMContext, url: str, start: int, end: int, image_mode: str = "merged"):
    job_id = f"job_{uuid.uuid4().hex[:8]}"
    user_id = message.from_user.id
    lang = await _get_user_lang(user_id)

    db = get_database()
    await db.create_job(job_id, user_id, url, start, end, image_mode)

    job = Job(
        job_id=job_id,
        user_id=user_id,
        manga_url=url,
        start_chapter=start,
        end_chapter=end,
        image_mode=image_mode,
    )

    added = await job_queue.add_job(job)
    if not added:
        await db.update_job_status(job_id, JobStatus.FAILED.value, error_message="Queue full")
        await message.answer(get_text("queue_full", lang))
        return

    await state.clear()

    range_text = f"Chapter {start}" if start == end else f"Chapters {start}-{end}"
    mode_text = "Merged" if image_mode == "merged" else "Original"
    await message.answer(
        get_text("job_queued", lang).format(
            range_text=range_text,
            mode_text=mode_text,
            job_id=job_id
        ),
        reply_markup=get_job_keyboard(job_id)
    )


@router.callback_query(F.data.startswith("cancel_job:"))
async def handle_cancel_job(callback: CallbackQuery):
    job_id = callback.data.split(":")[1]
    lang = await _get_user_lang(callback.from_user.id)

    if job_queue.cancel_job(job_id):
        db = get_database()
        await db.update_job_status(job_id, JobStatus.CANCELLED.value)
        await callback.message.edit_text(get_text("job_cancelled", lang).format(job_id=job_id[:12]))
    else:
        await callback.answer(get_text("job_cannot_cancel", lang), show_alert=True)

    await callback.answer()


@router.callback_query(F.data == "cancel")
async def handle_cancel_callback(callback: CallbackQuery, state: FSMContext):
    lang = await _get_user_lang(callback.from_user.id)
    await state.clear()
    await callback.message.edit_text(get_text("cancel", lang))
    await callback.answer()


@router.message()
async def handle_unknown(message: Message, state: FSMContext):
    lang = await _get_user_lang(message.from_user.id)
    current_state = await state.get_state()
    if current_state:
        await message.answer(get_text("invalid_input", lang))
    else:
        db = get_database()
        source_list = await _get_source_list_text(lang, db)
        await message.answer(get_text("unsupported_url", lang).format(source_list=source_list))
