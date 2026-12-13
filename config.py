"""
Per-client configuration.

Everything that changes between clients (agency name, listings, payment info)
lives in two Google Sheet tabs published as CSV, so onboarding a prospect means
editing a sheet, not code.

  LISTINGS_CSV_URL  -> tab with columns: id,type,location,price_rent,price_sale,features,status,image_url,video_url,link
  SETTINGS_CSV_URL  -> tab with columns: key,value   (business_name, bot_name, payment_info)

Both are optional. If a URL is missing or the sheet is unreachable, the bot keeps
using the last good copy it loaded (or the built-in demo data on first load).
"""
import csv
import html
import io
import logging
import os
import threading
import time

import requests
from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse

from dashboard import require_auth

logger = logging.getLogger("amara.config")

LISTINGS_CSV_URL = os.getenv("LISTINGS_CSV_URL", "").strip()
SETTINGS_CSV_URL = os.getenv("SETTINGS_CSV_URL", "").strip()
CACHE_SECONDS = int(os.getenv("CONFIG_CACHE_SECONDS", "300"))
FETCH_TIMEOUT = 8

DEFAULT_SETTINGS = {
    "business_name": os.getenv("BUSINESS_NAME", "Nairobi Property Demo"),
    "bot_name": os.getenv("BOT_NAME", "Amara"),
    "payment_info": os.getenv("PAYMENT_INFO", ""),
}

