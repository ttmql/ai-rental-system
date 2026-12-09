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
    payment_terms, available_date, viewing_method, facilities, description, status,
    (SELECT m.file_url FROM house_media m WHERE m.house_id = house.house_id
     ORDER BY m.is_cover DESC, m.sort_no, m.media_id LIMIT 1) AS cover
"""

AI_ORDER = {
    "rent_asc": "monthly_rent ASC, house_id",
    "rent_desc": "monthly_rent DESC, house_id",
    "area_asc": "area ASC, house_id",
    "area_desc": "area DESC, house_id",
}

ORIENTATION_ALIASES = {
    f"朝{direction}": (direction, f"{direction}向", f"正{direction}", f"面朝{direction}")
    for direction in ("南", "北", "东", "西", "东南", "东北", "西南", "西北")
}
DECORATION_ALIASES = {
    "简装": ("简装修", "简单装修"),
    "精装": ("精装修", "精致装修"),
}


def _matched_houses(filters, params, order="house_id"):
    where = " AND ".join(filters)
    with engine.connect() as connection:
        records = connection.execute(
            text(f"SELECT {PUBLIC_HOUSE_FIELDS} FROM house WHERE {where} ORDER BY {order}"),
            params,
        ).mappings()
        return [dict(record) for record in records]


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
    return _matched_houses(filters, params)


def search_available_houses(intent):
    filters = ["status = 1"]
    params = {}
    orientations = [word for value in intent.orientations
                    for word in (value, *ORIENTATION_ALIASES.get(value, ()))]
    decorations = [word for value in intent.decorations
                   for word in (value, *DECORATION_ALIASES.get(value, ()))]
    for name, values, condition in (
        ("districts", intent.included_districts, "district = ANY(:districts)"),
        ("excluded_districts", intent.excluded_districts, "NOT (district = ANY(:excluded_districts))"),
        ("orientations", orientations, "btrim(orientation) = ANY(:orientations)"),
        ("decorations", decorations, "btrim(decoration) = ANY(:decorations)"),
    ):
        if values:
            filters.append(condition)
            params[name] = values
    if intent.max_rent is not None:
        filters.append("monthly_rent <= :max_rent")
        params["max_rent"] = intent.max_rent
    for column, _, _, bounds in intent.numeric_filters():
        if bounds is not None:
            for index, (operator, value) in enumerate(bounds.comparisons()):
                key = f"{column}_{index}"
                filters.append(f"{column} {operator} :{key}")
                params[key] = value
    for name, value, condition in (
        ("rooms", intent.rooms, "substring(room_type from '([0-9]+)室') = :rooms"),
        ("halls", intent.halls, "substring(room_type from '([0-9]+)厅') = :halls"),
        ("bathrooms", intent.bathrooms, "substring(room_type from '([0-9]+)卫') = :bathrooms"),
        ("has_elevator", intent.has_elevator, "has_elevator = :has_elevator"),
        ("move_in_by", intent.move_in_by, "available_date <= :move_in_by"),
        ("payment_terms", intent.payment_terms, "btrim(payment_terms) = :payment_terms"),
    ):
        if value is not None:
            filters.append(condition)
            if name in ("rooms", "halls", "bathrooms"):
                value = str(value)
            elif name == "has_elevator":
                value = int(value)
            params[name] = value
    if intent.top_floor is not None:
        filters.append("floor_no = total_floors" if intent.top_floor else "floor_no < total_floors")
    if intent.room_options:
        filters.append("substring(room_type from '([0-9]+)室') = ANY(:room_options)")
        params["room_options"] = [str(value) for value in intent.room_options]
    for index, keyword in enumerate(intent.location_keywords):
        key = f"location_{index}"
        filters.append(f"""strpos(lower(concat_ws(' ', community, address, title)), :{key}) > 0""")
        params[key] = keyword.lower()
    facility_tokens = """regexp_split_to_array(lower(facilities), '[、,，/;；[:space:]]+')"""
    if intent.any_facilities:
        filters.append(f"{facility_tokens} && CAST(:any_facilities AS text[])")
        params["any_facilities"] = [facility.lower() for facility in intent.any_facilities]
    for name, facilities, operator in (
        ("facility", intent.facilities, ""),
        ("excluded_facility", intent.excluded_facilities, "NOT "),
    ):
        for index, facility in enumerate(facilities):
            key = f"{name}_{index}"
            filters.append(f"{operator}(:{key} = ANY({facility_tokens}))")
            params[key] = facility.lower()
    return _matched_houses(filters, params, AI_ORDER.get(intent.sort, "house_id"))


def get_house(house_id):
    with engine.connect() as connection:
        record = connection.execute(
            text(f"""
                SELECT {PUBLIC_HOUSE_FIELDS}, landlord_id
                FROM house WHERE house_id = :house_id AND status IN (1, 3)
            """),
            {"house_id": house_id},
        ).mappings().one_or_none()
        if record is None:
            return None
        photos = connection.execute(text("""
            SELECT file_url, category FROM house_media WHERE house_id = :house_id
            ORDER BY is_cover DESC, sort_no, media_id
        """), {"house_id": house_id}).mappings().all()
    return {
        **record,
        "photos": [photo["file_url"] for photo in photos],
        "photo_categories": {photo["file_url"]: photo["category"] for photo in photos if photo["category"]},
    }


def get_user(phone):
    with engine.connect() as connection:
        return connection.execute(
            text("""
                SELECT user_id, phone, real_name, role_code, password_hash
                FROM sys_user WHERE phone = :phone
            """),
            {"phone": phone},
        ).mappings().one_or_none()


def create_user(phone, real_name, password_hash):
    with engine.begin() as connection:
        return connection.execute(text("""
            INSERT INTO sys_user (phone, real_name, password_hash, role_code)
            VALUES (:phone, :real_name, :password_hash, 'user')
            ON CONFLICT (phone) DO NOTHING RETURNING user_id
        """), {"phone": phone, "real_name": real_name, "password_hash": password_hash}).scalar_one_or_none()
