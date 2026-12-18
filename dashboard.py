import html
import os
import re
import secrets
from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import func

from db import SessionLocal
from models import Booking, Message, User
from reset import reset_lead

router = APIRouter(prefix="/dashboard")
security = HTTPBasic()

EAT = timezone(timedelta(hours=3))  # Kenya has no daylight saving
PHOTO_RE = re.compile(r"SEND_PHOTOS:\s*(\d+)")

CSS = """
*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0;background:#f4f5f7;color:#1c1e21}
header{background:#128c7e;color:#fff;padding:14px 16px}header h1{margin:0;font-size:18px}
header a{color:#fff}main{padding:12px;max-width:1000px;margin:auto}
.stats{display:flex;gap:8px;margin-bottom:12px}
.stat{flex:1;background:#fff;border-radius:8px;padding:10px;text-align:center}
.stat b{display:block;font-size:22px}
h2{font-size:16px;margin:18px 0 6px}
.scroll{overflow-x:auto;background:#fff;border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:8px 10px;text-align:left;border-bottom:1px solid #eee;white-space:nowrap}
th{background:#fafafa;font-weight:600}a{color:#128c7e}
.chat{display:flex;flex-direction:column;gap:6px}
.bubble{max-width:82%;padding:8px 11px;border-radius:10px;font-size:14px;line-height:1.35}
.user{align-self:flex-start;background:#fff}.assistant{align-self:flex-end;background:#dcf8c6}
.note{align-self:center;background:#fff3cd;font-size:12px;max-width:92%}
.ts{display:block;font-size:11px;color:#777;margin-top:3px}
.empty{padding:14px;color:#777}
"""


def require_auth(credentials: HTTPBasicCredentials = Depends(security)):
    password = os.getenv("DASHBOARD_PASSWORD", "")
    username = os.getenv("DASHBOARD_USER", "admin")
    if not password:
        raise HTTPException(status_code=503, detail="Dashboard disabled: set DASHBOARD_PASSWORD")
    user_ok = secrets.compare_digest(credentials.username.encode(), username.encode())
    pass_ok = secrets.compare_digest(credentials.password.encode(), password.encode())
    if not (user_ok and pass_ok):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Basic"},
        )


def _e(value) -> str:
    return html.escape("" if value is None else str(value))


def _fmt(ts) -> str:
    if not ts:
        return "-"
    return ts.replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%d %b %H:%M")


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>{CSS}</style></head><body>"
        f"<header><h1>{_e(title)}</h1></header><main>{body}</main></body></html>"
    )


