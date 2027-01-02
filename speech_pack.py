"""Windows' own Chinese speech packs, without DeskMemory: does installing them give the offline recognizer that
System.Speech lists, without a restart, and does it understand a spoken sentence? And what does the page of the
Settings call them? Only on a disposable GitHub computer, because it installs parts of Windows. Made-up sentences.

For the kit: put this file next to windows_kit.py, add `from speech_pack import speech_pack` to it, "speech_pack"
to GOES_ON and to one share in try_packages.py, and run with only=speech_pack."""
import base64
import subprocess
import threading
import time

from PIL import ImageGrab

from common import check, picture_file, say

PACKS = r'''
$ProgressPreference = "SilentlyContinue"
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName System.Speech
$engine = [System.Speech.Recognition.SpeechRecognitionEngine]
function Show($when) {
  foreach ($r in $engine::InstalledRecognizers()) { "$when | recognizer | $($r.Culture.Name) | $($r.Id)" }
  $all = New-Object System.Speech.Synthesis.SpeechSynthesizer
  foreach ($v in $all.GetInstalledVoices()) { "$when | voice | $($v.VoiceInfo.Culture.Name) | $($v.VoiceInfo.Name)" }
  $all.Dispose()
}
$w = Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion"
"WINDOWS | $($w.ProductName) | $($w.DisplayVersion) | $($w.CurrentBuild).$($w.UBR)"
Show "BEFORE"
foreach ($s in "wuauserv","bits","dosvc") { try { Set-Service $s -StartupType Manual -ErrorAction Stop; Start-Service $s -ErrorAction Stop } catch { "service $s : $($_.Exception.Message)" } }
Get-WindowsCapability -Online -Name "Language.*" | Where-Object { $_.Name -match "Speech~~~(en-|zh-)" } | ForEach-Object { "PACK | $($_.Name) | $($_.State)" }
$said = @{
  "en-GB" = "Remind me tomorrow at three to send the first draft."
  "zh-CN" = "\u63d0\u9192\u6211\u660e\u5929\u4e0b\u5348\u4e09\u70b9\u7ed9\u5ba2\u6237\u53d1\u521d\u7a3f"
  "zh-TW" = "\u63d0\u9192\u6211\u660e\u5929\u4e0b\u5348\u4e09\u9ede\u7d66\u5ba2\u6236\u50b3\u9001\u521d\u7a3f"
}
foreach ($lang in "zh-CN","zh-TW") {
  foreach ($part in "Basic","TextToSpeech","Speech") {
    $began = Get-Date
    try {
      $r = Add-WindowsCapability -Online -Name "Language.${part}~~~${lang}~0.0.1.0" -ErrorAction Stop
      "ADDED | $part | $lang | restart needed: $($r.RestartNeeded) | $([int]((Get-Date) - $began).TotalSeconds) s"
    } catch { "NOT ADDED | $part | $lang | $($_.Exception.Message)" }
  }
  Show "AFTER"
  $text = [Text.RegularExpressions.Regex]::Unescape($said[$lang])
  $info = $engine::InstalledRecognizers() | Where-Object { $_.Culture.Name -eq $lang } | Select-Object -First 1
  $voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
  $who = $voice.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq $lang } | Select-Object -First 1
  if (-not $info -or -not $who) { "CAN'T TRY | $lang | recognizer: $($info.Id) | voice: $($who.VoiceInfo.Name)"; continue }
  try {
    $wav = Join-Path $env:TEMP "said-$lang.wav"
    $voice.SelectVoice($who.VoiceInfo.Name)
    $voice.SetOutputToWaveFile($wav)
    $voice.Speak($text)
    $voice.Dispose()
    $ear = New-Object System.Speech.Recognition.SpeechRecognitionEngine $info
    $ear.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
    $ear.SetInputToWaveFile($wav)
    "SAID | $lang | $text"
    for ($i = 0; $i -lt 6; $i++) {
      $got = $ear.Recognize([TimeSpan]::FromSeconds(15))
      if (-not $got) { break }
      "HEARD | $lang | $($got.Text) | $([Math]::Round($got.Confidence, 2))"
    }
    $ear.Dispose()
  } catch { "STOPPED | $lang | $($_.Exception.Message)" }
}
'''
ONLY_NAMES = ('Add-Type -AssemblyName System.Speech; [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()'
              ' | ForEach-Object { "NEW PROGRAM | recognizer | $($_.Culture.Name) | $($_.Id)" }')
