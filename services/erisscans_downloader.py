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


class ErisScansDownloadError(Exception):
    pass


class ErisScansChapterNotFoundError(Exception):
    pass


class ErisScansInvalidURLError(Exception):
    pass


class ErisScansDownloader:
    BASE_URL = "https://erisscans.com"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "erisscans.com" not in (parsed.hostname or ""):
            raise ErisScansInvalidURLError(f"Not a valid ErisScans URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1]
        if len(path_parts) >= 1 and path_parts[0] not in ("latest", "series"):
            return path_parts[0]

        raise ErisScansInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def _validate_series_url(self, url: str) -> None:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[-1].isdigit():
            raise ErisScansInvalidURLError(
                "This appears to be a chapter URL. Please provide a series/manga URL instead."
            )

    async def _fetch_series_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/series/{slug}"
        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise ErisScansDownloadError(f"HTTP error fetching series page: {e.response.status_code}")
            except Exception as e:
                raise ErisScansDownloadError(f"Failed to fetch series page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")

        title_el = soup.select_one("div.grid > h1")
        if title_el:
            return title_el.get_text(strip=True)

        title_el = soup.select_one("h1")
        if title_el:
            return title_el.get_text(strip=True)

        og_title = soup.select_one("meta[property='og:title']")
        if og_title and og_title.get("content"):
            return og_title["content"]

        return "Unknown"

    def _parse_chapters(self, html: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        chapters = []

        chapter_links = soup.select("#chapters > a")
        for a_tag in chapter_links:
            href = a_tag.get("href", "")
            if not href:
                continue

            if href.startswith("http"):
                href = href.replace(self.BASE_URL, "")
            if not href.startswith("/"):
                href = f"/{href}"

            name_el = a_tag.select_one(".text-sm")
            name = name_el.get_text(strip=True) if name_el else a_tag.get_text(strip=True)

            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name)
            chapter_number = float(num_match.group(1)) if num_match else 0

            is_locked = bool(a_tag.select_one("img[alt*=Coin], img[alt*=coin]"))

            date_el = a_tag.select_one(".text-xs")
            date_text = date_el.get_text(strip=True) if date_el else ""

            chapters.append({
                "url": href,
                "name": name or f"Chapter {chapter_number}",
                "number": chapter_number,
                "is_locked": is_locked,
                "date_text": date_text,
            })

        return chapters

    def _filter_chapters(
        self, chapters: list[dict], start: int, end: int
    ) -> list[dict]:
        filtered = []
        for ch in chapters:
            num = ch.get("number", 0)
            if start <= num <= end:
                filtered.append(ch)
        filtered.sort(key=lambda x: x.get("number", 0))
        return filtered

    def _extract_cdn_url(self, html: str) -> Optional[str]:
        cdn_match = re.search(r"realUrl\s*=\s*`[^`]+//([^/]+)", html)
        if cdn_match:
            cdn_host = cdn_match.group(1)
            cdn_host = re.sub(r"\$\{[^}]*\}", "", cdn_host)
            return f"https://{cdn_host}/uploads"
        return None

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if chapter_url.startswith("/"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise ErisScansDownloadError(f"HTTP error fetching chapter page: {e.response.status_code}")
            except Exception as e:
                raise ErisScansDownloadError(f"Failed to fetch chapter page: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []

        cdn_url = self._extract_cdn_url(html)

        pages_container = soup.select_one("#pages")
        if pages_container:
            img_tags = pages_container.select("img")
            for img in img_tags:
                uid = img.get("uid", "")
                if uid and cdn_url:
                    images.append(f"{cdn_url}/{uid}")
                else:
                    src = img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
                    if src:
                        if src.startswith("//"):
                            src = "https:" + src
                        images.append(src)

        if not images:
            img_regex = re.compile(r"url\(['\"]?([^'\")]+)")
            for script in soup.select("script"):
                script_text = script.string or ""
                url_matches = img_regex.findall(script_text)
                for match in url_matches:
                    if match.startswith("//"):
                        match = "https:" + match
                    if any(ext in match.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                        images.append(match)

        if not images:
            for img in soup.select("img"):
                src = img.get("data-lazy-src") or img.get("data-src") or img.get("src") or ""
                if not src:
                    continue
                if src.startswith("//"):
                    src = "https:" + src
                if any(ext in src.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                    if "cdn" in src or "uploads" in src or "erisscans" in src:
                        images.append(src)

        return images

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

        slug = self._extract_slug(manga_url)
        logger.info(f"[ERISSCANS] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        html = await self._fetch_series_page(slug)
        title = self._parse_title(html)
        all_chapters = self._parse_chapters(html)

        if not all_chapters:
            raise ErisScansDownloadError(f"No chapters found for {title}")

        logger.info(f"[ERISSCANS] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise ErisScansChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[ERISSCANS] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_url = ch["url"]

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[ERISSCANS] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except ErisScansDownloadError as e:
                logger.warning(f"[ERISSCANS] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[ERISSCANS] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ERISSCANS] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ERISSCANS] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
