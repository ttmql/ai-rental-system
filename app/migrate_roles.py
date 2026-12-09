"""Upgrade existing accounts to the unified ordinary-user role."""

from sqlalchemy import text

from .db import engine


def migrate_roles():
    with engine.begin() as connection:
        connection.execute(text("LOCK TABLE sys_user IN ACCESS EXCLUSIVE MODE"))
        connection.execute(text("""
            ALTER TABLE sys_user DROP CONSTRAINT IF EXISTS sys_user_role_code_check
        """))
        updated = connection.execute(text("""
            UPDATE sys_user SET role_code = 'user' WHERE role_code IN ('tenant', 'landlord')
        """)).rowcount
        connection.execute(text("""
            ALTER TABLE sys_user ADD CONSTRAINT sys_user_role_code_check
            CHECK (role_code IN ('user', 'agent', 'admin'))
        """))
    return updated


if __name__ == "__main__":
    print(f"普通用户身份迁移完成，更新 {migrate_roles()} 个账号。")
