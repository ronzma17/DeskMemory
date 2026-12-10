"""12-09: two memories become one (several computers, one account)."""
import json
from types import SimpleNamespace as NS

from deskmemory import favs, merge
from deskmemory.crypto import load_key, write_encrypted, decrypt_bytes
from deskmemory.files import FileEvent
from deskmemory.store import Store


def memory(d, who, t0):
    d.mkdir()
    key = load_key(d)
    st = Store(d / "screenmemory.db")
    (d / "shots" / "2026-12-01").mkdir(parents=True)
    write_encrypted(key, d / "shots/2026-12-01/a.jpg.enc", b"\xff\xd8 picture of " + who.encode())
    a = st.add(ts=t0, image_path="shots/2026-12-01/a.jpg.enc", dhash="h" + who, app="EXCEL.EXE",
               window_title=f"{who} sheet", size=(8, 6), text=f"Quote for {who}")
    st.add_file_events([FileEvent(t0, "created", rf"C:\\{who}\\q.xlsx", size=3)])
    st.add_web_visits([NS(ts=t0, browser="chrome", url=f"https://{who}.com/", title=who, domain=f"{who}.com", duration=5)])
    st.add_web_downloads([NS(ts=t0, browser="chrome", target_path=rf"C:\\Downloads\\{who}.pdf", url="u", page_url="p", size=1)])
    with st.conn:
        st.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, '[]')", (f"chat-{who}", who, t0, t0))
    st.set_meta("loops:2026-12-01", json.dumps([{"id": who, "text": f"Call {who} back", "by": "you"}]))
    favs.set_fav(st, a, True, note=f"{who} note")
    return st, d, a


def test_two_computers_become_one_memory(tmp_path):
    work, wd, _ = memory(tmp_path / "work", "acme", 1_795_000_000.0)
    home, hd, _ = memory(tmp_path / "home", "zeta", 1_795_100_000.0)
    r = merge.merge(home, hd, work, wd)
    assert r == {"screens": 1, "files": 1, "visits": 1, "downloads": 1, "chats": 1, "todos": 1, "favorites": 1}
    assert work.search("Quote for zeta") and work.search("Quote for acme")
    rel = work.conn.execute("SELECT image_path FROM captures WHERE dhash = 'hzeta'").fetchone()[0]
    assert decrypt_bytes(work.key, (wd / rel).read_bytes()).endswith(b"zeta")          # re-encrypted for work's key
    assert rel != "shots/2026-12-01/a.jpg.enc"                                       # didn't overwrite work's picture
    todos = json.loads(work.get_meta("loops:2026-12-01"))
    assert {o["id"] for o in todos} == {"acme", "zeta"}
    assert {v["note"] for v in favs.load(work).values()} == {"acme note", "zeta note"}
    again = merge.merge(home, hd, work, wd)                                          # twice adds nothing
    assert all(v == 0 for v in again.values())
    assert work.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 2
    for s in (work, home):
        s.close()
