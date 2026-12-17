# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""EventScript listening to a fake camera on another chimera bus, offline."""

import datetime as dt
import logging
import random
import socket
import stat
import sys
import threading
import time
import urllib.request

import numpy as np
import pytest
from astropy.config import paths
from astropy.io import fits
from astropy.utils import data as astropy_data
from chimera.core.bus import Bus, EventId
from chimera.core.chimeraobject import ChimeraObject
from chimera.core.event import event
from chimera.core.manager import Manager
from chimera.core.site import Site
from chimera.instruments.fakecamera import FakeCamera
from chimera.interfaces.camera import CameraStatus

from chimera_eventscript.controllers.eventscript import EventScript, last_noon_date

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell scripts")


class FakeReadout(ChimeraObject):
    """Publishes readout_complete as a camera does once a frame is saved."""

    @event
    def readout_complete(self, image_url, status):
        pass


class Chimera:
    """A bus and its manager on a fixed port, so it can be restarted."""

    def __init__(self, port):
        self.port = port
        self.start()

    def start(self):
        deadline = time.monotonic() + 10
        while True:
            try:
                self.bus = Bus(f"tcp://127.0.0.1:{self.port}")
                break
            except Exception:
                # the previous bus may hold the port for a moment
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)
        self.thread = threading.Thread(target=self.bus.run_forever, daemon=True)
        self.thread.start()
        assert self.bus._bus_started.wait(5)
        self.manager = Manager(self.bus, site=Site())

    def stop(self):
        self.manager.shutdown()
        self.bus.shutdown()
        self.thread.join(timeout=10)


class Camera(Chimera):
    def start(self):
        super().start()
        self.manager.add_class(FakeReadout, "cam")

    @property
    def location(self):
        return f"{self.bus.url.bus}/FakeReadout/cam"

    def subscribed(self):
        return bool(self.bus.subscribers(EventId(self.location, "readout_complete")))

    def readout(self, image_url, status=CameraStatus.OK, **kwargs):
        cam = self.manager.resources.get("/FakeReadout/cam").instance
        cam.readout_complete(image_url, status, **kwargs)


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    """No Python sockets (the bus is nng, in C) and an empty astropy cache."""
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise OSError("no network in tests")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    cache = tmp_path / "astropy-cache"
    cache.mkdir()
    with (
        paths.set_temp_cache(cache),
        astropy_data.conf.set_temp("allow_internet", False),
    ):
        yield
    assert [p for p in cache.rglob("*") if p.is_file()] == []
    assert attempts == []


@pytest.fixture
def ports():
    return random.randint(20000, 39999), random.randint(40000, 60000)


@pytest.fixture
def camera(ports):
    camera = Camera(ports[0])
    yield camera
    camera.stop()


@pytest.fixture
def listener(ports):
    listener = Chimera(ports[1])
    yield listener
    listener.stop()


@pytest.fixture
def chimera_log(caplog):
    # chimera's logger does not propagate to the root logger caplog listens on
    logger = logging.getLogger("chimera")
    logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO)
    yield caplog
    logger.removeHandler(caplog.handler)


@pytest.fixture
def night(tmp_path):
    """Tonight's directory in a stand-in for the shared images disk."""
    path = tmp_path / "mnt" / "images" / last_noon_date()
    path.mkdir(parents=True)
    return path


def write_script(path, body):
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def recorder(tmp_path):
    """A script that writes each call's arguments as one line, "|" after each."""
    calls = tmp_path / "calls.txt"
    body = f"printf '%s|' \"$@\" >> {calls}\necho >> {calls}"
    return write_script(tmp_path / "record.sh", body), calls


def write_frame(path, image_type, compressed=True):
    """A frame as the cameras write it; a .fz keeps the image in HDU 1."""
    data = np.zeros((16, 16), dtype=np.uint16)
    header = fits.Header([("IMAGETYP", image_type, "Image type")])
    if compressed:
        image = fits.CompImageHDU(data=data, header=header, compression_type="RICE_1")
        hdus = [fits.PrimaryHDU(), image]
    else:
        hdus = [fits.PrimaryHDU(data=data, header=header)]
    fits.HDUList(hdus).writeto(path, checksum=True)
    return path


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def lines(path):
    return path.read_text().splitlines() if path.exists() else []


def wait_for_lines(path, count, timeout=15):
    wait_for(lambda: len(lines(path)) >= count, timeout)
    return lines(path)


def listen(listener, camera, script, **config):
    """Start EventScript on the listener's bus, subscribed to the camera."""
    listener.manager.add_class(
        EventScript,
        "events",
        {
            "camera": f"127.0.0.1:{camera.port}/FakeReadout/cam",
            "camera_readoutcomplete_script": str(script),
            "images_dir": None,
            "heartbeat": 0.2,
            "image_wait": 10.0,
        }
        | config,
    )
    return listener.manager.resources.get("/EventScript/events").instance


def subscribed(listener, camera, script, **config):
    events = listen(listener, camera, script, **config)
    assert wait_for(camera.subscribed)
    return events


