TRANSLATIONS = {
    "en": {
        "choose_language": "Please choose your language:",
        "welcome": (
            "Welcome to ManhwaTools Bot!\n\n"
            "Send me a manga/manhwa URL to start downloading.\n\n"
            "Supported websites:\n"
            "{source_list}\n\n"
            "Send the URL of the manga/manhwa you want to download.\n"
            "The bot will automatically detect the source.\n\n"
            "Commands:\n"
            "/tutorial - View example URLs for supported sites\n"
            "/cancel - Cancel current operation\n"
            "/status - Check your jobs\n"
            "/lang - Change language\n"
            "/rep - Report a bug or contact support"
        ),
        "tutorial": (
            "📚 Tutorial - Example URLs\n\n"
            "🔹 Naver Webtoon\n"
            "https://comic.naver.com/webtoon/list?titleId=xxxx\n\n"
            "🔹 Temple Scan\n"
            "https://templetoons.com/comic/example-manga\n\n"
            "🔹 WEBTOON\n"
            "https://www.webtoons.com/en/action/solo-leveling/list?title_no=324530\n\n"
            "🔹 Nyx Scans\n"
            "https://nyxscans.com/series/example-manga\n\n"
            "🔹 RokariComics\n"
            "https://rokaricomics.com/manga/example-manga\n\n"
            "🔹 BBato\n"
            "https://bbato.com/manga/example-manga\n\n"
            "🔹 LuaComic\n"
            "https://luacomic.org/series/example-manga\n\n"
            "🔹 EZManga\n"
            "https://ezmanga.org/series/example-manga\n\n"
            "🔹 MangaDex\n"
            "https://mangadex.org/title/a1c7c817-4e59-43b7-9365-09675a149a6f/one-piece\n\n"
            "🔹 DivaScans\n"
            "https://divascans.org/series/comic/example-manga\n\n"
            "🔹 ErisScans\n"
            "https://erisscans.com/series/example-manga\n\n"
            "🔹 MangaFire\n"
            "https://mangafire.to/title/example.abc123\n\n"
            "🔹 MangaLib\n"
            "https://mangalib.me/ru/manga/example-slug\n\n"
            "🔹 HeavenManga\n"
            "https://heavenmanga.com/manga/example-manga/\n\n"
            "🔹 ReManga\n"
            "https://remanga.org/titles/example-slug\n\n"
            "🔹 AzoraFly\n"
            "https://azorafly.com/series/example-slug\n\n"
            "🔹 ManhuaPlus\n"
            "https://manhuaplus.com/manga/example-manga/\n\n"
            "🔹 CoffeeManga\n"
            "https://coffeemanga.net/manga/example-manga/\n\n"
            "🔹 Violet Scans\n"
            "https://violetscans.org/comics/example-manga\n\n"
            "🔹 Rinko Comics\n"
            "https://rinkocomics.com/comic/example-manga\n\n"
            "🔹 Valir Scans\n"
            "https://valirscans.org/series/example-manga\n\n"
            "🔹 Kaliscan\n"
            "https://kaliscan.com/manga/example-manga/\n\n"
            "🔹 Manga Ball\n"
            "https://mangaball.net/title-detail/example-manga/\n\n"
            "💡 Make sure to send the series/manga page URL, not a chapter URL."
        ),
        "access_denied": "Access denied. You are not authorized to use this bot.",
        "cancel": "Operation cancelled.",
        "active_jobs_cancelled": "Active jobs cancelled.",
        "no_active_jobs": "No active jobs to cancel.",
        "no_jobs_found": "No jobs found.",
        "job_status_header": "Your recent jobs:\n",
        "choose_download_type": "Choose download type:",
        "choose_image_mode": (
            "Choose how you want the images:\n\n"
            "🖼 Merged Images\n"
            "📄 Original Images\n\n"
            "Note: Merging images may take additional processing time."
        ),
        "enter_chapter": "Enter chapter number:\n\nExample: 125",
        "enter_chapter_range": "Enter chapter range:\n\nExample: 100-120\n\nMax 5 chapters at a time.",
        "multi_disabled": "Multi Chapter mode has been disabled by the administrator.",
        "multi_disabled_for_source": "Multi Chapter mode has been disabled for this source.",
        "merge_disabled": "Merged Images mode has been disabled by the administrator.",
        "invalid_input": "Invalid input. Use /cancel to start over.",
        "max_chapters_exceeded": "Maximum {max} chapters allowed in multi-chapter mode.",
        "source_disabled": "This source has been disabled by the administrator.",
        "unsupported_url": (
            "Please send a supported manga/manhwa URL.\n\n"
            "Supported websites:\n"
            "{source_list}\n\n"
            "Send a series/manga URL, not a chapter URL."
        ),
        "job_queued": (
            "⏳ Job queued\n\n"
            "📖 {range_text}\n"
            "🖼 Mode: {mode_text}\n"
            "🆔 {job_id}\n\n"
            "You will receive updates as the job progresses."
        ),
        "job_cancelled": "🚫 Job {job_id}... cancelled",
        "job_cannot_cancel": "Job cannot be cancelled.",
        "queue_full": (
            "❌ Cannot add job.\n"
            "You may have too many active or queued jobs.\n"
            "Use /cancel to cancel existing jobs."
        ),
        "still_processing": (
            "Your previous job is still processing.\n"
            "Please wait or use /cancel to cancel it."
        ),
        "downloading": "⬇️ Downloading chapters {start}-{end}...",
        "downloading_progress": "⬇️ {msg}",
        "processing": "🖼 Processing chapter {num} ({current}/{total})...",
        "compressing": "📦 Creating ZIP for chapter {num}...",
        "sending": "📤 Sending chapter {num} ({current}/{total})...",
        "chapter_sent": "📖 Chapter {num}",
        "chapter_sent_part": "📖 Chapter {num} (Part {part}/{total})",
        "download_failed": "❌ Download failed\nReason: {error}",
        "unexpected_error": "❌ Unexpected error\nReason: {error}",
        "completed": (
            "✅ Completed in {elapsed}s\n"
            "📚 {title}\n"
            "📖 Chapters {start}-{end} ({total} chapters)"
        ),
        "report_prompt": "Please describe the bug or problem you are experiencing.",
        "report_sent": (
            "Thank you! Your report has been sent to the administrator.\n"
            "We will get back to you soon."
        ),
        "lang_changed": "Language changed to English.",
        "skipped_locked": "⚠️ {count} chapters were skipped because they are locked.",
        "admin_downloaders_header": "⚙️ Downloader Multi-Chapter Settings\n\nGreen = Enabled | Red = Disabled\n\nToggle multi-chapter download for each source:",
        "downloader_toggled": "✅ {name} multi-chapter: {status}",
        "admin_extension_header": "🔌 Extension/Source Management\n\n🟢 = Enabled | 🔴 = Disabled\n\nToggle sources on/off:",
        "source_toggled": "✅ {name}: {status}",
        "recent_downloads_header": "📋 Recent Downloads:\n",
        "no_recent_downloads": "No completed downloads found.",
        "admin_recent_section": "\n\n📋 Recent Downloads (Last 10):\n",
    },
    "fa": {
        "choose_language": "لطفا زبان خود را انتخاب کنید:",
        "welcome": (
            "به ربات ManhwaTools خوش آمدید!\n\n"
            "یک URL مانگا/مانهوا برای دانلود ارسال کنید.\n\n"
            "وبسایت‌های پشتیبانی شده:\n"
            "{source_list}\n\n"
            "URL مانگا/مانهوا مورد نظر خود را ارسال کنید.\n"
            "ربات منبع را به صورت خودکار تشخیص می‌دهد.\n\n"
            "دستورات:\n"
            "/tutorial - مشاهده URLهای نمونه برای سایت‌های پشتیبانی شده\n"
            "/cancel - لغو عملیات جاری\n"
            "/status - بررسی وضعیت کارها\n"
            "/lang - تغییر زبان\n"
            "/rep - گزارش باگ یا تماس با پشتیبانی"
        ),
        "tutorial": (
            "📚 آموزش - URLهای نمونه\n\n"
            "🔹 Naver Webtoon\n"
            "https://comic.naver.com/webtoon/list?titleId=xxxx\n\n"
            "🔹 Temple Scan\n"
            "https://templetoons.com/comic/example-manga\n\n"
            "🔹 WEBTOON\n"
            "https://www.webtoons.com/en/action/solo-leveling/list?title_no=324530\n\n"
            "🔹 Nyx Scans\n"
            "https://nyxscans.com/series/example-manga\n\n"
            "🔹 RokariComics\n"
            "https://rokaricomics.com/manga/example-manga\n\n"
            "🔹 BBato\n"
            "https://bbato.com/manga/example-manga\n\n"
            "🔹 LuaComic\n"
            "https://luacomic.org/series/example-manga\n\n"
            "🔹 EZManga\n"
            "https://ezmanga.org/series/example-manga\n\n"
            "🔹 MangaDex\n"
            "https://mangadex.org/title/a1c7c817-4e59-43b7-9365-09675a149a6f/one-piece\n\n"
            "🔹 DivaScans\n"
            "https://divascans.org/series/comic/example-manga\n\n"
            "🔹 ErisScans\n"
            "https://erisscans.com/series/example-manga\n\n"
            "🔹 MangaFire\n"
            "https://mangafire.to/title/example.abc123\n\n"
            "🔹 MangaLib\n"
            "https://mangalib.me/ru/manga/example-slug\n\n"
            "🔹 HeavenManga\n"
            "https://heavenmanga.com/manga/example-manga/\n\n"
            "🔹 ReManga\n"
            "https://remanga.org/titles/example-slug\n\n"
            "🔹 AzoraFly\n"
            "https://azorafly.com/series/example-slug\n\n"
            "🔹 ManhuaPlus\n"
            "https://manhuaplus.com/manga/example-manga/\n\n"
            "🔹 CoffeeManga\n"
            "https://coffeemanga.net/manga/example-manga/\n\n"
            "🔹 Violet Scans\n"
            "https://violetscans.org/comics/example-manga\n\n"
            "🔹 Rinko Comics\n"
            "https://rinkocomics.com/comic/example-manga\n\n"
            "🔹 Valir Scans\n"
            "https://valirscans.org/series/example-manga\n\n"
            "🔹 Kaliscan\n"
            "https://kaliscan.com/manga/example-manga/\n\n"
            "🔹 Manga Ball\n"
            "https://mangaball.net/title-detail/example-manga/\n\n"
            "💡 حتماً URL صفحه مانگا/مانهوا را ارسال کنید، نه URL چپتر."
        ),
        "access_denied": "دسترسی غیرمجاز. شما اجازه استفاده از این ربات را ندارید.",
        "cancel": "عملیات لغو شد.",
        "active_jobs_cancelled": "کارهای فعال لغو شدند.",
        "no_active_jobs": "کار فعالی برای لغو وجود ندارد.",
        "no_jobs_found": "هیچ کاری یافت نشد.",
        "job_status_header": "کارهای اخیر شما:\n",
        "choose_download_type": "نوع دانلود را انتخاب کنید:",
        "choose_image_mode": (
            "نحوه نمایش تصاویر را انتخاب کنید:\n\n"
            "🖼 تصاویر ادغام شده\n"
            "📄 تصاویر اصلی\n\n"
            "توجه: ادغام تصاویر ممکن است زمان پردازش بیشتری نیاز داشته باشد."
        ),
        "enter_chapter": "شماره چپتر را وارد کنید:\n\nمثال: 125",
        "enter_chapter_range": "محدوده چپتر را وارد کنید:\n\nمثال: 100-120\n\nحداکثر 5 چپتر در هر درخواست.",
        "multi_disabled": "حالت چند چپتر توسط مدیر غیرفعال شده است.",
        "multi_disabled_for_source": "حالت چند چپتر برای این منبع غیرفعال شده است.",
        "merge_disabled": "حالت تصاویر ادغام شده توسط مدیر غیرفعال شده است.",
        "invalid_input": "ورودی نامعتبر است. برای شروع مجدد /cancel را بزنید.",
        "max_chapters_exceeded": "حداکثر {max} چپتر در حالت چند چپتر مجاز است.",
        "source_disabled": "این منبع توسط مدیر غیرفعال شده است.",
        "unsupported_url": (
            "لطفا یک URL مانگا/مانهوا پشتیبانی شده ارسال کنید.\n\n"
            "وبسایت‌های پشتیبانی شده:\n"
            "{source_list}\n\n"
            "URL صفحه مانگا/مانهوا را ارسال کنید، نه URL چپتر."
        ),
        "job_queued": (
            "⏳ کار در صف قرار گرفت\n\n"
            "📖 {range_text}\n"
            "🖼 حالت: {mode_text}\n"
            "🆔 {job_id}\n\n"
            "در حین پیشرفت کار به شما اطلاع رسانی خواهد شد."
        ),
        "job_cancelled": "🚫 کار {job_id}... لغو شد",
        "job_cannot_cancel": "کار قابل لغو نیست.",
        "queue_full": (
            "❌ اضافه کردن کار ممکن نیست.\n"
            "ممکن است کارهای فعال یا در صف زیادی داشته باشید.\n"
            "برای لغو کارهای موجود /cancel را بزنید."
        ),
        "still_processing": (
            "کار قبلی شما هنوز در حال پردازش است.\n"
            "لطفا صبر کنید یا /cancel را بزنید."
        ),
        "downloading": "⬇️ در حال دانلود چپترهای {start}-{end}...",
        "downloading_progress": "⬇️ {msg}",
        "processing": "🖼 در حال پردازش چپتر {num} ({current}/{total})...",
        "compressing": "📦 در حال ایجاد ZIP برای چپتر {num}...",
        "sending": "📤 در حال ارسال چپتر {num} ({current}/{total})...",
        "chapter_sent": "📖 چپتر {num}",
        "chapter_sent_part": "📖 چپتر {num} (بخش {part}/{total})",
        "download_failed": "❌ دانلود ناموفق بود\nدلیل: {error}",
        "unexpected_error": "❌ خطای غیرمنتظره\nدلیل: {error}",
        "completed": (
            "✅ در {elapsed} ثانیه تکمیل شد\n"
            "📚 {title}\n"
            "📖 چپترهای {start}-{end} ({total} چپتر)"
        ),
        "report_prompt": "لطفا باگ یا مشکلی که تجربه کرده‌اید را توضیح دهید.",
        "report_sent": (
            "متشکرم! گزارش شما به مدیر ارسال شد.\n"
            "به زودی با شما تماس خواهیم گرفت."
        ),
        "lang_changed": "زبان به فارسی تغییر کرد.",
        "skipped_locked": "⚠️ {count} چپتر به دلیل قفل بودن رد شدند.",
        "admin_downloaders_header": "⚙️ تنظیمات چند چپتر دانلودرها\n\nسبز = فعال | قرمز = غیرفعال\n\nفعال/غیرفعال کردن دانلود چند چپتر برای هر منبع:",
        "downloader_toggled": "✅ {name} چند چپتر: {status}",
        "admin_extension_header": "🔌 مدیریت افزونه‌ها/منابع\n\n🟢 = فعال | 🔴 = غیرفعال\n\nفعال/غیرفعال کردن منابع:",
        "source_toggled": "✅ {name}: {status}",
        "recent_downloads_header": "📋 دانلودهای اخیر:\n",
        "no_recent_downloads": "هیچ دانلود تکمیل شده‌ای یافت نشد.",
        "admin_recent_section": "\n\n📋 دانلودهای اخیر (۱۰ مورد آخر):\n",
    },
}


def get_text(key: str, lang: str = "en") -> str:
    return TRANSLATIONS.get(lang, TRANSLATIONS["en"]).get(key, TRANSLATIONS["en"].get(key, key))
