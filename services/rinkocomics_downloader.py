import asyncio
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


class RinkoComicsDownloadError(Exception):
    pass


class RinkoComicsChapterNotFoundError(Exception):
    pass


class RinkoComicsInvalidURLError(Exception):
    pass


class RinkoComicsDownloader:
    BASE_URL = "https://rinkocomics.com"
    NONCE_REGEX = re.compile(
        r'comicworld_ajax\s*=\s*\{[^}]*"nonce"\s*:\s*"([^"]+)"'
    )

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        if "rinkocomics" not in hostname:
            raise RinkoComicsInvalidURLError(f"Not a valid RinkoComics URL: {url}")
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 2 and path_parts[0] == "comic":
            return path_parts[1]
        if path_parts:
            return path_parts[-1]
        raise RinkoComicsInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/comic/{slug}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise RinkoComicsDownloadError(f"HTTP error: {e.response.status_code}")
            except Exception as e:
                raise RinkoComicsDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one(".comic-info-upper h1, h1")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        og = soup.select_one("meta[property='og:title']")
        if og and og.get("content"):
            return re.sub(r'[<>:"/\\|?*]', "-", og["content"])
        return "Unknown"

    def _extract_comic_id(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        btn = soup.select_one("#loadMoreChaptersBtn")
        if btn:
            return btn.get("data-comic-id", "")
        return ""

    def _extract_nonce(self, html: str) -> str:
        match = self.NONCE_REGEX.search(html)
        return match.group(1) if match else ""

    def _parse_chapter_elements(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        chapters = []
        for li in soup.select("li.chapter"):
            permalink = li.get("data-permalink", "").strip()
            a_tag = li.select_one("a")
            href = a_tag.get("href", "") if a_tag else ""
            url = permalink if permalink else href
            if not url or url == "#":
                continue
            if url.startswith("http"):
                url = url.replace(self.BASE_URL, "")
            if not url.startswith("/"):
                url = f"/{url}"
            name_el = li.select_one(".chapter-number")
            name = name_el.get_text(strip=True) if name_el else li.get("data-title", "")
            if not name:
                name = a_tag.get_text(strip=True) if a_tag else ""
            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name)
            ch_num = float(num_match.group(1)) if num_match else 0
            chapters.append({"url": url, "name": name or f"Chapter {ch_num}", "number": ch_num})
        return chapters

    async def _fetch_chapters(self, slug: str, html: str) -> list[dict]:
        chapters = self._parse_chapter_elements(html)
        if not chapters:
            return chapters

        comic_id = self._extract_comic_id(html)
        nonce = self._extract_nonce(html)
        if not comic_id or not nonce:
            return chapters

        offset = len(chapters)
        ajax_headers = self.headers.copy()
        ajax_headers["X-Requested-With"] = "XMLHttpRequest"
        ajax_headers["Content-Type"] = "application/x-www-form-urlencoded"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            while True:
                form_data = (
                    f"action=load_more_chapters&nonce={nonce}"
                    f"&comic_id={comic_id}&offset={offset}"
                )
                try:
                    resp = await client.post(
                        f"{self.BASE_URL}/wp-admin/admin-ajax.php",
                        headers=ajax_headers,
                        content=form_data,
                    )
                    if resp.status_code != 200:
                        break
                    data = resp.json()
                    if not data.get("success"):
                        break
                    result_html = data.get("data", {}).get("html", "")
                    if not result_html.strip():
                        break
                    new_chapters = self._parse_chapter_elements(result_html)
                    if not new_chapters:
                        break
                    existing_urls = {ch["url"] for ch in chapters}
                    for ch in new_chapters:
                        if ch["url"] not in existing_urls:
                            chapters.append(ch)
                            existing_urls.add(ch["url"])
                    offset += 10
                except Exception as e:
                    logger.warning(f"[ RINKOCOMICS ] AJAX error fetching more chapters: {e}")
                    break

        return chapters

    def _filter_chapters(self, chapters: list[dict], start: int, end: int) -> list[dict]:
        filtered = [ch for ch in chapters if start <= ch["number"] <= end]
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if chapter_url.startswith("/"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise RinkoComicsDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
            except Exception as e:
                raise RinkoComicsDownloadError(f"Failed to fetch chapter: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []
        for img in soup.select("img.chapter-image"):
            src = (img.get("data-src") or img.get("src") or "").strip()
            if not src:
                continue
            if src.startswith("//"):
                src = "https:" + src
            images.append(src)

        if not images:
            raise RinkoComicsDownloadError("Chapter is locked or unavailable.")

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
        logger.info(f"[ RINKOCOMICS ] Fetching manga details for slug: {slug}")
        if progress_callback:
            await progress_callback("Fetching manga details...")
        html = await self._fetch_manga_page(slug)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(slug, html)
        if not all_chapters:
            raise RinkoComicsDownloadError(f"No chapters found for {title}")
        logger.info(f"[ RINKOCOMICS ] Found {len(all_chapters)} total chapters for '{title}'")
        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)
        if not chapters:
            raise RinkoComicsChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")
        logger.info(f"[ RINKOCOMICS ] {len(chapters)} chapters to download")
        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_url = ch["url"]
            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages...")
            logger.info(f"[ RINKOCOMICS ] Downloading chapter {chapter_num}")
            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except RinkoComicsDownloadError as e:
                logger.warning(f"[ RINKOCOMICS ] Skipping chapter {chapter_num}: {e}")
                continue
            if not image_urls:
                logger.warning(f"[ RINKOCOMICS ] Chapter {chapter_num} has no pages, skipping")
                continue
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images...")
            downloaded = await self._download_images(image_urls, chapter_dir)
            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ RINKOCOMICS ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ RINKOCOMICS ] Chapter {chapter_num}: No images downloaded")
        return {"title": title, "chapter_paths": chapter_paths}
