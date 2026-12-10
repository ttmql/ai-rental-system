from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import text

from .catalog_listings import label_catalog_rows, require_catalog_listing
from .db import engine
from .house_photos import remove_photo_files, write_photos

PaymentTerms = Literal["押一付一", "押一付三"]


class ListingInput(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    district: Literal["西湖区", "滨江区", "拱墅区"]
    community: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    address: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    room_type: str = Field(pattern=r"^([1-9]|1[0-9]|20)室[0-9]{1,2}厅([0-9]{1,2}卫)?$")
    area: Decimal = Field(ge=Decimal("0.01"), max_digits=8, decimal_places=2)
    floor_no: int = Field(ge=1, le=300)
    total_floors: int = Field(ge=1, le=300)
    orientation: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
    decoration: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
    has_elevator: bool = False
    monthly_rent: Decimal = Field(ge=Decimal("0.01"), le=1_000_000, decimal_places=2)
    payment_terms: PaymentTerms
    available_date: date
    facilities: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] = ""
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]

    @model_validator(mode="after")
    def validate_floor(self):
        if self.floor_no > self.total_floors:
            raise ValueError("所在楼层不得高于总楼层。")
        return self


class AuditInput(BaseModel):
    decision: Literal["approve", "reject"]


class AnnouncementInput(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]
    category: Literal["平台公告", "看房通知", "维护通知"] = "平台公告"
    publish: bool = False


def submit_listing(landlord_id, listing, photos=()):
    params = listing.model_dump()
    params.update(landlord_id=landlord_id, house_no=f"H-{uuid4().hex[:24]}",
                  has_elevator=int(listing.has_elevator))
    written = []
    try:
        with engine.begin() as connection:
            house_id = connection.execute(text("""
            INSERT INTO house (
                house_no, landlord_id, title, district, community, address, room_type,
                area, floor_no, total_floors, orientation, decoration, has_elevator,
                monthly_rent, payment_terms, available_date, viewing_method, facilities, description
            ) VALUES (
                :house_no, :landlord_id, :title, :district, :community, :address, :room_type,
                :area, :floor_no, :total_floors, :orientation, :decoration, :has_elevator,
                :monthly_rent, :payment_terms, :available_date, '预约带看', :facilities, :description
            ) RETURNING house_id
            """), params).scalar_one()
            if photos:
                write_photos(connection, house_id, photos, written)
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return house_id