DEFAULT_LISTINGS = [
    {"id": 1, "type": "2 Bedroom Apartment", "location": "Kilimani",
     "price_rent": "Ksh 85,000/month", "price_sale": None,
     "features": "DSQ, parking, backup generator, 2 mins from Yaya Centre", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1643383/pexels-photo-1643383.jpeg"},
    {"id": 2, "type": "3 Bedroom Townhouse", "location": "Syokimau",
     "price_rent": "Ksh 65,000/month", "price_sale": None,
     "features": "Gated community, borehole water, near SGR station", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1396122/pexels-photo-1396122.jpeg"},
    {"id": 3, "type": "1 Bedroom Apartment", "location": "Westlands",
     "price_rent": "Ksh 45,000/month", "price_sale": "Ksh 6.5M",
     "features": "Gym, rooftop pool, 24hr security", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1571460/pexels-photo-1571460.jpeg"},
    {"id": 4, "type": "4 Bedroom Mansion", "location": "Karen",
     "price_rent": None, "price_sale": "Ksh 45M",
     "features": "Private garden, swimming pool, 3 car garage, servant quarters", "status": "Available",
     "image_url": "https://images.pexels.com/photos/32870/pexels-photo.jpg"},
    {"id": 5, "type": "Studio Apartment", "location": "Westlands",
     "price_rent": "Ksh 25,000/month", "price_sale": None,
     "features": "Fully furnished, wifi included, rooftop access, near CBD", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1918291/pexels-photo-1918291.jpeg"},
    {"id": 6, "type": "3 Bedroom Apartment", "location": "Lavington",
     "price_rent": "Ksh 120,000/month", "price_sale": "Ksh 18M",
     "features": "Ensuite bedrooms, modern kitchen, ample parking, quiet estate", "status": "Available",
     "image_url": "https://images.pexels.com/photos/2029694/pexels-photo-2029694.jpeg"},
    {"id": 7, "type": "2 Bedroom Apartment", "location": "Ngong Road",
     "price_rent": "Ksh 55,000/month", "price_sale": None,
     "features": "Balcony, fitted kitchen, secure parking, near Junction Mall", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1457842/pexels-photo-1457842.jpeg"},
    {"id": 8, "type": "4 Bedroom Townhouse", "location": "Runda",
     "price_rent": "Ksh 180,000/month", "price_sale": "Ksh 35M",
     "features": "Gated community, swimming pool, DSQ, backup power and water", "status": "Available",
     "image_url": "https://images.pexels.com/photos/209296/pexels-photo-209296.jpeg"},
    {"id": 9, "type": "1 Bedroom Apartment", "location": "South B",
     "price_rent": "Ksh 28,000/month", "price_sale": None,
     "features": "Ground floor, small garden, secure compound, near Mater Hospital", "status": "Available",
     "image_url": "https://images.pexels.com/photos/1080721/pexels-photo-1080721.jpeg"},
    {"id": 10, "type": "5 Bedroom Villa", "location": "Kitisuru",
     "price_rent": None, "price_sale": "Ksh 65M",
     "features": "Home theatre, heated pool, smart home system, panoramic Nairobi views", "status": "Available",
     "image_url": "https://images.pexels.com/photos/53610/large-home-residential-house-architecture-53610.jpeg"},
]

_cache = {"listings": None, "settings": None, "at": 0.0}
_lock = threading.Lock()


def _fetch_csv(url: str) -> list:
    response = requests.get(url, timeout=FETCH_TIMEOUT)
    response.raise_for_status()
    text = response.content.decode("utf-8-sig")
    head = text.lstrip()[:200].lower()
    if head.startswith("<!doctype") or head.startswith("<html") or "<html" in head:
        raise ValueError(
            "This link returns a web page, not CSV. In Google Sheets use "
            "File > Share > Publish to web, pick the TAB, choose "
            "'Comma-separated values (.csv)', then copy that link (it contains 'output=csv')."
        )
    return list(csv.DictReader(io.StringIO(text)))


def _clean_row(raw: dict) -> dict:
    """Lower-cases headers and ignores stray cells beyond the header (DictReader puts those in a list under key None)."""
    row = {}
    for key, value in raw.items():
        if key is None or isinstance(value, list):
            continue
        row[(key or "").strip().lower()] = (value or "").strip()
    return row


def _parse_listings(rows: list) -> list:
    listings, seen = [], set()
    for index, raw in enumerate(rows, start=1):
        row = _clean_row(raw)
        if index == 1 and "type" not in row:
            logger.error("Listings sheet is missing a 'type' column. Columns found: %s", list(row.keys()))
        if not row.get("type") or not row.get("location"):
            continue  # skip blank or half-filled rows
        try:
            pid = int(row.get("id") or index)
        except ValueError:
            pid = index
        while pid in seen:
            pid += 1
        seen.add(pid)
        listings.append({
            "id": pid,
            "type": row["type"],
            "location": row["location"],
            "price_rent": row.get("price_rent") or None,
            "price_sale": row.get("price_sale") or None,
            "features": row.get("features", ""),
            "status": row.get("status") or "Available",
            "image_url": row.get("image_url", ""),
            "video_url": row.get("video_url", ""),
            "link": row.get("link", ""),
        })
    return listings


def _parse_settings(rows: list) -> dict:
    settings = {}
    for raw in rows:
        row = _clean_row(raw)
        if row.get("key"):
            settings[row["key"].lower()] = row.get("value", "")
    return settings


def _load(force: bool = False):
    with _lock:
        now = time.time()
        if not force and _cache["at"] and now - _cache["at"] < CACHE_SECONDS:
            return

        listings = _cache["listings"]
        settings = _cache["settings"]

        if LISTINGS_CSV_URL:
            try:
                parsed = _parse_listings(_fetch_csv(LISTINGS_CSV_URL))
                if parsed:
                    listings = parsed
                else:
                    logger.error("Listings sheet has no valid rows; keeping previous listings")
            except Exception as e:
                logger.error("Could not load listings sheet; keeping previous listings: %s", e)

        if SETTINGS_CSV_URL:
            try:
                settings = {**DEFAULT_SETTINGS, **_parse_settings(_fetch_csv(SETTINGS_CSV_URL))}
            except Exception as e:
                logger.error("Could not load settings sheet; keeping previous settings: %s", e)

        _cache["listings"] = listings or DEFAULT_LISTINGS
        _cache["settings"] = settings or dict(DEFAULT_SETTINGS)
        # Set even on failure so a broken sheet is retried every few minutes, not every message
        _cache["at"] = now


def get_listings() -> list:
    _load()
    return _cache["listings"]


def get_settings() -> dict:
    _load()
    return _cache["settings"]


# ── Manual refresh: open /dashboard/refresh after editing the sheet ──────────
router = APIRouter(prefix="/dashboard")


@router.get("/refresh", response_class=HTMLResponse)
def refresh(_: None = Depends(require_auth)):
    _load(force=True)
    listings, settings = _cache["listings"], _cache["settings"]
    return HTMLResponse(
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<body style='font-family:system-ui;padding:20px'>"
        f"<h3>Reloaded</h3><p>Business: <b>{html.escape(settings.get('business_name', ''))}</b><br>"
        f"Listings loaded: <b>{len(listings)}</b></p>"
        "<p><a href='/dashboard'>Back to dashboard</a></p></body>"
    )
