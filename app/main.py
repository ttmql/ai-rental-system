import logging
import os
import secrets
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request, Response
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import BadData, URLSafeTimedSerializer
from pydantic import BaseModel, Field, StringConstraints

from .ai import DISTRICTS, extract_intent
from .auth import hash_password, verify_password
from .bookings import BookingInput, booking_options, create_booking
from .db import ROOT_DIR, get_house, get_user, list_houses

app = FastAPI(title="安居租房系统")
app.mount("/assets", StaticFiles(directory=ROOT_DIR / "app" / "static"), name="assets")
app.mount("/prototype", StaticFiles(directory=ROOT_DIR / "prototype"), name="prototype")
templates = Jinja2Templates(directory=ROOT_DIR / "app" / "templates")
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


class SearchInput(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


def success(data):
    return {"code": 0, "message": "成功", "data": data}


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


@app.get("/", include_in_schema=False)
def home(request: Request):
    return RedirectResponse("/houses.html" if read_session(request) else "/login.html")


@app.get("/login.html", include_in_schema=False)
def login_page(request: Request):
    if read_session(request):
        return RedirectResponse("/houses.html")
    return templates.TemplateResponse(request, "login.html")


@app.get("/houses.html", include_in_schema=False)
def houses_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return templates.TemplateResponse(
        request, "houses.html", {"name": session["real_name"], "districts": DISTRICTS},
    )


@app.get("/detail.html", include_in_schema=False)
def house_page(request: Request):
    session = read_session(request)
    if session is None:
        return RedirectResponse("/login.html")
    return templates.TemplateResponse(request, "detail.html", {"name": session["real_name"]})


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
):
    items = list_houses(district=district, budget=budget, rooms=rooms)
    return success({"items": items, "total": len(items)})


@app.get("/api/houses/{house_id}")
def house_detail(house_id: HouseId, session: Annotated[dict, Depends(require_session)]):
    house = get_house(house_id)
    if house is None:
        raise HTTPException(404, "没有找到这套房源。")
    if house["status"] == 1 and session["role_code"] == "tenant":
        house["booking_options"] = booking_options()
    return success(house)


@app.post("/api/bookings", status_code=201)
def book_viewing(body: BookingInput, session: Annotated[dict, Depends(require_session)]):
    if session["role_code"] != "tenant":
        raise HTTPException(403, "仅租客账号可预约看房。")
    return {"code": 0, "message": "预约成功", "data": create_booking(session["user_id"], body)}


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

    if not any((intent.district, intent.max_rent, intent.rooms)):
        return success({"items": [], "message": "请告诉我你希望的区域、月租预算或户型。"})

    items = list_houses(
        district=intent.district, max_rent=intent.max_rent, rooms=intent.rooms, available_only=True,
    )
    return success({
        "items": items,
        "criteria": intent.model_dump(),
        "message": f"找到 {len(items)} 套可预约房源。" if items
        else "暂时没有匹配的可预约房源。你可以换个区域或调整预算，再试一次。",
    })
