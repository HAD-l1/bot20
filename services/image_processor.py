import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFile

from config.settings import settings

logger = logging.getLogger(__name__)

ImageFile.LOAD_TRUNCATED_IMAGES = True
Image.MAX_IMAGE_PIXELS = None

IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp", "avif"}


def open_image_robust(path) -> Optional[Image.Image]:
    try:
        img = Image.open(path)
        img.load()
        return img
    except Exception as e:
        logger.warning(f"Could not open image {path}: {e}")
        return None


def get_image_size_fast(path) -> tuple[int, int]:
    try:
        with Image.open(path) as img:
            return img.width, img.height
    except Exception:
        return (0, 0)


def process_and_resize(args) -> Optional[Image.Image]:
    path, target_width, target_height = args
    img = open_image_robust(path)
    if img:
        try:
            if img.size != (target_width, target_height):
                resized = img.resize((target_width, target_height), resample=Image.Resampling.LANCZOS)
                img.close()
                return resized
            return img
        except Exception as e:
            logger.error(f"Error resizing {path}: {e}")
            img.close()
    return None


def _is_row_uniform(img_array: np.ndarray, row: int, width: int, ignorable_pixels: int, threshold: int) -> bool:
    row_pixels = img_array[row]
    if len(row_pixels) <= ignorable_pixels * 2 + 1:
        return False
    for index in range(ignorable_pixels + 1, width - ignorable_pixels):
        value_diff = int(row_pixels[index]) - int(row_pixels[index - 1])
        if value_diff > threshold or value_diff < -threshold:
            return False
    return True


def find_safe_cut_points(image: Image.Image, slices_count: int) -> list[int]:
    gray_img = image.convert("L")
    combined_img = np.array(gray_img)
    height, width = combined_img.shape

    if height == 0 or slices_count <= 0:
        return []

    split_height = int(height / slices_count)

    if split_height < 50:
        even_cuts = []
        for i in range(1, int(slices_count)):
            cut_point = int((height * i) / slices_count)
            even_cuts.append(cut_point)
        even_cuts.append(height)
        return even_cuts

    scan_step = 5
    ignorable_pixels = max(15, int(width * 0.03))
    sensitivity = 90
    threshold = int(255 * (1 - (sensitivity / 100)))
    last_row = height
    vertical_check_offsets = [-25, -15, -8, 8, 15, 25]

    slice_locations = [0]
    row = split_height
    move_up = True

    while row < last_row:
        if row >= last_row:
            break

        can_slice = _is_row_uniform(combined_img, row, width, ignorable_pixels, threshold)

        if can_slice:
            for offset in vertical_check_offsets:
                check_row = row + offset
                if 0 <= check_row < last_row:
                    if not _is_row_uniform(combined_img, check_row, width, ignorable_pixels, threshold):
                        can_slice = False
                        break

        if can_slice:
            slice_locations.append(row)
            row += split_height
            move_up = True
            continue

        if row - slice_locations[-1] <= 0.4 * split_height:
            row = slice_locations[-1] + split_height
            move_up = False

        if move_up:
            row -= scan_step
            if row <= slice_locations[-1]:
                row = slice_locations[-1] + scan_step
                move_up = False
            continue

        row += scan_step

    if slice_locations[-1] != last_row:
        slice_locations.append(last_row)

    slice_locations = sorted(list(set(slice_locations)))

    min_height = 10
    validated_cuts = [slice_locations[0]]
    for i in range(1, len(slice_locations)):
        if slice_locations[i] - validated_cuts[-1] >= min_height:
            validated_cuts.append(slice_locations[i])

    if validated_cuts[-1] != height:
        validated_cuts[-1] = height

    if len(validated_cuts) <= 1 and slices_count > 0:
        even_cuts = []
        for i in range(1, int(np.ceil(slices_count))):
            cp = int((height * i) / slices_count)
            if 0 < cp < height:
                even_cuts.append(cp)
        even_cuts.append(height)
        validated_cuts = even_cuts

    return validated_cuts[1:]


def _cap_slice_gaps(cut_points: list[int], max_height: int) -> list[int]:
    if not max_height or max_height <= 0 or not cut_points:
        return cut_points
    capped = [cut_points[0]]
    for cp in cut_points[1:]:
        prev = capped[-1]
        while cp - prev > max_height:
            prev += max_height
            capped.append(prev)
        capped.append(cp)
    return capped


