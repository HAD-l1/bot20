import asyncio
import base64
import gc
import logging
import re
from pathlib import Path
from typing import Optional, Callable
from urllib.parse import urlparse, urlencode, parse_qs

import aiohttp
import httpx

from config.settings import settings

logger = logging.getLogger(__name__)


class MangaFireDownloadError(Exception):
    pass


class MangaFireChapterNotFoundError(Exception):
    pass


class MangaFireInvalidURLError(Exception):
    pass


class VrfSigner:
    TABLE_1 = "yINlmUNho8VYJT+ibTIP+9ESiULpVEtMOoD6U6lRE0R/xwXo/Xp9NrUgC4cw/Lmo33vUyjUE40kUoEWIr/fxfNNcq2s79ShQ5NhNrFnJ4hXPwOu/SuXzIbuTQKGFvfm08E9jvCfqAtoDqvQq3dVWPQFmJjgvkISBeXY3BgANR+yVnjGbcxZ47d6kLNfZPIayTq3/YGySb1KuVZodWp/WGNAO5pfMcpaK53Hhs0allBszaMaxuouOwdxbwgxIw6YunSsXjI05Yi0j9j4eHKfSXR8Ifo/Od+8iamRfCXTyvm7NGRGYdcQ0ywcK/u6RXhrbcCm4t2eCtrDgQVecJGkQ+A=="
    KEY_1 = "0Ec58JOY3uBzJK9m3zqIOpdlF7UFiax9DmA="
    IV_1 = 0x5A

    TABLE_2 = "IUFltCxD3Oc2cwCgkJffthaOg9cgPUb0LgW6H/VtfcF0kc5F25t+aWj6JH9VOhOaY0rAFdUxlDnl5BLNvwEJvQtP5qcw7vdb/K+chnbwnspSHT8mz5lqwz41TezG0hkO06FTjJZhsyNuFLDpD2ZZxQj/QIRcF90zpmQ7Byu483WsQqUE0C342HL+JXngRB6fRzxRyVTaKu83h7UYTJ0QMt6ixFh6S3F8gqkKwrGTL3jHNBsD45UnifK8+RGtishQV2K3rujLKEkiZxpr2dYcudFW4oFsDKhad3CLBvuyTqsCo4B7mL5IKQ1vXo/MOOvq1I1d8ar9X6Ttu5KF4fZgiA=="
    KEY_2 = "AAdjb1iPY8CiDmq9H34tKTBF8a3oDQ=="
    IV_2 = 0x35

    TABLE_3 = "NQHlu1/wVO5EmkwQymF810qqY2xG1k2obcas4Z9mCsPEIFl9pRIjFxbJ7ybMHbBckT5Ton85E0FOeHezbh/mjlEYpmpnlXOS8dgrqeq2KfxImTh1YK9y0PeMNhzA1OQzSY9brYOJq/l2QnE/hwOeZIhPixVSKIUlDb5vLcH6RWKxkIEMuP0bDwIqQ71AJJaEaMJL7A6YtyIwoRT+L5v4aZzodN/0+3nOGsfblFjgxSfPzVDjNFeNl5P26+kEC/8AHgdrpAbt3hHz3HrRN1Y6e+JHgF7ncFWnoF0y3THL1S71WgWGCa6KtSzTCCG58n68nTyj2T3Sshk7utqCtMi/ZQ=="
    KEY_3 = "DELOJgPsVaCcblDtTGMdHzM="
    IV_3 = 0xBA

    def __init__(self):
        self._tables = []
        self._keys = []
        self._ivs = []
        for table_b64, key_b64, iv in [
            (self.TABLE_1, self.KEY_1, self.IV_1),
            (self.TABLE_2, self.KEY_2, self.IV_2),
            (self.TABLE_3, self.KEY_3, self.IV_3),
        ]:
            self._tables.append(base64.b64decode(table_b64))
            self._keys.append(base64.b64decode(key_b64))
            self._ivs.append(iv)

    def sign(self, path: str) -> str:
        data = path.encode("utf-8")

        for table, key, iv in zip(self._tables, self._keys, self._ivs):
            data = self._encrypt_stage(data, table, key, iv)

        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    def _encrypt_stage(self, data: bytes, table: bytes, key: bytes, iv: int) -> bytes:
        out = bytearray(len(data))
        prev = iv
        key_size = len(key)

        for i in range(len(data)):
            prev = table[(data[i] ^ key[i % key_size] ^ prev) & 0xFF]
            out[i] = prev

        return bytes(out)

    def sign_api_url(self, url: str) -> str:
        parsed = urlparse(url)
        path = parsed.path
        if path.startswith("/api"):
            path = path[4:]

        params = parse_qs(parsed.query, keep_blank_values=True)
        sorted_params = []
        for key in sorted(params.keys()):
            for value in params[key]:
                sorted_params.append((key, value))

        query_string = ""
        if sorted_params:
            parts = []
            for key, value in sorted_params:
                parts.append(f"{key}={value}")
            query_string = "?" + "&".join(parts)

        sign_path = path + query_string
        vrf = self.sign(sign_path)

        sep = "&" if "?" in url else "?"
        return f"{url}{sep}vrf={vrf}"


