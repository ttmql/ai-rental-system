from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from .db import engine

BUSINESS_TIME_ZONE = ZoneInfo("Asia/Shanghai")


class ViewingSlot(StrEnum):
    MORNING = "10:00"
    EARLY_AFTERNOON = "14:00"
    LATE_AFTERNOON = "16:00"
    EVENING = "19:00"


class BookingInput(BaseModel):
    house_id: Annotated[int, Field(gt=0, le=9_223_372_036_854_775_807)]
    booking_date: date
    time_slot: ViewingSlot
    contact_phone: str = Field(pattern=r"^[0-9]{11}$")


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

        house = connection.execute(text("""
            SELECT status, landlord_id FROM house WHERE house_id = :house_id FOR SHARE
        """), {"house_id": booking.house_id}).mappings().one_or_none()
        if house is None or house["status"] not in (1, 3):
            raise HTTPException(404, "没有找到这套房源。")
        if house["landlord_id"] == tenant_id:
            raise HTTPException(422, "不能预约自己发布的房源。")
        if house["status"] == 3:
            raise HTTPException(409, "该房源已租出，暂不可预约。")

        now = datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)
        lead_hours = booking_lead_hours(connection)
        if viewing_at <= now or viewing_at < now + timedelta(hours=lead_hours):
            raise HTTPException(422, f"请至少提前 {lead_hours:g} 小时预约，并选择未来时段。")
        if has_booking_restriction(connection, tenant_id, now):
            raise HTTPException(403, "当前账号因爽约次数超限暂不可预约。")

        record = connection.execute(text("""
            INSERT INTO viewing_booking (tenant_id, house_id, booking_date, time_slot, contact_phone)
            VALUES (:tenant_id, :house_id, :booking_date, :time_slot, :contact_phone)
            ON CONFLICT (house_id, booking_date, time_slot) WHERE status = 1 DO NOTHING
            RETURNING booking_id, house_id, booking_date, time_slot
        """), {
            "tenant_id": tenant_id,
            "house_id": booking.house_id,
            "booking_date": booking.booking_date,
            "time_slot": slot_time,
            "contact_phone": booking.contact_phone,
        }).mappings().one_or_none()
        if record is None:
            raise HTTPException(409, "该房源的这个时段已被预约，请换一个时段。")
        return dict(record)


def list_bookings(tenant_id):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT b.booking_id, b.house_id, h.title, b.booking_date, b.time_slot,
                   b.contact_phone, b.status, b.cancel_at,
                   (b.booking_date + b.time_slot > :now) AS upcoming
            FROM viewing_booking b JOIN house h USING (house_id)
            WHERE b.tenant_id = :tenant_id
            ORDER BY b.booking_date DESC, b.time_slot DESC, b.booking_id DESC
        """), {"tenant_id": tenant_id, "now": datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)})
        return [dict(row) for row in rows.mappings()]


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
