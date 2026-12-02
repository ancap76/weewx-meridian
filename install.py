#
#    Copyright (c) 2026 Matt (ancap76)
#
#    See the file LICENSE for your full rights.
#
"""Installer for the Meridian skin.

    weectl extension install https://github.com/ancap76/weewx-meridian/archive/refs/heads/main.zip
"""

from weecfg.extension import ExtensionInstaller

VERSION = "1.0.0"


def loader():
    return MeridianInstaller()


class MeridianInstaller(ExtensionInstaller):
    def __init__(self):
        super().__init__(
            version=VERSION,
            name='meridian',
            description='Meridian: an instrument-panel dashboard with grouped tiles, arc '
                        'gauges and a stat ledger on every tile.',
            author='Matt (ancap76)',
            author_email='',
            restful_services='user.meridian_fetch.MeridianFetch',
            config={
                'StdReport': {
                    'Meridian': {
                        'skin': 'Meridian',
                        'HTML_ROOT': 'meridian',
                        'enable': 'true',
                    },
                },
                'MeridianFetch': {
                    'enable': 'true',
                    'forecast_interval': '3600',
                    'airquality_interval': '3600',
                    'quake_interval': '900',
                    'quake_mode': 'latest',
                    'quake_min_magnitude': '2.5',
                    'pollen_api_key': '',
                },
            },
            files=[
                ('bin/user', ['bin/user/meridian.py', 'bin/user/meridian_fetch.py']),
                ('skins/Meridian', ['skins/Meridian/skin.conf',
                                    'skins/Meridian/index.html.tmpl',
                                    'skins/Meridian/meridian.css',
                                    'skins/Meridian/meridian.js',
                                    'skins/Meridian/world.svg']),
                ('skins/Meridian/fonts', ['skins/Meridian/fonts/IBMPlexSans-Variable.woff2',
                                          'skins/Meridian/fonts/IBMPlexMono-Regular.woff2',
                                          'skins/Meridian/fonts/IBMPlexMono-Medium.woff2',
                                          'skins/Meridian/fonts/OFL.txt']),
            ],
        )
