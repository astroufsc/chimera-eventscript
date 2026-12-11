# SPDX-FileCopyrightText: 2015-present William Schoenell <wschoenell@gmail.com>
# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller that runs an external script on the camera readout-complete event."""

import ntpath
import os
import subprocess
import threading

from chimera.core.chimeraobject import ChimeraObject
from chimera.interfaces.camera import CameraStatus
from chimera.util.image import Image


class EventScript(ChimeraObject):
    __config__ = {
        "camera": "/Camera/0",
        "camera_readoutcomplete_script": None,
        # seconds a script may run before it is killed
        "script_timeout": 600,
    }

    def __init__(self):
        ChimeraObject.__init__(self)
        self._camera = None
        self._callback = None

    def __start__(self):
        self._camera = self.get_proxy(self["camera"])
        self._callback = self.get_proxy()._camera_readout_complete_clbk
        self._camera.readout_complete += self._callback

    def __stop__(self):
        if self._callback is None:
            return
        try:
            self._camera.readout_complete -= self._callback
        except Exception:
            self.log.exception("Could not unsubscribe from readout_complete.")
        self._callback = None

    def run_script(self, script, image_url, status):
        if status != CameraStatus.OK:
            return

        # the URL is "file://<path>,<http url or None>"
        filename = image_url.split(",")[0].removeprefix("file://")
        modpath = ntpath if ":\\" in filename else os.path
        basename = modpath.basename(filename)

        command = [os.path.expanduser(script), basename, self._image_type(filename)]
        timeout = self["script_timeout"]
        try:
            result = subprocess.run(command, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.log.error(f"{script} {basename}: killed after {timeout} s")
            return
        except OSError as e:
            self.log.error(f"Cannot run {script}: {e}")
            return
        if result.returncode != 0:
            self.log.warning(f"{script} {basename}: exit status {result.returncode}")

    def _image_type(self, filename):
        # only a local frame is read: fetching a remote one would download all of it
        if not os.path.exists(filename):
            return "UNKNOWN"
        image = Image.from_file(filename, mode="readonly")
        try:
            return image["IMAGETYP"] if "IMAGETYP" in image.keys() else "UNKNOWN"
        finally:
            image.close()

    def _run_script_logged(self, script, image_url, status):
        # a bare thread would drop the traceback instead of logging it
        try:
            self.run_script(script, image_url, status)
        except Exception:
            self.log.exception(f"{script} on {image_url} failed.")

    def _camera_readout_complete_clbk(self, image_url, status):
        self.log.debug("Acquired CameraReadoutComplete event")
        script = self["camera_readoutcomplete_script"]
        if script is None:
            self.log.debug("Skipping camera_readoutcomplete_script is None")
            return
        threading.Thread(
            target=self._run_script_logged,
            args=(script, image_url, status),
            daemon=True,
        ).start()