def managed_listings(landlord_id=None):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT h.house_id, h.title, h.status, h.district, h.address, h.room_type,
                   h.monthly_rent, h.description, h.created_at, u.real_name AS landlord,
                   EXISTS (SELECT 1 FROM viewing_booking b WHERE b.house_id = h.house_id) AS has_bookings,
                   EXISTS (SELECT 1 FROM lease_contract c WHERE c.house_id = h.house_id) AS has_contracts,
                   EXISTS (SELECT 1 FROM lease_contract c WHERE c.house_id = h.house_id
                           AND c.status IN (1, 2)) AS has_open_contract,
                   (SELECT m.file_url FROM house_media m WHERE m.house_id = h.house_id
                    ORDER BY m.is_cover DESC, m.sort_no, m.media_id LIMIT 1) AS cover
            FROM house h JOIN sys_user u ON u.user_id = h.landlord_id
            WHERE h.landlord_id = COALESCE(:owner, h.landlord_id)
            ORDER BY (h.status = 0) DESC, h.created_at DESC, h.house_id DESC
        """), {"owner": landlord_id})
        return [dict(row) for row in rows.mappings()]


def lock_owned_listing(connection, house_id, owner_id):
    status = connection.execute(text("""
        SELECT status FROM house WHERE house_id = :id AND landlord_id = :owner FOR UPDATE
    """), {"id": house_id, "owner": owner_id}).scalar_one_or_none()
    if status is None:
        raise HTTPException(404, "没有找到你发布的房源。")
    return status


def unlist_own_listing(house_id, owner_id):
    with engine.begin() as connection:
        status = lock_owned_listing(connection, house_id, owner_id)
        if status == 2:
            return
        if status != 1:
            raise HTTPException(409, "只有已上架且未租出的房源可以下架。")
        if connection.execute(text("""
            SELECT EXISTS (SELECT 1 FROM lease_contract WHERE house_id = :id AND status IN (1, 2))
        """), {"id": house_id}).scalar_one():
            raise HTTPException(409, "房源有待签署或已签署的合同，暂不能下架。")
        connection.execute(text("UPDATE house SET status = 2 WHERE house_id = :id"), {"id": house_id})


def delete_own_listing(house_id, owner_id):
    params = {"id": house_id}
    with engine.begin() as connection:
        status = lock_owned_listing(connection, house_id, owner_id)
        has_history = connection.execute(text("""
            SELECT EXISTS (SELECT 1 FROM viewing_booking WHERE house_id = :id)
                OR EXISTS (SELECT 1 FROM lease_contract WHERE house_id = :id)
        """), params).scalar_one()
        if status == 3 or has_history:
            raise HTTPException(409, "已租出或有预约、合同记录的房源不能删除。")
        urls = connection.execute(text("""
            DELETE FROM house_media WHERE house_id = :id RETURNING file_url
        """), params).scalars().all()
        connection.execute(text("DELETE FROM house_browse WHERE house_id = :id"), params)
        connection.execute(text("DELETE FROM house_favorite WHERE house_id = :id"), params)
        connection.execute(text("DELETE FROM house WHERE house_id = :id"), params)
    remove_photo_files(urls)


def audit_listing(house_id, decision):
    status = 1 if decision == "approve" else 4
    with engine.begin() as connection:
        updated = connection.execute(text("""
            UPDATE house SET status = :status WHERE house_id = :id AND status = 0
            RETURNING house_id
        """), {"status": status, "id": house_id}).scalar_one_or_none()
        if updated is None:
            raise HTTPException(409, "该房源已处理或找不到待审核记录。")
    return status


def set_favorite(user_id, house_id, favorite, *, catalog_ref=None):
    with engine.begin() as connection:
        params = {"user_id": user_id, "house_id": house_id, "catalog_ref": catalog_ref}
        if favorite:
            if catalog_ref:
                require_catalog_listing(catalog_ref)
            else:
                found = connection.execute(text("""
                    SELECT house_id FROM house WHERE house_id = :house_id AND status IN (1, 3) FOR SHARE
                """), params).scalar_one_or_none()
                if found is None:
                    raise HTTPException(404, "没有找到这套房源。")
            connection.execute(text("""
                INSERT INTO house_favorite (user_id, house_id, catalog_ref)
                VALUES (:user_id, :house_id, :catalog_ref)
                ON CONFLICT DO NOTHING
            """), params)
        else:
            connection.execute(text("""
                DELETE FROM house_favorite
                WHERE user_id = :user_id AND (house_id = :house_id OR catalog_ref = :catalog_ref)
            """), params)


def list_favorites(user_id):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT f.house_id, f.catalog_ref, h.title, h.district, h.monthly_rent, h.status
            FROM house_favorite f LEFT JOIN house h USING (house_id) WHERE f.user_id = :user_id
            ORDER BY f.created_at DESC, f.id DESC
        """), {"user_id": user_id})
        return list(label_catalog_rows(rows.mappings()))


def is_favorite(user_id, house_id, *, catalog_ref=None):
    with engine.connect() as connection:
        return connection.execute(text("""
            SELECT EXISTS(SELECT 1 FROM house_favorite
                WHERE user_id = :user_id AND (house_id = :house_id OR catalog_ref = :catalog_ref))
        """), {"user_id": user_id, "house_id": house_id, "catalog_ref": catalog_ref}).scalar_one()


def list_announcements(*, include_drafts=False):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT id, title, content, category, published_at, status FROM announcement
            WHERE status = 1 OR :include_drafts
            ORDER BY id DESC
        """), {"include_drafts": include_drafts})
        return [dict(row) for row in rows.mappings()]


def add_announcement(item):
    with engine.begin() as connection:
        return connection.execute(text("""
            INSERT INTO announcement (title, content, category, status, published_at)
            VALUES (:title, :content, :category, CASE WHEN :publish THEN 1 ELSE 0 END,
                    CASE WHEN :publish THEN CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai' ELSE NULL END)
            RETURNING id
        """), item.model_dump()).scalar_one()


def publish_announcement(announcement_id):
    with engine.begin() as connection:
        published = connection.execute(text("""
            UPDATE announcement SET status = 1, published_at = CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Shanghai'
            WHERE id = :id AND status = 0 RETURNING id
        """), {"id": announcement_id}).scalar_one_or_none()
    if published is None:
        raise HTTPException(409, "未找到可发布的草稿。")
