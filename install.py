# Installer für weewx: weectl extension install <Ordner oder Zip dieses Repos>
# Copyright (C) 2026 Patrick Okermüller – GPL-3.0-or-later, siehe LICENSE
from weecfg.extension import ExtensionInstaller

VERSION = "1.0.0"


def loader():
    return ClimateExtremesInstaller()


class ClimateExtremesInstaller(ExtensionInstaller):
    def __init__(self):
        super().__init__(
            version=VERSION,
            name="climate-extremes",
            description="Hitzetage, Hitzewellen, Tropennächte und letzter Regen als Cheetah-Tags",
            author="Patrick Okermüller",
            files=[("bin/user", ["bin/user/climate_extremes.py"])],
        )
