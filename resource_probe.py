"""Measure the actual local Uvicorn process on disposable state. No cloud transport."""

import argparse
import ctypes
import json
import os
import threading
import time
from pathlib import Path
from unittest.mock import patch
from genie.server import LocalServer
import reliability


def memory():
    if os.name == "nt":
        from ctypes import wintypes as w

        class Counters(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("faults", w.DWORD)] + [
                (n, ctypes.c_size_t) for n in "peak rss a b c d e f".split()
            ]

        c = Counters()
        c.size = ctypes.sizeof(c)
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
            w.HANDLE(-1), ctypes.byref(c), c.size
        ):
            raise OSError
        return c.rss, c.peak
    fields = {
        line.split(":")[0]: int(line.split()[1]) * 1024
        for line in Path("/proc/self/status").read_text().splitlines()
        if line.startswith(("VmRSS:", "VmHWM:"))
    }
    return fields["VmRSS"], fields["VmHWM"]


def factory():
    import atexit

    path = Path(os.environ["DB"])
    report = {"before_app": memory()[0]}
    import importlib

    importlib.import_module("commerce")
    report["catalogue_loaded"], report["peak_through_catalogue"] = memory()
    app = (
        reliability.mock_app()
        if os.getenv("PROBE_MOCK") == "1"
        else reliability.measured_app()
    )
    report["app_loaded"] = memory()[0]

    def sample():
        while True:
            try:
                rss, peak = memory()
                size = sum(p.stat().st_size for p in path.parent.glob(path.name + "*"))
                if path.with_suffix(".active").exists():
                    report["busy_sample_max"] = max(
                        report.get("busy_sample_max", 0), rss
                    )
                else:
                    report.update(idle=rss, db_start=size)
                report.update(
                    peak_rss=peak, peak_sqlite=max(report.get("peak_sqlite", 0), size)
                )
            except OSError:
                pass
            time.sleep(0.05)

    threading.Thread(target=sample, daemon=True).start()

    @atexit.register
    def save():
        path.with_suffix(".resources").write_text(json.dumps(report))

    return app


def probe(n, mock=False):
    with patch.dict(
        os.environ, GENIE_CHAT_RPM="2" if mock else "60", PROBE_MOCK=str(int(mock))
    ):
        s = LocalServer(factory="resource_probe:factory")
        began = time.perf_counter()
        with s:
            startup = round(1000 * (time.perf_counter() - began), 2)
            time.sleep(0.6)
            path = Path(s.path)
            path.with_suffix(".active").touch()
            result = reliability.collect(s, n, mock)
            result.update(
                start_to_home_ms=startup,
                bytes=json.loads(path.with_suffix(".resources").read_bytes()),
                db_after_close=path.stat().st_size,
            )
            print(
                n,
                mock,
                startup,
                result["bytes"],
                result["db_after_close"],
                result["completed"],
                result["latency_ms"],
            )
            return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("path", type=Path)
    out = p.parse_args().path
    if not __debug__ or out.exists():
        raise SystemExit(2)
    report = dict(
        ordinary=[probe(n) for n in (5, 10, 20)],
        mock_pressure=probe(5, True),
        platform=os.name,
        live=False,
    )
    with out.open("x") as f:
        json.dump(report, f, indent=2)
