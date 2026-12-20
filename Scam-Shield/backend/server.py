"""
Scam Shield - backend
=====================
One FastAPI file that contains everything:

  1. Five custom tools (plain Python functions) that look for scam signals
  2. A hand-written agent loop that calls Google Gemini again and again
  3. HTTP endpoints for the Chrome extension, plus two demo email pages

How one question is answered:

    user question + text/links from the web page
        -> Gemini decides: call a tool  OR  give the final answer   (strict JSON)
        -> Python runs that tool and adds the result to the conversation
        -> Gemini sees the FULL conversation again and decides the next step
        -> ... repeated at most MAX_ITERATIONS times

Run it (from this folder):
    uvicorn server:app --reload --port 8000
"""

import ipaddress
import json
import os
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# 1. Configuration
# ---------------------------------------------------------------------------

load_dotenv()  # reads backend/.env into environment variables

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

MAX_ITERATIONS = 8      # hard cap on LLM calls per question, so the loop can never run forever
MAX_JSON_RETRIES = 2    # how often we ask the LLM to fix a reply that is not valid JSON
MAX_REDIRECT_HOPS = 6   # how many redirects expand_short_link follows before giving up
HTTP_TIMEOUT = 8        # seconds to wait for any outside website or registry
USER_AGENT = "ScamShield/1.0 (educational link checker)"

DEMO_PAGES_DIR = Path(__file__).parent / "demo_pages"

# The Gemini client is only created when a key exists, so the tools can be tested without one.
gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


# ---------------------------------------------------------------------------
# 2. Reference data used by the tools
# ---------------------------------------------------------------------------

# Brands that scammers like to imitate.
# brand name -> (its real registrable domains, words a fake domain would contain)
OFFICIAL_BRANDS = {
    "SBI (State Bank of India)": (["sbi.co.in", "onlinesbi.sbi", "sbi.bank.in"], ["sbi", "onlinesbi"]),
    "HDFC Bank": (["hdfcbank.com"], ["hdfc", "hdfcbank"]),
    "ICICI Bank": (["icicibank.com"], ["icici"]),
    "Axis Bank": (["axisbank.com"], ["axisbank"]),
    "Kotak Mahindra Bank": (["kotak.com"], ["kotak"]),
    "Paytm": (["paytm.com"], ["paytm"]),
    "PhonePe": (["phonepe.com"], ["phonepe"]),
    "Amazon": (["amazon.in", "amazon.com"], ["amazon", "amzn"]),
    "Flipkart": (["flipkart.com"], ["flipkart"]),
    "India Post": (["indiapost.gov.in"], ["indiapost"]),
    "Income Tax Department": (["incometax.gov.in"], ["incometax"]),
    "UIDAI (Aadhaar)": (["uidai.gov.in"], ["uidai", "aadhaar", "aadhar"]),
    "IRCTC": (["irctc.co.in"], ["irctc"]),
    "Netflix": (["netflix.com"], ["netflix"]),
    "Microsoft": (["microsoft.com", "live.com", "outlook.com", "office.com"], ["microsoft", "office365", "outlook"]),
    "Apple": (["apple.com", "icloud.com"], ["apple", "icloud"]),
    "Google": (["google.com", "gmail.com", "youtube.com"], ["google", "gmail"]),
    "PayPal": (["paypal.com"], ["paypal"]),
    "LinkedIn": (["linkedin.com"], ["linkedin"]),
    "GitHub": (["github.com"], ["github"]),
    "FedEx": (["fedex.com"], ["fedex"]),
    "DHL": (["dhl.com"], ["dhl"]),
    "WhatsApp": (["whatsapp.com"], ["whatsapp"]),
}

# Endings where the "real" name sits one level deeper, e.g. example.co.in (not co.in).
# A production tool would use the full Public Suffix List; this short list covers common cases.
MULTI_PART_SUFFIXES = {
    "co.in", "net.in", "org.in", "gov.in", "ac.in", "edu.in", "bank.in",
    "co.uk", "org.uk", "ac.uk", "com.au", "co.jp", "com.br", "co.za", "com.sg",
}

# Link shorteners hide where a link really goes.
# 127.0.0.1 is this project's own demo shortener (see /s/{code} at the bottom of this file).
SHORTENER_DOMAINS = {
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "rb.gy", "ow.ly",
    "shorturl.at", "tiny.cc", "rebrand.ly", "t.ly", "s.id", "127.0.0.1",
}

# Phrases that scam messages use to rush, scare or tempt people.
RED_FLAG_PHRASES = {
    "urgency": ["urgent", "immediately", "within 24 hours", "today", "expire", "expires", "expiring",
                "last chance", "act now", "final notice", "suspended"],
    "threat": ["blocked", "legal action", "arrest", "penalty", "police", "disconnected", "deactivated", "frozen"],
    "credential_request": ["otp", "password", "pin", "cvv", "kyc", "customer id", "card number", "aadhaar",
                           "pan card", "login details", "verify your account"],
    "payment_request": ["pay now", "processing fee", "fee", "refund", "pending payment", "upi id"],
    "too_good_to_be_true": ["you have won", "lottery", "prize", "cashback", "gift card", "reward", "selected for"],
}

# Characters scammers swap to make a fake name look real (amaz0n -> amazon, paypa1 -> paypal).
DIGIT_LOOKALIKES = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b"})

