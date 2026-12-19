from survivalai.progress import RateWindow, human_bytes, human_duration, read_status, render_bar, write_status


def test_rate_window_uses_recent_rate():
    w = RateWindow(window_sec=1800)
    # Slow start: 1 MB/s for an hour...
    for t in range(0, 3600, 60):
        w.add(t * 1e6, now=t)
    # ...then 10 MB/s for 30 minutes. The estimate should follow the new rate.
    done = 3540e6
    for t in range(3600, 5400 + 1, 60):
        done += 600e6
        w.add(done, now=t)
    assert 9e6 < w.rate() < 11e6
    eta = w.eta(done, done + 100e6)
    assert 9 < eta < 11


def test_eta_edge_cases():
    w = RateWindow()
    assert w.eta(0, 100) is None
    w.add(100, now=0)
    w.add(100, now=10)
    assert w.eta(100, 100) == 0.0


def test_formatting():
    assert human_bytes(1536) == "1.5 KB"
    assert human_duration(3725) == "1h 02m"
    assert human_duration(None) == "--"
    assert "50.0%" in render_bar(0.5, 60)


def test_status_file_roundtrip(tmp_path):
    p = tmp_path / "s.json"
    write_status(p, state="loading", percent=12.5)
    s = read_status(p)
    assert s["state"] == "loading" and s["percent"] == 12.5 and "updated" in s
    assert read_status(tmp_path / "missing.json") == {}
