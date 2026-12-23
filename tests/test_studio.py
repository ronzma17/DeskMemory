import os
import time
from PIL import Image
from deskmemory import recorder, diary, clipboard, web
from test_forget import api_of
from test_web import data  # noqa: F401


def test_expiry():
    t = time.time()
    items = [{"ts": t - 15*86400}, {"ts": t-60}, {"ts": t-16*86400, "after": t-30}, {"ts":t,"after":t+100}]
    assert web.Api._shown(items)==items[1:3]


def test_clip_edit(tmp_path):
    h = clipboard.History(tmp_path/"clips.db", os.urandom(32))
    h.add("editor","text","hello")
    i = h.rows()[0]["id"]
    h.edit("pin",i)
    assert h.replace_text(i,"hello world")
    h.add("editor","text","hello world")
    h.edit("clear",0)
    assert len(h.rows())==1 and h.get(i)[1]=="hello world"
    assert not h.replace_text(i," ")
    h.db.close()


def test_topics():
    acts=[]
    for i in range(10):
        a=diary.Activity(str(i),"editor")
        a.add(i,100*i,60+i)
        acts.append(a)
    assert len(diary.timeline_blocks(acts))==7
    assert len(diary.timeline_blocks(acts[:3]))==3


def test_windows_cap(monkeypatch):
    monkeypatch.setattr(recorder.sys,"platform","win32")
    im=Image.new("RGB",(3840,2160))
    small=recorder.stored_size(im)
    assert small.width*small.height<=4096000 and im.width==3840
    assert recorder.stored_size(small) is small


def test_every_chat_is_kept(data):
    api=api_of(data[0])
    db=api.store.conn
    with db:
        db.executemany("INSERT INTO chats VALUES(?, 'title', 1, 2, '[]')", [(str(i),) for i in range(1200)])
    api._save_turn("new","query",{"q":"query","ts":time.time(),"pending":True})
    chats=api.chat_list()["chats"]
    assert len(chats)==1201 and chats[0]["id"]=="new" and chats[0]["busy"] and not chats[1]["busy"]


def test_paste_checks_target(monkeypatch):
    import sys
    from types import SimpleNamespace as NS
    from deskmemory import clipboard
    sent = []
    gui = NS(fg=10, GetForegroundWindow=lambda:gui.fg, IsWindowVisible=lambda h:True,
             IsIconic=lambda h:False, SetForegroundWindow=lambda h:setattr(gui,"fg",h))
    monkeypatch.setitem(sys.modules,"win32gui",gui)
    monkeypatch.setitem(sys.modules,"win32process",NS(GetWindowThreadProcessId=lambda h:(0, h+1)))
    user = NS(GetClipboardSequenceNumber=lambda:4,GetAsyncKeyState=lambda k:0,
              keybd_event=lambda k,_,f,z:sent.append((k,f)))
    monkeypatch.setattr(clipboard.ctypes,"windll",NS(user32=user),raising=False)
    panel = NS(target=(20,21),copy=lambda i:True,opened=lambda:True,seq=4,
               api=NS(lock=NS(valid=lambda k:True)),key="",
               window=NS(proc=NS(pid=11)))
    assert clipboard.Clipboard.paste(panel,1)["pasted"]
    assert sent==[(17,0),(86,0),(86,2),(17,2)]
    sent.clear()
    assert not clipboard.Clipboard.paste(panel,1)["pasted"]
    gui.fg=10
    panel.target=(20,22)
    assert not clipboard.Clipboard.paste(panel,1)["pasted"]
    assert not sent


def test_tray_tools():
    from deskmemory import tray_menu
    assert tray_menu.glyph("截图").tobytes()==tray_menu.glyph("Take a screenshot").tobytes()
    assert tray_menu.glyph("剪貼簿").tobytes()==tray_menu.glyph("Clipboard").tobytes()


def test_no_hotkey_takeover(monkeypatch):
    from types import SimpleNamespace
    from deskmemory import hotkey
    tried = []
    win = SimpleNamespace(RegisterHotKey=lambda *args:tried.append(args) or False)
    state = {}
    monkeypatch.setattr(hotkey,"BINDINGS",{3:("snip",state)})
    hotkey.register(win,'{"snip":"Alt+Shift+V"}',{})
    assert not tried and state["ok"] is False
    hotkey.register(win,'{}',{})
    assert len(tried)==1 and state["ok"] is False
