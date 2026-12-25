import csv
import datetime as dt
import html as html_lib
import io
import json
import os
import re
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DBSession

from .db import get_db, init_db
from .assistant import HANDOFF, match_entry
from .content import (AUDIENCES, CONTENT_STATUSES, FORMATS, PLATFORMS,
                      PURPOSES, TRANSITIONS, draft_caption)
from . import gemini
from .drafts import OPT_OUT_EN, OPT_OUT_HI, generate_draft
from .models import (IST, today_ist, Activity, AiUsage, Business, ContentItem, Draft,
                     KnowledgeEntry, Lead, Quotation, QuotationItem, Session,
                     User)
from .scoring import SERVICES, SOURCES, STATUSES, lead_services, score_lead
from .security import hash_password, new_token, token_hash, verify_password

app = FastAPI(title="Knowledge-led Growth Desk", version="0.5.0")
WEB = Path(__file__).resolve().parent.parent / "web" / "index.html"
COOKIE = "gd_session"
_login_hits = defaultdict(list)
_form_hits = defaultdict(list)


def err(status, code, message):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


_FIELD_LABELS = {
    "business_name": "Business name", "name": "Name", "email": "Email",
    "password": "Password", "confirm_password": "Confirm password",
    "phone": "Phone", "topic": "Topic", "answer": "Answer",
    "note": "Note", "body": "Draft text", "message": "Message",
    "csv_text": "CSV file", "description": "Item description",
    "qty": "Quantity", "rate": "Rate", "discount": "Discount",
    "tax_percent": "Tax percent", "ai_daily_limit": "Daily AI limit",
    "items": "Quotation items", "status": "Status", "role": "Role",
    "platform": "Platform", "scheduled_at": "Scheduled date/time",
    "follow_up_date": "Follow-up date",
    "last_interaction_date": "Last interaction date",
    "validity_date": "Valid till date",
}


def _clean_validation_message(exc):
    """Turn a pydantic validation error into one plain sentence.

    Never leaks codes like '422' or raw pydantic wording to the user.
    """
    errors = exc.errors() if hasattr(exc, "errors") else []
    if not errors:
        return "Please check the form and try again"
    first = errors[0]
    loc = [str(x) for x in first.get("loc", ()) if x not in ("body", "query")]
    field = loc[-1] if loc else ""
    label = _FIELD_LABELS.get(field, field.replace("_", " ").capitalize() or "Form")
    kind = first.get("type", "")
    ctx = first.get("ctx") or {}
    if kind == "missing":
        return f"{label} is required"
    if kind in ("string_too_short", "too_short"):
        n = ctx.get("min_length")
        if field == "password":
            return f"Password must be at least {n or 8} characters"
        return f"{label} is too short" + (f" (at least {n} characters)" if n else "")
    if kind in ("string_too_long", "too_long"):
        return f"{label} is too long"
    if kind in ("greater_than",):
        return f"{label} must be more than {ctx.get('gt', 0)}"
    if kind in ("greater_than_equal",):
        return f"{label} cannot be less than {ctx.get('ge', 0)}"
    if kind in ("less_than_equal", "less_than"):
        return f"{label} is too big (maximum {ctx.get('le', ctx.get('lt', ''))})"
    if "date" in kind or "datetime" in kind:
        return f"{label}: enter a valid date"
    if "decimal" in kind or "float" in kind or "int" in kind or "number" in kind:
        return f"{label}: enter a number"
    if kind == "json_invalid":
        return "Please check the form and try again"
    return f"{label}: please check this and try again"


def ist_date_of(ts):
    """Calendar date in India time for a stored timestamp.

    Naive timestamps in the DB are UTC (SQLite drops the offset), so
    treat a missing offset as UTC before converting.
    """
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.astimezone(IST).date()


@app.middleware("http")
async def guard(request: Request, call_next):
    if int(request.headers.get("content-length") or 0) > 256_000:
        return err(413, "too_large", "Request too large")
    resp = await call_next(request)
    resp.headers.update({
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN" if request.url.path.startswith("/f/") else "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:" + ("; frame-ancestors *" if request.url.path.startswith("/f/") else ""),
    })
    return resp


@app.on_event("startup")
def startup():
    init_db()


# ---------- schemas ----------
class RegisterIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=160)
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=8, max_length=200)
    confirm_password: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=32)


class LoginIn(BaseModel):
    email: str
    password: str


class ProfileIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    phone: str = Field(default="", max_length=32)
    address: str = Field(default="", max_length=300)
    timezone: str = Field(default="Asia/Kolkata", max_length=64)


class LeadIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    contact_person: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=32)
    email: str = Field(default="", max_length=200)
    source: str = "other"
    services: list[str] = []
    notes: str = Field(default="", max_length=4000)
    status: str = "New"
    last_interaction_date: dt.date | None = None
    next_step: str = Field(default="", max_length=300)
    follow_up_date: dt.date | None = None
    confirm_duplicate: bool = False


class ActivityIn(BaseModel):
    note: str = Field(min_length=1, max_length=2000)
    activity_date: dt.date | None = None


class DraftIn(BaseModel):
    kind: str = "first_contact"
    language: str = "english"
    tone: str = "friendly"


class DraftEditIn(BaseModel):
    body: str = Field(min_length=1, max_length=8000)


class ContentIn(BaseModel):
    platform: str
    topic: str = Field(min_length=1, max_length=300)
    format: str = "Text post"
    caption: str = Field(default="", max_length=8000)
    creative_notes: str = Field(default="", max_length=4000)
    cta: str = Field(default="", max_length=300)
    audience: str = "general"
    purpose: str = "educate"
    scheduled_at: dt.datetime | None = None
    status: str = "Idea"
    published_url: str = Field(default="", max_length=500)


class TransitionIn(BaseModel):
    status: str
    published_url: str = Field(default="", max_length=500)


class DraftHelperIn(BaseModel):
    topic: str = Field(min_length=1, max_length=300)
    platform: str = "Instagram"
    format: str = "Text post"
    purpose: str = "educate"
    audience: str = "general"


class KnowledgeIn(BaseModel):
    topic: str = Field(min_length=1, max_length=300)
    question: str = Field(default="", max_length=1000)
    answer: str = Field(min_length=1, max_length=8000)
    keywords: str = Field(default="", max_length=1000)


class AiSettingsIn(BaseModel):
    ai_enabled: bool = True
    ai_daily_limit: int = Field(default=50, ge=0, le=50)


class AssistantIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    name: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=32)
    service: str = Field(default="", max_length=80)


class CsvImportIn(BaseModel):
    csv_text: str = Field(min_length=1, max_length=200000)


class QuotationItemIn(BaseModel):
    description: str = Field(min_length=1, max_length=300)
    qty: Decimal = Field(default=Decimal("1"), gt=0, le=100000)
    rate: Decimal = Field(default=Decimal("0"), ge=0, le=100000000)


class QuotationIn(BaseModel):
    items: list[QuotationItemIn] = Field(min_length=1, max_length=50)
    discount: Decimal = Field(default=Decimal("0"), ge=0)
    tax_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    validity_date: dt.date | None = None
    notes: str = Field(default="", max_length=2000)
    status: str = "Draft"


class QuotationStatusIn(BaseModel):
    status: str


class TeamMemberIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=5, max_length=200)
    password: str = Field(min_length=8, max_length=200)
    role: str = "Member"


class TeamPatchIn(BaseModel):
    role: str | None = None
    is_active: bool | None = None


class PublicFormIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    phone: str = Field(default="", max_length=32)
    email: str = Field(default="", max_length=200)
    service: str = Field(default="", max_length=80)
    message: str = Field(default="", max_length=2000)
    website: str = Field(default="", max_length=200)  # honeypot


# ---------- auth helpers ----------
def current_user(request: Request, db: DBSession = Depends(get_db)):
    token = request.cookies.get(COOKIE, "")
    if not token:
        return None
    sess = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    if not sess or sess.expires_at.replace(tzinfo=dt.timezone.utc) < dt.datetime.now(dt.timezone.utc):
        return None
    user = db.get(User, sess.user_id)
    if user and getattr(user, "is_active", True) is False:
        return None
    if user:
        user._csrf = sess.csrf_token
    return user


def require_user(request: Request, db: DBSession = Depends(get_db)):
    user = current_user(request, db)
    if not user:
        raise _Http(401, "unauthorized", "Please log in")
    if request.method not in ("GET", "HEAD"):
        if request.headers.get("x-csrf-token") != getattr(user, "_csrf", None):
            raise _Http(403, "csrf", "Missing or wrong CSRF token")
    return user


