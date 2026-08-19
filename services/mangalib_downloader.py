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


class MangaLibDownloadError(Exception):
    pass


class MangaLibChapterNotFoundError(Exception):
    pass


class MangaLibInvalidURLError(Exception):
    pass


class MangaLibDownloader:
    def __init__(self):
        self.base_url = settings.MANGALIB_BASE_URL
        self.api_url = settings.MANGALIB_API_URL
        self.site_id = settings.MANGALIB_SITE_ID
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.base_url}/"
        self.headers["Site-Id"] = str(self.site_id)
        self.headers["Accept"] = "application/json"
        self.image_headers = settings.HEADERS.copy()
        self.image_headers["Referer"] = f"{self.base_url}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT
        self._image_server_url: Optional[str] = None

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "mangalib.me" not in (parsed.hostname or ""):
            raise MangaLibInvalidURLError(f"Not a valid MangaLib URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]
        for i, part in enumerate(path_parts):
            if part == "manga" and i + 1 < len(path_parts):
                return path_parts[i + 1]

        if path_parts:
            return path_parts[-1]

        raise MangaLibInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _get_image_server(self) -> str:
        if self._image_server_url:
            return self._image_server_url

        url = f"{self.api_url}/api/constants?fields[]=imageServers"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except Exception as e:
                logger.warning(f"[ MANGALIB ] Failed to fetch image servers: {e}")
                self._image_server_url = "https://img3.cdnlibs.org"
                return self._image_server_url

        servers = data.get("data", {}).get("imageServers", [])
        for server in servers:
            if self.site_id in server.get("site_ids", []) and server.get("id") == "compress":
                self._image_server_url = server["url"]
                return self._image_server_url

        for server in servers:
            if self.site_id in server.get("site_ids", []):
                self._image_server_url = server["url"]
                return self._image_server_url

        self._image_server_url = "https://img3.cdnlibs.org"
        return self._image_server_url

    async def _fetch_manga_title(self, slug: str) -> str:
        url = f"{self.api_url}/api/manga/{slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    data = resp.json()
                    manga = data.get("data", {})
                    name = manga.get("name") or manga.get("slug_url", slug)
                    return re.sub(r'[<>:"/\\|?*]', "-", name)
            except Exception as e:
                logger.warning(f"[ MANGALIB ] Failed to fetch manga title: {e}")
        return f"mangalib_{slug}"

    async def _fetch_chapters(self, slug: str) -> list[dict]:
        url = f"{self.api_url}/api/manga/{slug}/chapters"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise MangaLibDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
            except Exception as e:
                raise MangaLibDownloadError(f"Failed to fetch chapters: {e}")

        chapters = []
        for ch in data.get("data", []):
            volume = ch.get("volume", "0")
            number = ch.get("number", "0")
            name = ch.get("name")
            branch_id = None

            branches = ch.get("branches", [])
            if branches:
                branch_id = branches[0].get("branch_id")
                teams = branches[0].get("teams", [])
                if teams:
                    team_name = teams[0].get("name", "")

            try:
                chapter_number = float(number)
            except (ValueError, TypeError):
                continue

            restricted = ch.get("restricted_view")
            if restricted and not restricted.get("is_open", True):
                logger.info(f"[ MANGALIB ] Skipping restricted chapter: {number}")
                continue

            chapters.append({
                "volume": str(volume),
                "number": str(number),
                "chapter_number": chapter_number,
                "name": name or f"Ch. {number}",
                "branch_id": branch_id,
            })

        return chapters

    def _filter_chapters(
        self, chapters: list[dict], start: int, end: int
    ) -> list[dict]:
        filtered = []
        for ch in chapters:
            num = ch["chapter_number"]
            if start <= num <= end:
                filtered.append(ch)
        filtered.sort(key=lambda x: x["chapter_number"])
        return filtered

    async def _fetch_page_images(
        self, slug: str, volume: str, number: str, branch_id: Optional[int] = None
    ) -> list[str]:
        url = f"{self.api_url}/api/manga/{slug}/chapter?volume={volume}&number={number}"
        if branch_id is not None:
            url += f"&branch_id={branch_id}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise MangaLibDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise MangaLibDownloadError(f"Failed to fetch pages: {e}")

        chapter_data = data.get("data", {})
        pages = chapter_data.get("pages", [])

        server_url = await self._get_image_server()

        image_urls = []
        for page in pages:
            page_url = page.get("url", "")
            if page_url:
                if page_url.startswith("//"):
                    page_url = "https:" + page_url
                elif not page_url.startswith("http"):
                    page_url = server_url + page_url
                image_urls.append(page_url)

        return image_urls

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
                        url, headers=self.image_headers,
                        timeout=aiohttp.ClientTimeout(total=self.timeout)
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
        logger.info(f"[ MANGALIB ] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        title = await self._fetch_manga_title(slug)
        all_chapters = await self._fetch_chapters(slug)

        if not all_chapters:
            raise MangaLibDownloadError(f"No chapters found for {title}")

        logger.info(f"[ MANGALIB ] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise MangaLibChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[ MANGALIB ] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["chapter_number"]
            volume = ch["volume"]
            number = ch["number"]
            branch_id = ch.get("branch_id")

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[ MANGALIB ] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(slug, volume, number, branch_id)
            except MangaLibDownloadError as e:
                logger.warning(f"[ MANGALIB ] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[ MANGALIB ] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ MANGALIB ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ MANGALIB ] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
