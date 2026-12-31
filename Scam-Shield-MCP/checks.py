"""
checks.py - the scam checks, as plain Python functions.

No MCP here: server.py wraps these functions as tools. Keeping them separate makes them
easy to read and easy to test.

When a check cannot do its job it raises CheckError. The message is shown to the LLM,
so it always says what went wrong AND what to do next.
"""

import ipaddress
import re
import socket
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx

HTTP_TIMEOUT = 8          # seconds to wait for any website or registry
MAX_REDIRECTS = 6         # how many redirects expand_short_link follows
MAX_TEXT = 20_000         # longer messages are cut to this many characters
USER_AGENT = "ScamShieldMCP/1.0 (educational scam checker)"


class CheckError(Exception):
    """A check failed. The message tells the model what to do next."""


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------

# brand -> (its real domains, words a fake domain would contain)
BRANDS = {
    "SBI": (["sbi.co.in", "onlinesbi.sbi", "sbi.bank.in"], ["sbi", "onlinesbi"]),
    "HDFC Bank": (["hdfcbank.com"], ["hdfc", "hdfcbank"]),
    "ICICI Bank": (["icicibank.com"], ["icici"]),
    "Axis Bank": (["axisbank.com"], ["axisbank"]),
    "Paytm": (["paytm.com"], ["paytm"]),
    "Amazon": (["amazon.in", "amazon.com"], ["amazon", "amzn"]),
    "Flipkart": (["flipkart.com"], ["flipkart"]),
    "India Post": (["indiapost.gov.in"], ["indiapost"]),
    "Income Tax Dept": (["incometax.gov.in"], ["incometax"]),
    "UIDAI (Aadhaar)": (["uidai.gov.in"], ["uidai", "aadhaar", "aadhar"]),
    "Netflix": (["netflix.com"], ["netflix"]),
    "Microsoft": (["microsoft.com", "live.com", "outlook.com"], ["microsoft", "outlook"]),
    "Google": (["google.com", "gmail.com", "youtube.com"], ["google", "gmail"]),
    "PayPal": (["paypal.com"], ["paypal"]),
    "GitHub": (["github.com"], ["github"]),
}

# Endings where the real name sits one level deeper: example.co.in (not co.in)
TWO_PART_ENDINGS = {"co.in", "gov.in", "org.in", "net.in", "bank.in", "co.uk", "org.uk", "com.au"}

SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "rb.gy", "ow.ly", "t.ly", "shorturl.at"}

RED_FLAGS = {
    "urgency": ["urgent", "immediately", "within 24 hours", "expire", "expires", "last chance", "act now", "final notice"],
    "threat": ["blocked", "suspended", "legal action", "arrest", "penalty", "police", "deactivated", "frozen"],
    "credentials": ["otp", "password", "pin", "cvv", "kyc", "card number", "login details", "verify your account"],
    "payment": ["pay now", "processing fee", "refund", "pending payment", "upi id"],
    "too_good": ["you have won", "lottery", "prize", "cashback", "gift card", "reward"],
}

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
SENDER_RE = re.compile(r"From:\s*\"?([^\"<\n]*?)\"?\s*<?\s*([\w.+-]+@[\w-]+(?:\.[\w-]+)+)\s*>?", re.IGNORECASE)
LOOKALIKE_DIGITS = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t"})


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def clean_domain(value) -> str:
    """'https://Login.Example.co.in/x', 'a@example.com' or 'example.com' -> 'login.example.co.in'."""
    text = str(value or "").strip().lower()
    if "://" in text:
        text = urlparse(text).hostname or ""
    text = text.split("@")[-1].split("/")[0].split(":")[0].strip(".")
    try:
        text = text.encode("idna").decode("ascii")   # unicode lookalikes (аpple.com) -> punycode xn--...
    except UnicodeError:
        pass
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", text):
        raise CheckError(f"'{value}' is not a valid domain. Pass just the domain, for example 'sbi.co.in'.")
    return text


def main_domain(host: str) -> str:
    """The part someone actually registers: 'login.secure.example.co.in' -> 'example.co.in'."""
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in TWO_PART_ENDINGS:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def is_private_address(host: str) -> bool:
    """True for localhost, 127.x, 10.x, 192.168.x ... Links in a scam message must never reach these."""
    host = (host or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        return True
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, None)]
        except (OSError, UnicodeError, ValueError):
            return False   # the name does not resolve: the request will just fail as unreachable
    return any(not address.is_global for address in addresses)


def edit_distance(a: str, b: str) -> int:
    """How many single-letter changes turn a into b ('hdfcbnak' -> 'hdfcbank' = 2)."""
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, 1):
        current = [i]
        for j, char_b in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (char_a != char_b)))
        previous = current
    return previous[-1]


# ---------------------------------------------------------------------------
# Check 1: read the message (no internet)
# ---------------------------------------------------------------------------

