# PC Priemka

[Русский](README.md) · [Build and debug notes (Russian)](docs/build-notes.md)

**A bootable USB toolkit and desktop app for accepting batches of PCs.** Compare delivered hardware against contracts or technical specifications, run diagnostics, and turn the results into an inventory and an Excel acceptance report. The Ubuntu 26.04 live system boots independently of the installed OS and supports UEFI Secure Boot.

![Demo PC screen comparing expected and detected hardware](docs/screenshots/comparison.png)

## From specification to acceptance report

1. **Set up the batch.** Use the desktop app to define the configurations and hardware requirements. Start with the [sample batch file](kit/batch.example.json).
2. **Boot the target PC from USB.** Select the configuration, compare the detected hardware, and run the relevant checks. Hardware identifiers let the toolkit recognize a PC on retest.
3. **Collect the results.** HTML and JSON reports stay on the drive under `ПРИЁМКА/отчёты/`. The desktop app combines reports from multiple drives, flags duplicates, and exports an Excel acceptance report.

![Desktop acceptance report populated with demo data](docs/screenshots/desktop.png)

[Individual HTML report](docs/screenshots/report.png)

Screenshots use synthetic data. The application and generated reports are in Russian.

## Hardware checks

| Component | Inventory and tests |
| --- | --- |
| CPU | Model, core and thread counts, stress test, and temperature |
| Memory | Capacity, type, speed, module details, and stress test |
| GPU | Model, VRAM, driver, PCIe link, and Vulkan memory test |
| Storage | Model, type, capacity, SMART, and read performance. A separate write benchmark is available for new SSDs |
| Other | Motherboard, Ethernet, Wi-Fi, and manual display, 3D, and audio checks |

## Build on Windows

Install Docker Desktop, Git Bash, and Python. The desktop app uses WebView2 on Windows 10/11.

```bash
MSYS_NO_PATHCONV=1 bash build.sh
python -m pip install pywebview pyinstaller
python make-kit.py
```

The kit is written to `out/Приёмка ПК/` and includes `Приёмка ПК.exe`, boot files, and instructions. The full USB write mode erases the selected drive. Verify the drive letter and back up any data you want to keep before proceeding.