class MangaFireDownloader:
    BASE_URL = "https://mangafire.to"
    API_URL = "https://mangafire.to/api"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Accept"] = "application/json"
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT
        self.vrf_signer = VrfSigner()

    def _extract_hid(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "mangafire.to" not in (parsed.hostname or ""):
            raise MangaFireInvalidURLError(f"Not a valid MangaFire URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "title":
            last_part = path_parts[1]
            if "." in last_part:
                return last_part.split(".")[-1]
            if "-" in last_part:
                return last_part.split("-")[0]
            return last_part

        raise MangaFireInvalidURLError(f"Cannot extract manga HID from URL: {url}")

    def _validate_series_url(self, url: str) -> None:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "chapter":
            raise MangaFireInvalidURLError(
                "This appears to be a chapter URL. Please provide a series/manga URL instead."
            )

    async def _api_get(self, endpoint: str, params: Optional[dict] = None) -> dict:
        url = f"{self.API_URL}{endpoint}"
        if params:
            query = urlencode(params)
            url = f"{url}?{query}"

        signed_url = self.vrf_signer.sign_api_url(url)

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(signed_url, headers=self.headers)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                raise MangaFireDownloadError(f"HTTP error: {e.response.status_code}")
            except Exception as e:
                raise MangaFireDownloadError(f"Failed to fetch: {e}")

    async def _fetch_manga_details(self, hid: str) -> dict:
        data = await self._api_get(f"/titles/{hid}")
        return data.get("data", {})

    async def _fetch_chapters(self, hid: str) -> list[dict]:
        all_chapters = []
        page = 1

        while True:
            data = await self._api_get(
                f"/titles/{hid}/chapters",
                params={
                    "language": "en",
                    "sort": "number",
                    "order": "desc",
                    "page": str(page),
                    "limit": "200",
                }
            )

            items = data.get("items", [])
            all_chapters.extend(items)

            meta = data.get("meta", {})
            last_page = meta.get("lastPage", 1)
            if page >= last_page:
                break
            page += 1

        return all_chapters

    async def _fetch_page_images(self, chapter_id: str) -> list[str]:
        data = await self._api_get(f"/chapters/{chapter_id}")
        pages = data.get("data", {}).get("pages", [])
        return [p.get("url", "") for p in pages if p.get("url")]

    def _filter_chapters(
        self, chapters: list[dict], start: int, end: int
    ) -> list[dict]:
        filtered = []
        for ch in chapters:
            num = ch.get("number")
            if num is None:
                continue
            try:
                num = float(num)
            except (ValueError, TypeError):
                continue
            if start <= num <= end:
                filtered.append(ch)
        filtered.sort(key=lambda x: float(x.get("number", 0)))
        return filtered

    async def _download_image(
        self,
        session: aiohttp.ClientSession,
        url: str,
        output_path: Path,
        semaphore: asyncio.Semaphore,
    ) -> Optional[Path]:
        async with semaphore:
            for attempt in range(5):
                try:
                    async with session.get(
                        url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=self.timeout)
                    ) as resp:
                        if resp.status == 200:
                            content = await resp.read()
                            output_path.parent.mkdir(parents=True, exist_ok=True)
                            output_path.write_bytes(content)
                            return output_path
                        elif resp.status >= 500:
                            await asyncio.sleep(2 ** attempt)
                        else:
                            return None
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    await asyncio.sleep(2 ** attempt)
            return None

    async def _download_images(
        self, image_urls: list[str], output_dir: Path
    ) -> list[Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        semaphore = asyncio.Semaphore(self.max_concurrent)
        downloaded = []

        async with aiohttp.ClientSession() as session:
            tasks = []
            for idx, img_url in enumerate(image_urls):
                ext = ".jpg"
                clean = img_url.split("?")[0]
                if "." in clean.split("/")[-1]:
                    ext = "." + clean.split("/")[-1].rsplit(".", 1)[-1]
                output_path = output_dir / f"{idx + 1:03d}{ext}"
                tasks.append(self._download_image(session, img_url, output_path, semaphore))

            results = await asyncio.gather(*tasks)
            for r in results:
                if r is not None:
                    downloaded.append(r)

        return sorted(downloaded)

    async def download_chapters(
        self,
        manga_url: str,
        start_chapter: int,
        end_chapter: int,
        output_dir: str,
        progress_callback: Optional[Callable] = None,
    ) -> dict:
        self._validate_series_url(manga_url)

        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        hid = self._extract_hid(manga_url)
        logger.info(f"[MANGAFIRE] Fetching manga details for HID: {hid}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        details = await self._fetch_manga_details(hid)
        title = details.get("title", "Unknown")

        all_chapters = await self._fetch_chapters(hid)

        if not all_chapters:
            raise MangaFireDownloadError(f"No chapters found for {title}")

        logger.info(f"[MANGAFIRE] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise MangaFireChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[MANGAFIRE] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = float(ch.get("number", 0))
            chapter_id = str(ch.get("id", ""))

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[MANGAFIRE] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except MangaFireDownloadError as e:
                logger.warning(f"[MANGAFIRE] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[MANGAFIRE] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[MANGAFIRE] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[MANGAFIRE] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
