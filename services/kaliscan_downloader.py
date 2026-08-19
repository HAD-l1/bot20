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


class KaliscanDownloadError(Exception):
    pass


class KaliscanChapterNotFoundError(Exception):
    pass


class KaliscanInvalidURLError(Exception):
    pass


class KaliscanDownloader:
    BASE_URL = "https://kaliscan.com"
    MIRRORED_URLS = ["kaliscan.com", "kaliscan.me", "kaliscan.io", "mgjinx.com"]

    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.headers["Referer"] = f"{self.BASE_URL}/"
        self.max_concurrent = settings.MAX_CONCURRENT_DOWNLOADS
        self.timeout = settings.DOWNLOAD_TIMEOUT

    def _extract_slug(self, url: str) -> str:
        url = url.strip().rstrip("/")
        parsed = urlparse(url)
        hostname = parsed.hostname or ""
        valid = any(m in hostname for m in self.MIRRORED_URLS)
        if not valid:
            raise KaliscanInvalidURLError(f"Not a valid Kaliscan URL: {url}")
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) >= 2 and path_parts[0] == "manga":
            return path_parts[1]
        if path_parts:
            return path_parts[-1]
        raise KaliscanInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def _extract_manga_id(self, slug: str) -> str:
        match = re.match(r"(\d+)-", slug)
        return match.group(1) if match else ""

    async def _fetch_manga_page(self, slug: str) -> str:
        url = f"{self.BASE_URL}/manga/{slug}/"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(url, headers=self.headers)
                resp.raise_for_status()
                return resp.text
            except httpx.HTTPStatusError as e:
                raise KaliscanDownloadError(f"HTTP error: {e.response.status_code}")
            except Exception as e:
                raise KaliscanDownloadError(f"Failed to fetch manga page: {e}")

    def _parse_title(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("h1, .post-title h1, .entry-title")
        if title_el:
            return re.sub(r'[<>:"/\\|?*]', "-", title_el.get_text(strip=True))
        og = soup.select_one("meta[property='og:title']")
        if og and og.get("content"):
            return re.sub(r'[<>:"/\\|?*]', "-", og["content"])
        return "Unknown"

    def _parse_manga_name_from_html(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        title_el = soup.select_one("h1, .post-title h1, .entry-title")
        if title_el:
            return title_el.get_text(strip=True)
        return ""

    async def _fetch_chapters(self, slug: str, html: str) -> list[dict]:
        chapters = []
        manga_id = self._extract_manga_id(slug)

        if manga_id:
            api_url = f"{self.BASE_URL}/api/manga/{manga_id}/chapters?source=detail"
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(api_url, headers=self.headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, list):
                            for ch in data:
                                ch_url = ch.get("url", ch.get("chapter_url", ""))
                                ch_name = ch.get("title", ch.get("chapter_title", ch.get("name", "")))
                                ch_num_str = ch.get("number", ch.get("chapter_number", "0"))
                                try:
                                    ch_num = float(ch_num_str)
                                except (ValueError, TypeError):
                                    num_match = re.search(r"(\d+(?:\.\d+)?)", str(ch_num_str))
                                    ch_num = float(num_match.group(1)) if num_match else 0
                                if ch_url.startswith("http"):
                                    ch_url = ch_url.replace(self.BASE_URL, "")
                                if not ch_url.startswith("/"):
                                    ch_url = f"/{ch_url}"
                                chapters.append({
                                    "url": ch_url,
                                    "name": ch_name or f"Chapter {ch_num}",
                                    "number": ch_num,
                                })
                        elif isinstance(data, dict):
                            ch_list = data.get("chapters", data.get("data", []))
                            for ch in ch_list:
                                ch_url = ch.get("url", ch.get("chapter_url", ""))
                                ch_name = ch.get("title", ch.get("chapter_title", ch.get("name", "")))
                                ch_num_str = ch.get("number", ch.get("chapter_number", "0"))
                                try:
                                    ch_num = float(ch_num_str)
                                except (ValueError, TypeError):
                                    num_match = re.search(r"(\d+(?:\.\d+)?)", str(ch_num_str))
                                    ch_num = float(num_match.group(1)) if num_match else 0
                                if ch_url.startswith("http"):
                                    ch_url = ch_url.replace(self.BASE_URL, "")
                                if not ch_url.startswith("/"):
                                    ch_url = f"/{ch_url}"
                                chapters.append({
                                    "url": ch_url,
                                    "name": ch_name or f"Chapter {ch_num}",
                                    "number": ch_num,
                                })
                        if chapters:
                            return chapters
                except Exception as e:
                    logger.warning(f"[ KALISCAN ] API chapter fetch failed: {e}")

        if manga_id:
            manga_name = self._parse_manga_name_from_html(html)
            legacy_url = f"{self.BASE_URL}/service/backend/chaplist/?manga_id={manga_id}&manga_name={manga_name}"
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(legacy_url, headers=self.headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        ch_list = data.get("chapter_list", data.get("chapters", []))
                        for ch in ch_list:
                            ch_url = ch.get("chapter_url", ch.get("url", ""))
                            ch_name = ch.get("chapter_title", ch.get("title", ""))
                            ch_num_str = ch.get("number", ch.get("chapter_number", "0"))
                            try:
                                ch_num = float(ch_num_str)
                            except (ValueError, TypeError):
                                num_match = re.search(r"(\d+(?:\.\d+)?)", str(ch_num_str))
                                ch_num = float(num_match.group(1)) if num_match else 0
                            if ch_url.startswith("http"):
                                ch_url = ch_url.replace(self.BASE_URL, "")
                            if not ch_url.startswith("/"):
                                ch_url = f"/{ch_url}"
                            chapters.append({
                                "url": ch_url,
                                "name": ch_name or f"Chapter {ch_num}",
                                "number": ch_num,
                            })
                        if chapters:
                            return chapters
                except Exception as e:
                    logger.warning(f"[ KALISCAN ] Legacy chapter fetch failed: {e}")

        soup = BeautifulSoup(html, "html.parser")
        for li in soup.select("#chapter-list > li"):
            a_tag = li.select_one("a")
            if not a_tag:
                continue
            href = a_tag.get("href", "")
            title_el = li.select_one(".chapter-title")
            name = title_el.get_text(strip=True) if title_el else a_tag.get_text(strip=True)
            if href.startswith("http"):
                href = href.replace(self.BASE_URL, "")
            if not href.startswith("/"):
                href = f"/{href}"
            num_match = re.search(r"Chapter\s+(\d+(?:\.\d+)?)", name, re.IGNORECASE)
            if not num_match:
                num_match = re.search(r"(\d+(?:\.\d+)?)", name)
            ch_num = float(num_match.group(1)) if num_match else 0
            chapters.append({"url": href, "name": name or f"Chapter {ch_num}", "number": ch_num})

        return chapters

    def _filter_chapters(self, chapters: list[dict], start: int, end: int) -> list[dict]:
        filtered = [ch for ch in chapters if start <= ch["number"] <= end]
        filtered.sort(key=lambda x: x["number"])
        return filtered

    async def _fetch_page_images(self, chapter_url: str) -> list[str]:
        if chapter_url.startswith("/"):
            chapter_url = f"{self.BASE_URL}{chapter_url}"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            try:
                resp = await client.get(chapter_url, headers=self.headers)
                resp.raise_for_status()
                html = resp.text
            except httpx.HTTPStatusError as e:
                raise KaliscanDownloadError(f"HTTP error fetching chapter: {e.response.status_code}")
            except Exception as e:
                raise KaliscanDownloadError(f"Failed to fetch chapter: {e}")

        soup = BeautifulSoup(html, "html.parser")
        images = []

        chapter_id_match = re.search(r'chapterId\s*=\s*(\d+)', html)
        if chapter_id_match:
            chapter_id = chapter_id_match.group(1)
            server_url = f"{self.BASE_URL}/service/backend/chapterServer/?server_id=1&chapter_id={chapter_id}"
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                try:
                    resp = await client.get(server_url, headers=self.headers)
                    if resp.status_code == 200:
                        server_html = resp.text
                        server_soup = BeautifulSoup(server_html, "html.parser")
                        for div in server_soup.select(".chapter-image[data-src]"):
                            src = div.get("data-src", "").strip()
                            if src:
                                images.append(src)
                        if not images:
                            for div in server_soup.select("[data-src]"):
                                src = div.get("data-src", "").strip()
                                if src and src.startswith("http"):
                                    images.append(src)
                        if images:
                            return images
                except Exception as e:
                    logger.warning(f"[ KALISCAN ] Chapter server API failed: {e}")

        for img in soup.select("#chapter-images img, .chapter-image[data-src], .reading-content img"):
            src = (img.get("data-src") or img.get("data-lazy-src")
                   or img.get("src") or "").strip()
            if not src:
                continue
            if src.startswith("//"):
                src = "https:" + src
            images.append(src)

        if not images:
            match = re.search(r'var\s+chapImages\s*=\s*["\']([^"\']+)["\']', html)
            if match:
                raw = match.group(1)
                parts = [p.strip() for p in raw.split(",") if p.strip()]
                server_match = re.search(r'var\s+mainServer\s*=\s*["\']([^"\']+)["\']', html)
                base = server_match.group(1) if server_match else ""
                for part in parts:
                    if part.startswith("http"):
                        images.append(part)
                    elif base:
                        images.append(f"{base.rstrip('/')}/{part.lstrip('/')}")
                    else:
                        images.append(part)

        return images

    async def _download_image(self, session: aiohttp.ClientSession, url: str,
                              output_path: Path, semaphore: asyncio.Semaphore) -> Optional[Path]:
        async with semaphore:
            for attempt in range(5):
                try:
                    async with session.get(url, headers=self.headers,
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
        logger.info(f"[ KALISCAN ] Fetching manga details for slug: {slug}")
        if progress_callback:
            await progress_callback("Fetching manga details...")
        html = await self._fetch_manga_page(slug)
        title = self._parse_title(html)
        all_chapters = await self._fetch_chapters(slug, html)
        if not all_chapters:
            raise KaliscanDownloadError(f"No chapters found for {title}")
        logger.info(f"[ KALISCAN ] Found {len(all_chapters)} total chapters for '{title}'")
        chapters = self._filter_chapters(all_chapters, start_chapter, end_chapter)
        if not chapters:
            raise KaliscanChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")
        logger.info(f"[ KALISCAN ] {len(chapters)} chapters to download")
        chapter_paths = []
        for idx, ch in enumerate(chapters):
            chapter_num = ch["number"]
            chapter_url = ch["url"]
            chapter_dir = output_path / str(int(chapter_num))
            chapter_dir.mkdir(parents=True, exist_ok=True)
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Fetching pages...")
            logger.info(f"[ KALISCAN ] Downloading chapter {chapter_num}")
            try:
                image_urls = await self._fetch_page_images(chapter_url)
            except KaliscanDownloadError as e:
                logger.warning(f"[ KALISCAN ] Skipping chapter {chapter_num}: {e}")
                continue
            if not image_urls:
                logger.warning(f"[ KALISCAN ] Chapter {chapter_num} has no pages, skipping")
                continue
            if progress_callback:
                await progress_callback(f"Chapter {chapter_num} ({idx + 1}/{len(chapters)}): Downloading {len(image_urls)} images...")
            downloaded = await self._download_images(image_urls, chapter_dir)
            if downloaded:
                chapter_paths.append(chapter_dir)
                logger.info(f"[ KALISCAN ] Chapter {chapter_num}: Downloaded {len(downloaded)} images")
            else:
                logger.warning(f"[ KALISCAN ] Chapter {chapter_num}: No images downloaded")
        return {"title": title, "chapter_paths": chapter_paths}