# The page that ms-settings:regionlanguage opens, and the Language options of Chinese. Prints every name on it.
PAGE = r'''
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [Windows.Automation.AutomationElement]; $T = [Windows.Automation.TreeScope]; $every = [Windows.Automation.Condition]::TrueCondition
function Window { $A::RootElement.FindAll($T::Children, $every) | Where-Object { $_.Current.Name -eq "Settings" } | Select-Object -First 1 }
function Names($when) {
  $seen = @(); foreach ($e in (Window).FindAll($T::Descendants, $every)) { $n = $e.Current.Name; if ($n -and $seen -notcontains $n) { $seen += $n } }
  "$when | " + ($seen -join " / ")
}
function Press($element) {
  foreach ($p in $element.GetSupportedPatterns()) {
    if ($p.ProgrammaticName -eq "InvokePatternIdentifiers.Pattern") { $element.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke(); return "pressed" }
    if ($p.ProgrammaticName -eq "ExpandCollapsePatternIdentifiers.Pattern") { $element.GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Expand(); return "opened" }
  }
  "can't be pressed"
}
Names "PAGE"
$buttons = (Window).FindAll($T::Descendants, $every) | Where-Object { $_.Current.Name -match "options" -and $_.Current.ControlType.ProgrammaticName -match "Button|MenuItem" }
foreach ($b in $buttons) { "BUTTON | $($b.Current.Name) | $($b.Current.ControlType.ProgrammaticName)" }
$mine = $buttons | Where-Object { $_.Current.Name -match "Chinese" } | Select-Object -First 1
if (-not $mine) { $mine = $buttons | Select-Object -Last 1 }
if ($mine) {
  "MORE | $(Press $mine)"; Start-Sleep 2
  $item = $A::RootElement.FindAll($T::Descendants, (New-Object Windows.Automation.PropertyCondition $A::NameProperty, "Language options")) | Select-Object -First 1
  if ($item) { "LANGUAGE OPTIONS | $(Press $item)"; Start-Sleep 6; Names "OPTIONS" } else { "no item called Language options" }
}
'''


def powershell(script, minutes):
    """What it says, line by line in the log. Stopped after that many minutes, keeping what it said."""
    r = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
                          base64.b64encode(script.encode("utf-16-le")).decode()], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    stop = threading.Timer(minutes * 60, r.kill)
    stop.start()
    began, text = time.monotonic(), ""
    for raw in r.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        text += line + "\n"
        if line.strip():
            say(f"   {time.monotonic() - began:5.0f} s ", line)
    stop.cancel()
    say("   PowerShell ended:", r.wait())
    return text


def speech_dism(lang):
    """One language, its three parts in one go."""
    a = PACKS.index("  foreach ($part in")
    b = PACKS.index('  Show "AFTER"')
    names = " ".join(f"/capabilityname:Language.{part}~~~{lang}~0.0.1.0" for part in ("Basic", "TextToSpeech", "Speech"))
    script = PACKS[:a] + f"  $began = Get-Date\n  dism.exe /online /english /norestart /add-capability {names}\n" \
        '  "ADDED | all three | $lang | exit code: $LASTEXITCODE | $([int]((Get-Date) - $began).TotalSeconds) s"\n' + PACKS[b:]
    look = 'Get-WindowsCapability -Online -Name "Language.*"'                 # asks Microsoft for the whole list, which takes long
    script = script.replace('foreach ($lang in "zh-CN","zh-TW") {', f'foreach ($lang in "{lang}") {{')
    script = "\n".join(line for line in script.splitlines() if not line.startswith(look))
    rest([lang], powershell(script, 32))


def speech_gb(what=""):
    """A Windows with the English of the UK."""
    speech_dism("en-GB")


def speech_pack(what=""):
    rest(["zh-CN", "zh-TW"], powershell(PACKS, 30))


def rest(langs, done):
    for lang in langs:
        check(f"the {lang} pack gives an offline recognizer, without a restart", f"AFTER | recognizer | {lang}" in done)
        check(f"it understands a {lang} sentence", f"HEARD | {lang}" in done)
    check("a new program finds them too", f"recognizer | {langs[0]}" in powershell(ONLY_NAMES, 2))
    powershell('Set-WinUserLanguageList en-US,zh-Hans-CN,zh-Hant-TW -Force; Start-Process "ms-settings:regionlanguage"', 2)
    time.sleep(12)
    ImageGrab.grab().save(picture_file("windows-languages"))
    powershell(PAGE, 3)
    ImageGrab.grab().save(picture_file("windows-language-options"))
