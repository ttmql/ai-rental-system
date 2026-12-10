import logging
import os
import secrets
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Path, Query, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadData, URLSafeTimedSerializer
from pydantic import BaseModel, Field, StringConstraints, ValidationError, field_validator

from . import external_houses, leases, listings, social
from .ai import DISTRICTS
from .house_agent import run_search
from .house_photos import PHOTO_CATEGORIES, prepare_photos, visible_photo_path
from .auth import hash_password, verify_password
from .bookings import BookingInput, booking_options, cancel_booking, confirm_booking, create_booking, list_bookings
from .catalog_listings import (
    CATALOG_REF_PATTERN, PUBLIC_RECORDS, PUBLIC_SNAPSHOT, catalog_publisher, published_catalog,
    with_catalog_publisher,
)
from .db import ROOT_DIR, create_user, get_house, get_user, list_houses

app = FastAPI(title="安居租房系统")
STATIC_DIR = ROOT_DIR / "app" / "static"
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
QueryId = Annotated[int | None, Query(gt=0, le=9_223_372_036_854_775_807)]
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
            if session["role_code"] in ("tenant", "landlord"):
                session["role_code"] = "user"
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
        context.update(name=session["real_name"], role=session["role_code"], current_user_id=session["user_id"])
    return templates.TemplateResponse(
        request, name, context, headers={"Cache-Control": "private, no-store" if session else "no-cache"},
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
    budget = int(max_rent) if max_rent else None
    records = [
        record for record in PUBLIC_RECORDS.values()
        if (not district or record["district"] == district)
        and (budget is None or record["monthly_rent"] <= budget)
    ]
    districts = list(dict.fromkeys(record["district"] for record in PUBLIC_RECORDS.values()))
    return render_page(
        request, "public_rentals.html", session, snapshot=PUBLIC_SNAPSHOT, records=records,
        districts=districts, selected_district=district, max_rent=max_rent, publisher=catalog_publisher(),
    )


def catalog_actions(session, ref):
    actions = {"catalog_ref": ref}
    if session["role_code"] == "user":
        actions["booking_options"] = jsonable_encoder(booking_options())
        actions["favorite"] = listings.is_favorite(session["user_id"], None, catalog_ref=ref)
    return actions


def catalog_detail_context(session, ref):
    publisher = catalog_publisher()
    status = leases.catalog_contract_status(ref)
    is_publisher = publisher is not None and publisher["user_id"] == session["user_id"] and session["role_code"] == "user"
    can_draft = is_publisher and status is None and any(
        booking["catalog_ref"] == ref for booking in leases.contract_bookings(session["user_id"])
    )
    return {"catalog_actions": catalog_actions(session, ref), "publisher": publisher, "catalog_ref": ref,
            "catalog_contract_status": status, "can_draft_catalog": can_draft, "is_catalog_publisher": is_publisher}


@app.get("/detail.html", include_in_schema=False)
def house_page(
    request: Request,
    project: Annotated[str | None, Query(pattern=r"^\d{1,19}$")] = None,
    catalog: Annotated[str | None, Query(pattern=CATALOG_REF_PATTERN)] = None,
):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    if project is not None:
        item = external_houses.PROJECTS.get(project)
        if item is None:
            raise HTTPException(404, "没有找到这个公寓项目。")
        ref = f"wowqu-{project}"
        return render_page(request, "external_detail.html", session, project=item,
                           **catalog_detail_context(session, ref))
    if catalog is not None:
        record = PUBLIC_RECORDS.get(catalog)
        if record is None:
            raise HTTPException(404, "没有找到这条公租房记录。")
        return render_page(request, "public_rental_detail.html", session, record=record,
                           **catalog_detail_context(session, catalog))
    return render_page(request, "detail.html", session)


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterInput):
    user_id = create_user(body.phone, body.real_name, hash_password(body.password))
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


@app.get("/profile.html", include_in_schema=False)
def profile_page(request: Request, user_id: QueryId = None):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    viewer_id = require_role(session, "user")
    target = user_id if user_id is not None else viewer_id
    return render_page(request, "profile.html", session, profile=social.get_profile(target),
                       relationship=social.friend_state(viewer_id, target))


