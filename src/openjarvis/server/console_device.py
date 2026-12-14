"""Current host measurements for the voice console. I/O counters are in bytes."""

from __future__ import annotations

import time
from contextlib import suppress
from functools import cache
from typing import Any

import psutil

from openjarvis.core.config import _detect_cpu_brand

_cpu_name = cache(_detect_cpu_brand)
_counter_errors = (OSError, RuntimeError, NotImplementedError, psutil.Error)


def _gpu_readings() -> list[dict[str, Any]]:
    try:
        import pynvml as nvml
    except (ImportError, OSError):
        return []

    devices = []
    try:
        nvml.nvmlInit()
    except nvml.NVMLError:
        return []
    try:
        for index in range(nvml.nvmlDeviceGetCount()):
            try:
                handle = nvml.nvmlDeviceGetHandleByIndex(index)
            except nvml.NVMLError:
                continue
            device: dict[str, Any] = {
                "index": index,
                "name": None,
                "percent": None,
                "used_bytes": None,
                "total_bytes": None,
            }
            # Some drivers expose VRAM but do not expose utilization.
            with suppress(nvml.NVMLError):
                name = nvml.nvmlDeviceGetName(handle)
                device["name"] = (
                    name.decode(errors="replace") if isinstance(name, bytes) else name
                )
            with suppress(nvml.NVMLError):
                device["percent"] = nvml.nvmlDeviceGetUtilizationRates(handle).gpu
            with suppress(nvml.NVMLError):
                memory = nvml.nvmlDeviceGetMemoryInfo(handle)
                if 0 <= memory.used <= memory.total < 2**63:
                    device.update(used_bytes=memory.used, total_bytes=memory.total)
            devices.append(device)
    except nvml.NVMLError:
        pass
    finally:
        with suppress(nvml.NVMLError):
            nvml.nvmlShutdown()
    return devices


def read_console_device() -> dict[str, Any]:
    cpu = psutil.cpu_percent(interval=0.1)
    memory = psutil.virtual_memory()
    disks = None
    network = None
    with suppress(*_counter_errors):
        counters = psutil.disk_io_counters(perdisk=True)
        if counters:
            disks = [
                {
                    "name": name,
                    "read_bytes": io.read_bytes,
                    "write_bytes": io.write_bytes,
                }
                for name, io in sorted(counters.items())
                if not name.startswith(("loop", "ram"))
            ]
    with suppress(*_counter_errors):
        io = psutil.net_io_counters()
        if io is not None:
            network = {"received_bytes": io.bytes_recv, "sent_bytes": io.bytes_sent}
    return {
        "sample_time": time.monotonic(),
        "cpu_percent": cpu,
        "cpu_name": _cpu_name(),
        "cpu_threads": psutil.cpu_count(),
        "memory_percent": memory.percent,
        "memory_used_bytes": memory.total - memory.available,
        "memory_total_bytes": memory.total,
        "disks": disks,
        "network": network,
        "gpus": _gpu_readings(),
    }
