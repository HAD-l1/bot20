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


class CoffeeMangaDownloadError(Exception):
    pass


class CoffeeMangaChapterNotFoundError(Exception):
    pass


class CoffeeMangaInvalidURLError(Exception):
    pass


class CoffeeMangaDownloader:
    BASE_URL = "https://coffeemanga.net"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        if "coffeemanga" not in hostname:
            raise CoffeeMangaInvalidURLError(f"Not a valid CoffeeManga URL: {url}")
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 2 and path_parts[0] == "manga":
            return path_parts[1]
        if path_parts:
            return path_parts[-1]
        raise CoffeeMangaInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/manga/{slug}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise CoffeeMangaDownloadError(f"HTTP error: {e.response.status_code}")
            except Exception as e:
                raise CoffeeMangaDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("div.post-title h1, h1")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        og = soup.select_one("meta[property='og:title']")
        if og and og.get("content"):
            return re.sub(r'[<>:"/\\|?*]', "-", og["content"])
        return "Unknown"

    def _extract_post_id(self, html: str) -> Optional[str]:
        soup = BeautifulSoup(html, "html.parser")
        holder = soup.select_one("div[id^='manga-chapters-holder']")
        if holder:
            return holder.get("data-id")
        dm = soup.select_one("[data-manga]")
        if dm:
            return dm.get("data-manga")
        return None

    async def _fetch_chapters(self, slug: str, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        chapters = []

        # Method 1: Extract from embedded JSON script tag (mk-chapters-data)
        json_script = soup.select_one("script#mk-chapters-data[type='application/json']")
        if json_script:
            try:
                import json
                data = json.loads(json_script.string or "")
                for item in data.get("items", []):
                    ch_url = item.get("url", "")
                    ch_name = item.get("name", "")
                    ch_num_str = item.get("num", "0")
                    try:
                        ch_num = float(ch_num_str)
                    except (ValueError, TypeError):
                        num_match = re.search(r"(\d+(?:\.\d+)?)", ch_num_str)
                        ch_num = float(num_match.group(1)) if num_match else 0
                    # Normalize URL to relative path
                    if ch_url.startswith("http"):
                        ch_url = ch_url.replace(self.BASE_URL, "")
                    if not ch_url.startswith("/"):
                        ch_url = f"/{ch_url}"
                    chapters.append({"url": ch_url, "name": ch_name or f"Chapter {ch_num}", "number": ch_num})
                if chapters:
                    return chapters
            except Exception as e:
                logger.warning(f"[ COFFEEMANGA ] Failed to parse mk-chapters-data JSON: {e}")

        # Method 2: Standard Madara HTML parsing
        for a_tag in soup.select("li.wp-manga-chapter a"):
            href = a_tag.get("href", "")
            name = a_tag.get_text(strip=True)
            if href.startswith("http"):
                href = href.replace(self.BASE_URL, "")
            if not href.startswith("/"):
                href = f"/{href}"
            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name)
            ch_num = float(num_match.group(1)) if num_match else 0
            chapters.append({"url": href, "name": name or f"Chapter {ch_num}", "number": ch_num})
        if chapters:
            return chapters

        # Method 3: AJAX via admin-ajax.php
        post_id = self._extract_post_id(html)
        if post_id:
            ajax_headers = self.headers.copy()
            ajax_headers["X-Requested-With"] = "XMLHttpRequest"
            ajax_headers["Content-Type"] = "application/x-www-form-urlencoded"

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.post(
                        f"{self.BASE_URL}/wp-admin/admin-ajax.php",
                        headers=ajax_headers,
                        data=f"action=manga_get_chapters&manga={post_id}"
                    )
                    if resp.status_code == 200:
                        return self._parse_chapters_from_html(resp.text)
                except Exception:
                    pass

        # Method 4: AJAX via slug endpoint
        ajax_headers = self.headers.copy()
        ajax_headers["X-Requested-With"] = "XMLHttpRequest"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.post(
                    f"{self.BASE_URL}/manga/{slug}/ajax/chapters",
                    headers=ajax_headers
                )
                if resp.status_code == 200:
                    return self._parse_chapters_from_html(resp.text)
            except Exception:
                pass

        return []

    def _parse_chapters_from_html(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        chapters = []
        for li in soup.select("li.wp-manga-chapter"):
            a_tag = li.select_one("a")
            if not a_tag:
                continue
            href = a_tag.get("href", "")
            name = a_tag.get_text(strip=True)
            if href.startswith("http"):
                href = href.replace(self.BASE_URL, "")
            if not href.startswith("/"):
                href = f"/{href}"
            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name)
            ch_num = float(num_match.group(1)) if num_match else 0
            chapters.append({"url": href, "name": name or f"Chapter {ch_num}", "number": ch_num})
        return chapters

    def _filter_chapters(self, chapters: list[dict], start: int, end: int) -> list[dict]:
        filtered = [ch for ch in chapters if start <= ch["number"] <= end]
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if chapter_url.startswith("/"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"
        sep = "&" if "?" in chapter_url else "?"
        chapter_url += f"{sep}style=list"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise CoffeeMangaDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
            except Exception as e:
                raise CoffeeMangaDownloadError(f"Failed to fetch chapter: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []
        for div in soup.select("div.page-break.no-gaps"):
            for img in div.select("img"):
                src = (img.get("data-src") or img.get("data-lazy-src")
                       or img.get("src") or "").strip()
                if not src:
                    continue
                if src.startswith("//"):
                    src = "https:" + src
                images.append(src)
        if not images:
            for img in soup.select(".reading-content img, .page-break img"):
                src = (img.get("data-src") or img.get("data-lazy-src")
                       or img.get("src") or "").strip()
                if not src:
                    continue
                if src.startswith("//"):
                    src = "https:" + src
                if any(ext in src.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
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
        logger.info(f"[ COFFEEMANGA ] Fetching manga details for slug: {slug}")
        if progress_callback:
            await progress_callback("Fetching manga details...")
        html = await self._fetch_manga_page(slug)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(slug, html)
        if not all_chapters:
            raise CoffeeMangaDownloadError(f"No chapters found for {title}")
        logger.info(f"[ COFFEEMANGA ] Found {len(all_chapters)} total chapters for '{title}'")
        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)
        if not chapters:
            raise CoffeeMangaChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")
        logger.info(f"[ COFFEEMANGA ] {len(chapters)} chapters to download")
        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_url = ch["url"]
            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages...")
            logger.info(f"[ COFFEEMANGA ] Downloading chapter {chapter_num}")
            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except CoffeeMangaDownloadError as e:
                logger.warning(f"[ COFFEEMANGA ] Skipping chapter {chapter_num}: {e}")
                continue
            if not image_urls:
                logger.warning(f"[ COFFEEMANGA ] Chapter {chapter_num} has no pages, skipping")
                continue
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images...")
            downloaded = await self._download_images(image_urls, chapter_dir)
            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ COFFEEMANGA ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ COFFEEMANGA ] Chapter {chapter_num}: No images downloaded")
        return {"title": title, "chapter_paths": chapter_paths}
