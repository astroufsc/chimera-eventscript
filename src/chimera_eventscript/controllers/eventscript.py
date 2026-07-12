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
    }

    def __init__(self):
        ChimeraObject.__init__(self)

    def _get_cam(self):
        return self.get_proxy(self["camera"])

    def __start__(self):
        self._get_cam().readout_complete += (
            self.get_proxy()._camera_readout_complete_clbk
        )

    def run_script(self, script, image_url, status):
        if status == CameraStatus.OK:
            image = Image.from_url(image_url)
            image_fname = image.filename
            modpath = ntpath if ":\\" in image_fname else os.path
            image_fname = modpath.basename(image_fname)
            image_type = image["IMAGETYP"] if "IMAGETYP" in image.keys() else "UNKNOWN"
            subprocess.call([os.path.expanduser(script), image_fname, image_type])

    def _camera_readout_complete_clbk(self, image_url, status):
        self.log.debug("Acquired CameraReadoutComplete event")
        if self["camera_readoutcomplete_script"] is not None:
            p = threading.Thread(
                target=self.run_script,
                args=(self["camera_readoutcomplete_script"], image_url, status),
            )
            p.start()
        else:
            self.log.debug("Skipping camera_readoutcomplete_script is None")

    def __stop__(self):
        pass