URL_IN_TEXT = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
DOMAIN_IN_TEXT = re.compile(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", re.IGNORECASE)
EMAIL_IN_TEXT = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
INDIAN_PHONE = re.compile(r"(?:\+91[\s-]?)?\b[6-9]\d{4}[\s-]?\d{5}\b")


# ---------------------------------------------------------------------------
# 3. What the extension sends us
# ---------------------------------------------------------------------------

class PageContext(BaseModel):
    """Raw content collected from the user's current tab by popup.js. No analysis happens in the browser."""
    url: str = ""
    title: str = ""
    selected_text: str = ""                           # text the user highlighted, if any
    page_text: str = ""                               # visible text of the email or page
    links: list[dict] = Field(default_factory=list)   # [{"text": "Click here", "href": "https://..."}]
    sender_name: str = ""                             # filled in on Gmail, empty elsewhere
    sender_email: str = ""


class AnalyzeRequest(BaseModel):
    query: str
    page: PageContext


# ---------------------------------------------------------------------------
# 4. Small helpers shared by the tools
# ---------------------------------------------------------------------------

class ToolError(Exception):
    """Raised by a tool when it cannot do its job.
    The message is sent back to the LLM, so it must say what went wrong AND how to retry."""


def clean_domain(value) -> str:
    """Turn 'https://Login.Example.co.in/path', 'user@example.com' or 'example.com' into a bare host name."""
    text = str(value or "").strip().lower()
    if not text:
        raise ToolError("The domain is empty. Pass a domain such as 'example.com'.")
    if "://" in text:
        text = urlparse(text).hostname or ""
    elif "@" in text:
        text = text.split("@")[-1]
    text = text.split("/")[0].split(":")[0].strip(".")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", text):
        raise ToolError(
            f"'{value}' is not a valid domain name. Pass just the domain, for example "
            "'sbi.co.in' or 'bit.ly' (letters, digits, dots and hyphens only)."
        )
    return text


def is_ip_or_local(host: str) -> bool:
    return host == "localhost" or bool(re.fullmatch(r"[\d.]+", host))


def is_internal_address(host: str) -> bool:
    """True if a host points into this computer or the local network (localhost, 127.x, 10.x, 192.168.x, ...).
    Links in a scam message are untrusted, so expand_short_link must never send requests there.
    Host names are resolved too, so a public-looking name that points to a private address is caught."""
    host = (host or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, None)]
        except (socket.gaierror, UnicodeError, ValueError):
            return False   # does not resolve: the request will simply fail as unreachable
    return any(not address.is_global for address in addresses)


def demo_short_link_target(url: str):
    """The demo scam email links to this server's own fake short link (http://127.0.0.1:8000/s/kyc7).
    Resolve it here, without a network request, so the demo works while all other local addresses stay blocked."""
    parsed = urlparse(url)
    match = re.fullmatch(r"/s/([A-Za-z0-9]+)", parsed.path or "")
    if (parsed.hostname or "") in ("127.0.0.1", "localhost") and match:
        return DEMO_SHORT_LINKS.get(match.group(1))
    return None


def registrable_domain(host: str) -> str:
    """The part of a host name that someone actually registers:
    'login.secure.example.co.in' -> 'example.co.in',  'mail.google.com' -> 'google.com'."""
    host = host.lower().strip(".")
    if is_ip_or_local(host):
        return host
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in MULTI_PART_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def to_bool(value, name: str) -> bool:
    """Accept true/false, 'yes'/'no', 1/0 from the LLM; explain anything else."""
    if isinstance(value, bool):
        return value
    if str(value).strip().lower() in ("true", "yes", "1"):
        return True
    if str(value).strip().lower() in ("false", "no", "0", "", "none", "null"):
        return False
    raise ToolError(f"'{name}' must be true or false, but got {value!r}. Example: \"{name}\": true")


def to_int(value, name: str):
    """Accept 3, 3.0 or '3' from the LLM. None stays None (meaning 'unknown')."""
    if value is None or value == "":
        return None
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        raise ToolError(f"'{name}' must be a whole number such as 3, but got {value!r}.") from None
    if number < 0:
        raise ToolError(f"'{name}' cannot be negative (got {number}).")
    return number


def edit_distance(a: str, b: str) -> int:
    """Levenshtein distance: how many single-letter edits turn a into b ('hdfcbnak' -> 'hdfcbank' = 2)."""
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(min(previous[j] + 1,                       # delete
                               current[j - 1] + 1,                    # insert
                               previous[j - 1] + (char_a != char_b))) # replace
        previous = current
    return previous[-1]


def brand_mentioned_in(text: str):
    """Which known brand does this text (e.g. a sender's display name 'SBI Alerts') mention?"""
    words = re.findall(r"[a-z0-9]+", text.lower())
    for brand, (_, brand_words) in OFFICIAL_BRANDS.items():
        if any(word in words for word in brand_words):
            return brand
    return None


# ---------------------------------------------------------------------------
# 5. The five tools
# ---------------------------------------------------------------------------

# ---- Tool 1 ----------------------------------------------------------------

