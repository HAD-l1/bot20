import asyncio
import logging
import re
from pathlib import Path
from typing import Optional, Callable
from urllib.parse import urlparse

import aiohttp
import httpx

from config.settings import settings

logger = logging.getLogger(__name__)


class EZMangaDownloadError(Exception):
    pass


class EZMangaChapterNotFoundError(Exception):
    pass


class EZMangaInvalidURLError(Exception):
    pass


class EZMangaDownloader:
    BASE_URL = "https://ezmanga.org"
    API_URL = "https://vapi.ezmanga.org/api/v1"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Accept"] = "application/json, text/plain, */*"
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "ezmanga.org" not in (parsed.hostname or ""):
            raise EZMangaInvalidURLError(f"Not a valid EZManga URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[0]

        raise EZMangaInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_series(self, slug: str) -> dict:
        url = f"{self.API_URL}/series/{slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                raise EZMangaDownloadError(f"HTTP error fetching series: {e.response.status_code}")
            except Exception as e:
                raise EZMangaDownloadError(f"Failed to fetch series: {e}")

    async def _fetch_chapters(self, slug: str) -> list[dict]:
        chapters = []
        page = 1

        while True:
            url = f"{self.API_URL}/series/{slug}/chapters"
            params = {
                "page": page,
                "perPage": 100,
                "sort": "desc",
            }

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(url, params=params, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                except httpx.HTTPStatusError as e:
                    raise EZMangaDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
                except Exception as e:
                    raise EZMangaDownloadError(f"Failed to fetch chapters: {e}")

            chapter_data = data.get("data", [])
            if not chapter_data:
                break

            for ch in chapter_data:
                if ch.get("requiresPurchase"):
                    logger.info(f"[EZMANGA] Skipping paid chapter: {ch.get('slug', '?')}")
                    continue

                chapters.append({
                    "slug": ch.get("slug", ""),
                    "number": ch.get("number"),
                    "title": ch.get("title", ""),
                    "created_at": ch.get("createdAt", ""),
                })

            total_pages = data.get("totalPages", 1)
            current_page = data.get("current", page)
            if current_page >= total_pages:
                break
            page += 1

        return chapters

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

    async def _fetch_page_images(self, slug: str, chapter_slug: str) -> list[str]:
        url = f"{self.API_URL}/series/{slug}/chapters/{chapter_slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise EZMangaDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise EZMangaDownloadError(f"Failed to fetch pages: {e}")

        if data.get("requiresPurchase"):
            raise EZMangaDownloadError("Chapter requires purchase")

        images = data.get("images", [])
        return [img.get("url", "") for img in images if img.get("url")]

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
        logger.info(f"[EZMANGA] Fetching series details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching series details...")

        series = await self._fetch_series(slug)
        title = series.get("title", "Unknown")

        all_chapters = await self._fetch_chapters(slug)

        if not all_chapters:
            raise EZMangaDownloadError(f"No chapters found for {title}")

        logger.info(f"[EZMANGA] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise EZMangaChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[EZMANGA] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = float(ch.get("number", 0))
            chapter_slug = ch.get("slug", "")

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[EZMANGA] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(slug, chapter_slug)
            except EZMangaDownloadError as e:
                logger.warning(f"[EZMANGA] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[EZMANGA] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[EZMANGA] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[EZMANGA] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
