# Запись флешек приёмки — запускает программа «Приёмка ПК» (с правами администратора), вопросов не задаёт:
# всё уже подтверждено в программе. Ход работы — строками в файл -Log:
#   обычный текст · «@@P <процент> <текст>» — прогресс · «@@OK <буква>:» — готово · «@@E <текст>» — ошибка.
#   -Mode wipe   -Disk N        стереть флешку и записать приёмку
#   -Mode add    -Disk N        добавить приёмку отдельным томом, ничего не стирая (место берётся у тома с данными)
#   -Mode update -Letters E,F   обновить систему на готовых флешках (отчёты, позиции, номер флешки остаются)
param([string]$Mode, [int]$Disk = -1, [string]$Letters = '', [string]$Src, [string]$Log, [switch]$TestDisk, [string]$TestDir)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object Text.UTF8Encoding($false)
function Out($t) { if ($Log) { [IO.File]::AppendAllText($Log, "$t`n", $utf8) } else { Write-Host $t } }
function Prog($pct, $t) { Out ("@@P {0} {1}" -f [int]$pct, $t) }
trap { Out "@@E $($_.Exception.Message)"; exit 1 }

$need = 'casper\filesystem.squashfs', 'casper\initrd', 'casper\vmlinuz', 'EFI\BOOT\BOOTX64.EFI', 'EFI\BOOT\grubx64.efi', 'boot\grub\grub.cfg'
$missing = @($need | Where-Object { -not (Test-Path (Join-Path $Src $_)) })
if ($missing) { throw "в папке системы «$Src» нет файлов: $($missing -join ', ')" }