@app.post("/api/profile")
def edit_profile(
    session: Session,
    nickname: Annotated[str, Form(max_length=32)],
    bio: Annotated[str, Form(max_length=300)] = "",
    avatar: Annotated[UploadFile | None, File()] = None,
    remove_avatar: Annotated[bool, Form()] = False,
):
    user_id = require_role(session, "user")
    try:
        profile = social.ProfileInput(nickname=nickname, bio=bio)
    except ValidationError as error:
        raise HTTPException(422, "请填写有效昵称并检查资料长度。") from error
    avatar_bytes = prepare_photos([avatar], None, max_side=320)[0][0] if avatar and avatar.filename else None
    social.save_profile(user_id, profile, avatar_bytes, avatar_bytes is not None or remove_avatar)
    return success(None, "个人资料已保存。")


@app.get("/media/avatar/{user_id}", include_in_schema=False)
def avatar_image(user_id: HouseId, session: Session):
    require_role(session, "user")
    return Response(social.get_avatar(user_id), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@app.post("/api/friends/{peer_id}/request")
def request_friend(peer_id: HouseId, session: Session):
    user_id = require_role(session, "user")
    social.request_friend(user_id, peer_id)
    state = social.friend_state(user_id, peer_id)
    messages = {"friend": "你们已经是好友。", "incoming": "对方已向你发出好友申请。",
                "outgoing": "好友申请已发送。", "none": "好友申请已处理。"}
    return success({"relationship": state}, messages[state])


@app.post("/api/friends/{peer_id}/{decision}")
def respond_to_friend(peer_id: HouseId, decision: Literal["accept", "decline"], session: Session):
    social.respond_to_friend(require_role(session, "user"), peer_id, decision == "accept")
    return success(None, "已添加好友。" if decision == "accept" else "已拒绝好友申请。")


@app.get("/chat.html", include_in_schema=False)
def chat_page(request: Request, peer: QueryId = None):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    user_id = require_role(session, "user")
    if peer == user_id:
        return RedirectResponse("/chat.html")
    return render_page(request, "chat.html", session, peer=social.get_profile(peer) if peer else None)


@app.get("/api/chat/contacts")
def chat_contacts(session: Session, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return success(social.chat_contacts(require_role(session, "user")))


@app.get("/api/chat/{peer_id}/messages")
def chat_messages(peer_id: HouseId, session: Session, response: Response,
                  before: QueryId = None, after: QueryId = None):
    if before is not None and after is not None:
        raise HTTPException(422, "请选择一个查询方向。")
    response.headers["Cache-Control"] = "private, no-store"
    return success(social.chat_messages(require_role(session, "user"), peer_id, before, after))


@app.post("/api/chat/{peer_id}/messages", status_code=201)
def send_message(peer_id: HouseId, body: social.MessageInput, session: Session):
    social.send_message(require_role(session, "user"), peer_id, body)
    return success(None, "消息已发送。")


@app.post("/api/chat/{peer_id}/read")
def read_chat(peer_id: HouseId, body: social.ReadChatInput, session: Session):
    social.mark_chat_read(require_role(session, "user"), peer_id, body.through_id)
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
    return success({"items": items, "total": len(items), "projects": with_catalog_publisher(projects)})


@app.get("/api/houses/{house_id}")
def house_detail(house_id: HouseId, session: Annotated[dict, Depends(require_session)]):
    house = get_house(house_id)
    if house is None:
        raise HTTPException(404, "没有找到这套房源。")
    owner_id = house.pop("landlord_id")
    if session["role_code"] == "user":
        house["is_owner"] = owner_id == session["user_id"]
        profile = social.get_profile(owner_id)
        house["publisher"] = {"user_id": profile["user_id"], "nickname": profile["nickname"]}
        house["booking_options"] = booking_options()
        house["favorite"] = listings.is_favorite(session["user_id"], house_id)
    return success(house)


@app.post("/api/bookings", status_code=201)
def book_viewing(body: BookingInput, session: Annotated[dict, Depends(require_session)]):
    user_id = require_role(session, "user")
    return {"code": 0, "message": "预约成功", "data": create_booking(user_id, body)}


@app.get("/bookings.html", include_in_schema=False)
def bookings_page(request: Request, tab: Literal["mine", "received"] = "mine"):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    user_id = require_role(session, "user")
    received = tab == "received"
    signable_ids = {row["booking_id"] for row in leases.contract_bookings(user_id)} if received else set()
    return render_page(request, "bookings.html", session, tab=tab, signable_ids=signable_ids,
                       bookings=list_bookings(user_id, received=received))


@app.get("/api/bookings")
def my_bookings(session: Session):
    return success(list_bookings(require_role(session, "user")))


@app.post("/api/bookings/{booking_id}/cancel")
def cancel_viewing(booking_id: HouseId, session: Session):
    status = cancel_booking(require_role(session, "user"), booking_id)
    message = "预约已取消，时段已释放。" if status == 2 else "预约已取消，此次计为爽约。"
    return success({"status": status}, message)


@app.post("/api/bookings/{booking_id}/confirm")
def confirm_viewing(booking_id: HouseId, session: Session):
    confirm_booking(require_role(session, "user"), booking_id)
    return success(None, "已确认看房预约。")


@app.get("/favorites.html", include_in_schema=False)
def favorites_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return render_page(request, "favorites.html", session,
                       favorites=listings.list_favorites(require_role(session, "user")))


@app.post("/api/houses/{house_id}/favorite")
def favorite_house(house_id: HouseId, body: FavoriteInput, session: Session):
    listings.set_favorite(require_role(session, "user"), house_id, body.favorite)
    return success({"favorite": body.favorite}, "已收藏房源。" if body.favorite else "已取消收藏。")


@app.post("/api/catalog/{catalog_ref}/favorite")
def favorite_catalog_house(catalog_ref: Annotated[str, Path(pattern=CATALOG_REF_PATTERN)],
                           body: FavoriteInput, session: Session):
    listings.set_favorite(require_role(session, "user"), None, body.favorite, catalog_ref=catalog_ref)
    return success({"favorite": body.favorite}, "已收藏房源。" if body.favorite else "已取消收藏。")


@app.get("/landlord.html", include_in_schema=False)
def landlord_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    user_id = require_role(session, "user")
    return render_page(request, "landlord.html", session, districts=DISTRICTS, photo_categories=PHOTO_CATEGORIES,
                       houses=listings.managed_listings(user_id), catalog_houses=published_catalog(user_id))


@app.post("/api/landlord/houses", status_code=201)
def publish_listing(body: listings.ListingInput, session: Session):
    house_id = listings.submit_listing(require_role(session, "user"), body)
    return success({"house_id": house_id}, "房源已提交，请等待管理员审核。")


@app.post("/api/landlord/houses/with-photos", status_code=201)
def publish_listing_with_photos(
    session: Session,
    listing: Annotated[str, Form(max_length=16000)],
    photos: Annotated[list[UploadFile], File()],
    photo_categories: Annotated[list[str] | None, Form()] = None,
):
    user_id = require_role(session, "user")
    try:
        body = listings.ListingInput.model_validate_json(listing)
    except ValidationError as error:
        fields = error.errors()
        detail = "户型请填 1室0厅 或 2室1厅1卫。" if any(e["loc"] == ("room_type",) for e in fields) else "请检查房源表单内容后重试。"
        raise HTTPException(422, detail) from error
    house_id = listings.submit_listing(user_id, body, prepare_photos(photos, photo_categories))
    return success({"house_id": house_id}, "房源和照片已提交，请等待管理员审核。")


@app.post("/api/landlord/houses/{house_id}/unlist")
def unlist_own_house(house_id: HouseId, session: Session):
    listings.unlist_own_listing(house_id, require_role(session, "user"))
    return success({"status": 2}, "房源已下架，现有预约会保留。")


@app.post("/api/landlord/houses/{house_id}/delete")
def delete_own_house(house_id: HouseId, session: Session):
    listings.delete_own_listing(house_id, require_role(session, "user"))
    return success(None, "房源已删除。")


@app.get("/media/house/{filename}", include_in_schema=False)
def house_photo(filename: Annotated[str, Path(pattern=r"^[0-9a-f]{32}\.jpg$")], session: Session):
    return FileResponse(visible_photo_path(filename, session), media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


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
def contracts_page(
    request: Request,
    booking_id: QueryId = None,
    catalog: Annotated[str | None, Query(pattern=CATALOG_REF_PATTERN)] = None,
):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    user_id = require_role(session, "user")
    bookings = leases.contract_bookings(user_id)
    if booking_id is None and catalog is not None:
        booking_id = next((row["booking_id"] for row in bookings if row["catalog_ref"] == catalog), None)
    return render_page(request, "contracts.html", session, contracts=leases.list_contracts(user_id),
                       bookings=bookings, selected_booking=booking_id)


@app.get("/contract.html", include_in_schema=False)
def contract_page(request: Request, contract_id: Annotated[int, Query(gt=0, le=9_223_372_036_854_775_807)]):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    contract = leases.get_contract(session["user_id"], contract_id)
    return render_page(request, "contract.html", session, contract=contract)


@app.post("/api/contracts", status_code=201)
def create_contract(body: leases.ContractInput, session: Session):
    contract_id = leases.draft_contract(require_role(session, "user"), body)
    return success({"contract_id": contract_id}, "合同已提交给租客签署。")


@app.get("/api/contracts/{contract_id}")
def read_contract(contract_id: HouseId, session: Session):
    return success(leases.get_contract(session["user_id"], contract_id))


@app.post("/api/contracts/{contract_id}/code")
def get_sign_code(contract_id: HouseId, session: Session):
    code = leases.issue_sign_code(require_role(session, "user"), contract_id)
    return success({"code": code}, "模拟签署码已生成，五分钟内有效。")


@app.post("/api/contracts/{contract_id}/sign")
def sign_contract(contract_id: HouseId, body: leases.SignInput, session: Session):
    leases.sign_contract(require_role(session, "user"), contract_id, body.code)
    return success(None, "模拟合同已签署，租赁账单已生成。")


@app.post("/api/contracts/{contract_id}/return")
def return_contract(contract_id: HouseId, session: Session):
    leases.return_contract(require_role(session, "user"), contract_id)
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
def bills_page(request: Request, tab: Literal["pay", "receive"] = "pay"):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    bills = leases.list_bills(require_role(session, "user"), receiving=tab == "receive")
    return render_page(request, "bills.html", session, bills=bills, tab=tab,
                       unpaid=sum(bill["amount"] for bill in bills if bill["status"] == 0),
                       pending=sum(bill["amount"] for bill in bills if bill["payment_stage"] in ("awaiting_landlord", "awaiting_tenant")),
                       settled=sum(bill["amount"] for bill in bills if bill["payment_stage"] == "settled"))


@app.get("/api/bills")
def get_bills(session: Session):
    return success(leases.list_bills(require_role(session, "user")))


@app.post("/api/bills/pay")
def simulate_payment(body: leases.PayInput, session: Session):
    number = leases.pay_bill(require_role(session, "user"), body)
    return success({"payment_no": number}, "付款已登记，可在账单查看结算进度。")


@app.post("/api/bills/{bill_id}/confirm")
def confirm_bill(bill_id: HouseId, session: Session):
    result = leases.confirm_bill(require_role(session, "user"), bill_id)
    message = "双方已确认，模拟结算完成。" if result["payment_stage"] == "settled" else "已确认，等待承租人最终确认。"
    return success(result, message)


@app.post("/api/ai/house-search", dependencies=[Depends(require_session)])
def ai_house_search(body: SearchInput):
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise HTTPException(503, "AI 找房尚未配置模型密钥。你仍可以使用普通筛选。")

    try:
        items, projects, intent, trace, recommendation = run_search(body.message, api_key)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
        logger.warning("DeepSeek 找房请求失败 %s", type(error).__name__)
        raise HTTPException(502, "暂时无法从模型解析找房条件，请稍后再试。") from error

    labels = intent.labels()
    if not labels:
        return success({
            "items": [], "applied_conditions": [], "unchecked_conditions": intent.unhandled,
            "message": "请提供可查询的条件，如区域、面积、预算、楼层或电梯。",
            "tool_trace": trace, "recommendation": recommendation,
        })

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
        "projects": with_catalog_publisher(projects),
        "criteria": intent.model_dump(mode="json", exclude_defaults=True),
        "applied_conditions": labels,
        "unchecked_conditions": intent.unhandled,
        "tool_trace": trace,
        "recommendation": recommendation,
        "message": message,
    })
