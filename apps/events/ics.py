"""Events as iCalendar text, for calendar apps."""

from datetime import timedelta, timezone as dt_tz

from apps.core.rich_text import plain_text


def _escape(text):
    return (str(text).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r", "").replace("\n", "\\n"))


def _stamp(value):
    return value.astimezone(dt_tz.utc).strftime("%Y%m%dT%H%M%SZ")


def _fold(line):
    """Lines may be 75 bytes at most. Longer ones continue after a space."""
    parts, current = [], ""
    for char in line:
        if len((current + char).encode()) > 75:
            parts.append(current)
            current = " "
        current += char
    return "\r\n".join([*parts, current])


def _event_lines(event, base_url):
    # Calendar apps differ in how they show STATUS, and some ignore it.
    title = event.title
    if event.status != event.Status.SCHEDULED:
        title = f"{event.get_status_display()}: {title}"
    end = event.end_datetime or (event.start_datetime + timedelta(hours=2))

    lines = [
        "BEGIN:VEVENT",
        f"UID:{event.pk}@oilregion",
        f"DTSTAMP:{_stamp(event.updated_at)}",
        f"LAST-MODIFIED:{_stamp(event.updated_at)}",
        f"DTSTART:{_stamp(event.start_datetime)}",
        f"DTEND:{_stamp(end)}",
        f"SUMMARY:{_escape(title)}",
        f"URL:{base_url}{event.get_absolute_url()}",
    ]
    if event.location_display:
        lines.append(f"LOCATION:{_escape(event.location_display)}")
    if event.description:
        lines.append(f"DESCRIPTION:{_escape(plain_text(event.description)[:500])}")
    if event.status == event.Status.CANCELLED:
        lines.append("STATUS:CANCELLED")
    elif event.status == event.Status.POSTPONED:
        lines.append("STATUS:TENTATIVE")
    lines.append("END:VEVENT")
    return lines


def calendar_text(events, base_url="", name=""):
    """
    A calendar of these events. Give it a name if people will subscribe to it,
    which also asks their app to check for changes twice a day.
    """
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Oil Region Creative Hub//Events//EN",
        "CALSCALE:GREGORIAN",
    ]
    if name:
        lines += [
            "METHOD:PUBLISH",
            f"X-WR-CALNAME:{_escape(name)}",
            "REFRESH-INTERVAL;VALUE=DURATION:PT12H",
            "X-PUBLISHED-TTL:PT12H",
        ]
    for event in events:
        lines += _event_lines(event, base_url)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"
