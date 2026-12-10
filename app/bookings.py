from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text

from .db import engine
from .catalog_listings import CATALOG_PUBLISHER_PHONE, CATALOG_REF_PATTERN, label_catalog_rows, require_catalog_listing

BUSINESS_TIME_ZONE = ZoneInfo("Asia/Shanghai")


class ViewingSlot(StrEnum):
    MORNING = "10:00"
    EARLY_AFTERNOON = "14:00"
    LATE_AFTERNOON = "16:00"
    EVENING = "19:00"


class BookingInput(BaseModel):
    house_id: Annotated[int | None, Field(gt=0, le=9_223_372_036_854_775_807)] = None
    catalog_ref: str | None = Field(default=None, pattern=CATALOG_REF_PATTERN)
    booking_date: date
    time_slot: ViewingSlot
    contact_phone: str = Field(pattern=r"^[0-9]{11}$")

    @model_validator(mode="after")
    def validate_target(self):
        if (self.house_id is None) == (self.catalog_ref is None):
            raise ValueError("请选择一套房源。")
        return self


def booking_lead_hours(connection):
    value = connection.execute(text("""
        SELECT param_value FROM system_parameter WHERE param_code = 'BOOKING_LEAD_HOURS'
    """)).scalar_one_or_none()
    return 24 if value is None else float(value)


def booking_options():
    with engine.connect() as connection:
        lead_hours = booking_lead_hours(connection)
    earliest = datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None) + timedelta(hours=lead_hours)
    first_date = earliest.date()
    slots = list(ViewingSlot)
    first_day_slots = [
        slot for slot in slots if datetime.combine(first_date, time.fromisoformat(slot)) >= earliest
    ]
    if not first_day_slots:
        first_date += timedelta(days=1)
        first_day_slots = slots
    return {
        "first_date": first_date,
        "first_day_slots": first_day_slots,
        "slots": slots,
        "lead_hours": lead_hours,
    }


def has_booking_restriction(connection, tenant_id, now):
    restriction_since = now - timedelta(days=7)
    latest = connection.execute(text("""
        SELECT MAX(last_no_show)
        FROM (
            SELECT MAX(COALESCE(cancel_at, created_at)) AS last_no_show
            FROM viewing_booking
            WHERE tenant_id = :tenant_id AND is_no_show = 1
              AND COALESCE(cancel_at, created_at) >= :month_start
              AND COALESCE(cancel_at, created_at) <= :now
            GROUP BY date_trunc('month', COALESCE(cancel_at, created_at))
            HAVING COUNT(*) > COALESCE(
                (SELECT param_value FROM system_parameter
                 WHERE param_code = 'MONTHLY_NO_SHOW_LIMIT'), 3
            )
        ) AS restricted_months
    """), {
        "tenant_id": tenant_id,
        "month_start": datetime.combine(restriction_since.date().replace(day=1), time.min),
        "now": now,
    }).scalar_one()
    return latest is not None and latest > restriction_since


def create_booking(tenant_id, booking):
    slot_time = time.fromisoformat(booking.time_slot)
    viewing_at = datetime.combine(booking.booking_date, slot_time)
    with engine.begin() as connection:
        tenant_exists = connection.execute(text("""
            SELECT user_id FROM sys_user
            WHERE user_id = :tenant_id AND role_code = 'user' FOR NO KEY UPDATE
        """), {"tenant_id": tenant_id}).scalar_one_or_none()
        if tenant_exists is None:
            raise HTTPException(403, "仅普通用户可预约看房。")

        if booking.catalog_ref:
            require_catalog_listing(booking.catalog_ref)
        else:
            house = connection.execute(text("""
                SELECT house_id FROM house WHERE house_id = :house_id AND status IN (1, 3) FOR SHARE
            """), {"house_id": booking.house_id}).scalar_one_or_none()
            if house is None:
                raise HTTPException(404, "没有找到这套房源。")

        now = datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)
        lead_hours = booking_lead_hours(connection)
        if viewing_at <= now or viewing_at < now + timedelta(hours=lead_hours):
            raise HTTPException(422, f"请至少提前 {lead_hours:g} 小时预约，并选择未来时段。")
        if has_booking_restriction(connection, tenant_id, now):
            raise HTTPException(403, "当前账号因爽约次数超限暂不可预约。")

        record = connection.execute(text("""
            INSERT INTO viewing_booking (tenant_id, house_id, catalog_ref, booking_date, time_slot, contact_phone)
            VALUES (:tenant_id, :house_id, :catalog_ref, :booking_date, :time_slot, :contact_phone)
            ON CONFLICT DO NOTHING
            RETURNING booking_id, house_id, catalog_ref, booking_date, time_slot
        """), {
            "tenant_id": tenant_id,
            "house_id": booking.house_id,
            "catalog_ref": booking.catalog_ref,
            "booking_date": booking.booking_date,
            "time_slot": slot_time,
            "contact_phone": booking.contact_phone,
        }).mappings().one_or_none()
        if record is None:
            raise HTTPException(409, "该房源的这个时段已被预约，请换一个时段。")
        return dict(record)


