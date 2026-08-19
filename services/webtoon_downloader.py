import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import aiohttp
import httpx

from config.settings import settings

logger = logging.getLogger(__name__)

RETRYABLE_ERRORS = {500, 502, 503, 504, 408, 429}


class WebtoonDownloadError(Exception):
    pass


class WebtoonChapterNotFoundError(Exception):
    pass


class WebtoonInvalidURLError(Exception):
    pass


class WebtoonDownloader:
    BASE_URL = "https://www.webtoons.com"
    MOBILE_API_URL = "https://m.webtoons.com/api/v1"
    
    def __init__(self):
        self.headers = {
            "Referer": f"{self.BASE_URL}/",
            "User-Agent": settings.HEADERS.get("User-Agent",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        }
        self.mobile_headers = {
            "Referer": "https://m.webtoons.com/",
            "User-Agent": self.headers["User-Agent"]
        }
        self.cookies = {
            "ageGatePass": "true",
            "needGDPR": "false"
        }

    def extract_title_info(self, url: str) -> tuple[str, str]:
        parsed = urlparse(url)
        if "webtoons.com" not in parsed.hostname:
            raise WebtoonInvalidURLError(f"Not a valid WEBTOON URL: {url}")
        
        params = parse_qs(parsed.query)
        
        if "title_no" in params:
            title_no = params["title_no"][0]
        elif "titleNo" in params:
            title_no = params["titleNo"][0]
        else:
            raise WebtoonInvalidURLError(f"Missing title_no in URL: {url}")
        
        path_parts = [p for p in parsed.path.split("/") if p]
        
        manga_type = "webtoon"
        if len(path_parts) >= 2:
            if path_parts[1] == "canvas":
                manga_type = "canvas"
        
        return title_no, manga_type

    def extract_lang_code(self, url: str) -> str:
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split("/") if p]
        
        if path_parts:
            lang = path_parts[0]
            if lang in ["en", "id", "th", "es", "fr", "zh-hant", "de"]:
                return lang
        
        return "en"

    async def get_manga_title(self, title_no: str, manga_type: str, lang: str = "en") -> str:
        url = f"{self.BASE_URL}/{lang}/"
        if manga_type == "canvas":
            url += "challenge/"
        url += f"?title_no={title_no}"
        
        try:
            async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    title = self._extract_title_from_html(resp.text)
                    if title:
                        return re.sub(r'[<>:"/\\|?*]', "-", title)
        except Exception as e:
            logger.warning(f"Failed to get manga title: {e}")
        return f"webtoon_{title_no}"

    def _extract_title_from_html(self, html: str) -> Optional[str]:
        match = re.search(r'<title[^>]*>([^<]+)</title>', html, re.IGNORECASE)
        if match:
            title = match.group(1).strip()
            title = re.sub(r'\s*[-|].*$', '', title)
            title = title.replace("LINE WEBTOON", "").strip()
            return title if title else None
        return None

    async def fetch_chapters_from_api(
        self,
        title_no: str,
        manga_type: str,
        lang: str = "en"
    ) -> list[dict]:
        url = f"{self.MOBILE_API_URL}/{manga_type}/{title_no}/episodes"
        params = {"pageSize": "99999"}
        
        if manga_type == "canvas":
            params["readingLanguageCode"] = lang
        
        try:
            async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
                resp = await client.get(url, headers=self.mobile_headers, params=params)
                if resp.status_code == 200:
                    return self._parse_chapters_from_api(resp.json())
                else:
                    logger.warning(f"API returned status {resp.status_code}")
        except Exception as e:
            logger.warning(f"Failed to fetch chapters from API: {e}")
        
        return []

    def _parse_chapters_from_api(self, data: dict) -> list[dict]:
        chapters = []
        
        try:
            result = data.get("result", {})
            episode_list = result.get("episodeList", [])
            
            for idx, episode in enumerate(episode_list):
                title = episode.get("episodeTitle", "")
                viewer_link = episode.get("viewerLink", "")
                
                if not viewer_link:
                    continue
                
                chapter_num = self._extract_chapter_number(title, idx)
                
                chapters.append({
                    "title": title,
                    "viewer_link": viewer_link,
                    "number": chapter_num,
                    "date": episode.get("exposureDateMillis", 0)
                })
        except Exception as e:
            logger.warning(f"Failed to parse chapters: {e}")
        
        return chapters

    def _extract_chapter_number(self, title: str, fallback_idx: int) -> float:
        patterns = [
            r'(?:ch(?:apter)?\.?|ep(?:isode)?\.?)\s*(\d+(?:\.\d+)?)',
            r'(?:season\s+\d+\s*[.:]\s*)?(\d+(?:\.\d+)?)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, title, re.IGNORECASE)
            if match:
                return float(match.group(1))
        
        return float(fallback_idx + 1)

    async def fetch_chapter_page(self, client: httpx.AsyncClient, url: str) -> Optional[str]:
        for attempt in range(5):
            try:
                resp = await client.get(url, headers=self.headers, cookies=self.cookies)
                if resp.status_code == 200:
                    return resp.text
                if resp.status_code in RETRYABLE_ERRORS:
                    wait = 2 ** attempt
                    logger.warning(f"HTTP {resp.status_code} for {url}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                if resp.status_code == 404:
                    raise WebtoonChapterNotFoundError(f"Chapter not found: {url}")
                raise WebtoonDownloadError(f"HTTP {resp.status_code} for {url}")
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                if attempt < 4:
                    wait = 2 ** attempt
                    logger.warning(f"Request error for {url}: {e}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                raise WebtoonDownloadError(f"Request failed after retries: {e}")
        return None

    def extract_image_urls(self, html: str) -> list[str]:
        urls = self._extract_images_from_viewer(html)
        if urls:
            return urls
        
        urls = self._extract_motion_toon_images(html)
        return urls

    def _extract_images_from_viewer(self, html: str) -> list[str]:
        urls = []
        
        pattern = r'<img[^>]+data-url\s*=\s*["\']([^"\']+)["\']'
        matches = re.findall(pattern, html, re.IGNORECASE)
        
        for url in matches:
            if url.startswith("//"):
                url = "https:" + url
            elif url.startswith("/"):
                url = f"{self.BASE_URL}{url}"
            
            if self._is_valid_image_url(url):
                url = self._optimize_image_url(url)
                urls.append(url)
        
        return urls

    def _extract_motion_toon_images(self, html: str) -> list[str]:
        urls = []
        
        doc_url_match = re.search(r"documentURL\s*:\s*['\"]([^'\"]+)['\"]", html)
        motion_path_match = re.search(r"jpg\s*:\s*['\"]([^'\"]+)\{", html)
        
        if doc_url_match and motion_path_match:
            motion_path = motion_path_match.group(1)
            
            pattern = r'"(layer[^"]*?)"\s*:\s*"([^"]+)"'
            matches = re.findall(pattern, html)
            
            for key, filename in matches:
                if "layer" in key:
                    url = motion_path + filename
                    if self._is_valid_image_url(url):
                        urls.append(url)
        
        return urls

    def _is_valid_image_url(self, url: str) -> bool:
        url_lower = url.lower()
        invalid_extensions = ['.mp4', '.mp3', '.webm', '.ogg']
        if any(ext in url_lower for ext in invalid_extensions):
            return False
        
        return 'webtoons' in url_lower or any(ext in url_lower for ext in ['.jpg', '.jpeg', '.png', '.webp'])

    def _optimize_image_url(self, url: str) -> str:
        if "type=q90" in url:
            url = url.replace("type=q90", "")
            url = url.rstrip("?&")
        return url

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
                    async with client.get(url, headers=self.headers, timeout=aiohttp.ClientTimeout(total=settings.DOWNLOAD_TIMEOUT)) as resp:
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
        viewer_link: str,
        chapter_num: float,
        output_dir: Path,
        semaphore: asyncio.Semaphore
    ) -> Path:
        if viewer_link.startswith("/"):
            viewer_link = f"{self.BASE_URL}{viewer_link}"
        
        async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
            html = await self.fetch_chapter_page(client, viewer_link)
        if not html:
            raise WebtoonDownloadError(f"Failed to fetch chapter page: {chapter_num}")

        image_urls = self.extract_image_urls(html)
        if not image_urls:
            raise WebtoonChapterNotFoundError(f"No images found in chapter {chapter_num}")

        chapter_dir_name = f"chapter_{chapter_num:g}"
        ep_dir = output_dir / chapter_dir_name
        ep_dir.mkdir(parents=True, exist_ok=True)

        async with aiohttp.ClientSession() as session:
            tasks = [
                self.download_image(session, img_url, ep_dir / f"{idx:03d}.jpg", semaphore)
                for idx, img_url in enumerate(image_urls)
            ]
            results = await asyncio.gather(*tasks)

        success_count = sum(1 for r in results if r)
        logger.info(f"Chapter {chapter_num}: {success_count}/{len(image_urls)} images downloaded")

        if success_count == 0:
            raise WebtoonDownloadError(f"Failed to download any images for chapter {chapter_num}")

        return ep_dir

    async def download_chapters(
        self,
        manga_url: str,
        start_chapter: int,
        end_chapter: int,
        output_directory: str,
        progress_callback=None
    ) -> dict:
        title_no, manga_type = self.extract_title_info(manga_url)
        lang = self.extract_lang_code(manga_url)
        title = await self.get_manga_title(title_no, manga_type, lang)
        base_dir = Path(output_directory) / title
        base_dir.mkdir(parents=True, exist_ok=True)

        semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_DOWNLOADS)
        chapter_paths = []

        chapters = await self.fetch_chapters_from_api(title_no, manga_type, lang)
        
        if not chapters:
            raise WebtoonDownloadError(f"No chapters found for title: {title_no}")

        chapters_to_download = [
            ch for ch in chapters
            if start_chapter <= ch["number"] <= end_chapter
        ]

        if not chapters_to_download:
            raise WebtoonChapterNotFoundError(f"No chapters found in range {start_chapter}-{end_chapter}")

        for idx, chapter in enumerate(chapters_to_download):
            if progress_callback:
                progress_callback(f"Downloading chapter {chapter['number']} ({idx+1}/{len(chapters_to_download)})")
            try:
                ep_dir = await self.download_chapter(
                    chapter["viewer_link"],
                    chapter["number"],
                    base_dir,
                    semaphore
                )
                chapter_paths.append(ep_dir)
            except (WebtoonChapterNotFoundError, WebtoonDownloadError) as e:
                logger.error(f"Chapter {chapter['number']} failed: {e}")
                continue

        return {
            "title": title,
            "title_no": title_no,
            "chapter_paths": chapter_paths,
            "total_downloaded": len(chapter_paths),
            "total_requested": end_chapter - start_chapter + 1
        }
