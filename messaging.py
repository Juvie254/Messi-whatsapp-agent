import logging
import os
import re

import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("amara.messaging")

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
# Check Meta's docs for the current Graph API version and override via env if needed
API_VERSION = os.getenv("WHATSAPP_API_VERSION", "v23.0")
TEMPLATE_LANG = os.getenv("OWNER_TEMPLATE_LANG", "en")
REQUEST_TIMEOUT = 15

logger.info("WhatsApp token set: %s | phone number id set: %s",
            bool(WHATSAPP_TOKEN), bool(PHONE_NUMBER_ID))


def _post(payload: dict) -> dict:
    url = f"https://graph.facebook.com/{API_VERSION}/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    response = requests.post(url, json=payload, headers=headers, timeout=REQUEST_TIMEOUT)
    if not response.ok:
        # Meta's error body says exactly what went wrong (24h window, bad template, etc.)
        logger.error("WhatsApp API error %s: %s", response.status_code, response.text[:500])
    response.raise_for_status()
    return response.json()


def send_whatsapp_message(phone: str, text: str):
    """Free-form text. Only works inside the 24h window after the person messaged us."""
    return _post({
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "text",
        "text": {"body": text},
    })


def send_whatsapp_image(phone: str, image_url: str, caption: str = ""):
    return _post({
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "image",
        "image": {"link": image_url, "caption": caption},
    })


def send_whatsapp_video(phone: str, video_url: str, caption: str = ""):
    """video_url must be a public direct link to an .mp4 (H.264/AAC), 16 MB or smaller."""
    return _post({
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "video",
        "video": {"link": video_url, "caption": caption},
    })


def _clean_param(value) -> str:
    """Template params cannot contain newlines/tabs or long runs of spaces."""
    text = re.sub(r"\s+", " ", str(value if value is not None else "")).strip()
    return (text or "-")[:900]


def send_whatsapp_template(phone: str, template_name: str, params: list, language: str = None):
    """
    Pre-approved template message. Works at ANY time (no 24h window),
    which is what we need to alert the business owner.
    `params` fill {{1}}, {{2}}, ... in the template body, in order.
    """
    components = []
    if params:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": _clean_param(p)} for p in params],
        })
    return _post({
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language or TEMPLATE_LANG},
            "components": components,
        },
    })
