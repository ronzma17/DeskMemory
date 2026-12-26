; Inno Setup 6.5+ Unicode, per user. Build via build_installer.ps1.
; 12-14: the Chinese wizard texts ship in packaging\lang (Inno 6 has them only as unofficial files).
#ifndef AppVersion
  #error AppVersion must be supplied by the build script
#endif
[Setup]
AppId=DeskMemory.Desktop.User
AppName=DeskMemory
AppVersion={#AppVersion}
AppPublisher=DeskMemory by R. Ma
AppPublisherURL=https://mydeskmemory.com
AppSupportURL=https://mydeskmemory.com
AppContact=support@mydeskmemory.com
DefaultDirName={localappdata}\Programs\DeskMemory
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
DisableWelcomePage=no
DisableDirPage=no
DisableProgramGroupPage=yes
ShowLanguageDialog=yes
SetupIconFile=deskmemory.ico
UninstallDisplayIcon={app}\program\DeskMemory.exe
OutputDir=..\dist
OutputBaseFilename=DeskMemory-{#AppVersion}-windows-x64-Setup
Compression=lzma2
SolidCompression=yes
; 12-26: a running DeskMemory is closed. "yes" only asks it to, and the tray program doesn't answer: Setup stopped with an error
CloseApplications=force
RestartApplications=no
AllowNetworkDrive=no
UsePreviousTasks=yes
[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "zh"; MessagesFile: "lang\ChineseSimplified.isl"
Name: "zht"; MessagesFile: "lang\ChineseTraditional.isl"
[Messages]
en.WelcomeLabel2=Find what you saw on your screen. DeskMemory saves your screen history encrypted on this PC. Optional AI and cloud features may send data off this device.%n%nIf DeskMemory is running, Setup will close it.
zh.WelcomeLabel2=找回你在屏幕上看过的内容。屏幕记忆加密保存在这台电脑上。使用可选的 AI 或云备份功能时，部分数据会发送到设备外。%n%n如果 DeskMemory 正在运行，安装时会自动关闭。
zht.WelcomeLabel2=找回你在螢幕上看過的內容。螢幕記憶加密保存在這台電腦上。使用可選的 AI 或雲端備份功能時，部分資料會傳送到裝置外。%n%n如果 DeskMemory 正在執行，安裝時會自動關閉。
[CustomMessages]
en.Desktop=Create a desktop shortcut
zh.Desktop=创建桌面快捷方式
zht.Desktop=建立桌面捷徑
en.Start=Create a Start menu shortcut
zh.Start=创建开始菜单快捷方式
zht.Start=建立「開始」功能表捷徑
en.Launch=Launch DeskMemory now
zh.Launch=立即启动 DeskMemory
zht.Launch=立即啟動 DeskMemory
en.Terms=Terms of service
zh.Terms=用户协议
zht.Terms=使用條款
en.Privacy=Privacy policy
zh.Privacy=隐私政策
zht.Privacy=隱私權政策
en.Accept=I agree to the terms and have read the privacy policy.
zh.Accept=我同意用户协议并已阅读隐私政策。
zht.Accept=我同意使用條款，並已閱讀隱私權政策。
en.Review=Review how DeskMemory records, stores and uses your data.
zh.Review=请了解 DeskMemory 如何记录、保存和使用你的数据。
zht.Review=請了解 DeskMemory 如何記錄、保存和使用你的資料。
en.Keep=Uninstalling keeps your local memories and settings. To erase memories, cancel and use the app's privacy controls first. Continue uninstalling?
zh.Keep=卸载会保留本机记忆和设置。如需删除记忆，请先取消，在应用的隐私设置中完成验证和删除。继续卸载吗？
zht.Keep=解除安裝會保留本機記憶和設定。如需刪除記憶，請先取消，在應用程式的隱私設定中完成驗證和刪除。繼續解除安裝嗎？
en.BadDir=Choose a new folder separate from your memory data and any existing programs.
zh.BadDir=请选择独立的空目录，不要安装到记忆数据或其他程序所在的目录。
zht.BadDir=請選擇獨立的空資料夾，不要安裝到記憶資料或其他程式所在的資料夾。
en.WebView=Installing Microsoft Edge WebView2, which DeskMemory needs to show its window (it downloads, so this can take a few minutes)…
zh.WebView=正在安装 DeskMemory 显示窗口所需的 Microsoft Edge WebView2（需要下载，可能要几分钟）…
zht.WebView=正在安裝 DeskMemory 顯示視窗所需的 Microsoft Edge WebView2（需要下載，可能要幾分鐘）…
en.Running=DeskMemory is still running. Right-click its brain icon in the system tray (bottom right of the screen), choose "Quit DeskMemory", then click Retry.
zh.Running=DeskMemory 还在运行。请在屏幕右下角的托盘里右键点击 DeskMemory 图标，选择「退出 DeskMemory」，然后点「重试」。
zht.Running=DeskMemory 仍在執行。請在螢幕右下角的系統匣中以右鍵點選 DeskMemory 圖示，選擇「結束 DeskMemory」，然後點「重試」。
[Tasks]
Name: "desktop"; Description: "{cm:Desktop}"
Name: "start"; Description: "{cm:Start}"
[Files]
; The updater swaps the whole program subdirectory. Uninstaller stays in its parent.
Source: "..\dist\DeskMemory\*"; DestDir: "{app}\program"; Flags: recursesubdirs createallsubdirs ignoreversion
; 12-14: Microsoft's small WebView2 installer (build_installer.ps1 downloads it), only on PCs without it
Source: "..\build\redist\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: NeedsWebView2
[Icons]
Name: "{userdesktop}\DeskMemory"; Filename: "{app}\program\DeskMemory.exe"; Tasks: desktop
Name: "{userprograms}\DeskMemory"; Filename: "{app}\program\DeskMemory.exe"; Tasks: start
[Run]
Filename: "{app}\program\DeskMemory.exe"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent
[UninstallDelete]
Type: files; Name: "{app}\DeskMemory.setup"
; 12-14: what a one-click update may leave behind
Type: filesandordirs; Name: "{app}\program.old"
[Code]
var
  Review: TWizardPage;
  Consent: TNewCheckBox;

// 12-14: DeskMemory's window is drawn by WebView2 (the Edge engine). Most Windows 10/11 PCs
// have it; Windows Sandbox and some trimmed-down PCs don't, and then the window falls back to
// the old IE engine and looks broken. Microsoft's documented check: the "pv" version value.
function WebView2Version(Root: Integer; Key: String): String;
begin
  if not RegQueryStringValue(Root, Key, 'pv', Result) then Result := '';
end;

function NeedsWebView2: Boolean;
var
  V: String;
begin
  V := WebView2Version(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');   // = WOW6432Node on 64-bit Windows
  if (V = '') or (V = '0.0.0.0') then
    V := WebView2Version(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}');
  Result := (V = '') or (V = '0.0.0.0');
end;

// 12-14: run Microsoft's installer (before the app starts; without admin rights it installs
// for this user only), but wait at most 5 minutes: it downloads ~150 MB. If it takes longer
// we finish anyway, it keeps going in the background, and the app opens in the browser
// with a download link until WebView2 is there.
procedure InstallWebView2;
var
  Exe, Cmd: String;
  Code: Integer;
begin
  Exe := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  if not FileExists(Exe) then exit;
  WizardForm.StatusLabel.Caption := CustomMessage('WebView');
  StringChangeEx(Exe, '''', '''''', True);
  Cmd := '-NoProfile -NonInteractive -WindowStyle Hidden -Command "$p = Start-Process -FilePath ''' + Exe +
    ''' -ArgumentList ''/silent'',''/install'' -PassThru; if (-not $p.WaitForExit(300000)) { exit 1 }"';
  Exec('powershell.exe', Cmd, '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// 12-14: uninstalling while the app runs leaves its locked files behind. We don't end it for
// the user: we ask them to quit it from the tray (Retry), or to cancel.
function DeskMemoryRunning: Boolean;
var
  Dir, Cmd: String;
  Code: Integer;
begin
  Dir := ExpandConstant('{app}\program\');
  StringChangeEx(Dir, '''', '''''', True);
  Cmd := '-NoProfile -NonInteractive -WindowStyle Hidden -Command "if (Get-Process DeskMemory -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -and $_.Path.StartsWith(''' + Dir + ''', [StringComparison]::OrdinalIgnoreCase) }) { exit 1 }"';
  Result := Exec('powershell.exe', Cmd, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 1);
end;

procedure OpenPolicy(Sender: TObject);
var
  Doc: String;
  Code: Integer;
begin
  if TNewButton(Sender).Tag = 1 then Doc := 'terms' else Doc := 'privacy';
  if not ShellExec('open', 'https://mydeskmemory.com/' + Doc + '.html', '', '', SW_SHOWNORMAL, ewNoWait, Code) then
    MsgBox(SysErrorMessage(Code), mbError, MB_OK);
end;

procedure PolicyButton(Id: Integer; CaptionText: String);
var
  B: TNewButton;
begin
  B := TNewButton.Create(Review);
  B.Parent := Review.Surface;
  B.SetBounds(0, ScaleY(36 * (Id - 1)), ScaleX(205), ScaleY(28));
  B.Caption := CaptionText;
  B.Tag := Id;
  B.OnClick := @OpenPolicy;
end;

procedure InitializeWizard;
begin
  Review := CreateCustomPage(wpWelcome, CustomMessage('Terms') + ' / ' + CustomMessage('Privacy'), CustomMessage('Review'));
  PolicyButton(1, CustomMessage('Terms'));
  PolicyButton(2, CustomMessage('Privacy'));
  Consent := TNewCheckBox.Create(Review);
  Consent.Parent := Review.Surface;
  Consent.SetBounds(0, ScaleY(90), Review.SurfaceWidth, ScaleY(32));
  Consent.Caption := CustomMessage('Accept');
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir, DataDir, StoreDir: String;
begin
  Result := True;
  if CurPageID = Review.ID then begin
    Result := Consent.Checked;
    if not Result then MsgBox(CustomMessage('Accept'), mbInformation, MB_OK);
  end;
  if CurPageID = wpSelectDir then begin
    Dir := AddBackslash(Lowercase(ExpandFileName(WizardDirValue)));
    DataDir := AddBackslash(Lowercase(ExpandConstant('{localappdata}\DeskMemory')));
    StoreDir := AddBackslash(Lowercase(ExpandConstant('{%USERPROFILE}\DeskMemory Data')));
    Result := (Pos(DataDir, Dir) <> 1) and (Pos(Dir, DataDir) <> 1) and
      (Pos(StoreDir, Dir) <> 1) and (Pos(Dir, StoreDir) <> 1) and
      (not DirExists(Dir + 'program') or FileExists(Dir + 'DeskMemory.setup'));
    if not Result then MsgBox(CustomMessage('BadDir'), mbError, MB_OK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lang: String;
begin
  if CurStep = ssPostInstall then begin
    InstallWebView2;
    if ActiveLanguage = 'zh' then Lang := 'zh-Hans'
    else if ActiveLanguage = 'zht' then Lang := 'zh-Hant'
    else Lang := 'en';
    if not SaveStringToFile(ExpandConstant('{app}\DeskMemory.setup'), Lang, False) then
      RaiseException('Could not save DeskMemory.setup');
  end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := UninstallSilent or (MsgBox(CustomMessage('Keep'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
  if Result and not UninstallSilent then
    while DeskMemoryRunning do
      if MsgBox(CustomMessage('Running'), mbError, MB_RETRYCANCEL) = IDCANCEL then begin
        Result := False;
        exit;
      end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Command: String;
  RunKey: String;
begin
  if CurUninstallStep = usUninstall then begin
    RunKey := 'Software\Microsoft\Windows\CurrentVersion\Run';
    if RegQueryStringValue(HKCU, RunKey, 'DeskMemory', Command) then
      if CompareText(Command, '"' + ExpandConstant('{app}\program\DeskMemory.exe') + '" --login') = 0 then
        RegDeleteValue(HKCU, RunKey, 'DeskMemory');
  end;
end;
