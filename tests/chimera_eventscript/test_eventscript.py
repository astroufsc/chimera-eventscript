# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""EventScript against core's FakeCamera; the script is a recorder in a temp dir."""

import logging
import random
import stat
import sys
import threading
import time

import pytest
from chimera.core.bus import Bus
from chimera.core.manager import Manager
from chimera.core.site import Site
from chimera.instruments.fakecamera import FakeCamera

from chimera_eventscript.controllers.eventscript import EventScript

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell scripts")


@pytest.fixture
def manager():
    bus = Bus(f"tcp://127.0.0.1:{random.randint(20000, 60000)}")
    bus_thread = threading.Thread(target=bus.run_forever, daemon=True)
    bus_thread.start()
    assert bus._bus_started.wait(5)
    manager = Manager(bus, site=Site())
    yield manager
    manager.shutdown()
    bus.shutdown()
    bus_thread.join(timeout=10)


@pytest.fixture
def chimera_log(caplog):
    # chimera's logger does not propagate to the root logger caplog listens on
    logger = logging.getLogger("chimera")
    logger.addHandler(caplog.handler)
    yield caplog
    logger.removeHandler(caplog.handler)


def write_script(path, body):
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def recorder(tmp_path):
    calls = tmp_path / "calls.txt"
    script = write_script(tmp_path / "record.sh", f'echo "$1 $2" >> {calls}')
    return script, calls


def wait_for_lines(path, count, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and len(path.read_text().splitlines()) >= count:
            return path.read_text().splitlines()
        time.sleep(0.1)
    return path.read_text().splitlines() if path.exists() else []


def start(manager, script, **config):
    manager.add_class(FakeCamera, "fake")
    manager.add_class(
        EventScript,
        "events",
        {"camera": "/FakeCamera/fake", "camera_readoutcomplete_script": str(script)}
        | config,
    )
    return manager.get_proxy("/FakeCamera/fake")


def instance(manager):
    return manager.resources.get("/EventScript/events").instance


def test_runs_the_script_for_each_frame(manager, recorder, tmp_path):
    script, calls = recorder
    camera = start(manager, script)
    camera.expose(
        exptime=0.1,
        frames=2,
        interval=0.1,
        filename=str(tmp_path / "frame.fits"),
        type="OBJECT",
    )
    assert sorted(wait_for_lines(calls, 2)) == [
        "frame-001.fits OBJECT",
        "frame.fits OBJECT",
    ]


def test_frame_on_another_machine(manager, recorder):
    # the camera's file:// path does not exist here and there is no image server
    script, calls = recorder
    start(manager, script)
    instance(manager).run_script(str(script), "file:///elsewhere/x.fits,None", "OK")
    assert calls.read_text().splitlines() == ["x.fits UNKNOWN"]


def test_windows_path_keeps_only_the_basename(manager, recorder):
    script, calls = recorder
    start(manager, script)
    instance(manager).run_script(str(script), r"file://C:\data\y.fits,None", "OK")
    assert calls.read_text().splitlines() == ["y.fits UNKNOWN"]


def test_failed_readout_runs_nothing(manager, recorder):
    script, calls = recorder
    start(manager, script)
    instance(manager).run_script(
        str(script), "file:///elsewhere/x.fits,None", "ABORTED"
    )
    assert not calls.exists()


def test_hung_script_is_killed(manager, tmp_path, chimera_log):
    script = write_script(tmp_path / "hang.sh", "sleep 30")
    start(manager, script, script_timeout=1)
    t0 = time.monotonic()
    instance(manager).run_script(str(script), "file:///elsewhere/x.fits,None", "OK")
    assert time.monotonic() - t0 < 10
    assert "killed after 1 s" in chimera_log.text


def test_failing_script_is_logged(manager, tmp_path, chimera_log):
    script = write_script(tmp_path / "fail.sh", "exit 3")
    start(manager, script)
    instance(manager).run_script(str(script), "file:///elsewhere/x.fits,None", "OK")
    assert "exit status 3" in chimera_log.text


def test_stopped_controller_runs_nothing(manager, recorder, tmp_path):
    script, calls = recorder
    camera = start(manager, script)
    manager.stop("/EventScript/events")
    camera.expose(exptime=0.1, frames=1, filename=str(tmp_path / "late.fits"))
    time.sleep(2)
    assert not calls.exists()
