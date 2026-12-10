#!/usr/bin/env python3
"""Telegram alert when the Sagrada Familia guided visit in Spanish plus the Nativity tower opens up.

Reads tickets.sagradafamilia.org's public Clorian catalogue, the same calls the shop page makes,
and posts each newly found slot once through @PlatanosServicesBot.

  (no flag)    scan every day the shop sells
  --weekends   scan weekends only, where cancellations matter
  --release    one request: scan everything only when the shop's last sellable day moved
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
# Outside appdata/, which containers create as root.
STATE = pathlib.Path.home() / ".local" / "state" / "sagrada-familia-watch.json"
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
WEEKDAY_EARLIEST_VISIT = "16:30"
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


def last_sellable_day(headers):
    product = fetch(f"{API}/catalog/salesGroups/{SALES_GROUP}/product/{PRODUCT}", headers)
    return dt.date.fromisoformat(product["calendarEnd"][:10])


def open_events(headers, venue, day, capacity):
    query = urllib.parse.urlencode({"salesGroupId": SALES_GROUP, "productId": PRODUCT, "venueId": venue,
                                    "startDateFrom": day, "startDateTo": day, "timeZone": "Europe/Madrid"})
    data = fetch(f"{API}/catalog/events/available?{query}", headers)
    return [e for e in data if isinstance(e, dict) and e.get("venueCapacityId") == capacity
            and e.get("status") == "enabled" and e.get("totalAvailability", 0) >= PEOPLE]


def find_slots(headers, days):
    slots = {}
    for day in days:
        weekend = day.weekday() >= 5
        visits = [v for v in open_events(headers, GUIDED_VENUE, day.isoformat(), SPANISH)
                  if weekend or v["startDatetime"][11:16] >= WEEKDAY_EARLIEST_VISIT]
        towers = open_events(headers, TOWER_VENUE, day.isoformat(), NATIVITY) if visits else []
        for visit in visits:
            start = dt.datetime.fromisoformat(visit["startDatetime"])
            for tower in towers:
                tower_start = dt.datetime.fromisoformat(tower["startDatetime"])
                if TOWER_OFFSET_MINUTES[0] <= (tower_start - start).total_seconds() / 60 <= TOWER_OFFSET_MINUTES[1]:
                    slots[f"{day} {start:%H:%M}"] = (
                        f"{WEEKDAYS[day.weekday()]} {day:%d/%m}: visita {start:%H:%M} "
                        f"({visit['totalAvailability']} plazas), torre {tower_start:%H:%M} "
                        f"({tower['totalAvailability']} plazas)")
        time.sleep(0.3)
    return slots


def send_telegram(text):
    token = env_value("TELEGRAM_BOT_SERVICES")
    body = urllib.parse.urlencode({"chat_id": env_value("WALLA_TELEGRAM_CHAT"), "text": text,
                                   "disable_web_page_preview": "true"}).encode()
    fetch(f"https://api.telegram.org/bot{token}/sendMessage", {}, "POST", body)


def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"seen": [], "last_day": None}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    state = load_state()
    headers = clorian_headers()
    last_day = last_sellable_day(headers)
    previous_last_day = state["last_day"]
    state["last_day"] = last_day.isoformat()

    if mode == "--release" and previous_last_day in (None, last_day.isoformat()):
        save_state(state)
        return

    tomorrow = dt.date.today() + dt.timedelta(days=1)
    days = [tomorrow + dt.timedelta(days=n) for n in range((last_day - tomorrow).days + 1)]
    if mode == "--weekends":
        days = [d for d in days if d.weekday() >= 5]
    slots = find_slots(headers, days)

    seen = set(state["seen"])
    new = [text for key, text in sorted(slots.items()) if key not in seen]
    header = "Sagrada Familia: guía en español + Torre del Nacimiento para 2"
    if mode == "--release":
        header += f"\nLa web ya vende hasta el {last_day:%d/%m/%Y}"
    if new:
        send_telegram(header + "\n\n" + "\n".join(new) + f"\n\n{SHOP_URL}")
    elif mode == "--release":
        send_telegram(header + "\n\nNada libre que os sirva en las fechas nuevas; sigo mirando.")

    # Forget slots that sold out again in the scanned days, so a reopening is announced.
    scanned = {d.isoformat() for d in days}
    state["seen"] = sorted({k for k in seen if k[:10] not in scanned} | set(slots))
    save_state(state)
    print(f"{dt.datetime.now():%F %T} {mode or 'full'} until {last_day}, open {len(slots)}, new {len(new)}")


if __name__ == "__main__":
    main()
