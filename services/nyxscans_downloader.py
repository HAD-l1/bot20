import asyncio
import logging
import re
from pathlib import Path
from typing import Optional, Callable

import aiohttp
import httpx
from bs4 import BeautifulSoup

from config.settings import settings

logger = logging.getLogger(__name__)


class NyxScansDownloadError(Exception):
    pass


class NyxScansChapterNotFoundError(Exception):
    pass


class NyxScansDownloader:
    def __init__(self):
        self.base_url = settings.NYXSCANS_BASE_URL
        self.api_url = settings.NYXSCANS_API_URL
        self.headers = settings.HEADERS.copy()
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        patterns = [
            r"nyxscans\.com/series/([^/?#]+)",
            r"nyxscans\.com/comic/([^/?#]+)",
            r"nyxscans\.com/([^/?#]+)",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        raise NyxScansDownloadError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_details(self, slug: str) -> dict:
        url = f"{self.api_url}/api/post"
        params = {"postSlug": slug}

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.get(url, params=params, headers=self.headers)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                raise NyxScansDownloadError(f"HTTP error fetching manga details: {e.response.status_code}")
            except Exception as e:
                raise NyxScansDownloadError(f"Failed to fetch manga details: {e}")

    async def _fetch_page_list(self, chapter_id: int) -> list[dict]:
        url = f"{self.api_url}/api/chapter"
        params = {"chapterId": chapter_id}

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                response = await client.get(url, params=params, headers=self.headers)
                response.raise_for_status()
                data = response.json()
                chapter_data = data.get("chapter", {})
                images = chapter_data.get("images", [])

                if chapter_data.get("isPermanentlyLocked"):
                    raise NyxScansDownloadError("Chapter permanently locked")
                if chapter_data.get("isShortLinkLocked"):
                    raise NyxScansDownloadError("Chapter locked (short link)")
                if chapter_data.get("isLockedByCoins"):
                    raise NyxScansDownloadError("Chapter locked (coins required)")

                return sorted(images, key=lambda x: x.get("order", 0))
            except httpx.HTTPStatusError as e:
                raise NyxScansDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except NyxScansDownloadError:
                raise
            except Exception as e:
                raise NyxScansDownloadError(f"Failed to fetch page list: {e}")

    async def _download_image(
        self,
        session: aiohttp.ClientSession,
        url: str,
        output_path: Path,
        semaphore: asyncio.Semaphore,
        retries: int = 5,
    ) -> Optional[Path]:
        async with semaphore:
            for attempt in range(retries):
                try:
                    async with session.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=self.timeout)) as resp:
                        if resp.status == 200:
                            content = await resp.read()
                            output_path.parent.mkdir(parents=True, exist_ok=True)
                            output_path.write_bytes(content)
                            return output_path
                        elif resp.status >= 500:
                            wait = 2 ** attempt
                            logger.warning(f"[NYXSCANS] HTTP {resp.status} for {url}, retrying in {wait}s...")
                            await asyncio.sleep(wait)
                        else:
                            logger.warning(f"[NYXSCANS] HTTP {resp.status} for {url}")
                            return None
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    wait = 2 ** attempt
                    logger.warning(f"[NYXSCANS] Error downloading {url}: {e}, retrying in {wait}s...")
                    await asyncio.sleep(wait)
            logger.error(f"[NYXSCANS] Failed to download after {retries} retries: {url}")
            return None

    async def _download_images(
        self,
        image_urls: list[str],
        output_dir: Path,
        progress_callback: Optional[Callable] = None,
    ) -> list[Path]:
        output_dir.mkdir(parents=True, exist_ok=True)
        semaphore = asyncio.Semaphore(self.max_concurrent)
        downloaded = []

        async with aiohttp.ClientSession() as session:
            tasks = []
            for idx, img_url in enumerate(image_urls):
                ext = ".jpg"
                if "." in img_url.split("/")[-1].split("?")[0]:
                    ext = "." + img_url.split("/")[-1].split("?")[0].rsplit(".", 1)[-1]
                output_path = output_dir / f"{idx + 1:03d}{ext}"
                tasks.append(self._download_image(session, img_url, output_path, semaphore))

            results = await asyncio.gather(*tasks)
            for r in results:
                if r is not None:
                    downloaded.append(r)

        return sorted(downloaded)

    def _is_chapter_locked(self, chapter: dict) -> bool:
        if chapter.get("isLocked"):
            return True
        if chapter.get("isTimeLocked"):
            return True
        price = chapter.get("price", 0)
        purchased = chapter.get("chapterPurchased", False)
        if price and price != 0 and not purchased:
            return True
        return False

    def _filter_chapters(
        self,
        chapters: list[dict],
        start_chapter: int,
        end_chapter: int,
    ) -> tuple[list[dict], list[dict]]:
        filtered = []
        skipped_locked = []

        for ch in chapters:
            try:
                number = ch.get("number")
                if number is None:
                    continue
                if isinstance(number, dict):
                    number = number.get("value") or number.get("float")
                if isinstance(number, str):
                    number = float(number)
                number = int(float(number))
            except (ValueError, TypeError):
                continue

            if start_chapter <= number <= end_chapter:
                if self._is_chapter_locked(ch):
                    skipped_locked.append(ch)
                else:
                    filtered.append((number, ch))

        filtered.sort(key=lambda x: x[0])
        return [ch for _, ch in filtered], skipped_locked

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
        logger.info(f"[NYXSCANS] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback(f"Fetching manga details...")

        details = await self._fetch_manga_details(slug)
        post = details.get("post", {})
        title = post.get("postTitle", "Unknown")
        chapters = post.get("chapters", [])

        if not chapters:
            raise NyxScansDownloadError(f"No chapters found for {title}")

        logger.info(f"[NYXSCANS] Found {len(chapters)} total chapters for '{title}'")

        available_chapters, skipped_locked = self._filter_chapters(chapters, start_chapter, end_chapter)

        if not available_chapters:
            raise NyxScansChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}. "
                f"Skipped {len(skipped_locked)} locked chapters."
            )

        logger.info(
            f"[NYXSCANS] {len(available_chapters)} chapters to download, "
            f"{len(skipped_locked)} locked chapters skipped"
        )

        chapter_paths = []
        for idx, ch in enumerate(available_chapters):
            ch_number = ch.get("number")
            if isinstance(ch_number, dict):
                ch_number = ch_number.get("value") or ch_number.get("float")
            ch_number = int(float(ch_number))

            ch_id = ch.get("id")
            if ch_id is None:
                logger.warning(f"[NYXSCANS] Chapter {ch_number} has no ID, skipping")
                continue

            chapter_dir = output_path / str(ch_number)
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {ch_number} ({idx + 1}/{len(available_chapters)}): Fetching pages..."
                )

            logger.info(f"[NYXSCANS] Downloading chapter {ch_number} (id={ch_id})")

            try:
                page_list = await self._fetch_page_list(ch_id)
            except NyxScansDownloadError as e:
                logger.warning(f"[NYXSCANS] Skipping chapter {ch_number}: {e}")
                continue

            if not page_list:
                logger.warning(f"[NYXSCANS] Chapter {ch_number} has no pages, skipping")
                continue

            image_urls = [p.get("url", "") for p in page_list if p.get("url")]
            if not image_urls:
                logger.warning(f"[NYXSCANS] Chapter {ch_number} has no image URLs, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {ch_number} ({idx + 1}/{len(available_chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded_images = await self._download_images(image_urls, chapter_dir, progress_callback)

            if downloaded_images:
                chapter_paths.append(chapter_dir)
                logger.info(f"[NYXSCANS] Chapter {ch_number}: Downloaded {len(downloaded_images)} images")
            else:
                logger.warning(f"[NYXSCANS] Chapter {ch_number}: No images downloaded")

        result = {
            "title": title,
            "chapter_paths": chapter_paths,
        }

        if skipped_locked:
            result["skipped_locked"] = skipped_locked

        return result
