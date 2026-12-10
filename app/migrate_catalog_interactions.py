"""Allow existing favorite and booking tables to reference catalog listings."""

from .db import engine


def migrate_catalog_interactions():
    with engine.begin() as connection:
        for table in ("house_favorite", "viewing_booking"):
            connection.exec_driver_sql(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
            connection.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN house_id DROP NOT NULL")
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS catalog_ref varchar(40)")
            connection.exec_driver_sql(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_target_check")
            connection.exec_driver_sql(f"""
                ALTER TABLE {table} ADD CONSTRAINT {table}_target_check
                CHECK ((house_id IS NULL) <> (catalog_ref IS NULL))
            """)
        connection.exec_driver_sql("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_favorite_catalog
            ON house_favorite (user_id, catalog_ref)
        """)
        connection.exec_driver_sql("""
            CREATE UNIQUE INDEX IF NOT EXISTS uq_booking_catalog_active_slot
            ON viewing_booking (catalog_ref, booking_date, time_slot) WHERE status = 1
        """)


if __name__ == "__main__":
    migrate_catalog_interactions()
    print("目录房源收藏与模拟预约迁移完成。")
