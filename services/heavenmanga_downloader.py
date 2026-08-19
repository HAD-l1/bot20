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


class HeavenMangaDownloadError(Exception):
    pass


class HeavenMangaChapterNotFoundError(Exception):
    pass


class HeavenMangaInvalidURLError(Exception):
    pass


class HeavenMangaDownloader:
    BASE_URL = "https://heavenmanga.com"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "heavenmanga.com" not in (parsed.hostname or ""):
            raise HeavenMangaInvalidURLError(f"Not a valid HeavenManga URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "manga":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[0]

        raise HeavenMangaInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_title(self, slug: str) -> str:
        url = f"{self.BASE_URL}/manga/{slug}/"
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    title_el = soup.select_one("h1")
                    if title_el:
                        return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
                    og_title = soup.select_one("meta[property='og:title']")
                    if og_title and og_title.get("content"):
                        return re.sub(r'[<>:"/\\|?*]', "-", og_title["content"])
        except Exception as e:
            logger.warning(f"[ HEAVENMANGA ] Failed to get manga title: {e}")
        return f"heavenmanga_{slug}"

    async def _fetch_chapters(self, slug: str) -> list[dict]:
        url = (
            f"{self.BASE_URL}/manga/{slug}/"
            "?columns[0][data]=number&columns[0][orderable]=true"
            "&columns[1][data]=created_at&columns[1][searchable]=true"
            "&order[0][column]=1&order[0][dir]=desc"
            "&start=0&length=10000"
        )
        chapter_headers = self.headers.copy()
        chapter_headers["X-Requested-With"] = "XMLHttpRequest"
        chapter_headers["Accept"] = "application/json"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=chapter_headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise HeavenMangaDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
            except Exception as e:
                raise HeavenMangaDownloadError(f"Failed to fetch chapters: {e}")

        chapters = []
        for ch in data.get("data", []):
            ch_id = ch.get("id")
            ch_slug = ch.get("slug", "")

            try:
                chapter_number = float(ch_slug)
            except (ValueError, TypeError):
                num_match = re.search(r"(\d+(?:\.\d+)?)", ch_slug)
                chapter_number = float(num_match.group(1)) if num_match else 0

            chapters.append({
                "id": ch_id,
                "slug": ch_slug,
                "chapter_number": chapter_number,
                "name": f"Capitulo: {ch_slug}",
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

    async def _fetch_page_images(self, chapter_id: int) -> list[str]:
        url = f"{self.BASE_URL}/manga/leer/{chapter_id}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise HeavenMangaDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise HeavenMangaDownloadError(f"Failed to fetch pages: {e}")

        purl_match = re.search(r'pUrl\s*=\s*(\[[\s\S]*?\])\s*;', html)
        if not purl_match:
            raise HeavenMangaDownloadError("Could not find page data (pUrl) in chapter page")

        json_str = purl_match.group(1)
        json_str = re.sub(r',\s*([\}\]])', r'\1', json_str)

        try:
            pages = json.loads(json_str)
        except json.JSONDecodeError as e:
            raise HeavenMangaDownloadError(f"Failed to parse page data: {e}")

        image_urls = []
        for page in pages:
            img_url = page.get("imgURL", "")
            if img_url:
                if img_url.startswith("//"):
                    img_url = "https:" + img_url
                image_urls.append(img_url)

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
                        url, headers=self.headers,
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
        logger.info(f"[ HEAVENMANGA ] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        title = await self._fetch_manga_title(slug)
        all_chapters = await self._fetch_chapters(slug)

        if not all_chapters:
            raise HeavenMangaDownloadError(f"No chapters found for {title}")

        logger.info(f"[ HEAVENMANGA ] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise HeavenMangaChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[ HEAVENMANGA ] {len(chapters)} chapters to download")

        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["chapter_number"]
            chapter_id = ch["id"]

            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages..."
                )

            logger.info(f"[ HEAVENMANGA ] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except HeavenMangaDownloadError as e:
                logger.warning(f"[ HEAVENMANGA ] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[ HEAVENMANGA ] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ HEAVENMANGA ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ HEAVENMANGA ] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
