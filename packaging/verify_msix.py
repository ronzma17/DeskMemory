"""Offline post-build check for DeskMemory's Store MSIX. Does not install, extract or sign it."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
import zlib


ROOT = Path(__file__).resolve().parents[1]
CHUNK = 256 * 1024
MANIFEST = "appxmanifest.xml"
REQUIRED = {MANIFEST, "appxblockmap.xml", "[content_types].xml", "resources.pri"}
METADATA = REQUIRED | {"appxsignature.p7x", "appxmetadata/codeintegrity.cat"}
NS = {
    "appx": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
    "desktop": "http://schemas.microsoft.com/appx/manifest/desktop/windows10",
    "rescap": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
}
PRIVATE = {"key.recovery", "settings.json", "settings.json.enc", "settings.v1-backup.json",
           "applock.json", "capture-consent-v1.json", "clipboard.enabled", "clipboard-size.json",
           "snip.json", "api key.txt", ".env", "env.yaml", "deskmemory.log", "window.log",
           "deskmemory.log.1", "window.log.1", "tray.lock", "recorder.lock", "cloud-upload.lock"}


def _sha256(stream):
    result = hashlib.sha256()
    for block in iter(lambda: stream.read(CHUNK), b""):
        result.update(block)
    return result.hexdigest()


def _key(name):
    # Windows compares package paths case-insensitively. MakeAppx can URI-escape names.
    name = unquote(name, errors="strict").replace("\\", "/").casefold()
    parts = name.split("/")
    if any(not part or part in (".", "..") or part.endswith((" ", ".")) or ":" in part for part in parts):
        raise ValueError("Unsafe MSIX member path")
    leaf = parts[-1]
    # Tcl ships legitimate character encoding tables with the .enc extension.
    if (leaf in PRIVATE or leaf.endswith((".dpapi", ".smbak", ".smbak.tmp", ".pfx", ".p12"))
            or leaf.removesuffix(".tmp").endswith((".jpg.enc", ".jpeg.enc", ".webp.enc", ".avif.enc",
                                                    ".dmr.enc", ".dmd.enc"))
            or re.fullmatch(r"settings[-.].+\.json|\.settings-.+\.tmp|cloud-upload-.+\.tmp", leaf)
            or re.fullmatch(r"(?:screenmemory\.db|clipboard\.db|diagnostics-v1\.sqlite)(?:-wal|-shm|-journal)?", leaf)
            or {"shots", "uploads", "opened", "crashes"} & set(parts[:-1])):
        raise ValueError("Possible local DeskMemory data or credentials in package")
    return name


def _check_x64(path):
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ":
            raise ValueError(f"Invalid executable: {path.name}")
        stream.seek(int.from_bytes(header[60:64], "little"))
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError(f"Expected x64 executable: {path.name}")


def _asset_names():
    # Independently require the complete shell asset set, even if the local
    # generation folder and the archive both contain the same stale files.
    for size in (16, 20, 24, 30, 32, 36, 40, 44, 48, 60, 64, 72, 80, 96, 256):
        for form in ("", "_altform-unplated", "_altform-lightunplated"):
            yield f"Square44x44Logo.targetsize-{size}{form}.png"
    for name in ("StoreLogo", "Square44x44Logo", "Square150x150Logo", "Wide310x150Logo", "SplashScreen"):
        for suffix in ("", ".scale-125", ".scale-150", ".scale-200", ".scale-400"):
            yield f"{name}{suffix}.png"


def _check_manifest(raw, identity, version, members):
    doc = ET.fromstring(raw)
    ids = doc.findall("appx:Identity", NS)
    fields = ("Name", "Publisher", "DisplayName", "PublisherDisplayName")
    if (len(ids) != 1 or not isinstance(identity, dict)
            or any(not isinstance(identity.get(k), str) or not identity[k].strip() for k in fields)
            or identity["Name"].strip().casefold() == "deskmemory.localtest"
            or identity["Publisher"].strip().casefold() == "cn=deskmemorylocaltest"):
        raise ValueError("Missing Store package identity")
    expected = {"Name": identity["Name"], "Publisher": identity["Publisher"],
                "ProcessorArchitecture": "x64", "Version": version.split("-")[0] + ".0"}
    for field, value in expected.items():
        if ids[0].get(field) != value:
            raise ValueError(f"Manifest {field} mismatch")
    for field in ("DisplayName", "PublisherDisplayName"):
        if doc.findtext("appx:Properties/appx:" + field, namespaces=NS) != identity[field]:
            raise ValueError(f"Manifest {field} mismatch")
    # Both settings need unvirtualizedResources, which the Store does not give apps like this one.
    # The memory starts outside AppData instead (config.store_data_dir), so uninstalling keeps it.
    caps = [c.get("Name") for c in doc.findall("appx:Capabilities/*", NS)]
    if (caps != ["runFullTrust"] or doc.find("appx:Capabilities/rescap:Capability", NS) is None
            or doc.find(".//{*}FileSystemWriteVirtualization") is not None
            or doc.find(".//{*}RegistryWriteVirtualization") is not None):
        raise ValueError("The Store package may only ask for runFullTrust")
    apps = doc.findall("appx:Applications/appx:Application", NS)
    if len(apps) != 1 or apps[0].get("Id") != "DeskMemory":
        raise ValueError("Unexpected application entry point")
    startup = apps[0].findall("appx:Extensions/desktop:Extension[@Category='windows.startupTask']", NS)
    if len(startup) != 1:
        raise ValueError("Expected one startup extension")
    for node in (apps[0], startup[0]):
        if (node.get("EntryPoint") != "Windows.FullTrustApplication"
                or _key(node.get("Executable", "")) != "deskmemory/deskmemory.exe"):
            raise ValueError("Unexpected application entry point")
    tasks = startup[0].findall("desktop:StartupTask", NS)
    if (len(tasks) != 1 or tasks[0].get("TaskId") != "DeskMemoryStartup"
            or tasks[0].get("Enabled") != "true"):
        raise ValueError("Unexpected startup task")
    languages = {r.get("Language", "").lower() for r in doc.findall("{*}Resources/{*}Resource")}
    if not {"en-us", "zh-cn", "zh-tw"} <= languages:
        raise ValueError("Missing language resource")
    images = {"Logo": doc.findtext("{*}Properties/{*}Logo")}
    for node in apps[0].iter():
        images.update(node.attrib)
    for field in ("Logo", "Square150x150Logo", "Square44x44Logo", "Wide310x150Logo", "Image"):
        ref = images.get(field)
        if not ref or _key(ref) not in members:
            raise ValueError("Missing manifest image")


def verify_msix(package=None, *, root=ROOT):
    """Verify CRCs and payload against the local build. Return the archive SHA-256."""
    root = Path(root)
    code = (root / "deskmemory/__init__.py").read_text(encoding="utf-8")
    version, = re.findall(r'^__version__ = "(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)"', code, re.M)
    filename = f"DeskMemory-{version}.msix"
    package = Path(package) if package else root / "dist" / filename
    if package.name != filename:
        raise ValueError(f"Expected {filename}")
    msix = root / "packaging/msix"
    identity = json.loads((msix / "identity.json").read_text(encoding="utf-8-sig"))
    bundle = root / "dist/DeskMemory"
    for program in ("DeskMemory.exe", "deskmemory-cli.exe"):
        _check_x64(bundle / program)
    expected = {_key("Assets/" + name): msix / "Assets" / name for name in _asset_names()}
    for path in bundle.rglob("*"):
        if path.is_file():
            key = _key(path.relative_to(bundle.parent).as_posix())
            if key in expected:
                raise ValueError("Ambiguous local file names")
            expected[key] = path
    with package.open("rb") as stream:
        with ZipFile(stream) as archive:
            members = {}
            for item in archive.infolist():
                if "\x00" in item.orig_filename:
                    raise ValueError("Invalid MSIX path")
                if item.is_dir():
                    if item.file_size:
                        raise ValueError("Nonempty directory entry")
                    continue
                name = _key(item.filename)
                if name in members:
                    raise ValueError("Duplicate MSIX member")
                if name not in expected and name not in METADATA:
                    raise ValueError("Unexpected file in MSIX")
                members[name] = item
            if any(k not in members or not members[k].file_size for k in REQUIRED):
                raise ValueError("Missing MSIX metadata or resources.pri")
            if expected.keys() - members.keys():
                raise ValueError("Missing local application file or generated asset")
            if members[MANIFEST].file_size > 1024 * 1024:
                raise ValueError("Unexpectedly large manifest")
            _check_manifest(archive.read(members[MANIFEST]), identity, version, members)
            for name, item in members.items():
                if name == MANIFEST:
                    continue
                path = expected.get(name)
                if path and item.file_size != path.stat().st_size:
                    raise ValueError(f"File size mismatch: {name}")
                if name.startswith("assets/") and not item.file_size:
                    raise ValueError("Empty image resource")
                with archive.open(item) as member:
                    digest = _sha256(member)  # Reading to EOF checks the ZIP CRC, including metadata.
                if path:
                    with path.open("rb") as local:
                        if digest != _sha256(local):
                            raise ValueError(f"File hash mismatch: {name}")
        stream.seek(0)
        return _sha256(stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?", help="defaults to dist/DeskMemory-<version>.msix")
    args = parser.parse_args()
    try:
        digest = verify_msix(args.package)
    except (OSError, ValueError, KeyError, BadZipFile, ET.ParseError, RuntimeError, EOFError, zlib.error) as exc:
        sys.exit(f"MSIX verification failed: {exc}")
    print(f"MSIX verified. SHA256: {digest.upper()}")


if __name__ == "__main__":
    main()
