# Создание флешки приёмки ПК (Windows). Запускать через «Создать флешку (Windows).cmd».
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $PSScriptRoot
$src = Join-Path $here 'система'
function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Quit($code) { Read-Host 'Enter — выход' | Out-Null; exit $code }
# любая ошибка — показать и не закрывать окно (оно открыто от администратора и иначе сразу исчезнет)
trap { Say "`nОшибка: $($_.Exception.Message)" Red; Say "($($_.InvocationInfo.PositionMessage))" DarkGray; Quit 1 }

$need = 'casper\filesystem.squashfs', 'casper\initrd', 'casper\vmlinuz', 'EFI\BOOT\BOOTX64.EFI', 'EFI\BOOT\grubx64.efi', 'boot\grub\grub.cfg'
$missing = @($need | Where-Object { -not (Test-Path (Join-Path $src $_)) })
if ($missing) {
  Say "В папке «$src» не хватает файлов системы:" Red
  $missing | ForEach-Object { Say "   $_" Red }
  Say "Если папка пришла через iCloud/облако — большие файлы могли не скачаться (squashfs ~1,5 ГБ)." Yellow
  Quit 1
}

Say "`n=== Флешка приёмки ПК ===`n" Cyan
$disks = @(Get-Disk | Where-Object { $_.BusType -in 'USB', 'SD' -and $_.Size -gt 3GB } | Sort-Object Number)
if (-not $disks) { Say "USB-флешка не найдена (нужна от 4 ГБ). Вставьте её и запустите снова." Red; Quit 1 }
foreach ($d in $disks) { Say ("  [{0}]  {1}  {2:N1} ГБ" -f $d.Number, $d.FriendlyName, ($d.Size / 1GB)) White }
$n = "$(Read-Host "`nНомер диска флешки")".Trim()
$disk = $disks | Where-Object { "$($_.Number)" -eq $n }
if (-not $disk) { Say "Нет такого диска." Red; Quit 1 }

$vol = Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue |
  Where-Object { $_.FileSystemLabel -eq 'PRIEMKA' -and $_.DriveLetter } | Select-Object -First 1
$mode = '2'
if ($vol) {
  Say "`nЭто уже флешка приёмки. 1 — обновить систему (отчёты и партия останутся), 2 — стереть всё и записать заново" Yellow
  $mode = "$(Read-Host 'Выбор (1/2)')".Trim()
}
if ($mode -eq '1' -and $vol) {
  $dst = "$($vol.DriveLetter):\"
  Say "Обновляю систему на $dst …"
  foreach ($p in 'casper', 'EFI', 'boot', '.disk') { if (Test-Path "$dst$p") { Remove-Item "$dst$p" -Recurse -Force } }
} else {
  Say ("`nВСЕ ДАННЫЕ на «{0}» ({1:N1} ГБ) будут удалены." -f $disk.FriendlyName, ($disk.Size / 1GB)) Red
  # подтверждение цифрами: кириллица в Read-Host при chcp 65001 приходит пустой
  if ("$(Read-Host "Для подтверждения введите номер диска ещё раз ($($disk.Number))")".Trim() -ne "$($disk.Number)") { Say 'Отменено.'; Quit 0 }
  Say 'Стираю и размечаю…'
  if ($disk.IsOffline) { Set-Disk -Number $disk.Number -IsOffline $false }
  if ($disk.IsReadOnly) { Set-Disk -Number $disk.Number -IsReadOnly $false }
  if ($disk.PartitionStyle -ne 'RAW') { Clear-Disk -Number $disk.Number -RemoveData -RemoveOEM -Confirm:$false }
  # съёмные флешки после Clear-Disk остаются размеченными (не RAW) — инициализировать только если нужно
  $style = (Get-Disk -Number $disk.Number).PartitionStyle
  if ($style -eq 'RAW') { Initialize-Disk -Number $disk.Number -PartitionStyle MBR }
  elseif ($style -ne 'MBR') { Set-Disk -Number $disk.Number -PartitionStyle MBR }
  Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Remove-Partition -Confirm:$false -ErrorAction SilentlyContinue
  # FAT32 Windows форматирует только до 32 ГБ — на больших флешках раздел 31 ГБ, остальное пустое
  if ($disk.Size -gt 31GB) { $part = New-Partition -DiskNumber $disk.Number -Size 31GB -IsActive }
  else { $part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -IsActive }
  Format-Volume -Partition $part -FileSystem FAT32 -NewFileSystemLabel 'PRIEMKA' -Confirm:$false | Out-Null
  $letter = (Get-Partition -DiskNumber $disk.Number -PartitionNumber $part.PartitionNumber).DriveLetter
  if (-not $letter -or $letter -eq [char]0) { try { $part | Add-PartitionAccessPath -AssignDriveLetter } catch {} }
  $letter = (Get-Partition -DiskNumber $disk.Number -PartitionNumber $part.PartitionNumber).DriveLetter
  if (-not $letter -or $letter -eq [char]0) { throw 'Windows не назначила букву диска флешке — переподключите её и запустите снова.' }
  $dst = "${letter}:\"
}

