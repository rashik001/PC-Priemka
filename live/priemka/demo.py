"""Фиктивный ПК для разработки интерфейса на Mac (PRIEMKA_DEMO=1)."""


def inventory():
    return {
        "cpu": {"model": "Intel(R) Core(TM) i5-14400F", "cores": 10, "threads": 16, "sockets": 1, "max_mhz": 4700, "base_mhz": 2500, "l3_mb": 20},
        "ram": {"total_gb": 16, "visible_gb": 15.5, "type": "DDR5", "speed": 5600, "configured_speed": 4800,
                "vendors": ["Kingston"],
                "modules": [
                    {"slot": "DIMM_A2", "size_gb": 8, "type": "DDR5", "speed": 5600, "configured_speed": 4800,
                     "vendor": "Kingston", "part": "KF556C40-8", "serial": "A1B2C3D4"},
                    {"slot": "DIMM_B2", "size_gb": 8, "type": "DDR5", "speed": 5600, "configured_speed": 4800,
                     "vendor": "Kingston", "part": "KF556C40-8", "serial": "A1B2C3D5"}],
                "spd": [{"addr": "0-0050", "type": "DDR5", "speed": 4800, "cl": 40, "vendor": "Kingston",
                         "dram_vendor": "SK hynix", "part": "KF556C40-8", "serial": "A1B2C3D4",
                         "date": "2026 г., неделя 31", "xmp": True, "expo": False, "hex": "12" * 64}]},
        "gpus": [{"pci": "0000:01:00.0", "vendor_id": "10de", "device_id": "2d05", "vendor": "NVIDIA Corporation",
                  "name": "NVIDIA GeForce RTX 5060", "driver": "nvidia", "vram_gb": 8, "integrated": False,
                  "driver_version": "615.71.09", "serial": "", "pcie_width_max": "8", "pcie_speed_max": "32.0 GT/s PCIe"}],
        "disks": [{"dev": "nvme0n1", "kind": "NVMe", "size_gb": 512, "model": "Samsung SSD 990 EVO 512GB",
                   "serial": "S7DEMO123456", "firmware": "1B2QKXJ7", "transport": "nvme",
                   "pcie": {"gen": 4, "width": 4, "gen_max": 4, "width_max": 4, "slot_gen": 4, "slot_width": 4},
                   "smart": {"available": True, "passed": True, "hours": 0, "temp": 38, "percentage_used": 0,
                             "media_errors": 0, "critical_warning": 0, "written_gb": 0}}],
        "board": {"vendor": "ASUSTeK COMPUTER INC.", "model": "PRIME B760M-A",
                  "system_vendor": "System manufacturer", "system_model": "System Product Name",
                  "system_serial": "System Serial Number", "uuid": "8a1b2c3d-0000-1111-2222-333344445555",
                  "bios": "1820", "bios_date": "09/12/2026", "chassis_serial": ""},
        "optical": [{"dev": "sr0", "vendor": "HL-DT-ST", "model": "DVDRAM GH24NSD5", "firmware": "LS00",
                     "usb": False}],
        "network": [{"name": "enp4s0", "mac": "a8:5e:45:12:34:56", "link": True, "speed": 1000, "wifi": False,
                     "driver": "r8169", "kind": "Ethernet", "model": "Realtek RTL8125 2.5GbE Controller", "usb": False},
                    {"name": "wlp5s0", "mac": "c8:94:02:ab:cd:ef", "link": False, "speed": 0, "wifi": True,
                     "driver": "iwlwifi", "kind": "Wi-Fi", "model": "Intel Wi-Fi 6E AX211", "usb": False}],
        "audio": [{"pci": "0000:00:1f.3", "model": "Intel Raptor Lake High Definition Audio Controller", "hdmi": False},
                  {"pci": "0000:01:00.1", "model": "NVIDIA Device 22eb", "hdmi": True}],
        "secure_boot": True, "kernel": "demo",
        "nvidia_driver": {"loaded": True, "version": "615.71.09", "errors": [], "needed": True},
    }
