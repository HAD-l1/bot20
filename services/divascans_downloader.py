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


class DivaScansDownloadError(Exception):
    pass


class DivaScansChapterNotFoundError(Exception):
    pass


class DivaScansInvalidURLError(Exception):
    pass


class DivaScansDownloader:
    BASE_URL = "https://divascans.org"
    API_URL = "https://divascans.org/api"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Accept"] = "application/json, text/plain, */*"
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> tuple[str, str]:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        if "divascans.org" not in (parsed.hostname or ""):
            raise DivaScansInvalidURLError(f"Not a valid DivaScans URL: {url}")

        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 3 and path_parts[0] == "series":
            manga_type = path_parts[1]
            slug = path_parts[2]
            if manga_type in ("comic", "novel"):
                return slug, manga_type

        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1], "comic"

        if len(path_parts) >= 1:
            return path_parts[0], "comic"

        raise DivaScansInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def _validate_series_url(self, url: str) -> None:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split("/") if p]

        if len(path_parts) >= 2 and path_parts[0] == "chapter":
            raise DivaScansInvalidURLError(
                "This appears to be a chapter URL. Please provide a series/manga URL instead."
            )
        if len(path_parts) >= 3 and path_parts[1] == "chapter":
            raise DivaScansInvalidURLError(
                "This appears to be a chapter URL. Please provide a series/manga URL instead."
            )

    async def _fetch_series(self, slug: str) -> dict:
        url = f"{self.API_URL}/series"
        params = {"slug": slug}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, params=params, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise DivaScansDownloadError(f"HTTP error fetching series: {e.response.status_code}")
            except Exception as e:
                raise DivaScansDownloadError(f"Failed to fetch series: {e}")

        items = data if isinstance(data, list) else data.get("data", [])
        if not items:
            raise DivaScansDownloadError(f"Series not found for slug: {slug}")

        for item in items:
            item_slug = item.get("urlSlug") or item.get("slug", "")
            if item_slug == slug:
                return item

        raise DivaScansDownloadError(f"Series not found for slug: {slug}")

    async def _fetch_chapters_from_api(self, slug: str) -> list[dict]:
        url = f"{self.API_URL}/series"
        params = {"slug": slug}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, params=params, headers=self.headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as e:
                raise DivaScansDownloadError(f"HTTP error fetching chapters: {e.response.status_code}")
            except Exception as e:
                raise DivaScansDownloadError(f"Failed to fetch chapters: {e}")

        items = data if isinstance(data, list) else data.get("data", [])
        for item in items:
            item_slug = item.get("urlSlug") or item.get("slug", "")
            if item_slug == slug:
                return item.get("chapters", [])

        return []

    async def _fetch_series_page(self, slug: str, manga_type: str) -> str:
        url = f"{self.BASE_URL}/series/{manga_type}/{slug}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise DivaScansDownloadError(f"HTTP error fetching series page: {e.response.status_code}")
            except Exception as e:
                raise DivaScansDownloadError(f"Failed to fetch series page: {e}")

    def _parse_title_from_html(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("h1")
        if title_el:
            title = title_el.get_text(strip=True)
            if title and "JavaScript Required" not in title:
                return title
        og_title = soup.select_one("meta[property='og:title']")
        if og_title and og_title.get("content"):
            return og_title["content"]
        return "Unknown"

    def _parse_chapters_from_html(self, html: str, manga_type: str, slug: str) -> list[dict]:
        soup = BeautifulSoup(html, "html.parser")
        chapters = []

        chapter_links = soup.select("a[href*='/chapter/']")
        for a_tag in chapter_links:
            href = a_tag.get("href", "")
            if not href or "/chapter/" not in href:
                continue

            if href.startswith("http"):
                href = href.replace(f"{self.BASE_URL}", "")
            if not href.startswith("/"):
                href = f"/{href}"

            name_text = a_tag.get_text(strip=True)

            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name_text, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name_text)
            chapter_number = float(num_match.group(1)) if num_match else 0

            is_locked = bool(a_tag.select_one("svg, .lock, [class*=lock]"))

            chapters.append({
                "url": href,
                "name": name_text or f"Chapter {chapter_number}",
                "number": chapter_number,
                "is_locked": is_locked,
            })

        if not chapters:
            total_chapters = self._extract_total_chapters(html)
            if total_chapters > 0:
                for ch_num in range(1, total_chapters + 1):
                    chapter_url = f"{self.BASE_URL}/series/{manga_type}/{slug}/chapter/{ch_num}"
                    chapters.append({
                        "url": chapter_url,
                        "name": f"Chapter {ch_num}",
                        "number": float(ch_num),
                        "is_locked": False,
                    })

        return chapters

    def _extract_total_chapters(self, html: str) -> int:
        import json
        soup = BeautifulSoup(html, "html.parser")

        for script in soup.select("script[type='application/ld+json']"):
            try:
                data = json.loads(script.string or "")
                if isinstance(data, dict):
                    num_pages = data.get("numberOfPages")
                    if num_pages:
                        return int(num_pages)
            except (json.JSONDecodeError, ValueError):
                pass

        text = soup.get_text()
        match = re.search(r"Chapters?\s*(\d+)", text, re.IGNORECASE)
        if match:
            return int(match.group(1))

        return 0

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

    def _clean_image_url(self, url: str) -> str:
        if not url or url.startswith("data:"):
            return url

        if url.startswith("/"):
            url = f"{self.BASE_URL}{url}"

        url = url.replace("divascans.org", "media.divascans.org")
        url = url.replace("media.media.divascans.org", "media.divascans.org")
        url = url.replace("/_next/image", "")
        url = url.replace("/uploads/", "/")

        if "?" in url:
            url = url.split("?")[0]

        return url

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if chapter_url.startswith("/"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise DivaScansDownloadError(f"HTTP error fetching chapter page: {e.response.status_code}")
            except Exception as e:
                raise DivaScansDownloadError(f"Failed to fetch chapter page: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []

        for script in soup.select("script"):
            script_text = script.string or ""
            if "imageUrl" in script_text or '"pages"' in script_text:
                url_matches = re.findall(r'"imageUrl"\s*:\s*"([^"]+)"', script_text)
                for match in url_matches:
                    cleaned = match.replace("\\u002F", "/").replace("\\/", "/")
                    images.append(self._clean_image_url(cleaned))
                if images:
                    break

        if not images:
            for img in soup.select("div.reader-images img, div.chapter-container img, main img[src*='chapter']"):
                src = img.get("data-src") or img.get("src") or ""
                if src:
                    if src.startswith("//"):
                        src = "https:" + src
                    images.append(self._clean_image_url(src))

        if not images:
            for img in soup.select("img"):
                src = img.get("data-src") or img.get("src") or ""
                if not src:
                    continue
                if any(ext in src.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                    if "naver" in src or "media.divascans" in src or "uploads" in src:
                        if src.startswith("//"):
                            src = "https:" + src
                        images.append(self._clean_image_url(src))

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

        slug, manga_type = self._extract_slug(manga_url)
        logger.info(f"[DIVASCANS] Fetching manga details for slug: {slug}")

        if progress_callback:
            await progress_callback("Fetching manga details...")

        try:
            series_data = await self._fetch_series(slug)
            title = series_data.get("title", "Unknown")
            all_chapters = series_data.get("chapters", [])
        except DivaScansDownloadError:
            logger.info(f"[DIVASCANS] API fetch failed, trying HTML parse")
            html = await self._fetch_series_page(slug, manga_type)
            title = self._parse_title_from_html(html)
            all_chapters = self._parse_chapters_from_html(html, manga_type, slug)

        if not all_chapters:
            raise DivaScansDownloadError(f"No chapters found for {title}")

        logger.info(f"[DIVASCANS] Found {len(all_chapters)} total chapters for '{title}'")

        formatted_chapters = []
        for ch in all_chapters:
            if isinstance(ch, dict):
                num = ch.get("number")
                if num is None:
                    continue
                try:
                    num = float(num)
                except (ValueError, TypeError):
                    continue

                is_locked = ch.get("isLocked", False)
                coin_price = ch.get("coinPrice", 0)
                ch_id = ch.get("id", "")
                ch_title = ch.get("title", "")
                published_at = ch.get("publishedAt", "")

                chapter_url = f"{self.BASE_URL}/series/{manga_type}/{slug}/chapter/{int(num)}"
                if ch_id:
                    chapter_url = f"{self.BASE_URL}/series/{manga_type}/{slug}/chapter/{int(num)}"

                name = f"Chapter {int(num)}"
                if ch_title and ch_title != "null":
                    name = f"Chapter {int(num)} - {ch_title}" if ch_title != f"Chapter {int(num)}" else name

                formatted_chapters.append({
                    "url": chapter_url,
                    "name": name,
                    "number": num,
                    "is_locked": is_locked,
                    "coin_price": coin_price,
                })
            elif isinstance(ch, str):
                num_match = re.search(r"(\d+(?:\.\d+)?)", ch)
                if num_match:
                    num = float(num_match.group(1))
                    formatted_chapters.append({
                        "url": f"{self.BASE_URL}/series/{manga_type}/{slug}/chapter/{int(num)}",
                        "name": f"Chapter {int(num)}",
                        "number": num,
                        "is_locked": False,
                        "coin_price": 0,
                    })

        if not formatted_chapters:
            html = await self._fetch_series_page(slug, manga_type)
            formatted_chapters = self._parse_chapters_from_html(html, manga_type, slug)

        chapters = self._filter_chapters(formatted_chapters, start_chapter, end_chapter)

        if not chapters:
            raise DivaScansChapterNotFoundError(
                f"No chapters found in range {start_chapter}-{end_chapter}"
            )

        logger.info(f"[DIVASCANS] {len(chapters)} chapters to download")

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

            logger.info(f"[DIVASCANS] Downloading chapter {chapter_num}")

            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except DivaScansDownloadError as e:
                logger.warning(f"[DIVASCANS] Skipping chapter {chapter_num}: {e}")
                continue

            if not image_urls:
                logger.warning(f"[DIVASCANS] Chapter {chapter_num} has no pages, skipping")
                continue

            if progress_callback:
                await progress_callback(
                    f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images..."
                )

            downloaded = await self._download_images(image_urls, chapter_dir)

            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[DIVASCANS] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[DIVASCANS] Chapter {chapter_num}: No images downloaded")

        return {
            "title": title,
            "chapter_paths": chapter_paths,
        }
