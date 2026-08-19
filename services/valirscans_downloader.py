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


class ValirScansDownloadError(Exception):
    pass


class ValirScansChapterNotFoundError(Exception):
    pass


class ValirScansInvalidURLError(Exception):
    pass


class ValirScansDownloader:
    BASE_URL = "https://valirscans.org"

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        if "valirscans" not in hostname:
            raise ValirScansInvalidURLError(f"Not a valid ValirScans URL: {url}")
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 3 and path_parts[0] == "series" and path_parts[1] == "comic":
            return path_parts[2]
        if len(path_parts) >= 2 and path_parts[0] == "series":
            return path_parts[1]
        if path_parts:
            return path_parts[-1]
        raise ValirScansInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def _extract_next_js(self, html: str, condition=None) -> Optional[dict]:
        for m in re.finditer(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', html, re.DOTALL):
            raw = m.group(1)
            try:
                decoded = raw.encode().decode("unicode_escape")
            except Exception:
                decoded = raw
            try:
                obj = json.loads(decoded)
                if condition is None:
                    return obj
                if condition(obj):
                    return obj
            except json.JSONDecodeError:
                pass
        for m in re.finditer(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', html, re.DOTALL):
            raw = m.group(1)
            try:
                decoded = raw.encode().decode("unicode_escape")
            except Exception:
                decoded = raw
            idx = decoded.find('"chapters"')
            if idx < 0:
                continue
            bracket_start = decoded.find('[', idx)
            if bracket_start < 0:
                continue
            depth = 0
            for i in range(bracket_start, min(bracket_start + 50000, len(decoded))):
                if decoded[i] == '[':
                    depth += 1
                elif decoded[i] == ']':
                    depth -= 1
                    if depth == 0:
                        try:
                            chapters = json.loads(decoded[bracket_start:i + 1])
                            return {"chapters": chapters, "currentPage": 1, "totalPages": 1}
                        except json.JSONDecodeError:
                            break
        for script_match in re.finditer(r'<script[^>]*>(.*?)</script>', html, re.DOTALL):
            text = script_match.group(1)
            idx = text.find('"chapters"')
            if idx < 0:
                continue
            bracket_start = text.find('[', idx)
            if bracket_start < 0:
                continue
            depth = 0
            for i in range(bracket_start, min(bracket_start + 50000, len(text))):
                if text[i] == '[':
                    depth += 1
                elif text[i] == ']':
                    depth -= 1
                    if depth == 0:
                        try:
                            chapters = json.loads(text[bracket_start:i + 1])
                            return {"chapters": chapters, "currentPage": 1, "totalPages": 1}
                        except json.JSONDecodeError:
                            break
        return None

    async def _fetch_manga_page(self, url: str) -> str:
        if not url.startswith("http"):
            url = f"{self.BASE_URL}{url}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers, follow_redirects=True)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise ValirScansDownloadError(f"HTTP error: {e.response.status_code}")
            except Exception as e:
                raise ValirScansDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for script in soup.select("script[type='application/ld+json']"):
            try:
                data = json.loads(script.string or "")
                if data.get("@type") == "Book" and data.get("name"):
                    return re.sub(r'[<>:"/\\|?*]', "-", data["name"])
            except (json.JSONDecodeError, TypeError):
                pass
        title_el = soup.select_one("h1")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        og = soup.select_one("meta[property='og:title']")
        if og and og.get("content"):
            return re.sub(r'[<>:"/\\|?*]', "-", og["content"])
        return "Unknown"

    def _extract_series_path(self, html: str, url: str = "") -> str:
        if url:
            parsed = urlparse(url)
            path_parts = [p for p in parsed.path.split("/") if p]
            if len(path_parts) >= 3 and path_parts[0] == "series" and path_parts[1] == "comic":
                return f"/series/comic/{path_parts[2]}"
            if len(path_parts) >= 2 and path_parts[0] == "series":
                return f"/series/{path_parts[1]}"
        soup = BeautifulSoup(html, "html.parser")
        for script in soup.select("script"):
            text = script.string or ""
            match = re.search(r'"slug"\s*:\s*"([^"]+)"', text)
            if match:
                return f"/series/comic/{match.group(1)}"
        return "/series/"

    def _parse_chapters_from_page_data(self, page_data: dict) -> list[dict]:
        chapters = []
        for ch in page_data.get("chapters", []):
            number = ch.get("number", 0)
            title = ch.get("title", "")
            is_locked = ch.get("isLocked", False)
            published_at = ch.get("publishedAt", "")
            ch_num = float(number) if number else 0
            ch_num_str = str(ch_num).rstrip("0").rstrip(".") if ch_num == int(ch_num) else str(ch_num)
            name = title if title else f"Chapter {ch_num_str}"
            if is_locked:
                name = f"\U0001f512 {name}"
            chapters.append({
                "number": ch_num,
                "name": name,
                "locked": is_locked,
                "published_at": published_at,
                "chapter_url_part": f"chapter/{ch_num_str}",
            })
        return chapters

    async def _fetch_chapters(self, manga_url: str, html: str) -> list[dict]:
        all_chapters = []

        page_data = self._extract_next_js(html)
        if page_data and "chapters" in page_data:
            all_chapters.extend(self._parse_chapters_from_page_data(page_data))
            total_pages = page_data.get("totalPages", 1)
            current_page = page_data.get("currentPage", 1)
            series_path = self._extract_series_path(html, manga_url)
            for page_num in range(current_page + 1, total_pages + 1):
                page_url = f"{self.BASE_URL}{series_path}?page={page_num}"
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    try:
                        resp = await client.get(page_url, headers=self.headers)
                        resp.raise_for_status()
                        page_html = resp.text
                        page_data_next = self._extract_next_js(page_html)
                        if page_data_next and "chapters" in page_data_next:
                            all_chapters.extend(self._parse_chapters_from_page_data(page_data_next))
                    except Exception as e:
                        logger.warning(f"[ VALIRSCANS ] Failed to fetch chapter page {page_num}: {e}")

        if not all_chapters:
            soup = BeautifulSoup(html, "html.parser")
            for a_tag in soup.select("a[href*='/chapter/']"):
                href = a_tag.get("href", "")
                name = a_tag.get_text(strip=True)
                if href.startswith("http"):
                    href = href.replace(self.BASE_URL, "")
                if not href.startswith("/"):
                    href = f"/{href}"
                num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
                if not num_match:
                    num_match = re.search(r"(\d+(?:\.\d+)?)", name)
                ch_num = float(num_match.group(1)) if num_match else 0
                all_chapters.append({
                    "number": ch_num,
                    "name": name or f"Chapter {ch_num}",
                    "locked": False,
                    "published_at": "",
                    "chapter_url_part": href,
                })

        return all_chapters

    def _filter_chapters(self, chapters: list[dict], start: int, end: int) -> list[dict]:
        filtered = [ch for ch in chapters if start <= ch["number"] <= end]
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if not chapter_url.startswith("http"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"

        rsc_headers = self.headers.copy()
        rsc_headers["rsc"] = "1"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=rsc_headers)
                resp.raise_for_status()
                text = resp.text
            except httpx.HTTPStatusError as e:
                raise ValirScansDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
            except Exception as e:
                raise ValirScansDownloadError(f"Failed to fetch chapter: {e}")

        images = []
        try:
            for m in re.finditer(r'"imageUrl"\s*:\s*"([^"]+)"', text):
                img_url = m.group(1)
                if img_url.startswith("//"):
                    img_url = "https:" + img_url
                images.append(img_url)
        except Exception:
            pass

        if not images:
            try:
                for m in re.finditer(r'"pageNumber"\s*:\s*\d+\s*,\s*"imageUrl"\s*:\s*"([^"]+)"', text):
                    img_url = m.group(1)
                    if img_url.startswith("//"):
                        img_url = "https:" + img_url
                    images.append(img_url)
            except Exception:
                pass

        if not images:
            soup = BeautifulSoup(text, "html.parser")
            for img in soup.select("img[src], img[data-src]"):
                src = (img.get("data-src") or img.get("src") or "").strip()
                if src and (src.endswith((".jpg", ".jpeg", ".png", ".webp")) or "/image" in src):
                    if src.startswith("//"):
                        src = "https:" + src
                    images.append(src)

        return images

    async def _download_image(self, session: aiohttp.ClientSession, url: str,
                              output_path: Path, semaphore: asyncio.Semaphore) -> Optional[Path]:
        async with semaphore:
            img_headers = self.headers.copy()
            img_headers["Accept"] = "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8"
            for attempt in range(5):
                try:
                    async with session.get(url, headers=img_headers,
                                          timeout=aiohttp.ClientTimeout(total=self.timeout)) as resp:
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

    async def _download_images(self, image_urls: list[str], output_dir: Path) -> list[Path]:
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

    async def download_chapters(self, manga_url: str, start_chapter: int, end_chapter: int,
                                output_dir: str, progress_callback: Optional[Callable] = None) -> dict:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        slug = self._extract_slug(manga_url)
        logger.info(f"[ VALIRSCANS ] Fetching manga details for slug: {slug}")
        if progress_callback:
            await progress_callback("Fetching manga details...")
        manga_page_url = manga_url if manga_url.startswith("http") else f"{self.BASE_URL}{manga_url}"
        html = await self._fetch_manga_page(manga_page_url)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(manga_page_url, html)
        if not all_chapters:
            raise ValirScansDownloadError(f"No chapters found for {title}")
        logger.info(f"[ VALIRSCANS ] Found {len(all_chapters)} total chapters for '{title}'")
        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)
        if not chapters:
            raise ValirScansChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")
        logger.info(f"[ VALIRSCANS ] {len(chapters)} chapters to download")
        series_path = self._extract_series_path(html)
        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_url_part = ch.get("chapter_url_part", "")
            if chapter_url_part.startswith("/"):
                chapter_url = f"{self.BASE_URL}{chapter_url_part}"
            else:
                chapter_url = f"{self.BASE_URL}{series_path}/{chapter_url_part}"
            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages...")
            logger.info(f"[ VALIRSCANS ] Downloading chapter {chapter_num}")
            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except ValirScansDownloadError as e:
                logger.warning(f"[ VALIRSCANS ] Skipping chapter {chapter_num}: {e}")
                continue
            if not image_urls:
                logger.warning(f"[ VALIRSCANS ] Chapter {chapter_num} has no pages, skipping")
                continue
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images...")
            downloaded = await self._download_images(image_urls, chapter_dir)
            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ VALIRSCANS ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ VALIRSCANS ] Chapter {chapter_num}: No images downloaded")
        return {"title": title, "chapter_paths": chapter_paths}
