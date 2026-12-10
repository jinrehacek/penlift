import json
import os
import threading

import ink


def test_concurrent_saves_of_one_note_all_land(tmp_path):
    # Two editor tabs, or an autosave racing the Save button, used to share one temp file, and the slower
    # save failed with FileNotFoundError once the faster one had renamed it away.
    path = str(tmp_path / "note.ink.json")
    errors = []

    def saver(n):
        try:
            for i in range(30):
                ink.save({"pages": [], "writer": n, "i": i}, path)
        except Exception as error:  # the test reports every failure, not just the first
            errors.append(error)

    threads = [threading.Thread(target=saver, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert json.loads((tmp_path / "note.ink.json").read_text())["i"] == 29
    assert os.listdir(tmp_path) == ["note.ink.json"]
    assert os.stat(path).st_mode & 0o777 == 0o644
