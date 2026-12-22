import os, json, time, argparse, re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen
from urllib.parse import urlencode

from iconcheck import validate, compare_schema
NOW = datetime.now(timezone.utc)
ROOT = "https://api.steampowered.com/ISteamUserStats/"
SOURCE = "https://raw.githubusercontent.com/h1g-company/h1g-steam-players/main/games.json"

def fetch(url, params=None):
    if params:
        url += "?" + urlencode(params)
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            if attempt == 2:
                raise RuntimeError(type(e).__name__) from None
            time.sleep(5 * (attempt + 1))

def save(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)

def collect(game, force_schema=False):
    appid, wiki = int(game["appid"]), game["wiki"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", wiki):
        raise ValueError("invalid wiki")
    path = Path("data") / (wiki + ".json")
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    schema_date = old.get("schema_updated_at")
    refresh = force_schema or not schema_date or old.get("appid") != appid or NOW - datetime.fromisoformat(schema_date) >= timedelta(days=7)
    if refresh:
        schema = fetch(ROOT + "GetSchemaForGame/v2/", {"key": os.environ["STEAM_API_KEY"], "appid": appid, "l": "japanese"})
        g = schema["game"]
        if "availableGameStats" not in g:
            raise ValueError("schema unavailable")
        achievements = g["availableGameStats"].get("achievements", [])
        schema_date = NOW.isoformat()
    else:
        achievements = old["achievements"]
    comparison = None
    if refresh and old.get("appid") == appid:
        comparison = compare_schema(appid, old.get("achievements", []), achievements)
        # Keep previously verified CDN URLs when the official hash is unchanged.
        from iconcheck import icon_path, FIELDS
        previous = {a["name"]: a for a in old.get("achievements", [])}
        for a in achievements:
            for field in FIELDS:
                before = previous.get(a["name"], {}).get(field)
                path_before = icon_path(appid, before)
                if path_before and path_before == icon_path(appid, a.get(field)):
                    a[field] = before
    rates = {}
    if achievements:
        time.sleep(1)
        result = fetch(ROOT + "GetGlobalAchievementPercentagesForApp/v2/", {"gameid": appid})
        rates = {a["name"]: a["percent"] for a in result["achievementpercentages"]["achievements"]}
        if not rates:
            raise ValueError("rates unavailable")
    rows = [{**a, "percent": rates.get(a["name"])} for a in achievements]
    payload = {"appid": appid, "wiki": wiki, "updated_at": NOW.isoformat(), "schema_updated_at": schema_date, "achievements": rows}
    check = old.get("icon_check")
    if refresh or not check:
        check = validate(appid, rows)
    payload["icon_check"] = check
    save(path, payload)
    archive = Path("archive") / NOW.strftime("%Y-%m") / (wiki + ".json")
    if not archive.exists():
        save(archive, {"appid": appid, "updated_at": NOW.isoformat(), "rates": rates})
    return len(rows), check, comparison

def audit(games, targeted):
    results = []
    for game in games:
        wiki, appid = game["wiki"], int(game["appid"])
        result = {"wiki": wiki, "appid": appid}
        try:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", wiki):
                raise ValueError("invalid wiki")
            path = Path("data") / (wiki + ".json")
            if not path.exists():
                result["status"] = "no_data"
            else:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["appid"] != appid:
                    result["status"] = "appid_mismatch"
                else:
                    rows = data["achievements"]
                    check = validate(appid, rows)
                    data["icon_check"] = check
                    save(path, data)
                    result.update({"count": len(rows), "icon_check": check,
                                   "status": "icon_warning" if check["unresolved_fields"]
                                   else "ok" if rows else "no_achievements"})
        except Exception as e:
            result.update({"status": "error", "error": type(e).__name__})
        results.append(result)
        print(wiki, result["status"], flush=True)
    from collections import Counter
    save("status/icon-audit-targeted.json" if targeted else "status/icon-audit.json",
         {"updated_at": datetime.now(timezone.utc).isoformat(),
          "total_checked_titles": len(games), "summary": dict(Counter(r["status"] for r in results)),
          "results": results})
    if all(r["status"] == "error" for r in results):
        raise SystemExit("All icon audit requests failed")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--wiki", default="")
    p.add_argument("--force-schema", action="store_true")
    p.add_argument("--audit-icons", action="store_true", help="Check and repair stored icons without changing rates")
    args = p.parse_args()
    games = fetch(SOURCE)
    requested = {w.strip() for w in args.wiki.split(",") if w.strip()}
    selected = [g for g in games if not requested or g["wiki"] in requested]
    if not selected:
        raise SystemExit("No matching games")
    if requested - {g["wiki"] for g in selected}:
        raise SystemExit("Unknown wiki slug")
    if args.audit_icons:
        audit(selected, bool(requested))
        return
    status = []
    for game in selected:
        try:
            n, check, comparison = collect(game, args.force_schema)
            result = {"wiki": game["wiki"], "status": "ok" if n else "no_achievements",
                      "count": n, "icon_status": "warning" if check["unresolved_fields"] else "ok",
                      "icon_check": {k: v for k, v in check.items() if k != "failures"}}
            if comparison is not None:
                result["schema_hash_comparison"] = comparison
            status.append(result)
        except Exception as e:
            status.append({"wiki": game["wiki"], "status": "error", "error": type(e).__name__})
        print(game["wiki"], status[-1]["status"],
              "icon_warning" if status[-1].get("icon_status") == "warning" else "", flush=True)
        time.sleep(1)
    save("status/latest-targeted.json" if requested else "status/latest.json", {"updated_at": NOW.isoformat(), "total_registered": len(games), "results": status})
    if all(s["status"] == "error" for s in status):
        raise SystemExit("All requests failed")

if __name__ == "__main__":
    main()
