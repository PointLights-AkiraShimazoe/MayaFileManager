# インストーラーの試験。GitHub の空の Windows だけで動かす（人の PC では動かさない）
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'GitHub の実行環境だけで動かす' }
$script:bad = @()
function Check($ok, $msg) { if ($ok) { Write-Host "OK   $msg" } else { Write-Host "NG   $msg"; $script:bad += $msg } }
New-Item -ItemType Directory logs -Force | Out-Null
$logs = (Resolve-Path logs).Path
$app = "$env:LOCALAPPDATA\Programs\MayaFileManager"
$exe = "$app\MayaFileManager.exe"
$un = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{E4A2F3B1-7C9D-4E5F-A8B0-123456789ABC}_is1'
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$home2 = "$env:USERPROFILE\.maya_file_manager"
function Ver { (Get-ItemProperty $un -EA 0).DisplayVersion }
function RunVal { (Get-ItemProperty $run -EA 0).MayaFileManager }
function Mfm { @(Get-Process MayaFileManager -EA 0) }
function Install($f, $name, $more) {
  $t = Get-Date
  $p = Start-Process $f -ArgumentList (@('/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOCANCEL', "/LOG=$logs\$name.txt") + $more) -PassThru
  $null = $p.Handle
  if (-not $p.WaitForExit(180000)) { Check $false "$name が 3 分で終わらない"; return -1 }
  Write-Host ("  {0}: 終了 {1} / {2:N1} 秒" -f $name, $p.ExitCode, ((Get-Date) - $t).TotalSeconds)
  return $p.ExitCode
}
function Uninstall($name) {
  $u = "$app\unins000.exe"
  $t = Get-Date
  $p = Start-Process $u -ArgumentList '/SILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$logs\$name.txt" -PassThru -Wait
  for ($i = 0; $i -lt 40 -and (Test-Path $u); $i++) { Start-Sleep -Milliseconds 500 }
  Write-Host ("  {0}: {1:N1} 秒" -f $name, ((Get-Date) - $t).TotalSeconds)
}
function Launch($argv) {
  $a = @{ FilePath = $exe; PassThru = $true }
  if ($argv) { $a.ArgumentList = $argv }
  $p = Start-Process @a
  $null = $p.Handle            # 終わった後に終了の番号を読むため
  Start-Sleep 20
  return $p
}

$setup = (Get-ChildItem new -Recurse -Filter '*_Setup.exe' | Select-Object -First 1).FullName
Write-Host "確かめる物: $(Split-Path $setup -Leaf) $((Get-FileHash $setup).Hash.ToLower())"

Write-Host '== 1. 新規'
Check (-not (Test-Path $un)) '始める前は入っていない'
Check ((Install $setup '1_new') -eq 0) '新規のインストールが成功'
Check (Test-Path $exe) 'EXE が入った'
Check ((Ver) -eq '0.9.42') "登録の版 $(Ver)"
Write-Host "  EXE の版 $((Get-Item $exe).VersionInfo.FileVersion)"
$r = "$logs\selfcheck.txt"
$p = Start-Process $exe -ArgumentList '--selfcheck', '--selfcheck-out', $r -PassThru -Wait
Check ($p.ExitCode -eq 0) '入れた EXE の自己検査'
Get-Content $r -Encoding UTF8 -EA 0 | Select-Object -Last 2 | ForEach-Object { Write-Host "  $_" }
Check ($null -eq (RunVal)) '入れただけでは、自動開始に登録しない'

Write-Host '== 2. アンインストール（起動していない時）'
Uninstall '2_uninstall'
Check (-not (Test-Path $exe)) 'EXE が消えた'
Check (-not (Test-Path $un)) '登録が消えた'
Check ($null -eq (RunVal)) '自動開始の登録が無い'