class _Http(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


@app.exception_handler(_Http)
async def http_handler(_, exc: _Http):
    return err(exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_handler(_, exc: RequestValidationError):
    return err(422, "invalid_input", _clean_validation_message(exc))


@app.exception_handler(StarletteHTTPException)
async def starlette_handler(_, exc: StarletteHTTPException):
    messages = {404: "Not found", 405: "This action is not allowed here",
                401: "Please log in", 403: "You do not have permission for this"}
    return err(exc.status_code, "http_error",
               messages.get(exc.status_code, "Something went wrong, please try again"))


@app.exception_handler(Exception)
async def unhandled_handler(_, exc: Exception):
    return err(500, "server_error",
               "Something went wrong on the server. Please try again in a moment")


def start_session(db, user):
    token, csrf = new_token(), new_token()
    db.add(Session(user_id=user.id, token_hash=token_hash(token), csrf_token=csrf,
                   expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=14)))
    db.commit()
    resp = JSONResponse({"ok": True, "csrf_token": csrf})
    resp.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                    secure=os.environ.get("COOKIE_SECURE") == "1", max_age=14 * 86400)
    return resp


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "business").lower()).strip("-")
    return slug[:80] or "business"


def ensure_slug(db, business):
    if not getattr(business, "slug", ""):
        business.slug = f"{slugify(business.name)}-{business.id}"
        db.commit()
    return business.slug


def user_out(user):
    b = user.business
    return {"name": user.name, "email": user.email,
            "role": getattr(user, "role", "Owner") or "Owner",
            "business": {"name": b.name, "phone": b.phone, "address": b.address,
                         "timezone": b.timezone, "slug": getattr(b, "slug", "") or ""}}


@app.get("/api/health")
def health():
    return {"ok": True, "app": "growth-desk", "step": 5}


@app.post("/api/auth/register")
def register(data: RegisterIn, db: DBSession = Depends(get_db)):
    email = data.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return err(422, "invalid_email", "Enter a valid email address")
    if data.confirm_password and data.confirm_password != data.password:
        return err(422, "password_mismatch",
                   "Password and confirm password do not match")
    if db.scalar(select(User).where(User.email == email)):
        return err(409, "email_taken", "This email is already registered")
    biz = Business(name=data.business_name.strip(), phone=data.phone.strip())
    db.add(biz); db.flush()
    biz.slug = f"{slugify(biz.name)}-{biz.id}"
    user = User(business_id=biz.id, name=data.name.strip(), email=email,
                password_hash=hash_password(data.password), role="Owner")
    db.add(user); db.commit(); db.refresh(user)
    return start_session(db, user)


@app.post("/api/auth/login")
def login(data: LoginIn, request: Request, db: DBSession = Depends(get_db)):
    ip = request.client.host if request.client else "?"
    hits = [t for t in _login_hits[ip] if time.time() - t < 300]
    if len(hits) >= 10:
        return err(429, "rate_limited", "Too many login attempts, wait 5 minutes")
    _login_hits[ip] = hits + [time.time()]
    user = db.scalar(select(User).where(User.email == data.email.strip().lower()))
    if not user or getattr(user, "is_active", True) is False or not verify_password(data.password, user.password_hash):
        return err(401, "bad_credentials", "Email or password is wrong")
    return start_session(db, user)


@app.post("/api/auth/logout")
def logout(request: Request, db: DBSession = Depends(get_db), user=Depends(require_user)):
    token = request.cookies.get(COOKIE, "")
    sess = db.scalar(select(Session).where(Session.token_hash == token_hash(token)))
    if sess:
        db.delete(sess); db.commit()
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


@app.get("/api/me")
def me(db: DBSession = Depends(get_db), user=Depends(require_user)):
    ensure_slug(db, user.business)
    out = user_out(user)
    out["csrf_token"] = getattr(user, "_csrf", "")
    return out


