import argparse

from sqlalchemy import text

from .auth import hash_password
from .db import ROOT_DIR, engine
from .migrate_catalog_contracts import migrate_catalog_contracts
from .migrate_catalog_interactions import migrate_catalog_interactions
from .migrate_chat_receipts import migrate_chat_receipts
from .migrate_photo_categories import migrate_photo_categories
from .migrate_social_and_settlement import migrate_social_and_settlement

USERS = (
    ("13800000000", "王小明", "user"),
    ("13800000001", "张建国", "user"),
    ("13800000002", "演示管理员", "admin"),
)


def create_schema():
    script = ROOT_DIR / "第6组_基于AI智能体的房屋租赁系统_数据库.sql"
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql("SELECT pg_advisory_lock(413012031)")
        try:
            occupied = connection.exec_driver_sql("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema() AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                )
            """).scalar_one()
            if occupied:
                raise SystemExit("当前数据库模式已有表。确认是演示库后，可省略 --create-schema 仅补演示数据。")
            connection.exec_driver_sql(script.read_text(encoding="utf-8-sig"))
        finally:
            connection.connection.driver_connection.rollback()
            connection.exec_driver_sql("SELECT pg_advisory_unlock(413012031)")
    migrate_photo_categories()
    migrate_catalog_interactions()
    migrate_social_and_settlement()
    migrate_chat_receipts()
    migrate_catalog_contracts()


def seed_demo():
    password_hash = hash_password("123456")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO sys_user (phone, real_name, role_code, password_hash)
            VALUES (:phone, :name, :role, :password_hash) ON CONFLICT (phone) DO NOTHING
        """), [
            {"phone": phone, "name": name, "role": role, "password_hash": password_hash}
            for phone, name, role in USERS
        ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="给专用演示数据库初始化房源和账号")
    parser.add_argument("--create-schema", action="store_true", help="仅当目标数据库为空时创建表")
    args = parser.parse_args()
    if args.create_schema:
        create_schema()
    seed_demo()
    print("演示账号已就绪。普通用户 13800000000、13800000001，密码均为 123456。")
