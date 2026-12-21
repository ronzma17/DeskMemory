"""Tie an MSIX to the inputs and complete onedir output of a successful build.ps1."""
import hashlib
import json
from pathlib import Path
import re
import sys

RECEIPT = Path("build/msix-build.json")
BUNDLE = Path("dist/DeskMemory")


def fingerprint(paths, base):
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(base).as_posix().encode("utf-8") + b"\0")
        file_hash = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_hash.update(chunk)
        digest.update(file_hash.digest())
    return digest.hexdigest()


def inputs():
    package = Path("deskmemory")
    code = (package / "__init__.py").read_text(encoding="utf-8")
    project = Path("pyproject.toml").read_text(encoding="utf-8")
    version, = re.findall(r'^__version__ = "([^"]+)"', code, re.M)
    declared, = re.findall(r'^version\s*=\s*"([^"]+)"', project, re.M)
    if declared != version:
        raise ValueError("pyproject.toml and deskmemory/__init__.py versions differ")
    # Match the modules, entry point, data and icon generator in deskmemory.spec.
    files = [*package.rglob("*.py"), package / "web/index.html", package / "web/clipboard.html",
             Path("server/__init__.py"), Path("server/memory_scope.py"),
             Path("site/plans.js"), Path("site/plans.css"), Path("pyproject.toml"), Path("requirements.txt"),
             Path("packaging/build.ps1"), Path("packaging/deskmemory.spec"), Path("packaging/launcher.py"),
             Path("packaging/make_icon.py"), Path("packaging/build_manifest.py")]
    return {"version": version, "inputs": fingerprint(files, Path("."))}


def bundle_hash(bundle):
    for name in ("DeskMemory.exe", "deskmemory-cli.exe", "_internal/deskmemory/web/index.html"):
        if not (bundle / name).is_file() or not (bundle / name).stat().st_size:
            raise ValueError(f"missing or empty {name}")
    return fingerprint((p for p in bundle.rglob("*") if p.is_file()), bundle)


def guard(step, version=None, folder=None):
    if step == "begin":
        RECEIPT.parent.mkdir(exist_ok=True)
        RECEIPT.unlink(missing_ok=True)
        RECEIPT.write_text(json.dumps(inputs()), encoding="utf-8")
        return
    recorded = json.loads(RECEIPT.read_text(encoding="utf-8"))
    current = inputs()
    if step == "finish":
        if recorded != current:
            raise ValueError("source changed during build")
        current["bundle"] = bundle_hash(BUNDLE)
        RECEIPT.write_text(json.dumps(current), encoding="utf-8")
        return
    if step != "verify" or version != current["version"]:
        raise ValueError("wrong MSIX version")
    current["bundle"] = bundle_hash(Path(folder) if folder else BUNDLE)
    if recorded != current:
        raise ValueError("source or bundled files changed since build")


if __name__ == "__main__":
    try:
        guard(*sys.argv[1:])
    except (OSError, ValueError) as exc:
        sys.exit(f"Build verification failed: {exc}. Run .\\packaging\\build.ps1 again.")
