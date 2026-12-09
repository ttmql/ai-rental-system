"""Add space categories to photos in an existing database."""

from sqlalchemy import text

from .db import engine


def migrate_photo_categories():
    with engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE house_media ADD COLUMN IF NOT EXISTS category varchar(16)
        """))


if __name__ == "__main__":
    migrate_photo_categories()
    print("房源照片分类迁移完成。")