def extract_message_details(page: PageContext) -> dict:
    """Pull the facts out of the message: sender, every link (and where it really points),
    phone numbers and red-flag phrases. Pure Python, no network."""
    text = page.selected_text.strip() or page.page_text.strip()
    if not text and not page.links:
        raise ToolError(
            "The page had no readable message text. This cannot be fixed with other arguments: "
            "give a final answer asking the user to open the email, or select the message text, and run Scam Shield again."
        )

    links = collect_links(page, text)
    phrases = find_red_flag_phrases(text)
    return {
        "read_from": "text the user selected" if page.selected_text.strip() else "the page",
        "sender": find_sender(page, text),
        "links": links,
        "link_domains": sorted({link["domain"] for link in links}),
        "red_flag_phrases": phrases,
        "red_flag_phrase_count": sum(len(found) for found in phrases.values()),
        "phone_numbers": sorted(set(INDIAN_PHONE.findall(text)))[:5],
        "text_preview": text[:300],
    }


def find_sender(page: PageContext, text: str):
    """Sender from Gmail (sent by popup.js) or from a 'From: Name <email>' line in the text."""
    name, email = page.sender_name.strip(), page.sender_email.strip()
    if not email:
        match = re.search(r"From:\s*\"?([^\"<\n]*?)\"?\s*<\s*(" + EMAIL_IN_TEXT + r")\s*>", text, re.IGNORECASE)
        if match:
            name, email = match.group(1).strip(), match.group(2)
        else:
            match = re.search(r"From:\s*(" + EMAIL_IN_TEXT + ")", text, re.IGNORECASE)
            if match:
                email = match.group(1)
    if not email:
        return None

    domain = email.split("@")[-1].lower()
    claimed_brand = brand_mentioned_in(name)
    return {
        "display_name": name,
        "email": email,
        "domain": domain,
        "display_name_mentions_brand": claimed_brand,
        # None when no brand is claimed; False is a strong red flag ("SBI Alerts" <x@random-site.com>)
        "sender_domain_is_official_for_that_brand": (
            registrable_domain(domain) in OFFICIAL_BRANDS[claimed_brand][0] if claimed_brand else None
        ),
    }


def unwrap_redirect(href: str) -> str:
    """Gmail and Outlook sometimes wrap links (google.com/url?q=REAL). Return the real one."""
    parsed = urlparse(href)
    host = (parsed.hostname or "").lower()
    query = parse_qs(parsed.query)
    if host.endswith("google.com") and parsed.path == "/url" and "q" in query:
        return query["q"][0]
    if host.endswith("safelinks.protection.outlook.com") and "url" in query:
        return query["url"][0]
    return href


def collect_links(page: PageContext, text: str) -> list:
    """Links from the page's <a> tags plus plain URLs written in the text, without duplicates."""
    page_host = (urlparse(page.url).hostname or "").lower()

    candidates = [(str(link.get("text", "")), str(link.get("href", ""))) for link in page.links]
    if page.selected_text.strip():
        # The user highlighted one message: keep only the links that are inside it.
        candidates = [(shown, href) for shown, href in candidates if shown and shown in page.selected_text]
    shown_texts = {shown.strip() for shown, _ in candidates}
    # Plain-text URLs (WhatsApp, SMS) - unless that URL is just the visible text of an <a> tag we already have.
    candidates += [(url, url) for url in URL_IN_TEXT.findall(text) if url not in shown_texts]

    results, seen = [], set()
    for shown, href in candidates:
        href = unwrap_redirect(href.strip())
        if not href.lower().startswith(("http://", "https://")) or href in seen:
            continue
        host = (urlparse(href).hostname or "").lower()
        if not host or host == page_host:   # skip the website's own menu links
            continue
        seen.add(href)

        shown_domain_match = DOMAIN_IN_TEXT.search(shown)
        shown_domain = shown_domain_match.group(0).lower() if shown_domain_match else None
        results.append({
            "visible_text": shown[:120],
            "url": href,
            "domain": registrable_domain(host),
            "is_link_shortener": registrable_domain(host) in SHORTENER_DOMAINS,
            # Classic phishing trick: the text says one website, the link goes to another.
            "text_shows_different_domain": bool(shown_domain)
                                           and registrable_domain(shown_domain) != registrable_domain(host),
            "domain_shown_in_text": shown_domain,
        })
        if len(results) >= 15:
            break
    return results


def find_red_flag_phrases(text: str) -> dict:
    """Which pressure / threat / credential / payment / reward phrases appear in the text."""
    lower = text.lower()
    found = {}
    for category, phrases in RED_FLAG_PHRASES.items():
        hits = [p for p in phrases if re.search(r"\b" + re.escape(p) + r"\b", lower)]
        if hits:
            found[category] = hits
    return found


# ---- Tool 2 ----------------------------------------------------------------

def check_lookalike_domains(domains) -> dict:
    """Compare each domain with the official domains of well-known brands."""
    if isinstance(domains, str):
        domains = [domains]   # be forgiving: one domain instead of a list
    if not isinstance(domains, list) or not domains:
        raise ToolError("'domains' must be a non-empty list, e.g. {\"domains\": [\"sbi-kyc.in\", \"bit.ly\"]}.")
    if len(domains) > 10:
        raise ToolError(f"Too many domains ({len(domains)}). Send at most 10: the sender domain and the link domains.")

    results = []
    for value in domains:
        try:
            host = clean_domain(value)
        except ToolError as error:
            results.append({"domain": str(value), "error": str(error)})
            continue
        results.append({"domain": host, **lookalike_verdict(host)})
    return {"brands_checked": len(OFFICIAL_BRANDS), "results": results}


