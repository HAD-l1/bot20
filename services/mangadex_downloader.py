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


class MangaDexDownloadError(Exception):
    pass


class MangaDexChapterNotFoundError(Exception):
    pass


class MangaDexInvalidURLError(Exception):
    pass


class MangaDexDownloader:
    BASE_URL = "https://mangadex.org"
    API_URL = "https://api.mangadex.org"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_uuid(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "mangadex.org" not in (parsed.hostname or ""):
            raise MangaDexInvalidURLError(f"Not a valid MangaDex URL: {url}")

        match = re.search(
            r"mangadex\.org/title/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
            url,
        )
        if match:
            return match.group(1)

        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 2 and path_parts[0] == "title":
            return path_parts[1]

        raise MangaDexInvalidURLError(f"Cannot extract manga UUID from URL: {url}")

    async def _fetch_manga(self, manga_id: str) -> dict:
        url = f"{self.API_URL}/manga/{manga_id}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
                return data.get("data", {})
            except httpx.HTTPStatusError as e:
                raise MangaDexDownloadError(f"HTTP error fetching manga: {e.response.status_code}")
            except Exception as e:
                raise MangaDexDownloadError(f"Failed to fetch manga: {e}")

    def _get_title(self, manga_data: dict) -> str:
        attrs = manga_data.get("attributes", {})
        title_map = attrs.get("title", {})
        if "en" in title_map:
            return title_map["en"]
        if "ja-ro" in title_map:
            return title_map["ja-ro"]
        if title_map:
            return next(iter(title_map.values()))
        return "Unknown"

    async def _fetch_chapters(self, manga_id: str) -> list[dict]:
        chapters = []
        offset = 0
        limit = 500

        while True:
            url = f"{self.API_URL}/manga/{manga_id}/feed"
            params = {
                "translatedLanguage[]": "en",
                "limit": limit,
                "offset": offset,
                "order[chapter]": "asc",
                "includes[]": "scanlation_group",
            }

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(url, params=params, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                except httpx.HTTPStatusError as e:
                    raise MangaDexDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
                except Exception as e:
                    raise MangaDexDownloadError(f"Failed to fetch chapters: {e}")

            chapter_data = data.get("data", [])
            if not chapter_data:
                break

            for ch in chapter_data:
                attrs = ch.get("attributes", {})
                external_url = attrs.get("externalUrl")
                if external_url:
                    continue

                chapter_num_str = attrs.get("chapter")
                if not chapter_num_str:
                    continue

                try:
                    chapter_num = float(chapter_num_str)
                except (ValueError, TypeError):
                    continue

                title = attrs.get("title", "")
                volume = attrs.get("volume")
                pages = attrs.get("pages", 0)

                if pages == 0:
                    continue

                chapters.append({
                    "id": ch.get("id", ""),
                    "number": chapter_num,
                    "volume": volume,
                    "title": title,
                    "pages": pages,
                })

            total = data.get("total", 0)
            offset += limit
            if offset >= total:
                break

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

    async def _fetch_page_images(self, chapter_id: str) -> list[str]:
        url = f"{self.API_URL}/at-home/server/{chapter_id}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise MangaDexDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise MangaDexDownloadError(f"Failed to fetch pages: {e}")

        if data.get("result") != "ok":
            raise MangaDexDownloadError("Invalid at-home server response")

        base_url = data.get("baseUrl", "")
        chapter = data.get("chapter", {})
        hash_val = chapter.get("hash", "")
        filenames = chapter.get("data", [])

        if not base_url or not hash_val or not filenames:
            return []

        return [f"{base_url}/data/{hash_val}/{fn}" for fn in filenames]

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
                        elif resp.status == 429:
                            retry_after = resp.headers.get("X-RateLimit-Retry-After")
                            if retry_after:
                                try:
                                    import time
                                    wait = max(0, float(retry_after) - time.time())
                                    await asyncio.sleep(min(wait, 60))
                                except (ValueError, TypeError):
                                    await asyncio.sleep(2 ** attempt)
                            else:
                                await asyncio.sleep(2 ** attempt)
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

        manga_id = self._extract_uuid(manga_url)
        logger.info(f"[MANGADEX] Fetching manga details for ID: {manga_id}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        manga_data = await self._fetch_manga(manga_id)
        title = self._get_title(manga_data)

        all_chapters = await self._fetch_chapters(manga_id)

        if not all_chapters:
            raise MangaDexDownloadError(f"No chapters found for {title}")

        logger.info(f"[MANGADEX] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise MangaDexChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[MANGADEX] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_id = ch["id"]

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[MANGADEX] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except MangaDexDownloadError as e:
                logger.warning(f"[MANGADEX] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[MANGADEX] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[MANGADEX] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[MANGADEX] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