Write-Host '== 3. 0.9.40 を動かしたまま、更新と同じ形で上書き'
New-Item -ItemType Directory old -Force | Out-Null
gh release download v0.9.40 -R $env:GITHUB_REPOSITORY -D old -p '*_Setup.exe' -p 'SHA256SUMS.txt'
$old = (Get-ChildItem old -Filter '*_Setup.exe').FullName
Check ((Get-Content old\SHA256SUMS.txt -Raw).Contains((Get-FileHash $old).Hash.ToLower())) '公開中の 0.9.40 とハッシュが同じ'
Check ((Install $old '3_old') -eq 0) '0.9.40 のインストールが成功'
Check ((Ver) -eq '0.9.40') "登録の版 $(Ver)"
$p = Launch
Check (-not $p.HasExited) '0.9.40 が起動した'
Set-Content "$home2\installer_test_keep.txt" 'x'
$ids = (Mfm).Id
Check ((Install $setup '3_over' @('/MFMRELAUNCH=1')) -eq 0) '上書きが成功'
Check ((Ver) -eq '0.9.42') "登録の版 $(Ver)"
Check ($p.HasExited) '動いていた 0.9.40 が終わった'
Write-Host "  0.9.40 の終了の番号 $($p.ExitCode)（0 = 自分で終わった、1 = 強制終了）"
Start-Sleep 20
$now = Mfm
Check ($now.Count -gt 0 -and -not ($now | Where-Object { $ids -contains $_.Id })) '入れ終わると 0.9.42 が起動し直した'
Check (Test-Path "$home2\installer_test_keep.txt") '設定のフォルダが残っている'
Check ($null -eq (RunVal)) '上書きしただけでは、自動開始に登録しない'

Write-Host '== 4. 裏起動と自動開始がオンで、窓を出さずに残っている時の上書き'
& $env:ComSpec /c "echo quit> \\.\pipe\MayaFileManager-$env:USERNAME" 2>&1 | Out-Null
for ($i = 0; $i -lt 30 -and (Mfm).Count; $i++) { Start-Sleep -Milliseconds 500 }
Check ((Mfm).Count -eq 0) '«終わって» の合図で終わる'
$sf = "$home2\settings.json"
$s = if (Test-Path $sf) { Get-Content $sf -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable } else { @{} }
$s['maya_standby'] = $true; $s['start_with_windows'] = $true
$s | ConvertTo-Json -Depth 30 | Set-Content $sf -Encoding utf8NoBOM
$p = Launch '--tray'
Check (-not $p.HasExited) '0.9.42 が --tray で起動して残る'
Write-Host "  自動開始の登録: $(RunVal)"
Check ("$(RunVal)" -like "*$exe*--tray") '自動開始に登録された'
Write-Host "  見える窓: $(@(Mfm | Where-Object { $_.MainWindowHandle -ne 0 }).Count) 個（0 なら通知領域だけ）"
Check ((Install $setup '4_over') -eq 0) '上書きが成功'
Check ($p.HasExited) '残っていた 0.9.42 が終わった'
Write-Host "  終了の番号 $($p.ExitCode)"
Check ($p.ExitCode -eq 0) '強制終了ではなく、自分で終わった'
Check ("$(RunVal)" -like "*$exe*--tray") '上書きしても、自動開始の設定は残る'

Write-Host '== 5. アンインストール（裏に残ったまま、自動開始の登録あり）'
$p = Launch '--tray'
Check (-not $p.HasExited) '0.9.42 が残っている'
Uninstall '5_uninstall'
Check ($p.HasExited) '残っていた 0.9.42 が終わった'
Write-Host "  終了の番号 $($p.ExitCode)"
Check (-not (Test-Path $exe)) 'EXE が消えた'
Check (-not (Test-Path $un)) '登録が消えた'
Check ($null -eq (RunVal)) '自動開始の登録が残らない'
Check (Test-Path "$home2\settings.json") '設定は残る（入れ直した時に引き継ぐ）'

Copy-Item "$home2\*.log", "$home2\logs\*" $logs -EA 0
Write-Host ''
if ($script:bad.Count) { Write-Host "不合格 $($script:bad.Count): $($script:bad -join ' / ')"; exit 1 }
Write-Host '全て合格'
