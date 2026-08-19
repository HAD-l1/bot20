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


class ReMangaDownloadError(Exception):
    pass


class ReMangaChapterNotFoundError(Exception):
    pass


class ReMangaInvalidURLError(Exception):
    pass


class ReMangaDownloader:
    def __init__(self):
        self.base_url = settings.REMANGA_BASE_URL
        self.api_url = settings.REMANGA_API_URL
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.base_url}/"
        self.headers["Accept"] = "application/json"
        self.image_headers = settings.HEADERS.copy()
        self.image_headers["Referer"] = f"{self.base_url}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "remanga.org" not in (parsed.hostname or ""):
            raise ReMangaInvalidURLError(f"Not a valid ReManga URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "titles":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[-1]

        raise ReMangaInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_details(self, slug: str) -> tuple[str, int]:
        url = f"{self.api_url}/api/titles/{slug}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise ReMangaDownloadError(f"HTTP error fetching manga: {e.response.status_code}")
            except Exception as e:
                raise ReMangaDownloadError(f"Failed to fetch manga: {e}")

        content = data.get("content", {})
        en_name = content.get("en_name", "")
        rus_name = content.get("rus_name", "")
        title = en_name or rus_name or slug
        title = re.sub(r'[<>:"/\\|?*]', "-", title)

        branches = content.get("branches", [])
        if not branches:
            raise ReMangaDownloadError(f"No branches found for {title}")

        branch_id = branches[0].get("id")
        if branch_id is None:
            raise ReMangaDownloadError(f"Could not determine branch ID for {title}")

        return title, branch_id

    async def _fetch_chapters(self, branch_id: int) -> list[dict]:
        chapters = []
        page = 1

        while True:
            url = (
                f"{self.api_url}/api/titles/chapters/"
                f"?branch_id={branch_id}&ordering=-index&page={page}&count=300&user_data=1"
            )

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(url, headers=self.headers)
                    resp.raise_for_status()
                    data = resp.json()
                except httpx.HTTPStatusError as e:
                    raise ReMangaDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
                except Exception as e:
                    raise ReMangaDownloadError(f"Failed to fetch chapters: {e}")

            content = data.get("content", [])
            if not content:
                break

            for ch in content:
                if ch.get("is_paid") and not ch.get("is_bought", False):
                    logger.info(f"[ REMANGA ] Skipping paid chapter: {ch.get('chapter', '?')}")
                    continue

                ch_id = ch.get("id")
                chapter_str = ch.get("chapter", "0")
                tome = ch.get("tome", 0)
                name = ch.get("name", "")

                try:
                    chapter_number = float(chapter_str)
                except (ValueError, TypeError):
                    num_match = re.search(r"(\d+(?:\.\d+)?)", str(chapter_str))
                    chapter_number = float(num_match.group(1)) if num_match else 0

                chapters.append({
                    "id": ch_id,
                    "chapter_number": chapter_number,
                    "tome": tome,
                    "chapter_str": chapter_str,
                    "name": name or f"Ch. {chapter_str}",
                })

            props = data.get("props", {})
            total_pages = props.get("total_pages", 1)
            if page >= total_pages:
                break
            page += 1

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
        url = f"{self.api_url}/api/titles/chapters/{chapter_id}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise ReMangaDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise ReMangaDownloadError(f"Failed to fetch pages: {e}")

        content = data.get("content", {})
        pages = content.get("pages", [])

        image_urls = []
        for page in pages:
            if isinstance(page, list):
                for sub_page in page:
                    link = sub_page.get("link", "")
                    height = sub_page.get("height", 100)
                    if link and height >= 10:
                        image_urls.append(self._fix_link(link))
            elif isinstance(page, dict):
                link = page.get("link", "")
                height = page.get("height", 100)
                if link and height >= 10:
                    image_urls.append(self._fix_link(link))

        return image_urls

    def _fix_link(self, link: str) -> str:
        if link.startswith("http"):
            return link
        return f"{self.base_url}{link}"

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
        logger.info(f"[ REMANGA ] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        title, branch_id = await self._fetch_manga_details(slug)
        all_chapters = await self._fetch_chapters(branch_id)

        if not all_chapters:
            raise ReMangaDownloadError(f"No chapters found for {title}")

        logger.info(f"[ REMANGA ] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise ReMangaChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[ REMANGA ] {len(chapters)} chapters to download")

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

            logger.info(f"[ REMANGA ] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except ReMangaDownloadError as e:
                logger.warning(f"[ REMANGA ] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[ REMANGA ] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ REMANGA ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ REMANGA ] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
