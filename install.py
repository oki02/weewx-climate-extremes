# Installer for weewx: weectl extension install <directory, zip or URL of this repository>
# Copyright (C) 2026 Patrick Okermüller – GPL-3.0-or-later, see LICENSE
from weecfg.extension import ExtensionInstaller

VERSION = "1.0.0"


def loader():
    return ClimateExtremesInstaller()


class ClimateExtremesInstaller(ExtensionInstaller):
    def __init__(self):
        super().__init__(
            version=VERSION,
            name="climate-extremes",
            description="Hot days, heatwaves, tropical nights and last rain as Cheetah tags",
            author="Patrick Okermüller",
            files=[("bin/user", ["bin/user/climate_extremes.py"])],
        )