function Md5($p) { (Get-FileHash -Algorithm MD5 -LiteralPath $p).Hash }
# Копирование своими силами: прогресс виден, большой squashfs — последним, после — сверка.
$script:done = 0L; $script:total = 1L; $script:t0 = Get-Date; $script:last = Get-Date
function Copy-WithProgress($from, $to, $label) {
  $name = Split-Path -Leaf $from
  $in = [IO.File]::OpenRead($from)
  $out = New-Object IO.FileStream($to, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None, 4MB, [IO.FileOptions]::WriteThrough)
  try {
    $buf = New-Object byte[] (4MB)
    while (($r = $in.Read($buf, 0, $buf.Length)) -gt 0) {
      $out.Write($buf, 0, $r); $script:done += $r
      if (((Get-Date) - $script:last).TotalMilliseconds -gt 700) {
        $script:last = Get-Date
        $sec = [Math]::Max(((Get-Date) - $script:t0).TotalSeconds, 0.1); $speed = $script:done / $sec
        $left = [TimeSpan]::FromSeconds(($script:total - $script:done) / [Math]::Max($speed, 1))
        Prog (100 * $script:done / $script:total) ("{0}: {1} — {2:N0} из {3:N0} МБ, {4:N1} МБ/с, осталось ~{5:mm\:ss}" -f
          $label, $name, ($script:done / 1MB), ($script:total / 1MB), ($speed / 1MB), $left)
      }
    }
  } finally { $in.Close(); $out.Close() }
}
function Sys-Files { @(Get-ChildItem $Src -Recurse -File -Force | Where-Object { $_.FullName.Substring($Src.Length).TrimStart('\') -notlike 'ПРИЁМКА\*' } |
  Sort-Object { $_.Name -eq 'filesystem.squashfs' }, FullName) }

# Записать систему на том $dst ("E:\"). Папку ПРИЁМКА (позиции, отчёты, номер флешки) не трогаем — только создаём.
function Write-System($dst, $label) {
  $files = Sys-Files
  New-Item -ItemType Directory -Force "${dst}ПРИЁМКА\отчёты" | Out-Null
  Get-ChildItem (Join-Path $Src 'ПРИЁМКА') -File -ErrorAction SilentlyContinue | ForEach-Object { Copy-Item $_.FullName "${dst}ПРИЁМКА\" -Force }
  Remove-Item -Force -ErrorAction SilentlyContinue "${dst}ПРИЁМКА\Программа приёмки.html"
  if (Test-Path "${dst}priemka-update") { Remove-Item -Recurse -Force "${dst}priemka-update" }
  foreach ($f in $files) {
    $rel = $f.FullName.Substring($Src.Length).TrimStart('\')
    $to = Join-Path $dst $rel
    New-Item -ItemType Directory -Force (Split-Path -Parent $to) | Out-Null
    # через временное имя: если запись оборвётся, прежний файл останется целым
    Copy-WithProgress $f.FullName "$to.new" $label
    Move-Item -LiteralPath "$to.new" -Destination $to -Force
  }
  Out "$label`: сбрасываю кэш записи…"
  if (-not $TestDir) { Write-VolumeCache -DriveLetter $dst[0] -ErrorAction SilentlyContinue }
  Out "$label`: проверяю записанное…"
  $i = 0
  foreach ($f in $files) {
    $i++; Prog (100 * $i / $files.Count) "$label`: проверка $($f.Name)"
    $rel = $f.FullName.Substring($Src.Length).TrimStart('\')
    $to = Join-Path $dst $rel
    if (-not (Test-Path -LiteralPath $to) -or (Get-Item -LiteralPath $to -Force).Length -ne $f.Length -or (Md5 $to) -ne (Md5 $f.FullName)) {
      throw "$label`: файл $rel записан с ошибкой — флешка, возможно, неисправна. Попробуйте ещё раз или другую флешку."
    }
  }
}

# Загрузчик приёмки на соседнем FAT-разделе с загрузчиком другой системы (установщик Windows и т.п.):
# прежний переименовывается в bootx64-windows.efi, в меню приёмки появляется «Ustanovka Windows».
function Set-SharedBoot($diskNo, $update) {
  $stub = "search --no-floppy --label --set=root PRIEMKA`nif [ -z `"`$root`" -o ! -f (`$root)/casper/vmlinuz ]; then search --no-floppy --file --set=root /casper/vmlinuz; fi`nset prefix=(`$root)/boot/grub`nconfigfile (`$root)/boot/grub/grub.cfg`n"
  foreach ($x in (Get-Partition -DiskNumber $diskNo | Sort-Object Offset)) {
    $v = $x | Get-Volume -ErrorAction SilentlyContinue
    if (-not $v -or $v.FileSystem -notmatch '^FAT' -or $v.FileSystemLabel -eq 'PRIEMKA') { continue }
    if (-not $x.DriveLetter -or $x.DriveLetter -eq [char]0) {
      if ($update) { continue }
      try { $x | Add-PartitionAccessPath -AssignDriveLetter } catch {}; $x = Get-Partition -DiskNumber $x.DiskNumber -PartitionNumber $x.PartitionNumber }
    if (-not $x.DriveLetter -or $x.DriveLetter -eq [char]0) { continue }
    $r = "$($x.DriveLetter):\"; $eb = Join-Path $r 'EFI\BOOT'
    $has = Test-Path (Join-Path $eb 'BOOTX64.EFI'); $done = Test-Path (Join-Path $eb 'bootx64-windows.efi')
    if ($update -and -not $done) { continue }
    if (-not $has -and -not $done) { continue }
    if (-not $done -and (Test-Path (Join-Path $r 'boot\grub\grub.cfg'))) {
      Out "На разделе $r другой загрузчик GRUB — его не трогаю. Приёмку выбирайте в меню загрузки ПК как второй раздел флешки."; continue }
    $need = 0; foreach ($n in 'BOOTX64.EFI', 'grubx64.efi', 'mmx64.efi') { $need += (Get-Item (Join-Path $Src "EFI\BOOT\$n")).Length }
    if (-not $done -and ($v.FileSystemLabel -eq 'UEFI_NTFS' -or $v.SizeRemaining -lt $need + 1MB)) {
      Out "Раздел $r ($($v.FileSystemLabel)) — служебный загрузчик, места нет, не трогаю. Приёмку запускайте из меню загрузки ПК (второй пункт UEFI флешки)."; continue }
    try {
      if (-not $done) {
        Rename-Item (Join-Path $eb 'BOOTX64.EFI') 'bootx64-windows.efi'
        foreach ($n in 'grubx64.efi', 'mmx64.efi') { $f = Join-Path $eb $n; if ((Test-Path $f) -and -not (Test-Path "$f.orig")) { Rename-Item $f "$n.orig" } }
      }
      foreach ($n in 'BOOTX64.EFI', 'grubx64.efi', 'mmx64.efi') { Copy-Item (Join-Path $Src "EFI\BOOT\$n") (Join-Path $eb $n) -Force }
      [IO.File]::WriteAllText((Join-Path $eb 'grub.cfg'), $stub)
      New-Item -ItemType Directory -Force (Join-Path $r 'boot\grub') | Out-Null
      [IO.File]::WriteAllText((Join-Path $r 'boot\grub\grub.cfg'), $stub)
      Out "Загрузчик приёмки на $r $(if ($done) {'обновлён'} else {'поставлен (прежний сохранён как EFI\BOOT\bootx64-windows.efi)'})."
    } catch {
      if (-not $done -and (Test-Path (Join-Path $eb 'bootx64-windows.efi'))) {
        try {
          Copy-Item (Join-Path $eb 'bootx64-windows.efi') (Join-Path $eb 'BOOTX64.EFI') -Force
          Remove-Item (Join-Path $eb 'bootx64-windows.efi') -Force
          foreach ($n in 'grubx64.efi', 'mmx64.efi') { $f = Join-Path $eb $n; if (Test-Path "$f.orig") { Move-Item "$f.orig" $f -Force } }
        } catch {}
      }
      Out "Загрузчик на $r поставить не удалось ($($_.Exception.Message)) — раздел оставлен как был. Приёмку запускайте из меню загрузки ПК."
    }
  }
}

function Letter-Of($diskNo, $partNo) {
  $l = (Get-Partition -DiskNumber $diskNo -PartitionNumber $partNo).DriveLetter
  if (-not $l -or $l -eq [char]0) { try { Get-Partition -DiskNumber $diskNo -PartitionNumber $partNo | Add-PartitionAccessPath -AssignDriveLetter } catch {} }
  $l = (Get-Partition -DiskNumber $diskNo -PartitionNumber $partNo).DriveLetter
  if (-not $l -or $l -eq [char]0) { throw 'Windows не назначила букву тому флешки — переподключите её и повторите.' }
  return "${l}:\"
}

function Get-UsbDisk($n) {
  $d = Get-Disk -Number $n
  if (-not $TestDisk -and $d.BusType -notin 'USB', 'SD') { throw "диск $n — не USB-флешка ($($d.BusType)), его не трогаю." }
  if ($d.IsBoot -or $d.IsSystem) { throw "диск $n — системный, его не трогаю." }
  return $d
}

# ---------- стереть и записать ----------
function Do-Wipe {
  $usbDisk = Get-UsbDisk $Disk
  Out ("Стираю «{0}» ({1:N1} ГБ) и размечаю…" -f $usbDisk.FriendlyName, ($usbDisk.Size / 1GB))
  Prog 0 'разметка'
  if ($usbDisk.IsOffline) { Set-Disk -Number $Disk -IsOffline $false }
  if ($usbDisk.IsReadOnly) { Set-Disk -Number $Disk -IsReadOnly $false }
  if ($usbDisk.PartitionStyle -ne 'RAW') { Clear-Disk -Number $Disk -RemoveData -RemoveOEM -Confirm:$false }
  $style = (Get-Disk -Number $Disk).PartitionStyle
  if ($style -eq 'RAW') { Initialize-Disk -Number $Disk -PartitionStyle MBR }
  elseif ($style -ne 'MBR') { Set-Disk -Number $Disk -PartitionStyle MBR }
  Get-Partition -DiskNumber $Disk -ErrorAction SilentlyContinue | Remove-Partition -Confirm:$false -ErrorAction SilentlyContinue
  # FAT32 Windows форматирует только до 32 ГБ — на больших флешках раздел 31 ГБ, остальное пустое
  if ($usbDisk.Size -gt 31GB) { $part = New-Partition -DiskNumber $Disk -Size 31GB -IsActive }
  else { $part = New-Partition -DiskNumber $Disk -UseMaximumSize -IsActive }
  Format-Volume -Partition $part -FileSystem FAT32 -NewFileSystemLabel 'PRIEMKA' -Confirm:$false | Out-Null
  $dst = Letter-Of $Disk $part.PartitionNumber
  $script:total = (Sys-Files | Measure-Object Length -Sum).Sum; $script:done = 0; $script:t0 = Get-Date
  Write-System $dst "Флешка $($dst.TrimEnd('\'))"
  Out "@@OK $($dst.TrimEnd('\'))"
}

# ---------- добавить отдельным томом, ничего не стирая ----------
function Do-Add {
  $usbDisk = Get-UsbDisk $Disk
  $parts = @(Get-Partition -DiskNumber $Disk -ErrorAction SilentlyContinue | Where-Object { $_.Type -ne 'Reserved' } | Sort-Object Offset)
  $info = foreach ($p in $parts) {
    $v = $p | Get-Volume -ErrorAction SilentlyContinue
    [pscustomobject]@{ Part = $p; Vol = $v; FS = "$($v.FileSystem)"; Label = "$($v.FileSystemLabel)"
                       Letter = $(if ($p.DriveLetter -and $p.DriveLetter -ne [char]0) { "$($p.DriveLetter):" } else { '' })
                       Size = $p.Size; Free = $(if ($v) { $v.SizeRemaining } else { 0 }) }
  }
  if ($info | Where-Object { $_.Label -eq 'PRIEMKA' }) { throw 'на флешке уже есть том приёмки — обновите его.' }
  $sysBytes = (Get-ChildItem $Src -Recurse -File -Force | Measure-Object Length -Sum).Sum
  $needVol = [Math]::Max(2GB, [Math]::Ceiling(($sysBytes * 1.15 + 128MB) / 256MB) * 256MB)
  $d = Get-Disk -Number $Disk
  $ext = $parts | Where-Object { $_.MbrType -in 5, 15 -or $_.Type -eq 'Extended' } | Select-Object -First 1
  function In-Ext($p) { $ext -and $p.Offset -gt $ext.Offset -and $p.Offset -lt ($ext.Offset + $ext.Size) }
  $primary = @($parts | Where-Object { -not (In-Ext $_) }).Count
  $logical = $false
  if ($d.PartitionStyle -eq 'MBR' -and $primary -ge 4) {
    if (-not $ext) { throw 'на флешке уже 4 основных раздела (максимум для MBR) и нет расширенного — новый том создать нельзя.' }
    $logical = $true; Out 'Все 4 основных раздела MBR заняты — том приёмки будет логическим, внутри расширенного раздела.'
  }
  Prog 0 'подготовка места'
  if (-not $logical -and $d.LargestFreeExtent -ge $needVol) {
    Out ("Нераспределённого места хватает ({0:N1} ГБ) — существующие тома не трогаю." -f ($d.LargestFreeExtent / 1GB))
  } else {
    $donor = $info | Where-Object { $_.FS -and $_.Letter -and (-not $logical -or (In-Ext $_.Part)) } | Sort-Object Free -Descending | Select-Object -First 1
    if (-not $donor) { throw 'нет тома, у которого можно взять место.' }
    if ($logical -and $donor.FS -ne 'NTFS') { throw "логический том $($donor.Letter) в $($donor.FS) — уменьшать умею только NTFS." }
    $take = $(if ($logical) { $needVol + 16MB } else { $needVol - $d.LargestFreeExtent + 16MB })
    if ($donor.Free -lt $take + 256MB) {
      throw ("на томе {0} свободно {1:N1} ГБ, а нужно {2:N1} ГБ — удалите с него лишние файлы или возьмите флешку больше." -f $donor.Letter, ($donor.Free / 1GB), (($take + 256MB) / 1GB)) }
    $newSize = [Math]::Floor(($donor.Size - $take) / 1MB) * 1MB
    Out ("Беру {0:N1} ГБ свободного места у тома {1} ({2}, «{3}»). Файлы на нём останутся." -f ($take / 1GB), $donor.Letter, $donor.FS, $donor.Label)
    if ($donor.FS -eq 'NTFS') {
      $ss = Get-PartitionSupportedSize -DiskNumber $Disk -PartitionNumber $donor.Part.PartitionNumber
      if ($newSize -lt $ss.SizeMin) { throw ("файлы на {0} лежат в конце тома, Windows может уменьшить его только до {1:N1} ГБ. Сделайте дефрагментацию тома и повторите." -f $donor.Letter, ($ss.SizeMin / 1GB)) }
      Out 'Уменьшаю том…'
      Resize-Partition -DiskNumber $Disk -PartitionNumber $donor.Part.PartitionNumber -Size $newSize
    } elseif ($donor.FS -in 'FAT32', 'exFAT', 'FAT') {
      if ($donor.FS -eq 'FAT32' -and $newSize -gt 32GB) { throw 'том FAT32 больше 32 ГБ — Windows не сможет пересоздать его в FAT32. Возьмите флешку поменьше.' }
      $used = $donor.Size - $donor.Free
      $tmp = Join-Path $env:SystemDrive 'priemka-копия-флешки'
      $cfree = (Get-Volume -DriveLetter $env:SystemDrive[0]).SizeRemaining
      if ($cfree -lt $used + 1GB) { throw ("для переноса нужно {0:N1} ГБ свободного места на {1}, есть {2:N1} ГБ." -f (($used + 1GB) / 1GB), $env:SystemDrive, ($cfree / 1GB)) }
      Out ("Windows не умеет уменьшать {0}: копирую файлы тома ({1:N1} ГБ) в {2}, пересоздаю том меньше и возвращаю файлы." -f $donor.FS, ($used / 1GB), $tmp)
      function Tree-Stat($dir) { $f = @(Get-ChildItem -LiteralPath $dir -Recurse -File -Force -ErrorAction SilentlyContinue |
          Where-Object { $_.FullName -notmatch '\\(System Volume Information|\$RECYCLE\.BIN)\\' }); "{0} файлов, {1} байт" -f $f.Count, ($f | Measure-Object Length -Sum).Sum }
      function Copy-Tree($from, $to) { & robocopy $from $to /E /COPY:DAT /DCOPY:T /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD 'System Volume Information' '$RECYCLE.BIN' | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy $from -> $to : код $LASTEXITCODE" } }
      $from = "$($donor.Letter)\"
      if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
      Out 'Копирую файлы тома на ПК…'; Copy-Tree $from $tmp
      $st0 = Tree-Stat $from; $st1 = Tree-Stat $tmp
      if ($st0 -ne $st1) { throw "копия не совпала с флешкой ($st0 / $st1) — ничего не менял, копия в $tmp." }
      $off = $donor.Part.Offset; $active = $donor.Part.IsActive; $letter = $donor.Letter[0]
      Out 'Пересоздаю том…'
      Remove-Partition -DiskNumber $Disk -PartitionNumber $donor.Part.PartitionNumber -Confirm:$false
      $np = New-Partition -DiskNumber $Disk -Offset $off -Size $newSize
      if ($active) { try { Set-Partition -DiskNumber $Disk -PartitionNumber $np.PartitionNumber -IsActive $true } catch {} }
      Format-Volume -Partition $np -FileSystem $donor.FS -NewFileSystemLabel $donor.Label -Confirm:$false | Out-Null
      try { Set-Partition -DiskNumber $Disk -PartitionNumber $np.PartitionNumber -NewDriveLetter $letter } catch { try { $np | Add-PartitionAccessPath -AssignDriveLetter } catch {} }
      $l2 = (Get-Partition -DiskNumber $Disk -PartitionNumber $np.PartitionNumber).DriveLetter
      if (-not $l2 -or $l2 -eq [char]0) { throw "том пересоздан, но без буквы диска. Файлы — в $tmp, верните их вручную." }
      Out 'Возвращаю файлы…'; Copy-Tree $tmp "${l2}:\"
      $st2 = Tree-Stat "${l2}:\"
      if ($st2 -ne $st0) { throw "файлы вернулись не полностью ($st2, было $st0). Копия сохранена в $tmp." }
      Remove-Item -Recurse -Force $tmp
      Out "Файлы на месте ($st2)."
    } else { throw ("том {0} в файловой системе «{1}» — уменьшить его не умею." -f $donor.Letter, $donor.FS) }
  }
  $d = Get-Disk -Number $Disk
  if ($logical) {
    $before = @(Get-Partition -DiskNumber $Disk | ForEach-Object { "$($_.Offset)" })
    $dp = Join-Path $env:TEMP 'priemka-diskpart.txt'
    "select disk $Disk`ncreate partition logical size=$([int]($needVol / 1MB))" | Out-File -Encoding ascii $dp
    $o = diskpart /s $dp | Out-String
    Update-Disk -Number $Disk -ErrorAction SilentlyContinue
    $p = Get-Partition -DiskNumber $Disk | Where-Object { "$($_.Offset)" -notin $before } | Select-Object -First 1
    if (-not $p) { throw "diskpart не создал логический раздел: $($o.Trim())" }
    try { Set-Partition -DiskNumber $Disk -PartitionNumber $p.PartitionNumber -MbrType 12 } catch {}
  } else {
    $size = [Math]::Min($needVol, [Math]::Floor($d.LargestFreeExtent / 1MB) * 1MB)
    if ($d.PartitionStyle -eq 'MBR') { $p = New-Partition -DiskNumber $Disk -Size $size -MbrType FAT32 } else { $p = New-Partition -DiskNumber $Disk -Size $size }
  }
  Format-Volume -Partition $p -FileSystem FAT32 -NewFileSystemLabel 'PRIEMKA' -Confirm:$false | Out-Null
  $dst = Letter-Of $Disk $p.PartitionNumber
  Out "Создан том $dst PRIEMKA."
  $script:total = (Sys-Files | Measure-Object Length -Sum).Sum; $script:done = 0; $script:t0 = Get-Date
  Write-System $dst "Флешка $($dst.TrimEnd('\'))"
  Set-SharedBoot $Disk $false
  Out "@@OK $($dst.TrimEnd('\'))"
}

# ---------- обновить готовые ----------
function Do-Update {
  $ls = @($Letters -split '[,; ]+' | Where-Object { $_ } | ForEach-Object { $_.Trim(':\')[0] })
  if (-not $ls) { throw 'не указаны флешки для обновления.' }
  $one = (Sys-Files | Measure-Object Length -Sum).Sum
  $script:total = $one * $ls.Count; $script:done = 0; $script:t0 = Get-Date
  if ($TestDir) {  # проверка скрипта: «флешка» — папка
    Write-System ($TestDir.TrimEnd('\') + '\') 'Тест'
    Out "@@OK $TestDir"; return
  }
  foreach ($l in $ls) {
    $v = Get-Volume -DriveLetter $l
    if ($v.FileSystemLabel -ne 'PRIEMKA') { throw "$l`: — не флешка приёмки (метка «$($v.FileSystemLabel)»)." }
    Out "=== Флешка ${l}:"
    Write-System "${l}:\" "Флешка ${l}:"
    $script:done = $one * ([array]::IndexOf($ls, $l) + 1)
    try { Set-SharedBoot (Get-Partition -DriveLetter $l).DiskNumber $true } catch {}
    $n = @(Get-ChildItem "${l}:\ПРИЁМКА\отчёты" -Filter *.json -ErrorAction SilentlyContinue).Count
    Out "${l}: обновлена · отчётов на флешке: $n"
  }
  Out "@@OK $($ls -join ',')"
}

switch ($Mode) {
  'wipe' { Do-Wipe }
  'add' { Do-Add }
  'update' { Do-Update }
  default { throw "неизвестный режим «$Mode»" }
}
exit 0
