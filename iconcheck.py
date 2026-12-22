"""Validate Steam-provided icon URLs without altering achievement hashes."""
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

BASES = (
    "https://shared.fastly.steamstatic.com/community_assets/images/apps/",
    "https://shared.cloudflare.steamstatic.com/community_assets/images/apps/",
    "https://shared.steamstatic.com/community_assets/images/apps/",
    "https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/",
    "https://cdn.akamai.steamstatic.com/steamcommunity/public/images/apps/",
    "https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/",
    "https://cdn.steamstatic.com/steamcommunity/public/images/apps/",
)
FIELDS = ("icon", "icongray")
_PATTERN = re.compile(r"([0-9]+)/([0-9a-fA-F]{40}\.(?:jpg|jpeg|png|webp|gif))$")
_lock = threading.Lock()
_next_request = 0.0


def icon_path(appid, url):
    if not isinstance(url, str):
        return None
    for base in BASES:
        if url.startswith(base):
            match = _PATTERN.fullmatch(url[len(base):])
            if match and int(match[1]) == int(appid):
                return match[0]
    return None


def candidates(appid, url):
    path = icon_path(appid, url)
    if path is None:
        return []
    return list(dict.fromkeys([url] + [base + path for base in BASES]))


def _pace():
    global _next_request
    with _lock:
        now = time.monotonic()
        start = max(now, _next_request)
        _next_request = start + 0.1
    time.sleep(max(0, start - now))


def _image_header(data):
    return (data.startswith(b"\xff\xd8\xff")
            or data.startswith(b"\x89PNG\r\n\x1a\n")
            or data.startswith((b"GIF87a", b"GIF89a"))
            or (data.startswith(b"RIFF") and data[8:12] == b"WEBP"))


def probe(url):
    # Browser-like cross-origin Referer; never HEAD-only or trust HTTP 200 alone.
    _pace()
    request = Request(url, headers={
        "Referer": "https://h1g.jp/",
        "User-Agent": "Mozilla/5.0 (compatible; H1G-Steam-IconCheck/1.0)",
        "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*,*/*;q=0.8",
    })
    try:
        with urlopen(request, timeout=8) as response:
            if response.status not in (200, 206):
                return "http_" + str(response.status)
            if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                return "not_image"
            return "ok" if _image_header(response.read(32)) else "invalid_image_header"
    except HTTPError as e:
        code = e.code
        e.close()
        return "http_" + str(code)
    except (OSError, URLError, ValueError):
        return "network_error"


def resolve(appid, url):
    tried = {}
    for candidate in candidates(appid, url):
        result = probe(candidate)
        if result == "ok":
            return candidate, None
        tried[urlsplit(candidate).hostname] = result
        # Rate limiting / outage is inconclusive, not proof the image is missing.
        # Avoid multiplying the load when Steam asks us to slow down.
        if result == "http_429":
            break
    if not tried:
        return url, {"reason": "unsupported_or_empty_url"}
    hard = {"http_404", "http_410", "not_image", "invalid_image_header"}
    reason = "not_found_or_not_image" if all(v in hard for v in tried.values()) else "unverified"
    return url, {"reason": reason, "attempts": tried}


def validate(appid, rows):
    """Each distinct URL is probed once per app, including shared gray icons."""
    urls = list(dict.fromkeys(a.get(field) for a in rows for field in FIELDS
                              if isinstance(a.get(field), str) and a[field]))
    with ThreadPoolExecutor(max_workers=6) as executor:
        checked = dict(zip(urls, executor.map(lambda u: resolve(appid, u), urls)))
    rewritten = 0
    failed_fields = 0
    missing_fields = 0
    failures = []
    for row in rows:
        for field in FIELDS:
            url = row.get(field)
            if not isinstance(url, str) or not url:
                missing_fields += 1
                failed_fields += 1
                continue
            resolved, error = checked[url]
            if error is None:
                if resolved != url:
                    row[field] = resolved
                    rewritten += 1
            else:
                failed_fields += 1
    for url, (_, error) in checked.items():
        if error is not None:
            failures.append({"url": url, **error})
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checked_urls": len(urls),
        "verified_urls": len(urls) - len(failures),
        "rewritten_fields": rewritten,
        "unresolved_fields": failed_fields,
        "missing_fields": missing_fields,
        "failures": failures,
    }


def compare_schema(appid, previous, current):
    """Compare filename/hash per API achievement name, independently of CDN."""
    old = {a["name"]: a for a in previous}
    new = {a["name"]: a for a in current}
    result = {"same_hash": 0, "changed_hash": 0, "not_comparable": 0,
              "new_achievements": len(new.keys() - old.keys()),
              "removed_achievements": len(old.keys() - new.keys())}
    for name in old.keys() & new.keys():
        for field in FIELDS:
            before = icon_path(appid, old[name].get(field))
            after = icon_path(appid, new[name].get(field))
            if before is None or after is None:
                result["not_comparable"] += 1
            elif before.lower() == after.lower():
                result["same_hash"] += 1
            else:
                result["changed_hash"] += 1
    return result
