import logging
import os
import re
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import text

from .db import ROOT_DIR, engine


PHOTO_DIR = Path(os.getenv("HOUSE_PHOTO_DIR") or ROOT_DIR / "_build" / "house-photos")
PHOTO_LIMIT = 8
PHOTO_BYTES = 5 * 1024 * 1024
FORMATS = ("JPEG", "PNG", "WEBP")
PHOTO_CATEGORIES = ("客厅", "卧室", "厨房", "卫生间", "阳台", "其他")
logger = logging.getLogger(__name__)


def prepare_photos(photos: list[UploadFile], categories: list[str] | None, *,
                   max_side: int = 2000) -> list[tuple[bytes, str | None]]:
    if not 1 <= len(photos) <= PHOTO_LIMIT:
        raise HTTPException(422, f"请选择 1 至 {PHOTO_LIMIT} 张照片。")
    if categories is not None and (
        len(categories) != len(photos)
        or any(category not in PHOTO_CATEGORIES for category in categories)
    ):
        raise HTTPException(422, "请为每张照片选择有效的空间分类。")
    photo_categories = categories if categories is not None else [None] * len(photos)
    images = []
    for number, (photo, category) in enumerate(zip(photos, photo_categories), start=1):
        raw = photo.file.read(PHOTO_BYTES + 1)
        if len(raw) > PHOTO_BYTES:
            raise HTTPException(413, f"第 {number} 张照片超过 5 MB。")
        try:
            with Image.open(BytesIO(raw), formats=FORMATS) as image:
                if image.width * image.height > 48_000_000:
                    raise HTTPException(422, f"第 {number} 张照片像素过多，请缩小后上传。")
                corrected = ImageOps.exif_transpose(image)
                corrected.thumbnail((max_side, max_side))
                converted = corrected.convert("RGB")
                output = BytesIO()
                converted.save(output, format="JPEG", quality=87)
                images.append((output.getvalue(), category))
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
            raise HTTPException(422, f"第 {number} 张照片无法读取，请使用 JPG、PNG 或 WebP。") from error
    return images


def write_photos(connection, house_id, photos, written):
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, (photo, category) in enumerate(photos):
        filename = f"{uuid4().hex}.jpg"
        path = PHOTO_DIR / filename
        with path.open("xb") as output:
            written.append(path)
            output.write(photo)
        rows.append({"house_id": house_id, "file_url": f"/media/house/{filename}",
                     "is_cover": int(index == 0), "sort_no": index, "category": category})
    connection.execute(text("""
        INSERT INTO house_media (house_id, file_url, is_cover, sort_no, category)
        VALUES (:house_id, :file_url, :is_cover, :sort_no, :category)
    """), rows)


def visible_photo_path(filename, session):
    with engine.connect() as connection:
        allowed = connection.execute(text("""
            SELECT 1 FROM house_media m JOIN house h USING (house_id)
            WHERE m.file_url = :url
              AND (h.status IN (1, 3) OR h.landlord_id = :user_id OR :admin)
        """), {"url": f"/media/house/{filename}", "user_id": session["user_id"],
                "admin": session["role_code"] == "admin"}).first()
    path = PHOTO_DIR / filename
    if not allowed or not path.is_file():
        raise HTTPException(404, "找不到这张房源照片。")
    return path


def remove_photo_files(urls):
    for url in urls:
        match = re.fullmatch(r"/media/house/([0-9a-f]{32}\.jpg)", url)
        if match:
            try:
                (PHOTO_DIR / match[1]).unlink(missing_ok=True)
            except OSError:
                logger.warning("Unable to remove uploaded house photo %s", match[1], exc_info=True)
