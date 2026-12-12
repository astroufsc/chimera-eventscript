# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller that runs an external script on the camera readout-complete event."""

import datetime as dt
import ntpath
import os
import shlex
import subprocess
import threading
import time

from astropy.io import fits
from chimera.core.chimeraobject import ChimeraObject
from chimera.interfaces.camera import CameraStatus

UNKNOWN = "UNKNOWN"

# seconds between looks for a frame that is not on the disk yet
POLL_INTERVAL = 0.5


def parse_image_url(image_url):
    """(file name, path) of the frame in a "file://<path>,<http url>" event URL."""
    path = image_url.split(",")[0].removeprefix("file://")
    modpath = ntpath if ":\\" in path else os.path
    return modpath.basename(path), path


def last_noon_date(now=None):
    """The night a frame belongs to: YYYYMMDD of the last local noon, as core's
    ImageServer $LAST_NOON_DATE."""
    now = now or dt.datetime.now()
    return (now - dt.timedelta(hours=12)).strftime("%Y%m%d")


def read_image_type(path):
    """IMAGETYP from the first header that has it (HDU 1 of a .fz), or None."""
    with fits.open(path, mode="readonly", memmap=False, cache=False) as hdul:
        for hdu in hdul:
            if "IMAGETYP" in hdu.header:
                return str(hdu.header["IMAGETYP"]).strip()
    return None


class EventScript(ChimeraObject):
    __config__ = {
        "camera": "/Camera/0",
        "camera_readoutcomplete_script": None,
        # split as a shell would: {name} (file name without .fz), {filename},
        # {imagetyp}, {path} (the frame's file on this host)
        "camera_readoutcomplete_args": "{name} {imagetyp}",
        # seconds a script may run before it is killed
        "script_timeout": 600,
        # frames are at <images_dir>/<night>/<name>; None: the event's path
        "images_dir": None,
        # seconds to wait for the frame; then the script runs with UNKNOWN
        "image_wait": 60.0,
        # seconds between checks that the camera still has our subscription
        "heartbeat": 10.0,
    }

    def __init__(self):
        ChimeraObject.__init__(self)
        # the camera proxy holding the subscription, None when not subscribed
        self._camera = None
        # True when the camera's chimera may have restarted, losing it
        self._stale = False
        self._callback = None
        self._subscription_lock = threading.Lock()

    def __start__(self):
        self._callback = self.get_proxy()._camera_readout_complete_clbk
        # control() subscribes, so a camera that is not up yet is no error
        self.set_hz(1.0 / self["heartbeat"])

    def __stop__(self):
        with self._subscription_lock:
            self._unsubscribe()

    def control(self):
        self._keep_subscribed()
        return True

    def _keep_subscribed(self):
        """Subscribe to readout_complete, and again after a camera restart:
        core does not renew it (astroufsc/chimera#309)."""
        with self._subscription_lock:
            if self._camera is not None and not self._linked(self._camera):
                if not self._stale:
                    self.log.warning(f"Lost the link to {self['camera']}.")
                self._stale = True

            camera = self.get_proxy(self["camera"])
            try:
                alive = camera.ping()
            except Exception:
                alive = False
            if not alive:
                if self._camera is not None and not self._stale:
                    self.log.warning(f"{self['camera']} does not answer.")
                    self._stale = True
                return

            if self._camera is not None and not self._stale:
                return

            # core ignores a repeat subscription, even one the publisher lost
            self._unsubscribe()
            try:
                camera.readout_complete += self._callback
            except Exception as e:
                self.log.warning(f"Cannot subscribe to {self['camera']}: {e}")
                return
            self._camera = camera
            self._stale = False
            self.log.info(f"Subscribed to {self['camera']} readout_complete.")

    def _linked(self, camera):
        bus = camera.__resolved_url__.bus
        if bus == self.__bus__.url.bus:
            return True
        return bus in self.__bus__.stats()["peers"]

    def _unsubscribe(self):
        if self._camera is None:
            return
        try:
            self._camera.readout_complete -= self._callback
        except Exception:
            self.log.exception("Could not unsubscribe from readout_complete.")
        self._camera = None

    def run_script(self, script, image_url, status, image_type=None):
        if status != CameraStatus.OK:
            return

        filename, event_path = parse_image_url(image_url)
        if image_type is None:
            path, image_type = self._wait_image_type(filename, event_path)
            if image_type is None:
                self.log.warning(
                    f"{filename}: no IMAGETYP within {self['image_wait']} s, "
                    f"running the script with {UNKNOWN}"
                )
                image_type = UNKNOWN
        else:
            path = self._frame_paths(filename, event_path)[0]

        fields = {
            "name": filename.removesuffix(".fz"),
            "filename": filename,
            "imagetyp": image_type,
            "path": path,
        }
        template = self["camera_readoutcomplete_args"]
        try:
            args = [arg.format(**fields) for arg in shlex.split(template)]
        except (KeyError, IndexError, ValueError) as e:
            self.log.error(f"Bad camera_readoutcomplete_args {template!r}: {e}")
            return

        command = [os.path.expanduser(script), *args]
        self.log.info(f"Running {shlex.join(command)}")
        timeout = self["script_timeout"]
        try:
            result = subprocess.run(command, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.log.error(f"{script} {filename}: killed after {timeout} s")
            return
        except OSError as e:
            self.log.error(f"Cannot run {script}: {e}")
            return
        if result.returncode != 0:
            self.log.warning(f"{script} {filename}: exit status {result.returncode}")

    def _frame_paths(self, filename, event_path):
        """Where the frame may be on this host; name.fits.fz before name.fits."""
        if self["images_dir"] is None:
            paths = [event_path]
        else:
            night_dir = os.path.join(
                os.path.expanduser(self["images_dir"]), last_noon_date()
            )
            paths = [os.path.join(night_dir, filename)]
        return [p + ".fz" for p in paths if not p.endswith(".fz")] + paths

    def _wait_image_type(self, filename, event_path):
        """(path, IMAGETYP) once the frame is readable here, or (expected
        path, None) after image_wait seconds."""
        paths = self._frame_paths(filename, event_path)
        deadline = time.monotonic() + self["image_wait"]
        while True:
            for path in paths:
                if not os.path.isfile(path):
                    continue
                try:
                    image_type = read_image_type(path)
                except Exception as e:
                    # most likely still being written
                    self.log.debug(f"Cannot read {path} yet: {e}")
                    continue
                if image_type is not None:
                    return path, image_type
            if time.monotonic() >= deadline:
                return paths[0], None
            time.sleep(POLL_INTERVAL)

    def _run_script_logged(self, script, image_url, status, image_type):
        # a bare thread would drop the traceback instead of logging it
        try:
            self.run_script(script, image_url, status, image_type)
        except Exception:
            self.log.exception(f"{script} on {image_url} failed.")

    def _camera_readout_complete_clbk(self, image_url, status, *args, **kwargs):
        # a camera may send IMAGETYP with the event; other extras are ignored
        self.log.debug("Acquired CameraReadoutComplete event")
        script = self["camera_readoutcomplete_script"]
        if script is None:
            self.log.debug("Skipping camera_readoutcomplete_script is None")
            return
        image_type = kwargs.get("IMAGETYP")
        if image_type is not None:
            image_type = str(image_type).strip() or None
        threading.Thread(
            target=self._run_script_logged,
            args=(script, image_url, status, image_type),
            daemon=True,
        ).start()
