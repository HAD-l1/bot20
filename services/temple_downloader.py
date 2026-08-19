import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import aiohttp
import httpx

from config.settings import settings

logger = logging.getLogger(__name__)

RETRYABLE_ERRORS = {500, 502, 503, 504, 408, 429}


class TempleDownloadError(Exception):
    pass


class TempleChapterNotFoundError(Exception):
    pass


class TempleInvalidURLError(Exception):
    pass


class TempleDownloader:
    BASE_URL = "https://templetoons.com"
    
    def __init__(self):
        self.rsc_headers = {
            "rsc": "1",
            "referer": f"{self.BASE_URL}/",
            "origin": self.BASE_URL,
            "User-Agent": settings.HEADERS.get("User-Agent", 
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        }
        self.image_headers = {
            "referer": f"{self.BASE_URL}/",
            "origin": self.BASE_URL,
            "User-Agent": self.rsc_headers["User-Agent"]
        }

    def extract_manga_slug(self, url: str) -> str:
        parsed = urlparse(url)
        if "templetoons.com" not in parsed.hostname:
            raise TempleInvalidURLError(f"Not a valid Temple Scan URL: {url}")
        
        path_parts = [p for p in parsed.path.split("/") if p]
        
        if len(path_parts) >= 1 and path_parts[0] == "comic":
            if len(path_parts) >= 2:
                return path_parts[1]
        
        if len(path_parts) >= 1:
            return path_parts[0]
        
        raise TempleInvalidURLError(f"Cannot extract manga slug from URL: {url}")

    def extract_chapter_slug(self, url: str) -> Optional[str]:
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split("/") if p]
        
        if len(path_parts) >= 3 and path_parts[0] == "comic":
            return path_parts[2]
        
        return None

    async def get_manga_title(self, slug: str) -> str:
        url = f"{self.BASE_URL}/comic/{slug}"
        try:
            async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
                resp = await client.get(url, headers=self.rsc_headers)
                if resp.status_code == 200:
                    title = self._extract_title_from_rsc(resp.text)
                    if title:
                        return re.sub(r'[<>:"/\\|?*]', "-", title)
                    
                    title = self._extract_title_from_html(resp.text)
                    if title:
                        return re.sub(r'[<>:"/\\|?*]', "-", title)
        except Exception as e:
            logger.warning(f"Failed to get manga title: {e}")
        return f"manga_{slug}"

    def _extract_title_from_rsc(self, rsc_text: str) -> Optional[str]:
        patterns = [
            r'"title"\s*:\s*"([^"]+)"',
            r'"SeriesDetails"[^}]*"title"\s*:\s*"([^"]+)"',
        ]
        for pattern in patterns:
            match = re.search(pattern, rsc_text)
            if match:
                return match.group(1)
        return None

    def _extract_title_from_html(self, html: str) -> Optional[str]:
        match = re.search(r'<title[^>]*>([^<]+)</title>', html, re.IGNORECASE)
        if match:
            title = match.group(1).strip()
            title = re.sub(r'\s*[-|].*$', '', title)
            return title
        return None

    async def fetch_chapter_page(self, client: httpx.AsyncClient, url: str) -> Optional[str]:
        for attempt in range(5):
            try:
                resp = await client.get(url, headers=self.rsc_headers)
                if resp.status_code == 200:
                    return resp.text
                if resp.status_code in RETRYABLE_ERRORS:
                    wait = 2 ** attempt
                    logger.warning(f"HTTP {resp.status_code} for {url}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                if resp.status_code == 404:
                    raise TempleChapterNotFoundError(f"Chapter not found: {url}")
                raise TempleDownloadError(f"HTTP {resp.status_code} for {url}")
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                if attempt < 4:
                    wait = 2 ** attempt
                    logger.warning(f"Request error for {url}: {e}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                raise TempleDownloadError(f"Request failed after retries: {e}")
        return None

    def extract_image_urls(self, rsc_text: str) -> list[str]:
        urls = self._extract_pages_from_rsc(rsc_text)
        if urls:
            return urls
        
        urls = self._extract_pages_from_json(rsc_text)
        if urls:
            return urls
        
        urls = self._extract_images_from_html(rsc_text)
        return urls

    def _extract_pages_from_rsc(self, rsc_text: str) -> list[str]:
        patterns = [
            r'"pages"\s*:\s*\[([^\]]+)\]',
            r'"PagesList"[^}]*"pages"\s*:\s*\[([^\]]+)\]',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, rsc_text)
            if match:
                urls_str = match.group(1)
                urls = re.findall(r'"(https?://[^"]+)"', urls_str)
                if urls:
                    return [url for url in urls if self._is_image_url(url)]
        
        return []

    def _extract_pages_from_json(self, rsc_text: str) -> list[str]:
        try:
            lines = rsc_text.split('\n')
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                
                if line.startswith('"'):
                    try:
                        data = json.loads(line)
                        if isinstance(data, dict) and "pages" in data:
                            pages = data["pages"]
                            if isinstance(pages, list):
                                return [url for url in pages if isinstance(url, str) and self._is_image_url(url)]
                    except json.JSONDecodeError:
                        continue
        except Exception:
            pass
        return []

    def _extract_images_from_html(self, html: str) -> list[str]:
        urls = []
        
        img_pattern = r'<img[^>]+(?:src|data-src)\s*=\s*["\']([^"\']+)["\']'
        matches = re.findall(img_pattern, html, re.IGNORECASE)
        
        for url in matches:
            if self._is_image_url(url):
                if url.startswith("//"):
                    url = "https:" + url
                elif url.startswith("/"):
                    url = f"{self.BASE_URL}{url}"
                urls.append(url)
        
        return urls

    def _is_image_url(self, url: str) -> bool:
        url_lower = url.lower()
        image_extensions = ['.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif']
        if any(ext in url_lower for ext in image_extensions):
            return True
        
        if 'media.templetoons.com' in url_lower or 'templetoons.com' in url_lower:
            if '/file/' in url_lower or '/image/' in url_lower:
                return True
        
        return False

    async def download_image(
        self,
        client: aiohttp.ClientSession,
        url: str,
        save_path: Path,
        semaphore: asyncio.Semaphore
    ) -> bool:
        if save_path.exists() and save_path.stat().st_size > 1024:
            return True

        async with semaphore:
            max_retries = 5
            for attempt in range(max_retries):
                try:
                    async with client.get(url, headers=self.image_headers, timeout=aiohttp.ClientTimeout(total=settings.DOWNLOAD_TIMEOUT)) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            save_path.parent.mkdir(parents=True, exist_ok=True)
                            tmp_path = save_path.with_suffix(".tmp")
                            tmp_path.write_bytes(data)
                            if tmp_path.stat().st_size > 1024:
                                tmp_path.rename(save_path)
                                return True
                            else:
                                tmp_path.unlink()
                        elif resp.status in RETRYABLE_ERRORS:
                            wait = 2 ** attempt
                            logger.warning(f"HTTP {resp.status} downloading {url}, retry {attempt+1}/{max_retries}")
                            await asyncio.sleep(wait)
                            continue
                        else:
                            logger.error(f"HTTP {resp.status} downloading {url} (non-retryable)")
                            return False
                except asyncio.TimeoutError:
                    if attempt < max_retries - 1:
                        wait = 2 ** attempt
                        logger.warning(f"Timeout downloading {url}, retry {attempt+1}/{max_retries}")
                        await asyncio.sleep(wait)
                        continue
                    return False
                except Exception as e:
                    if attempt < max_retries - 1:
                        wait = 2 ** attempt
                        logger.warning(f"Error downloading {url}: {e}, retry {attempt+1}/{max_retries}")
                        await asyncio.sleep(wait)
                        continue
                    return False
            return False

    async def download_chapter(
        self,
        manga_slug: str,
        chapter_slug: str,
        output_dir: Path,
        semaphore: asyncio.Semaphore
    ) -> Path:
        url = f"{self.BASE_URL}/comic/{manga_slug}/{chapter_slug}"

        async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
            html = await self.fetch_chapter_page(client, url)
        if not html:
            raise TempleDownloadError(f"Failed to fetch chapter page: {chapter_slug}")

        image_urls = self.extract_image_urls(html)
        if not image_urls:
            raise TempleChapterNotFoundError(f"No images found in chapter {chapter_slug}")

        ep_dir = output_dir / chapter_slug
        ep_dir.mkdir(parents=True, exist_ok=True)

        async with aiohttp.ClientSession() as session:
            tasks = [
                self.download_image(session, img_url, ep_dir / f"{idx:03d}.jpg", semaphore)
                for idx, img_url in enumerate(image_urls)
            ]
            results = await asyncio.gather(*tasks)

        success_count = sum(1 for r in results if r)
        logger.info(f"Chapter {chapter_slug}: {success_count}/{len(image_urls)} images downloaded")

        if success_count == 0:
            raise TempleDownloadError(f"Failed to download any images for chapter {chapter_slug}")

        return ep_dir

    async def download_chapters(
        self,
        manga_url: str,
        start_chapter: int,
        end_chapter: int,
        output_directory: str,
        progress_callback=None
    ) -> dict:
        manga_slug = self.extract_manga_slug(manga_url)
        title = await self.get_manga_title(manga_slug)
        base_dir = Path(output_directory) / title
        base_dir.mkdir(parents=True, exist_ok=True)

        semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_DOWNLOADS)
        chapter_paths = []
        total_chapters = end_chapter - start_chapter + 1

        chapter_slugs = await self._get_chapter_slugs(manga_slug)
        
        if not chapter_slugs:
            raise TempleDownloadError(f"No chapters found for manga: {manga_slug}")

        chapters_to_download = []
        for idx, chapter_num in enumerate(range(start_chapter, end_chapter + 1)):
            slug = self._find_chapter_slug(chapter_slugs, chapter_num)
            if slug:
                chapters_to_download.append((chapter_num, slug))
            else:
                logger.warning(f"Chapter {chapter_num} not found, skipping")

        if not chapters_to_download:
            raise TempleChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")

        for idx, (chapter_num, chapter_slug) in enumerate(chapters_to_download):
            if progress_callback:
                progress_callback(f"Downloading chapter {chapter_num} ({idx+1}/{len(chapters_to_download)})")
            try:
                ep_dir = await self.download_chapter(manga_slug, chapter_slug, base_dir, semaphore)
                chapter_paths.append(ep_dir)
            except (TempleChapterNotFoundError, TempleDownloadError) as e:
                logger.error(f"Chapter {chapter_num} failed: {e}")
                continue

        return {
            "title": title,
            "manga_slug": manga_slug,
            "chapter_paths": chapter_paths,
            "total_downloaded": len(chapter_paths),
            "total_requested": total_chapters
        }

    async def _get_chapter_slugs(self, manga_slug: str) -> list[dict]:
        url = f"{self.BASE_URL}/comic/{manga_slug}"
        try:
            async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
                resp = await client.get(url, headers=self.rsc_headers)
                if resp.status_code == 200:
                    return self._parse_chapter_slugs(resp.text)
        except Exception as e:
            logger.warning(f"Failed to get chapter slugs: {e}")
        return []

    def _parse_chapter_slugs(self, rsc_text: str) -> list[dict]:
        chapters = []
        
        patterns = [
            r'"Chapter"\s*:\s*\[([^\]]*(?:\[[^\]]*\])*[^\]]*)\]',
            r'"chapters"\s*:\s*\[([^\]]*(?:\[[^\]]*\])*[^\]]*)\]',
        ]
        
        for pattern in patterns:
            matches = re.finditer(pattern, rsc_text)
            for match in matches:
                try:
                    chapter_data = match.group(1)
                    chapter_objects = re.findall(
                        r'\{[^}]*"chapter_slug"\s*:\s*"([^"]+)"[^}]*"chapter_name"\s*:\s*"([^"]+)"[^}]*\}',
                        chapter_data
                    )
                    
                    for slug, name in chapter_objects:
                        num_match = re.search(r'(\d+)', name)
                        if num_match:
                            chapters.append({
                                "slug": slug,
                                "name": name,
                                "number": int(num_match.group(1))
                            })
                except Exception:
                    continue
        
        if not chapters:
            slug_pattern = r'"chapter_slug"\s*:\s*"([^"]+)"'
            name_pattern = r'"chapter_name"\s*:\s*"([^"]+)"'
            
            slugs = re.findall(slug_pattern, rsc_text)
            names = re.findall(name_pattern, rsc_text)
            
            for slug, name in zip(slugs, names):
                num_match = re.search(r'(\d+)', name)
                if num_match:
                    chapters.append({
                        "slug": slug,
                        "name": name,
                        "number": int(num_match.group(1))
                    })
        
        return chapters

    def _find_chapter_slug(self, chapter_slugs: list[dict], chapter_num: int) -> Optional[str]:
        for chapter in chapter_slugs:
            if chapter["number"] == chapter_num:
                return chapter["slug"]
        
        for chapter in chapter_slugs:
            if chapter_num in chapter.get("name", ""):
                return chapter["slug"]
        
        return None
