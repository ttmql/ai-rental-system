import argparse

from sqlalchemy import text

from .auth import hash_password
from .db import ROOT_DIR, engine

USERS = (
    ("13800000000", "王小明", "tenant"),
    ("13800000001", "张建国", "landlord"),
    ("13800000002", "演示管理员", "admin"),
)

HOUSES = (
    ("DEMO-001", "阳光花园", "西湖区", "文三路", "2室1厅1卫", 89, 6, 18, 3200, 1),
    ("DEMO-002", "钱塘公寓", "滨江区", "江南大道", "2室2厅1卫", 95, 11, 26, 3450, 1),
    ("DEMO-003", "翠苑一区", "西湖区", "翠苑街", "2室1厅1卫", 78, 3, 6, 2850, 1),
    ("DEMO-004", "运河宸品", "拱墅区", "运河东路", "2室1厅1卫", 86, 15, 32, 3300, 3),
    ("DEMO-005", "古荡新村", "西湖区", "古荡路", "1室1厅1卫", 48, 2, 6, 1850, 1),
    ("DEMO-006", "滨江雅苑", "滨江区", "滨盛路", "2室1厅1卫", 72, 5, 11, 2800, 1),
    ("DEMO-007", "运河新居", "拱墅区", "运河西路", "3室2厅2卫", 108, 8, 18, 4200, 1),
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
        landlord_id = connection.execute(text("""
            SELECT user_id FROM sys_user WHERE phone = :phone AND role_code = 'landlord'
        """), {"phone": USERS[1][0]}).scalar_one()
        connection.execute(text("""
            INSERT INTO house (
                house_no, landlord_id, title, district, community, address, room_type,
                area, floor_no, total_floors, orientation, decoration, has_elevator,
                monthly_rent, payment_terms, available_date, viewing_method, facilities,
                description, status
            ) VALUES (
                :house_no, :landlord, :title, :district, :community, :address, :room,
                :area, :floor, :floors, '朝南', '简装', :elevator, :rent,
                '押一付三', CURRENT_DATE, '预约带看', '空调、热水器、洗衣机',
                :description, :status
            ) ON CONFLICT (house_no) DO NOTHING
        """), [
            {
                "house_no": number, "landlord": landlord_id, "title": f"{community} {room}",
                "district": district, "community": community, "address": f"{district}{street}",
                "room": room, "area": area, "floor": floor, "floors": floors, "rent": rent,
                "elevator": int(floors > 6), "status": status,
                "description": f"{community}位于{district}{street}，周边有公交站和便利店。",
            }
            for number, community, district, street, room, area, floor, floors, rent, status in HOUSES
        ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="给专用演示数据库初始化房源和账号")
    parser.add_argument("--create-schema", action="store_true", help="仅当目标数据库为空时创建表")
    args = parser.parse_args()
    if args.create_schema:
        create_schema()
    seed_demo()
    print("演示数据已就绪。租客账号 13800000000，密码 123456。")
