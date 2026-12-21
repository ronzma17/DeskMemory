import json
from types import SimpleNamespace

import pytest

from tools import deploy_relay as deploy, relay_ops


@pytest.mark.parametrize("fault", [None, 5, 25, 100, "interrupted", "concurrent", "unconfirmed"])
def test_release_safety(monkeypatch, fault):
    state = dict(latestReadyRevisionName="new", latestCreatedRevisionName="new", url="public")
    history = []
    def set_split(value):
        state["traffic"] = [dict(tag="tag", revisionName="new", url="candidate")] + [
            dict(revisionName=r, percent=n) for r, n in (s.split("=") for s in value.split(","))]
    set_split("old=100")

    def shift(flag, value):
        assert flag == "--to-revisions"
        set_split(value)
        pct = deploy.split(state).get("new", 0)
        history.append(pct)
        if fault == "unconfirmed" and pct:
            raise OSError("CLI lost connection after update")

    def observe(url, project, revision):
        assert (url, project, revision) == ("candidate", "test", "new")
        if fault == "interrupted":
            raise KeyboardInterrupt()
        if fault == "concurrent":
            set_split("other=100")
        if history[-1] == fault:
            raise RuntimeError("5xx")
    monkeypatch.setattr(deploy, "observe", observe)
    monkeypatch.setattr(deploy, "check_url", lambda url: None)
    args = (("--project", "test"), "old", "new", "tag", lambda: state, shift)
    if fault is None:
        deploy.rollout(*args)
        assert history == [5, 25, 100]
    else:
        with pytest.raises((RuntimeError, KeyboardInterrupt, OSError)):
            deploy.rollout(*args)
        if fault == "concurrent":
            assert history == [5] and deploy.split(state) == {"other": 100}
        else:
            assert history[-1] == 0 and deploy.split(state) == {"old": 100}


@pytest.mark.parametrize("counts,failed", [((3, 60), True), ((2, 3), False), ((4, 100), False),
                                            ((0, 0), True), ((0, 8), False)])
def test_health_window(monkeypatch, counts, failed):
    monkeypatch.setattr(deploy, "time", SimpleNamespace(time=lambda: 100, monotonic=iter([0, 301]).__next__))
    monkeypatch.setattr(deploy, "sample", lambda *a: (*counts, counts[1]))
    monkeypatch.setattr(deploy, "check_url", lambda url: None)
    if failed:
        with pytest.raises(RuntimeError):
            deploy.observe("test", "test", "new")
    else:
        deploy.observe("test", "test", "new")


def test_ops_policy_and_field_mask(monkeypatch):
    policy = relay_ops.policy("project", "service", "123")
    assert policy["notificationChannels"] == ["projects/project/notificationChannels/123"]
    query = policy["conditions"][0]["conditionPrometheusQueryLanguage"]["query"]
    assert 'response_code_class="5xx"' in query and '>= 0.05' in query and '>= 3' in query
    monkeypatch.setattr(relay_ops, "run", lambda *cmd: "test")
    monkeypatch.setattr(relay_ops, "time", SimpleNamespace(time=lambda: 1000))
    sent = []
    def request(req, timeout):
        import io
        assert req.method == "PATCH" and req.full_url.endswith("?updateMask.fieldPaths=ai")
        sent.append(json.loads(req.data))
        return io.BytesIO(req.data)
    monkeypatch.setattr(relay_ops.urllib.request, "urlopen", request)
    relay_ops.maintenance("project", ["ai"], 5)
    relay_ops.maintenance("project", ["ai"], 0)
    assert sent == [{"fields": {"ai": {"integerValue": str(n)}}} for n in [1300, 0]]

def test_request_logs_exclude_release_probes(monkeypatch):
    def logs(*args):
        assert 'resource.labels.revision_name="new"' in args[3]
        rows = [{"httpRequest": {"status": n}} for n in (500, 503, 504, 200)]
        rows += [{"httpRequest": {"status": 200, "userAgent": deploy.PROBE}}] * 100
        return json.dumps(rows)
    monkeypatch.setattr(deploy, "run", logs)
    assert deploy.sample("project", "new", 100) == (3, 4, 104)


def test_maintenance_banner_refreshes_and_clears():
    from pathlib import Path
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    code = html[html.index("let maintenanceTimer"):html.index("async function api(")]
    subprocess.run(["node"], input=code + r"""
const assert = require('node:assert/strict');
const localPrice = (en, cn) => cn;
let next, card, done, state, checks = 0;
const setTimeout = (fn, ms) => {assert.equal(ms, 30000);next=fn;};
const clearTimeout = () => {};
const document = {body:{appendChild(c){card=c;}},getElementById:()=>card,
 createElement:()=>({style:{},setAttribute(){}, replaceChildren(msg){this.msg=msg;},remove(){card=null;}})};
const api = async path => {assert.equal(path, "/api/maintenance"); checks++; return state;};
const toast = msg => {done=msg;};
(async()=>{
  showMaintenance("Cloud AI is under maintenance. Expected back in about 5 min.");
  assert.match(card.msg,/5 分钟/);
  state={ai:{detail:"Cloud AI is under maintenance. Taking longer than estimated. Please check again in 1 min."}};
  await next();
  assert.match(card.msg,/延长/);
  state={};
  await next();
  assert.equal(card,null);
  assert.match(done,/已结束/);
  assert.equal(checks,2);
})().catch(e=>{console.error(e);process.exitCode=1});
""", text=True, encoding="utf8", check=True, timeout=10)


def test_credit_migration_stages_shared_time_and_complete_relay(monkeypatch):
    calls = []
    monkeypatch.setattr(deploy.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(deploy, "time", SimpleNamespace(time=lambda: 1_800_000_000))
    deploy.stage(("screenmemory-relay",), "check", credit_cycles_from=1_800_007_200)
    assert "cost_alerts.py" in calls[0] and "--no-traffic" in calls[-1]
    assert "RELAY_CREDIT_CYCLES_FROM=1800007200" in calls[-1]
    with pytest.raises(ValueError):
        deploy.stage(("screenmemory-relay",), "check", credit_cycles_from=1_800_000_001)
