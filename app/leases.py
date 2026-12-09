from calendar import monthrange
from datetime import date, datetime, timedelta
from secrets import randbelow
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from .auth import hash_password, verify_password
from .bookings import BUSINESS_TIME_ZONE
from .db import engine


class ContractInput(BaseModel):
    house_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    tenant_phone: str = Field(pattern=r"^[0-9]{11}$")
    start_date: date
    end_date: date
    contract_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class SignInput(BaseModel):
    agreed_terms: Literal[True]
    code: str = Field(pattern=r"^[0-9]{6}$")


class PayInput(BaseModel):
    bill_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    method: Literal["balance", "bank_card"]


def business_now():
    return datetime.now(BUSINESS_TIME_ZONE).replace(tzinfo=None)


CONTRACT_SELECT = """
    SELECT c.contract_id, c.contract_no, c.house_id, h.title, c.tenant_id, c.landlord_id,
           tenant.real_name AS tenant_name, landlord.real_name AS landlord_name,
           c.start_date, c.end_date, c.monthly_rent, c.deposit, c.payment_terms,
           c.contract_text, c.status, c.signed_at, c.ai_risk_notes, c.file_url
    FROM lease_contract c JOIN house h USING (house_id)
    JOIN sys_user tenant ON tenant.user_id = c.tenant_id
    JOIN sys_user landlord ON landlord.user_id = c.landlord_id
"""


def list_contracts(user_id):
    with engine.connect() as connection:
        rows = connection.execute(text(CONTRACT_SELECT + """
            WHERE :user_id IN (c.tenant_id, c.landlord_id)
            ORDER BY c.contract_id DESC
        """), {"user_id": user_id})
        return [dict(row) for row in rows.mappings()]


def get_contract(user_id, contract_id):
    with engine.connect() as connection:
        row = connection.execute(text(CONTRACT_SELECT + """
            WHERE :user_id IN (c.tenant_id, c.landlord_id) AND c.contract_id = :id
        """), {"user_id": user_id, "id": contract_id}).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "没有找到这份合同。")
    return dict(row)


