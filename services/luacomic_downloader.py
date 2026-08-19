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


class LuaComicDownloadError(Exception):
    pass


class LuaComicChapterNotFoundError(Exception):
    pass


class LuaComicInvalidURLError(Exception):
    pass


class LuaComicDownloader:
    BASE_URL = "https://luacomic.org"
    API_URL = "https://api.luacomic.org"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "luacomic.org" not in (parsed.hostname or ""):
            raise LuaComicInvalidURLError(f"Not a valid LuaComic URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[0]

        raise LuaComicInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_series(self, slug: str) -> dict:
        url = f"{self.API_URL}/series/{slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.json()
            except httpx.HTTPStatusError as e:
                raise LuaComicDownloadError(f"HTTP error fetching series: {e.response.status_code}")
            except Exception as e:
                raise LuaComicDownloadError(f"Failed to fetch series: {e}")

    async def _fetch_chapters(self, series_id: int) -> list[dict]:
        chapters = []
        page = 1

        while True:
            url = f"{self.API_URL}/chapter/query"
            params = {
                "series_id": series_id,
                "page": page,
                "perPage": 1000,
            }

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(url, params=params, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                except httpx.HTTPStatusError as e:
                    raise LuaComicDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
                except Exception as e:
                    raise LuaComicDownloadError(f"Failed to fetch chapters: {e}")

            chapter_data = data.get("data", [])
            if not chapter_data:
                break

            for ch in chapter_data:
                price = ch.get("price", 0)
                if price and price > 0:
                    logger.info(f"[LUACOMIC] Skipping paid chapter: {ch.get('chapter_name', '?')}")
                    continue

                chapter_name = ch.get("chapter_name", "")
                chapter_slug = ch.get("chapter_slug", "")
                chapter_title = ch.get("chapter_title", "")
                created_at = ch.get("created_at", "")
                chapter_id = ch.get("id")

                num_match = re.search(r"(\d+(?:\.\d+)?)", chapter_name)
                chapter_number = float(num_match.group(1)) if num_match else 0

                chapters.append({
                    "id": chapter_id,
                    "name": chapter_name,
                    "title": chapter_title,
                    "slug": chapter_slug,
                    "number": chapter_number,
                    "created_at": created_at,
                })

            meta = data.get("meta", {})
            current_page = meta.get("current_page", page)
            last_page = meta.get("last_page", page)
            if current_page >= last_page:
                break
            page += 1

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

    async def _fetch_page_images(self, series_slug: str, chapter_slug: str) -> list[str]:
        url = f"{self.API_URL}/chapter/{series_slug}/{chapter_slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise LuaComicDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise LuaComicDownloadError(f"Failed to fetch pages: {e}")

        chapter_data = data.get("chapter", {})
        images = chapter_data.get("chapter_data", {})
        if isinstance(images, dict):
            image_list = images.get("images", [])
        else:
            image_list = []

        return [img for img in image_list if isinstance(img, str) and img]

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
        logger.info(f"[LUACOMIC] Fetching series details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching series details...")

        series = await self._fetch_series(slug)
        title = series.get("title", "Unknown")
        series_id = series.get("id")

        if not series_id:
            raise LuaComicDownloadError(f"Could not determine series ID for {slug}")

        all_chapters = await self._fetch_chapters(series_id)

        if not all_chapters:
            raise LuaComicDownloadError(f"No chapters found for {title}")

        logger.info(f"[LUACOMIC] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise LuaComicChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[LUACOMIC] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_slug = ch["slug"]

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[LUACOMIC] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(slug, chapter_slug)
            except LuaComicDownloadError as e:
                logger.warning(f"[LUACOMIC] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[LUACOMIC] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[LUACOMIC] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[LUACOMIC] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