# a URL from another host, with an image server that must not be used
def url(path, http="http://192.0.2.1:8008/image/1"):
    return f"file://{path},{http}"


def test_compressed_frame_gets_the_legacy_arguments(camera, listener, recorder, night):
    script, calls = recorder
    frame = write_frame(night / "obj-20261213-031502.fits.fz", "OBJECT")
    assert "IMAGETYP" not in fits.getheader(frame, 0)
    subscribed(listener, camera, script, images_dir=str(night.parent))

    camera.readout(url(f"/camera/disk/{night.name}/obj-20261213-031502.fits.fz"))

    assert wait_for_lines(calls, 1) == ["obj-20261213-031502.fits|OBJECT|"]


def test_name_without_fz_finds_the_compressed_frame(camera, listener, recorder, night):
    # a camera saving name.fits on a Windows disk, stored as name.fits.fz here
    script, calls = recorder
    write_frame(night / "bias-20261212-101735.fits.fz", "ZERO")
    subscribed(listener, camera, script, images_dir=str(night.parent))

    camera.readout(url(r"C:\camera\images\bias-20261212-101735.fits", "None"))

    assert wait_for_lines(calls, 1) == ["bias-20261212-101735.fits|ZERO|"]


def test_uncompressed_frame(camera, listener, recorder, night):
    script, calls = recorder
    write_frame(night / "align-20261213-001248.fits", "FOCUS", compressed=False)
    subscribed(listener, camera, script, images_dir=str(night.parent))

    camera.readout(url(f"/camera/disk/{night.name}/align-20261213-001248.fits"))

    assert wait_for_lines(calls, 1) == ["align-20261213-001248.fits|FOCUS|"]


def test_waits_for_the_frame_to_reach_the_disk(camera, listener, recorder, night):
    script, calls = recorder
    subscribed(listener, camera, script, images_dir=str(night.parent))

    camera.readout(url("/camera/disk/sky-20261213-235959.fits.fz"))
    time.sleep(1.5)
    assert lines(calls) == []
    write_frame(night / "sky-20261213-235959.fits.fz", "sky-flat")

    assert wait_for_lines(calls, 1) == ["sky-20261213-235959.fits|sky-flat|"]


def test_frame_that_never_arrives_runs_with_unknown(
    camera, listener, recorder, night, chimera_log
):
    script, calls = recorder
    subscribed(listener, camera, script, images_dir=str(night.parent), image_wait=1)

    t0 = time.monotonic()
    camera.readout(url("/camera/disk/lost-20261213-010101.fits.fz"))

    assert wait_for_lines(calls, 1) == ["lost-20261213-010101.fits|UNKNOWN|"]
    assert time.monotonic() - t0 >= 1
    assert "no IMAGETYP within 1.0 s" in chimera_log.text


def test_imagetyp_sent_with_the_event_is_used(camera, listener, recorder, night):
    script, calls = recorder
    subscribed(listener, camera, script, images_dir=str(night.parent), image_wait=60)

    t0 = time.monotonic()
    camera.readout(url("/camera/disk/flat-20261213-232323.fits.fz"), IMAGETYP="FLAT")

    assert wait_for_lines(calls, 1) == ["flat-20261213-232323.fits|FLAT|"]
    assert time.monotonic() - t0 < 10


def test_argument_template(camera, listener, recorder, night):
    script, calls = recorder
    frame = write_frame(night / "obj-20261213-040000.fits.fz", "OBJECT")
    subscribed(
        listener,
        camera,
        script,
        images_dir=str(night.parent),
        camera_readoutcomplete_args="--type={imagetyp} {path} {filename}",
    )

    camera.readout(url("/camera/disk/obj-20261213-040000.fits.fz"))

    assert wait_for_lines(calls, 1) == [
        f"--type=OBJECT|{frame}|obj-20261213-040000.fits.fz|"
    ]


def test_resubscribes_when_the_camera_comes_back(camera, listener, recorder, night):
    script, calls = recorder
    write_frame(night / "a-20261213-010000.fits.fz", "OBJECT")
    write_frame(night / "b-20261213-020000.fits.fz", "OBJECT")
    subscribed(listener, camera, script, images_dir=str(night.parent))
    camera.readout(url("/camera/disk/a-20261213-010000.fits.fz"))
    assert wait_for_lines(calls, 1) == ["a-20261213-010000.fits|OBJECT|"]

    camera.stop()
    time.sleep(1)  # five heartbeats without an answer
    camera.start()
    assert wait_for(camera.subscribed)
    camera.readout(url("/camera/disk/b-20261213-020000.fits.fz"))

    assert wait_for_lines(calls, 2)[1:] == ["b-20261213-020000.fits|OBJECT|"]


