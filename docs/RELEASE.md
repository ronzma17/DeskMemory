# Desktop release checklist

## Windows preflight on a candidate branch

From a clean Windows x64 checkout with Python 3.12 and Node.js, run
`py -3.12 -X utf8 tools\check_windows.py --full`. This installs desktop and relay
test dependencies and Chromium into a temporary environment. It checks both suites ran and
rejects unexpected skips. Run the POSIX tray, update and Bash packaging tests on Unix.
Omit `--full` for the shorter Windows checks. Use `--current` to reuse a prepared
virtual environment. For `--current --full`, install the desktop and server requirements,
httpx, Playwright and zxing-cpp first. Install Chromium with `python -m playwright install chromium`
or point `PHONE_CHROMIUM` at an existing Chromium executable.
SDK and App Certification Kit availability are reported separately.

The Windows preflight runs the full suite and packaging in parallel on GitHub.
Check **both** jobs on the candidate commit. A tag build runs the same checks
before publishing. Preflight does not publish a release. For a push whose head commit message starts with `Prepare Store MSIX `, the packages job keeps the verified MSIX as a GitHub Actions artifact for seven days. Check both jobs before using it.
To reproduce packaging from a clean checkout with the Windows SDK and Inno Setup,
run these commands in PowerShell and stop on any error.

```powershell
./packaging/build.ps1
./packaging/msix/make_msix.ps1
./packaging/build_installer.ps1 -NoBuild
python -X utf8 -m tools.check_windows_bundle
```

The final command recreates the updater ZIP, compares its unpacked contents with
the build and runs both packaged executables against a disposable profile. It
checks encrypted storage and search, compares the two Setup copies and writes
`dist/SHA256SUMS.txt`, and the same list as `dist/DeskMemory-<version>-windows-x64.zip.sha256`.
Keep the hashes from the exact build under test. Publish only the second file. On Windows, 0.3.2 to
1.0.7 can't install an update by themselves: they close and never open again. They look for
`SHA256SUMS.txt`, and without it they offer the installer.

To test billing, use a matching Beta revision and run the preflight again with `--beta`.
It checks sandbox configuration before opening the browser. This does not verify payment
or receipt of webhooks. A warning about optional checkout settings means that discounts,
one-time purchases or portal changes may be unavailable.
Use a dedicated test account in the browser tab marked **DeskMemory BETA / TEST ONLY**.
Close the tab and press Ctrl+C when done. This discards the local profile.
The test account and its orders stay in the sandbox.

For desktop acceptance, use an isolated Windows account for each install type.
Install Setup, upgrade over a previous test install, uninstall and reinstall.
Check the shortcut choices, first-run language, and whether test data survives.
Recheck the Store package with `python packaging/verify_msix.py` before upload. The verifier needs
the build folder under dist and the generated MSIX assets from the same build.
Use `./packaging/msix/make_msix.ps1 -TryLocal` for a separate developer registration.
This tests the unpacked app. Also test the Store-signed installation before a public release.

- Start from the Start menu and after signing back into Windows. Check first-run permission,
  quiet sign-in, recording and pause behavior.
- Change shortcuts repeatedly, exit the tray app and reopen it. Verify persistence.
- Open the clipboard repeatedly beside the main window and on a second monitor at 150% scale.
  Look for a visible jump, focus theft or a mismatched icon. Check the capture crosshair.
- Run Windows App Certification Kit (WACK) on the intended registered app and keep its report.
  Preflight and archive checks cannot substitute for these manual checks.

## Windows website and Microsoft Store

1. On Windows use the personal GitHub account and a clean main checkout. Run the tests and check that pyproject.toml, deskmemory/__init__.py and the top changelog entry agree. Fetch tags and confirm the release tag is new.
2. Push the reviewed commit as the version tag. For example, after updating main, run `git push origin HEAD:refs/tags/v0.3.0`. This starts the existing Windows workflow and publishes a public GitHub release. Do not move a published tag.
3. Check Actions → release. Test the new Setup on a clean machine and upgrade a previous installation. Verify recording, search, encrypted data, updates and uninstall. Run `python tools/verify_download.py windows 0.3.0` to verify the public installer, updater ZIP and MSIX against the ZIP's .sha256 file. Review and push only site/config.js to change the website download.
4. In Partner Center → DeskMemory App → new submission, upload the matching `DeskMemory-<version>.msix` from the release. Use the stable package only. Confirm product identity and a version higher than the previous submission. The package may declare only `runFullTrust`. Publish the website version first: both versions have to know `%USERPROFILE%\DeskMemory Data`, where the Store version starts a new memory. Uninstalling keeps that folder, so the listing says where it is and how to remove it. Start with a private audience. Check availability, properties, age ratings, listing, privacy URL, screenshots and reviewer instructions for full-trust access, capture controls and optional AI. Verify Store install, upgrade and uninstall separately. Never publish an unsigned MSIX as the website's Store button.
5. Once public, verify https://apps.microsoft.com/detail/9ND8D8X546VZ while signed out. Set storePublic to true in site/config.js, check the link and push. Each new Store version needs its own submission.

## Mac website only

The macOS preview workflow uses a fresh Apple Silicon runner. It checks synthetic
Vision OCR, Keychain storage, and encrypted search. It builds an ad-hoc ZIP, checks
the extracted bundle and runs its help command. Verify actual capture, UI and
permissions in a separate test account. Developer ID signing, notarization and
Intel validation are separate steps.

Use a clean checkout of the same release tag, macOS 14+, the venv from docs/BETA.md, Xcode tools and PyInstaller. First test `bash packaging/macos/build.sh` locally. Its ad-hoc ZIP must stay private.

Use an Apple Developer account and a Developer ID Application certificate with private key in Keychain. Set up a notarytool keychain profile locally. Never put credentials into the repository or shell history.

```bash
security find-identity -v -p codesigning
xcrun notarytool store-credentials DeskMemory
export DM_NOTARY_PROFILE=DeskMemory
export DM_SIGN_IDENTITY='Developer ID Application: replace with the exact identity from Keychain'
bash packaging/macos/build.sh --release
```

The signing identity is public in the app signature. Review it before distribution. Build separately for arm64 and x86_64 with matching Python. The release script submits the app and DMG to Apple, staples both tickets and produces a matching checksum. Test the downloaded DMG on a separate Mac, including first launch from Applications, screen permission, recording, keychain access, screenshot, clipboard and an upgrade from a signed installation.

Upload only the tested DMG and its .dmg.sha256 alongside the existing Windows assets on the matching GitHub release. Leave those unchanged. Run `python tools/verify_download.py arm64 0.3.0` or use x86_64 for Intel. Review and push site/config.js. Leave any untested architecture disabled. No Mac App Store submission.

## Website

Check the website workflow and https://mydeskmemory.com/#download after each config push. Test the direct links while signed out. To undo a website change, restore the previous known good URLs and availability flags. A website rollback does not retract a published updater package.
