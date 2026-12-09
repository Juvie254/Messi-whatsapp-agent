# entity_extractor.py - Real Estate Version (v2: strict patterns, fewer false positives)
import re

NAIROBI_AREAS = [
    "kilimani", "westlands", "lavington", "karen", "runda", "kitisuru",
    "kileleshwa", "parklands", "syokimau", "ruiru", "kasarani", "eastleigh",
    "south b", "south c", "langata", "ngong", "kitengela", "rongai",
    "embakasi", "donholm", "umoja", "buruburu", "juja", "athi river",
    "thika road", "kiambu road", "waiyaki way", "mombasa road", "cbd",
]

# ── Intent ──────────────────────────────────────────────────────────────
BUY_RE = re.compile(r"\b(buy|buying|purchase|purchasing|for sale|nunua|kununua|ninunue)\b")
RENT_RE = re.compile(
    r"\b(rent|renting|rental|rentals|lease|leasing|to let|kukodi|kodi|"
    r"kupanga nyumba|nipange nyumba)\b"
)

# ── Bedrooms ────────────────────────────────────────────────────────────
WORD_NUMS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5"}
BEDROOM_RE = re.compile(r"\b(\d{1,2}|one|two|three|four|five)[\s-]*(?:bed(?:room)?s?|br)\b")
SW_BEDROOM_RE = re.compile(r"\bvyumba\s*(?:vya\s*kulala\s*)?(\d{1,2})\b")

# ── Budget ──────────────────────────────────────────────────────────────
UNIT_MULT = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mil": 1_000_000, "million": 1_000_000}
BUDGET_PATTERNS = [
    # ksh 85000 / kes 85k / ksh. 2m
    re.compile(r"\b(?:ksh|kshs|kes)\.?\s*(\d+(?:\.\d+)?)\s*(k|m|mil|million|thousand)?\b"),
    # 85k / 2m / 6.5 million
    re.compile(r"\b(\d+(?:\.\d+)?)\s*(k|m|mil|million|thousand)\b"),
    # plain 85000 (5-9 digits only, so phone numbers and years never match)
    re.compile(r"\b(\d{5,9})\b"),
]
MIN_BUDGET = 5_000
MAX_BUDGET = 2_000_000_000

