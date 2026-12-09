#!/usr/bin/env python3
"""Telegram alert when the Sagrada Familia guided visit in Spanish plus the Nativity tower opens up.

Reads tickets.sagradafamilia.org's public Clorian catalogue, the same calls the shop page makes,
and posts each newly found slot once through @PlatanosServicesBot.
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
STATE = REPO / "appdata" / "sagrada-familia-watch" / "seen.json"
SHOP_URL = "https://tickets.sagradafamilia.org/es/1-individual/4779-sagrada-familia-con-guia-y-visita-a-las-torres"

API = "https://services.clorian.com"
FRONTEND_KEY = "thesagradafamiliafrontendoftomorrow"
POS = "649"
SALES_GROUP, PRODUCT = 1, 4779
GUIDED_VENUE, TOWER_VENUE = 1783, 1784
SPANISH, NATIVITY = 1966, 1965
# The shop only offers a tower slot 90-91 minutes after the guided visit starts.
TOWER_OFFSET_MINUTES = (90, 91)

PEOPLE = 2
WEEKDAY_EARLIEST_VISIT = "16:00"
WEEKDAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def env_value(key):
    for line in (REPO / ".env").read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == key:
            return value.strip().strip('"').strip("'")
    sys.exit(f"{key} missing in .env")


def fetch(url, headers, method="GET", body=None):
    last_error = None
    for _ in range(3):
        try:
            request = urllib.request.Request(url, headers=headers, method=method, data=body)
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except Exception as error:
            last_error = error
            time.sleep(2)
    raise last_error


def clorian_headers():
    headers = {"Accept": "application/json", "Content-Type": "application/json", "pos": POS, "User-Agent": "Mozilla/5.0"}
    token = fetch(f"{API}/user/api/oauth/token?secretKey={FRONTEND_KEY}",
                  {**headers, "Origin": "https://tickets.sagradafamilia.org"}, "POST")["access_token"]
    return {**headers, "Authorization": f"Bearer {token}"}


def open_events(headers, venue, day, capacity):
    query = urllib.parse.urlencode({"salesGroupId": SALES_GROUP, "productId": PRODUCT, "venueId": venue,
                                    "startDateFrom": day, "startDateTo": day, "timeZone": "Europe/Madrid"})
    data = fetch(f"{API}/catalog/events/available?{query}", headers)
    return [e for e in data if isinstance(e, dict) and e.get("venueCapacityId") == capacity
            and e.get("status") == "enabled" and e.get("totalAvailability", 0) >= PEOPLE]


def find_slots(headers):
    product = fetch(f"{API}/catalog/salesGroups/{SALES_GROUP}/product/{PRODUCT}", headers)
    last_day = dt.date.fromisoformat(product["calendarEnd"][:10])
    day = dt.date.today() + dt.timedelta(days=1)
    slots = {}
    while day <= last_day:
        weekend = day.weekday() >= 5
        visits = [v for v in open_events(headers, GUIDED_VENUE, day.isoformat(), SPANISH)
                  if weekend or v["startDatetime"][11:16] >= WEEKDAY_EARLIEST_VISIT]
        towers = open_events(headers, TOWER_VENUE, day.isoformat(), NATIVITY) if visits else []
        for visit in visits:
            start = dt.datetime.fromisoformat(visit["startDatetime"])
            for tower in towers:
                tower_start = dt.datetime.fromisoformat(tower["startDatetime"])
                if TOWER_OFFSET_MINUTES[0] <= (tower_start - start).total_seconds() / 60 <= TOWER_OFFSET_MINUTES[1]:
                    key = f"{day} {start:%H:%M}"
                    slots[key] = (f"{WEEKDAYS[day.weekday()]} {day:%d/%m}: visita {start:%H:%M} "
                                  f"({visit['totalAvailability']} plazas), torre {tower_start:%H:%M} "
                                  f"({tower['totalAvailability']} plazas)")
        day += dt.timedelta(days=1)
        time.sleep(0.3)
    return slots, last_day


def send_telegram(text):
    token = env_value("TELEGRAM_BOT_SERVICES")
    body = urllib.parse.urlencode({"chat_id": env_value("WALLA_TELEGRAM_CHAT"), "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    fetch(f"https://api.telegram.org/bot{token}/sendMessage", {}, "POST", body)


def main():
    slots, last_day = find_slots(clorian_headers())
    seen = set(json.loads(STATE.read_text())) if STATE.exists() else set()
    new = [text for key, text in sorted(slots.items()) if key not in seen]
    if new:
        send_telegram("Sagrada Familia: guía en español + Torre del Nacimiento para 2\n\n"
                      + "\n".join(new) + f"\n\n{SHOP_URL}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    # Forget slots that sold out again, so a reopening is announced.
    STATE.write_text(json.dumps(sorted(slots)))
    print(f"{dt.datetime.now():%F %T} calendar until {last_day}, open {len(slots)}, new {len(new)}")


if __name__ == "__main__":
    main()
