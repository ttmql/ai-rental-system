import argparse

from sqlalchemy import text

from .auth import hash_password
from .db import ROOT_DIR, engine
from .demo_houses import additional_house_rows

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


def insert_house_rows(connection, rows):
    connection.execute(text("""
        INSERT INTO house (
            house_no, landlord_id, title, district, community, address, room_type,
            area, floor_no, total_floors, orientation, decoration, has_elevator,
            monthly_rent, payment_terms, available_date, viewing_method, facilities,
            description, status
        ) VALUES (
            :house_no, :landlord, :title, :district, :community, :address, :room,
            :area, :floor, :floors, :orientation, :decoration, :elevator, :rent,
            :payment_terms, CURRENT_DATE + CAST(:available_days AS integer), '预约带看', :facilities,
            :description, :status
        ) ON CONFLICT (house_no) DO NOTHING
    """), rows)


def demo_landlord_id(connection):
    return connection.execute(text("""
        SELECT user_id FROM sys_user WHERE phone = :phone AND role_code = 'landlord'
    """), {"phone": USERS[1][0]}).scalar_one()


def seed_additional_houses():
    with engine.begin() as connection:
        insert_house_rows(connection, list(additional_house_rows(demo_landlord_id(connection))))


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
        landlord_id = demo_landlord_id(connection)
        insert_house_rows(connection, [
            {
                "house_no": number, "landlord": landlord_id, "title": f"{community} {room}",
                "district": district, "community": community, "address": f"{district}{street}",
                "room": room, "area": area, "floor": floor, "floors": floors, "rent": rent,
                "orientation": "朝南", "decoration": "简装", "payment_terms": "押一付三",
                "available_days": 0, "facilities": "空调、热水器、洗衣机",
                "elevator": int(floors > 6), "status": status,
                "description": f"{community}位于{district}{street}，周边有公交站和便利店。",
            }
            for number, community, district, street, room, area, floor, floors, rent, status in HOUSES
        ] + list(additional_house_rows(landlord_id)))
        connection.execute(text("""
            INSERT INTO lease_contract (contract_no, house_id, tenant_id, landlord_id, start_date,
                end_date, monthly_rent, deposit, payment_terms, contract_text)
            SELECT 'HT-DEMO-001', h.house_id, u.user_id, h.landlord_id,
                ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai')::date + 2),
                ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai')::date + 181),
                h.monthly_rent, h.monthly_rent, h.payment_terms, :body
            FROM house h CROSS JOIN sys_user u
            WHERE h.house_no = 'DEMO-001' AND h.status = 1 AND u.phone = :phone AND u.role_code = 'tenant'
              AND NOT EXISTS (SELECT 1 FROM lease_contract c WHERE c.house_id = h.house_id AND c.status = 1)
            ON CONFLICT (contract_no) DO NOTHING
        """), {
            "phone": USERS[0][0],
            "body": "第一条 双方按合同约定交付和使用房源。\n第二条 租客按约定支付租金及押金。"
                    "\n第三条 租赁结束后应办理交接。\n本合同仅用于软件实训演示。",
        })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="给专用演示数据库初始化房源和账号")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--create-schema", action="store_true", help="仅当目标数据库为空时创建表")
    options.add_argument("--add-houses", action="store_true", help="向已有演示库补充 24 条房源")
    args = parser.parse_args()
    if args.add_houses:
        seed_additional_houses()
        print("扩充房源已就绪。")
    else:
        if args.create_schema:
            create_schema()
        seed_demo()
        print("演示数据已就绪。租客账号 13800000000，密码 123456。")
