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
    """-> (kind, start_date, end_date, meet_name). kind: psych | timeline | heatsheet | results | warmups | invite | unknown"""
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
    elif re.search(r"Warm-?\s*up\s*#\s*\d|Warm-?\s*up\s+Assignments", t, re.I):
        kind = "warmups"  # host's warm-up LANE sheet (2026-12-09: was taken for an invite) -- a person posts it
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


def printed_date(path):
    """The DATE the host printed this PDF ('YYYY-MM-DD'), from the HY-TEK stamp on page 1, with or
    without a time ("HY-TEK's MEET MANAGER 8.0 - 11/30/2026 Page 1"), or None."""
    m = re.search(r"HY-TEK'?s MEET MANAGER[^-]*-\s*(?:\d{1,2}:\d{2}\s*[AP]M\s+)?(\d{1,2})/(\d{1,2})/(\d{4})", first_text(path), re.I)
    return f"{int(m[3]):04d}-{int(m[1]):02d}-{int(m[2]):02d}" if m else None


def pdf_written_date(path):
    """The date a non-HY-TEK PDF (the invite) was last written, from its PDF metadata
    (ModDate, else CreationDate, 'D:20261009145852-04'00'') as 'YYYY-MM-DD', or None."""
    with pdfplumber.open(path) as pdf:
        meta = pdf.metadata or {}
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", str(meta.get("ModDate") or meta.get("CreationDate") or ""))
    return f"{m[1]}-{m[2]}-{m[3]}" if m else None


def printed_at(path):
    """When the host PRINTED this PDF, from the HY-TEK stamp on page 1
    ("HY-TEK's MEET MANAGER 8.0 - 6:18 PM 11/14/2026") as 'YYYY-MM-DDTHH:MM', or None.
    Used to order heat sheets: a resent OLDER sheet must never overwrite a newer one (QA M2)."""
    m = re.search(r"HY-TEK'?s MEET MANAGER[^-]*-\s*(\d{1,2}):(\d{2})\s*([AP]M)\s+(\d{1,2})/(\d{1,2})/(\d{4})", first_text(path), re.I)
    if not m:
        return None
    h, mi, ap, mo, d, y = m.groups()
    h = int(h) % 12 + (12 if ap.upper() == "PM" else 0)
    return f"{int(y):04d}-{int(mo):02d}-{int(d):02d}T{h:02d}:{int(mi):02d}"

