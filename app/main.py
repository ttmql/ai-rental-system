import json
import logging
import os
import secrets
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadData, URLSafeTimedSerializer
from pydantic import BaseModel, Field, StringConstraints, field_validator

from . import external_houses, leases, listings
from .ai import DISTRICTS, extract_intent
from .auth import hash_password, verify_password
from .bookings import BookingInput, booking_options, cancel_booking, create_booking, list_bookings
from .db import ROOT_DIR, create_tenant, get_house, get_user, list_houses, search_available_houses

app = FastAPI(title="安居租房系统")
STATIC_DIR = ROOT_DIR / "app" / "static"
PUBLIC_RENTAL_SNAPSHOT = ROOT_DIR / "app" / "data" / "hangzhou_public_rentals.json"
app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")
app.mount("/prototype", StaticFiles(directory=ROOT_DIR / "prototype"), name="prototype")
templates = Jinja2Templates(directory=ROOT_DIR / "app" / "templates")
templates.env.globals["asset_urls"] = {
    name: f"/assets/{name}?v={sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:16]}"
    for name in ("app.css", "app.js")
}
logger = logging.getLogger(__name__)

COOKIE_NAME = "rent_session"
SESSION_SECONDS = 12 * 60 * 60
REMEMBER_SECONDS = 7 * 24 * 60 * 60
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
signer = URLSafeTimedSerializer(os.getenv("SESSION_SECRET") or secrets.token_urlsafe(32))
dummy_hash = hash_password(secrets.token_hex(16))

HouseId = Annotated[int, Path(gt=0, le=9_223_372_036_854_775_807)]
Budget = Literal["under-2000", "2000-3500", "over-3500"]


class LoginInput(BaseModel):
    phone: str = Field(pattern=r"^[0-9]{11}$")
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = False


class RegisterInput(BaseModel):
    real_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    phone: str = Field(pattern=r"^[0-9]{11}$")
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def reject_blank_password(cls, value):
        if not value.strip():
            raise ValueError("密码至少包含一个非空白字符。")
        return value


class FavoriteInput(BaseModel):
    favorite: bool


class SearchInput(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


def success(data, message="成功"):
    return {"code": 0, "message": message, "data": data}


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    if request.url.path in ("/api/auth/login", "/api/auth/register"):
        details = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
        return JSONResponse({"detail": details}, status_code=422)
    return await request_validation_exception_handler(request, exc)


def read_session(request):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        try:
            session = signer.loads(token, max_age=REMEMBER_SECONDS)
            if not session["remember_me"]:
                signer.loads(token, max_age=SESSION_SECONDS)
            return session
        except BadData:
            pass
    return None


def require_session(request: Request):
    session = read_session(request)
    if session is None:
        raise HTTPException(401, "请先登录。")
    return session


Session = Annotated[dict, Depends(require_session)]


def require_role(session, *roles):
    if session["role_code"] not in roles:
        raise HTTPException(403, "当前账号没有此操作权限。")
    return session["user_id"]


def render_page(request, name, session=None, **context):
    if session:
        context.update(name=session["real_name"], role=session["role_code"])
    return templates.TemplateResponse(
        request, name, context, headers={"Cache-Control": "no-cache"},
    )


@app.get("/", include_in_schema=False)
def home(request: Request):
    return RedirectResponse("/houses.html" if read_session(request) else "/login.html")


@app.get("/login.html", include_in_schema=False)
def login_page(request: Request):
    if read_session(request):
        return RedirectResponse("/houses.html")
    return render_page(request, "login.html")


@app.get("/register.html", include_in_schema=False)
def register_page(request: Request):
    if read_session(request):
        return RedirectResponse("/houses.html")
    return render_page(request, "register.html")


@app.get("/houses.html", include_in_schema=False)
def houses_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    cities = {**external_houses.CITY_DISTRICTS, "hangzhou": ("杭州", DISTRICTS)}
    return render_page(request, "houses.html", session, cities=cities)


@app.get("/public-rentals.html", include_in_schema=False)
def public_rentals_page(
    request: Request,
    district: Annotated[str, Query(max_length=16)] = "",
    max_rent: Annotated[str, Query(pattern=r"^([1-9][0-9]{0,5})?$")] = "",
):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    snapshot = json.loads(PUBLIC_RENTAL_SNAPSHOT.read_text(encoding="utf-8"))
    budget = int(max_rent) if max_rent else None
    records = [
        record for record in snapshot["records"]
        if (not district or record["district"] == district)
        and (budget is None or record["monthly_rent"] <= budget)
    ]
    districts = list(dict.fromkeys(record["district"] for record in snapshot["records"]))
    return render_page(
        request, "public_rentals.html", session, snapshot=snapshot, records=records,
        districts=districts, selected_district=district, max_rent=max_rent,
    )


@app.get("/detail.html", include_in_schema=False)
def house_page(request: Request, project: Annotated[str | None, Query(pattern=r"^\d{1,19}$")] = None):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    if project is not None:
        item = external_houses.PROJECTS.get(project)
        if item is None:
            raise HTTPException(404, "没有找到这个公寓项目。")
        return render_page(request, "external_detail.html", session, project=item)
    return render_page(request, "detail.html", session)


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterInput):
    user_id = create_tenant(body.phone, body.real_name, hash_password(body.password))
    if user_id is None:
        raise HTTPException(409, "该手机号已注册，请直接登录。")
    return success({"user_id": user_id}, "注册成功，请用新账号登录。")


