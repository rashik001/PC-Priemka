# Создание флешки приёмки ПК (Windows). Запускать через «Создать флешку (Windows).cmd».
# -TestDisk N — проверка скрипта на виртуальном диске (VHD), а не на USB-флешке.
param([int]$TestDisk = -1)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $PSScriptRoot
$src = Join-Path $here 'система'
# запуск из папки проекта (kit\tools): система — свежая сборка out\usb
if (-not (Test-Path $src)) { $src = Join-Path (Split-Path -Parent $here) 'out\usb' }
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
$disks = @(Get-Disk | Where-Object { ($_.BusType -in 'USB', 'SD' -or $_.Number -eq $TestDisk) -and $_.Size -gt 3GB } | Sort-Object Number)
if (-not $disks) { Say "USB-флешка не найдена (нужна от 4 ГБ). Вставьте её и запустите снова." Red; Quit 1 }
foreach ($d in $disks) { Say ("  [{0}]  {1}  {2:N1} ГБ" -f $d.Number, $d.FriendlyName, ($d.Size / 1GB)) White }
$n = "$(Read-Host "`nНомер диска флешки")".Trim()
$disk = $disks | Where-Object { "$($_.Number)" -eq $n }
if (-not $disk) { Say "Нет такого диска." Red; Quit 1 }

# ---- что уже есть на флешке: разделы, файловые системы, занято/свободно
$parts = @(Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { $_.Type -ne 'Reserved' } | Sort-Object Offset)
$info = foreach ($p in $parts) {
  $v = $p | Get-Volume -ErrorAction SilentlyContinue
  [pscustomobject]@{ Part = $p; Vol = $v; FS = "$($v.FileSystem)"; Label = "$($v.FileSystemLabel)"
                     Letter = $(if ($p.DriveLetter -and $p.DriveLetter -ne [char]0) { "$($p.DriveLetter):" } else { '' })
                     Size = $p.Size; Free = $(if ($v) { $v.SizeRemaining } else { 0 }) }
}
Say "`nРазделы на флешке «$($disk.FriendlyName)»:" White
foreach ($x in $info) {
  if ($x.Part.MbrType -in 5, 15 -or $x.Part.Type -eq 'Extended') {
    Say ("   расширенный раздел (контейнер для логических томов ниже), {0:N1} ГБ" -f ($x.Size / 1GB)); continue
  }
  Say ("   раздел {0}  {1,-3} {2,-6} {3,-12} размер {4,6:N1} ГБ, свободно {5,6:N1} ГБ" -f $x.Part.PartitionNumber, $x.Letter,
       $(if ($x.FS) { $x.FS } else { '—' }), $x.Label, ($x.Size / 1GB), ($x.Free / 1GB))
}
$unalloc = (Get-Disk -Number $disk.Number).LargestFreeExtent
if ($unalloc -gt 64MB) { Say ("   нераспределено: {0:N1} ГБ" -f ($unalloc / 1GB)) }
if (-not $info) { Say '   (разделов нет)' }

$vol = $info | Where-Object { $_.Label -eq 'PRIEMKA' -and $_.Letter } | Select-Object -First 1 | ForEach-Object { $_.Vol }
$hasData = @($info | Where-Object { $_.FS -and $_.Label -ne 'PRIEMKA' }).Count -gt 0
$mode = '2'
if ($vol) {
  Say "`nЭто уже флешка приёмки. 1 — обновить систему (отчёты и партия останутся), 2 — стереть всё и записать заново" Yellow
  $mode = "$(Read-Host 'Выбор (1/2)')".Trim()
} elseif ($hasData) {
  Say "`nНа флешке есть данные. 3 — добавить приёмку отдельным томом, НИЧЕГО НЕ СТИРАЯ (место возьму у существующего тома)," Yellow
  Say "                       2 — стереть всё и записать только приёмку" Yellow
  $mode = "$(Read-Host 'Выбор (3/2, Enter = 3)')".Trim()
  if (-not $mode) { $mode = '3' }
}

