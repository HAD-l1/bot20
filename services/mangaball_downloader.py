import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional, Callable
from urllib.parse import urlparse

import aiohttp
import httpx
from bs4 import BeautifulSoup

from config.settings import settings

logger = logging.getLogger(__name__)


class MangaBallDownloadError(Exception):
    pass


class MangaBallChapterNotFoundError(Exception):
    pass


class MangaBallInvalidURLError(Exception):
    pass


class MangaBallDownloader:
    BASE_URL = "https://mangaball.net"
    SITE_LANG = ["en"]

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT
        self._csrf: Optional[str] = None
        self._client: Optional[httpx.AsyncClient] = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers=self.headers,
            )
        return self._client

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        if "mangaball" not in hostname:
            raise MangaBallInvalidURLError(f"Not a valid MangaBall URL: {url}")
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 2 and path_parts[0] == "title-detail":
            return path_parts[1]
        if path_parts:
            return path_parts[-1]
        raise MangaBallInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def _extract_title_id(self, slug: str) -> str:
        parts = slug.rsplit("-", 1)
        if len(parts) > 1 and len(parts[-1]) == 24:
            return parts[-1]
        return slug

    async def _update_csrf(self, html: Optional[str] = None) -> None:
        if html:
            match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', html)
            if match:
                self._csrf = match.group(1)
                return
        client = self._get_client()
        try:
            resp = await client.get(self.BASE_URL)
            match = re.search(r'<meta\s+name="csrf-token"\s+content="([^"]+)"', resp.text)
            if match:
                self._csrf = match.group(1)
        except Exception as e:
            logger.warning(f"[ MANGABALL ] Failed to fetch CSRF token: {e}")

    def _get_csrf(self) -> str:
        if not self._csrf:
            raise MangaBallDownloadError("CSRF token not found")
        return self._csrf

    def _get_api_headers(self) -> dict:
        h = self.headers.copy()
        h["X-Requested-With"] = "XMLHttpRequest"
        h["X-CSRF-TOKEN"] = self._get_csrf()
        return h

    async def _fetch_manga_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/title-detail/{slug}/"
        client = self._get_client()
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            await self._update_csrf(resp.text)
            return resp.text
        except httpx.HTTPStatusError as e:
            raise MangaBallDownloadError(f"HTTP error: {e.response.status_code}")
        except Exception as e:
            raise MangaBallDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("#comicDetail h6")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        title_el = soup.select_one("h1")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        og = soup.select_one("meta[property='og:title']")
        if og and og.get("content"):
            return re.sub(r'[<>:"/\\|?*]', "-", og["content"])
        return "Unknown"

    async def _fetch_chapters(self, slug: str, html: str = "") -> list[dict]:
        title_id = self._extract_title_id(slug)

        if not title_id or len(title_id) != 24:
            if html:
                match = re.search(r'titleId\s*=\s*[`"\']([a-f0-9]{24})[`"\']', html)
                if match:
                    title_id = match.group(1)

        if not title_id or len(title_id) != 24:
            raise MangaBallDownloadError(f"Could not extract valid title ID for {slug}")

        api_headers = self._get_api_headers()
        api_headers["Content-Type"] = "application/x-www-form-urlencoded"

        form_data = f"title_id={title_id}"
        client = self._get_client()
        try:
            resp = await client.post(
                f"{self.BASE_URL}/api/v1/chapter/chapter-listing-by-title-id/",
                headers=api_headers,
                content=form_data.encode("utf-8"),
            )
            if resp.status_code != 200:
                raise MangaBallDownloadError(f"Chapter API returned {resp.status_code}")
            data = resp.json()
        except MangaBallDownloadError:
            raise
        except Exception as e:
            raise MangaBallDownloadError(f"Failed to fetch chapters: {e}")

        chapters = []
        all_chapters = data.get("ALL_CHAPTERS", [])
        for container in all_chapters:
            number = container.get("number_float", 0)
            ch_num = float(number) if number else 0
            translations = container.get("translations", [])
            for tr in translations:
                tr_lang = tr.get("language", "")
                if tr_lang not in self.SITE_LANG:
                    continue
                tr_id = tr.get("id", "")
                tr_name = tr.get("name", "")
                volume = tr.get("volume", 0)
                ch_num_str = str(ch_num).rstrip("0").rstrip(".") if ch_num == int(ch_num) else str(ch_num)
                name_parts = []
                vol = float(volume) if volume else 0
                if vol > 0:
                    vol_str = str(vol).rstrip("0").rstrip(".")
                    name_parts.append(f"Vol. {vol_str}")
                if tr_name and ch_num_str in tr_name:
                    name_parts.append(tr_name.strip())
                else:
                    name_parts.append(f"Ch. {ch_num_str}")
                    if tr_name:
                        name_parts.append(tr_name.strip())
                name = " ".join(name_parts)
                chapters.append({
                    "url": tr_id,
                    "name": name,
                    "number": ch_num,
                })

        return chapters

    def _filter_chapters(self, chapters: list[dict], start: int, end: int) -> list[dict]:
        filtered = [ch for ch in chapters if start <= ch["number"] <= end]
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_id: str) -> list[str]:
        chapter_url = f"{self.BASE_URL}/chapter-detail/{chapter_id}/"

        client = self._get_client()
        try:
            resp = await client.get(chapter_url)
            resp.raise_for_status()
            html = resp.text
            await self._update_csrf(html)
        except httpx.HTTPStatusError as e:
            raise MangaBallDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
        except Exception as e:
            raise MangaBallDownloadError(f"Failed to fetch chapter: {e}")

        images = []
        script_text = "\n".join(
            s.string or "" for s in BeautifulSoup(html, "html.parser").select("script")
        )

        match = re.search(r'const\s+chapterImages\s*=\s*JSON\.parse\(`([^`]+)`\)', script_text)
        if match:
            try:
                arr = json.loads(match.group(1))
                if isinstance(arr, list):
                    for img in arr:
                        if isinstance(img, str) and img.strip():
                            images.append(img.strip())
            except json.JSONDecodeError:
                pass

        if not images:
            match = re.search(r'chapterImages\s*=\s*(\[.*?\])', script_text)
            if match:
                try:
                    arr = json.loads(match.group(1))
                    for img in arr:
                        if isinstance(img, str) and img.strip():
                            images.append(img.strip())
                except json.JSONDecodeError:
                    pass

        if not images:
            soup = BeautifulSoup(html, "html.parser")
            for img in soup.select("img.chapter-image, .chapter-images img, .reading-content img"):
                src = (img.get("data-src") or img.get("src") or "").strip()
                if src and src.startswith("http"):
                    images.append(src)

        return images

    async def _download_image(self, session: aiohttp.ClientSession, url: str,
                              output_path: Path, semaphore: asyncio.Semaphore) -> Optional[Path]:
        async with semaphore:
            for attempt in range(5):
                try:
                    async with session.get(url, headers=self.headers,
                                          timeout=aiohttp.ClientTimeout(total=self.timeout)) as resp:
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

    async def _download_images(self, image_urls: list[str], output_dir: Path) -> list[Path]:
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

    async def download_chapters(self, manga_url: str, start_chapter: int, end_chapter: int,
                                output_dir: str, progress_callback: Optional[Callable] = None) -> dict:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        slug = self._extract_slug(manga_url)
        logger.info(f"[ MANGABALL ] Fetching manga details for slug: {slug}")
        if progress_callback:
            await progress_callback("Fetching manga details...")
        html = await self._fetch_manga_page(slug)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(slug, html)
        if not all_chapters:
            raise MangaBallDownloadError(f"No chapters found for {title}")
        logger.info(f"[ MANGABALL ] Found {len(all_chapters)} total chapters for '{title}'")
        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)
        if not chapters:
            raise MangaBallChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")
        logger.info(f"[ MANGABALL ] {len(chapters)} chapters to download")
        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_id = ch["url"]
            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages...")
            logger.info(f"[ MANGABALL ] Downloading chapter {chapter_num}")
            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except MangaBallDownloadError as e:
                logger.warning(f"[ MANGABALL ] Skipping chapter {chapter_num}: {e}")
                continue
            if not image_urls:
                logger.warning(f"[ MANGABALL ] Chapter {chapter_num} has no pages, skipping")
                continue
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images...")
            downloaded = await self._download_images(image_urls, chapter_dir)
            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ MANGABALL ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ MANGABALL ] Chapter {chapter_num}: No images downloaded")
        return {"title": title, "chapter_paths": chapter_paths}