# Копирование своими силами: прогресс виден, большой squashfs — последним, после — сверка.
# Раньше robocopy молча писал 5–10 минут на медленную флешку, ПК перезагружали посреди записи — флешка оставалась без EFI/ядра.
function CopyWithProgress($from, $to) {
  $name = Split-Path -Leaf $from
  $in = [IO.File]::OpenRead($from)
  $out = New-Object IO.FileStream($to, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None, 4MB, [IO.FileOptions]::WriteThrough)
  try {
    $buf = New-Object byte[] (4MB); $done = 0L; $total = $in.Length; $t0 = Get-Date
    while (($r = $in.Read($buf, 0, $buf.Length)) -gt 0) {
      $out.Write($buf, 0, $r); $done += $r
      if ($total -gt 16MB) {
        $sec = [Math]::Max(((Get-Date) - $t0).TotalSeconds, 0.1); $speed = $done / $sec
        $left = [TimeSpan]::FromSeconds(($total - $done) / [Math]::Max($speed, 1))
        Write-Host ("`r  {0}: {1,3}%  {2:N0} из {3:N0} МБ, {4:N1} МБ/с, осталось ~{5:mm\:ss}   " -f $name, [int](100 * $done / $total), ($done / 1MB), ($total / 1MB), ($speed / 1MB), $left) -NoNewline
      }
    }
    if ($total -gt 16MB) { Write-Host '' }
  } finally { $in.Close(); $out.Close() }
}
function Md5($p) { (Get-FileHash -Algorithm MD5 -LiteralPath $p).Hash }

$files = @(Get-ChildItem $src -Recurse -File -Force | Where-Object { $_.FullName.Substring($src.Length + 1) -notlike 'ПРИЁМКА\*' } |
  Sort-Object { $_.Name -eq 'filesystem.squashfs' }, FullName)
$mb = ($files | Measure-Object Length -Sum).Sum / 1MB
Say ("Копирую систему ({0:N0} МБ, на медленной флешке до 10 минут)." -f $mb) Yellow
Say "НЕ вынимайте флешку и НЕ перезагружайте ПК, пока не появится «Готово»." Yellow

# ПРИЁМКА — сразу: программа и папка для отчётов; партию и отчёты на существующей флешке не трогаем
New-Item -ItemType Directory -Force "${dst}ПРИЁМКА\отчёты" | Out-Null
Get-ChildItem (Join-Path $src 'ПРИЁМКА') -File | Where-Object { -not (Test-Path ("${dst}ПРИЁМКА\" + $_.Name)) } |
  ForEach-Object { Copy-Item $_.FullName "${dst}ПРИЁМКА\" }
Copy-Item (Join-Path $here 'Программа приёмки.html') "${dst}ПРИЁМКА\" -Force

foreach ($f in $files) {
  $rel = $f.FullName.Substring($src.Length + 1)
  $to = Join-Path $dst $rel
  New-Item -ItemType Directory -Force (Split-Path -Parent $to) | Out-Null
  CopyWithProgress $f.FullName $to
}
Say 'Сбрасываю кэш записи на флешку…'
Write-VolumeCache -DriveLetter $dst[0] -ErrorAction SilentlyContinue

Say 'Проверяю записанное…'
foreach ($f in $files) {
  $rel = $f.FullName.Substring($src.Length + 1)
  $to = Join-Path $dst $rel
  if (-not (Test-Path -LiteralPath $to) -or (Get-Item -LiteralPath $to -Force).Length -ne $f.Length -or (Md5 $to) -ne (Md5 $f.FullName)) {
    throw "файл $rel записан с ошибкой — запустите скрипт ещё раз (режим 2) или возьмите другую флешку."
  }
}
Say "`nГотово! Флешка $dst — можно загружаться с неё (сначала «Безопасное извлечение»)." Green
Say "Дальше: откройте ПРИЁМКА\«Программа приёмки.html» и создайте партию (вкладка «Партии»)." Gray
Quit 0