def lookalike(host: str) -> dict:
    """Does this domain pretend to be a known brand?"""
    domain = main_domain(host)
    for brand, (official, _) in BRANDS.items():
        if domain in official:
            return {"domain": host, "verdict": "official", "brand": brand}

    if any(part.startswith("xn--") for part in host.split(".")):
        return {"domain": host, "verdict": "lookalike", "brand": None,
                "reason": "Uses letters from another alphabet that look like normal ones (punycode)."}

    name = domain.split(".")[0]
    swapped = name.translate(LOOKALIKE_DIGITS).replace("rn", "m")
    for brand, (official, words) in BRANDS.items():
        for real in (d.split(".")[0] for d in official):
            if swapped == real and name != real:
                return {"domain": host, "verdict": "lookalike", "brand": brand,
                        "reason": f"'{name}' imitates '{real}' by swapping characters."}
            if len(real) >= 5 and 0 < edit_distance(name, real) <= 2:
                return {"domain": host, "verdict": "lookalike", "brand": brand,
                        "reason": f"'{name}' is a typo of the real '{real}'."}
        if any(word in part for part in re.split(r"[.-]", host) for word in words if len(word) >= 3):
            return {"domain": host, "verdict": "lookalike", "brand": brand,
                    "reason": f"Contains the name {brand} but is not an official {brand} domain ({', '.join(official)})."}
    return {"domain": host, "verdict": "no_brand_match", "brand": None}


def analyze_message(text: str) -> dict:
    """Find the sender, links, lookalike domains and red-flag phrases in a message."""
    text = str(text or "").strip()
    if not text:
        raise CheckError("The message is empty. Ask the user to paste the full message text, then try again.")
    was_cut = len(text) > MAX_TEXT
    text = text[:MAX_TEXT]
    lower = text.lower()

    sender = None
    match = SENDER_RE.search(text)
    if match:
        name, email = match.group(1).strip(), match.group(2).lower()
        parts = re.findall(r"[a-z0-9]+", name.lower())
        parts += [a + b for a, b in zip(parts, parts[1:])]   # also join neighbours: 'india post' -> 'indiapost'
        claimed = next((b for b, (_, words) in BRANDS.items() if any(w in parts for w in words)), None)
        sender = {"name": name, "email": email, "domain": email.split("@")[1],
                  "claims_brand": claimed,
                  "address_is_official": (main_domain(email.split("@")[1]) in BRANDS[claimed][0]) if claimed else None}

    links = []
    for url in dict.fromkeys(URL_RE.findall(text)):          # dict.fromkeys = remove duplicates, keep order
        host = (urlparse(url).hostname or "").lower()
        if host:
            links.append({"url": url, "domain": main_domain(host), "is_shortener": main_domain(host) in SHORTENERS})
        if len(links) == 10:
            break

    hosts = {link["domain"] for link in links} | ({sender["domain"]} if sender else set())
    domains = []
    for host in sorted(hosts):
        try:
            domains.append(lookalike(clean_domain(host)))
        except CheckError:
            domains.append({"domain": host, "verdict": "invalid"})

    flags = {kind: [p for p in phrases if re.search(r"\b" + re.escape(p) + r"\b", lower)] for kind, phrases in RED_FLAGS.items()}
    flags = {kind: found for kind, found in flags.items() if found}
    return {
        "sender": sender,
        "links": links,
        "domains": domains,
        "red_flags": flags,
        "red_flag_count": sum(len(found) for found in flags.values()),
        "text_was_cut": was_cut,
    }


# ---------------------------------------------------------------------------
# Check 2: where does a link really go? (internet)
# ---------------------------------------------------------------------------

def expand_short_link(url: str) -> dict:
    """Follow redirects with HEAD requests only: the page itself is never downloaded or run."""
    url = str(url or "").strip()
    if not url:
        raise CheckError("'url' is empty. Pass a full link from analyze_message, e.g. 'https://bit.ly/abc'.")
    if not re.match(r"https?://", url, re.IGNORECASE):
        if re.match(r"[a-z]+:", url, re.IGNORECASE):
            raise CheckError("Only http and https links can be checked. A javascript: or data: link is a red flag by itself.")
        url = "https://" + url

    hops, current, note = [], url, "Checked with HEAD requests only. No page content was downloaded."
    with httpx.Client(follow_redirects=False, timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT}) as client:
        for _ in range(MAX_REDIRECTS):
            host = urlparse(current).hostname or ""
            if is_private_address(host):
                hops.append({"url": current, "status": "blocked"})
                note = "The link points into a private network (like 127.0.0.1), so it was not followed. That is a strong red flag."
                break
            try:
                response = client.head(current)
            except httpx.HTTPError as error:
                hops.append({"url": current, "status": "unreachable"})
                note = f"The site did not answer ({type(error).__name__}). It may be taken down. Do not retry; continue with the other checks."
                break
            hops.append({"url": current, "status": response.status_code})
            location = response.headers.get("location")
            if not (response.is_redirect and location):
                break
            current = urljoin(current, location)
        else:
            note = f"Stopped after {MAX_REDIRECTS} redirects. Very long redirect chains are a red flag."

    final_host = urlparse(current).hostname or ""
    return {"start_url": url, "final_url": current, "final_domain": main_domain(final_host),
            "redirects": len(hops) - 1, "hops": hops, "note": note}


