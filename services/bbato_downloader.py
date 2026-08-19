import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Optional, Callable
from urllib.parse import urlparse

import aiohttp
import httpx
from bs4 import BeautifulSoup

from config.settings import settings

logger = logging.getLogger(__name__)


class BbatoDownloadError(Exception):
    pass


class BbatoChapterNotFoundError(Exception):
    pass


class BbatoInvalidURLError(Exception):
    pass


class BbatoDownloader:
    BASE_URL = "https://bbato.com"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "bbato.com" not in (parsed.hostname or ""):
            raise BbatoInvalidURLError(f"Not a valid BBato URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 3 and path_parts[0] == "read":
            return path_parts[1]
        if len(path_parts) >= 2 and path_parts[0] == "manga":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[0]

        raise BbatoInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/manga/{slug}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise BbatoDownloadError(f"HTTP error fetching manga page: {e.response.status_code}")
            except Exception as e:
                raise BbatoDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("h1[itemprop=name]")
        if title_el:
            return title_el.get_text(strip=True)
        return "Unknown"

    async def _fetch_chapters(self, slug: str) -> list[dict]:
        api_headers = self.headers.copy()
        api_headers["Accept"] = "application/json, text/javascript, */*; q=0.01"
        api_headers["X-Requested-With"] = "XMLHttpRequest"

        url = f"{self.BASE_URL}/get-chapter-list?slug={slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=api_headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise BbatoDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
            except Exception as e:
                raise BbatoDownloadError(f"Failed to fetch chapters: {e}")

        chapters = []
        for item in data.get("data", []):
            chapter_name = item.get("chapter_name", "")
            chapter_slug = item.get("chapter_slug", "")
            updated_at = item.get("updated_at", "")

            num_match = re.search(r"(\d+(?:\.\d+)?)", chapter_name)
            chapter_number = float(num_match.group(1)) if num_match else 0

            date_upload = None
            if updated_at:
                try:
                    date_upload = datetime.strptime(updated_at, "%Y-%m-%d %H:%M:%S").timestamp() * 1000
                except ValueError:
                    pass

            chapters.append({
                "url": f"{self.BASE_URL}/read/{slug}/{chapter_slug}",
                "name": chapter_name,
                "number": chapter_number,
                "date_upload": date_upload,
            })

        return chapters

    def _filter_chapters(
        self, chapters: list[dict], start: int, end: int
    ) -> list[dict]:
        filtered = []
        for ch in chapters:
            num = ch["number"]
            if start <= num <= end:
                filtered.append(ch)
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise BbatoDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
            except Exception as e:
                raise BbatoDownloadError(f"Failed to fetch chapter page: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []

        for img in soup.select(".pages .page:not(.notice-page) img"):
            src = (
                img.get("data-src")
                or img.get("src")
                or ""
            ).strip()
            if src:
                if src.startswith("//"):
                    src = "https:" + src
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
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        slug = self._extract_slug(manga_url)
        logger.info(f"[BBATO] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        html = await self._fetch_manga_page(slug)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(slug)

        if not all_chapters:
            raise BbatoDownloadError(f"No chapters found for {title}")

        logger.info(f"[BBATO] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise BbatoChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[BBATO] {len(chapters)} chapters to download")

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

            logger.info(f"[BBATO] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except BbatoDownloadError as e:
                logger.warning(f"[BBATO] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[BBATO] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[BBATO] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[BBATO] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
