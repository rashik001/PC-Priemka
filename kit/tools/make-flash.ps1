# Создание флешки приёмки ПК (Windows). Запускать через «Создать флешку (Windows).cmd».
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $PSScriptRoot
$src = Join-Path $here 'система'
function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
if (-not (Test-Path (Join-Path $src 'casper\filesystem.squashfs'))) { Say "Не найдена папка «система» рядом со скриптом." Red; Read-Host 'Enter — выход'; exit 1 }

Say "`n=== Флешка приёмки ПК ===`n" Cyan
$disks = @(Get-Disk | Where-Object { $_.BusType -eq 'USB' -and $_.Size -gt 3GB })
if (-not $disks) { Say "USB-флешка не найдена (нужна от 4 ГБ). Вставьте её и запустите снова." Red; Read-Host 'Enter — выход'; exit 1 }
foreach ($d in $disks) { Say ("  [{0}]  {1}  {2:N1} ГБ" -f $d.Number, $d.FriendlyName, ($d.Size / 1GB)) White }
$n = Read-Host "`nНомер диска флешки"
$disk = $disks | Where-Object { "$($_.Number)" -eq $n }
if (-not $disk) { Say "Нет такого диска." Red; Read-Host 'Enter — выход'; exit 1 }

$vol = Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Get-Volume -ErrorAction SilentlyContinue | Where-Object FileSystemLabel -eq 'PRIEMKA'
$mode = '2'
if ($vol) {
  Say "`nЭто уже флешка приёмки. 1 — обновить систему (отчёты и партия останутся), 2 — стереть всё и записать заново" Yellow
  $mode = Read-Host 'Выбор (1/2)'
}
if ($mode -eq '1' -and $vol) {
  $dst = "$($vol.DriveLetter):\"
  Say "Обновляю систему на $dst …"
  foreach ($p in 'casper', 'EFI', 'boot', '.disk') { if (Test-Path "$dst$p") { Remove-Item "$dst$p" -Recurse -Force } }
} else {
  Say ("`nВСЕ ДАННЫЕ на «{0}» ({1:N1} ГБ) будут удалены." -f $disk.FriendlyName, ($disk.Size / 1GB)) Red
  if ((Read-Host 'Напишите ДА для продолжения') -ne 'ДА') { Say 'Отменено.'; exit 0 }
  Say 'Стираю и размечаю…'
  Clear-Disk -Number $disk.Number -RemoveData -RemoveOEM -Confirm:$false
  Initialize-Disk -Number $disk.Number -PartitionStyle MBR -ErrorAction SilentlyContinue
  $size = [Math]::Min($disk.Size - 2MB, 32GB)   # FAT32 в Windows — до 32 ГБ
  $part = New-Partition -DiskNumber $disk.Number -Size $size -IsActive -AssignDriveLetter
  Format-Volume -Partition $part -FileSystem FAT32 -NewFileSystemLabel 'PRIEMKA' -Confirm:$false | Out-Null
  $dst = "$($part.DriveLetter):\"
}
Say "Копирую систему (1–3 минуты)…"
robocopy $src $dst /E /NFL /NDL /NJH /NJS /NP /XD 'ПРИЁМКА' | Out-Null
if (-not (Test-Path "${dst}ПРИЁМКА")) { robocopy (Join-Path $src 'ПРИЁМКА') "${dst}ПРИЁМКА" /E /NFL /NDL /NJH /NJS /NP | Out-Null }
Copy-Item (Join-Path $here 'Программа приёмки.html') "${dst}ПРИЁМКА\" -Force
Say "`nГотово! Флешка $dst — можно загружаться с неё." Green
Say "Дальше: откройте «Программа приёмки.html» и создайте партию (вкладка «Новая приёмка»)." Gray
Read-Host 'Enter — выход'
