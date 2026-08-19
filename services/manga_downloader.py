import asyncio
import logging
import re
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import aiohttp
import httpx
from bs4 import BeautifulSoup

from config.settings import settings

logger = logging.getLogger(__name__)

RETRYABLE_ERRORS = {500, 502, 503, 504, 408, 429}


class DownloadError(Exception):
    pass


class ChapterNotFoundError(Exception):
    pass


class InvalidURLError(Exception):
    pass


class MangaDownloader:
    def __init__(self):
        self.headers = settings.HEADERS.copy()
        self.container_selector = settings.CONTAINER_SELECTOR

    def extract_comic_id(self, url: str) -> int:
        parsed = urlparse(url)
        if "comic.naver.com" not in parsed.hostname:
            raise InvalidURLError(f"Not a valid Naver Webtoon URL: {url}")
        params = parse_qs(parsed.query)
        if "titleId" not in params:
            raise InvalidURLError(f"Missing titleId in URL: {url}")
        try:
            return int(params["titleId"][0])
        except (ValueError, IndexError):
            raise InvalidURLError(f"Invalid titleId in URL: {url}")

    async def get_comic_title(self, comic_id: int) -> str:
        url = f"https://comic.naver.com/webtoon/list?titleId={comic_id}"
        try:
            async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    meta = soup.find("meta", attrs={"property": "og:title"})
                    if meta and meta.get("content"):
                        title = meta["content"]
                        return re.sub(r'[<>:"/\\|?*]', "-", title)
        except Exception as e:
            logger.warning(f"Failed to get comic title: {e}")
        return f"comic_{comic_id}"

    async def fetch_episode_page(self, client: httpx.AsyncClient, url: str) -> Optional[str]:
        for attempt in range(settings.MAX_RETRIES if hasattr(settings, "MAX_RETRIES") else 5):
            try:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    return resp.text
                if resp.status_code in RETRYABLE_ERRORS:
                    wait = 2 ** attempt
                    logger.warning(f"HTTP {resp.status_code} for {url}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                if resp.status_code == 404:
                    raise ChapterNotFoundError(f"Chapter not found: {url}")
                raise DownloadError(f"HTTP {resp.status_code} for {url}")
            except (httpx.TimeoutException, httpx.ConnectError) as e:
                if attempt < 4:
                    wait = 2 ** attempt
                    logger.warning(f"Request error for {url}: {e}, retrying in {wait}s")
                    await asyncio.sleep(wait)
                    continue
                raise DownloadError(f"Request failed after retries: {e}")
        return None

    def extract_image_urls(self, html: str) -> list[str]:
        soup = BeautifulSoup(html, "html.parser")
        container = soup.select_one(self.container_selector)
        if not container:
            container = soup.find("div", class_=re.compile(r"content|viewer|image", re.I))
        if not container:
            all_imgs = soup.find_all("img")
            urls = []
            for img in all_imgs:
                src = img.get("src") or img.get("data-src") or ""
                if src and ("naver" in src or "http" in src) and any(ext in src.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                    urls.append(src)
            return urls
        img_tags = container.find_all("img")
        return [img["src"] for img in img_tags if img.get("src")]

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

    async def download_episode(
        self,
        comic_id: int,
        episode: int,
        output_dir: Path,
        semaphore: asyncio.Semaphore
    ) -> Path:
        url = f"https://comic.naver.com/webtoon/detail?titleId={comic_id}&no={episode}"

        async with httpx.AsyncClient(timeout=settings.REQUEST_TIMEOUT) as client:
            html = await self.fetch_episode_page(client, url)
        if not html:
            raise DownloadError(f"Failed to fetch episode page: {episode}")

        image_urls = self.extract_image_urls(html)
        if not image_urls:
            raise ChapterNotFoundError(f"No images found in chapter {episode}")

        ep_dir = output_dir / str(episode)
        ep_dir.mkdir(parents=True, exist_ok=True)

        async with aiohttp.ClientSession() as session:
            tasks = [
                self.download_image(session, img_url, ep_dir / f"{idx:03d}.jpg", semaphore)
                for idx, img_url in enumerate(image_urls)
            ]
            results = await asyncio.gather(*tasks)

        success_count = sum(1 for r in results if r)
        logger.info(f"Episode {episode}: {success_count}/{len(image_urls)} images downloaded")

        if success_count == 0:
            raise DownloadError(f"Failed to download any images for chapter {episode}")

        return ep_dir

    async def download_chapters(
        self,
        manga_url: str,
        start_chapter: int,
        end_chapter: int,
        output_directory: str,
        progress_callback=None
    ) -> dict:
        comic_id = self.extract_comic_id(manga_url)
        title = await self.get_comic_title(comic_id)
        base_dir = Path(output_directory) / title
        base_dir.mkdir(parents=True, exist_ok=True)

        semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_DOWNLOADS)
        chapter_paths = []
        total_chapters = end_chapter - start_chapter + 1

        for idx, chapter_num in enumerate(range(start_chapter, end_chapter + 1)):
            if progress_callback:
                progress_callback(f"Downloading chapter {chapter_num} ({idx+1}/{total_chapters})")
            try:
                ep_dir = await self.download_episode(comic_id, chapter_num, base_dir, semaphore)
                chapter_paths.append(ep_dir)
            except (ChapterNotFoundError, DownloadError) as e:
                logger.error(f"Chapter {chapter_num} failed: {e}")
                continue

        return {
            "title": title,
            "comic_id": comic_id,
            "chapter_paths": chapter_paths,
            "total_downloaded": len(chapter_paths),
            "total_requested": total_chapters
        }