@app.post("/api/auth/login")
def login(body: LoginInput, response: Response):
    user = get_user(body.phone)
    encoded = user["password_hash"] if user else dummy_hash
    if not verify_password(body.password, encoded) or user is None:
        raise HTTPException(401, "手机号或密码错误。")
    profile = {field: user[field] for field in ("user_id", "real_name", "role_code")}
    token = signer.dumps({**profile, "remember_me": body.remember_me})
    response.set_cookie(
        COOKIE_NAME, token, max_age=REMEMBER_SECONDS if body.remember_me else None,
        httponly=True, secure=COOKIE_SECURE, samesite="lax",
    )
    return success(profile)


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, secure=COOKIE_SECURE, httponly=True, samesite="lax")
    return success(None)


@app.get("/api/houses", dependencies=[Depends(require_session)])
def houses(
    district: Annotated[str | None, Query(max_length=32)] = None,
    budget: Budget | None = None,
    rooms: Annotated[int | None, Query(ge=1, le=20)] = None,
    city: Annotated[str | None, Query(max_length=24, pattern=r"^[a-z]+$")] = None,
):
    if city not in (None, "hangzhou") and city not in external_houses.CITY_DISTRICTS:
        raise HTTPException(422, "没有找到该城市，请从下拉列表重新选择。")
    items = list_houses(district=district, budget=budget, rooms=rooms) if city in (None, "hangzhou") else []
    projects = external_houses.list_projects(district, budget, city) if city != "hangzhou" and not rooms else []
    return success({"items": items, "total": len(items), "projects": projects})


@app.get("/api/houses/{house_id}")
def house_detail(house_id: HouseId, session: Annotated[dict, Depends(require_session)]):
    house = get_house(house_id)
    if house is None:
        raise HTTPException(404, "没有找到这套房源。")
    if house["status"] == 1 and session["role_code"] == "tenant":
        house["booking_options"] = booking_options()
    if session["role_code"] == "tenant":
        house["favorite"] = listings.is_favorite(session["user_id"], house_id)
    return success(house)


@app.post("/api/bookings", status_code=201)
def book_viewing(body: BookingInput, session: Annotated[dict, Depends(require_session)]):
    if session["role_code"] != "tenant":
        raise HTTPException(403, "仅租客账号可预约看房。")
    return {"code": 0, "message": "预约成功", "data": create_booking(session["user_id"], body)}


@app.get("/bookings.html", include_in_schema=False)
def bookings_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return render_page(request, "bookings.html", session,
                       bookings=list_bookings(require_role(session, "tenant")))