# ---------------------------------------------------------------------------
# Check 3: how old is the domain? (internet, RDAP = the modern WHOIS)
# ---------------------------------------------------------------------------

_rdap_servers = {}   # cache: 'com' -> 'https://rdap.verisign.com/com/v1/'


def check_domain_age(domain: str) -> dict:
    domain = main_domain(clean_domain(domain))
    ending = domain.rsplit(".", 1)[-1]

    if not _rdap_servers:
        try:
            directory = httpx.get("https://data.iana.org/rdap/dns.json", timeout=HTTP_TIMEOUT).json()
        except (httpx.HTTPError, ValueError):
            raise CheckError("The registry directory (IANA) did not answer. Retry once; if it fails again, skip the age check.") from None
        for endings, urls in directory["services"]:
            for one in endings:
                _rdap_servers[one] = urls[0].rstrip("/") + "/"

    server = _rdap_servers.get(ending)
    if not server:
        raise CheckError(f"The .{ending} registry has no RDAP service, so the age of {domain} cannot be checked. "
                         "Do not retry. Continue without the domain age and say in the answer that it is unknown.")
    try:
        response = httpx.get(server + "domain/" + domain, timeout=HTTP_TIMEOUT, follow_redirects=True,
                             headers={"User-Agent": USER_AGENT, "Accept": "application/rdap+json"})
    except httpx.HTTPError as error:
        raise CheckError(f"The .{ending} registry did not answer ({type(error).__name__}). Retry once, or skip this check.") from None

    if response.status_code == 404:
        return {"domain": domain, "registered": False,
                "assessment": "NOT REGISTERED (or already taken down). No real company links to a domain that does not exist."}
    if response.status_code != 200:
        raise CheckError(f"The registry answered HTTP {response.status_code} for {domain}. Retry once, or skip this check.")

    events = response.json().get("events", [])
    created = next((e.get("eventDate") for e in events if e.get("eventAction") == "registration"), None)
    if not created:
        return {"domain": domain, "registered": True, "age_days": None,
                "assessment": "Registered, but the registry does not publish the creation date."}
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(created.replace("Z", "+00:00"))).days
    if age < 30:
        assessment = f"VERY NEW: registered {age} days ago. Scam sites are usually days or weeks old."
    elif age < 365:
        assessment = f"NEW: about {age // 30} months old. Be careful."
    else:
        assessment = f"ESTABLISHED: about {age // 365} years old."
    return {"domain": domain, "registered": True, "registered_on": created[:10], "age_days": age, "assessment": assessment}


# ---------------------------------------------------------------------------
# Check 4: turn the evidence into a score (fixed weights, not the LLM's gut feeling)
# ---------------------------------------------------------------------------

def risk_score(lookalike_brand: str = "", domain_age_days: int | None = None, unregistered_domain: bool = False,
               uses_shortener: bool = False, sender_mismatch: bool = False, red_flag_count: int = 0,
               asks_for_credentials: bool = False, all_domains_official: bool = False) -> dict:
    if domain_age_days is not None and domain_age_days < 0:
        raise CheckError("domain_age_days cannot be negative. Pass the age_days value from check_domain_age, or leave it out.")
    if red_flag_count < 0:
        raise CheckError("red_flag_count cannot be negative. Pass red_flag_count from analyze_message.")

    signals = []   # (reason, points)
    if lookalike_brand and lookalike_brand.strip().lower() not in ("none", "null"):
        signals.append((f"A domain pretends to be {lookalike_brand}", 30))
    if unregistered_domain:
        signals.append(("A link goes to a domain that is not registered", 25))
    elif domain_age_days is not None and domain_age_days < 30:
        signals.append((f"Very new domain ({domain_age_days} days old)", 25))
    elif domain_age_days is not None and domain_age_days < 365:
        signals.append((f"New domain ({domain_age_days} days old)", 10))
    if uses_shortener:
        signals.append(("A short link hides the real destination", 8))
    if sender_mismatch:
        signals.append(("Sender name claims a brand, but the address is not official", 20))
    if red_flag_count:
        signals.append((f"{red_flag_count} pressure or threat phrases", min(red_flag_count, 5) * 3))
    if asks_for_credentials:
        signals.append(("Asks for passwords, OTP, PIN or KYC details", 15))
    if all_domains_official:
        signals.append(("Sender and all links use official domains", -30))

    score = max(0, min(100, sum(points for _, points in signals)))
    level = "HIGH" if score >= 60 else "MEDIUM" if score >= 30 else "LOW"
    return {"risk_score": score, "risk_level": level,
            "breakdown": [{"reason": reason, "points": points} for reason, points in signals]}
