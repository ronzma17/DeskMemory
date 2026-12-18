"""Exercise the shared desktop web views without OS clipboard or network access."""
from pathlib import Path
import shutil
import subprocess
import unittest

WEB = Path(__file__).parents[1] / "deskmemory" / "web"


def section(page, first, after):
    start = page.index(first)
    return page[start:page.index(after, start)]


def run_js(code):
    subprocess.run(["node"], input='const assert=require("node:assert/strict");\n' + code,
                   text=True, encoding="utf8", check=True, timeout=10)


@unittest.skipUnless(shutil.which("node"), "requires Node")
class DesktopMessages(unittest.TestCase):
    def test_history_is_read_only(self):
        page = (WEB / "index.html").read_text("utf8")
        run_js(section(page, "const TECHNICAL =", "function report(")
               + section(page, "function askFailure(", "function friendly(") + r"""
const t=k=>k, netMsg=k=>k, localPrice=(...a)=>a[1], sceneText=id=>String(id);
for(const [msg,id] of [['offline',37],['Failed to fetch',38],['Load failed',38],
  ['Relay 429 (busy)',31],['HTTP 503',31],['Relay 502',38],['HTTP 504',30],
  ["the server didn't answer within 60 s",30],['Relay 401',29],['HTTP 413',29]]) {
  const [scene,text]=askFailure(msg+'');
  assert.equal(scene,id);
  assert.ok(text && !text.includes('Relay'));
}
assert.match(askFailure('HTTP 413')[1],/附件/);
assert.equal(askFailure('Relay 401')[1],'signExpired');
assert.equal(askFailure('Traceback: <private>')[1],'tryLater');
assert.match(summaryFailure('HTTP 503',33),/繁忙/);
assert.equal(summaryFailure('unknown',34),'34');
""")

    def test_transfer_guard_and_labels(self):
        page = (WEB / "clipboard.html").read_text("utf8")
        run_js(section(page, "const appLabels=", "function showSourceIcon(")
               + section(page, "let pendingTransfer=", "let pinned=") + r"""
const tr=(en,cn)=>cn;
assert.equal(sourceName("EXCEL.EXE"),"Excel");
assert.equal(sourceName("chrome.exe"),"Chrome");
assert.equal(sourceName("Google Chrome.app"),"Chrome");
assert.equal(sourceName("My.Editor.exe"),"My.Editor");
assert.equal(sourceName(""),"未知应用");
let epoch=0, visible=true, count=0, last='';
const window={}, isMac=false, l=[], flash=x=>last=x;
async function call(){ count++; throw Object.assign(new Error(),{name:'TimeoutError'}); }
(async()=>{
 await Promise.all([change('paste'),change('paste')]);
 assert.equal(count,1);
 assert.match(last,/超时/);
 await change('copy');
 assert.equal(count,2);
})().catch(e=>{console.error(e);process.exitCode=1});
""")