def lookalike_verdict(host: str) -> dict:
    registered = registrable_domain(host)

    # 1. Exactly an official domain (subdomains included, e.g. mail.google.com)
    for brand, (official, _) in OFFICIAL_BRANDS.items():
        if registered in official:
            return {"verdict": "official", "brand": brand,
                    "reason": f"{registered} is an official domain of {brand}."}

    # 2. Punycode: letters from other alphabets that look like Latin letters (аpple with a Cyrillic 'а')
    if any(label.startswith("xn--") for label in host.split(".")):
        return {"verdict": "lookalike", "brand": None,
                "reason": "Uses punycode (xn--): letters from another alphabet that can look identical to normal ones."}

    name = registered.split(".")[0]                                   # 'sbi-kyc-update' from 'sbi-kyc-update.in'
    swapped = name.translate(DIGIT_LOOKALIKES).replace("rn", "m").replace("-", "")
    host_words = re.split(r"[.-]", host)

    for brand, (official, brand_words) in OFFICIAL_BRANDS.items():
        for real_name in (domain.split(".")[0] for domain in official):
            # 3. Character swaps: amaz0n.in -> amazon
            if swapped == real_name and name != real_name:
                return {"verdict": "lookalike", "brand": brand,
                        "reason": f"'{name}' imitates '{real_name}' by swapping look-alike characters."}
            # 4. Typos: hdfcbnak.com -> hdfcbank
            distance = edit_distance(name, real_name)
            if len(real_name) >= 5 and 0 < distance <= 2:
                return {"verdict": "lookalike", "brand": brand,
                        "reason": f"'{name}' is only {distance} letter(s) away from the real '{real_name}'."}
        # 5. Brand name inside someone else's domain: sbi-kyc-update.in, secure-paypal-login.com
        for word in brand_words:
            if any(part == word or (len(word) >= 4 and word in part) for part in host_words):
                return {"verdict": "lookalike", "brand": brand,
                        "reason": f"Contains the brand name '{word}' but is NOT an official {brand} domain "
                                  f"(official: {', '.join(official)})."}

    if is_ip_or_local(host):
        return {"verdict": "no_brand_match", "brand": None,
                "reason": "This is an IP address, not a website name. Real companies almost never link to bare IPs "
                          "(in this demo, 127.0.0.1 is the simulated link shortener)."}
    return {"verdict": "no_brand_match", "brand": None,
            "reason": f"Does not imitate any of the {len(OFFICIAL_BRANDS)} brands on our list. That alone does not make it safe."}


# ---- Tool 3 ----------------------------------------------------------------

_rdap_servers = None   # cache: top-level domain ('com', 'in', ...) -> RDAP server URL


