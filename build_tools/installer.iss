; ============================================================
;  MayaFileManager Installer — Inno Setup 6 スクリプト
;  https://jrsoftware.org/isinfo.php
;
;  ビルド:
;    iscc build_tools\installer.iss
;  または build_exe.bat から自動起動
; ============================================================

#define AppName      "Maya File Manager"
; CI からは iscc /DAppVersion=1.2.3 で上書きされる
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#define AppPublisher "PointLights for entertainment"
#define AppExeName   "MayaFileManager.exe"
#define AppURL       "https://pointlights.jp"

[Setup]
; 相対パス (dist\, resources\) をリポジトリルート基準で解決する
; （本スクリプトは build_tools\ 配下にあるため必須）
SourceDir=..
AppId={{E4A2F3B1-7C9D-4E5F-A8B0-123456789ABC}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\MayaFileManager
DefaultGroupName={#AppName}
AllowNoIcons=yes
LicenseFile=
OutputDir=dist\installer
OutputBaseFilename=MayaFileManager_v{#AppVersion}_Setup
SetupIconFile=resources\icons\app.ico
; r155（2026-12-19）: Inno Setup 6.5 以降はインストーラ自身に RedirectionGuard（ジャンクションを
; 辿らない制限）を掛け、それが [Run] で起動したプログラムへ引き継がれる（Inno Setup 7 で直された
; Inno の不具合）。Update の後・完了画面の «起動» で立ち上がった Manager から起動した Maya が、
; PATH のジャンクションを越えられず Arnold（mtoa）を読み込めなかった。インストール先は
; ユーザーのフォルダなので、この制限は要らない。
#if Ver >= EncodeVer(6,5,0)
RedirectionGuard=no
#endif
; インストーラの画面の絵もアプリのアイコンから作る（generate_icon.py が出力）。
; 指定しないと Inno Setup の既定の絵になり、新しいアイコンが出ない（v0.9.13）
WizardImageFile=resources\icons\wizard_large_164x314.bmp,resources\icons\wizard_large_246x459.bmp,resources\icons\wizard_large_328x604.bmp
WizardSmallImageFile=resources\icons\wizard_small_55x55.bmp,resources\icons\wizard_small_83x80.bmp,resources\icons\wizard_small_110x106.bmp,resources\icons\wizard_small_138x140.bmp
; 上書きインストールでは EXE の場所が同じなので、Windows が覚えている古い
; アイコンがショートカットやタスクバーに残る。終了時にアイコンの覚えを捨てさせる
ChangesAssociations=yes
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
MinVersion=10.0
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExeName}
; 起動中の Manager は «こちらで» 閉じてから入れる（v0.9.19、ユーザー報告 2026-11-10）。
;   「インストールしようとしたらフリーズしました。アプリケーションを自動で落とすとして
;     進めるとフリーズしました。落としたら大丈夫でした。」
; Inno Setup の既定（CloseApplications=yes）は Windows の Restart Manager に閉じさせるが、
; Manager（Qt・コンパクト中は本体を画面外へ退けている）がその要求に応えきれず、
; インストーラが待ち続けて固まった。Restart Manager は使わず、[Code] の
; PrepareToInstall で «普通に閉じる → 待つ → 終わらなければ強制終了 → それでも残れば
; 先へ進ませない» を行う。
CloseApplications=no
RestartApplications=no

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "english";  MessagesFile: "compiler:Default.isl"

[CustomMessages]
japanese.MfmDesktopIcon=デスクトップにショートカットを作成
english.MfmDesktopIcon=Create a desktop shortcut
japanese.MfmQuickLaunch=クイック起動バーにアイコンを追加
english.MfmQuickLaunch=Add an icon to the Quick Launch bar
japanese.MfmExtraTasks=追加タスク:
english.MfmExtraTasks=Additional tasks:
japanese.MfmUninstall=%1 をアンインストール
english.MfmUninstall=Uninstall %1
japanese.MfmLaunch=%1 を起動
english.MfmLaunch=Launch %1

[Tasks]
Name: "desktopicon";     Description: "{cm:MfmDesktopIcon}";  GroupDescription: "{cm:MfmExtraTasks}"; Flags: unchecked
Name: "quicklaunchicon"; Description: "{cm:MfmQuickLaunch}";    GroupDescription: "{cm:MfmExtraTasks}"; Flags: unchecked; OnlyBelowVersion: 6.1

[Files]
Source: "dist\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
; onedir mode の場合は以下を有効化して上の行を削除
; Source: "dist\MayaFileManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}";        Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:MfmUninstall,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}";  Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userappdata}\Microsoft\Internet Explorer\Quick Launch\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: quicklaunchicon

[Registry]
; «Windows と同時に開始» の登録（core/autostart.py が書く）を、アンインストールで消す
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "MayaFileManager"; Flags: uninsdeletevalue dontcreatekey

[Run]
; Windows のアイコンの覚え（キャッシュ）を作り直させる（上書きインストールで古いアイコンが残る対策）
Filename: "{sys}\ie4uinit.exe"; Parameters: "-show"; Flags: runhidden nowait skipifdoesntexist
Filename: "{app}\{#AppExeName}"; Description: "{cm:MfmLaunch,{#AppName}}"; Flags: nowait postinstall skipifsilent
; Manager の «Update» ボタンからの更新（/SILENT /MFMRELAUNCH=1）では、入れ終わったら起動し直す（2026-12-12）
Filename: "{app}\{#AppExeName}"; Flags: nowait; Check: MfmRelaunch

; 注意: ユーザー設定 (%USERPROFILE%\.maya_file_manager のブックマーク・履歴) は
; アンインストールしても削除しない（再インストール時に引き継ぐため）

[Code]
// Manager の «Update» ボタンから /MFMRELAUNCH=1 付きで起動された時だけ、入れ終わったら起動し直す
function MfmRelaunch(): Boolean;
begin
  Result := ExpandConstant('{param:MFMRELAUNCH|0}') = '1';
end;

// 起動中の Maya File Manager を閉じる（v0.9.19）。上の CloseApplications=no を参照。
function MfmIsRunning(): Boolean;
var
  TmpFile: String;
  Output: AnsiString;
  ResultCode: Integer;
begin
  Result := False;
  TmpFile := ExpandConstant('{tmp}\mfm_tasklist.txt');
  // cmd は引用符が 3 つ以上あると外側を剥がすので /S /C "..." の形で渡す
  if Exec(ExpandConstant('{cmd}'), '/S /C "tasklist /FI "IMAGENAME eq {#AppExeName}" /NH > "' + TmpFile + '""',
          '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    if LoadStringFromFile(TmpFile, Output) then
      Result := Pos(Lowercase('{#AppExeName}'), Lowercase(String(Output))) > 0;
  end;
end;

function MfmWaitGone(Seconds: Integer): Boolean;
var
  I: Integer;
begin
  Result := not MfmIsRunning();
  I := 0;
  while (not Result) and (I < Seconds * 2) do
  begin
    Sleep(500);
    I := I + 1;
    Result := not MfmIsRunning();
  end;
end;

// 起動中の Manager を終わらせる。入れる時と、消す時の両方で使う
function MfmClose(): Boolean;
var
  ResultCode: Integer;
begin
  Result := not MfmIsRunning();
  if Result then
    Exit;
  // 0) «終わって» と伝える。裏起動がオンだと、窓を閉じる要求では通知領域に残る（2026-12-28）。
  //    裏で待っている Maya も Manager が閉じる。前の版はこの言葉を知らず、何もしない
  Exec(ExpandConstant('{cmd}'), '/C "echo quit> \\.\pipe\MayaFileManager-%USERNAME%"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := MfmWaitGone(8);
  if Result then
    Exit;
  // 1) 普通に閉じる（ウィンドウを閉じる要求。設定はここで保存される）
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM {#AppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := MfmWaitGone(8);
  if Result then
    Exit;
  // 2) 応答が無ければ強制終了。/T は付けない（Manager から起動した、人が使っている Maya まで終わる）。
  //    裏で待っている Maya は、Manager がいなくなったのを見て自分で閉じる
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Result := MfmWaitGone(5);
end;

function InitializeUninstall(): Boolean;
begin
  MfmClose();
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if MfmClose() then
    Exit;
  // それでも残っていれば先へ進ませない（固まったまま待たせない）
  if ActiveLanguage = 'japanese' then
    Result := 'Maya File Manager を終了できませんでした。タスクマネージャーで MayaFileManager.exe を終了してから、もう一度インストールしてください。'
  else
    Result := 'Could not close Maya File Manager. End MayaFileManager.exe in Task Manager, then run the installer again.';
end;
