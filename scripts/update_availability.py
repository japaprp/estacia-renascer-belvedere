from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import urlopen
from zoneinfo import ZoneInfo


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def parse_event_range(event: Dict, calendar_time_zone: ZoneInfo) -> Optional[Tuple[date, date]]:
    start = event.get("start", {})
    end = event.get("end", {})

    if "date" in start and "date" in end:
        start_day = date.fromisoformat(start["date"])
        end_exclusive = date.fromisoformat(end["date"])
        if end_exclusive <= start_day:
            end_exclusive = start_day + timedelta(days=1)
        return start_day, end_exclusive

    if "dateTime" in start and "dateTime" in end:
        start_dt = parse_datetime(start["dateTime"]).astimezone(calendar_time_zone)
        end_dt = parse_datetime(end["dateTime"]).astimezone(calendar_time_zone)
        start_day = start_dt.date()
        end_exclusive = end_dt.date()

        if end_dt.time() != time(0, 0):
            end_exclusive += timedelta(days=1)
        if end_exclusive <= start_day:
            end_exclusive = start_day + timedelta(days=1)

        return start_day, end_exclusive

    return None


def fetch_events(
    calendar_id: str,
    api_key: str,
    time_min: str,
    time_max: str,
    calendar_time_zone: str,
) -> List[Dict]:
    base = f"https://www.googleapis.com/calendar/v3/calendars/{quote(calendar_id, safe='')}/events"
    events: List[Dict] = []
    page_token: Optional[str] = None

    while True:
        params = {
            "key": api_key,
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": "2500",
            "fields": "nextPageToken,items(status,start,end)",
            "timeMin": time_min,
            "timeMax": time_max,
            "timeZone": calendar_time_zone,
        }
        if page_token:
            params["pageToken"] = page_token

        url = f"{base}?{urlencode(params)}"
        try:
            with urlopen(url, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise RuntimeError(f"Google Calendar API HTTP {exc.code}") from None
        except URLError as exc:
            raise RuntimeError(f"Google Calendar API network error: {exc.reason}") from exc

        events.extend(payload.get("items") or [])
        page_token = payload.get("nextPageToken")
        if not page_token:
            break

    return events


def write_outputs(project_root: Path, payload: Dict) -> None:
    output_path = project_root / "availability.json"
    output_js_path = project_root / "availability.js"

    public_keys = ("updatedAt", "updatedAtLocal", "source", "sourceTimeZone", "rangeStart", "rangeEndExclusive", "blockedDates")
    payload = {key: payload[key] for key in public_keys if key in payload}
    json_payload = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    js_payload = (
        "window.__ESTANCIA_AVAILABILITY__ = "
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + ";\n"
    )

    output_path.write_text(json_payload, encoding="utf-8")
    output_js_path.write_text(js_payload, encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Update the public availability snapshot.")
    parser.add_argument(
        "--require-remote",
        action="store_true",
        help="Fail without both Google Calendar settings; leave existing snapshots untouched.",
    )
    require_remote = parser.parse_args(argv).require_remote
    api_key = os.getenv("GOOGLE_CALENDAR_API_KEY", "").strip()
    calendar_id = os.getenv("GOOGLE_CALENDAR_ID", "").strip()
    calendar_time_zone_name = os.getenv("GOOGLE_CALENDAR_TIMEZONE", "America/Sao_Paulo").strip() or "America/Sao_Paulo"
    if require_remote and (not api_key or not calendar_id):
        print("Remote update required: missing Google Calendar credentials; snapshots unchanged", file=sys.stderr)
        return 2

    project_root = Path(__file__).resolve().parents[1]

    if not api_key or not calendar_id:
        existing_json = project_root / "availability.json"
        if existing_json.exists():
            payload = json.loads(existing_json.read_text(encoding="utf-8"))
            write_outputs(project_root, payload)
            print("Skipping remote update: missing Google Calendar credentials")
            print("Regenerated availability.js from existing availability.json")
            return 0

        print("Skipping update: missing Google Calendar credentials")
        return 0

    try:
        calendar_time_zone = ZoneInfo(calendar_time_zone_name)
    except Exception:
        calendar_time_zone_name = "America/Sao_Paulo"
        calendar_time_zone = ZoneInfo(calendar_time_zone_name)

    today = datetime.now(calendar_time_zone).date()
    range_start = datetime.combine(today - timedelta(days=365), time.min, tzinfo=calendar_time_zone)
    range_end = datetime.combine(today + timedelta(days=730), time.min, tzinfo=calendar_time_zone)

    events = fetch_events(
        calendar_id,
        api_key,
        iso_utc(range_start),
        iso_utc(range_end),
        calendar_time_zone_name,
    )

    blocked_dates = set()

    for event in events:
        if event.get("status") == "cancelled":
            continue

        parsed = parse_event_range(event, calendar_time_zone)
        if not parsed:
            continue

        start_day, end_exclusive = parsed
        day = max(start_day, range_start.date())
        while day < min(end_exclusive, range_end.date()):
            date_str = day.isoformat()
            blocked_dates.add(date_str)
            day += timedelta(days=1)

    sorted_dates = sorted(blocked_dates)

    payload = {
        "updatedAt": iso_utc(datetime.now(timezone.utc)),
        "updatedAtLocal": datetime.now(calendar_time_zone).replace(microsecond=0).isoformat(),
        "source": "availability-snapshot",
        "sourceTimeZone": calendar_time_zone_name,
        "blockedDates": sorted_dates,
        "rangeStart": range_start.date().isoformat(),
        "rangeEndExclusive": range_end.date().isoformat(),
    }

    write_outputs(project_root, payload)

    print(f"Wrote {len(sorted_dates)} blocked dates to {project_root / 'availability.json'}")
    print(f"Wrote public availability snapshot to {project_root / 'availability.js'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
