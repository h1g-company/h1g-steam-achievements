import os, json, time, argparse, re
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import urlopen
from urllib.parse import urlencode

KEY = os.environ["STEAM_API_KEY"]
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

def collect(game):
    appid, wiki = int(game["appid"]), game["wiki"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", wiki):
        raise ValueError("invalid wiki")
    path = Path("data") / (wiki + ".json")
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    schema_date = old.get("schema_updated_at")
    refresh = not schema_date or old.get("appid") != appid or NOW - datetime.fromisoformat(schema_date) >= timedelta(days=7)
    if refresh:
        schema = fetch(ROOT + "GetSchemaForGame/v2/", {"key": KEY, "appid": appid, "l": "japanese"})
        g = schema["game"]
        if "availableGameStats" not in g:
            raise ValueError("schema unavailable")
        achievements = g["availableGameStats"].get("achievements", [])
        schema_date = NOW.isoformat()
    else:
        achievements = old["achievements"]
    rates = {}
    if achievements:
        time.sleep(1)
        result = fetch(ROOT + "GetGlobalAchievementPercentagesForApp/v2/", {"gameid": appid})
        rates = {a["name"]: a["percent"] for a in result["achievementpercentages"]["achievements"]}
        if not rates:
            raise ValueError("rates unavailable")
    rows = [{**a, "percent": rates.get(a["name"])} for a in achievements]
    payload = {"appid": appid, "wiki": wiki, "updated_at": NOW.isoformat(), "schema_updated_at": schema_date, "achievements": rows}
    save(path, payload)
    archive = Path("archive") / NOW.strftime("%Y-%m") / (wiki + ".json")
    if not archive.exists():
        save(archive, {"appid": appid, "updated_at": NOW.isoformat(), "rates": rates})
    return len(rows)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--wiki", default="")
    args = p.parse_args()
    games = fetch(SOURCE)
    selected = [g for g in games if not args.wiki or g["wiki"] == args.wiki]
    if not selected:
        raise SystemExit("No matching games")
    status = []
    for game in selected:
        try:
            n = collect(game)
            status.append({"wiki": game["wiki"], "status": "ok" if n else "no_achievements", "count": n})
        except Exception as e:
            status.append({"wiki": game["wiki"], "status": "error", "error": type(e).__name__})
        print(game["wiki"], status[-1]["status"], flush=True)
        time.sleep(1)
    save("status/latest.json", {"updated_at": NOW.isoformat(), "total_registered": len(games), "results": status})
    if all(s["status"] == "error" for s in status):
        raise SystemExit("All requests failed")

if __name__ == "__main__":
    main()