@app.patch("/api/profile")
def profile(data: ProfileIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    b = user.business
    b.name, b.phone, b.address, b.timezone = data.name.strip(), data.phone, data.address, data.timezone
    db.commit()
    return user_out(user)


# ---------- Optional Gemini AI (free tier only) ----------
def ai_limit_for(business):
    """Effective daily limit: business setting, never above the env cap (<=50)."""
    return max(0, min(business.ai_daily_limit or 0, gemini.env_daily_cap()))


def ai_used_today(db, business_id):
    row = db.scalar(select(AiUsage).where(
        AiUsage.business_id == business_id,
        AiUsage.usage_date == today_ist()))
    return row.request_count if row else 0


def ai_settings_out(db, business):
    return {
        "configured": gemini.configured(),  # never the key itself
        "enabled": bool(business.ai_enabled),
        "daily_limit": ai_limit_for(business),
        "used_today": ai_used_today(db, business.id),
        "model": gemini.model_name(),
        "free_only": True,
        "note": ("Free tier only. Do NOT enable billing on the Google account. "
                 "When the free quota ends, the app keeps working with "
                 "templates and approved answers, without AI."),
    }


@app.get("/api/ai/settings")
def ai_settings(db: DBSession = Depends(get_db), user=Depends(require_user)):
    return ai_settings_out(db, user.business)


def require_admin(user):
    if (getattr(user, "role", "Owner") or "Owner") not in ("Owner", "Admin"):
        raise _Http(403, "forbidden", "Only Owner/Admin can do this")


@app.patch("/api/ai/settings")
def ai_settings_update(data: AiSettingsIn, db: DBSession = Depends(get_db),
                       user=Depends(require_user)):
    require_admin(user)
    user.business.ai_enabled = data.ai_enabled
    user.business.ai_daily_limit = data.ai_daily_limit
    db.commit()
    return ai_settings_out(db, user.business)


def try_ai(db, business, prompt, max_tokens=600):
    """One Gemini attempt within the free daily limit, else None.

    The counter is incremented before the call so failures and quota
    errors still count — no retry loop can ever burn quota or money.
    """
    if not gemini.configured() or not business.ai_enabled:
        return None
    limit = ai_limit_for(business)
    if limit <= 0 or ai_used_today(db, business.id) >= limit:
        return None
    today = today_ist()
    row = db.scalar(select(AiUsage).where(
        AiUsage.business_id == business.id, AiUsage.usage_date == today))
    if row is None:
        row = AiUsage(business_id=business.id, usage_date=today, request_count=0)
        db.add(row)
    row.request_count += 1
    db.commit()
    return gemini.generate_text(prompt, max_tokens=max_tokens)


# ---------- leads ----------
def whatsapp_number(phone):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        return "91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "91" + digits[1:]
    if len(digits) >= 11:
        return digits
    return None


def whatsapp_url(lead, draft_body=""):
    number = whatsapp_number(lead.phone)
    if not number:
        return None
    url = f"https://wa.me/{number}"
    if draft_body:
        url += "?text=" + quote(draft_body)
    return url


def lead_out(lead, detail=False):
    today = today_ist()
    out = {
        "id": lead.id, "name": lead.name, "contact_person": lead.contact_person,
        "phone": lead.phone, "email": lead.email, "source": lead.source,
        "services": lead_services(lead), "notes": lead.notes, "status": lead.status,
        "last_interaction_date": lead.last_interaction_date.isoformat() if lead.last_interaction_date else None,
        "next_step": lead.next_step,
        "follow_up_date": lead.follow_up_date.isoformat() if lead.follow_up_date else None,
        "overdue": bool(lead.follow_up_date and lead.follow_up_date < today
                        and lead.status not in ("Customer", "Lost") and not lead.archived),
        "archived": lead.archived,
        "whatsapp_url": whatsapp_url(lead),
        "created_at": lead.created_at.isoformat(), "updated_at": lead.updated_at.isoformat(),
        "score": score_lead(lead, today),
    }
    if detail:
        out["activities"] = [{"id": a.id, "note": a.note,
                              "activity_date": a.activity_date.isoformat()}
                             for a in sorted(lead.activities, key=lambda a: (a.activity_date, a.id), reverse=True)]
        out["drafts"] = [{"id": d.id, "kind": d.kind, "language": d.language,
                          "source": getattr(d, "source", "template"),
                          "tone": d.tone, "body": d.body, "created_at": d.created_at.isoformat()}
                         for d in sorted(lead.drafts, key=lambda d: d.id, reverse=True)]
        latest = max(lead.drafts, key=lambda d: d.id) if lead.drafts else None
        out["whatsapp_url"] = whatsapp_url(lead, latest.body if latest else "")
        out["whatsapp_note"] = "Opens WhatsApp with the latest draft filled in. You review and press send yourself."
    return out


def get_lead(db, user, lead_id):
    lead = db.scalar(select(Lead).where(Lead.id == lead_id, Lead.business_id == user.business_id))
    if not lead:
        raise _Http(404, "not_found", "Lead not found")
    return lead


def validate_lead(data: LeadIn):
    if data.source not in SOURCES:
        return err(422, "invalid_source", f"Source must be one of {SOURCES}")
    if data.status not in STATUSES:
        return err(422, "invalid_status", f"Status must be one of {STATUSES}")
    bad = [s for s in data.services if s not in SERVICES]
    if bad:
        return err(422, "invalid_service", f"Unknown services: {bad}")
    if data.email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", data.email.strip()):
        return err(422, "invalid_email", "Enter a valid email address")
    return None


def find_duplicate(db, user, data: LeadIn, exclude_id=None):
    phone_digits = re.sub(r"\D", "", data.phone)[-10:]
    q = select(Lead).where(Lead.business_id == user.business_id, Lead.archived.is_(False))
    if exclude_id:
        q = q.where(Lead.id != exclude_id)
    for lead in db.scalars(q):
        if phone_digits and re.sub(r"\D", "", lead.phone)[-10:] == phone_digits:
            return lead
        if data.email.strip() and lead.email.strip().lower() == data.email.strip().lower():
            return lead
    return None


@app.get("/api/leads")
def list_leads(q: str = "", status: str = "", source: str = "", service: str = "",
               overdue: bool = False, archived: bool = False, sort: str = "follow_up",
               page: int = 1, page_size: int = 20,
               db: DBSession = Depends(get_db), user=Depends(require_user)):
    today = today_ist()
    query = select(Lead).where(Lead.business_id == user.business_id, Lead.archived.is_(archived))
    if q:
        like = f"%{q}%"
        query = query.where(or_(Lead.name.ilike(like), Lead.contact_person.ilike(like),
                                Lead.phone.ilike(like), Lead.email.ilike(like)))
    if status:
        query = query.where(Lead.status == status)
    if source:
        query = query.where(Lead.source == source)
    if overdue:
        query = query.where(Lead.follow_up_date < today,
                            Lead.status.notin_(["Customer", "Lost"]))
    leads = list(db.scalars(query))
    if service:
        leads = [l for l in leads if service in lead_services(l)]
    if sort == "name":
        leads.sort(key=lambda l: l.name.lower())
    elif sort == "score":
        leads.sort(key=lambda l: score_lead(l, today)["score"], reverse=True)
    elif sort == "created":
        leads.sort(key=lambda l: l.id, reverse=True)
    else:  # follow_up: soonest first, none last
        leads.sort(key=lambda l: (l.follow_up_date is None, l.follow_up_date or dt.date.max, l.id))
    total = len(leads)
    page, page_size = max(1, page), min(100, max(1, page_size))
    chunk = leads[(page - 1) * page_size: page * page_size]
    return {"total": total, "page": page, "page_size": page_size,
            "items": [lead_out(l) for l in chunk]}


@app.post("/api/leads", status_code=201)
def create_lead(data: LeadIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    bad = validate_lead(data)
    if bad:
        return bad
    dup = find_duplicate(db, user, data)
    if dup and not data.confirm_duplicate:
        return JSONResponse(status_code=409, content={
            "error": {"code": "possible_duplicate",
                      "message": f"A lead with this phone/email already exists: {dup.name}"},
            "duplicate_id": dup.id})
    lead = Lead(business_id=user.business_id, name=data.name.strip(),
                contact_person=data.contact_person.strip(), phone=data.phone.strip(),
                email=data.email.strip(), source=data.source,
                services=json.dumps(data.services), notes=data.notes, status=data.status,
                last_interaction_date=data.last_interaction_date, next_step=data.next_step,
                follow_up_date=data.follow_up_date)
    db.add(lead); db.commit(); db.refresh(lead)
    return lead_out(lead, detail=True)


@app.get("/api/leads/{lead_id}")
def read_lead(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    return lead_out(get_lead(db, user, lead_id), detail=True)


@app.patch("/api/leads/{lead_id}")
def update_lead(lead_id: int, data: LeadIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    bad = validate_lead(data)
    if bad:
        return bad
    lead = get_lead(db, user, lead_id)
    lead.name, lead.contact_person = data.name.strip(), data.contact_person.strip()
    lead.phone, lead.email, lead.source = data.phone.strip(), data.email.strip(), data.source
    lead.services, lead.notes, lead.status = json.dumps(data.services), data.notes, data.status
    lead.last_interaction_date, lead.next_step = data.last_interaction_date, data.next_step
    lead.follow_up_date = data.follow_up_date
    db.commit(); db.refresh(lead)
    return lead_out(lead, detail=True)


@app.delete("/api/leads/{lead_id}")
def archive_lead(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    lead = get_lead(db, user, lead_id)
    lead.archived = True
    db.commit()
    return {"ok": True, "archived": True}


@app.post("/api/leads/{lead_id}/activity", status_code=201)
def add_activity(lead_id: int, data: ActivityIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    lead = get_lead(db, user, lead_id)
    act = Activity(business_id=user.business_id, lead_id=lead.id, note=data.note.strip(),
                   activity_date=data.activity_date or today_ist())
    if not lead.last_interaction_date or act.activity_date > lead.last_interaction_date:
        lead.last_interaction_date = act.activity_date
    db.add(act); db.commit()
    return lead_out(lead, detail=True)


# ---------- Step 3: drafts ----------
@app.post("/api/leads/{lead_id}/drafts", status_code=201)
def create_draft(lead_id: int, data: DraftIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    if data.kind not in ("first_contact", "follow_up"):
        return err(422, "invalid_kind", "kind must be first_contact or follow_up")
    if data.language not in ("english", "hindi"):
        return err(422, "invalid_language", "language must be english or hindi")
    if data.tone not in ("friendly", "formal"):
        return err(422, "invalid_tone", "tone must be friendly or formal")
    lead = get_lead(db, user, lead_id)
    services = ", ".join(lead_services(lead)) or "website and online growth"
    lang = "Roman Hindi (Hindi written in English letters)" if data.language == "hindi" else "simple English"
    prompt = (
        "Write a short, honest outreach message draft. No fake claims, no "
        "pressure, no invented prices or results.\n"
        f"From business: {user.business.name}\n"
        f"To: {lead.contact_person or lead.name} at {lead.name}\n"
        f"Services they may need: {services}\n"
        f"Type: {'follow-up' if data.kind == 'follow_up' else 'first contact'}\n"
        f"Language: {lang}. Tone: {data.tone}. Under 120 words. "
        "End with a polite opt-out line.")
    body = try_ai(db, user.business, prompt)
    source = "gemini" if body else "template"
    if not body:
        body = generate_draft(lead, user.business, data.kind, data.language, data.tone)
    else:
        opt_out = OPT_OUT_HI if data.language == "hindi" else OPT_OUT_EN
        if "stop" not in body.lower():
            body = body.rstrip() + "\n\n" + opt_out
    draft = Draft(business_id=user.business_id, lead_id=lead.id, kind=data.kind,
                  language=data.language, tone=data.tone, body=body, source=source)
    db.add(draft); db.commit(); db.refresh(draft)
    return {"id": draft.id, "kind": draft.kind, "language": draft.language,
            "tone": draft.tone, "body": draft.body, "source": source,
            "created_at": draft.created_at.isoformat(),
            "note": "Draft only — review and send it yourself. Nothing was sent."}


@app.patch("/api/leads/{lead_id}/drafts/{draft_id}")
def edit_draft(lead_id: int, draft_id: int, data: DraftEditIn,
               db: DBSession = Depends(get_db), user=Depends(require_user)):
    get_lead(db, user, lead_id)
    draft = db.scalar(select(Draft).where(Draft.id == draft_id, Draft.lead_id == lead_id,
                                          Draft.business_id == user.business_id))
    if not draft:
        raise _Http(404, "not_found", "Draft not found")
    draft.body = data.body
    db.commit()
    return {"id": draft.id, "body": draft.body}


@app.get("/api/dashboard")
def dashboard(db: DBSession = Depends(get_db), user=Depends(require_user)):
    today = today_ist()
    leads = list(db.scalars(select(Lead).where(Lead.business_id == user.business_id,
                                               Lead.archived.is_(False))))
    active = [l for l in leads if l.status not in ("Customer", "Lost")]
    overdue = [l for l in active if l.follow_up_date and l.follow_up_date < today]
    due_today = [l for l in active if l.follow_up_date == today]
    quotations = list(db.scalars(select(Quotation).where(
        Quotation.business_id == user.business_id)))
    accepted_value = sum((quotation_totals(q)["total"] for q in quotations
                          if q.status == "Accepted"), Decimal("0"))
    return {
        "accepted_quotation_value": str(accepted_value),
        "quotations_total": len(quotations),
        "reminder_count": len(overdue) + len(due_today),
        "total_leads": len(leads),
        "new": sum(1 for l in leads if l.status == "New"),
        "follow_ups_due_today": len(due_today),
        "overdue_follow_ups": len(overdue),
        "qualified": sum(1 for l in leads if l.status == "Qualified"),
        "calls_booked": sum(1 for l in leads if l.status == "Call Booked"),
        "customers": sum(1 for l in leads if l.status == "Customer"),
        "hot_leads": sum(1 for l in active if score_lead(l, today)["score"] >= 70),
        "due_list": [lead_out(l) for l in sorted(overdue + due_today,
                                                 key=lambda l: l.follow_up_date or today)[:10]],
        "meta": {"services": SERVICES, "sources": SOURCES, "statuses": STATUSES,
                 "platforms": PLATFORMS, "formats": FORMATS, "audiences": AUDIENCES,
                 "purposes": PURPOSES, "content_statuses": CONTENT_STATUSES},
    }


# ---------- Step 4: content planner ----------
def content_out(c):
    return {"id": c.id, "platform": c.platform, "topic": c.topic,
            "format": c.format, "caption": c.caption,
            "creative_notes": c.creative_notes, "cta": c.cta,
            "audience": c.audience, "purpose": c.purpose,
            "scheduled_at": c.scheduled_at.isoformat() if c.scheduled_at else None,
            "status": c.status, "published_url": c.published_url,
            "archived": c.archived,
            "allowed_transitions": sorted(TRANSITIONS.get(c.status, set())),
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat()}


def get_content(db, user, content_id):
    item = db.scalar(select(ContentItem).where(
        ContentItem.id == content_id,
        ContentItem.business_id == user.business_id))
    if not item:
        raise _Http(404, "not_found", "Content item not found")
    return item


def validate_content(data: ContentIn):
    for field, allowed in (("platform", PLATFORMS), ("format", FORMATS),
                           ("audience", AUDIENCES), ("purpose", PURPOSES),
                           ("status", CONTENT_STATUSES)):
        if getattr(data, field) not in allowed:
            return err(422, f"invalid_{field}",
                       f"{field} must be one of {allowed}")
    if data.published_url and not data.published_url.startswith(("http://", "https://")):
        return err(422, "invalid_url", "published_url must start with http:// or https://")
    return None


def apply_transition(item, new_status, published_url=""):
    if new_status not in CONTENT_STATUSES:
        return err(422, "invalid_status", f"Status must be one of {CONTENT_STATUSES}")
    if new_status != item.status and new_status not in TRANSITIONS.get(item.status, set()):
        return err(422, "invalid_transition",
                   f"Cannot move from {item.status} to {new_status}. "
                   f"Allowed: {sorted(TRANSITIONS.get(item.status, set())) or 'none'}")
    if published_url:
        if not published_url.startswith(("http://", "https://")):
            return err(422, "invalid_url", "published_url must start with http:// or https://")
        item.published_url = published_url
    item.status = new_status
    return None


@app.get("/api/content")
def list_content(q: str = "", platform: str = "", status: str = "",
                 date_from: dt.date | None = None, date_to: dt.date | None = None,
                 archived: bool = False, page: int = 1, page_size: int = 20,
                 db: DBSession = Depends(get_db), user=Depends(require_user)):
    query = select(ContentItem).where(
        ContentItem.business_id == user.business_id,
        ContentItem.archived.is_(archived))
    if q:
        like = f"%{q}%"
        query = query.where(or_(ContentItem.topic.ilike(like),
                                ContentItem.caption.ilike(like)))
    if platform:
        query = query.where(ContentItem.platform == platform)
    if status:
        query = query.where(ContentItem.status == status)
    if date_from:
        query = query.where(ContentItem.scheduled_at >= dt.datetime.combine(
            date_from, dt.time.min, tzinfo=IST))
    if date_to:
        query = query.where(ContentItem.scheduled_at < dt.datetime.combine(
            date_to + dt.timedelta(days=1), dt.time.min, tzinfo=IST))
    items = list(db.scalars(query))
    items.sort(key=lambda c: (c.scheduled_at is None,
                              c.scheduled_at or dt.datetime.max.replace(
                                  tzinfo=dt.timezone.utc), c.id))
    total = len(items)
    page, page_size = max(1, page), min(100, max(1, page_size))
    chunk = items[(page - 1) * page_size: page * page_size]
    return {"total": total, "page": page, "page_size": page_size,
            "items": [content_out(c) for c in chunk]}


@app.post("/api/content", status_code=201)
def create_content(data: ContentIn, db: DBSession = Depends(get_db),
                   user=Depends(require_user)):
    bad = validate_content(data)
    if bad:
        return bad
    item = ContentItem(business_id=user.business_id, platform=data.platform,
                       topic=data.topic.strip(), format=data.format,
                       caption=data.caption, creative_notes=data.creative_notes,
                       cta=data.cta, audience=data.audience, purpose=data.purpose,
                       scheduled_at=data.scheduled_at, status=data.status,
                       published_url=data.published_url)
    db.add(item); db.commit(); db.refresh(item)
    return content_out(item)


@app.post("/api/content/draft-helper")
def content_draft_helper(data: DraftHelperIn, user=Depends(require_user)):
    for field, allowed in (("platform", PLATFORMS), ("format", FORMATS),
                           ("audience", AUDIENCES), ("purpose", PURPOSES)):
        if getattr(data, field) not in allowed:
            return err(422, f"invalid_{field}", f"{field} must be one of {allowed}")
    return draft_caption(data.topic, data.platform, data.format,
                         data.purpose, data.audience)


@app.get("/api/content/calendar")
def content_calendar(start: dt.date | None = None, days: int = 7,
                     db: DBSession = Depends(get_db), user=Depends(require_user)):
    start = start or today_ist()
    days = min(31, max(1, days))
    items = list(db.scalars(select(ContentItem).where(
        ContentItem.business_id == user.business_id,
        ContentItem.archived.is_(False))))
    grouped = {}
    for offset in range(days):
        day = start + dt.timedelta(days=offset)
        grouped[day.isoformat()] = []
    unscheduled = []
    for c in items:
        if not c.scheduled_at:
            unscheduled.append(content_out(c))
        elif ist_date_of(c.scheduled_at).isoformat() in grouped:
            grouped[ist_date_of(c.scheduled_at).isoformat()].append(content_out(c))
    for day_items in grouped.values():
        day_items.sort(key=lambda c: c["scheduled_at"] or "")
    return {"start": start.isoformat(), "days": days, "calendar": grouped,
            "unscheduled": unscheduled}


@app.get("/api/content/approval-queue")
def approval_queue(db: DBSession = Depends(get_db), user=Depends(require_user)):
    items = list(db.scalars(select(ContentItem).where(
        ContentItem.business_id == user.business_id,
        ContentItem.archived.is_(False),
        ContentItem.status == "In Review").order_by(ContentItem.id)))
    return {"total": len(items), "items": [content_out(c) for c in items]}


@app.get("/api/content/{content_id}")
def read_content(content_id: int, db: DBSession = Depends(get_db),
                 user=Depends(require_user)):
    return content_out(get_content(db, user, content_id))


@app.patch("/api/content/{content_id}")
def update_content(content_id: int, data: ContentIn,
                   db: DBSession = Depends(get_db), user=Depends(require_user)):
    bad = validate_content(data)
    if bad:
        return bad
    item = get_content(db, user, content_id)
    if data.status != item.status:
        bad = apply_transition(item, data.status, data.published_url)
        if bad:
            return bad
    item.platform, item.topic, item.format = data.platform, data.topic.strip(), data.format
    item.caption, item.creative_notes, item.cta = data.caption, data.creative_notes, data.cta
    item.audience, item.purpose = data.audience, data.purpose
    item.scheduled_at = data.scheduled_at
    if data.published_url:
        item.published_url = data.published_url
    db.commit(); db.refresh(item)
    return content_out(item)


@app.delete("/api/content/{content_id}")
def archive_content(content_id: int, db: DBSession = Depends(get_db),
                    user=Depends(require_user)):
    item = get_content(db, user, content_id)
    item.archived = True
    db.commit()
    return {"ok": True, "archived": True}


@app.post("/api/content/{content_id}/transition")
def transition_content(content_id: int, data: TransitionIn,
                       db: DBSession = Depends(get_db), user=Depends(require_user)):
    item = get_content(db, user, content_id)
    bad = apply_transition(item, data.status, data.published_url)
    if bad:
        return bad
    db.commit(); db.refresh(item)
    out = content_out(item)
    if item.status == "Published":
        out["note"] = "Marked published manually. Nothing was auto-published."
    return out


@app.post("/api/content/{content_id}/approve")
def approve_content(content_id: int, db: DBSession = Depends(get_db),
                    user=Depends(require_user)):
    return transition_content(content_id, TransitionIn(status="Approved"), db, user)


@app.post("/api/content/{content_id}/reject")
def reject_content(content_id: int, db: DBSession = Depends(get_db),
                   user=Depends(require_user)):
    return transition_content(content_id, TransitionIn(status="Rejected"), db, user)


# ---------- Step 5: knowledge base + website assistant ----------
def kb_out(e):
    return {"id": e.id, "topic": e.topic, "question": e.question,
            "answer": e.answer, "keywords": e.keywords, "archived": e.archived,
            "created_at": e.created_at.isoformat(),
            "updated_at": e.updated_at.isoformat()}


def get_kb(db, user, entry_id):
    entry = db.scalar(select(KnowledgeEntry).where(
        KnowledgeEntry.id == entry_id,
        KnowledgeEntry.business_id == user.business_id))
    if not entry:
        raise _Http(404, "not_found", "Knowledge entry not found")
    return entry


@app.get("/api/kb")
def list_kb(q: str = "", archived: bool = False,
            db: DBSession = Depends(get_db), user=Depends(require_user)):
    query = select(KnowledgeEntry).where(
        KnowledgeEntry.business_id == user.business_id,
        KnowledgeEntry.archived.is_(archived))
    if q:
        like = f"%{q}%"
        query = query.where(or_(KnowledgeEntry.topic.ilike(like),
                                KnowledgeEntry.keywords.ilike(like),
                                KnowledgeEntry.answer.ilike(like)))
    items = list(db.scalars(query.order_by(KnowledgeEntry.id)))
    return {"total": len(items), "items": [kb_out(e) for e in items]}


@app.post("/api/kb", status_code=201)
def create_kb(data: KnowledgeIn, db: DBSession = Depends(get_db),
              user=Depends(require_user)):
    entry = KnowledgeEntry(business_id=user.business_id, topic=data.topic.strip(),
                           question=data.question.strip(), answer=data.answer.strip(),
                           keywords=data.keywords.strip())
    db.add(entry); db.commit(); db.refresh(entry)
    return kb_out(entry)


@app.patch("/api/kb/{entry_id}")
def update_kb(entry_id: int, data: KnowledgeIn,
              db: DBSession = Depends(get_db), user=Depends(require_user)):
    entry = get_kb(db, user, entry_id)
    entry.topic, entry.question = data.topic.strip(), data.question.strip()
    entry.answer, entry.keywords = data.answer.strip(), data.keywords.strip()
    db.commit(); db.refresh(entry)
    return kb_out(entry)


@app.delete("/api/kb/{entry_id}")
def archive_kb(entry_id: int, db: DBSession = Depends(get_db),
               user=Depends(require_user)):
    entry = get_kb(db, user, entry_id)
    entry.archived = True
    db.commit()
    return {"ok": True, "archived": True}


@app.post("/api/assistant/chat")
def assistant_chat(data: AssistantIn, db: DBSession = Depends(get_db),
                   user=Depends(require_user)):
    entries = list(db.scalars(select(KnowledgeEntry).where(
        KnowledgeEntry.business_id == user.business_id,
        KnowledgeEntry.archived.is_(False))))
    entry, score = match_entry(entries, data.message)
    ai_answer = None
    if entries:
        kb_text = "\n\n".join(
            f"Topic: {e.topic}\nQuestion: {e.question}\nApproved answer: {e.answer}"
            for e in entries[:20])[:8000]
        prompt = (
            "You are a website assistant. Answer ONLY using the approved "
            "answers below. Do not invent prices, offers, timings or any "
            "fact that is not written there. If the approved answers do not "
            "cover the question, reply with exactly: HANDOFF\n\n"
            f"Approved answers:\n{kb_text}\n\n"
            f"Visitor question: {data.message.strip()}")
        ai_text = try_ai(db, user.business, prompt, max_tokens=400)
        if ai_text and ai_text.strip().upper() != "HANDOFF":
            ai_answer = ai_text.strip()
    lead_id = None
    if data.name.strip() or data.phone.strip():
        services = [data.service] if data.service in SERVICES else []
        lead = Lead(business_id=user.business_id,
                    name=data.name.strip() or "Website prospect",
                    phone=data.phone.strip(), source="website_form",
                    services=json.dumps(services), status="New",
                    notes=f"Website assistant enquiry: {data.message.strip()}",
                    next_step="Reply to website enquiry")
        db.add(lead); db.commit(); db.refresh(lead)
        lead_id = lead.id
    if ai_answer:
        return {"answer": ai_answer,
                "matched_topic": entry.topic if entry else "Approved knowledge base",
                "handoff": False, "lead_created": lead_id, "ai_used": True,
                "note": "Answered by AI using approved knowledge base only."}
    if entry:
        return {"answer": entry.answer, "matched_topic": entry.topic,
                "handoff": False, "lead_created": lead_id, "ai_used": False,
                "note": "Answered from approved knowledge base only."}
    return {"answer": HANDOFF, "matched_topic": None, "handoff": True,
            "lead_created": lead_id, "ai_used": False,
            "note": "No approved answer matched — handed off to a human."}


# ---------- Step 5: activity overview / reports ----------
@app.get("/api/reports/overview")
def reports_overview(db: DBSession = Depends(get_db), user=Depends(require_user)):
    today = today_ist()
    now_utc = dt.datetime.now(dt.timezone.utc)
    leads = list(db.scalars(select(Lead).where(
        Lead.business_id == user.business_id, Lead.archived.is_(False))))
    content = list(db.scalars(select(ContentItem).where(
        ContentItem.business_id == user.business_id,
        ContentItem.archived.is_(False))))
    activities = list(db.scalars(select(Activity).where(
        Activity.business_id == user.business_id)))

    def count_by(rows, key):
        out = {}
        for r in rows:
            out[key(r)] = out.get(key(r), 0) + 1
        return out

    by_service = {}
    for lead in leads:
        for svc in lead_services(lead):
            by_service[svc] = by_service.get(svc, 0) + 1
    contacted = [l for l in leads if l.status in
                 ("Contacted", "Replied", "Qualified", "Call Booked", "Customer")]
    replied = [l for l in leads if l.status in
               ("Replied", "Qualified", "Call Booked", "Customer")]
    active = [l for l in leads if l.status not in ("Customer", "Lost")]

    def recent(rows, days, when):
        cutoff = now_utc - dt.timedelta(days=days)
        return sum(1 for r in rows
                   if (when(r).replace(tzinfo=dt.timezone.utc)
                       if when(r).tzinfo is None else when(r)) >= cutoff)

    return {
        "leads_total": len(leads),
        "leads_by_source": count_by(leads, lambda l: l.source),
        "leads_by_status": count_by(leads, lambda l: l.status),
        "leads_by_service": by_service,
        "contacted": len(contacted),
        "replied": len(replied),
        "reply_rate_percent": round(100 * len(replied) / len(contacted), 1) if contacted else 0,
        "qualified": sum(1 for l in leads if l.status == "Qualified"),
        "calls_booked": sum(1 for l in leads if l.status == "Call Booked"),
        "customers": sum(1 for l in leads if l.status == "Customer"),
        "follow_ups_due_today": sum(1 for l in active if l.follow_up_date == today),
        "follow_ups_overdue": sum(1 for l in active
                                  if l.follow_up_date and l.follow_up_date < today),
        "content_total": len(content),
        "content_by_platform": count_by(content, lambda c: c.platform),
        "content_by_status": count_by(content, lambda c: c.status),
        "content_published": sum(1 for c in content if c.status == "Published"),
        "content_in_review": sum(1 for c in content if c.status == "In Review"),
        "activity": {
            "leads_created_7d": recent(leads, 7, lambda l: l.created_at),
            "leads_created_30d": recent(leads, 30, lambda l: l.created_at),
            "activities_7d": recent(activities, 7, lambda a: a.created_at),
            "activities_30d": recent(activities, 30, lambda a: a.created_at),
            "content_created_7d": recent(content, 7, lambda c: c.created_at),
            "content_created_30d": recent(content, 30, lambda c: c.created_at),
        },
    }



# ---------- WhatsApp, reminders ----------
@app.get("/api/leads/{lead_id}/whatsapp")
def lead_whatsapp(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    lead = get_lead(db, user, lead_id)
    latest = max(lead.drafts, key=lambda d: d.id) if lead.drafts else None
    url = whatsapp_url(lead, latest.body if latest else "")
    if not url:
        return err(422, "no_phone", "Add a valid phone number first")
    return {"whatsapp_url": url, "draft_id": latest.id if latest else None,
            "note": "Manual send only — opens WhatsApp, you press send."}


@app.get("/api/reminders/today")
def reminders_today(db: DBSession = Depends(get_db), user=Depends(require_user)):
    today = today_ist()
    leads = list(db.scalars(select(Lead).where(
        Lead.business_id == user.business_id, Lead.archived.is_(False),
        Lead.status.notin_(["Customer", "Lost"]))))
    overdue = sorted([l for l in leads if l.follow_up_date and l.follow_up_date < today],
                     key=lambda l: l.follow_up_date)
    due = [l for l in leads if l.follow_up_date == today]
    calls = [l for l in leads if l.status == "Call Booked"]
    return {"date": today.isoformat(),
            "overdue": [lead_out(l) for l in overdue],
            "due_today": [lead_out(l) for l in due],
            "calls_booked": [lead_out(l) for l in calls],
            "count": len(overdue) + len(due),
            "note": "In-app reminders only — no SMS/WhatsApp/push is sent."}


@app.post("/api/leads/{lead_id}/reminder/done")
def reminder_done(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    lead = get_lead(db, user, lead_id)
    lead.follow_up_date = None
    lead.last_interaction_date = today_ist()
    db.add(Activity(business_id=user.business_id, lead_id=lead.id,
                    note="Follow-up marked done", activity_date=today_ist()))
    db.commit(); db.refresh(lead)
    return lead_out(lead, detail=True)


@app.post("/api/leads/{lead_id}/reminder/snooze")
def reminder_snooze(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    lead = get_lead(db, user, lead_id)
    today = today_ist()
    base = lead.follow_up_date if lead.follow_up_date and lead.follow_up_date > today else today
    lead.follow_up_date = base + dt.timedelta(days=1)
    db.commit(); db.refresh(lead)
    return lead_out(lead, detail=True)


# ---------- CSV import ----------
_CSV_HEADERS = {
    "name": "name", "business": "name", "business name": "name", "company": "name",
    "lead": "name", "person": "name",
    "contact": "contact_person", "contact person": "contact_person",
    "contact_person": "contact_person",
    "phone": "phone", "mobile": "phone", "whatsapp": "phone", "number": "phone",
    "email": "email", "mail": "email",
    "source": "source", "services": "services", "service": "services",
    "notes": "notes", "note": "notes", "status": "status",
    "next step": "next_step", "next_step": "next_step",
    "follow up": "follow_up_date", "follow_up_date": "follow_up_date",
    "follow-up date": "follow_up_date",
}


def _map_services(raw):
    out = []
    for part in re.split(r"[;|]", raw or ""):
        part = part.strip()
        if not part:
            continue
        match = next((s for s in SERVICES if s.lower() == part.lower()), None)
        if not match:
            low = part.lower()
            for svc in SERVICES:
                if svc.lower() in low or low in svc.lower():
                    match = svc; break
        if not match:
            if "seo" in low: match = "SEO"
            elif "ui" in low or "ux" in low or "design" in low: match = "UI/UX"
            elif "social" in low or "instagram" in low: match = "Social Media"
            elif "google" in low or "gmb" in low: match = "Google Business Profile"
            elif "geo" in low or "aeo" in low: match = "GEO/AEO"
            elif "web" in low or "site" in low: match = "Web Development"
        if match and match not in out:
            out.append(match)
    return out


def _map_source(raw):
    v = re.sub(r"[\s-]+", "_", (raw or "").strip().lower())
    aliases = {"website": "website_form", "form": "website_form",
               "cold": "cold_outreach", "outreach": "cold_outreach",
               "ig": "instagram", "yt": "youtube", "fb": "facebook",
               "twitter": "x", "": "other"}
    v = aliases.get(v, v)
    return v if v in SOURCES else "other"


def parse_csv_leads(csv_text):
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        return [], "CSV has no header row"
    mapping = {}
    for h in reader.fieldnames:
        key = _CSV_HEADERS.get((h or "").strip().lower())
        if key:
            mapping[h] = key
    if "name" not in mapping.values():
        return [], "CSV needs a name/business column"
    rows = []
    for i, raw in enumerate(reader, start=2):
        if not any((v or "").strip() for v in raw.values()):
            continue
        data = {mapping[h]: (raw.get(h) or "").strip() for h in mapping}
        errors = []
        if not data.get("name"):
            errors.append("name is empty")
        if data.get("email") and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", data["email"]):
            errors.append("invalid email")
        if data.get("phone") and len(re.sub(r"\D", "", data["phone"])) < 10:
            errors.append("invalid phone")
        follow = None
        if data.get("follow_up_date"):
            try:
                follow = dt.date.fromisoformat(data["follow_up_date"][:10])
            except ValueError:
                errors.append("invalid follow_up_date (use YYYY-MM-DD)")
        status = data.get("status") or "New"
        if status not in STATUSES:
            status = "New"
        rows.append({"row": i, "name": data.get("name", ""),
                     "contact_person": data.get("contact_person", ""),
                     "phone": data.get("phone", ""), "email": data.get("email", ""),
                     "source": _map_source(data.get("source", "")),
                     "services": _map_services(data.get("services", "")),
                     "notes": data.get("notes", ""), "status": status,
                     "next_step": data.get("next_step", ""),
                     "follow_up_date": follow, "errors": errors})
    return rows, None


def _csv_preview(db, user, rows):
    seen_phone, seen_email, preview = set(), set(), []
    for r in rows:
        dup = None
        if not r["errors"]:
            probe = LeadIn(name=r["name"], phone=r["phone"], email=r["email"])
            dup = find_duplicate(db, user, probe)
            phone_key = re.sub(r"\D", "", r["phone"])[-10:]
            if phone_key and phone_key in seen_phone:
                dup = dup or True
            if r["email"] and r["email"].lower() in seen_email:
                dup = dup or True
            if phone_key:
                seen_phone.add(phone_key)
            if r["email"]:
                seen_email.add(r["email"].lower())
        state = "invalid" if r["errors"] else ("duplicate" if dup else "ok")
        preview.append({**{k: (v.isoformat() if isinstance(v, dt.date) else v)
                           for k, v in r.items()},
                        "state": state,
                        "duplicate_of": dup.name if hasattr(dup, "name") else None})
    return preview


@app.get("/api/leads/import/sample.csv")
def csv_sample(user=Depends(require_user)):
    text = ("name,contact_person,phone,email,source,services,notes\n"
            "Sharma Tailors,Ramesh Sharma,9876543210,,instagram,Web Development; Google Business Profile,Needs website\n"
            "Cafe Aroma,Priya,9812345678,priya@example.com,referral,Social Media,Interested in reels\n")
    return Response(text, media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="leads-sample.csv"'})


@app.post("/api/leads/import/preview")
def csv_preview(data: CsvImportIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    rows, problem = parse_csv_leads(data.csv_text)
    if problem:
        return err(422, "invalid_csv", problem)
    preview = _csv_preview(db, user, rows)
    return {"total": len(preview),
            "ok": sum(1 for r in preview if r["state"] == "ok"),
            "duplicates": sum(1 for r in preview if r["state"] == "duplicate"),
            "invalid": sum(1 for r in preview if r["state"] == "invalid"),
            "rows": preview}


@app.post("/api/leads/import")
def csv_import(data: CsvImportIn, db: DBSession = Depends(get_db), user=Depends(require_user)):
    rows, problem = parse_csv_leads(data.csv_text)
    if problem:
        return err(422, "invalid_csv", problem)
    preview = _csv_preview(db, user, rows)
    imported = 0
    for r, p in zip(rows, preview):
        if p["state"] != "ok":
            continue
        db.add(Lead(business_id=user.business_id, name=r["name"],
                    contact_person=r["contact_person"], phone=r["phone"],
                    email=r["email"], source=r["source"],
                    services=json.dumps(r["services"]), notes=r["notes"],
                    status=r["status"], next_step=r["next_step"],
                    follow_up_date=r["follow_up_date"]))
        imported += 1
    db.commit()
    return {"imported": imported,
            "skipped_duplicates": sum(1 for r in preview if r["state"] == "duplicate"),
            "skipped_invalid": sum(1 for r in preview if r["state"] == "invalid"),
            "total": len(preview), "rows": preview}


# ---------- Quotations ----------
QUOTE_STATUSES = ["Draft", "Sent", "Accepted", "Rejected"]
QUOTE_TRANSITIONS = {"Draft": {"Sent", "Rejected", "Draft"},
                     "Sent": {"Accepted", "Rejected", "Draft", "Sent"},
                     "Accepted": {"Accepted"},
                     "Rejected": {"Draft", "Rejected"}}


def _money(v):
    return Decimal(v).quantize(Decimal("0.01"))


def quotation_totals(q):
    subtotal = sum((_money(Decimal(i.qty) * Decimal(i.rate)) for i in q.items),
                   Decimal("0"))
    discount = min(_money(q.discount or 0), subtotal)
    taxable = subtotal - discount
    tax = _money(taxable * Decimal(q.tax_percent or 0) / Decimal("100"))
    return {"subtotal": _money(subtotal), "discount": discount,
            "taxable": _money(taxable), "tax": tax,
            "total": _money(taxable + tax)}


def quotation_out(q):
    t = quotation_totals(q)
    return {"id": q.id, "lead_id": q.lead_id, "number": q.number,
            "status": q.status,
            "items": [{"id": i.id, "description": i.description,
                       "qty": str(i.qty), "rate": str(i.rate),
                       "amount": str(_money(Decimal(i.qty) * Decimal(i.rate)))}
                      for i in q.items],
            "discount": str(t["discount"]), "tax_percent": str(q.tax_percent),
            "subtotal": str(t["subtotal"]), "tax": str(t["tax"]),
            "total": str(t["total"]),
            "validity_date": q.validity_date.isoformat() if q.validity_date else None,
            "notes": q.notes, "created_at": q.created_at.isoformat(),
            "print_url": f"/api/quotations/{q.id}/print"}


def get_quotation(db, user, qid):
    q = db.scalar(select(Quotation).where(
        Quotation.id == qid, Quotation.business_id == user.business_id))
    if not q:
        raise _Http(404, "not_found", "Quotation not found")
    return q


@app.get("/api/leads/{lead_id}/quotations")
def list_quotations(lead_id: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    get_lead(db, user, lead_id)
    qs = list(db.scalars(select(Quotation).where(
        Quotation.business_id == user.business_id, Quotation.lead_id == lead_id)
        .order_by(Quotation.id.desc())))
    return {"total": len(qs), "items": [quotation_out(q) for q in qs]}


@app.post("/api/leads/{lead_id}/quotations", status_code=201)
def create_quotation(lead_id: int, data: QuotationIn,
                     db: DBSession = Depends(get_db), user=Depends(require_user)):
    get_lead(db, user, lead_id)
    if data.status not in QUOTE_STATUSES:
        return err(422, "invalid_status", f"Status must be one of {QUOTE_STATUSES}")
    q = Quotation(business_id=user.business_id, lead_id=lead_id, status=data.status,
                  discount=data.discount, tax_percent=data.tax_percent,
                  validity_date=data.validity_date, notes=data.notes)
    db.add(q); db.flush()
    q.number = f"QT-{q.id:04d}"
    for item in data.items:
        db.add(QuotationItem(business_id=user.business_id, quotation_id=q.id,
                             description=item.description.strip(),
                             qty=item.qty, rate=item.rate))
    db.commit(); db.refresh(q)
    return quotation_out(q)


@app.patch("/api/quotations/{qid}")
def update_quotation(qid: int, data: QuotationIn,
                     db: DBSession = Depends(get_db), user=Depends(require_user)):
    q = get_quotation(db, user, qid)
    if data.status not in QUOTE_STATUSES:
        return err(422, "invalid_status", f"Status must be one of {QUOTE_STATUSES}")
    if data.status not in QUOTE_TRANSITIONS.get(q.status, set()):
        return err(422, "invalid_transition",
                   f"Cannot move quotation from {q.status} to {data.status}")
    if q.status == "Accepted":
        return err(422, "locked", "Accepted quotation cannot be edited")
    q.discount, q.tax_percent = data.discount, data.tax_percent
    q.validity_date, q.notes, q.status = data.validity_date, data.notes, data.status
    for item in list(q.items):
        db.delete(item)
    db.flush()
    for item in data.items:
        db.add(QuotationItem(business_id=user.business_id, quotation_id=q.id,
                             description=item.description.strip(),
                             qty=item.qty, rate=item.rate))
    db.commit(); db.refresh(q)
    return quotation_out(q)


@app.post("/api/quotations/{qid}/status")
def quotation_status(qid: int, data: QuotationStatusIn,
                     db: DBSession = Depends(get_db), user=Depends(require_user)):
    q = get_quotation(db, user, qid)
    if data.status not in QUOTE_TRANSITIONS.get(q.status, set()):
        return err(422, "invalid_transition",
                   f"Cannot move quotation from {q.status} to {data.status}")
    q.status = data.status
    db.commit(); db.refresh(q)
    return quotation_out(q)


@app.get("/api/quotations/{qid}/print")
def quotation_print(qid: int, db: DBSession = Depends(get_db), user=Depends(require_user)):
    q = get_quotation(db, user, qid)
    lead = get_lead(db, user, q.lead_id)
    b, t = user.business, quotation_totals(q)
    e = html_lib.escape
    rows = "".join(
        f"<tr><td>{e(i.description)}</td><td class=n>{i.qty}</td>"
        f"<td class=n>₹{Decimal(i.rate):,.2f}</td>"
        f"<td class=n>₹{_money(Decimal(i.qty) * Decimal(i.rate)):,.2f}</td></tr>"
        for i in q.items)
    page = f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Quotation {e(q.number)} — {e(b.name)}</title><style>
body{{font-family:system-ui,sans-serif;color:#111;max-width:820px;margin:32px auto;padding:0 20px;line-height:1.5}}
h1{{font-size:26px;margin:0}} .muted{{color:#555}} table{{width:100%;border-collapse:collapse;margin:20px 0}}
th,td{{border-bottom:1px solid #ccc;padding:9px;text-align:left}} .n{{text-align:right;font-variant-numeric:tabular-nums}}
.totals{{margin-left:auto;width:300px}} .totals td{{border:0}} .grand{{font-size:20px;font-weight:700}}
button{{background:#111;color:#fff;border:0;border-radius:999px;padding:10px 18px;cursor:pointer}}
@media print{{button{{display:none}} body{{margin:0}}}}</style></head><body>
<h1>{e(b.name)}</h1><p class=muted>{e(b.address or '')} {e(b.phone or '')}</p>
<h2>Quotation {e(q.number)}</h2>
<p>For: <b>{e(lead.name)}</b> {e(lead.contact_person or '')}<br>
<span class=muted>{e(lead.phone or '')} {e(lead.email or '')}</span><br>
Status: {e(q.status)}{' · Valid till: ' + q.validity_date.isoformat() if q.validity_date else ''}</p>
<table><thead><tr><th>Description<th class=n>Qty<th class=n>Rate<th class=n>Amount</thead>
<tbody>{rows}</tbody></table>
<table class=totals><tr><td>Subtotal<td class=n>₹{t['subtotal']:,.2f}
<tr><td>Discount<td class=n>− ₹{t['discount']:,.2f}
<tr><td>Tax ({q.tax_percent}%)<td class=n>₹{t['tax']:,.2f}
<tr class=grand><td>Total<td class=n>₹{t['total']:,.2f}</table>
<p>{e(q.notes or '')}</p><p class=muted>Thank you. This quotation is valid as stated above.</p>
<button onclick="window.print()">Print / Save as PDF</button></body></html>"""
    return HTMLResponse(page)


# ---------- Public website lead form ----------
def business_by_slug(db, slug):
    biz = db.scalar(select(Business).where(Business.slug == slug))
    if not biz:
        raise _Http(404, "not_found", "Form not found")
    return biz


@app.get("/api/settings/embed")
def embed_snippet(request: Request, db: DBSession = Depends(get_db), user=Depends(require_user)):
    slug = ensure_slug(db, user.business)
    base = str(request.base_url).rstrip("/")
    return {"slug": slug, "form_url": f"{base}/f/{slug}",
            "embed_code": f'<iframe src="{base}/f/{slug}" width="100%" height="640" style="border:0" title="Contact form"></iframe>'}


@app.get("/f/{slug}")
def public_form(slug: str, db: DBSession = Depends(get_db)):
    biz = business_by_slug(db, slug)
    e = html_lib.escape
    services = "".join(f"<option>{e(s)}</option>" for s in SERVICES)
    page = f"""<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>Contact {e(biz.name)}</title><style>
body{{margin:0;background:#14161a;color:#eef0f4;font-family:system-ui,sans-serif}}
main{{max-width:560px;margin:0 auto;padding:28px 18px}} h1{{font-size:30px;letter-spacing:-.02em}}
label{{display:block;color:#b9bec9;font-size:14px;margin:14px 0 4px}}
input,select,textarea{{width:100%;box-sizing:border-box;background:#1c1f25;color:#eef0f4;
border:1px solid #3a3f4a;border-radius:9px;padding:11px;font:inherit}}
button{{background:#e8b93e;color:#1a1405;border:0;border-radius:999px;padding:11px 20px;
font:inherit;font-weight:700;cursor:pointer;margin-top:18px}} .hp{{display:none}}
#msg{{min-height:1.4em;color:#8fd6a8}}</style></head><body><main>
<h1>{e(biz.name)}</h1><p>Tell us what you need. We will get back to you.</p>
<form id=f><label>Your name / business*<input name=name required></label>
<label>Phone<input name=phone inputmode=tel></label>
<label>Email<input name=email type=email></label>
<label>Service needed<select name=service><option value="">Not sure</option>{services}</select></label>
<label>Message<textarea name=message rows=4></textarea></label>
<label class=hp>Website<input name=website tabindex=-1 autocomplete=off></label>
<button>Send enquiry</button><p id=msg></p></form></main><script>
document.getElementById('f').onsubmit=async ev=>{{ev.preventDefault();
const body=Object.fromEntries(new FormData(ev.target));
const r=await fetch('/api/public/form/{e(slug)}',{{method:'POST',
headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});
const d=await r.json().catch(()=>({{}}));
document.getElementById('msg').textContent=r.ok?d.message:(d.error?.message||'Something went wrong');
if(r.ok)ev.target.reset();}};
</script></body></html>"""
    return HTMLResponse(page)


@app.post("/api/public/form/{slug}", status_code=201)
def public_form_submit(slug: str, data: PublicFormIn, request: Request,
                       db: DBSession = Depends(get_db)):
    biz = business_by_slug(db, slug)
    if data.website.strip():  # honeypot: pretend success, save nothing
        return {"ok": True, "message": "Thank you! We will get back to you soon."}
    ip = request.client.host if request.client else "?"
    key = f"{slug}:{ip}"
    hits = [t for t in _form_hits[key] if time.time() - t < 600]
    if len(hits) >= 5:
        return err(429, "rate_limited", "Too many enquiries, please wait a few minutes")
    _form_hits[key] = hits + [time.time()]
    if not data.phone.strip() and not data.email.strip():
        return err(422, "contact_needed", "Please add a phone number or email")
    if data.email.strip() and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", data.email.strip()):
        return err(422, "invalid_email", "Enter a valid email address")
    services = [data.service] if data.service in SERVICES else []
    lead = Lead(business_id=biz.id, name=data.name.strip(),
                phone=data.phone.strip(), email=data.email.strip(),
                source="website_form", services=json.dumps(services),
                status="New", notes=data.message.strip(),
                next_step="Reply to website enquiry",
                follow_up_date=today_ist())
    db.add(lead); db.commit()
    return {"ok": True, "message": "Thank you! We will get back to you soon."}


# ---------- Team ----------
def member_out(u):
    return {"id": u.id, "name": u.name, "email": u.email,
            "role": getattr(u, "role", "Owner") or "Owner",
            "is_active": bool(getattr(u, "is_active", True)),
            "created_at": u.created_at.isoformat()}


@app.get("/api/team")
def list_team(db: DBSession = Depends(get_db), user=Depends(require_user)):
    members = list(db.scalars(select(User).where(
        User.business_id == user.business_id).order_by(User.id)))
    return {"total": len(members), "items": [member_out(u) for u in members],
            "my_role": getattr(user, "role", "Owner") or "Owner"}


@app.post("/api/team", status_code=201)
def add_team_member(data: TeamMemberIn, db: DBSession = Depends(get_db),
                    user=Depends(require_user)):
    require_admin(user)
    if data.role not in ("Admin", "Member"):
        return err(422, "invalid_role", "Role must be Admin or Member")
    email = data.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        return err(422, "invalid_email", "Enter a valid email address")
    if db.scalar(select(User).where(User.email == email)):
        return err(409, "email_taken", "This email is already registered")
    member = User(business_id=user.business_id, name=data.name.strip(), email=email,
                  password_hash=hash_password(data.password), role=data.role)
    db.add(member); db.commit(); db.refresh(member)
    return member_out(member)


@app.patch("/api/team/{member_id}")
def update_team_member(member_id: int, data: TeamPatchIn,
                       db: DBSession = Depends(get_db), user=Depends(require_user)):
    require_admin(user)
    member = db.scalar(select(User).where(
        User.id == member_id, User.business_id == user.business_id))
    if not member:
        raise _Http(404, "not_found", "Team member not found")
    if (getattr(member, "role", "Owner") or "Owner") == "Owner":
        return err(422, "owner_locked", "The owner cannot be changed or deactivated")
    if member.id == user.id and data.is_active is False:
        return err(422, "self_locked", "You cannot deactivate yourself")
    if data.role is not None:
        if data.role not in ("Admin", "Member"):
            return err(422, "invalid_role", "Role must be Admin or Member")
        member.role = data.role
    if data.is_active is not None:
        member.is_active = data.is_active
    db.commit(); db.refresh(member)
    return member_out(member)


# ---------- Export / backup (Owner/Admin only, no secrets) ----------
def _csv_response(filename, header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/export/leads.csv")
def export_leads(db: DBSession = Depends(get_db), user=Depends(require_user)):
    require_admin(user)
    leads = list(db.scalars(select(Lead).where(
        Lead.business_id == user.business_id).order_by(Lead.id)))
    return _csv_response("leads.csv",
        ["name", "contact_person", "phone", "email", "source", "services",
         "status", "next_step", "follow_up_date", "notes", "archived"],
        [[l.name, l.contact_person, l.phone, l.email, l.source,
          "; ".join(lead_services(l)), l.status, l.next_step,
          l.follow_up_date.isoformat() if l.follow_up_date else "",
          l.notes, l.archived] for l in leads])


@app.get("/api/export/content.csv")
def export_content(db: DBSession = Depends(get_db), user=Depends(require_user)):
    require_admin(user)
    items = list(db.scalars(select(ContentItem).where(
        ContentItem.business_id == user.business_id).order_by(ContentItem.id)))
    return _csv_response("content.csv",
        ["platform", "topic", "format", "status", "scheduled_at", "caption",
         "cta", "audience", "purpose", "published_url"],
        [[c.platform, c.topic, c.format, c.status,
          c.scheduled_at.isoformat() if c.scheduled_at else "", c.caption,
          c.cta, c.audience, c.purpose, c.published_url] for c in items])


@app.get("/api/export/backup.json")
def export_backup(db: DBSession = Depends(get_db), user=Depends(require_user)):
    require_admin(user)
    bid = user.business_id
    leads = list(db.scalars(select(Lead).where(Lead.business_id == bid)))
    content = list(db.scalars(select(ContentItem).where(ContentItem.business_id == bid)))
    kb = list(db.scalars(select(KnowledgeEntry).where(KnowledgeEntry.business_id == bid)))
    quotes = list(db.scalars(select(Quotation).where(Quotation.business_id == bid)))
    data = {
        "exported_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "business": {"name": user.business.name, "phone": user.business.phone,
                     "address": user.business.address,
                     "slug": getattr(user.business, "slug", "")},
        "leads": [lead_out(l, detail=True) for l in leads],
        "content": [content_out(c) for c in content],
        "knowledge_base": [kb_out(e) for e in kb],
        "quotations": [quotation_out(q) for q in quotes],
        "note": "No passwords or API keys are included in this backup.",
    }
    return Response(json.dumps(data, indent=2), media_type="application/json",
                    headers={"Content-Disposition":
                             'attachment; filename="growth-desk-backup.json"'})


@app.get("/")
def index():
    return FileResponse(WEB)
