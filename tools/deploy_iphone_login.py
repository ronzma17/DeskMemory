"""Roll out the iPhone login fix from a clean Git snapshot in Google Cloud Shell."""
import argparse
import subprocess
import sys


IOS = "652175643972-cv76139lcci5sc8bcqsh9k5pkumc5tjr.apps.googleusercontent.com"


def main(expected, resume=None, replace=None):
    if __package__:
        from .deploy_relay import main as deploy
    else:
        from deploy_relay import main as deploy
    deploy(expected, resume, ios_client=IOS, replace=replace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True, help="Current revision serving all traffic")
    parser.add_argument("--resume", nargs=2, metavar=("TAG", "REVISION"))
    parser.add_argument("--replace-staged")
    options = parser.parse_args()
    try:
        main(options.expect, options.resume, options.replace_staged)
    except (subprocess.CalledProcessError, RuntimeError, OSError, ValueError, KeyError, EOFError) as exc:
        sys.exit(f"停止执行。请核对上方输出和 Cloud Run 流量。{exc}")