# ── Viewing date ────────────────────────────────────────────────────────
DAY_WORDS = {
    "today": "today", "leo": "today",
    "tomorrow": "tomorrow", "kesho": "tomorrow",
    "monday": "monday", "jumatatu": "monday",
    "tuesday": "tuesday", "jumanne": "tuesday",
    "wednesday": "wednesday", "jumatano": "wednesday",
    "thursday": "thursday", "alhamisi": "thursday",
    "friday": "friday", "ijumaa": "friday",
    "saturday": "saturday", "jumamosi": "saturday",
    "sunday": "sunday", "jumapili": "sunday",
    "weekend": "weekend", "wikendi": "weekend",
}
DAY_RE = re.compile(r"\b(" + "|".join(DAY_WORDS) + r")\b")
MONTHS = (
    r"january|february|march|april|may|june|july|august|september|october|"
    r"november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec"
)
DATE_DM_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + MONTHS + r")\b")
DATE_MD_RE = re.compile(r"\b(" + MONTHS + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b")

# ── Viewing time ────────────────────────────────────────────────────────
TIME_COLON_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*(am|pm)?\b")
TIME_AMPM_RE = re.compile(r"\b(1[0-2]|0?[1-9])\s*(am|pm)\b")
TIME_AT_RE = re.compile(
    r"\b(at|saa|around)\s+(1[0-2]|0?[1-9])\b"
    r"(?:\s+(asubuhi|mchana|jioni|usiku))?"
    r"(?!\s*(?:k\b|m\b|million|bed|br\b|\d|:))"
)

# ── Name ────────────────────────────────────────────────────────────────
NAME_STOPWORDS = {
    "looking", "interested", "searching", "trying", "just", "here", "not", "a", "an",
    "the", "in", "from", "at", "still", "also", "very", "so", "new", "wondering",
    "planning", "hoping", "thinking", "going", "coming", "ready", "available", "free",
    "okay", "ok", "fine", "good", "great", "sorry", "sure", "back", "on", "for", "with",
    "to", "into", "kenyan", "nairobi", "buying", "renting", "after", "wanting", "needing",
    "irrelevant", "important", "unimportant", "optional", "needed", "necessary", "required",
    "private", "secret", "confidential", "none", "nothing", "anonymous", "guest", "name",
    "jina", "mimi", "me", "why", "what", "how", "when", "where", "who", "yes", "no",
    "yeah", "yep", "nope", "thanks", "thank", "please", "hello", "hi", "hey", "habari",
    "ndiyo", "hapana", "sawa", "asante", "later", "skip", "now", "its", "it", "is",
    "kesho", "leo", "tomorrow", "today",
}
NAME_EXPLICIT_RE = re.compile(
    r"\b(?:my name is|my name's|name is|name's|call me|naitwa|jina langu ni|jina ni)"
    r"\s+([a-zA-Z]{2,20})\b",
    re.IGNORECASE,
)
# "I'm David" -> only when the name is capitalised, so "i'm looking" is ignored
NAME_LOOSE_RE = re.compile(r"\b(?i:i am|i['’`]?m|this is)\s+([A-Z][a-z]{1,19})\b")


# Used only when the bot has just asked for the name: accepts "David", "It's David",
# "David Kamau", "Mimi ni David" (the whole message must be that short)
NAME_REPLY_RE = re.compile(
    r"^\s*(?:it['’`]?s|it is|mimi ni|ni|i am|i['’`]?m)?\s*([A-Za-z]{2,20})"
    r"(?:\s+[A-Za-z]{2,20})?\s*[.!]?\s*$",
    re.IGNORECASE,
)


def _extract_reply_name(text: str):
    m = NAME_REPLY_RE.match(text)
    if not m:
        return None
    name = m.group(1)
    if name.lower() in NAME_STOPWORDS:
        return None
    return name.title()


def _extract_budget(t: str):
    t = t.replace(",", "")
    amounts = []
    for pattern in BUDGET_PATTERNS:
        for m in pattern.finditer(t):
            num = float(m.group(1))
            unit = m.group(2) if (m.lastindex or 0) >= 2 else None
            amount = int(num * UNIT_MULT.get(unit or "", 1))
            if MIN_BUDGET <= amount <= MAX_BUDGET:
                amounts.append(amount)
    # For ranges like "50k to 80k" keep the upper bound (it is what filters listings)
    return max(amounts) if amounts else None


def _extract_time(t: str):
    m = TIME_COLON_RE.search(t)
    if m:
        return f"{int(m.group(1))}:{m.group(2)}{m.group(3) or ''}"
    m = TIME_AMPM_RE.search(t)
    if m:
        return f"{int(m.group(1))}{m.group(2)}"
    m = TIME_AT_RE.search(t)
    if m:
        hour = int(m.group(2))
        if m.group(1) == "saa":
            # Swahili clock is offset from English (saa 3 asubuhi = 9am), so keep it
            # raw and let the agent confirm instead of guessing.
            return f"saa {hour}" + (f" {m.group(3)}" if m.group(3) else "")
        return str(hour) + (f" {m.group(3)}" if m.group(3) else "")
    return None


def _extract_date(t: str):
    m = DATE_DM_RE.search(t)
    if m:
        return f"{int(m.group(1))} {m.group(2)[:3]}"
    m = DATE_MD_RE.search(t)
    if m:
        return f"{int(m.group(2))} {m.group(1)[:3]}"
    m = DAY_RE.search(t)
    if m:
        return DAY_WORDS[m.group(1)]
    return None


def _extract_name(text: str):
    m = NAME_EXPLICIT_RE.search(text) or NAME_LOOSE_RE.search(text)
    if not m:
        return None
    name = m.group(1)
    if name.lower() in NAME_STOPWORDS:
        return None
    return name.title()


def _extract_location(t: str, name: str = None):
    best = None
    for area in NAIROBI_AREAS:
        if name and area == name.lower():
            continue  # "my name is Karen" is not the Karen estate
        m = re.search(r"\b" + re.escape(area) + r"\b", t)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), area)
    if not best:
        return None
    return "CBD" if best[1] == "cbd" else best[1].title()


def extract_entities(user, text: str, expecting_name: bool = False):
    """Fill qualification fields on `user` from one message. Only overwrites on a clear match."""
    if not text:
        return
    t = text.lower()

    # Intent: if both words appear ("rent or buy?") it is unclear, so change nothing
    wants_buy = bool(BUY_RE.search(t))
    wants_rent = bool(RENT_RE.search(t))
    if wants_buy and not wants_rent:
        user.intent = "buy"
    elif wants_rent and not wants_buy:
        user.intent = "rent"

    # Bedrooms
    m = BEDROOM_RE.search(t)
    if m:
        user.bedrooms = WORD_NUMS.get(m.group(1), m.group(1))
    else:
        m = SW_BEDROOM_RE.search(t)
        if m:
            user.bedrooms = m.group(1)
        elif "bedsit" in t:
            user.bedrooms = "bedsitter"
        elif re.search(r"\bstudio\b", t):
            user.bedrooms = "studio"

    # Budget
    budget = _extract_budget(t)
    if budget:
        user.budget = str(budget)

    # Name (before location so a name like "Karen" is not read as the estate)
    name = _extract_name(text) or (_extract_reply_name(text) if expecting_name else None)
    if name:
        user.client_name = name

    # Location
    location = _extract_location(t, name or user.client_name)
    if location:
        user.preferred_location = location

    # Viewing date and time
    viewing_date = _extract_date(t)
    if viewing_date:
        user.viewing_date = viewing_date
    viewing_time = _extract_time(t)
    if viewing_time:
        user.viewing_time = viewing_time
