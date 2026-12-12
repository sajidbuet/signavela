import io
import os
import threading

import pytest
from PIL import Image

from signage import jsonio, paths
from signage_admin import images, storage


def png(w=800, h=600, mode="RGB", color=(200, 30, 30)):
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, "PNG")
    return b.getvalue()


def test_initial_and_conflict():
    storage.ensure_initial()
    cfg = storage.load_config()
    assert cfg["revision"] == 1
    new, _ = storage.save(lambda c: c["screens"]["left"].update(url="https://example.org/"), 1)
    assert new["revision"] == 2
    with pytest.raises(storage.Conflict):
        storage.save(lambda c: None, 1)
    assert storage.history_list()[0]["revision"] == 1


def test_invalid_not_written():
    storage.ensure_initial()
    with pytest.raises(storage.Invalid):
        storage.save(lambda c: c["screens"]["left"].update(url="http://127.0.0.1:9222/"), 1)
    assert storage.load_config()["revision"] == 1


def test_parallel_saves_one_wins():
    storage.ensure_initial()
    results = []

    def worker():
        try:
            storage.save(lambda c: None, 1)
            results.append("ok")
        except storage.Conflict:
            results.append("conflict")
    ts = [threading.Thread(target=worker) for _ in range(4)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert sorted(results) == ["conflict"] * 3 + ["ok"]


def test_ingest_rejects_and_converts():
    with pytest.raises(images.Rejected):
        images.ingest(b"MZ\x90\x00 not an image" * 100)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
    with pytest.raises(images.Rejected):
        images.ingest(svg)
    b = io.BytesIO()
    Image.new("1", (30000, 30000)).save(b, "PNG")  # 900 MP bomb, tiny file
    with pytest.raises(images.Rejected):
        images.ingest(b.getvalue())
    jpeg, thumb, w, h = images.ingest(png(3840, 2160))
    assert (w, h) == (1920, 1080)
    assert Image.open(io.BytesIO(jpeg)).format == "JPEG"
    jpeg, _, w, h = images.ingest(png(400, 300))
    assert (w, h) == (400, 300)  # never upscaled
    jpeg, _, _, _ = images.ingest(png(100, 100, "RGBA", (255, 255, 255, 0)))
    assert Image.open(io.BytesIO(jpeg)).getpixel((50, 50))[0] < 10  # transparent -> black


def test_exif_rotation_applied():
    im = Image.new("RGB", (400, 200), (0, 0, 255))
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 CW
    b = io.BytesIO()
    im.save(b, "JPEG", exif=exif.tobytes())
    _, _, w, h = images.ingest(b.getvalue())
    assert (w, h) == (200, 400)


def test_add_delete_reconcile():
    storage.ensure_initial()
    jpeg, thumb, w, h = images.ingest(png())
    name = storage.add_image(jpeg, thumb, w, h, "poster.png")
    with pytest.raises(storage.Refused):
        storage.add_image(jpeg, thumb, w, h, "again.png")
    storage.save(lambda c: c["screens"]["right"]["gallery"].update(images=[name]), 1)
    storage.delete_image(name, 2)
    cfg = storage.load_config()
    assert cfg["screens"]["right"]["gallery"]["images"] == []
    assert os.path.exists(os.path.join(paths.IMAGES_DIR, name))  # removed only after grace period
    # orphan file + selection pointing to a missing image are repaired at start-up
    open(os.path.join(paths.IMAGES_DIR, "ffffffffffff.jpg"), "wb").close()
    storage.save(lambda c: c["screens"]["left"]["gallery"].update(images=["aaaaaaaaaaaa.jpg"]), cfg["revision"])
    fixes = storage.reconcile()
    assert any("unindexed" in f for f in fixes) and any("missing images" in f for f in fixes)
    assert storage.load_config()["screens"]["left"]["gallery"]["images"] == []


def test_prune_old_exceptions(monkeypatch):
    monkeypatch.setenv("SIGNAGE_FAKE_NOW", "2026-12-11T10:00:00+06:00")
    storage.ensure_initial()
    old = {"date": "2026-08-01", "type": "on", "hours": None, "note": ""}
    recent = {"date": "2026-11-01", "type": "on", "hours": None, "note": ""}
    new, _ = storage.save(lambda c: c["schedule"].update(exceptions=[old, recent]), 1)
    assert [e["date"] for e in new["schedule"]["exceptions"]] == ["2026-11-01"]


def test_rebuild_request():
    storage.request_rebuild()
    assert storage.rebuild_pending()