def rdap_server_for(tld: str):
    """IANA publishes which registry answers RDAP lookups for each ending (.com, .in, ...)."""
    global _rdap_servers
    if _rdap_servers is None:
        try:
            response = httpx.get("https://data.iana.org/rdap/dns.json", timeout=HTTP_TIMEOUT,
                                 headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise ToolError(f"Could not download the IANA registry directory ({type(error).__name__}). "
                            "Retry once; if it fails again, skip the domain-age check.") from None
        _rdap_servers = {}
        for tlds, urls in response.json()["services"]:
            for one_tld in tlds:
                _rdap_servers[one_tld.lower()] = urls[0].rstrip("/") + "/"
    return _rdap_servers.get(tld)


def check_domain_age(domain) -> dict:
    """Look up when a domain was registered, using RDAP (the free, no-key successor of WHOIS)."""
    host = clean_domain(domain)
    if is_ip_or_local(host):
        raise ToolError(f"'{host}' is an IP address, which has no registration date. A link to a bare IP is "
                        "itself a red flag. If it is a short link, call expand_short_link and check the final domain instead.")
    registered = registrable_domain(host)
    tld = registered.rsplit(".", 1)[-1]

    server = rdap_server_for(tld)
    if not server:
        raise ToolError(f"The .{tld} registry does not offer RDAP lookups, so the age of {registered} "
                        "cannot be checked. Do not retry; rely on the other checks.")
    try:
        response = httpx.get(server + "domain/" + registered, timeout=HTTP_TIMEOUT, follow_redirects=True,
                             headers={"User-Agent": USER_AGENT, "Accept": "application/rdap+json"})
    except httpx.HTTPError as error:
        raise ToolError(f"The .{tld} registry did not answer ({type(error).__name__}). "
                        "Retry once; if it fails again, skip this check.") from None

    if response.status_code == 404:
        return {"domain": registered, "registered": False,
                "assessment": "NOT REGISTERED (or already taken down). A link to it cannot belong to a real company."}
    if response.status_code != 200:
        raise ToolError(f"The registry answered HTTP {response.status_code} for {registered}. "
                        "Wait a moment and retry once, or skip this check.")

    data = response.json()
    created = next((event.get("eventDate") for event in data.get("events", [])
                    if event.get("eventAction") == "registration"), None)
    if not created:
        return {"domain": registered, "registered": True, "registration_date": None,
                "assessment": "Registered, but the registry does not publish its creation date."}

    created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
    age_days = (datetime.now(timezone.utc) - created_at).days
    if age_days < 30:
        assessment = f"VERY NEW: registered {age_days} days ago. Scam sites are usually days or weeks old."
    elif age_days < 180:
        assessment = f"NEW: about {age_days // 30} months old. Be cautious."
    elif age_days < 730:
        assessment = "Fairly new: under 2 years old."
    else:
        assessment = f"ESTABLISHED: about {age_days // 365} years old. Throwaway scam sites are rarely this old."
    return {
        "domain": registered,
        "registered": True,
        "registration_date": created_at.date().isoformat(),
        "age_days": age_days,
        "registrar": registrar_name(data),
        "assessment": assessment,
    }


def registrar_name(rdap_data: dict):
    """The registrar's name sits inside a vCard: ["fn", {}, "text", "MarkMonitor Inc."]."""
    for entity in rdap_data.get("entities", []):
        if "registrar" in entity.get("roles", []):
            for field in (entity.get("vcardArray") or [None, []])[1]:
                if field and field[0] == "fn":
                    return field[3]
    return None


# ---- Tool 4 ----------------------------------------------------------------

def expand_short_link(url) -> dict:
    """Follow a link's redirects WITHOUT opening the page: HEAD requests only read the response headers,
    so no page content is downloaded and no script runs."""
    url = str(url or "").strip()
    if not url:
        raise ToolError("'url' is empty. Pass a full link from extract_message_details, e.g. 'https://bit.ly/abc123'.")
    if url.lower().startswith(("javascript:", "data:", "file:")):
        raise ToolError("This is not a web link (javascript:/data:/file:). Such links are a red flag on their own; "
                        "do not try to expand it.")
    if not re.match(r"https?://", url, re.IGNORECASE):
        url = "https://" + url   # 'bit.ly/abc' -> 'https://bit.ly/abc'
    if not demo_short_link_target(url) and is_internal_address(urlparse(url).hostname or ""):
        raise ToolError("This link points to a local or private network address, so it is not followed "
                        "(that could reach devices inside the user's network). Do not retry; treat a link "
                        "like this in a message as suspicious and rely on the other checks.")

    hops, current, reachable, note = [], url, True, None
    with httpx.Client(follow_redirects=False, timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(MAX_REDIRECT_HOPS):
            demo_target = demo_short_link_target(current)
            if demo_target:                                   # the demo's fake short link: no request needed
                hops.append({"url": current, "status": 302})
                current = demo_target
                continue
            if is_internal_address(urlparse(current).hostname or ""):
                hops.append({"url": current, "status": "blocked"})
                reachable = False
                note = ("A redirect pointed to a local or private network address, so it was not followed. "
                        "Redirecting into a private network is a strong red flag.")
                break
            try:
                response = client.head(current)
                if response.status_code in (403, 405, 501):      # some servers refuse HEAD requests
                    with client.stream("GET", current) as streamed:
                        response = streamed                      # only the headers are read, never the body
            except httpx.HTTPError as error:
                hops.append({"url": current, "status": "unreachable", "detail": type(error).__name__})
                reachable = False
                note = "The final website could not be reached: the domain may not exist, or it was taken down."
                break

            hops.append({"url": current, "status": response.status_code})
            location = response.headers.get("location")
            if response.is_redirect and location:
                current = urljoin(current, location)   # Location can be relative ('/login')
                continue
            break
        else:
            note = f"Stopped after {MAX_REDIRECT_HOPS} redirects. Very long redirect chains are a red flag."

    final_host = (urlparse(current).hostname or "").lower()
    chain_domains = []
    for hop in hops:
        domain = registrable_domain(urlparse(hop["url"]).hostname or "")
        if domain not in chain_domains:
            chain_domains.append(domain)
    return {
        "start_url": url,
        "final_url": current,
        "final_domain": registrable_domain(final_host),
        "redirect_count": max(len(hops) - 1, 0),
        "domains_in_chain": chain_domains,
        "final_site_reachable": reachable,
        "hops": hops,
        "note": note or "Checked with HEAD requests only: no page content was downloaded or run.",
    }


# ---- Tool 5 ----------------------------------------------------------------

def calculate_risk_score(lookalike_brand="", newest_domain_age_days=None, unregistered_domain=False,
                         link_text_mismatch=False, uses_link_shortener=False, sender_domain_mismatch=False,
                         red_flag_phrase_count=0, asks_for_credentials=False, asks_for_payment=False,
                         all_domains_official=False) -> dict:
    """Turn the evidence into a 0-100 score with fixed, explainable weights,
    so the verdict is never just the LLM's gut feeling."""
    age = to_int(newest_domain_age_days, "newest_domain_age_days")
    phrase_count = to_int(red_flag_phrase_count, "red_flag_phrase_count") or 0
    brand = str(lookalike_brand or "").strip()
    if brand.lower() in ("none", "null", "false"):
        brand = ""

    signals = []   # (what was found, points, why it matters)
    if brand:
        signals.append(("Imitates a known brand", 30, f"A domain pretends to be {brand}."))
    if to_bool(unregistered_domain, "unregistered_domain"):
        signals.append(("Link goes to an unregistered domain", 25, "No real company uses a domain that doesn't exist."))
    elif age is not None and age < 30:
        signals.append(("Very new domain", 25, f"Registered only {age} days ago."))
    elif age is not None and age < 180:
        signals.append(("New domain", 12, f"Registered {age} days ago."))
    if to_bool(link_text_mismatch, "link_text_mismatch"):
        signals.append(("Link text lies about its destination", 15, "The text shows one website, the link opens another."))
    if to_bool(uses_link_shortener, "uses_link_shortener"):
        signals.append(("Hidden destination (short link)", 8, "Short links hide where they really go."))
    if to_bool(sender_domain_mismatch, "sender_domain_mismatch"):
        signals.append(("Sender address doesn't match the brand", 20, "The name says one company, the email address another."))
    if phrase_count:
        signals.append(("Pressure / threat language", min(phrase_count, 5) * 3, f"{phrase_count} red-flag phrases found."))
    if to_bool(asks_for_credentials, "asks_for_credentials"):
        signals.append(("Asks for passwords, OTP, PIN or KYC", 15, "Real banks never ask for these by email or chat."))
    if to_bool(asks_for_payment, "asks_for_payment"):
        signals.append(("Asks for money", 10, "Unexpected payment requests are a common scam."))
    if to_bool(all_domains_official, "all_domains_official"):
        signals.append(("All links and sender use official domains", -25, "Everything points to the real company's websites."))

    score = max(0, min(100, sum(points for _, points, _ in signals)))
    if score >= 60:
        level = "HIGH - likely a scam"
    elif score >= 30:
        level = "MEDIUM - suspicious, verify through an official channel"
    else:
        level = "LOW - no strong scam signals found"
    return {
        "risk_score": score,
        "risk_level": level,
        "breakdown": [{"signal": s, "points": p, "why": w} for s, p, w in signals],
        "scale": "0-29 low, 30-59 medium, 60-100 high",
    }


# ---------------------------------------------------------------------------
# 6. Tool registry: the schema the LLM sees, and which Python function to run
# ---------------------------------------------------------------------------

TOOLS = {
    "extract_message_details": {
        "function": extract_message_details,
        "uses_page": True,   # gets the page content from the server, not from the LLM
        "description": "Reads the email/message on the user's page. Call this FIRST.",
        "parameters": {},
        "returns": "sender {display_name, email, domain, display_name_mentions_brand, "
                   "sender_domain_is_official_for_that_brand}, links [{visible_text, url, domain, is_link_shortener, "
                   "text_shows_different_domain}], link_domains, red_flag_phrases, red_flag_phrase_count, phone_numbers",
    },
    "expand_short_link": {
        "function": expand_short_link,
        "description": "Safely follows a link's redirects (HEAD requests only, never opens the page) to reveal "
                       "where it really goes. Use for short links and links whose text shows a different domain.",
        "parameters": {"url": "string, required - the full link, e.g. 'https://bit.ly/abc123'"},
        "returns": "final_url, final_domain, redirect_count, domains_in_chain, final_site_reachable, hops",
    },
    "check_lookalike_domains": {
        "function": check_lookalike_domains,
        "description": "Checks whether domains imitate a well-known bank, shop or service "
                       "(brand name inside a fake domain, typos like hdfcbnak, swaps like amaz0n, punycode).",
        "parameters": {"domains": "list of strings, required, max 10 - e.g. [\"sbi-kyc.in\", \"github.com\"]"},
        "returns": "results [{domain, verdict: official | lookalike | no_brand_match, brand, reason}]",
    },
    "check_domain_age": {
        "function": check_domain_age,
        "description": "Looks up when a domain was registered (live RDAP registry lookup). "
                       "Scam domains are usually days or weeks old. Skip it for official domains.",
        "parameters": {"domain": "string, required - e.g. 'sbi-kyc-update.in'"},
        "returns": "registered (bool), registration_date, age_days, registrar, assessment",
    },
    "calculate_risk_score": {
        "function": calculate_risk_score,
        "description": "Turns the evidence you collected into a 0-100 risk score with fixed weights. "
                       "Call it once, after the other checks, right before the final answer.",
        "parameters": {
            "lookalike_brand": "string, optional - brand imitated by a lookalike domain, e.g. 'SBI'",
            "newest_domain_age_days": "integer, optional - age of the youngest non-official domain",
            "unregistered_domain": "boolean, optional - a link goes to a domain that is not registered",
            "link_text_mismatch": "boolean, optional - a link's text shows a different domain than it opens",
            "uses_link_shortener": "boolean, optional",
            "sender_domain_mismatch": "boolean, optional - sender name claims a brand but the address is not official",
            "red_flag_phrase_count": "integer, optional - from extract_message_details",
            "asks_for_credentials": "boolean, optional - asks for password, OTP, PIN, CVV or KYC details",
            "asks_for_payment": "boolean, optional",
            "all_domains_official": "boolean, optional - sender and every link use official brand domains",
        },
        "returns": "risk_score (0-100), risk_level, breakdown [{signal, points, why}]",
    },
}


def run_tool(name: str, arguments, page: PageContext) -> dict:
    """Run one tool. Never raises: problems come back as {"error": ...} for the LLM to read and fix."""
    if name not in TOOLS:
        return {"error": f"Unknown tool '{name}'. Use one of these exact names: {', '.join(TOOLS)}."}
    if not isinstance(arguments, dict):
        return {"error": "tool_arguments must be a JSON object, e.g. {\"domain\": \"example.com\"}."}

    spec = TOOLS[name]
    unknown = [key for key in arguments if key not in spec["parameters"]]
    if unknown:
        allowed = ", ".join(spec["parameters"]) or "none (send {})"
        return {"error": f"Tool '{name}' does not accept {unknown}. Allowed arguments: {allowed}."}

    try:
        if spec.get("uses_page"):
            return spec["function"](page)
        return spec["function"](**arguments)
    except ToolError as error:
        return {"error": str(error)}
    except TypeError as error:   # e.g. a required argument is missing
        return {"error": f"Wrong arguments for '{name}': {error}. Expected: {json.dumps(spec['parameters'])}"}
    except Exception as error:   # last safety net: report, don't crash the loop
        return {"error": f"'{name}' failed unexpectedly ({type(error).__name__}: {error}). "
                         "Try different arguments or continue without this check."}


# ---------------------------------------------------------------------------
# 7. The LLM: prompt, call, and robust JSON parsing
# ---------------------------------------------------------------------------

def tool_catalog() -> str:
    """The tool list exactly as the LLM sees it (no Python functions, just the schema)."""
    catalog = {name: {key: spec[key] for key in ("description", "parameters", "returns")}
               for name, spec in TOOLS.items()}
    return json.dumps(catalog, indent=2)


SYSTEM_PROMPT = f"""You are Scam Shield, a calm, careful assistant that helps ordinary people decide whether an email or message is a scam.

You work in steps. In each reply you either call ONE tool or give the final answer.
You can learn facts (who sent it, where links really go, how old a website is) ONLY by calling tools. Never guess them.

Recommended plan:
1. extract_message_details - always first.
2. expand_short_link - for links that are shorteners or whose text shows a different domain (at most 2 links).
3. check_lookalike_domains - send the sender domain and all link domains (including final domains from step 2) in ONE call.
4. check_domain_age - for the most suspicious non-official domain (at most 2 calls). Skip it for official domains.
5. calculate_risk_score - with the evidence you collected.
6. Final answer.
You have at most {MAX_ITERATIONS} replies in total, so skip checks that are not needed.

If a tool result contains "error", read it, fix your arguments and retry once, or move on without that check.

Reply with ONLY one JSON object and no markdown fences, in exactly one of these two forms:
{{"thought": "<one short sentence: what you learned and what you do next>", "tool_name": "<tool name>", "tool_arguments": {{...}}}}
{{"thought": "<one short sentence>", "answer": "<final answer>"}}

The final answer is for a non-technical person. Plain text, no markdown symbols like # or **:
- First line: VERDICT: LIKELY SCAM, SUSPICIOUS or LOOKS SAFE (risk score N/100)
- Then 2 to 4 lines starting with "- ", giving the evidence in simple words.
- Then a line "What to do:" followed by 1 or 2 practical steps (for example: don't click; contact the company using
  the number on its official website or your card; in India report fraud at cybercrime.gov.in or call 1930).
- Never promise that a message is 100% safe.

Tools:
{tool_catalog()}
"""


def build_prompt(messages: list) -> str:
    """Turn the whole message history into ONE prompt, so every LLM call sees every past step:

        User: <question + message text>
        Assistant: {"tool_name": "extract_message_details", ...}
        Tool Result: extract_message_details -> {...}
        Assistant: {"tool_name": "expand_short_link", ...}
        Tool Result: expand_short_link -> {...}
        ...
    """
    prompt = ""
    for message in messages:
        if message["role"] == "user":
            prompt += f"User: {message['content']}\n\n"
        elif message["role"] == "assistant":
            prompt += f"Assistant: {message['content']}\n\n"
        elif message["role"] == "tool":
            prompt += f"Tool Result: {message['content']}\n\n"
    return prompt


def call_llm(prompt: str) -> str:
    """One LLM call. The free tier allows only a few requests per minute, so on a rate-limit
    error (429) we wait as long as Gemini asks ("retry in 12s") and try again."""
    if gemini_client is None:
        raise RuntimeError("GEMINI_API_KEY is missing. Copy .env.example to .env and add your key "
                           "(free at https://aistudio.google.com/apikey), then restart the server.")
    for attempt in range(4):
        try:
            response = gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0,                           # same input -> same steps
                    response_mime_type="application/json",   # ask Gemini for JSON output
                ),
            )
            return response.text or ""
        except errors.ClientError as error:         # 4xx: only a rate limit is worth retrying
            if error.code != 429 or attempt == 3:
                raise
            match = re.search(r"retry in ([\d.]+)s", str(error))
            wait = min(float(match.group(1)) + 1 if match else 30, 60)
            print(f"Rate limit reached. Waiting {wait:.0f} seconds, then trying again...")
            time.sleep(wait)
        except errors.ServerError:                  # 5xx: Gemini is busy, try again shortly
            if attempt == 3:
                raise
            print("Gemini is busy. Trying again in 5 seconds...")
            time.sleep(5)


