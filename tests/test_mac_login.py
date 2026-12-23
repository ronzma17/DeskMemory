"""Mac first-run login option. Never touch a real LaunchAgent."""
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deskmemory import tray


class MacLogin(unittest.TestCase):
    def test_installed_bundle_only(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        binary = Path("DeskMemory.app/Contents/MacOS/DeskMemory")
        # Use a native absolute path even on Windows runners simulating macOS.
        exe = str(home / "Applications" / binary)
        mounted = str(home / "Volumes" / "DeskMemory" / binary)
        with patch.object(tray.Path, "home", return_value=home), \
                patch.object(tray.sys, "platform", "darwin"), patch.object(tray.sys, "executable", exe), \
                patch.object(tray.sys, "frozen", True, create=True):
            self.assertTrue(tray.offer_mac_login())
            with patch.object(tray.sys, "frozen", False):
                self.assertFalse(tray.offer_mac_login())
            with patch.object(tray.sys, "executable", mounted):
                self.assertFalse(tray.offer_mac_login())
            tray.set_autostart(True)
            self.assertFalse(tray.offer_mac_login())
            agent = plistlib.loads(tray.mac_agent_path().read_bytes())
            self.assertTrue(agent["RunAtLoad"])
            self.assertEqual(agent["ProgramArguments"], [exe, "--login"])
            tray.set_autostart(False)
            self.assertFalse(tray.autostart_enabled())

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_welcome_choice(self):
        page = (Path(__file__).resolve().parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
        pos = page.index('say2.classList.add("choosing")')
        block = page[pos:page.index("yes.focus();", pos) + len("yes.focus();")]
        script = r"""
const assert = require('node:assert/strict');
async function run(offer, consent, uncheck, failure, localOnly=false) {
  let focused=false;
  const settings={offer_mac_login:offer}, fields={welNext:{focus(){focused=true}},welNo:{},welLocal:{},welErr:{}};
  const $=id=>fields[id], t=x=>x, esc=t, legalLinks=t, dmIcon=t;
  let done=false, notices=[], calls=[];
  const res=()=>done=true, toast=x=>notices.push(x);
  const grants = [], setOnlineAI=async value=>grants.push(value);
  const setCapture=async value=>{ assert.equal(value,consent); if(failure==='capture')throw Error(); };
  const api=async (path,body)=>{calls.push([path,body]); if(failure==='login')throw Error();return body};
  const innerWidth=900, innerHeight=700, pr={right:100,top:300};
  const say2={style:{},classList:{add(){}},insertAdjacentHTML(_,html){
    if(html.includes('id="welLogin"')) fields.welLogin={checked:html.includes('type="checkbox" checked')};
  }};
""" + block + r"""
  assert.equal(!!fields.welLogin,offer);
  assert.ok(focused);
  assert.deepEqual(grants,[]);
  if(offer) assert.ok(fields.welLogin.checked);
  if(uncheck) fields.welLogin.checked=false;
  await (localOnly?local:consent?yes:no).onclick();
  assert.deepEqual(grants,consent&&!localOnly&&failure!=="capture"?[true]:[]);
  assert.equal(done,failure!=='capture');
  if(failure==='capture') assert.equal(fields.welLogin.disabled,false);
  assert.deepEqual(calls,offer&&consent&&!uncheck&&failure!=='capture'?[['/api/system',{autostart:true}]]:[]);
  assert.deepEqual(notices,failure==='login'?['bootBlocked']:[]);
}
(async()=>{
  await run(true,true,false); await run(true,true,true); await run(true,false,false);
  await run(true,true,false,null,true);
  await run(false,true,false); await run(true,true,false,'capture'); await run(true,true,false,'login');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
        subprocess.run(["node"], input=script, text=True, check=True, timeout=15)
