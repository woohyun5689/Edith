"""Hardware measurements for the voice console."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from openjarvis.server import console_device


def test_unsupported_disks_do_not_hide_cpu_memory_or_network(monkeypatch):
    stats = console_device.psutil
    monkeypatch.setattr(stats, "cpu_percent", lambda interval: 22.5)
    monkeypatch.setattr(
        stats,
        "virtual_memory",
        lambda: SimpleNamespace(percent=37.5, total=8000, available=5000),
    )
    monkeypatch.setattr(stats, "disk_io_counters", MagicMock(side_effect=OSError))
    monkeypatch.setattr(
        stats, "net_io_counters", lambda: SimpleNamespace(bytes_recv=1024, bytes_sent=0)
    )
    monkeypatch.setattr(console_device, "_gpu_readings", lambda: [])
    sample = console_device.read_console_device()
    assert sample["cpu_percent"] == 22.5
    assert sample["memory_percent"] == 37.5
    assert sample["memory_used_bytes"] == 3000
    assert sample["disks"] is None
    assert sample["network"] == {"received_bytes": 1024, "sent_bytes": 0}


def test_partial_gpu_sensor_keeps_vram_and_releases_driver(monkeypatch):
    class DriverError(Exception):
        pass

    driver = MagicMock()
    driver.NVMLError = DriverError
    driver.nvmlDeviceGetCount.return_value = 1
    driver.nvmlDeviceGetName.return_value = b"GPU"
    driver.nvmlDeviceGetUtilizationRates.side_effect = DriverError
    driver.nvmlDeviceGetMemoryInfo.return_value = SimpleNamespace(used=200, total=1000)
    monkeypatch.setitem(sys.modules, "pynvml", driver)
    assert console_device._gpu_readings() == [
        {
            "index": 0,
            "name": "GPU",
            "percent": None,
            "used_bytes": 200,
            "total_bytes": 1000,
        }
    ]
    driver.nvmlShutdown.assert_called_once()
