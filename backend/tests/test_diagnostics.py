from ira import diagnostics
from ira.capabilities import CAPABILITIES


def stats(**over):
    base = {"cpu": 12.0, "memory": 48.0, "disks": [{"name": "C:", "percent": 60.0, "free_gb": 120.0}],
            "battery": {"percent": 65, "plugged": False}, "online": True, "uptime_hours": 5.2, "busiest": None}
    return {**base, **over}


def test_a_healthy_laptop_reports_all_normal():
    text = diagnostics.report(stats())
    assert text.startswith("All systems normal, boss.")
    assert "Processor 12 percent, memory 48 percent." in text and "Battery 65 percent, on battery." in text
    assert "C: 120 gigabytes" in text and "up for 5 hours" in text


def test_problems_come_first():
    text = diagnostics.report(stats(cpu=93.0, disks=[{"name": "E:", "percent": 96.0, "free_gb": 4.0}], online=False,
                                    battery={"percent": 12, "plugged": False}, busiest={"name": "chrome", "percent": 61}))
    assert text.startswith("Attention needed: the processor is at 93 percent; drive E: has only 4 gigabytes free; "
                           "the battery is at 12 percent and not charging; there is no internet connection.")
    assert "chrome is the busiest program" in text and text.endswith("Offline.")


def test_the_real_laptop_can_be_read_and_the_capability_exists():
    text = diagnostics.report()
    assert "Processor" in text and "memory" in text
    assert "status_report" in CAPABILITIES
