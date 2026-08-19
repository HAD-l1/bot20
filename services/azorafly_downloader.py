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


class AzoraFlyDownloadError(Exception):
    pass


class AzoraFlyChapterNotFoundError(Exception):
    pass


class AzoraFlyInvalidURLError(Exception):
    pass


class AzoraFlyDownloader:
    def __init__(self):
        self.base_url = settings.AZORAFLY_BASE_URL
        self.api_url = settings.AZORAFLY_API_URL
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
        if "azorafly.com" not in (parsed.hostname or ""):
            raise AzoraFlyInvalidURLError(f"Not a valid AzoraFly URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1]
        if len(path_parts) >= 1:
            return path_parts[-1]

        raise AzoraFlyInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    async def _fetch_manga_details(self, slug: str) -> tuple[str, int]:
        url = f"{self.api_url}/api/post?postSlug={slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise AzoraFlyDownloadError(f"HTTP error fetching manga: {e.response.status_code}")
            except Exception as e:
                raise AzoraFlyDownloadError(f"Failed to fetch manga: {e}")

        post = data.get("post", {})
        title = post.get("postTitle", slug)
        post_id = post.get("id")

        if not post_id:
            raise AzoraFlyDownloadError(f"Could not determine manga ID for {slug}")

        return title, post_id

    async def _fetch_chapters(self, post_id: int) -> list[dict]:
        url = f"{self.api_url}/api/chapters?postId={post_id}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise AzoraFlyDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
            except Exception as e:
                raise AzoraFlyDownloadError(f"Failed to fetch chapters: {e}")

        chapters = []
        post = data.get("post", {})
        for ch in post.get("chapters", []):
            ch_id = ch.get("id")
            ch_number = ch.get("number")
            ch_slug = ch.get("slug", "")
            is_locked = ch.get("isLocked", False) or ch.get("isPermanentlyLocked", False)

            if is_locked:
                logger.info(f"[ AZORAFLY ] Skipping locked chapter: {ch_number}")
                continue

            try:
                chapter_number = float(ch_number) if ch_number is not None else 0
            except (ValueError, TypeError):
                num_match = re.search(r"(\d+(?:\.\d+)?)", str(ch_number))
                chapter_number = float(num_match.group(1)) if num_match else 0

            chapters.append({
                "id": ch_id,
                "chapter_number": chapter_number,
                "slug": ch_slug,
                "name": ch.get("title", "") or f"Ch. {chapter_number}",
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
        url = f"{self.api_url}/api/chapter?chapterId={chapter_id}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise AzoraFlyDownloadError(f"HTTP error fetching pages: {e.response.status_code}")
            except Exception as e:
                raise AzoraFlyDownloadError(f"Failed to fetch pages: {e}")

        chapter = data.get("chapter", {})
        images = chapter.get("images", [])

        image_urls = []
        sorted_images = sorted(images, key=lambda x: x.get("order", 0))
        for img in sorted_images:
            img_url = img.get("url", "")
            if img_url:
                if img_url.startswith("//"):
                    img_url = "https:" + img_url
                img_url = img_url.replace(" ", "%20")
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
        logger.info(f"[ AZORAFLY ] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        title, post_id = await self._fetch_manga_details(slug)
        all_chapters = await self._fetch_chapters(post_id)

        if not all_chapters:
            raise AzoraFlyDownloadError(f"No chapters found for {title}")

        logger.info(f"[ AZORAFLY ] Found {len(all_chapters)} total chapters for '{title}'")

        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)

        if not chapters:
            raise AzoraFlyChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[ AZORAFLY ] {len(chapters)} chapters to download")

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

            logger.info(f"[ AZORAFLY ] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_id)
            except AzoraFlyDownloadError as e:
                logger.warning(f"[ AZORAFLY ] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[ AZORAFLY ] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ AZORAFLY ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ AZORAFLY ] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
