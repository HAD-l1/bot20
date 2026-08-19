from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_download_type_keyboard(multi_enabled: bool = True) -> InlineKeyboardMarkup:
    if multi_enabled:
        return InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="Single Chapter", callback_data="dl_type:single"),
                InlineKeyboardButton(text="Multiple Chapters", callback_data="dl_type:multi")
            ]
        ])
    else:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Single Chapter", callback_data="dl_type:single")]
        ])


def get_image_mode_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Merged Images", callback_data="img_mode:merged"),
            InlineKeyboardButton(text="Original Images", callback_data="img_mode:original")
        ]
    ])


def get_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Cancel", callback_data="cancel")]
    ])


def get_job_keyboard(job_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Cancel Job", callback_data=f"cancel_job:{job_id}")]
    ])


def get_admin_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Restart Bot", callback_data="restart_bot")]
    ])


DOWNLOADER_NAMES = [
    ("naver_com", "Naver"),
    ("temple_com", "Temple"),
    ("webtoons_com", "Webtoon"),
    ("nyxscans_com", "Nyx"),
    ("rokaricomics_com", "Rokari"),
    ("bbato_com", "BBato"),
    ("luacomic_org", "Lua"),
    ("ezmanga_org", "EZManga"),
    ("mangadex_org", "MangaDex"),
    ("divascans_org", "DivaScans"),
    ("erisscans_com", "ErisScans"),
    ("mangafire_to", "MangaFire"),
    ("mangalib_me", "MangaLib"),
    ("heavenmanga_com", "HeavenManga"),
    ("remanga_org", "ReManga"),
    ("azorafly_com", "AzoraFly"),
    ("manhuaplus_com", "ManhuaPlus"),
    ("coffeemanga_net", "CoffeeManga"),
    ("violetscans_org", "VioletScans"),
    ("rinkocomics_com", "RinkoComics"),
    ("valirscans_org", "ValirScans"),
    ("kaliscan_com", "Kaliscan"),
    ("mangaball_net", "MangaBall"),
]


SOURCE_NAMES = {
    "naver_com": "Naver Webtoon",
    "temple_com": "Temple Scan",
    "webtoons_com": "WEBTOON",
    "nyxscans_com": "Nyx Scans",
    "rokaricomics_com": "RokariComics",
    "bbato_com": "BBato",
    "luacomic_org": "LuaComic",
    "ezmanga_org": "EZManga",
    "mangadex_org": "MangaDex",
    "divascans_org": "DivaScans",
    "erisscans_com": "ErisScans",
    "mangafire_to": "MangaFire",
    "mangalib_me": "MangaLib",
    "heavenmanga_com": "HeavenManga",
    "remanga_org": "ReManga",
    "azorafly_com": "AzoraFly",
    "manhuaplus_com": "ManhuaPlus",
    "coffeemanga_net": "CoffeeManga",
    "violetscans_org": "Violet Scans",
    "rinkocomics_com": "Rinko Comics",
    "valirscans_org": "Valir Scans",
    "kaliscan_com": "Kaliscan",
    "mangaball_net": "Manga Ball",
}


def get_admin_downloader_keyboard(settings: dict) -> InlineKeyboardMarkup:
    buttons = []
    for key, name in DOWNLOADER_NAMES:
        enabled = settings.get(key, True)
        icon = "✅" if enabled else "❌"
        buttons.append([InlineKeyboardButton(
            text=f"{icon} {name}",
            callback_data=f"toggle_dl:{key}"
        )])
    buttons.append([InlineKeyboardButton(text="🔄 Back", callback_data="admin_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="English", callback_data="set_language:en"),
            InlineKeyboardButton(text="فارسی", callback_data="set_language:fa")
        ]
    ])


def get_extension_keyboard(source_settings: dict) -> InlineKeyboardMarkup:
    buttons = []
    for key, name in DOWNLOADER_NAMES:
        enabled = source_settings.get(key, True)
        icon = "🟢" if enabled else "🔴"
        buttons.append([InlineKeyboardButton(
            text=f"{icon} {name}",
            callback_data=f"toggle_source:{key}"
        )])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_allusers_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    buttons = []
    if total_pages > 1:
        row = []
        if page > 1:
            row.append(InlineKeyboardButton(
                text="⬅️ Prev",
                callback_data=f"allusers_page:{page - 1}"
            ))
        row.append(InlineKeyboardButton(
            text=f"{page}/{total_pages}",
            callback_data="noop"
        ))
        if page < total_pages:
            row.append(InlineKeyboardButton(
                text="Next ➡️",
                callback_data=f"allusers_page:{page + 1}"
            ))
        buttons.append(row)
    return InlineKeyboardMarkup(inline_keyboard=buttons)
