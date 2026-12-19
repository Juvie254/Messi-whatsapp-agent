import logging
import os
import re
import time
from datetime import datetime, timedelta

from config import get_listings
from context_builder import build_system_prompt
from entity_extractor import extract_entities
from llm import call_llm
from memory import get_or_create_user
from messaging import (
    send_whatsapp_image,
    send_whatsapp_message,
    send_whatsapp_template,
    send_whatsapp_video,
)
from models import Booking, Message
from reset import reset_by_phone

logger = logging.getLogger("amara.agent")

# Move these to Render environment variables
BUSINESS_OWNER_PHONE = os.getenv("BUSINESS_OWNER_PHONE", "254141625276")
OWNER_TEMPLATE_NAME = os.getenv("OWNER_TEMPLATE_NAME", "new_viewing_booking")

SWAHILI_WORDS = {
    "habari", "nataka", "nyumba", "sawa", "nzuri", "karibu",
    "kupanga", "kuona", "hiyo", "nina", "naeza", "lakini",
    "unapatikana", "ungependa", "nione", "niambie", "natafuta",
    "bei", "lini", "wapi", "vipi", "ndiyo", "hapana", "asante",
    "tafadhali", "samahani", "nimepata", "ninataka", "sijui",
    "hebu", "safi", "poa", "mambo", "leo", "kesho", "wiki",
}

# Phones allowed to wipe their own chat by texting /reset (digits with country code, comma-separated)
RESET_NUMBERS = {
    "".join(ch for ch in n if ch.isdigit())
    for n in os.getenv("RESET_NUMBERS", "").split(",")
    if n.strip()
}
RESET_COMMANDS = {"/reset", "reset demo"}

# image_url cells may hold several links separated by | (or new lines); send at most this many
MAX_PHOTOS = 5
IMAGE_SPLIT_RE = re.compile(r"[|\n]+")

PHOTO_RE = re.compile(r"SEND_PHOTOS:\s*(\d+)")
# The bot's own confirmation wording (see the prompt). If it says this, a booking exists.
BOOKING_CONFIRM_RE = re.compile(
    r"viewing\s+(?:is\s+|has\s+been\s+)?(?:booked|confirmed|scheduled)|utembeleo umewekwa",
    re.IGNORECASE,
)

REFUSAL_PHRASES = [
    "name is not important", "don't need my name",
    "why do you need", "is name important",
    "jina si muhimu", "usiniulize jina",
    "jina haihusiki", "si lazima jina",
    "name not a must", "not a must", "name not important", "name not necessary",
    "name is not necessary", "no need for my name", "no need for a name",
    "rather not say", "rather not give my name",
]


def detect_language(text: str) -> str:
    # Whole-word matching, so "being" no longer counts as Swahili "bei"
    words = re.findall(r"[a-z']+", text.lower())
    return "swahili" if any(w in SWAHILI_WORDS for w in words) else "english"


def booking_ready(user) -> bool:
    return bool(user.viewing_date and user.viewing_time and user.client_name)