@app.get("/api/bookings")
def my_bookings(session: Session):
    return success(list_bookings(require_role(session, "tenant")))


@app.post("/api/bookings/{booking_id}/cancel")
def cancel_viewing(booking_id: HouseId, session: Session):
    status = cancel_booking(require_role(session, "tenant"), booking_id)
    message = "预约已取消，时段已释放。" if status == 2 else "预约已取消，此次计为爽约。"
    return success({"status": status}, message)


@app.get("/favorites.html", include_in_schema=False)
def favorites_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return render_page(request, "favorites.html", session,
                       favorites=listings.list_favorites(require_role(session, "tenant")))


@app.post("/api/houses/{house_id}/favorite")
def favorite_house(house_id: HouseId, body: FavoriteInput, session: Session):
    listings.set_favorite(require_role(session, "tenant"), house_id, body.favorite)
    return success({"favorite": body.favorite}, "已收藏房源。" if body.favorite else "已取消收藏。")


@app.get("/landlord.html", include_in_schema=False)
def landlord_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return render_page(request, "landlord.html", session, districts=DISTRICTS,
                       houses=listings.managed_listings(require_role(session, "landlord")))


@app.post("/api/landlord/houses", status_code=201)
def publish_listing(body: listings.ListingInput, session: Session):
    house_id = listings.submit_listing(require_role(session, "landlord"), body)
    return success({"house_id": house_id}, "房源已提交，请等待管理员审核。")


@app.get("/admin.html", include_in_schema=False)
def admin_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    require_role(session, "admin")
    return render_page(request, "admin.html", session, houses=listings.managed_listings(),
                       announcements=listings.list_announcements(include_drafts=True))


@app.post("/api/admin/houses/{house_id}/audit")
def audit_house(house_id: HouseId, body: listings.AuditInput, session: Session):
    require_role(session, "admin")
    status = listings.audit_listing(house_id, body.decision)
    return success({"status": status}, "已通过审核，房源已上架。" if status == 1 else "已驳回房源。")


@app.get("/announcements.html", include_in_schema=False)
def announcements_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return render_page(request, "announcements.html", session, announcements=listings.list_announcements())


@app.post("/api/admin/announcements", status_code=201)
def create_announcement(body: listings.AnnouncementInput, session: Session):
    require_role(session, "admin")
    announcement_id = listings.add_announcement(body)
    return success({"id": announcement_id}, "公告已发布。" if body.publish else "公告草稿已保存。")


@app.post("/api/admin/announcements/{announcement_id}/publish")
def publish_announcement(announcement_id: HouseId, session: Session):
    require_role(session, "admin")
    listings.publish_announcement(announcement_id)
    return success(None, "公告已发布。")


@app.get("/contracts.html", include_in_schema=False)
def contracts_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    user_id = require_role(session, "tenant", "landlord")
    houses = listings.managed_listings(user_id) if session["role_code"] == "landlord" else []
    return render_page(request, "contracts.html", session, contracts=leases.list_contracts(user_id),
                       approved_houses=[house for house in houses if house["status"] == 1])


@app.get("/contract.html", include_in_schema=False)
def contract_page(request: Request, contract_id: Annotated[int, Query(gt=0, le=9_223_372_036_854_775_807)]):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    contract = leases.get_contract(session["user_id"], contract_id)
    return render_page(request, "contract.html", session, contract=contract)


@app.post("/api/contracts", status_code=201)
def create_contract(body: leases.ContractInput, session: Session):
    contract_id = leases.draft_contract(require_role(session, "landlord"), body)
    return success({"contract_id": contract_id}, "合同已提交给租客签署。")


@app.get("/api/contracts/{contract_id}")
def read_contract(contract_id: HouseId, session: Session):
    return success(leases.get_contract(session["user_id"], contract_id))


@app.post("/api/contracts/{contract_id}/code")
def get_sign_code(contract_id: HouseId, session: Session):
    code = leases.issue_sign_code(require_role(session, "tenant"), contract_id)
    return success({"code": code}, "模拟签署码已生成，五分钟内有效。")