def add_months(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def draft_contract(landlord_id, item):
    if item.start_date < business_now().date() or item.end_date < item.start_date or item.end_date.year >= 9998:
        raise HTTPException(422, "请填写有效的租期，起始日期不能早于今天。")
    if item.end_date >= add_months(item.start_date, 36):
        raise HTTPException(422, "演示合同的租期最多为 36 个月。")
    with engine.begin() as connection:
        house = connection.execute(text("""
            SELECT status, monthly_rent, payment_terms FROM house
            WHERE house_id = :id AND landlord_id = :landlord_id FOR UPDATE
        """), {"id": item.house_id, "landlord_id": landlord_id}).mappings().one_or_none()
        if house is None:
            raise HTTPException(404, "没有找到你发布的房源。")
        if house["status"] != 1:
            raise HTTPException(409, "房源须通过审核且处于可租状态。")
        tenant_id = connection.execute(text("""
            SELECT user_id FROM sys_user WHERE phone = :phone AND role_code = 'user'
        """), {"phone": item.tenant_phone}).scalar_one_or_none()
        if tenant_id is None:
            raise HTTPException(422, "该手机号没有对应的普通用户账号。")
        if tenant_id == landlord_id:
            raise HTTPException(422, "不能向自己发起租赁合同。")
        pending = connection.execute(text("""
            SELECT EXISTS(SELECT 1 FROM lease_contract WHERE house_id = :house_id AND status = 1)
        """), {"house_id": item.house_id}).scalar_one()
        if pending:
            raise HTTPException(409, "该房源已有一份待签合同。")
        params = item.model_dump() | {
            "landlord_id": landlord_id, "tenant_id": tenant_id, "rent": house["monthly_rent"],
            "terms": house["payment_terms"], "contract_no": f"HT-{uuid4().hex[:24]}",
        }
        return connection.execute(text("""
            INSERT INTO lease_contract (contract_no, house_id, tenant_id, landlord_id, start_date,
                end_date, monthly_rent, deposit, payment_terms, contract_text)
            VALUES (:contract_no, :house_id, :tenant_id, :landlord_id, :start_date, :end_date,
                    :rent, :rent, :terms, :contract_text)
            RETURNING contract_id
        """), params).scalar_one()


def locked_tenant_contract(connection, tenant_id, contract_id):
    contract = connection.execute(text("""
        SELECT * FROM lease_contract WHERE contract_id = :id AND tenant_id = :tenant_id FOR UPDATE
    """), {"id": contract_id, "tenant_id": tenant_id}).mappings().one_or_none()
    if contract is None:
        raise HTTPException(404, "没有找到你的待签合同。")
    return contract


def issue_sign_code(tenant_id, contract_id):
    with engine.begin() as connection:
        contract = locked_tenant_contract(connection, tenant_id, contract_id)
        if contract["status"] != 1:
            raise HTTPException(409, "只有待签合同可以获取签署码。")
        code = f"{randbelow(1_000_000):06d}"
        connection.execute(text("""
            UPDATE lease_contract SET sms_code_hash = :hash, sms_expires_at = :expires
            WHERE contract_id = :id
        """), {"id": contract_id, "hash": hash_password(code),
               "expires": business_now() + timedelta(minutes=5)})
        return code


def return_contract(tenant_id, contract_id):
    with engine.begin() as connection:
        contract = locked_tenant_contract(connection, tenant_id, contract_id)
        if contract["status"] == 2:
            raise HTTPException(409, "已签署合同不可退回。")
        connection.execute(text("""
            UPDATE lease_contract SET status = 0, sms_code_hash = NULL, sms_expires_at = NULL
            WHERE contract_id = :id
        """), {"id": contract_id})


def review_contract(user_id, contract_id):
    contract = get_contract(user_id, contract_id)
    body = contract["contract_text"]
    checks = [
        (("押金", "退还"), "核对押金的退还条件、时限与扣款凭证。"),
        (("维修", "责任"), "补充房东与租客各自承担的维修责任。"),
        (("违约",), "明确违约情形与双方的处理方式。"),
    ]
    notes = [message for words, message in checks if not all(word in body for word in words)]
    result = "\n".join(notes) or "已找到押金退还、维修责任和违约条款的关键词，请人工核对具体约定。"
    with engine.begin() as connection:
        connection.execute(text("""
            UPDATE lease_contract SET ai_risk_notes = :notes WHERE contract_id = :id
        """), {"notes": result, "id": contract_id})
    return result


def create_bills(connection, contract):
    start, end = contract["start_date"], contract["end_date"]
    last_month = (end.year - start.year) * 12 + end.month - start.month
    months = last_month + int(add_months(start, last_month) <= end)
    cadence = 3 if contract["payment_terms"].endswith("付三") else 1
    entries = [
        ("rent", add_months(start, offset), contract["monthly_rent"] * min(cadence, months - offset))
        for offset in range(0, months, cadence)
    ]
    if contract["deposit"] > 0:
        entries.append(("deposit", start, contract["deposit"]))
    connection.execute(text("""
        INSERT INTO rent_bill (bill_no, contract_id, bill_period, bill_type, amount, due_date)
        VALUES (:bill_no, :contract_id, :period, :type, :amount, :date)
        ON CONFLICT (contract_id, bill_period, bill_type) DO NOTHING
    """), [
        {"bill_no": f"BL-{uuid4().hex[:24]}", "contract_id": contract["contract_id"],
         "period": due.strftime("%Y-%m"), "type": kind, "amount": amount, "date": due}
        for kind, due, amount in entries
    ])


def sign_contract(tenant_id, contract_id, code):
    with engine.begin() as connection:
        contract = locked_tenant_contract(connection, tenant_id, contract_id)
        if contract["status"] == 2:
            return
        if contract["status"] != 1:
            raise HTTPException(409, "这份合同已退回，请联系房东。")
        now = business_now()
        if (not contract["sms_code_hash"] or not contract["sms_expires_at"]
                or now >= contract["sms_expires_at"] or not verify_password(code, contract["sms_code_hash"])):
            raise HTTPException(422, "签署码错误或已过期，请重新获取。")
        house_id = connection.execute(text("""
            UPDATE house SET status = 3 WHERE house_id = :id AND status = 1 RETURNING house_id
        """), {"id": contract["house_id"]}).scalar_one_or_none()
        if house_id is None:
            raise HTTPException(409, "这套房源当前不可签约。")
        connection.execute(text("""
            UPDATE lease_contract SET status = 2, agreed_terms = 1, signed_at = :now,
                sms_code_hash = NULL, sms_expires_at = NULL, file_url = :file_url
            WHERE contract_id = :id
        """), {"id": contract_id, "now": now, "file_url": f"/api/contracts/{contract_id}/download"})
        create_bills(connection, contract)


def list_bills(tenant_id):
    with engine.connect() as connection:
        rows = connection.execute(text("""
            SELECT b.*, c.contract_no, h.title, p.payment_no, p.pay_method,
                   CASE WHEN b.status = 0 THEN GREATEST(:today - b.due_date, 0) ELSE 0 END AS overdue_days
            FROM rent_bill b JOIN lease_contract c USING (contract_id) JOIN house h USING (house_id)
            LEFT JOIN payment_record p USING (bill_id)
            WHERE c.tenant_id = :tenant_id ORDER BY b.due_date, b.bill_id
        """), {"tenant_id": tenant_id, "today": business_now().date()})
        return [dict(row) for row in rows.mappings()]


def pay_bill(tenant_id, item):
    params = {"bill_id": item.bill_id, "tenant_id": tenant_id}
    with engine.begin() as connection:
        bill = connection.execute(text("""
            SELECT b.amount, b.status FROM rent_bill b JOIN lease_contract c USING (contract_id)
            WHERE b.bill_id = :bill_id AND c.tenant_id = :tenant_id AND c.status = 2 FOR UPDATE OF b
        """), params).mappings().one_or_none()
        if bill is None:
            raise HTTPException(404, "没有找到你的待支付账单。")
        if bill["status"] == 1:
            return connection.execute(text("""
                SELECT payment_no FROM payment_record WHERE bill_id = :bill_id
            """), params).scalar_one_or_none()
        now = business_now()
        number = f"PAY-{uuid4().hex}"
        connection.execute(text("""
            INSERT INTO payment_record (payment_no, bill_id, amount, pay_method, paid_at)
            VALUES (:number, :bill_id, :amount, :method, :now)
        """), {**params, "number": number, "method": item.method, "amount": bill["amount"], "now": now})
        connection.execute(text("""
            UPDATE rent_bill SET status = 1, paid_at = :now WHERE bill_id = :bill_id
        """), {**params, "now": now})
        return number
