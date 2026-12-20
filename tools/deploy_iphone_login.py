"""Roll out the iPhone login fix from a clean Git snapshot in Google Cloud Shell."""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
NUMBER = "652175643972"
SERVICE = "screenmemory-relay"
REGION = "us-west1"
PUBLIC = f"https://{SERVICE}-{NUMBER}.{REGION}.run.app"
IOS = "652175643972-cv76139lcci5sc8bcqsh9k5pkumc5tjr.apps.googleusercontent.com"


def run(*cmd, capture=False):
    result = subprocess.run(cmd, cwd=ROOT, check=True, text=True, stdout=subprocess.PIPE if capture else None)
    if capture:
        return result.stdout.strip()


def validate(status, expected):
    active = [t for t in status["traffic"] if int(t.get("percent", 0))]
    if len(active) != 1 or active[0].get("revisionName") != expected or int(active[0]["percent"]) != 100:
        raise RuntimeError("当前正式流量与预期不符，请核对 Cloud Run 的版本和流量。")
    if status.get("latestReadyRevisionName") != status.get("latestCreatedRevisionName"):
        raise RuntimeError("另一个版本正在部署或未就绪，请先检查 Cloud Run。")


def check_url(base):
    """Only read anonymous health signals. Never request or print live configuration."""
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".run.app"):
        raise RuntimeError("Cloud Run 地址不正确。")
    for path, expected in [("/v1/login/google/status", 200), ("/admin", 200), ("/v1/me", 401)]:
        url = base.rstrip("/") + path
        try:
            with urlopen(url, timeout=25) as response:
                if response.geturl() != url or response.status != expected:
                    raise RuntimeError(f"{path} 状态不符合预期。")
                if path.endswith("/status"):
                    signals = json.loads(response.read(1024))
                    if signals != {"desktop": True, "iphone": True}:
                        raise RuntimeError("电脑或 iPhone 的 Google 登录配置不完整。")
        except HTTPError as error:
            if error.code != expected or error.geturl() != url:
                raise
        print(f"{path}  {expected}  OK")


def stage(args, tag):
    with tempfile.TemporaryDirectory() as tmp:
        # Never include local .env files, keys, databases or developer overrides.
        archive = Path(tmp) / "server.tar"
        src = Path(tmp) / "source"
        src.mkdir()
        run("git", "archive", "-o", str(archive), "HEAD:server", "Dockerfile", "requirements.txt",
            "relay.py", "auth.py", "mail.py", "anthropic.py", "dashboard")
        run("tar", "-xf", str(archive), "-C", str(src))
        run("gcloud", "run", "deploy", *args, "--source", str(src), "--no-traffic", "--tag", tag,
            "--update-env-vars", "GOOGLE_IOS_CLIENT_ID=" + IOS, "--quiet")


def main(expected, resume=None):
    if not re.fullmatch(SERVICE + r"-[a-z0-9-]+", expected):
        raise RuntimeError("请提供预期的正式版本名。")
    project = run("gcloud", "projects", "describe", NUMBER, "--format=value(projectId)", capture=True)
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise RuntimeError("无法确定正式项目。")
    args = (SERVICE, "--region", REGION, "--project", project)

    def describe():
        fields = "status.traffic,status.latestReadyRevisionName,status.latestCreatedRevisionName"
        result = run("gcloud", "run", "services", "describe", *args, f"--format=json({fields})", capture=True)
        return json.loads(result)["status"]

    def traffic(*options):
        run("gcloud", "run", "services", "update-traffic", *args, *options, "--quiet")

    status = describe()
    validate(status, expected)
    if resume is None:
        if status["latestReadyRevisionName"] != expected:
            raise RuntimeError("已有其他候选版本，请先核对，未部署。")
        tag = "iphone-" + secrets.token_hex(4)
        print(f"项目 {project}，当前版本 {expected}。先发布 0% 流量的候选版本。", flush=True)
        stage(args, tag)
    else:
        tag, revision = resume
        if not re.fullmatch(r"iphone-[a-f0-9]{8}", tag) or revision != status["latestReadyRevisionName"]:
            raise RuntimeError("请确认候选版本和标签。")

    def candidate():
        state = describe()
        validate(state, expected)
        target, = [t for t in state["traffic"] if t.get("tag") == tag]
        if (target["revisionName"] == expected or target["revisionName"] != state["latestReadyRevisionName"]
                or (resume and target["revisionName"] != resume[1])):
            raise RuntimeError("候选版本与当前部署不符。")
        return target

    target = candidate()
    new = target["revisionName"]
    print(f"候选版本 {new}，正式流量仍在 {expected}。")
    print(f"如需稍后继续，在同一目录运行 python3 tools/deploy_iphone_login.py --expect {expected} --resume {tag} {new}")
    check_url(target["url"])
    print("回滚命令：gcloud run services update-traffic " + " ".join(args) + " --to-revisions " + expected + "=100")
    if input("检查通过。输入 YES 切换正式流量，其他输入保持原版：").strip() != "YES":
        print(f"未切换。可在 Cloud Run 查看候选版本 {new}，标签为 {tag}。")
        return
    if candidate()["revisionName"] != new:
        raise RuntimeError("候选版本已变更。")
    traffic("--to-revisions", new + "=100")
    validate(describe(), new)
    for attempt in range(4):
        try:
            check_url(PUBLIC)
            break
        except (OSError, ValueError, RuntimeError):
            if attempt == 3:
                validate(describe(), new)
                traffic("--to-revisions", expected + "=100")
                validate(describe(), expected)
                raise RuntimeError(f"正式检查失败，流量已恢复至 {expected}。") from None
            time.sleep(5)
    print(f"正式版 {new} 已通过检查。请在 iPhone 上测试 Google 登录，无需重新扫码。")
    traffic("--remove-tags", tag)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True, help="Current revision serving all traffic")
    parser.add_argument("--resume", nargs=2, metavar=("TAG", "REVISION"))
    options = parser.parse_args()
    try:
        main(options.expect, options.resume)
    except (subprocess.CalledProcessError, RuntimeError, OSError, ValueError, KeyError, EOFError) as exc:
        sys.exit(f"停止执行。请核对上方输出和 Cloud Run 流量。{exc}")