@router.get("", response_class=HTMLResponse)
def dashboard(_: None = Depends(require_auth)):
    db = SessionLocal()
    try:
        total_leads = db.query(func.count(User.id)).scalar() or 0
        total_bookings = db.query(func.count(Booking.id)).scalar() or 0
        total_messages = db.query(func.count(Message.id)).scalar() or 0

        bookings = (
            db.query(Booking, User)
            .join(User, Booking.user_id == User.id)
            .order_by(Booking.created_at.desc())
            .limit(50)
            .all()
        )
        users = db.query(User).order_by(User.last_seen.desc()).limit(100).all()
        counts = dict(
            db.query(Message.user_id, func.count(Message.id)).group_by(Message.user_id).all()
        )

        if bookings:
            rows = "".join(
                f"<tr><td>{_fmt(b.created_at)}</td><td>{_e(b.client_name)}</td>"
                f"<td><a href='https://wa.me/{_e(u.platform_user_id)}'>{_e(u.platform_user_id)}</a></td>"
                f"<td>{_e(b.property_interest)}</td><td>{_e(b.viewing_date)}</td>"
                f"<td>{_e(b.viewing_time)}</td></tr>"
                for b, u in bookings
            )
            bookings_html = (
                "<div class='scroll'><table><tr><th>Booked</th><th>Client</th><th>Phone</th>"
                f"<th>Area</th><th>Date</th><th>Time</th></tr>{rows}</table></div>"
            )
        else:
            bookings_html = "<div class='scroll'><div class='empty'>No bookings yet.</div></div>"

        if users:
            rows = "".join(
                f"<tr><td>{_fmt(u.last_seen)}</td><td>{_e(u.client_name) or '-'}</td>"
                f"<td><a href='https://wa.me/{_e(u.platform_user_id)}'>{_e(u.platform_user_id)}</a></td>"
                f"<td>{_e(u.intent) or '-'}</td><td>{_e(u.budget) or '-'}</td>"
                f"<td>{_e(u.bedrooms) or '-'}</td><td>{_e(u.preferred_location) or '-'}</td>"
                f"<td>{counts.get(u.id, 0)}</td>"
                f"<td><a href='/dashboard/chat/{u.id}'>View chat</a></td></tr>"
                for u in users
            )
            leads_html = (
                "<div class='scroll'><table><tr><th>Last seen</th><th>Name</th><th>Phone</th>"
                "<th>Intent</th><th>Budget</th><th>Beds</th><th>Area</th><th>Msgs</th><th></th></tr>"
                f"{rows}</table></div>"
            )
        else:
            leads_html = "<div class='scroll'><div class='empty'>No leads yet.</div></div>"

        body = (
            "<div class='stats'>"
            f"<div class='stat'><b>{total_leads}</b>Leads</div>"
            f"<div class='stat'><b>{total_bookings}</b>Bookings</div>"
            f"<div class='stat'><b>{total_messages}</b>Messages</div></div>"
            f"<h2>Viewings booked</h2>{bookings_html}"
            f"<h2>Leads (latest first, Nairobi time)</h2>{leads_html}"
        )
        return _page("Amara · Prestige Realty", body)
    finally:
        db.close()


@router.get("/chat/{user_id}", response_class=HTMLResponse)
def chat(user_id: int, _: None = Depends(require_auth)):
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="Lead not found")

        messages = (
            db.query(Message)
            .filter(Message.user_id == user_id)
            .order_by(Message.timestamp.asc(), Message.id.asc())
            .limit(500)
            .all()
        )

        bubbles = []
        for m in messages:
            photo = PHOTO_RE.search(m.content or "")
            text = f"📸 Media requested (listing #{photo.group(1)})" if photo else _e(m.content)
            text = text.replace("\n", "<br>")
            who = {"user": "user", "system": "note"}.get(m.role, "assistant")
            bubbles.append(
                f"<div class='bubble {who}'>{text}<span class='ts'>{_fmt(m.timestamp)}</span></div>"
            )

        details = (
            f"<div class='stat' style='text-align:left;margin-bottom:12px'>"
            f"<b style='font-size:16px'>{_e(user.client_name) or 'Unknown client'}</b>"
            f"<a href='https://wa.me/{_e(user.platform_user_id)}'>{_e(user.platform_user_id)}</a><br>"
            f"Wants to {_e(user.intent) or '?'} · Budget {_e(user.budget) or '?'} · "
            f"{_e(user.bedrooms) or '?'} bed · {_e(user.preferred_location) or '?'}</div>"
        )
        reset_form = (
            f"<form method='post' action='/dashboard/reset/{user.id}' "
            """onsubmit="return confirm('Delete this lead, all its messages and bookings?')">"""
            "<button style='margin:0 0 12px;padding:8px 12px;border:0;border-radius:6px;"
            "background:#d93025;color:#fff'>Delete this lead's data</button></form>"
        )
        body = (
            "<p><a href='/dashboard'>← Back</a></p>"
            f"{details}{reset_form}<div class='chat'>{''.join(bubbles) or '<div class=empty>No messages.</div>'}</div>"
        )
        return _page("Conversation", body)
    finally:
        db.close()


@router.post("/reset/{user_id}")
def reset(user_id: int, _: None = Depends(require_auth)):
    db = SessionLocal()
    try:
        reset_lead(db, user_id)
    finally:
        db.close()
    return RedirectResponse(url="/dashboard", status_code=303)
