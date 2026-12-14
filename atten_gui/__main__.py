"""atten-gui [--device PATH] [--no-connect]"""
import argparse
import sys

from gi.repository import Adw, Gio

from . import __version__

try:
    import atten_ms900  # noqa: F401
except ImportError:
    sys.exit("atten-gui: the atten_ms900 module is missing: install atten-ms-900-helper "
             "(https://github.com/nitrotol/atten-ms-900-helper)")

from .window import Window  # noqa: E402

APP_ID = "io.github.nitrotol.AttenMS900"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="atten-gui",
                                 description="GUI for the Atten MS-900 soldering station")
    ap.add_argument("-d", "--device", help="serial port (default: $ATTEN_DEV or /dev/atten)")
    ap.add_argument("--no-connect", action="store_true",
                    help="start without opening the port (menu → Use the port)")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def activate(app):
        Window(app, args.device, connect=not args.no_connect).present()
    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
