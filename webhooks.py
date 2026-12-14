import hashlib
import hmac
import json
import logging
import os

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.exc import IntegrityError

from agent import process_message
from db import SessionLocal
from messaging import send_whatsapp_message
from models import Message, ProcessedMessage, User

logger = logging.getLogger("amara.webhook")
router = APIRouter()

VERIFY_TOKEN = os.getenv("VERIFY_TOKEN", "davii_verify_token_v2")
# Meta App Dashboard -> App settings -> Basic -> App secret
APP_SECRET = os.getenv("META_APP_SECRET", "")

NON_TEXT_TYPES = {"audio", "voice", "image", "video", "document"}
NON_TEXT_REPLY = (
    "Samahani, naweza kusoma ujumbe wa maandishi tu kwa sasa. "
    "Sorry, I can only read text messages right now. Please type your message 🙏"
)


FAILED_MEDIA_REPLY = (
    "Samahani, nimeshindwa kutuma picha sasa hivi. Wakala wetu atazituma hivi karibuni. 📸\n"
    "Sorry, I couldn't send the photos just now. Our agent will share them shortly. 📸"
)


def _valid_signature(raw_body: bytes, header: str) -> bool:
    """Confirms the POST really came from Meta (HMAC-SHA256 of the raw body)."""
    if not APP_SECRET:
        logger.warning("META_APP_SECRET not set: webhook signatures are NOT being checked")
        return True
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(APP_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def _already_processed(wa_message_id: str) -> bool:
    """Returns True if we have seen this message ID before (Meta retry)."""
    db = SessionLocal()
    try:
        db.add(ProcessedMessage(wa_message_id=wa_message_id))
        db.commit()
        return False
    except IntegrityError:
        db.rollback()
        return True
    except Exception:
        db.rollback()
        logger.exception("Dedupe check failed; processing anyway")
        return False
    finally:
        db.close()


def _handle_text(phone: str, text: str):
    try:
        process_message(phone, text)
    except Exception:
        logger.exception("process_message failed for %s", phone)


def _handle_non_text(phone: str):
    try:
        send_whatsapp_message(phone, NON_TEXT_REPLY)
    except Exception:
        logger.exception("Non-text reply failed for %s", phone)


def _handle_failed_delivery(recipient: str, code, title: str, details: str, is_media: bool):
    """Meta accepted our message but could not deliver it. Record it and, for media, tell the customer."""
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.platform_user_id == recipient).first()
        if user:
            note = f"⚠️ WhatsApp could not deliver a message ({code} {title}): {details}"
            db.add(Message(user_id=user.id, role="system", content=note[:900]))
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not record delivery failure for %s", recipient)
    finally:
        db.close()

    if is_media:
        try:
            send_whatsapp_message(recipient, FAILED_MEDIA_REPLY)
        except Exception:
            logger.exception("Media-failure fallback reply failed for %s", recipient)


# -------------------------
# Webhook verification (Meta GET)
# -------------------------
@router.get("/whatsapp")
async def verify_whatsapp_webhook(request: Request):
    params = request.query_params
    if (
        params.get("hub.mode") == "subscribe"
        and params.get("hub.verify_token") == VERIFY_TOKEN
    ):
        return PlainTextResponse(params.get("hub.challenge", ""))
    raise HTTPException(status_code=403, detail="Verification failed")


# -------------------------
# Incoming WhatsApp messages (POST)
# Returns 200 immediately; the AI work happens in the background so Meta
# never times out and retries.
# -------------------------
@router.post("/whatsapp")
async def whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()

    if not _valid_signature(raw_body, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(status_code=403, detail="Invalid signature")

    try:
        payload = json.loads(raw_body)
    except ValueError:
        return {"status": "bad_json"}

    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for message in value.get("messages", []):
                wa_id = message.get("id")
                msg_type = message.get("type")
                phone = "".join(ch for ch in message.get("from", "") if ch.isdigit())

                if not wa_id or not phone:
                    continue
                if _already_processed(wa_id):
                    continue

                if msg_type == "text":
                    text = message.get("text", {}).get("body", "")
                    if text.strip():
                        background_tasks.add_task(_handle_text, phone, text)
                elif msg_type in NON_TEXT_TYPES:
                    background_tasks.add_task(_handle_non_text, phone)
                # reactions, stickers, etc. are ignored on purpose

            # Delivery reports for messages WE sent. "failed" means WhatsApp accepted the
            # request but could not deliver it (e.g. a media link that is not a direct file).
            for status in value.get("statuses", []):
                if status.get("status") != "failed":
                    continue
                status_id = status.get("id")
                recipient = "".join(ch for ch in status.get("recipient_id", "") if ch.isdigit())
                error = (status.get("errors") or [{}])[0]
                code = error.get("code")
                title = error.get("title", "")
                details = (error.get("error_data") or {}).get("details") or error.get("message", "")
                logger.error("DELIVERY FAILED to %s: code=%s title=%s details=%s",
                             recipient, code, title, details)
                if not status_id or not recipient or _already_processed(f"status:{status_id}:failed"):
                    continue
                is_media = "media" in f"{title} {details}".lower()
                background_tasks.add_task(
                    _handle_failed_delivery, recipient, code, title, details, is_media
                )

    return {"status": "ok"}