def parse_llm_json(text: str):
    """Return (decision_dict, None) or (None, error_message).
    Handles ```json fences and stray text around the JSON object."""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned)   # strip markdown fences
    if not cleaned.startswith("{"):
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end == -1:
            return None, "No JSON object found in the reply."
        cleaned = cleaned[start:end + 1]
    try:
        decision = json.loads(cleaned)
    except json.JSONDecodeError as error:
        return None, f"Invalid JSON ({error.msg} at position {error.pos})."

    if not isinstance(decision, dict):
        return None, "The reply must be a JSON object, not a list or a value."
    if "answer" in decision:
        return decision, None
    if "tool_name" in decision:
        decision.setdefault("tool_arguments", {})
        if not isinstance(decision["tool_arguments"], dict):
            return None, "tool_arguments must be a JSON object."
        return decision, None
    return None, "The JSON object must contain either \"tool_name\" (with \"tool_arguments\") or \"answer\"."


# ---------------------------------------------------------------------------
# 8. The agent loop
# ---------------------------------------------------------------------------

def run_agent(query: str, page: PageContext):
    """Generator: yields one event (a dict) per step, so the extension can draw the timeline live.

    `messages` is the agent's working memory. It grows on every iteration and the WHOLE list is
    turned into the prompt for EVERY LLM call (see build_prompt):
        user:      question + page text
        assistant: {"tool_name": ...}      <- LLM decision (iteration 1)
        tool:      {...}                   <- what Python found
        assistant: {"tool_name": ...}      <- LLM decision (iteration 2)
        tool:      {...}
        assistant: {"answer": ...}         <- done
    """
    message_text = (page.selected_text.strip() or page.page_text.strip())[:4000]
    messages = [{"role": "user", "content": (
        f"{query}\n\n"
        f"Page: {page.title} ({page.url})\n"
        f"Message text (may be shortened):\n\"\"\"\n{message_text}\n\"\"\""
    )}]
    print(f"\n{'=' * 60}\nUser: {query}\n{'=' * 60}")
    yield {"type": "start", "page_title": page.title, "model": GEMINI_MODEL, "max_iterations": MAX_ITERATIONS}

    for iteration in range(1, MAX_ITERATIONS + 1):
        print(f"\n--- Iteration {iteration} ---")

        # --- Ask the LLM what to do next, sending the FULL history ---
        try:
            response_text = call_llm(build_prompt(messages))
            print(f"LLM Response: {response_text}")
            messages.append({"role": "assistant", "content": response_text})
            decision, problem = parse_llm_json(response_text)

            # Bad JSON? Tell the LLM what was wrong and ask again (this does not use up an iteration).
            retries = 0
            while problem and retries < MAX_JSON_RETRIES:
                retries += 1
                print(f"Parse error: {problem} Asking the LLM to try again...")
                yield {"type": "retry", "iteration": iteration, "message": f"Bad JSON from the LLM: {problem} Asking again."}
                messages.append({"role": "user", "content": f"Your last reply was not usable: {problem} "
                                                            "Reply again with ONLY one JSON object in the required format."})
                response_text = call_llm(build_prompt(messages))
                print(f"LLM Response: {response_text}")
                messages.append({"role": "assistant", "content": response_text})
                decision, problem = parse_llm_json(response_text)
        except Exception as error:
            yield {"type": "error", "message": f"LLM call failed: {error}"}
            return
        if problem:
            yield {"type": "error", "message": f"The LLM kept replying with invalid JSON: {problem}"}
            return

        # Debug hook: uncomment to pause here and inspect `messages`, `decision`, `page` in a Python shell.
        # import code; code.interact(local=locals())

        # --- Final answer? Then we are done. ---
        if "answer" in decision:
            print(f"\n{'=' * 60}\nAgent Answer: {decision['answer']}\n{'=' * 60}")
            yield {"type": "answer", "iteration": iteration, "thought": decision.get("thought", ""),
                   "answer": str(decision["answer"])}
            return

        # --- Otherwise run the requested tool and add its result to the history ---
        tool_name = str(decision.get("tool_name", ""))
        arguments = decision.get("tool_arguments", {})
        print(f"Calling tool: {tool_name}({arguments})")
        result = run_tool(tool_name, arguments, page)
        print(f"Tool Result: {json.dumps(result, ensure_ascii=False)[:500]}")
        messages.append({"role": "tool", "content": f"{tool_name} -> {json.dumps(result, ensure_ascii=False)}"})

        if iteration == MAX_ITERATIONS - 1:
            messages.append({"role": "user", "content": "You have ONE reply left. Do not call another tool: "
                                                        "give your final answer now, based on the evidence so far."})

        yield {"type": "step", "iteration": iteration, "thought": decision.get("thought", ""),
               "tool_name": tool_name, "tool_arguments": arguments, "tool_result": result}

    print("\nMax iterations reached. Agent could not complete the task.")
    yield {"type": "error", "message": f"Stopped after {MAX_ITERATIONS} steps without a final answer "
                                       "(the loop limit protects against endless loops)."}


