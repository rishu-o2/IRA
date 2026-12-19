from ira.watch import BatteryWatch


def test_low_battery_is_announced_once_per_level():
    said, state = [], {"v": (50, False)}
    watch = BatteryWatch(said.append, lambda: state["v"])
    assert watch.check() is None
    state["v"] = (20, False)
    assert "20 percent" in watch.check()
    assert watch.check() is None                    # not again at the same level
    state["v"] = (9, False)
    assert "plug in now" in watch.check()
    state["v"] = (8, False)
    assert watch.check() is None
    state["v"] = (60, True)                         # charged: quiet, and ready to warn again
    assert watch.check() is None
    state["v"] = (19, False)
    assert watch.check() is not None
    assert len(said) == 3


def test_plugged_in_or_unknown_says_nothing():
    said = []
    assert BatteryWatch(said.append, lambda: (5, True)).check() is None
    assert BatteryWatch(said.append, lambda: None).check() is None
    assert said == []