def create_booking(db, user):
    booking = Booking(
        user_id=user.id,
        client_name=user.client_name,
        property_interest=user.preferred_location,
        viewing_date=user.viewing_date or "see chat",
        viewing_time=user.viewing_time or "see chat",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    user.viewing_date = None
    user.viewing_time = None
    db.commit()
    return booking


def recent_booking_exists(db, user_id: int, minutes: int = 10) -> bool:
    """Stops the same viewing being recorded twice when both triggers fire."""
    since = datetime.utcnow() - timedelta(minutes=minutes)
    return (
        db.query(Booking)
        .filter(Booking.user_id == user_id, Booking.created_at >= since)
        .first()
        is not None
    )


def notify_owner(booking, user):
    """
    Never raises: a failed alert must not break the customer's chat.
    The booking is already saved and visible on /dashboard either way.
    """
    params = [
        booking.client_name or "Unknown",
        user.platform_user_id,
        booking.property_interest or "Not specified",
        booking.viewing_date or "-",
        booking.viewing_time or "-",
    ]
    try:
        send_whatsapp_template(BUSINESS_OWNER_PHONE, OWNER_TEMPLATE_NAME, params)
        return
    except Exception as e:
        logger.error("Owner template alert failed (is '%s' approved?): %s", OWNER_TEMPLATE_NAME, e)

    try:
        send_whatsapp_message(
            BUSINESS_OWNER_PHONE,
            "🏠 New Viewing Booked!\n"
            f"Client: {params[0]}\nPhone: {params[1]}\n"
            f"Location Interest: {params[2]}\nDate: {params[3]}\nTime: {params[4]}",
        )
    except Exception as e:
        logger.error("Owner plain-text fallback failed too. Booking %s is saved: %s", booking.id, e)


def _send_photos(phone: str, property_id: int, lang: str):
    """Sends whatever media the listing has: photo, video, and/or a link (e.g. an Instagram post)."""
    fallback = (
        "Nitakutumia picha hivi karibuni kutoka kwa wakala wetu! 📸"
        if lang == "swahili"
        else "I'll get those photos from our agent shortly! 📸"
    )
    matched = next((p for p in get_listings() if p["id"] == property_id), None)
    if not matched:
        send_whatsapp_message(phone, fallback)
        return

    price = matched.get("price_rent") or matched.get("price_sale") or ""
    caption = f"{matched['type']} – {matched['location']}\n{price}".strip()
    sent_any = False

    images = [u.strip() for u in IMAGE_SPLIT_RE.split(matched.get("image_url") or "") if u.strip()]
    for index, image_url in enumerate(images[:MAX_PHOTOS]):
        try:
            # Caption only on the first photo so the chat is not repeated text
            send_whatsapp_image(phone, image_url, caption if index == 0 else "")
            sent_any = True
        except Exception as e:
            logger.error("Image %s send failed for property %s: %s", index + 1, property_id, e)
        if index < min(len(images), MAX_PHOTOS) - 1:
            time.sleep(0.4)  # keeps the photos arriving in order

    if matched.get("video_url"):
        try:
            send_whatsapp_video(phone, matched["video_url"], caption)
            sent_any = True
        except Exception as e:
            logger.error("Video send failed for property %s: %s", property_id, e)

    if matched.get("link"):
        try:
            send_whatsapp_message(phone, f"{caption}\n{matched['link']}")
            sent_any = True
        except Exception as e:
            logger.error("Link send failed for property %s: %s", property_id, e)

    if not sent_any:
        send_whatsapp_message(phone, fallback)


def process_message(phone: str, text: str):
    # Demo helper: wipe this phone's chat so a screen recording starts clean
    if text.strip().lower() in RESET_COMMANDS and phone in RESET_NUMBERS:
        reset_by_phone(phone)
        try:
            send_whatsapp_message(phone, "✅ Demo chat cleared. Send a new message to start fresh.")
        except Exception:
            logger.exception("Reset confirmation failed for %s", phone)
        return

    user, db = get_or_create_user("whatsapp", phone)

    try:
        user.last_seen = datetime.utcnow()

        # 1. Did the bot just ask for a name? Then a short reply like "David" IS the name.
        last_assistant = (
            db.query(Message)
            .filter(Message.user_id == user.id, Message.role == "assistant")
            .order_by(Message.timestamp.desc(), Message.id.desc())
            .first()
        )
        asked_for_name = bool(
            last_assistant and re.search(r"\b(name|jina)\b", (last_assistant.content or "").lower())
        )

        # Save the customer's message and extract facts from it
        db.add(Message(user_id=user.id, role="user", content=text))
        extract_entities(user, text, expecting_name=asked_for_name)
        db.commit()

        # 2. Conversation state
        is_returning = (
            db.query(Message)
            .filter(Message.user_id == user.id, Message.role == "assistant")
            .count() > 0
        )
        name_already_given = bool(user.client_name)

        recent = (
            db.query(Message)
            .filter(Message.user_id == user.id)
            .order_by(Message.timestamp.desc(), Message.id.desc())
            .limit(10)
            .all()
        )
        recent.reverse()

        name_refused = any(
            m.role == "user" and any(p in m.content.lower() for p in REFUSAL_PHRASES)
            for m in recent
        )
        detected_lang = detect_language(text)

        # 3. Build prompt and call the model
        system_prompt = build_system_prompt(
            user,
            is_returning,
            name_already_given=name_already_given,
            name_refused=name_refused,
            detected_lang=detected_lang,
        )
        messages = [{"role": "system", "content": system_prompt}]
        messages += [
            {"role": m.role, "content": m.content}
            for m in recent
            if m.role in ("user", "assistant")
        ]
        reply = call_llm(messages)

        # 4. Save and send the reply
        db.add(Message(user_id=user.id, role="assistant", content=reply))
        db.commit()

        try:
            photo = PHOTO_RE.search(reply)
            if photo:
                _send_photos(phone, int(photo.group(1)), detected_lang)
            else:
                send_whatsapp_message(phone, reply)
        except Exception:
            logger.exception("Failed to send reply to %s", phone)

        # 5. Booking detection: all details captured, OR the bot confirmed a viewing
        confirmed = bool(BOOKING_CONFIRM_RE.search(reply)) and not PHOTO_RE.search(reply)
        if (booking_ready(user) or confirmed) and not recent_booking_exists(db, user.id):
            booking = create_booking(db, user)
            notify_owner(booking, user)

    except Exception:
        db.rollback()
        raise

    finally:
        db.close()
