#!/usr/bin/env python3
"""
Mail Popup - a small window that shows your important unread emails
when you log in to your computer (or whenever you open it).

    python mail_popup.py --setup              first-time setup
    python mail_popup.py                      check mail and show the popup
    python mail_popup.py --demo               preview the popup with sample emails
    python mail_popup.py --list               print every recent email with its score
    python mail_popup.py --install-startup    show the popup each time you log in
    python mail_popup.py --uninstall-startup  stop showing it at login

Works with any provider that allows IMAP sign-in with an app password:
Gmail (personal accounts), iCloud, Yahoo, AOL, Fastmail, Zoho, and most
work, school and internet-provider mailboxes. Nothing is ever deleted or
marked as read: the mailbox is opened read-only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import email
import email.utils
import getpass
import html
import imaplib
import json
import logging
import logging.handlers
import os
import queue
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from pathlib import Path

APP_NAME = "Mail Popup"
KEYRING_SERVICE = "mail-popup"
HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"
LOG_PATH = HERE / "mail_popup.log"

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_LINUX = not (IS_WIN or IS_MAC)

MAX_SCAN = 150  # never look at more than this many recent emails per check

log = logging.getLogger("mail_popup")

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

DEFAULT_CONFIG = {
    "email": "",
    "imap_server": "",
    "imap_port": 993,
    "folder": "INBOX",
    "days_back": 3,
    "only_unread": True,
    "min_score": 3,
    "max_shown": 5,
    "vip_senders": [],
    "muted_senders": [],
    "my_other_addresses": [],
    "urgent_keywords": [
        "urgent", "asap", "action required", "action needed", "response needed",
        "please respond", "time sensitive", "deadline", "due today", "due tomorrow",
        "overdue", "final notice", "past due", "invoice", "payment due",
        "interview", "offer letter", "contract", "please sign", "signature needed", "approval needed",
        "security alert", "important",
    ],
    "webmail_url": "",
    "position": "auto",
    "theme": "dark",
    "show_when_empty": True,
    "auto_close_seconds": 0,
    "empty_close_seconds": 6,
    "startup_delay_seconds": 0,
}

PROVIDERS = {
    "gmail": {
        "name": "Gmail",
        "domains": ["gmail.com", "googlemail.com"],
        "server": "imap.gmail.com",
        "webmail": "https://mail.google.com/mail/u/{email}/#inbox",
        "help": (
            "Gmail needs an app password (your normal password won't work):\n"
            "  1. Turn on 2-Step Verification: https://myaccount.google.com/signinoptions/twosv\n"
            "  2. Create an app password:      https://myaccount.google.com/apppasswords\n"
            "     (name it 'Mail Popup' and copy the 16-letter code)\n"
            "  Note: Google Workspace (work/school) accounts may not allow app passwords."
        ),
    },
    "icloud": {
        "name": "iCloud Mail",
        "domains": ["icloud.com", "me.com", "mac.com"],
        "server": "imap.mail.me.com",
        "webmail": "https://www.icloud.com/mail",
        "help": (
            "iCloud needs an app-specific password:\n"
            "  1. Sign in at https://account.apple.com\n"
            "  2. Sign-In and Security > App-Specific Passwords > create one called 'Mail Popup'"
        ),
    },
    "yahoo": {
        "name": "Yahoo Mail",
        "domains": ["yahoo.com", "yahoo.co.uk", "yahoo.com.au", "yahoo.ca",
                    "yahoo.co.in", "ymail.com", "rocketmail.com"],
        "server": "imap.mail.yahoo.com",
        "webmail": "https://mail.yahoo.com",
        "help": (
            "Yahoo needs an app password:\n"
            "  Go to https://login.yahoo.com/account/security > Generate app password"
        ),
    },
    "aol": {
        "name": "AOL Mail",
        "domains": ["aol.com"],
        "server": "imap.aol.com",
        "webmail": "https://mail.aol.com",
        "help": "AOL needs an app password: https://login.aol.com/account/security > Generate app password",
    },
    "fastmail": {
        "name": "Fastmail",
        "domains": ["fastmail.com", "fastmail.fm"],
        "server": "imap.fastmail.com",
        "webmail": "https://app.fastmail.com",
        "help": "Fastmail needs an app password: Settings > Privacy & Security > Manage app passwords",
    },
    "zoho": {
        "name": "Zoho Mail",
        "domains": ["zoho.com", "zohomail.com"],
        "server": "imap.zoho.com",
        "webmail": "https://mail.zoho.com",
        "help": "Zoho: turn on IMAP in Settings, and create an app password if you use two-factor sign-in.",
    },
}

OUTLOOK_DOMAINS = {
    "outlook.com", "hotmail.com", "live.com", "msn.com", "passport.com",
    "outlook.com.au", "hotmail.com.au", "live.com.au", "hotmail.co.uk", "live.co.uk",
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def save_config(cfg: dict) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)


def detect_provider(address: str):
    domain = address.rsplit("@", 1)[-1].strip().lower()
    for key, prov in PROVIDERS.items():
        if domain in prov["domains"]:
            return key, prov
    return None, None


def is_gmail_cfg(cfg: dict) -> bool:
    return "gmail" in cfg.get("imap_server", "").lower() or "google" in cfg.get("imap_server", "").lower()


def inbox_url(cfg: dict) -> str:
    if cfg.get("webmail_url"):
        return cfg["webmail_url"]
    _, prov = detect_provider(cfg.get("email", ""))
    if is_gmail_cfg(cfg):
        prov = PROVIDERS["gmail"]
    if prov:
        return prov["webmail"].format(email=urllib.parse.quote(cfg.get("email", ""), safe="@"))
    return ""


# --------------------------------------------------------------------------
# Password storage (system keychain when available)
# --------------------------------------------------------------------------

def get_password(cfg: dict) -> str | None:
    try:
        import keyring
        pw = keyring.get_password(KEYRING_SERVICE, cfg.get("email", ""))
        if pw:
            return pw
    except Exception as e:  # keyring missing or no backend
        log.info("keyring unavailable: %s", e)
    return cfg.get("password") or None


def store_password(cfg: dict, pw: str) -> str | None:
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, cfg["email"], pw)
        if keyring.get_password(KEYRING_SERVICE, cfg["email"]) == pw:
            cfg.pop("password", None)
            return "your system's password store"
    except Exception as e:
        log.info("keyring store failed: %s", e)
    print("\nCouldn't use your system's password store.")
    print("(Installing it usually fixes this:  python -m pip install keyring)")
    if yes_no("Save the app password in config.json in this folder instead?", True):
        cfg["password"] = pw
        return "config.json"
    return None


def clean_app_password(pw: str) -> str:
    pw = pw.strip()
    squashed = pw.replace(" ", "")
    # Gmail/Yahoo show app passwords as "abcd efgh ijkl mnop"
    if len(squashed) == 16 and squashed.isalnum():
        return squashed
    return pw


# --------------------------------------------------------------------------
# Reading mail
# --------------------------------------------------------------------------

class SetupNeeded(Exception):
    pass


class AuthError(Exception):
    pass


class NetworkError(Exception):
    pass


@dataclass
class Mail:
    uid: str
    sender_name: str
    sender_addr: str
    subject: str
    date: dt.datetime | None
    score: int
    reasons: list = field(default_factory=list)
    message_id: str = ""
    preview: str = ""
    link: str = ""

    @property
    def level(self) -> str:
        if self.score >= 7:
            return "high"
        if self.score >= 4:
            return "medium"
        return "normal"


HEADER_FIELDS = ("FROM TO CC SUBJECT DATE MESSAGE-ID LIST-UNSUBSCRIBE LIST-ID "
                 "PRECEDENCE AUTO-SUBMITTED X-PRIORITY IMPORTANCE")

NOREPLY_RE = re.compile(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster", re.I)
AUTOMATED_RE = re.compile(
    r"^(notifications?|notify|alerts?|info|news|newsletters?|marketing|promo(tions)?|offers?|deals|"
    r"updates?|digest|hello|hi|team|support|help|service|customerservice|accounts?|orders?|"
    r"receipts?|shipping|auto|automated|bounces?|mailer|email|contact|community|feedback|reply|"
    r"billing|invoices?|statements?|payments?|admin|system|security|verify|verification|"
    r"members?|membership|rewards?|events?|careers|jobs|social)"
    r"([-_.+].*)?$",
    re.I,
)
REPLY_RE = re.compile(r"^\s*(re|aw|sv|antw|odp)\s*:", re.I)
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def imap_date(d: dt.date) -> str:
    return f"{d.day:02d}-{_MONTHS[d.month - 1]}-{d.year}"


def quote_mailbox(name: str) -> str:
    if re.search(r'[\s"()\\]', name):
        return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return name


def decode_str(value) -> str:
    if not value:
        return ""
    try:
        s = str(make_header(decode_header(str(value))))
    except Exception:
        s = str(value)
    return re.sub(r"\s+", " ", s).strip()


def norm_addr(a: str) -> str:
    a = a.strip().lower()
    local, _, dom = a.partition("@")
    if dom in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
        dom = "gmail.com"
    return f"{local}@{dom}" if dom else local


def sender_matches(entries, addr: str, name: str):
    """Entries can be full addresses, @domains / domains, or part of a name."""
    addr, name = addr.lower(), name.lower()
    dom = addr.rsplit("@", 1)[-1]
    for raw in entries or []:
        e = str(raw).strip().lower()
        if not e:
            continue
        if "@" in e and not e.startswith("@"):
            if norm_addr(e) == norm_addr(addr):
                return raw
        elif "." in e:
            d = e.lstrip("@")
            if dom == d or dom.endswith("." + d):
                return raw
        elif e in name:
            return raw
    return None


def find_keywords(subject: str, keywords) -> list:
    found = []
    for kw in keywords or []:
        kw = str(kw).strip()
        if kw and re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", subject, re.I):
            found.append(kw)
    return found


def my_addresses(cfg: dict) -> set:
    return {norm_addr(a) for a in [cfg.get("email", "")] + list(cfg.get("my_other_addresses", [])) if a}


def score_mail(uid: str, h, flags: str, labels: str, gmail_bulk: bool, cfg: dict) -> Mail | None:
    """Give an email an importance score. Returns None for muted senders."""
    name, addr = email.utils.parseaddr(h.get("From", ""))
    name = decode_str(name) or addr or "(unknown sender)"
    addr = addr.lower()
    subject = decode_str(h.get("Subject")) or "(no subject)"

    if sender_matches(cfg.get("muted_senders"), addr, name):
        return None

    score, reasons = 0, []

    def add(points, why=None):
        nonlocal score
        score += points
        if why:
            reasons.append(why)

    is_vip = bool(sender_matches(cfg.get("vip_senders"), addr, name))
    is_starred = "\\Flagged" in flags
    if is_vip:
        add(5, "VIP")
    if is_starred:
        add(4, "Starred")
    if re.search(r'\\+Important(?=["\s)]|$)', labels or ""):
        add(3, "Gmail: important")

    keywords = find_keywords(subject, cfg.get("urgent_keywords"))
    if keywords:
        add(2 * min(len(keywords), 2), f"\u201c{keywords[0]}\u201d")

    precedence = (h.get("Precedence") or "").strip().lower()
    bulk = bool(h.get("List-Unsubscribe") or h.get("List-Id")) or precedence in ("bulk", "list", "junk")
    local = addr.split("@")[0]
    noreply = bool(NOREPLY_RE.search(local))
    auto_sub = (h.get("Auto-Submitted") or "no").strip().lower() != "no"
    automated = noreply or auto_sub or bool(AUTOMATED_RE.match(local))

    me = my_addresses(cfg)
    to_me = any(norm_addr(a) in me for _, a in email.utils.getaddresses(h.get_all("To", [])))
    cc_me = any(norm_addr(a) in me for _, a in email.utils.getaddresses(h.get_all("Cc", [])))

    if not bulk and not automated and (to_me or cc_me):
        add(2, "From a person")
        if to_me:
            add(1)
        if REPLY_RE.match(subject):
            add(1, "Conversation")

    prio = (h.get("X-Priority") or "").strip()[:1]
    if prio in ("1", "2") or (h.get("Importance") or "").strip().lower() == "high":
        add(1, "High priority")

    if bulk:
        add(-3)
    if noreply:
        add(-2)
    elif automated:
        add(-1)
    if gmail_bulk:
        add(-4)

    # Your own choices always win.
    min_score = int(cfg.get("min_score", 3))
    if is_vip or is_starred:
        score = max(score, min_score + 1)

    date = None
    try:
        date = email.utils.parsedate_to_datetime(h.get("Date"))
        if date.tzinfo is None:
            date = date.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
        date = date.astimezone()
    except Exception:
        pass

    return Mail(uid=uid, sender_name=name, sender_addr=addr, subject=subject, date=date,
                score=score, reasons=reasons, message_id=(h.get("Message-ID") or "").strip())


def iter_fetch(data):
    """Yield (meta, literal) pairs from an imaplib FETCH response."""
    cur = None
    for part in data or []:
        if isinstance(part, tuple):
            if cur:
                yield cur[0], cur[1]
            cur = [part[0], part[1]]
        elif isinstance(part, bytes) and cur is not None:
            cur[0] = cur[0] + b" " + part
    if cur:
        yield cur[0], cur[1]


def _part_text(part) -> str:
    try:
        payload = part.get_payload(decode=True) or b""
    except Exception:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


_INVISIBLE_RE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(head|style|script|title)\b.*?</\1\s*>", " ", s)
    s = re.sub(r"(?s)<!--.*?-->", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)\s*>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return html.unescape(s)


def extract_preview(raw: bytes, limit: int = 240) -> str:
    try:
        msg = email.message_from_bytes(raw)
    except Exception:
        return ""
    plain = html_body = None
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain" and plain is None:
            plain = _part_text(part)
        elif ctype == "text/html" and html_body is None:
            html_body = _part_text(part)
    text = plain if plain and plain.strip() else html_to_text(html_body or "")
    text = _INVISIBLE_RE.sub("", text)
    kept = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith(">"):
            continue
        if (s in ("--", "__") or re.match(r"^On .{4,200} wrote:?$", s)
                or re.match(r"^-{2,}\s*(Original|Forwarded) Message", s, re.I)
                or (kept and re.match(r"^(From|Sent|De|Von):\s", s))):
            break
        kept.append(s)
    return re.sub(r"\s+", " ", " ".join(kept)).strip()[:limit]


def message_link(cfg: dict, mail: Mail) -> str:
    if is_gmail_cfg(cfg) and mail.message_id:
        mid = mail.message_id.strip("<> ")
        query = urllib.parse.quote("rfc822msgid:" + mid, safe="")
        return f"https://mail.google.com/mail/u/{urllib.parse.quote(cfg['email'], safe='@')}/#search/{query}"
    return inbox_url(cfg)


def connect(cfg: dict, password: str):
    server = cfg.get("imap_server") or ""
    if not server:
        raise SetupNeeded("No mail server set.")
    try:
        conn = imaplib.IMAP4_SSL(server, int(cfg.get("imap_port") or 993),
                                 ssl_context=ssl.create_default_context(), timeout=30)
    except (OSError, socket.timeout) as e:
        raise NetworkError(f"Couldn't reach {server}: {e}") from e
    try:
        conn.login(cfg["email"], password)
    except imaplib.IMAP4.abort as e:
        raise NetworkError(str(e)) from e
    except imaplib.IMAP4.error as e:
        try:
            conn.logout()
        except Exception:
            pass
        detail = e.args[0] if e.args else e
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        raise AuthError(str(detail)) from e
    return conn


def scan(cfg: dict, password: str, status=lambda s: None, previews: bool = True):
    """Return (all_scored_mails_sorted, number_of_emails_looked_at)."""
    status("Connecting")
    conn = connect(cfg, password)
    try:
        status("Looking for important mail")
        folder = cfg.get("folder") or "INBOX"
        typ, _ = conn.select(quote_mailbox(folder), readonly=True)
        if typ != "OK":
            raise RuntimeError(f"Couldn't open the folder '{folder}'.")

        since = imap_date(dt.date.today() - dt.timedelta(days=int(cfg.get("days_back", 3))))
        crit = (["UNSEEN"] if cfg.get("only_unread", True) else []) + ["SINCE", since]
        typ, data = conn.uid("SEARCH", None, *crit)
        uids = data[0].split() if typ == "OK" and data and data[0] else []
        total = len(uids)
        uids = uids[-MAX_SCAN:]
        if not uids:
            return [], 0

        gmail = "X-GM-EXT-1" in getattr(conn, "capabilities", ()) or is_gmail_cfg(cfg)
        gmail_bulk = set()
        if gmail:
            try:
                typ, d = conn.uid("SEARCH", None, "X-GM-RAW",
                                  '"category:promotions OR category:social OR category:forums"', *crit)
                if typ == "OK" and d and d[0]:
                    gmail_bulk = set(d[0].split())
            except imaplib.IMAP4.error:
                pass

        items = "UID FLAGS " + ("X-GM-LABELS " if gmail else "") + f"BODY.PEEK[HEADER.FIELDS ({HEADER_FIELDS})]"
        typ, data = conn.uid("FETCH", ",".join(u.decode() for u in uids), f"({items})")
        if typ != "OK":
            raise RuntimeError("The mail server didn't return the emails.")

        mails = []
        for meta, literal in iter_fetch(data):
            m = re.search(rb"UID (\d+)", meta)
            if not m:
                continue
            uid = m.group(1)
            fm = re.search(rb"FLAGS \(([^)]*)\)", meta)
            lm = re.search(rb"X-GM-LABELS \((.*?)\)(?=\s|$)", meta)
            mail = score_mail(
                uid.decode(),
                email.message_from_bytes(literal or b""),
                fm.group(1).decode(errors="replace") if fm else "",
                lm.group(1).decode(errors="replace") if lm else "",
                uid in gmail_bulk,
                cfg,
            )
            if mail:
                mail.link = message_link(cfg, mail)
                mails.append(mail)

        sort_mails(mails)

        if previews:
            top = [m for m in mails if m.score >= int(cfg.get("min_score", 3))][: int(cfg.get("max_shown", 5))]
            if top:
                status("Reading previews")
                try:
                    add_previews(conn, top)
                except Exception as e:  # previews are a nice-to-have
                    log.warning("Preview fetch failed: %s", e)
        return mails, total
    except (imaplib.IMAP4.abort, OSError) as e:
        raise NetworkError(str(e)) from e
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def sort_mails(mails):
    rank = {"high": 2, "medium": 1, "normal": 0}
    mails.sort(key=lambda m: (rank[m.level], m.date.timestamp() if m.date else 0), reverse=True)


def add_previews(conn, mails) -> None:
    by_uid = {m.uid: m for m in mails}
    typ, data = conn.uid("FETCH", ",".join(by_uid), "(UID BODY.PEEK[]<0.40000>)")
    if typ != "OK":
        return
    for meta, literal in iter_fetch(data):
        m = re.search(rb"UID (\d+)", meta)
        if m and m.group(1).decode() in by_uid:
            by_uid[m.group(1).decode()].preview = extract_preview(literal or b"")


def scan_with_retry(cfg, password, status=lambda s: None, startup=False):
    # Right after login the Wi-Fi is often not connected yet, so be patient.
    delays = [3, 5, 10, 15, 20] if startup else [2, 4]
    for attempt in range(len(delays) + 1):
        try:
            return scan(cfg, password, status)
        except NetworkError as e:
            log.warning("Network problem (attempt %d): %s", attempt + 1, e)
            if attempt >= len(delays):
                raise
            status("Waiting for an internet connection")
            time.sleep(delays[attempt])


def important_only(cfg, mails):
    return [m for m in mails if m.score >= int(cfg.get("min_score", 3))]


def demo_mails():
    now = dt.datetime.now().astimezone()
    ago = lambda minutes: now - dt.timedelta(minutes=minutes)
    return [
        Mail("1", "Priya Raman", "priya@northwind.example", "URGENT: signed contract needed before 3pm",
             ago(12), 11, ["VIP", "\u201curgent\u201d", "From a person"],
             preview="Hi! Legal just came back with the final version. Can you sign page 4 and send it "
                     "over before the 3pm cutoff? Thanks so much."),
        Mail("2", "Dr. Lena Fischer", "lena@uni.example", "Interview confirmed for Thursday 10am",
             ago(48), 7, ["\u201cinterview\u201d", "From a person"],
             preview="Great to hear back from you. We've booked Room 2.14 for Thursday at 10am. "
                     "Please bring a copy of your portfolio."),
        Mail("3", "Harbourside Energy", "accounts@harbourside.example", "Your invoice is due in 2 days",
             ago(60 * 5), 4, ["Gmail: important", "\u201cinvoice\u201d"],
             preview="Your bill of $142.60 is due on 15 December. Pay online or set up direct debit "
                     "to avoid a late fee."),
        Mail("4", "Sam Okafor", "sam.okafor@example.com", "Re: Saturday plans",
             ago(60 * 22), 4, ["From a person", "Conversation"],
             preview="Sounds good, I'll book the table for 7. Let me know if Jess is coming so I can "
                     "update the booking."),
    ]


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------

def fmt_when(d: dt.datetime | None) -> str:
    if not d:
        return ""
    local = d.astimezone()
    today = dt.date.today()
    if local.date() == today:
        return local.strftime("%I:%M %p").lstrip("0").lower()
    if local.date() == today - dt.timedelta(days=1):
        return "Yesterday"
    if (today - local.date()).days < 7:
        return local.strftime("%a")
    return f"{local.day} {local.strftime('%b')}"


def tk_safe(s: str) -> str:
    s = _INVISIBLE_RE.sub("", re.sub(r"[\r\n\t]+", " ", s or ""))
    if IS_LINUX:
        # Colour emoji can crash Tk on some Linux desktops.
        s = "".join(ch for ch in s if ord(ch) <= 0xFFFF and ch != "\ufe0f")
    return s.strip()


def elide(text: str, font, max_px: int) -> str:
    text = tk_safe(text)
    if font.measure(text) <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid].rstrip() + "\u2026") <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "\u2026"


# --------------------------------------------------------------------------
# The popup window
# --------------------------------------------------------------------------

THEMES = {
    "dark": dict(bg="#1c1f24", border="#3a404b", hover="#262a31", text="#f1f3f6", sub="#b0b7c2",
                 faint="#7d8591", accent="#78aefc", divider="#2b3038", high="#ff6b6b",
                 medium="#f5b13d", normal="#78aefc", badge_fg="#0f1724", btn="#2b3039", btn_hover="#363c47"),
    "light": dict(bg="#ffffff", border="#d5d9e0", hover="#f3f5f8", text="#15181d", sub="#4a515c",
                  faint="#8a919c", accent="#2f6fdf", divider="#eceef2", high="#e5484d",
                  medium="#d98500", normal="#2f6fdf", badge_fg="#ffffff", btn="#eef1f5", btn_hover="#e2e6eb"),
}


def _enable_windows_dpi():
    if IS_WIN:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _windows_work_area():
    try:
        import ctypes
        import ctypes.wintypes
        rect = ctypes.wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


class Popup:
    WIDTH = 384

    def __init__(self, cfg: dict, demo: bool = False, startup: bool = False):
        import tkinter as tk
        import tkinter.font as tkfont

        self.tk, self.cfg, self.demo, self.startup = tk, cfg, demo, startup
        self.quiet = startup and not cfg.get("show_when_empty", True)
        _enable_windows_dpi()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title(APP_NAME)
        self.c = THEMES.get(cfg.get("theme"), THEMES["dark"])
        self.s = 1.0 if IS_MAC else max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        self._fonts(tkfont)

        self.q: queue.Queue = queue.Queue()
        self.shown = False
        self.user_moved = False
        self.close_job = None
        self.anim_job = None
        self.status_text = ""
        self.busy = False

        self._build_shell()
        self.check()
        self.root.after(80, self._poll)

    # ---- setup -----------------------------------------------------------
    def px(self, v) -> int:
        return int(round(v * self.s))

    @property
    def content_w(self) -> int:
        return self.px(self.WIDTH) - 2 - self.px(14) - self.px(3) - self.px(10) - self.px(14)

    def _fonts(self, tkfont):
        families = set(tkfont.families(self.root))
        if IS_WIN:
            fam, base = "Segoe UI", 10
        elif IS_MAC:
            fam, base = tkfont.nametofont("TkDefaultFont").actual("family"), 13
        else:
            fam = next((f for f in ("Inter", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans") if f in families),
                       tkfont.nametofont("TkDefaultFont").actual("family"))
            base = 10

        def font(size, weight="normal"):
            return tkfont.Font(root=self.root, family=fam, size=size, weight=weight)

        self.f_title = font(base + 2, "bold")
        self.f_bold = font(base, "bold")
        self.f_body = font(base)
        self.f_small = font(base - 1)
        self.f_tiny = font(base - 2)
        self.f_tiny_bold = font(base - 2, "bold")
        self.f_icon = font(base + 2)
        self.f_big = font(base + 10)

    def label(self, parent, text="", font=None, fg=None, **kw):
        return self.tk.Label(parent, text=text, font=font or self.f_body, fg=fg or self.c["text"],
                             bg=kw.pop("bg", self.c["bg"]), anchor=kw.pop("anchor", "w"),
                             bd=0, highlightthickness=0, **kw)

    def link(self, parent, text, command, fg=None, font=None):
        fg = fg or self.c["accent"]
        lbl = self.label(parent, text, font=font or self.f_small, fg=fg, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: command())
        lbl.bind("<Enter>", lambda e: lbl.configure(fg=self.c["text"]))
        lbl.bind("<Leave>", lambda e: lbl.configure(fg=fg))
        return lbl

    def button(self, parent, text, command):
        c = self.c
        b = self.label(parent, text, font=self.f_small, fg=c["text"], bg=c["btn"], cursor="hand2",
                       padx=self.px(12), pady=self.px(5), anchor="center")
        b.bind("<Button-1>", lambda e: command())
        b.bind("<Enter>", lambda e: b.configure(bg=c["btn_hover"]))
        b.bind("<Leave>", lambda e: b.configure(bg=c["btn"]))
        return b

    def _build_shell(self):
        tk, c, root = self.tk, self.c, self.root
        root.configure(bg=c["border"])
        if not IS_MAC:
            root.overrideredirect(True)
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        root.resizable(False, False)

        self.frame = tk.Frame(root, bg=c["bg"])
        self.frame.pack(fill="both", expand=True, padx=1, pady=1)

        # Header
        hdr = tk.Frame(self.frame, bg=c["bg"])
        hdr.pack(fill="x", padx=self.px(14), pady=(self.px(12), self.px(8)))
        left = tk.Frame(hdr, bg=c["bg"])
        left.pack(side="left", fill="x", expand=True)
        title_row = tk.Frame(left, bg=c["bg"])
        title_row.pack(fill="x")
        self.title_lbl = self.label(title_row, "Important mail", font=self.f_title)
        self.title_lbl.pack(side="left")
        self.badge = self.label(title_row, "", font=self.f_tiny_bold, fg=c["badge_fg"], bg=c["accent"],
                                padx=self.px(6), pady=0, anchor="center")
        acct = "Sample emails (demo)" if self.demo else self.cfg.get("email", "")
        self.acct_lbl = self.label(left, tk_safe(acct), font=self.f_tiny, fg=c["faint"])
        self.acct_lbl.pack(fill="x")

        close = self.label(hdr, "\u2715", font=self.f_icon, fg=c["faint"], cursor="hand2", padx=self.px(4))
        close.pack(side="right", anchor="n")
        close.bind("<Button-1>", lambda e: self.close())
        close.bind("<Enter>", lambda e: close.configure(fg=c["text"]))
        close.bind("<Leave>", lambda e: close.configure(fg=c["faint"]))
        self.refresh_btn = self.label(hdr, "\u21bb", font=self.f_icon, fg=c["faint"], cursor="hand2",
                                      padx=self.px(4))
        self.refresh_btn.pack(side="right", anchor="n")
        self.refresh_btn.bind("<Button-1>", lambda e: self.check())
        self.refresh_btn.bind("<Enter>", lambda e: self.refresh_btn.configure(fg=c["text"]))
        self.refresh_btn.bind("<Leave>", lambda e: self.refresh_btn.configure(fg=c["faint"]))

        for w in (hdr, left, title_row, self.title_lbl, self.acct_lbl):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

        tk.Frame(self.frame, bg=c["divider"], height=1).pack(fill="x")
        self.body = tk.Frame(self.frame, bg=c["bg"])
        self.body.pack(fill="both", expand=True)
        tk.Frame(self.frame, bg=c["divider"], height=1).pack(fill="x")

        # Footer
        foot = tk.Frame(self.frame, bg=c["bg"])
        foot.pack(fill="x", padx=self.px(14), pady=(self.px(8), self.px(10)))
        self.link(foot, "Open inbox  \u2197", self.open_inbox).pack(side="left")
        self.more_lbl = self.link(foot, "", self.open_inbox, fg=c["sub"])
        self.more_lbl.pack(side="left", padx=(self.px(12), 0))
        self.updated_lbl = self.label(foot, "", font=self.f_tiny, fg=c["faint"])
        self.updated_lbl.pack(side="right")

    # ---- window behaviour -------------------------------------------------
    def _drag_start(self, e):
        self._dx = e.x_root - self.root.winfo_x()
        self._dy = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.user_moved = True
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _place(self):
        r = self.root
        r.update_idletasks()
        w, h = self.px(self.WIDTH), r.winfo_reqheight()
        if self.user_moved and self.shown:
            r.geometry(f"{w}x{h}")
            return
        left, top, right, bottom = 0, 0, r.winfo_screenwidth(), r.winfo_screenheight()
        if IS_WIN:
            left, top, right, bottom = _windows_work_area() or (left, top, right, bottom - self.px(48))
        elif IS_MAC:
            top += 28
        else:
            bottom -= self.px(40)
        pos = self.cfg.get("position", "auto")
        if pos not in ("top-right", "top-left", "bottom-right", "bottom-left"):
            pos = "top-right" if IS_MAC else "bottom-right"
        m = self.px(16)
        x = right - w - m if pos.endswith("right") else left + m
        y = top + m if pos.startswith("top") else bottom - h - m
        r.geometry(f"{w}x{h}+{x}+{y}")

    def present(self):
        self._place()
        if self.shown:
            return
        self.shown = True
        try:
            self.root.attributes("-alpha", 0.0)
        except self.tk.TclError:
            pass
        self.root.deiconify()
        self.root.lift()
        self._fade(0.0, 0.97, +0.12)

    def _fade(self, a, target, step, then=None):
        a = min(target, a + step) if step > 0 else max(target, a + step)
        try:
            self.root.attributes("-alpha", a)
        except self.tk.TclError:
            a = target
        if a != target:
            self.root.after(16, lambda: self._fade(a, target, step, then))
        elif then:
            then()

    def close(self):
        if self.close_job:
            self.root.after_cancel(self.close_job)
        if self.shown:
            self._fade(0.97, 0.0, -0.15, then=self.root.destroy)
        else:
            self.root.destroy()

    def _pointer_inside(self) -> bool:
        x, y = self.root.winfo_pointerxy()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        return rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height()

    def schedule_close(self, seconds):
        if self.close_job:
            self.root.after_cancel(self.close_job)
            self.close_job = None
        if seconds and seconds > 0:
            self.close_job = self.root.after(int(seconds * 1000), self._try_close)

    def _try_close(self):
        self.close_job = None
        if self._pointer_inside():  # wait while the mouse is over the popup
            self.close_job = self.root.after(1500, self._try_close)
        else:
            self.close()

    def open_inbox(self):
        url = inbox_url(self.cfg)
        if url and not self.demo:
            webbrowser.open(url)

    # ---- content ----------------------------------------------------------
    def _clear_body(self):
        if self.anim_job:
            self.root.after_cancel(self.anim_job)
            self.anim_job = None
        for w in self.body.winfo_children():
            w.destroy()

    def _message(self, title, text, icon=None, icon_color=None, button=None):
        c = self.c
        box = self.tk.Frame(self.body, bg=c["bg"])
        box.pack(fill="x", padx=self.px(14), pady=(self.px(16), self.px(16)))
        if icon:
            self.label(box, icon, font=self.f_big, fg=icon_color or c["accent"], anchor="center").pack(fill="x")
        self.label(box, title, font=self.f_bold, anchor="center").pack(fill="x", pady=(self.px(2), 0))
        body = self.label(box, text, font=self.f_small, fg=c["sub"], anchor="center", justify="center",
                          wraplength=self.content_w + self.px(20))
        body.pack(fill="x", pady=(self.px(2), 0))
        if button:
            self.button(box, *button).pack(pady=(self.px(10), 0))
        return body

    def show_loading(self):
        self._clear_body()
        self.badge.pack_forget()
        self.more_lbl.configure(text="")
        self.updated_lbl.configure(text="")
        self.status_lbl = self._message("Checking your mail", "Connecting", icon="\u2709",
                                        icon_color=self.c["faint"])
        self._dots = 0
        self._animate()
        if not self.quiet:
            self.present()

    def _animate(self):
        self._dots = (self._dots + 1) % 4
        try:
            self.status_lbl.configure(text=(self.status_text or "Connecting") + "." * self._dots)
        except self.tk.TclError:
            return
        self.anim_job = self.root.after(350, self._animate)

    def show_error(self, exc):
        title, text = friendly_error(exc)
        self._clear_body()
        self._message(title, text, icon="!", icon_color=self.c["high"], button=("Try again", self.check))
        self.present()

    def show_results(self, mails, total):
        c = self.c
        important = important_only(self.cfg, mails)
        shown = important[: int(self.cfg.get("max_shown", 5))]
        self._clear_body()
        self.updated_lbl.configure(text="Updated " + fmt_when(dt.datetime.now().astimezone()))

        if not shown:
            if self.quiet:
                self.root.destroy()
                return
            self.badge.pack_forget()
            self.more_lbl.configure(text="")
            days = int(self.cfg.get("days_back", 3))
            self._message("You're all caught up",
                          f"No important unread email from the last {days} day{'s' if days != 1 else ''}.",
                          icon="\u2713", icon_color=c["accent"])
            self.present()
            self.schedule_close(self.cfg.get("empty_close_seconds", 6))
            return

        self.badge.configure(text=str(len(important)), bg=c[shown[0].level] if shown[0].level != "normal" else c["accent"])
        self.badge.pack(side="left", padx=(self.px(8), 0), pady=(self.px(2), 0))
        more = len(important) - len(shown)
        self.more_lbl.configure(text=f"+{more} more" if more else "")

        for i, mail in enumerate(shown):
            if i:
                self.tk.Frame(self.body, bg=c["divider"], height=1).pack(fill="x", padx=self.px(14))
            self._row(mail)
        self.present()
        self.schedule_close(self.cfg.get("auto_close_seconds", 0))

    def _row(self, mail: Mail):
        tk, c = self.tk, self.c
        row = tk.Frame(self.body, bg=c["bg"], cursor="hand2")
        row.pack(fill="x")
        bar = tk.Frame(row, bg=c[mail.level], width=self.px(3))
        bar.pack(side="left", fill="y", padx=(self.px(14), 0), pady=self.px(10))
        inner = tk.Frame(row, bg=c["bg"])
        inner.pack(side="left", fill="both", expand=True, padx=(self.px(10), self.px(14)), pady=self.px(9))

        top = tk.Frame(inner, bg=c["bg"])
        top.pack(fill="x")
        when = fmt_when(mail.date)
        self.label(top, when, font=self.f_tiny, fg=c["faint"]).pack(side="right")
        name_w = self.content_w - self.f_tiny.measure(when) - self.px(10)
        self.label(top, elide(mail.sender_name, self.f_bold, name_w), font=self.f_bold).pack(side="left")
        self.label(inner, elide(mail.subject, self.f_body, self.content_w), font=self.f_body).pack(fill="x")
        if mail.preview:
            self.label(inner, elide(mail.preview, self.f_small, self.content_w), font=self.f_small,
                       fg=c["sub"]).pack(fill="x", pady=(self.px(1), 0))
        if mail.reasons:
            fg = c[mail.level] if mail.level != "normal" else c["faint"]
            self.label(inner, elide("  \u00b7  ".join(mail.reasons[:3]), self.f_tiny, self.content_w),
                       font=self.f_tiny, fg=fg).pack(fill="x", pady=(self.px(3), 0))

        def paint(color):
            stack = [row]
            while stack:
                w = stack.pop()
                if w is not bar:
                    w.configure(bg=color)
                    stack.extend(w.winfo_children())

        def on_leave(e):
            under = self.root.winfo_containing(e.x_root, e.y_root)
            if under is not None and (str(under) == str(row) or str(under).startswith(str(row) + ".")):
                return
            paint(c["bg"])

        def on_click(e):
            if mail.link and not self.demo:
                webbrowser.open(mail.link)

        stack = [row]
        while stack:
            w = stack.pop()
            w.bind("<Enter>", lambda e: paint(c["hover"]))
            w.bind("<Leave>", on_leave)
            w.bind("<Button-1>", on_click)
            stack.extend(w.winfo_children())

    # ---- background check -------------------------------------------------
    def check(self):
        if self.busy:
            return
        self.busy = True
        self.status_text = "Connecting"
        self.show_loading()
        cfg, q = self.cfg, self.q

        def status(s):
            q.put(("status", s))

        def work():
            try:
                if self.demo:
                    time.sleep(0.9)
                    q.put(("done", demo_mails(), 9))
                    return
                if not cfg.get("email"):
                    raise SetupNeeded("Not set up yet.")
                pw = get_password(cfg)
                if not pw:
                    raise SetupNeeded("No app password saved yet.")
                mails, total = scan_with_retry(cfg, pw, status=status, startup=self.startup)
                q.put(("done", mails, total))
            except Exception as e:
                log.exception("Mail check failed")
                q.put(("error", e))

        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "status":
                    self.status_text = msg[1]
                elif msg[0] == "done":
                    self.busy = False
                    self.show_results(msg[1], msg[2])
                elif msg[0] == "error":
                    self.busy = False
                    self.show_error(msg[1])
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._poll)
        except self.tk.TclError:
            pass

    def run(self):
        self.root.mainloop()


def friendly_error(e) -> tuple[str, str]:
    script = Path(__file__).name
    if isinstance(e, SetupNeeded):
        return ("Mail Popup isn't set up yet",
                f"Run the setup first: double-click the Setup file in this folder, "
                f"or run  python {script} --setup")
    if isinstance(e, AuthError):
        return ("Couldn't sign in to your email",
                f"Your provider didn't accept the app password. Make a new one and run  python {script} --setup")
    if isinstance(e, NetworkError):
        return ("Couldn't reach your mail server", "Check your internet connection, then try again.")
    return ("Something went wrong", f"{str(e)[:160]}\nDetails are in {LOG_PATH.name}.")


def run_popup(cfg, demo=False, startup=False) -> int:
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("Your Python doesn't include Tkinter, which draws the popup.")
        if IS_MAC:
            print("Install Python from https://www.python.org/downloads/ (it includes Tkinter),")
            print("or with Homebrew run:  brew install python-tk")
        elif IS_LINUX:
            print("Install it with:  sudo apt install python3-tk   (or your distro's equivalent)")
        return 1
    Popup(cfg, demo=demo, startup=startup).run()
    return 0


# --------------------------------------------------------------------------
# Run at login
# --------------------------------------------------------------------------

def _startup_command():
    exe = Path(sys.executable)
    if IS_WIN:
        pyw = exe.with_name("pythonw.exe")
        exe = pyw if pyw.exists() else exe
    return [str(exe), str(Path(__file__).resolve()), "--startup"]


MAC_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.mailpopup.agent.plist"
LINUX_DESKTOP = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "mail-popup.desktop"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def install_startup() -> None:
    cmd = _startup_command()
    if IS_WIN:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "MailPopup", 0, winreg.REG_SZ, " ".join(f'"{c}"' if i < 2 else c for i, c in enumerate(cmd)))
        where = "Windows startup apps (Settings > Apps > Startup)"
    elif IS_MAC:
        import plistlib
        MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
        with open(MAC_PLIST, "wb") as f:
            plistlib.dump({
                "Label": "com.mailpopup.agent",
                "ProgramArguments": cmd,
                "RunAtLoad": True,
                "ProcessType": "Interactive",
                "LimitLoadToSessionType": "Aqua",
            }, f)
        where = str(MAC_PLIST)
    else:
        LINUX_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
        exec_line = " ".join(f'"{c}"' if i < 2 else c for i, c in enumerate(cmd))
        LINUX_DESKTOP.write_text(
            "[Desktop Entry]\nType=Application\nName=Mail Popup\n"
            "Comment=Shows your important unread email at login\n"
            f"Exec={exec_line}\nTerminal=false\nX-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=8\n",
            encoding="utf-8",
        )
        where = str(LINUX_DESKTOP)
    print(f"Done - Mail Popup will open each time you log in. (Added to {where})")
    if IS_MAC and str(HERE).startswith(tuple(str(Path.home() / d) for d in ("Desktop", "Documents", "Downloads"))):
        print("Tip: macOS can block apps that start at login from reading your Desktop, Documents or")
        print("Downloads folders. If the popup doesn't appear, move this folder to your home folder")
        print("(e.g. ~/MailPopup) and run setup again.")


def uninstall_startup() -> None:
    removed = False
    if IS_WIN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "MailPopup")
                removed = True
        except FileNotFoundError:
            pass
    else:
        path = MAC_PLIST if IS_MAC else LINUX_DESKTOP
        if path.exists():
            path.unlink()
            removed = True
    print("Mail Popup will no longer open at login." if removed else "It wasn't set to open at login.")


# --------------------------------------------------------------------------
# Terminal setup wizard
# --------------------------------------------------------------------------

def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"{prompt}{suffix}: ").strip()
    return value or default


def yes_no(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        value = input(f"{prompt} [{hint}]: ").strip().lower()
        if not value:
            return default
        if value in ("y", "yes"):
            return True
        if value in ("n", "no"):
            return False


def run_setup(cfg: dict) -> int:
    print(f"\n=== {APP_NAME} setup ===")
    print("This connects to your inbox read-only. Nothing is deleted or marked as read.\n")

    address = ""
    while "@" not in address:
        address = ask("Your email address", cfg.get("email", ""))
    domain = address.rsplit("@", 1)[-1].lower()
    _, prov = detect_provider(address)

    if domain in OUTLOOK_DOMAINS:
        print("\nHeads up: Outlook.com / Hotmail / Live accounts stopped allowing password or")
        print("app-password sign-in for IMAP in 2024, and need a Microsoft sign-in (OAuth) instead,")
        print("which this version doesn't do yet. A work or school Microsoft 365 address may also be blocked.")
        if not yes_no("Try anyway?", False):
            return 1

    default_server = (prov or {}).get("server") or (cfg.get("imap_server") if cfg.get("email") == address else "")
    if prov:
        print(f"Looks like {prov['name']}.")
    else:
        print("Your provider's IMAP server is usually listed in its help pages (search 'IMAP settings').")
    server = ""
    while not server:
        server = ask("IMAP server", default_server)

    trial = dict(cfg, email=address, imap_server=server)
    print()
    print((prov or {}).get("help") or
          "Use an app password if your provider offers them (recommended), otherwise your normal password.")
    print()

    while True:
        pw = clean_app_password(getpass.getpass("App password (what you type stays hidden): "))
        if not pw:
            continue
        print("Testing sign-in...")
        try:
            conn = connect(trial, pw)
            conn.logout()
            print("Signed in OK.\n")
            break
        except AuthError as e:
            print(f"Sign-in was refused ({e}).")
            print("Check you copied the whole app password, and that IMAP is turned on for the account.")
        except (NetworkError, SetupNeeded) as e:
            print(f"Couldn't reach the server: {e}")
        if not yes_no("Try again?", True):
            return 1

    print("VIP senders always show up in the popup. Enter email addresses, @domains")
    print("or names, separated by commas (or just press Enter to skip).")
    vip_raw = ask("VIP senders", ", ".join(cfg.get("vip_senders", [])))
    cfg.update(trial)
    cfg["vip_senders"] = [v.strip() for v in vip_raw.split(",") if v.strip()]

    where = store_password(cfg, pw)
    if not where:
        print("Setup cancelled - no password saved.")
        return 1
    save_config(cfg)
    print(f"\nSaved. Settings are in {CONFIG_PATH.name}, the app password is in {where}.\n")

    if yes_no("Show the popup automatically every time you log in to your computer?", True):
        try:
            install_startup()
        except Exception as e:
            print(f"Couldn't add it to startup: {e}")
    if yes_no("Show your important mail now?", True):
        return run_popup(cfg)
    return 0


def run_list(cfg: dict) -> int:
    pw = get_password(cfg)
    if not cfg.get("email") or not pw:
        print("Not set up yet. Run:  python mail_popup.py --setup")
        return 1
    try:
        mails, total = scan_with_retry(cfg, pw, status=lambda s: print(s + "..."))
    except (AuthError, NetworkError) as e:
        print(f"Error: {e}")
        return 1
    min_score = int(cfg.get("min_score", 3))
    shown = len(important_only(cfg, mails))
    print(f"\nLooked at {total} email(s) from the last {cfg.get('days_back', 3)} day(s); "
          f"{shown} scored {min_score}+ and would show in the popup.\n")
    for m in mails:
        mark = "*" if m.score >= min_score else " "
        print(f"{mark} [{m.score:>3}] {fmt_when(m.date):>9}  {m.sender_name[:26]:<26}  {m.subject[:58]}")
        if m.reasons:
            print(f"{'':19}{', '.join(m.reasons)}")
    return 0


# --------------------------------------------------------------------------

def setup_logging():
    try:
        handler = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=200_000, backupCount=1, encoding="utf-8")
    except OSError:  # folder not writable - carry on without a log file
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass

    p = argparse.ArgumentParser(description="Shows your important unread emails in a small popup.")
    p.add_argument("--setup", action="store_true", help="set up your email account")
    p.add_argument("--demo", action="store_true", help="show the popup with sample emails")
    p.add_argument("--list", action="store_true", help="print recent emails with their importance scores")
    p.add_argument("--install-startup", action="store_true", help="open the popup each time you log in")
    p.add_argument("--uninstall-startup", action="store_true", help="stop opening the popup at login")
    p.add_argument("--startup", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    setup_logging()
    cfg = load_config()

    if args.setup:
        return run_setup(cfg)
    if args.install_startup:
        install_startup()
        return 0
    if args.uninstall_startup:
        uninstall_startup()
        return 0
    if args.demo:
        return run_popup(cfg, demo=True)
    if not cfg.get("email") and sys.stdin is not None and sys.stdin.isatty():
        return run_setup(cfg)
    if args.list:
        return run_list(cfg)
    if args.startup and cfg.get("startup_delay_seconds"):
        time.sleep(float(cfg["startup_delay_seconds"]))
    return run_popup(cfg, startup=args.startup)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        sys.exit(130)
