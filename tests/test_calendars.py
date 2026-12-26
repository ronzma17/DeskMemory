"""Reading calendars (ics.py, calendars.py), against small servers of our own."""
from datetime import date, datetime, timedelta, timezone

import pytest

from deskmemory import calendars, ics
from deskmemory.mailbox import Gone, Refused

from fake_calendar import BERLIN, SECRET, Cloud, event, file

TODAY = datetime.combine(date.today(), datetime.min.time())


def day(n: int, hour: int = 0, minute: int = 0) -> datetime:
    return TODAY + timedelta(n, hours=hour, minutes=minute)


@pytest.fixture
def cloud(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    there = Cloud()
    monkeypatch.setattr(calendars, "ICLOUD", there.site)
    real = calendars.urllib.request.urlopen

    def urlopen(question, timeout=None):
        question.full_url = question.full_url.replace("https://calendar.google.com/", there.site)
        return real(question, timeout=timeout)
    monkeypatch.setattr(calendars.urllib.request, "urlopen", urlopen)
    yield there
    there.close()


def here(year, month, day, hour, minute, ahead) -> datetime:
    """What this computer's clock says when it is that late in a place that is so many hours ahead of UTC."""
    return datetime(year, month, day, hour, minute, tzinfo=timezone(timedelta(hours=ahead))).astimezone().replace(tzinfo=None)


def times(raw: str, first: datetime, last: datetime) -> list[tuple]:
    text = "\r\n".join(["BEGIN:VCALENDAR", *BERLIN.split("\n"), *raw.strip().split("\n"), "END:VCALENDAR"])
    return [(x["at"], x["until"]) for x in ics.Calendar(text.encode()).between(first, last)]


# ---- the file --------------------------------------------------------------------------------
def test_the_lines_of_a_file():
    raw = ("BEGIN:VCALENDAR\r\nX-WR-CALNAME:Mia\\, home\r\nBEGIN:VEVENT\r\nDTSTART:20261230T220000Z\r\nDTEND:20261230T230000Z\r\nUID:1\r\n"
           "SUMMARY:牙医\\; 复诊\r\nDESCRIPTION:Bring the X-ray.\\nSecond floor \\\\ left\r\nLOCATION:Main St 1\r\n"
           'ATTENDEE;CN="Lin; Qing";PARTSTAT=ACCEPTED;X-NUM-GUESTS=0:mailto:linqing@example.com\r\nORGANIZER;CN=Mia:mailto:mia@example.com\r\n'
           "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:This is an event reminder\r\nTRIGGER:-PT30M\r\nEND:VALARM\r\nEND:VEVENT\r\n"
           "BEGIN:VEVENT\r\nSUMMARY:Without a time\r\nUID:2\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").encode()
    for n in (raw.index("复".encode()) + 1, raw.index(b"X-ray")):                         # cut in the middle of a character, and of a word
        raw = raw[:n] + b"\r\n " + raw[n:]
    it = ics.Calendar(raw)
    one, = it.events
    assert (it.name, one["title"], one["notes"], one["where"]) == ("Mia, home", "牙医; 复诊", "Bring the X-ray.\nSecond floor \\ left", "Main St 1")
    assert [(p["name"], p["address"], p["says"], p["asks"]) for p in one["people"]] == [
        ("Lin; Qing", "linqing@example.com", "ACCEPTED", False), ("Mia", "mia@example.com", "", True)]
    assert ics.Calendar(b"").events == ics.Calendar(b"BEGIN:VEVENT\nEND:VCALENDAR\nDTSTART:x").events == []


def test_times_of_another_place():
    """At nine in Berlin, in summer and in winter: the file says when the clocks change there."""
    event = "BEGIN:VEVENT\nDTSTART;TZID=Europe/Berlin:{}T090000\nDTEND;TZID=Europe/Berlin:{}T103000\nUID:1\nSUMMARY:x\nEND:VEVENT"
    for d, ahead in (("20260715", 2), ("20261215", 1), ("20260329", 2), ("20260328", 1), ("20261025", 1), ("20261024", 2), ("19700601", 1)):
        year, month, n = int(d[:4]), int(d[4:6]), int(d[6:])
        at = here(year, month, n, 9, 0, ahead)
        assert times(event.format(d, d), at - timedelta(1), at + timedelta(1)) == [(at, at + timedelta(minutes=90))], d
    # A name that the file doesn't explain: from the system if it knows it, otherwise by this computer's clock.
    odd = "BEGIN:VEVENT\nDTSTART;TZID=Nowhere/At all:20261215T090000\nDURATION:PT45M\nUID:1\nEND:VEVENT"
    assert times(odd, datetime(2026, 12, 15), datetime(2026, 12, 16)) == [(datetime(2026, 12, 15, 9), datetime(2026, 12, 15, 9, 45))]


def test_whole_days():
    rows = "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261230\nDTEND;VALUE=DATE:20270102\nUID:1\nSUMMARY:Trip\nEND:VEVENT\nBEGIN:VEVENT\nDTSTART;VALUE=DATE:20261231\nUID:2\nEND:VEVENT"
    trip, eve = (date(2026, 12, 30), date(2027, 1, 2)), (date(2026, 12, 31), date(2027, 1, 1))
    assert times(rows, datetime(2026, 12, 30), datetime(2026, 12, 31)) == [trip]
    assert times(rows, datetime(2026, 12, 31), datetime(2027, 1, 1)) == [trip, eve]
    assert times(rows, datetime(2027, 1, 1), datetime(2027, 1, 2)) == [trip] and times(rows, datetime(2027, 1, 2), datetime(2027, 1, 3)) == []


def test_what_repeats():
    """Every Tuesday and Thursday at nine in Berlin. One was left out, one moved to Friday, one called off."""
    rows = """BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261201T090000
DTEND;TZID=Europe/Berlin:20261201T100000
RRULE:FREQ=WEEKLY;UNTIL=20261222T080000Z;BYDAY=TU,TH
EXDATE;TZID=Europe/Berlin:20261203T090000
UID:1
SUMMARY:Class
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261211T140000
DTEND;TZID=Europe/Berlin:20261211T150000
RECURRENCE-ID;TZID=Europe/Berlin:20261210T090000
UID:1
SUMMARY:Class (moved)
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20261217T090000
DTEND;TZID=Europe/Berlin:20261217T100000
RECURRENCE-ID;TZID=Europe/Berlin:20261217T090000
STATUS:CANCELLED
UID:1
END:VEVENT"""
    at = [here(2026, 12, d, h, 0, 1) for d, h in ((1, 9), (8, 9), (11, 14), (15, 9), (22, 9))]
    assert times(rows, datetime(2026, 11, 1), datetime(2027, 3, 1)) == [(x, x + timedelta(hours=1)) for x in at]
    it = ics.Calendar(("BEGIN:VCALENDAR\n" + BERLIN + "\n" + rows + "\nEND:VCALENDAR").encode())
    for x in it.between(datetime(2026, 11, 1), datetime(2027, 3, 1)):
        assert x["repeats"] and it.one("1", x["which"])["at"] == x["at"]
    assert it.one("1", "20261210T080000Z")["title"] == "Class (moved)" and it.one("1", "20261203T080000Z") is None is it.one("1", "20261217T080000Z")


@pytest.mark.parametrize("rule, days", [
    ("FREQ=DAILY;INTERVAL=3", "0101 0104 0107 0110"),
    ("FREQ=WEEKLY;INTERVAL=2;WKST=SU;BYDAY=TH,SA", "0101 0103 0115 0117"),
    ("FREQ=MONTHLY;BYMONTHDAY=-1", "0101 0131 0228 0331"),
    ("FREQ=MONTHLY;BYDAY=2TU", "0101 0113 0210 0310"),
    ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", "0101 0130 0227 0331"),
    ("FREQ=YEARLY;BYMONTH=11;BYDAY=4TH", "0101 1126"),
    ("FREQ=YEARLY;BYDAY=-1FR", "0101 1225"),
    ("FREQ=DAILY;COUNT=3", "0101 0102 0103"),
    ("FREQ=MONTHLY;RSCALE=GREGORIAN;SKIP=OMIT", "0101 0201 0301 0401"),
    ("FREQ=YEARLY;RSCALE=CHINESE", "0101"), ("FREQ=HOURLY", "0101"), ("FREQ=WEEKLY;BYDAY=XX", "0101"),       # that we don't know: the first one
])
def test_rules(rule, days):
    rows = f"BEGIN:VEVENT\nDTSTART;VALUE=DATE:20260101\nRRULE:{rule}\nUID:1\nEND:VEVENT"
    assert " ".join(f"{a:%m%d}" for a, _ in times(rows, datetime(2026, 1, 1), datetime(2027, 1, 1))[:4]) == days


def test_the_31st_and_the_29th_of_february():
    rows = "BEGIN:VEVENT\nDTSTART;VALUE=DATE:20240131\nRRULE:FREQ=MONTHLY\nUID:1\nEND:VEVENT\nBEGIN:VEVENT\nDTSTART;VALUE=DATE:20240229\nRRULE:FREQ=YEARLY\nUID:2\nEND:VEVENT"
    assert [f"{a:%y%m%d}" for a, _ in times(rows, datetime(2024, 1, 1), datetime(2024, 6, 1))] == ["240131", "240229", "240331", "240531"]
    assert [f"{a:%y%m%d}" for a, _ in times(rows, datetime(2028, 2, 1), datetime(2028, 3, 1))] == ["280229"]


def test_a_night_shift_ends_at_six_when_the_clocks_change():
    rows = """BEGIN:VEVENT
DTSTART;TZID=Europe/Berlin:20260301T220000
DTEND;TZID=Europe/Berlin:20260302T060000
RRULE:FREQ=DAILY
UID:1
END:VEVENT"""
    at, until = here(2026, 3, 28, 22, 0, 1), here(2026, 3, 29, 6, 0, 2)
    assert (at, until) in times(rows, at - timedelta(hours=1), at + timedelta(hours=1))
    # A flight leaves by one clock and lands by another.
    flight = "BEGIN:VEVENT\nDTSTART;TZID=Europe/Berlin:20261215T100000\nDTEND:20261215T200000Z\nUID:1\nEND:VEVENT"
    assert times(flight, datetime(2026, 12, 14), datetime(2026, 12, 17)) == [(here(2026, 12, 15, 10, 0, 1), here(2026, 12, 15, 20, 0, 0))]


# ---- a search --------------------------------------------------------------------------------
def test_google(cloud):
    declined = "ATTENDEE;PARTSTAT=DECLINED;CN=Mia:mailto:mia@example.com"
    address = cloud.google(
        "mia@example.com", event("1", "牙医", day(2, 14), timedelta(minutes=45), "LOCATION:Main St 1", "DESCRIPTION:带上 X 光片。<br>二楼"),
        event("2", "Rent", (TODAY - timedelta(200)).date(), timedelta(1), "RRULE:FREQ=MONTHLY"), event("3", "Team lunch", day(2, 12), timedelta(hours=1), declined),
        event("4", "Focus", day(2, 9), timedelta(hours=2), "TRANSP:TRANSPARENT"), event("5", "Dentist", day(-100, 10)), event("6", "Trip", day(40).date(), timedelta(3)),
        name="mia@example.com")
    look = calendars.Google(calendars.google_address(address))
    assert look.check() == "mia@example.com"
    d = f"{calendars.WEEK[day(2).weekday()]} {day(2):%Y-%m-%d}"
    found = look.search("", day(2).timestamp(), day(3).timestamp())
    assert [x["text"] for x in found["items"] if "Rent" not in x["text"]] == [
        f"{d} 09:00-11:00: Focus (marked as free)", f"{d} 12:00-13:00: Team lunch (the user declined)", f"{d} 14:00-14:45: 牙医, Main St 1"]
    assert found["days"] == (f"{day(2):%Y-%m-%d}",) * 2
    # Without days it is the next two weeks, for words a year back and ahead, and one that repeats comes once: the next one.
    assert {x["title"] for x in look.search()["items"]} >= {"牙医", "Team lunch", "Focus"} and "Trip" not in str(look.search())
    assert [x["title"] for x in look.search("dentist")["items"]] == ["Dentist"]
    rent, = look.search("rent")["items"]
    assert "(repeats)" in rent["text"] and (TODAY - timedelta(1)).strftime("%Y-%m-%d") < rent["text"][4:14] < (TODAY + timedelta(32)).strftime("%Y-%m-%d")
    # Every word counts, wherever it is. The ones with more of them come first, and alone.
    assert [x["title"] for x in look.search("main 牙医 st")["items"]] == ["牙医"] and look.search("rice")["found"] == 0       # not in "price"
    x = look.read(look.search("牙医")["items"][0]["ref"])
    assert (x["title"], x["when"], x["where"], x["text"]) == ("牙医", f"{d} 14:00-14:45", "Main St 1", "带上 X 光片。\n二楼")
    assert look.read(rent["ref"])["how"] == "FREQ=MONTHLY"
    assert len([x for x in cloud.asked if x[0] == "GET"]) == 1                                      # one file, read once
    for ref in ("", "x", "20261230 nobody", "20261230T000000Z 1"):
        with pytest.raises(Gone):
            look.read(ref)


def test_the_addresses_of_google():
    good = f"https://calendar.google.com/calendar/ical/mia%40example.com/{SECRET}/basic.ics"
    assert calendars.google_address(f" <{good}>\n") == calendars.google_address(good.replace("https://calendar", "http://www")) == good
    for bad in ("", "mia@example.com", good.replace(SECRET, "public"), good.replace("google.com", "example.com"), good + "?x=1", good.replace("https://", "https://x@"),
                "https://calendar.google.com/calendar/embed?src=mia%40example.com", good.replace("basic.ics", "../basic.ics")):
        assert calendars.google_address(bad) == "", bad


def test_a_secret_address_that_was_reset(cloud):
    address = cloud.google("mia@example.com", event("1", "x", day(1, 9)))
    cloud.files.clear()
    with pytest.raises(Refused):
        calendars.Google(address).check()
    cloud.away = True
    with pytest.raises(OSError):
        calendars.Google(address).check()
    cloud.away, cloud.files[address.partition(".com")[2]] = False, b"<html>Sign in</html>"
    with pytest.raises(ConnectionError):
        calendars.Google(address).check()


def test_icloud(cloud):
    cloud.icloud("Home", event("a", "Dentist", day(2, 14)), event("b", "Yoga", day(-30, 18), timedelta(hours=1), "RRULE:FREQ=WEEKLY"))
    cloud.icloud("Work", event("c", "Review", day(2, 10), timedelta(hours=1), "ORGANIZER;CN=Omar;EMAIL=omar@example.com:/7/principal/",
                               "ATTENDEE;CN=Mia;EMAIL=mia@example.com;PARTSTAT=TENTATIVE:/42/principal/", "ATTENDEE;CN=Zoe;PARTSTAT=ACCEPTED:mailto:zoe@example.com"))
    cloud.icloud("tasks")
    look = calendars.ICloud("mia@example.com", "abcd-efgh-ijkl-mnop")
    home = look.check()
    assert home == f"{cloud.site}42/calendars/"
    found = look.search("", day(2).timestamp(), day(3).timestamp())
    d = f"{calendars.WEEK[day(2).weekday()]} {day(2):%Y-%m-%d}"
    assert [x["text"] for x in found["items"] if x["title"] != "Yoga"] == [f"{d} 10:00-11:00: Review (Work; tentative)", f"{d} 14:00-15:00: Dentist (Home)"]
    yoga, = look.search("yoga")["items"]
    assert yoga["text"].endswith("(Home; repeats)")
    x = look.read(look.search("review")["items"][0]["ref"])
    assert (x["who"], x["guests"], x["calendar"], x["marks"]) == ("Omar", [("Mia", "maybe"), ("Zoe", "yes")], "Work", ["tentative"])
    # The next question needn't ask where the calendars are. Reminders are never asked for.
    cloud.asked.clear()
    look = calendars.ICloud("mia@example.com", "abcd-efgh-ijkl-mnop", home)
    assert look.read(yoga["ref"])["title"] == "Yoga"
    assert look.search("dentist")["found"] == 1
    assert [(x[0], x[1]) for x in cloud.asked if x[0] != "REPORT"] == [("GET", "/42/calendars/home/b.ics"), ("PROPFIND", "/42/calendars/")]
    assert {x[1] for x in cloud.asked if x[0] == "REPORT"} == {"/42/calendars/home/", "/42/calendars/work/"}
    # One that doesn't open doesn't stop the others.
    cloud.closed = {"/42/calendars/work/"}
    assert [x["title"] for x in look.search("", day(2).timestamp(), day(3).timestamp())["items"] if x["title"] != "Yoga"] == ["Dentist"]
    cloud.closed.add("/42/calendars/home/")
    with pytest.raises(OSError):
        look.search("dentist")


def test_icloud_that_says_no(cloud):
    with pytest.raises(Refused):
        calendars.ICloud("mia@example.com", "usual-password").check()
    cloud.away = True
    with pytest.raises(OSError):
        calendars.ICloud("mia@example.com", "abcd-efgh-ijkl-mnop").check()
    # The password goes to Apple and to nobody else.
    cloud.away, cloud.moved, cloud.asked = False, "https://caldav.example.com/", []
    with pytest.raises(ConnectionError):
        calendars.ICloud("mia@example.com", "abcd-efgh-ijkl-mnop").check()
    assert len(cloud.asked) == 1
    cloud.moved = "/42/principal/"
    assert calendars.ICloud("mia@example.com", "abcd-efgh-ijkl-mnop").check() == f"{cloud.site}42/calendars/"


def test_an_old_and_full_calendar_is_read_in_no_time(cloud):
    rows = [event(f"d{n}", f"Every day {n}", datetime(2012, 1, 1 + n % 28, 9), timedelta(hours=1), "RRULE:FREQ=DAILY") for n in range(20)]
    rows += [event(f"o{n}", f"Something {n}", TODAY - timedelta(n % 4000, hours=-10), timedelta(hours=1), "DESCRIPTION:" + "word " * 40) for n in range(4000)]
    look = calendars.Google(cloud.google("mia@example.com", *rows))
    before = datetime.now()
    found = look.search("", day(0).timestamp(), day(2).timestamp())
    assert found["found"] >= 40 and len(found["items"]) == calendars.SHOWN
    assert len(look.search("something")["items"]) == calendars.MATCHES
    assert (datetime.now() - before).total_seconds() < 20, "that is far too slow"


def test_file_lines_are_cut_like_the_servers_do_it():
    raw = file(event("1", "很长的标题" * 20, day(1, 9)))
    assert max(map(len, raw.split(b"\r\n"))) <= 76 and ics.Calendar(raw).events[0]["title"] == "很长的标题" * 20