class ImageProcessor:
    def __init__(self):
        self.target_width = settings.IMAGE_WIDTH
        self.max_height = settings.IMAGE_MAX_HEIGHT
        self.image_format = settings.IMAGE_FORMAT
        self.quality = settings.IMAGE_QUALITY

    def get_sorted_images(self, chapter_dir: Path) -> list[Path]:
        images = []
        for f in sorted(chapter_dir.iterdir()):
            if f.is_file() and f.suffix[1:].lower() in IMAGE_EXTENSIONS:
                images.append(f)
        return images

    def merge_images_vertical(
        self,
        image_paths: list[Path],
        target_width: int,
        max_workers: int = 8
    ) -> Optional[Image.Image]:
        if not image_paths:
            return None

        dimensions = []
        max_w = 0
        for path in image_paths:
            w, h = get_image_size_fast(path)
            if w > 0 and h > 0:
                dimensions.append((w, h))
                if w > max_w:
                    max_w = w
            else:
                dimensions.append((0, 0))

        effective_width = target_width if target_width > 0 else max_w
        if effective_width <= 0:
            return None

        final_heights = []
        valid_indices = []
        for i, (w, h) in enumerate(dimensions):
            if w > 0:
                new_h = int((effective_width / float(w)) * h)
                final_heights.append(new_h)
                valid_indices.append(i)

        total_height = sum(final_heights)
        if total_height <= 0:
            return None

        try:
            dst = Image.new("RGB", (effective_width, total_height))
        except Exception as e:
            logger.error(f"Memory error creating canvas: {e}")
            return None

        tasks = [(image_paths[i], effective_width, h) for i, h in zip(valid_indices, final_heights)]

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            results = executor.map(process_and_resize, tasks)
            current_height = 0
            for img in results:
                if img:
                    dst.paste(img, (0, current_height))
                    current_height += img.height
                    img.close()

        return dst

    def slice_and_save(
        self,
        image: Image.Image,
        output_dir: Path,
        chapter_name: str
    ) -> list[Path]:
        height = image.height
        slices_count = max(1, int(np.ceil(height / self.max_height)))

        cut_points = find_safe_cut_points(image, slices_count)
        cut_points = [0] + cut_points

        target_max_h = int(height / float(slices_count)) if slices_count > 0 else height

        cut_points = _cap_slice_gaps(cut_points, target_max_h)

        filtered_cuts = [cut_points[0]]
        for cp in cut_points[1:]:
            if cp - filtered_cuts[-1] >= 5:
                filtered_cuts.append(cp)
            elif cp == cut_points[-1]:
                if len(filtered_cuts) >= 2:
                    floor = filtered_cuts[-2] + 5
                    filtered_cuts[-1] = max(floor, cp - 5)
                    filtered_cuts.append(cp)
                else:
                    filtered_cuts[-1] = cp
        cut_points = filtered_cuts

        output_dir.mkdir(parents=True, exist_ok=True)
        output_files = []
        width = image.width

        for i in range(1, len(cut_points)):
            start, end = cut_points[i - 1], cut_points[i]
            slice_img = image.crop((0, start, width, end))

            if len(cut_points) - 1 > 1:
                filename = f"{chapter_name}_{i:03d}.jpg"
            else:
                filename = f"{chapter_name}.jpg"

            filepath = output_dir / filename
            slice_img.convert("RGB").save(filepath, format="JPEG", quality=self.quality, optimize=True)
            output_files.append(filepath)
            slice_img.close()

        return output_files

    def process_chapter(
        self,
        chapter_dir: Path,
        output_dir: Path,
        chapter_name: str
    ) -> list[Path]:
        images = self.get_sorted_images(chapter_dir)
        if not images:
            logger.warning(f"No images found in {chapter_dir}")
            return []

        merged = self.merge_images_vertical(images, self.target_width)
        if merged is None:
            logger.error(f"Failed to merge images from {chapter_dir}")
            return []

        output_files = self.slice_and_save(merged, output_dir, chapter_name)
        merged.close()

        logger.info(f"Processed {chapter_dir.name}: {len(output_files)} output files")
        return output_files