@app.post("/api/contracts/{contract_id}/sign")
def sign_contract(contract_id: HouseId, body: leases.SignInput, session: Session):
    leases.sign_contract(require_role(session, "tenant"), contract_id, body.code)
    return success(None, "模拟合同已签署，租赁账单已生成。")


@app.post("/api/contracts/{contract_id}/return")
def return_contract(contract_id: HouseId, session: Session):
    leases.return_contract(require_role(session, "tenant"), contract_id)
    return success(None, "合同已退回，请联系房东重新提交。")


@app.post("/api/contracts/{contract_id}/review")
def review_contract(contract_id: HouseId, session: Session):
    return success({"notes": leases.review_contract(session["user_id"], contract_id)}, "合同条款检查已完成。")


@app.get("/api/contracts/{contract_id}/download", response_class=PlainTextResponse)
def download_contract(contract_id: HouseId, session: Session):
    contract = leases.get_contract(session["user_id"], contract_id)
    if contract["status"] != 2:
        raise HTTPException(409, "签署后才可下载合同。")
    return PlainTextResponse(
        f"租赁合同（教学演示）\n合同号 {contract['contract_no']}\n"
        f"房源 {contract['title']}\n出租方 {contract['landlord_name']}\n承租方 {contract['tenant_name']}\n"
        f"租期 {contract['start_date']} 至 {contract['end_date']}\n月租 {contract['monthly_rent']} 元\n"
        f"押金 {contract['deposit']} 元\n付款方式 {contract['payment_terms']}\n"
        f"签署时间 {contract['signed_at']}\n\n{contract['contract_text']}",
        headers={"Content-Disposition": f'attachment; filename="lease-{contract_id}.txt"'},
    )


@app.get("/bills.html", include_in_schema=False)
def bills_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    bills = leases.list_bills(require_role(session, "tenant"))
    return render_page(request, "bills.html", session, bills=bills,
                       unpaid=sum(bill["amount"] for bill in bills if bill["status"] == 0),
                       paid=sum(bill["amount"] for bill in bills if bill["status"] == 1))


@app.get("/api/bills")
def get_bills(session: Session):
    return success(leases.list_bills(require_role(session, "tenant")))


@app.post("/api/bills/pay")
def simulate_payment(body: leases.PayInput, session: Session):
    number = leases.pay_bill(require_role(session, "tenant"), body)
    return success({"payment_no": number}, "模拟支付已完成。")


@app.post("/api/ai/house-search", dependencies=[Depends(require_session)])
def ai_house_search(body: SearchInput):
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, "AI 找房尚未配置模型密钥。你仍可以使用普通筛选。")

    try:
        intent = extract_intent(body.message, api_key)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        logger.warning("DeepSeek 找房请求失败 %s", type(error).__name__)
        raise HTTPException(502, "暂时无法从模型解析找房条件，请稍后再试。") from error

    labels = intent.labels()
    if not labels:
        return success({
            "items": [], "applied_conditions": [], "unchecked_conditions": intent.unhandled,
            "message": "请提供可查询的条件，如区域、面积、预算、楼层或电梯。",
        })

    items = search_available_houses(intent)
    projects = external_houses.search_projects(intent)
    if projects:
        message = f"找到 {len(projects)} 个官网公寓项目，按公寓起租价筛选，具体房间和价格请到官网确认。"
        if items:
            message += f"另外找到 {len(items)} 套可预约房源。"
    elif items and intent.unhandled:
        message = f"按可查询条件找到 {len(items)} 套可预约房源，其余条件请另行确认。"
    elif items:
        message = f"找到 {len(items)} 套可预约房源。"
    else:
        message = "暂时没有房源同时符合这些筛选条件。"
    return success({
        "items": items,
        "projects": projects,
        "criteria": intent.model_dump(mode="json", exclude_defaults=True),
        "applied_conditions": labels,
        "unchecked_conditions": intent.unhandled,
        "message": message,
    })
