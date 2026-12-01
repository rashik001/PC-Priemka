# Обновить систему приёмки на уже готовых флешках (метка PRIEMKA) из out\usb без форматирования.
# Папку ПРИЁМКА (партия, шаблоны, отчёты) не трогает — заменяется только программа приёмки.html.
param([string]$TestDir)  # для проверки скрипта: папка вместо флешки
$ErrorActionPreference = "Stop"
$src = Join-Path (Split-Path -Parent $PSScriptRoot) "out\usb"
$files = @("casper\filesystem.squashfs", "casper\filesystem.size", "casper\initrd", "casper\vmlinuz",
           "EFI\BOOT\BOOTX64.EFI", "EFI\BOOT\grubx64.efi", "EFI\BOOT\mmx64.efi", "boot\grub\grub.cfg", ".disk\info",
           "ПРИЁМКА\Программа приёмки.html")

function Root($v) { if ($TestDir) { $TestDir } else { "$($v.DriveLetter):\" } }
function Pause-Exit($code) { Write-Host ""; Read-Host "Нажмите Enter, чтобы закрыть окно" | Out-Null; exit $code }

if (-not (Test-Path (Join-Path $src "casper\filesystem.squashfs"))) {
    Write-Host "Нет собранного образа в $src" -ForegroundColor Red; Pause-Exit 1
}
$info = Get-Content (Join-Path $src ".disk\info") -ErrorAction SilentlyContinue
$vols = @(Get-Volume | Where-Object { $_.FileSystemLabel -eq "PRIEMKA" -and $_.DriveLetter })
if ($TestDir) { $vols = @([pscustomobject]@{ DriveLetter = $null; Size = 0 }) }
if (-not $vols) { Write-Host "Флешки с меткой PRIEMKA не найдены. Вставьте флешку и запустите снова." -ForegroundColor Red; Pause-Exit 1 }

Write-Host "Новая версия: $info" -ForegroundColor Cyan
Write-Host "Найдены флешки приёмки:"
foreach ($v in $vols) {
    $old = Get-Content (Join-Path (Root $v) ".disk\info") -ErrorAction SilentlyContinue
    Write-Host ("  {0}  {1:N1} ГБ   сейчас: {2}" -f (Root $v), ($v.Size / 1GB), $old)
}
$ans = Read-Host "Обновить все эти флешки? Отчёты и партия сохранятся. Enter - да, N - нет"
if ($ans -match '^[NnНн]') { Write-Host "Отменено."; Pause-Exit 0 }

$bad = 0
foreach ($v in $vols) {
    $dst = Root $v
    Write-Host ""; Write-Host "=== Флешка $dst" -ForegroundColor Cyan
    foreach ($f in $files) {
        $s = Join-Path $src $f; $d = Join-Path $dst $f
        if (-not (Test-Path $s)) { continue }
        New-Item -ItemType Directory -Force (Split-Path -Parent $d) | Out-Null
        Write-Host ("  {0,-40}" -f $f) -NoNewline
        # через временное имя: если запись оборвётся, старый файл останется целым
        Copy-Item $s "$d.new" -Force
        Move-Item "$d.new" $d -Force
        if ((Get-FileHash $s -Algorithm MD5).Hash -eq (Get-FileHash $d -Algorithm MD5).Hash) {
            Write-Host "ok" -ForegroundColor Green
        } else { Write-Host "ОШИБКА: файл записался с искажениями" -ForegroundColor Red; $bad++ }
    }
    if (Test-Path "$dst\priemka-update") { Remove-Item -Recurse -Force "$dst\priemka-update" }
    # приёмка добавлена отдельным томом рядом с Windows: её загрузчик стоит и на соседнем разделе — обновить и там
    if ($v.DriveLetter) {
        $disk = (Get-Partition -DriveLetter $v.DriveLetter).DiskNumber
        foreach ($p in Get-Partition -DiskNumber $disk) {
            if (-not $p.DriveLetter -or $p.DriveLetter -eq $v.DriveLetter) { continue }
            $eb = "$($p.DriveLetter):\EFI\BOOT"
            if (-not (Test-Path "$eb\bootx64-windows.efi")) { continue }
            foreach ($n in "BOOTX64.EFI", "grubx64.efi", "mmx64.efi") { Copy-Item (Join-Path $src "EFI\BOOT\$n") "$eb\$n" -Force }
            Write-Host "  загрузчик на соседнем разделе $($p.DriveLetter): обновлён" -ForegroundColor Green
        }
    }
    $n = @(Get-ChildItem "$dst\ПРИЁМКА\отчёты" -Filter *.json -ErrorAction SilentlyContinue).Count
    Write-Host "  отчётов на флешке: $n, партия: $(if (Test-Path "$dst\ПРИЁМКА\партия.json") {'есть'} else {'нет'})"
}
Write-Host ""
if ($bad) { Write-Host "Есть ошибки записи ($bad) — флешка, возможно, неисправна." -ForegroundColor Red; Pause-Exit 1 }
Write-Host "ГОТОВО. Извлеките флешки через «Безопасное извлечение»." -ForegroundColor Green
Pause-Exit 0