# размер тома приёмки: система + запас под отчёты, кратно 256 МБ, не меньше 2 ГБ
$sysBytes = (Get-ChildItem $src -Recurse -File -Force | Measure-Object Length -Sum).Sum
$needVol = [Math]::Max(2GB, [Math]::Ceiling(($sysBytes * 1.15 + 128MB) / 256MB) * 256MB)

function Copy-Tree($from, $to) {
  # robocopy: всё, включая скрытые; коды < 8 — успех
  & robocopy $from $to /E /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD 'System Volume Information' '$RECYCLE.BIN' | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy $from -> $to : код $LASTEXITCODE" }
}
function Tree-Stat($dir) {
  $f = @(Get-ChildItem -LiteralPath $dir -Recurse -File -Force -ErrorAction SilentlyContinue |
         Where-Object { $_.FullName -notmatch '\\(System Volume Information|\$RECYCLE\.BIN)\\' })
  "{0} файлов, {1} байт" -f $f.Count, ($f | Measure-Object Length -Sum).Sum
}

function Add-PriemkaVolume {
  $d = Get-Disk -Number $disk.Number
  # MBR: максимум 4 основных раздела. Если все заняты, но есть расширенный — том приёмки будет логическим внутри него
  $ext = $parts | Where-Object { $_.MbrType -in 5, 15 -or $_.Type -eq 'Extended' } | Select-Object -First 1
  function In-Ext($p) { $ext -and $p.Offset -gt $ext.Offset -and $p.Offset -lt ($ext.Offset + $ext.Size) }
  $primary = @($parts | Where-Object { -not (In-Ext $_) }).Count
  $logical = $false
  if ($d.PartitionStyle -eq 'MBR' -and $primary -ge 4) {
    if (-not $ext) { throw 'на флешке уже 4 основных раздела (максимум для MBR) и нет расширенного — новый том создать нельзя.' }
    $logical = $true
    Say "`nВсе 4 основных раздела MBR заняты — том приёмки будет логическим, внутри расширенного раздела." Yellow
  }
  if (-not $logical -and $d.LargestFreeExtent -ge $needVol) {
    Say ("Нераспределённого места хватает ({0:N1} ГБ) — существующие тома не трогаю." -f ($d.LargestFreeExtent / 1GB)) Green
  } else {
    # донор — том с наибольшим свободным местом
    $donor = $info | Where-Object { $_.FS -and $_.Letter -and (-not $logical -or (In-Ext $_.Part)) } |
      Sort-Object Free -Descending | Select-Object -First 1
    if (-not $donor) { throw $(if ($logical) { 'внутри расширенного раздела нет тома, у которого можно взять место.' } else { 'нет тома, у которого можно взять место.' }) }
    if ($logical -and $donor.FS -ne 'NTFS') { throw "логический том $($donor.Letter) в $($donor.FS) — уменьшать умею только NTFS." }
    $take = $(if ($logical) { $needVol + 16MB } else { $needVol - $d.LargestFreeExtent + 16MB })
    if ($donor.Free -lt $take + 256MB) {
      throw ("на томе {0} свободно {1:N1} ГБ, а нужно {2:N1} ГБ — удалите с него лишние файлы или возьмите флешку больше." -f
             $donor.Letter, ($donor.Free / 1GB), (($take + 256MB) / 1GB))
    }
    $newSize = [Math]::Floor(($donor.Size - $take) / 1MB) * 1MB
    Say ("`nВозьму {0:N1} ГБ свободного места у тома {1} ({2}, «{3}»). Файлы на нём останутся." -f ($take / 1GB), $donor.Letter, $donor.FS, $donor.Label) Yellow
    if ($donor.FS -eq 'NTFS') {
      $ss = Get-PartitionSupportedSize -DiskNumber $disk.Number -PartitionNumber $donor.Part.PartitionNumber
      if ($newSize -lt $ss.SizeMin) {
        throw ("файлы на {0} лежат в конце тома, Windows может уменьшить его только до {1:N1} ГБ. Сделайте дефрагментацию тома и запустите снова." -f $donor.Letter, ($ss.SizeMin / 1GB))
      }
      if ("$(Read-Host "Продолжить? Введите номер диска ($($disk.Number))")".Trim() -ne "$($disk.Number)") { Say 'Отменено.'; Quit 0 }
      Say 'Уменьшаю том…'
      Resize-Partition -DiskNumber $disk.Number -PartitionNumber $donor.Part.PartitionNumber -Size $newSize
    } elseif ($donor.FS -in 'FAT32', 'exFAT', 'FAT') {
      # FAT32/exFAT Windows уменьшать не умеет: копирую файлы на ПК, пересоздаю том меньше, возвращаю файлы
      if ($donor.FS -eq 'FAT32' -and $newSize -gt 32GB) {
        throw 'том FAT32 больше 32 ГБ — Windows не сможет пересоздать его в FAT32. Возьмите флешку поменьше или сделайте раздел вручную.'
      }
      $used = $donor.Size - $donor.Free
      $tmp = Join-Path $env:SystemDrive "priemka-копия-флешки"
      $cfree = (Get-Volume -DriveLetter $env:SystemDrive[0]).SizeRemaining
      if ($cfree -lt $used + 1GB) { throw ("для переноса нужно {0:N1} ГБ свободного места на {1}, есть {2:N1} ГБ." -f (($used + 1GB) / 1GB), $env:SystemDrive, ($cfree / 1GB)) }
      Say ("Windows не умеет уменьшать {0}. Сделаю так: скопирую файлы тома ({1:N1} ГБ) в {2}, пересоздам том" -f $donor.FS, ($used / 1GB), $tmp) Yellow
      Say ("на {0:N1} ГБ меньше с той же меткой «{1}» и верну файлы. Копия на ПК останется, пока всё не проверю." -f ($take / 1GB), $donor.Label) Yellow
      if ("$(Read-Host "Продолжить? Введите номер диска ($($disk.Number))")".Trim() -ne "$($disk.Number)") { Say 'Отменено.'; Quit 0 }
      $from = "$($donor.Letter)\"
      if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
      Say 'Копирую файлы тома на ПК…'
      Copy-Tree $from $tmp
      $st0 = Tree-Stat $from; $st1 = Tree-Stat $tmp
      if ($st0 -ne $st1) { throw "копия не совпала с флешкой ($st0 / $st1) — ничего не менял, копия в $tmp." }
      $off = $donor.Part.Offset; $active = $donor.Part.IsActive; $letter = $donor.Letter[0]
      Say 'Пересоздаю том…'
      Remove-Partition -DiskNumber $disk.Number -PartitionNumber $donor.Part.PartitionNumber -Confirm:$false
      $np = New-Partition -DiskNumber $disk.Number -Offset $off -Size $newSize
      if ($active) { try { Set-Partition -DiskNumber $disk.Number -PartitionNumber $np.PartitionNumber -IsActive $true } catch {} }
      Format-Volume -Partition $np -FileSystem $donor.FS -NewFileSystemLabel $donor.Label -Confirm:$false | Out-Null
      try { Set-Partition -DiskNumber $disk.Number -PartitionNumber $np.PartitionNumber -NewDriveLetter $letter } catch {
        try { $np | Add-PartitionAccessPath -AssignDriveLetter } catch {} }
      $l2 = (Get-Partition -DiskNumber $disk.Number -PartitionNumber $np.PartitionNumber).DriveLetter
      if (-not $l2 -or $l2 -eq [char]0) { throw "том пересоздан, но без буквы диска. Файлы — в $tmp, верните их вручную." }
      Say 'Возвращаю файлы…'
      Copy-Tree $tmp "${l2}:\"
      $st2 = Tree-Stat "${l2}:\"
      if ($st2 -ne $st0) { throw "файлы вернулись не полностью ($st2, было $st0). Копия сохранена в $tmp." }
      Remove-Item -Recurse -Force $tmp
      Say "Файлы на месте ($st2)." Green
    } else {
      throw "том {0} в файловой системе «{1}» — уменьшить его не умею." -f $donor.Letter, $donor.FS
    }
  }
  # новый том приёмки
  $d = Get-Disk -Number $disk.Number
  if ($logical) {
    # логический раздел создаёт только diskpart
    $size = $needVol
    $before = @(Get-Partition -DiskNumber $disk.Number | ForEach-Object { "$($_.Offset)" })
    $dp = Join-Path $env:TEMP 'priemka-diskpart.txt'
    "select disk $($disk.Number)`ncreate partition logical size=$([int]($needVol / 1MB))" | Out-File -Encoding ascii $dp
    $out = diskpart /s $dp | Out-String
    Update-Disk -Number $disk.Number -ErrorAction SilentlyContinue
    $p = Get-Partition -DiskNumber $disk.Number | Where-Object { "$($_.Offset)" -notin $before } | Select-Object -First 1
    if (-not $p) { throw "diskpart не создал логический раздел: $($out.Trim())" }
    try { Set-Partition -DiskNumber $disk.Number -PartitionNumber $p.PartitionNumber -MbrType 12 } catch {}
  } else {
    $size = [Math]::Min($needVol, [Math]::Floor($d.LargestFreeExtent / 1MB) * 1MB)
    if ($d.PartitionStyle -eq 'MBR') { $p = New-Partition -DiskNumber $disk.Number -Size $size -MbrType FAT32 }
    else { $p = New-Partition -DiskNumber $disk.Number -Size $size }
  }
  Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel 'PRIEMKA' -Confirm:$false | Out-Null
  $l = (Get-Partition -DiskNumber $disk.Number -PartitionNumber $p.PartitionNumber).DriveLetter
  if (-not $l -or $l -eq [char]0) { try { $p | Add-PartitionAccessPath -AssignDriveLetter } catch {} }
  $l = (Get-Partition -DiskNumber $disk.Number -PartitionNumber $p.PartitionNumber).DriveLetter
  if (-not $l -or $l -eq [char]0) { throw 'Windows не назначила букву новому тому — переподключите флешку и запустите снова (режим 1).' }
  Say ("Создан том {0}: PRIEMKA, {1:N1} ГБ." -f $l, ($size / 1GB)) Green
  return "${l}:\"
}