BOOKING_OWNERS = """
    FROM viewing_booking b LEFT JOIN house h USING (house_id)
    LEFT JOIN sys_user catalog_publisher
        ON b.catalog_ref IS NOT NULL AND catalog_publisher.phone = :catalog_phone
        AND catalog_publisher.role_code = 'user'
"""


def list_bookings(user_id, *, received=False):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT b.booking_id, b.house_id, b.catalog_ref, h.title, b.booking_date, b.time_slot,
                   CASE WHEN NOT :received OR (b.status = 1 AND b.booking_date + b.time_slot > :now)
                        THEN b.contact_phone END AS contact_phone,
                   b.status, b.cancel_at, b.publisher_confirmed_at,
                   (b.booking_date + b.time_slot > :now) AS upcoming,
                   b.tenant_id, COALESCE(profile.nickname, tenant.real_name) AS tenant_name
        """ + BOOKING_OWNERS + """
            JOIN sys_user tenant ON tenant.user_id = b.tenant_id
            LEFT JOIN user_profile profile ON profile.user_id = b.tenant_id
            WHERE (NOT :received AND b.tenant_id = :user_id)
               OR (:received AND COALESCE(h.landlord_id, catalog_publisher.user_id) = :user_id)
            ORDER BY b.booking_date DESC, b.time_slot DESC, b.booking_id DESC
        """), {"user_id": user_id, "received": received, "catalog_phone": CATALOG_PUBLISHER_PHONE,
                "now": datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)})
        return list(label_catalog_rows(rows.mappings()))


def confirm_booking(publisher_id, booking_id):
    params = {"user_id": publisher_id, "id": booking_id, "catalog_phone": CATALOG_PUBLISHER_PHONE}
    with engine.begin() as connection:
        record = connection.execute(text("""
            SELECT b.status, b.publisher_confirmed_at, b.booking_date, b.time_slot
        """ + BOOKING_OWNERS + """
            WHERE b.booking_id = :id AND COALESCE(h.landlord_id, catalog_publisher.user_id) = :user_id
            FOR UPDATE OF b
        """), params).mappings().one_or_none()
        if record is None:
            raise HTTPException(404, "没有找到你收到的预约。")
        now = datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)
        if record["status"] != 1 or datetime.combine(record["booking_date"], record["time_slot"]) <= now:
            raise HTTPException(409, "预约已取消或看房时段已结束。")
        if record["publisher_confirmed_at"] is None:
            connection.execute(text("""
                UPDATE viewing_booking SET publisher_confirmed_at = :now WHERE booking_id = :id
            """), {**params, "now": now})


def cancel_booking(tenant_id, booking_id):
    params = {"tenant_id": tenant_id, "booking_id": booking_id}
    with engine.begin() as connection:
        connection.execute(text("""
            SELECT user_id FROM sys_user WHERE user_id = :tenant_id FOR NO KEY UPDATE
        """), params)
        record = connection.execute(text("""
            SELECT booking_date, time_slot, status FROM viewing_booking
            WHERE booking_id = :booking_id AND tenant_id = :tenant_id FOR UPDATE
        """), params).mappings().one_or_none()
        if record is None:
            raise HTTPException(404, "没有找到这条预约。")
        if record["status"] != 1:
            return record["status"]
        now = datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)
        time_left = datetime.combine(record["booking_date"], record["time_slot"]) - now
        if time_left <= timedelta(0):
            raise HTTPException(409, "看房时段已开始，无法取消。")
        lead = connection.execute(text("""
            SELECT COALESCE((SELECT param_value FROM system_parameter
            WHERE param_code = 'CANCEL_LEAD_HOURS'), 2)
        """)).scalar_one()
        no_show = int(time_left < timedelta(hours=float(lead)))
        status = 3 if no_show else 2
        connection.execute(text("""
            UPDATE viewing_booking SET status = :status, is_no_show = :no_show, cancel_at = :now
            WHERE booking_id = :booking_id
        """), {**params, "status": status, "no_show": no_show, "now": now})
        return status
