"""Exercise the post-build verifier on synthetic MSIX files without the Windows SDK."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "packaging/verify_msix.py"
MSIX = ROOT / "packaging/msix"
verify = runpy.run_path(str(SCRIPT))["verify_msix"]


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    out = tmp_path_factory.mktemp("assets")
    runpy.run_path(str(MSIX / "make_assets.py"))["main"](out)
    return {"Assets/" + file.name: file.read_bytes() for file in out.glob("*.png")}


@pytest.fixture
def package(tmp_path, assets):
    for directory in ("deskmemory", "packaging/msix/Assets", "dist/DeskMemory"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "deskmemory/__init__.py").write_text('__version__ = "1.2.3-beta.1"\n')
    identity_file = tmp_path / "packaging/msix/identity.json"
    shutil.copyfile(MSIX / "identity.json", identity_file)
    identity = json.loads(identity_file.read_text())
    xml = (MSIX / "AppxManifest.xml").read_text(encoding="utf-8")
    for key, value in {"NAME": identity["Name"], "PUBLISHER": identity["Publisher"],
                       "PUBLISHER_DISPLAY": identity["PublisherDisplayName"],
                       "DISPLAY": identity["DisplayName"], "VERSION": "1.2.3.0"}.items():
        xml = xml.replace("{{" + key + "}}", value)
    pe = b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86"
    files = {"AppxManifest.xml": xml.encode(), "AppxBlockMap.xml": b"<BlockMap/>",
             "[Content_Types].xml": b"<Types/>", "resources.pri": b"resource-index",
             "DeskMemory/DeskMemory.exe": pe + b"A" * 700000, "DeskMemory/deskmemory-cli.exe": pe,
             "DeskMemory/_internal/deskmemory/web/index.html": b"test HTML",
             "DeskMemory/_internal/_tcl_data/encoding/cp1252.enc": b"Tcl encoding",
             "DeskMemory/_internal/my%20library.pyc": b"abc", **assets}
    for name, data in files.items():
        if name.startswith("DeskMemory/"):
            local = tmp_path / "dist" / name.replace("%20", " ")
            local.parent.mkdir(exist_ok=True, parents=True)
            local.write_bytes(data)
        elif name.startswith("Assets/"):
            (tmp_path / "packaging/msix" / name).write_bytes(data)
    out = tmp_path / "dist/DeskMemory-1.2.3-beta.1.msix"

    def write(compression=ZIP_DEFLATED):
        with ZipFile(out, "w", compression=compression) as z:
            for name, data in files.items():
                z.writestr(name, data)
        return out
    return files, write


def test_real_manifest_assets_and_default_cli(package, tmp_path):
    _, write = package
    path = write()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert verify(root=tmp_path) == digest
    script = tmp_path / "packaging/verify_msix.py"
    shutil.copyfile(SCRIPT, script)
    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, check=True)
    assert digest.upper() in result.stdout
    result = subprocess.run([sys.executable, str(script), "wrong.msix"], capture_output=True, text=True)
    assert result.returncode != 0 and "verification failed" in result.stderr


@pytest.mark.parametrize("old,new", [
    (b'Name="DeskMemory.DeskMemoryApp"', b'Name="DeskMemory.LocalTest"'),
    (b'Publisher="CN=', b'Publisher="CN=Other-'), (b'Version="1.2.3.0"', b'Version="1.2.4.0"'),
    (b'ProcessorArchitecture="x64"', b'ProcessorArchitecture="arm64"'),
    (b'Language="zh-tw"', b'Language="de-de"'), (b"StoreLogo.png", b"Missing.png"),
    (b'Name="runFullTrust"', b'Name="wrong"'),
    (b'<rescap:Capability Name="runFullTrust"', b'<Capability Name="runFullTrust"'),
    (b'Name="runFullTrust" />', b'Name="runFullTrust" /><rescap:Capability Name="unvirtualizedResources" />'),
    (b'Name="runFullTrust" />', b'Name="runFullTrust" /><DeviceCapability Name="microphone" />'),
    (b"</Properties>", b'<d6:FileSystemWriteVirtualization xmlns:d6="http://schemas.microsoft.com/appx/manifest/'
                       b'desktop/windows10/6">disabled</d6:FileSystemWriteVirtualization></Properties>'),
    (b"</Properties>", b'<v:FileSystemWriteVirtualization xmlns:v="http://schemas.microsoft.com/appx/manifest/'
                       b'virtualization/windows10"><v:ExcludedDirectories/></v:FileSystemWriteVirtualization></Properties>'),
    (b'EntryPoint="Windows.FullTrustApplication">', b'EntryPoint="wrong">'),
    (b'Category="windows.startupTask"', b'Category="wrong"'),
    (b'Category="windows.startupTask" Executable="DeskMemory', b'Category="windows.startupTask" Executable="Other'),
    (b'TaskId="DeskMemoryStartup"', b'TaskId="wrong"'),
    (b'Enabled="true"', b'Enabled="false"'),
])
def test_wrong_manifest(package, tmp_path, old, new):
    files, write = package
    assert old in files["AppxManifest.xml"]
    files["AppxManifest.xml"] = files["AppxManifest.xml"].replace(old, new)
    with pytest.raises(ValueError):
        verify(write(), root=tmp_path)


@pytest.mark.parametrize("field,value", [
    ("Name", "DeskMemory.LocalTest"), ("Publisher", "CN=DeskMemoryLocalTest"),
    ("DisplayName", " "), ("PublisherDisplayName", ""),
])
def test_non_store_identity_rejected_even_if_manifest_matches(package, tmp_path, field, value):
    files, write = package
    config = tmp_path / "packaging/msix/identity.json"
    identity = json.loads(config.read_text())
    old = identity[field]
    identity[field] = value
    config.write_text(json.dumps(identity))
    manifest = files["AppxManifest.xml"]
    if field in ("Name", "Publisher"):
        manifest = manifest.replace(f'{field}="{old}"'.encode(), f'{field}="{value}"'.encode())
    else:
        manifest = manifest.replace(f"<{field}>{old}</{field}>".encode(), f"<{field}>{value}</{field}>".encode())
    assert manifest != files["AppxManifest.xml"]
    files["AppxManifest.xml"] = manifest
    with pytest.raises(ValueError, match="Store package identity"):
        verify(write(), root=tmp_path)


@pytest.mark.parametrize("name", ["Assets/old.png", "Assets/notes.txt"])
def test_stale_assets_rejected_even_when_local_folder_matches(package, tmp_path, name):
    files, write = package
    files[name] = b"left over from an earlier build"
    (tmp_path / "packaging/msix" / name).write_bytes(files[name])
    with pytest.raises(ValueError, match="Unexpected file"):
        verify(write(), root=tmp_path)


def test_missing_asset_rejected_even_when_local_folder_matches(package, tmp_path):
    files, write = package
    name = "Assets/SplashScreen.scale-400.png"
    del files[name]
    (tmp_path / "packaging/msix" / name).unlink()
    with pytest.raises(ValueError, match="Missing local"):
        verify(write(), root=tmp_path)


def test_stage_gets_only_generated_assets(tmp_path, assets):
    out, stage = tmp_path / "existing", tmp_path / "stage"
    out.mkdir()
    (out / "other.png").write_bytes(b"unrelated")
    generate = runpy.run_path(str(MSIX / "make_assets.py"))["main"]
    generate(out, stage=stage)
    assert (out / "other.png").read_bytes() == b"unrelated"
    assert {"Assets/" + f.name: f.read_bytes() for f in stage.iterdir()} == assets
    with pytest.raises(FileExistsError):
        generate(out, stage=stage)


@pytest.mark.parametrize("name", ["AppxBlockMap.xml", "[Content_Types].xml", "resources.pri",
                                  "Assets/Square44x44Logo.targetsize-24_altform-unplated.png",
                                  "DeskMemory/deskmemory-cli.exe"])
def test_missing_files(package, tmp_path, name):
    files, write = package
    del files[name]
    with pytest.raises(ValueError):
        verify(write(), root=tmp_path)


@pytest.mark.parametrize("name", ["DeskMemory/DeskMemory.exe", "DeskMemory/_internal/deskmemory/web/index.html",
                                  "Assets/StoreLogo.png"])
def test_same_size_replacement_detected(package, tmp_path, name):
    files, write = package
    files[name] = files[name][:-1] + bytes([files[name][-1] ^ 1])
    with pytest.raises(ValueError, match="hash mismatch"):
        verify(write(), root=tmp_path)


def test_wrong_cpu_even_when_dist_matches(package, tmp_path):
    files, write = package
    name = "DeskMemory/DeskMemory.exe"
    files[name] = files[name].replace(b"PE\0\0\x64\x86", b"PE\0\0\x64\xaa")
    (tmp_path / "dist" / name).write_bytes(files[name])
    with pytest.raises(ValueError, match="x64"):
        verify(write(), root=tmp_path)


@pytest.mark.parametrize("name", ["key.dpapi", "screenmemory.db-wal", "clipboard.db", "settings.json",
                                  "diagnostics-v1.sqlite", "settings-before-test.json", "shots/private.jpg.enc", "backup.smbak.tmp"])
def test_privacy_even_when_dist_matches(package, tmp_path, name):
    files, write = package
    name = "DeskMemory/_internal/" + name
    local = tmp_path / "dist" / name
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(b"synthetic")
    files[name] = local.read_bytes()
    with pytest.raises(ValueError, match="local DeskMemory data"):
        verify(write(), root=tmp_path)


@pytest.mark.parametrize("name", ["Assets/extra.png", "DeskMemory/_internal/extra.dll", "DeskMemory/%2e%2e/surprise",
                                  "DESKMEMORY/DeskMemory.EXE", "DeskMemory\\DeskMemory.exe"])
def test_unknown_unsafe_and_aliased_members(package, tmp_path, name):
    files, write = package
    files[name] = b"unexpected"
    with pytest.raises(ValueError):
        verify(write(), root=tmp_path)


def test_zip_crc_in_non_payload_resource(package, tmp_path):
    _, write = package
    path = write(ZIP_STORED)
    path.write_bytes(path.read_bytes().replace(b"resource-index", b"resource-indeX", 1))
    with pytest.raises(BadZipFile):
        verify(path, root=tmp_path)
