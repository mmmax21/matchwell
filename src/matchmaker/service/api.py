"""HTTP 接口（FastAPI）。接口约定见 docs/superpowers/plans/2026-12-06-phase3-api-contract.md。

每个请求一个数据库事务。业务异常统一转成 {"error": {"code", "message"}}。
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Literal, TypeVar

from fastapi import APIRouter, Depends, FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from matchmaker.describe import describe_condition, describe_rule
from matchmaker.dialogue import DialogueEngine, load_dialogue_config
from matchmaker.dictionary import FieldDictionary, load_dictionary
from matchmaker.intake import IntakeEngine
from matchmaker.intake.extractor import TurnExtractor
from matchmaker.intake.params import load_intake_params
from matchmaker.intake.responder import Responder
from matchmaker.llm import FakeChatModel, FakeEmbeddingModel
from matchmaker.llm.base import ChatModel, EmbeddingModel
from matchmaker.params import Params
from matchmaker.service import dialogue_job, repo, views
from matchmaker.service.chat import Blocked, ChatService, InvalidInput
from matchmaker.service.clock import Clock, SystemClock
from matchmaker.service.db import create_all, make_engine, session_scope
from matchmaker.service.flow import Deps, make_dialogue_params
from matchmaker.service.lifecycle import Availability, Feedback, Slot
from matchmaker.service.matches import Invalid, MatchService, NotFound, NotYourTurn
from matchmaker.service.photos import MAX_BYTES, MAX_PHOTOS, PhotoError, PhotoStore
from matchmaker.service.scheduling import PERIOD_LABELS, district_labels
from matchmaker.service.settings import Settings
from matchmaker.service.tables import Message, Photo, RateLimit, User

T = TypeVar("T")
DEV_CODE = "000000"
PHONE = re.compile(r"^1\d{10}$")
CODE_INTERVAL = timedelta(minutes=1)
LOGIN_FAIL_WINDOW = timedelta(hours=1)
MAX_LOGIN_FAILS = 5


# ---------------------------------------------------------------- 组装


@dataclass
class Models:
    """提取、回复、向量、总结用的模型。不传时全部用假模型（这一阶段不接真实模型）。"""
    extract: ChatModel
    respond: ChatModel
    embed: EmbeddingModel | None = None
    summary: ChatModel | None = None

    @classmethod
    def fakes(cls) -> "Models":
        return cls(extract=FakeChatModel(lambda _: '{"ops": []}', name="fake-extract"),
                   respond=FakeChatModel(lambda _: "好的。", name="fake-respond"),
                   embed=FakeEmbeddingModel())


@dataclass
class Runtime:
    """一个服务进程里共用的东西：设置、时钟、数据库、各个服务。接口和后台 tick 都用它。"""
    settings: Settings
    clock: Clock
    engine: Any
    dictionary: FieldDictionary
    params: Params
    photos: PhotoStore
    chat: ChatService
    deps: Deps
    matches: MatchService

    def session(self):
        return session_scope(self.engine)


def build_runtime(settings: Settings, *, clock: Clock | None = None, models: Models | None = None,
                  params: Params | None = None) -> Runtime:
    models = models or Models.fakes()
    params = params or Params()
    dictionary = load_dictionary()
    engine = make_engine(settings.database_url)
    create_all(engine)
    photos = PhotoStore(settings.photo_dir, settings.signing_key)
    iparams = load_intake_params()
    intake = IntakeEngine(TurnExtractor(models.extract, dictionary, iparams), Responder(models.respond, dictionary),
                          dictionary, iparams, pool_small_threshold=params.pool_small_threshold)
    chat = ChatService(intake, dictionary, params, photos, embedder=models.embed)
    dparams = make_dialogue_params(load_dialogue_config(), params)
    deps = Deps(dictionary=dictionary, params=params, dialogue_params=dparams,
                dialogue_engine=DialogueEngine(dictionary, dparams), chat_service=chat,
                summary_model=models.summary, district_order=tuple(district_labels(dictionary)))
    matches = MatchService(deps, photos)
    chat.on_profile_changed = lambda s, uid, now: dialogue_job.on_profile_changed(s, deps, uid, now)
    chat.on_blocked = matches.on_blocked
    return Runtime(settings=settings, clock=clock or SystemClock(), engine=engine, dictionary=dictionary,
                   params=params, photos=photos, chat=chat, deps=deps, matches=matches)


# ---------------------------------------------------------------- 错误


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


_HTTP_CODES = {400: "bad_request", 401: "unauthorized", 403: "blocked", 404: "not_found", 405: "bad_request",
               409: "not_your_turn", 422: "invalid", 429: "too_many", 503: "unavailable"}


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(_: Request, e: ApiError):
        return _error(e.status, e.code, e.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        return _error(400, "bad_request", "参数格式不对")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException):
        message = {404: "没有这个资源", 405: "不支持这个操作"}.get(e.status_code, str(e.detail))
        return _error(e.status_code, _HTTP_CODES.get(e.status_code, "bad_request"), message)

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, e: NotFound):
        return _error(404, "not_found", "没有找到")

    @app.exception_handler(NotYourTurn)
    async def _turn(_: Request, e: NotYourTurn):
        return _error(409, "not_your_turn", "现在不能做这个操作")

    @app.exception_handler(repo.StaleMatch)
    async def _stale(_: Request, e: repo.StaleMatch):
        return _error(409, "not_your_turn", "这个配对刚刚有了变化，请刷新后再试")

    @app.exception_handler(Invalid)
    async def _invalid(_: Request, e: Invalid):
        return _error(422, "invalid", "；".join(e.problems))

    @app.exception_handler(InvalidInput)
    async def _invalid_input(_: Request, e: InvalidInput):
        return _error(422, "invalid", str(e))

    @app.exception_handler(PhotoError)
    async def _photo(_: Request, e: PhotoError):
        return _error(422, "invalid", str(e))

    @app.exception_handler(Blocked)
    async def _blocked(_: Request, e: Blocked):
        return _error(403, "blocked", "账号已停用")


# ---------------------------------------------------------------- 请求体


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhoneBody(_Body):
    phone: str


class LoginBody(_Body):
    phone: str
    code: str


class ChatBody(_Body):
    text: str


class DecisionBody(_Body):
    decision: Literal["yes", "no"]
    reason: Literal["looks", "conditions", "conversation", "unsure"] | None = None
    note: str | None = Field(default=None, max_length=500)


class AvailabilityBody(_Body):
    slots: list[Slot]
    districts: list[str]
    wechat_id: str


class PlanBody(_Body):
    accept: bool


class FeedbackBody(_Body):
    met: Literal["yes", "rescheduled", "no"]
    new_date: date | None = None
    meet_again: bool | None = None
    as_described: bool | None = None


# ---------------------------------------------------------------- 视图小工具


def message_view(m: Message) -> dict:
    return {"seq": m.seq, "role": m.role, "text": m.text, "created_at": views.iso(m.created_at)}


def photo_view(rt: Runtime, p: Photo, now: datetime) -> dict:
    return {"id": p.id, "url": rt.photos.signed_url(p.id, now)}


def profile_view(user: User, dictionary: FieldDictionary) -> dict:
    p = repo.load_profile(user)
    facts = []
    for key, fact in p.facts.items():
        label = dictionary.get(key).label if key in dictionary else key
        text = "不愿透露" if fact.status == "declined" else dictionary.display(key, fact.value) \
            if key in dictionary else str(fact.value)
        facts.append({"field": key, "label": label, "text": text, "status": fact.status,
                      "visibility": str(getattr(fact.visibility, "value", fact.visibility)),
                      "confirmed": fact.confirmed})
    prefs = {x.id: x for x in p.preferences}
    return {
        "facts": facts,
        "extra_facts": [{"topic": e.topic, "text": e.answer, "visibility": str(getattr(e.visibility, "value",
                                                                                         e.visibility)),
                         "confirmed": e.confirmed} for e in p.extra_facts],
        "preferences": [{"id": x.id, "text": describe_condition(x, dictionary), "strength": x.strength,
                         "confirmed": x.confirmed} for x in p.preferences],
        "rules": [{"id": r.id, "text": describe_rule(r, prefs.get(r.then.target), dictionary),
                   "confirmed": r.confirmed} for r in p.rules],
        "custom_checks": [{"id": c.id, "text": c.question, "confirmed": c.confirmed} for c in p.custom_checks],
        "texts": {"self_description": p.texts.self_description, "ideal_partner": p.texts.ideal_partner},
    }


# ---------------------------------------------------------------- 应用


def create_app(settings: Settings, *, clock: Clock | None = None, models: Models | None = None,
               params: Params | None = None) -> FastAPI:
    rt = build_runtime(settings, clock=clock, models=models, params=params)
    app = FastAPI(title="matchwell", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runtime = rt
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
                           allow_methods=["GET", "POST", "DELETE"], allow_headers=["Authorization", "Content-Type"])
    _install_error_handlers(app)

    def tx(fn: Callable[[Session], T]) -> T:
        with rt.session() as s:
            return fn(s)

    def token_of(request: Request) -> str:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise ApiError(401, "unauthorized", "请先登录")
        return token.strip()

    def need_token(request: Request) -> None:
        token_of(request)                     # 依赖先于请求体校验执行：没带 token 一律 401

    protected = APIRouter(dependencies=[Depends(need_token)])

    def current(s: Session, request: Request, *, allow_blocked: bool = False) -> User:
        user = repo.user_for_token(s, token_of(request), rt.clock.now())
        if user is None or user.status == "deleted":
            raise ApiError(401, "unauthorized", "登录已失效，请重新登录")
        if user.status == "blocked" and not allow_blocked:
            raise ApiError(403, "blocked", "账号已停用")
        return user

    def recent(s: Session, key: str, kind: str, since: datetime) -> int:
        return s.scalar(select(func.count()).select_from(RateLimit).where(
            RateLimit.key == key, RateLimit.kind == kind, RateLimit.created_at >= since)) or 0

    def require_dev_login() -> None:
        if not settings.dev_login:
            raise ApiError(503, "unavailable", "登录暂未开放")

    def check_phone(phone: str) -> str:
        phone = phone.strip()
        if not PHONE.match(phone):
            raise ApiError(422, "invalid", "手机号格式不对")
        return phone

    # ------------------------------------------------------------ 登录

    @app.post("/api/auth/code", status_code=204)
    def auth_code(body: PhoneBody):
        require_dev_login()
        phone = check_phone(body.phone)
        now = rt.clock.now()

        def run(s: Session) -> bool:
            if recent(s, phone, "code", now - CODE_INTERVAL) >= 1:
                return False
            s.add(RateLimit(key=phone, kind="code", created_at=now))
            return True
        if not tx(run):
            raise ApiError(429, "too_many", "请一分钟后再获取验证码")
        return Response(status_code=204)                # 开发模式不发短信，验证码固定

    @app.post("/api/auth/login")
    def auth_login(body: LoginBody):
        require_dev_login()
        phone = check_phone(body.phone)
        now = rt.clock.now()

        def run(s: Session) -> dict | str:
            if recent(s, phone, "login_fail", now - LOGIN_FAIL_WINDOW) >= MAX_LOGIN_FAILS:
                return "too_many"
            if not secrets.compare_digest(body.code.strip(), DEV_CODE):
                s.add(RateLimit(key=phone, kind="login_fail", created_at=now))
                return "bad_code"
            user = repo.get_user_by_phone(s, phone) or repo.create_user(s, phone, now)
            token = secrets.token_urlsafe(32)
            repo.add_session(s, user.id, token, now + timedelta(days=settings.session_days), now)
            return {"token": token, "user_id": user.id}
        out = tx(run)
        if out == "too_many":
            raise ApiError(429, "too_many", "尝试次数太多，请一小时后再试")
        if out == "bad_code":
            raise ApiError(422, "invalid", "验证码不对")
        return out

    @protected.post("/api/auth/logout", status_code=204)
    def auth_logout(request: Request):
        token = token_of(request)

        def run(s: Session) -> None:
            current(s, request, allow_blocked=True)
            repo.delete_session(s, token)
        tx(run)
        return Response(status_code=204)

    # ------------------------------------------------------------ 我

    def me_of(s: Session, user: User) -> dict:
        now = rt.clock.now()
        rt.matches.refresh_queue(s, user.id, now)
        return views.me(s, user, rt.params)

    @protected.get("/api/me")
    def get_me(request: Request):
        return tx(lambda s: me_of(s, current(s, request, allow_blocked=True)))

    @protected.post("/api/me/pause")
    def pause_me(request: Request):
        def run(s: Session) -> dict:
            user = current(s, request)
            rt.matches.pause(s, user.id)
            return me_of(s, user)
        return tx(run)

    @protected.post("/api/me/resume")
    def resume_me(request: Request):
        def run(s: Session) -> dict:
            user = current(s, request)
            rt.matches.resume(s, user.id)
            return me_of(s, user)
        return tx(run)

    @protected.delete("/api/me", status_code=204)
    def delete_me(request: Request):
        tx(lambda s: rt.matches.delete_account(s, current(s, request).id, rt.clock.now()))
        return Response(status_code=204)

    # ------------------------------------------------------------ 聊天

    @protected.get("/api/chat")
    def get_chat(request: Request, after: int | None = None):
        return tx(lambda s: {"messages": [message_view(m) for m in
                                          rt.chat.history(s, current(s, request).id, after, rt.clock.now())]})

    @protected.post("/api/chat")
    def post_chat(request: Request, body: ChatBody):
        return tx(lambda s: {"messages": [message_view(m) for m in
                                          rt.chat.send(s, current(s, request).id, body.text, rt.clock.now())]})

    # ------------------------------------------------------------ 照片

    @protected.get("/api/photos")
    def list_photos(request: Request):
        now = rt.clock.now()
        return tx(lambda s: {"photos": [photo_view(rt, p, now) for p in repo.photos_of(s, current(s, request).id)]})

    @protected.post("/api/photos")
    async def upload_photo(request: Request, file: UploadFile = File(...)):
        data = await file.read(MAX_BYTES + 1)
        now = rt.clock.now()

        def run(s: Session) -> dict:
            user = current(s, request)
            row = rt.photos.save(s, user.id, data, file.content_type or "", now)
            rt.chat.photo_count_changed(s, user.id, now)
            return photo_view(rt, row, now)
        return tx(run)

    @protected.delete("/api/photos/{photo_id}", status_code=204)
    def delete_photo(request: Request, photo_id: str):
        def run(s: Session) -> None:
            user = current(s, request)
            if not rt.photos.delete(s, user.id, photo_id):
                raise NotFound(photo_id)
            rt.chat.photo_count_changed(s, user.id, rt.clock.now())
        tx(run)
        return Response(status_code=204)

    @app.get("/api/photo/{photo_id}")
    def photo_file(photo_id: str, exp: str = "", sig: str = ""):
        if not rt.photos.verify(photo_id, exp, sig, rt.clock.now()):
            raise NotFound(photo_id)

        def run(s: Session) -> tuple[bytes, str]:
            row = s.get(Photo, photo_id)
            if row is None:
                raise NotFound(photo_id)
            try:
                return rt.photos.read(row), row.content_type
            except FileNotFoundError as e:
                raise NotFound(photo_id) from e
        data, content_type = tx(run)
        return Response(data, media_type=content_type, headers={"Cache-Control": "private, max-age=3600"})

    # ------------------------------------------------------------ 档案

    @protected.get("/api/profile")
    def get_profile(request: Request):
        return tx(lambda s: profile_view(current(s, request), rt.dictionary))

    # ------------------------------------------------------------ 配对

    @protected.get("/api/matches")
    def list_matches(request: Request):
        def run(s: Session) -> dict:
            user = current(s, request)
            now = rt.clock.now()
            rt.matches.refresh_queue(s, user.id, now)
            return {"matches": rt.matches.list_for(s, user.id, now)}
        return tx(run)

    @protected.get("/api/matches/{match_id}")
    def get_match(request: Request, match_id: str):
        return tx(lambda s: rt.matches.card(s, current(s, request).id, match_id, rt.clock.now()))

    @protected.post("/api/matches/{match_id}/decision")
    def decide(request: Request, match_id: str, body: DecisionBody):
        return tx(lambda s: {"status": rt.matches.decide(s, current(s, request).id, match_id, body.decision,
                                                         body.reason, body.note, rt.clock.now())})

    @protected.post("/api/matches/{match_id}/availability")
    def availability(request: Request, match_id: str, body: AvailabilityBody):
        av = Availability(slots=body.slots, districts=body.districts, wechat_id=body.wechat_id.strip())
        return tx(lambda s: {"status": rt.matches.submit_availability(s, current(s, request).id, match_id, av,
                                                                      rt.clock.now())})

    @protected.post("/api/matches/{match_id}/plan")
    def plan(request: Request, match_id: str, body: PlanBody):
        return tx(lambda s: {"status": rt.matches.answer_plan(s, current(s, request).id, match_id, body.accept,
                                                              rt.clock.now())})

    @protected.post("/api/matches/{match_id}/feedback")
    def feedback(request: Request, match_id: str, body: FeedbackBody):
        fb = Feedback(**body.model_dump())
        return tx(lambda s: {"status": rt.matches.submit_feedback(s, current(s, request).id, match_id, fb,
                                                                  rt.clock.now())})

    # ------------------------------------------------------------ 其他

    @app.get("/api/meta")
    def meta():
        return {"districts": district_labels(rt.dictionary),
                "periods": [{"key": k, "label": v} for k, v in PERIOD_LABELS.items()],
                "max_photos": MAX_PHOTOS}

    app.include_router(protected)
    return app


def __getattr__(name: str):
    """`uvicorn matchmaker.service.api:app`：第一次取 app 时按环境变量建应用（导入本模块本身不连数据库）。"""
    if name == "app":
        global app
        app = create_app(Settings.from_env())
        return app
    raise AttributeError(name)
