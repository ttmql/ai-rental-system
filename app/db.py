import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")
engine = create_engine(
    os.getenv("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5432/rent_ai"),
    pool_pre_ping=True,
)

PUBLIC_HOUSE_FIELDS = """
    house_id, title, district, community, address, room_type, area, floor_no,
    total_floors, orientation, decoration, has_elevator, monthly_rent,
    payment_terms, available_date, viewing_method, facilities, description, status
"""


def list_houses(district=None, budget=None, rooms=None, max_rent=None, available_only=False):
    filters = ["status = 1" if available_only else "status IN (1, 3)"]
    params = {}
    if district:
        filters.append("district = :district")
        params["district"] = district
    if rooms:
        filters.append("room_type LIKE :room_pattern")
        params["room_pattern"] = f"{rooms}室%"
    if max_rent is not None:
        filters.append("monthly_rent <= :max_rent")
        params["max_rent"] = max_rent
    budget_filter = {
        "under-2000": "monthly_rent < 2000",
        "2000-3500": "monthly_rent BETWEEN 2000 AND 3500",
        "over-3500": "monthly_rent > 3500",
    }.get(budget)
    if budget_filter:
        filters.append(budget_filter)
    where = " AND ".join(filters)
    with engine.connect() as connection:
        records = connection.execute(
            text(f"SELECT {PUBLIC_HOUSE_FIELDS} FROM house WHERE {where} ORDER BY house_id"),
            params,
        ).mappings()
        return [dict(record) for record in records]


def get_house(house_id):
    with engine.connect() as connection:
        record = connection.execute(
            text(f"""
                SELECT {PUBLIC_HOUSE_FIELDS}
                FROM house WHERE house_id = :house_id AND status IN (1, 3)
            """),
            {"house_id": house_id},
        ).mappings().one_or_none()
    return dict(record) if record else None


def get_user(phone):
    with engine.connect() as connection:
        return connection.execute(
            text("""
                SELECT user_id, phone, real_name, role_code, password_hash
                FROM sys_user WHERE phone = :phone
            """),
            {"phone": phone},
        ).mappings().one_or_none()