# Загрузчик: многие ПК грузят с флешки только первый раздел. Если на соседнем FAT-разделе есть загрузчик
# другой системы (установщик Windows, UEFI:NTFS от Rufus), кладу туда загрузчик приёмки, а прежний переименовываю
# в bootx64-windows.efi — в меню приёмки появится пункт «Ustanovka Windows» (проверено в ВМ с Secure Boot).
function Set-SharedBoot($dst) {
  $stub = "search --no-floppy --label --set=root PRIEMKA`nif [ -z `"`$root`" -o ! -f (`$root)/casper/vmlinuz ]; then search --no-floppy --file --set=root /casper/vmlinuz; fi`nset prefix=(`$root)/boot/grub`nconfigfile (`$root)/boot/grub/grub.cfg`n"
  foreach ($x in (Get-Partition -DiskNumber $disk.Number | Sort-Object Offset)) {
    $v = $x | Get-Volume -ErrorAction SilentlyContinue
    if (-not $v -or $v.FileSystem -notmatch '^FAT' -or $v.FileSystemLabel -eq 'PRIEMKA') { continue }
    if (-not $x.DriveLetter -or $x.DriveLetter -eq [char]0) { try { $x | Add-PartitionAccessPath -AssignDriveLetter } catch {}; $x = Get-Partition -DiskNumber $x.DiskNumber -PartitionNumber $x.PartitionNumber }
    if (-not $x.DriveLetter -or $x.DriveLetter -eq [char]0) { continue }
    $r = "$($x.DriveLetter):\"; $eb = Join-Path $r 'EFI\BOOT'
    $has = Test-Path (Join-Path $eb 'BOOTX64.EFI'); $done = Test-Path (Join-Path $eb 'bootx64-windows.efi')
    if (-not $has -and -not $done) { continue }
    if (-not $done -and (Test-Path (Join-Path $r 'boot\grub\grub.cfg'))) {
      Say "На разделе $r другой загрузчик GRUB (Linux?) — его не трогаю. Приёмку выбирайте в меню загрузки ПК как второй раздел флешки." Yellow
      continue
    }
    # маленький служебный раздел (UEFI_NTFS от Rufus и т.п.): места нет, часто только для чтения — не трогаем
    $need = 0; foreach ($n in 'BOOTX64.EFI', 'grubx64.efi', 'mmx64.efi') { $need += (Get-Item (Join-Path $src "EFI\BOOT\$n")).Length }
    if (-not $done -and ($v.FileSystemLabel -eq 'UEFI_NTFS' -or $v.SizeRemaining -lt $need + 1MB)) {
      Say "`nРаздел $r ($($v.FileSystemLabel)) — служебный загрузчик Windows, места на нём нет, его не трогаю." Yellow
      Say "Приёмку запускайте из меню загрузки ПК (F8/F11/F12): пункт флешки «Partition 3» / второй пункт UEFI флешки." Yellow
      continue
    }
    if (-not $done) {
      Say "`nНа разделе $r есть загрузчик другой системы (Windows?). Многие ПК загружают только его, и приёмку не будет видно." Yellow
      Say "Поставить загрузчик приёмки на этот раздел? Та система останется доступна пунктом «Ustanovka Windows» в меню приёмки." Yellow
      if ("$(Read-Host 'Enter — да, N — нет')".Trim() -match '^[NnНн]') { continue }
    }
    try {
      if (-not $done) {
        Rename-Item (Join-Path $eb 'BOOTX64.EFI') 'bootx64-windows.efi'
        foreach ($n in 'grubx64.efi', 'mmx64.efi') {
          $f = Join-Path $eb $n
          if ((Test-Path $f) -and -not (Test-Path "$f.orig")) { Rename-Item $f "$n.orig" }
        }
      }
      foreach ($n in 'BOOTX64.EFI', 'grubx64.efi', 'mmx64.efi') { Copy-Item (Join-Path $src "EFI\BOOT\$n") (Join-Path $eb $n) -Force }
      [IO.File]::WriteAllText((Join-Path $eb 'grub.cfg'), $stub)
      New-Item -ItemType Directory -Force (Join-Path $r 'boot\grub') | Out-Null
      [IO.File]::WriteAllText((Join-Path $r 'boot\grub\grub.cfg'), $stub)
      Say "Загрузчик приёмки поставлен на $r (прежний сохранён как EFI\BOOT\bootx64-windows.efi)." Green
    } catch {
      # вернуть как было, чтобы та система грузилась по-прежнему
      if (-not $done -and (Test-Path (Join-Path $eb 'bootx64-windows.efi'))) {
        try {
          Copy-Item (Join-Path $eb 'bootx64-windows.efi') (Join-Path $eb 'BOOTX64.EFI') -Force
          Remove-Item (Join-Path $eb 'bootx64-windows.efi') -Force
          foreach ($n in 'grubx64.efi', 'mmx64.efi') { $f = Join-Path $eb $n; if (Test-Path "$f.orig") { Move-Item "$f.orig" $f -Force } }
        } catch {}
      }
      Say "Загрузчик на $r поставить не удалось ($($_.Exception.Message)) — раздел оставлен как был. Приёмка на флешке записана, запускайте её из меню загрузки ПК." Yellow
    }
  }
}

$shared = $false
if ($mode -eq '1' -and $vol) {
  $dst = "$($vol.DriveLetter):\"
  Say "Обновляю систему на $dst …"
  foreach ($p in 'casper', 'EFI', 'boot', '.disk') { if (Test-Path "$dst$p") { Remove-Item "$dst$p" -Recurse -Force } }
  $shared = $true
} elseif ($mode -eq '3' -and $hasData) {
  $dst = Add-PriemkaVolume | Select-Object -Last 1
  $shared = $true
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
if ($shared) { Set-SharedBoot $dst }
Say "`nГотово! Флешка $dst — можно загружаться с неё (сначала «Безопасное извлечение»)." Green
Say "Дальше: откройте ПРИЁМКА\«Программа приёмки.html» и создайте партию (вкладка «Партии»)." Gray
Quit 0
