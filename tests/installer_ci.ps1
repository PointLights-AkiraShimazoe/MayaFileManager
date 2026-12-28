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

Add-Type @"
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
public static class W {
  delegate bool CB(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(CB c, IntPtr l);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  public static List<string> Of(int[] pids, bool visible) {
    var r = new List<string>();
    EnumWindows((h, l) => { uint p; GetWindowThreadProcessId(h, out p);
      if (Array.IndexOf(pids, (int)p) >= 0 && (!visible || IsWindowVisible(h))) { var s = new StringBuilder(200); GetClassName(h, s, 200); r.Add(s.ToString()); }
      return true; }, IntPtr.Zero);
    return r;
  }
}
"@
function Seen { $i = [int[]]@((Mfm).Id); if ($i.Count) { @([W]::Of($i, $true)) } else { @() } }
function HasTray { $i = [int[]]@((Mfm).Id); if ($i.Count) { @([W]::Of($i, $false) | Where-Object { $_ -match 'Tray' }).Count -gt 0 } else { $false } }
function Quit { & $env:ComSpec /c "echo quit> \\.\pipe\MayaFileManager-$env:USERNAME" 2>&1 | Out-Null; for ($i = 0; $i -lt 30 -and (Mfm).Count; $i++) { Start-Sleep -Milliseconds 500 } }
# Windows が開始の時に使う «登録された文字列» を、そのまま渡して起動する
function StartRegistered {
  $line = RunVal
  if (-not $line) { return @() }
  # 出力の口を渡さない（渡すと、起動した物が終わるまでここで待ち続ける）
  Start-Process $env:ComSpec -ArgumentList "/s /c `"start `"`" $line`"" -WindowStyle Hidden
  Start-Sleep 20
  $h = Mfm
  $h | ForEach-Object { $null = $_.Handle }
  return $h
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

Write-Host '== 4. EXE に渡る引数の全部'
Quit
Check ((Mfm).Count -eq 0) '«終わって» の合図（インストーラーと同じ）で終わる'
$p = Launch '--no-launcher', '--maya-ver', '2027'
Check (-not $p.HasExited -and (Seen).Count -gt 0) '--no-launcher --maya-ver 2027 で窓が出る'
$tid = (Mfm | Sort-Object StartTime | Select-Object -Last 1)
$o = "$logs\native.txt"
$n = Start-Process $exe -ArgumentList '--mfm-native-stack', $tid.Id, $tid.Threads[0].Id, "`"$o`"", 'test' -PassThru
$null = $n.Handle
$done = $n.WaitForExit(60000)
Check ($done -and $n.ExitCode -eq 0 -and (Test-Path $o)) "固まった時の記録用の起動（終了の番号 $(if ($done) { $n.ExitCode } else { '終わらない' })）"
$n = Start-Process $exe -PassThru; $null = $n.Handle
$done = $n.WaitForExit(60000)
Check ($done -and $n.ExitCode -eq 0 -and -not $p.HasExited) 'もう一度起動すると、2 つ目だけが静かに終わる'
Quit
Check ($p.HasExited -and $p.ExitCode -eq 0) '合図で終わる'

Write-Host '== 5. 自動開始: 登録された文字列のとおりに起動する'
$sf = "$home2\settings.json"
$s = if (Test-Path $sf) { Get-Content $sf -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable } else { @{} }
$s['maya_standby'] = $true; $s['start_with_windows'] = $true
$s | ConvertTo-Json -Depth 30 | Set-Content $sf -Encoding utf8NoBOM
$p = Launch
Write-Host "  登録: $(RunVal)"
Check ((RunVal) -eq "`"$exe`" --tray") '設定がオンなら、次に開いた時に登録される'
Quit
$h = StartRegistered
Check ($h.Count -gt 0 -and @($h | Where-Object HasExited).Count -eq 0) '登録された文字列で起動し、動き続ける'
$v = Seen
Check ($v.Count -eq 0) "窓は出ない（見えた窓 $($v -join ', ')）"
Check (HasTray) '通知領域のアイコンがある'
Start-Sleep 45
Check ((Mfm).Count -gt 0) '準備を待つ 30 秒を過ぎても動き続ける'
$n = Start-Process $exe -PassThru; $null = $n.Handle
$done = $n.WaitForExit(60000); Start-Sleep 3
Check ($done -and $n.ExitCode -eq 0 -and (Seen).Count -gt 0) 'その間にもう一度起動すると、しまっていた窓が出る'

Write-Host '== 6. 通知領域に残っている時の上書き'
Quit
$h = StartRegistered
Check ($h.Count -gt 0) '0.9.42 が通知領域で動いている'
Check ((Install $setup '6_over') -eq 0) '上書きが成功'
Check (@($h | Where-Object { -not $_.HasExited }).Count -eq 0) '残っていた 0.9.42 が終わった'
Check ($h.Count -gt 0 -and @($h | Where-Object { $_.ExitCode -ne 0 }).Count -eq 0) "強制終了ではなく、自分で終わった（終了の番号 $(@($h | ForEach-Object ExitCode) -join ', ')）"
Check ((RunVal) -eq "`"$exe`" --tray") '上書きしても、自動開始の登録は残る'

Write-Host '== 7. アンインストール（通知領域に残ったまま、自動開始の登録あり）'
$h = StartRegistered
Check ($h.Count -gt 0) '0.9.42 が通知領域で動いている'
Uninstall '7_uninstall'
Check ($h.Count -gt 0 -and @($h | Where-Object { -not $_.HasExited }).Count -eq 0) '残っていた 0.9.42 が終わった'
Check ($h.Count -gt 0 -and @($h | Where-Object { $_.ExitCode -ne 0 }).Count -eq 0) "強制終了ではなく、自分で終わった（終了の番号 $(@($h | ForEach-Object ExitCode) -join ', ')）"
Check (-not (Test-Path $exe)) 'EXE が消えた'
Check (-not (Test-Path $un)) '登録が消えた'
Check ($null -eq (RunVal)) '自動開始の登録が残らない'
Check (Test-Path $sf) '設定は残る（入れ直した時に引き継ぐ）'

Copy-Item "$home2\*.log", "$home2\logs\*" $logs -EA 0
Write-Host ''
if ($script:bad.Count) { Write-Host "不合格 $($script:bad.Count): $($script:bad -join ' / ')"; exit 1 }
Write-Host '全て合格'
