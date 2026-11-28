"""Shared helpers: read a PDF's first page and work out what it is and which meet it belongs to."""
import re, datetime
import pdfplumber

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}
DAYNAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def first_text(path, pages=1):
    with pdfplumber.open(path) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages[:pages])


def classify(path):
    """-> (kind, start_date, end_date, meet_name). kind: psych | timeline | heatsheet | results | invite | unknown"""
    t = first_text(path)
    # drop the "HY-TEK's MEET MANAGER 8.0 - <print date> Page 1" stamp so its date isn't taken for the meet's
    head = "\n".join(re.sub(r"HY-TEK'?s MEET MANAGER.*$", "", l) for l in t.splitlines()[:6])
    start = end = None
    name = ""
    m = re.search(r"^(.*?)\s*-\s*-?\s*(\d{1,2}/\d{1,2}/\d{4})(?:\s+to\s+(\d{1,2}/\d{1,2}/\d{4}))?", head, re.M)
    if m:
        name = re.sub(r"\s*HY-TEK.*$", "", m.group(1)).strip(" -")
        start = mdY(m.group(2))
        end = mdY(m.group(3)) if m.group(3) else start
    if re.search(r"Psych Sheet", head, re.I):
        kind = "psych"
    elif re.search(r"Session Report|Timeline", head, re.I) or ("Heat Interval" in t and "Session:" in t):
        kind = "timeline"
    elif re.search(r"Meet Program|Heat Sheet", head, re.I):
        kind = "heatsheet"
    elif re.search(r"\bResults\b", head, re.I):
        kind = "results"
    elif re.search(r"SANCTION|Meet Director|WARM-?\s*UP|ENTRIES", t, re.I):
        kind = "invite"
        start, end = invite_dates(first_text(path, 2))
    else:
        kind = "unknown"
    return kind, start, end, name


def mdY(s):
    mo, d, y = (int(x) for x in s.split("/"))
    return datetime.date(y, mo, d)


def invite_dates(t):
    """'December 3-6, 2026' / 'Dec. 4 - 6, 2026' / 'January 30 - February 1, 2027' -> (start, end)."""
    mon = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
    m = re.search(rf"{mon}\s+(\d{{1,2}})(?:\s*[-–—]\s*(?:{mon}\s+)?(\d{{1,2}}))?,?\s*(\d{{4}})", t, re.I)
    if not m:
        return None, None
    m1 = month_num(m.group(1)); d1 = int(m.group(2)); y = int(m.group(5))
    m2 = month_num(m.group(3)) if m.group(3) else m1
    d2 = int(m.group(4)) if m.group(4) else d1
    s = datetime.date(y, m1, d1)
    e = datetime.date(y + (1 if m2 < m1 else 0), m2, d2)
    return s, e


def month_num(s):
    s = s.lower().rstrip(".")
    return next(v for k, v in MONTHS.items() if k.startswith(s[:3]))