def test_resubscribes_after_a_restart_between_heartbeats(
    camera, listener, recorder, night
):
    script, calls = recorder
    for name in ("a", "b", "c"):
        write_frame(night / f"{name}-20261213-010000.fits.fz", "OBJECT")
    # one check at start, then none until the test makes one
    events = subscribed(
        listener, camera, script, images_dir=str(night.parent), heartbeat=3600
    )
    camera.readout(url("/camera/disk/a-20261213-010000.fits.fz"))
    assert wait_for_lines(calls, 1) == ["a-20261213-010000.fits|OBJECT|"]

    camera.stop()
    camera.start()
    assert wait_for(lambda: camera.bus.url.bus not in listener.bus.stats()["peers"])
    # core keeps no subscription across the restart
    camera.readout(url("/camera/disk/b-20261213-010000.fits.fz"))
    time.sleep(1)
    assert len(lines(calls)) == 1

    events._keep_subscribed()  # the next heartbeat
    assert wait_for(camera.subscribed)
    camera.readout(url("/camera/disk/c-20261213-010000.fits.fz"))

    assert wait_for_lines(calls, 2)[1:] == ["c-20261213-010000.fits|OBJECT|"]


def test_subscribes_when_the_camera_starts_later(camera, listener, recorder, night):
    script, calls = recorder
    write_frame(night / "a-20261213-010000.fits.fz", "OBJECT")
    camera.stop()
    listen(listener, camera, script, images_dir=str(night.parent))
    time.sleep(1)

    camera.start()
    assert wait_for(camera.subscribed)
    camera.readout(url("/camera/disk/a-20261213-010000.fits.fz"))

    assert wait_for_lines(calls, 1) == ["a-20261213-010000.fits|OBJECT|"]


def test_no_duplicate_subscriptions(camera, listener, recorder, night):
    script, calls = recorder
    write_frame(night / "a-20261213-010000.fits.fz", "OBJECT")
    subscribed(listener, camera, script, images_dir=str(night.parent))
    time.sleep(1)  # five heartbeats

    camera.readout(url("/camera/disk/a-20261213-010000.fits.fz"))

    assert wait_for_lines(calls, 1) == ["a-20261213-010000.fits|OBJECT|"]
    time.sleep(1)
    assert len(lines(calls)) == 1
    subs = camera.bus.subscribers(EventId(camera.location, "readout_complete"))
    assert len(subs) == 1


def test_core_fake_camera_on_the_same_bus(listener, recorder, tmp_path):
    # the frame is on this host, at the path in the event
    script, calls = recorder
    listener.manager.add_class(FakeCamera, "fake", {"use_dss": False})
    listener.manager.add_class(
        EventScript,
        "events",
        {"camera": "/FakeCamera/fake", "camera_readoutcomplete_script": str(script)},
    )
    location = f"{listener.bus.url.bus}/FakeCamera/fake"
    assert wait_for(
        lambda: listener.bus.subscribers(EventId(location, "readout_complete"))
    )

    listener.manager.get_proxy("/FakeCamera/fake").expose(
        exptime=0.1,
        frames=2,
        interval=0.1,
        filename=str(tmp_path / "frame.fits"),
        type="OBJECT",
    )

    assert sorted(wait_for_lines(calls, 2)) == [
        "frame-001.fits|OBJECT|",
        "frame.fits|OBJECT|",
    ]


def test_failed_readout_runs_nothing(camera, listener, recorder):
    script, calls = recorder
    events = subscribed(listener, camera, script)
    events.run_script(str(script), None, CameraStatus.ABORTED)
    assert not calls.exists()


def test_hung_script_is_killed(camera, listener, tmp_path, chimera_log, night):
    write_frame(night / "x.fits.fz", "OBJECT")
    script = write_script(tmp_path / "hang.sh", "sleep 30")
    events = subscribed(
        listener, camera, script, images_dir=str(night.parent), script_timeout=1
    )
    t0 = time.monotonic()
    events.run_script(str(script), url("/elsewhere/x.fits.fz"), "OK")
    assert time.monotonic() - t0 < 10
    assert "killed after 1 s" in chimera_log.text


def test_failing_script_is_logged(camera, listener, tmp_path, chimera_log, night):
    write_frame(night / "x.fits.fz", "OBJECT")
    script = write_script(tmp_path / "fail.sh", "exit 3")
    events = subscribed(listener, camera, script, images_dir=str(night.parent))
    events.run_script(str(script), url("/elsewhere/x.fits.fz"), "OK")
    assert "exit status 3" in chimera_log.text


def test_stopped_controller_runs_nothing(camera, listener, recorder, night):
    script, calls = recorder
    write_frame(night / "late.fits.fz", "OBJECT")
    subscribed(listener, camera, script, images_dir=str(night.parent))
    listener.manager.stop("/EventScript/events")
    assert wait_for(lambda: not camera.subscribed())

    camera.readout(url("/camera/disk/late.fits.fz"))
    time.sleep(2)
    assert not calls.exists()


@pytest.mark.parametrize(
    "now, night",
    [
        (dt.datetime(2026, 12, 13, 5, 0), "20261212"),
        (dt.datetime(2026, 12, 12, 23, 59), "20261212"),
        (dt.datetime(2026, 12, 12, 12, 0), "20261212"),
        (dt.datetime(2026, 12, 12, 11, 59), "20261211"),
        (dt.datetime(2027, 1, 1, 3, 0), "20261231"),
    ],
)
def test_night_is_the_last_noon_date(now, night):
    assert last_noon_date(now) == night