# ---------------------------------------------------------------------------
# 9. HTTP endpoints
# ---------------------------------------------------------------------------

app = FastAPI(title="Scam Shield")

# The extension calls us from a chrome-extension:// origin; allow it (this server only runs on your machine).
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
def health():
    return {"ok": True, "model": GEMINI_MODEL, "gemini_key_configured": bool(GEMINI_API_KEY),
            "tools": list(TOOLS)}


@app.post("/analyze")
def analyze(request: AnalyzeRequest):
    """Streams the agent's steps as NDJSON: one JSON object per line, sent as soon as it happens."""
    query = request.query.strip() or "Is this message a scam? Should I click the link?"

    def event_lines():
        for event in run_agent(query, request.page):
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(event_lines(), media_type="application/x-ndjson")


# --- Demo pages: fictional emails, so the demo works without a real scam in your inbox ---

@app.get("/demo/scam")
def demo_scam_email():
    return FileResponse(DEMO_PAGES_DIR / "scam_email.html")


@app.get("/demo/safe")
def demo_safe_email():
    return FileResponse(DEMO_PAGES_DIR / "safe_email.html")


# A tiny stand-in for bit.ly: the demo scam email links to http://127.0.0.1:8000/s/kyc7,
# which redirects to a fake lookalike domain. expand_short_link uncovers this.
DEMO_SHORT_LINKS = {"kyc7": "https://onlinesbi-kyc-verify.in/login?session=8f2k"}


@app.api_route("/s/{code}", methods=["GET", "HEAD"])
def demo_short_link(code: str):
    target = DEMO_SHORT_LINKS.get(code)
    if not target:
        return PlainTextResponse("Unknown short link", status_code=404)
    return RedirectResponse(target, status_code=302)
