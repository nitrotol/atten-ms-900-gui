# atten-ms-900-gui

A Linux GUI for the **Atten MS-900** soldering and rework station, connected through the
USB socket on its back panel. It does what the vendor's Windows program
("MS-900 Multifunction maintenance system") does:

- a panel per channel: heating on/off, front-panel lock, tool type, set and actual
  temperature, run state (normal, sleep, H-E, S-E); the desoldering pen on channel 2,
  air flow on channel 3 (the hot-air gun);
- a real-time temperature chart of the three channels, each can be hidden; the
  recorded curve can be saved to a CSV file;
- machine settings: key beep, °C/°F, front-panel lock of all channels, factory reset;
- parameters: sleep time of channels 1 and 2, temperature calibration;
- a command line for raw protocol commands, and a message log (optionally with every
  frame sent and received).

GTK 4 and libadwaita, Python. The protocol code is the `atten_ms900` module from
[atten-ms-900-helper](https://github.com/nitrotol/atten-ms-900-helper), which also
provides the `atten` command-line utility. The protocol itself is described in
[atten-ms-900-protocol](https://github.com/nitrotol/atten-ms-900-protocol).

## Safety

- Nothing is turned on when the program starts. Every action that starts heating (the
  Heating switch, `C2x` on the command line) asks for confirmation first, and so does
  the factory reset (`C00`).
- **All off** in the header bar turns all three channels off.
- Switches show what the station reports, not what was clicked: a switch moves only
  once the station has made the change.

## Installation

Arch Linux:

```bash
sudo pacman -S python-gobject gtk4 libadwaita python-pipx
git clone https://github.com/nitrotol/atten-ms-900-gui
cd atten-ms-900-gui
pipx install --system-site-packages .
install -Dm644 data/io.github.nitrotol.AttenMS900.desktop ~/.local/share/applications/
```

(Debian/Ubuntu: `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pipx`; libadwaita 1.5 or newer
is needed.) `--system-site-packages` lets the program use the system's PyGObject.
pipx pulls atten-ms-900-helper in as a dependency.

The port: follow the udev part of the
[atten-ms-900-helper README](https://github.com/nitrotol/atten-ms-900-helper#installation)
so that the station shows up as `/dev/atten` and your user may open it.

From a checkout, without installing:

```bash
PYTHONPATH=../atten-ms-900-helper python -m atten_gui
```

## Usage

```
atten-gui [--device PATH] [--no-connect]
```

- `--device` (or `ATTEN_DEV`): the serial port, `/dev/atten` by default.
- `--no-connect`: start without opening the port; the menu item **Use the port**
  takes it. Unticking it releases the port for other programs (a VM, the vendor's
  program, firmware tools) without closing the window.

The station is read twice a second. While it is switched off, unplugged or the port is
taken by something else (a running VirtualBox VM with the FT232R passed through), the
window says "No connection" and keeps retrying; the controls come back by themselves.
The `atten` utility can be used in a terminal at the same time: both lock the port for
each exchange.

Temperatures are shown and entered in the unit the station is set to; channels with no
tool plugged in show "—". For a few seconds after power-on the station reports
placeholder values; a banner says so.

The **New set value** fields follow the station until you edit them; an edited field is
highlighted until you press Set (or Enter).

### Chart and CSV

The chart shows the actual temperature of each channel (solid) and, while a channel is
on, its set value (dashed). The time span is chosen in the drop-down; the curve keeps
recording all the time and **Clear** forgets it. **Save CSV…** writes every reading
since the start (or the last Clear), one row per reading:

```
time,seconds,unit,ch1_actual,ch1_set,ch1_on,ch1_state,ch2_actual,…,ch3_state,ch1_tool,ch2_tool,air,pen
2026-12-13 23:38:34.386,0.00,C,22,320,0,normal,23,320,0,normal,24,220,0,normal,GT-Y130,GT-X150,50,0
```

`chN_actual` is empty while no tool is plugged into that channel.

### Command line

Type a command such as `C10` and press Enter; `help` lists them, `clear` empties the
log, Up/Down go through the history. The reply is shown as hex with "accepted" or the
station's reason for refusing. `C2x` (except `C24`, the pen) and `C00` ask first.

### Sleep time and calibration

The station has no command to read these back, so the Parameters dialog cannot show the
current values: its fields start at 0 and a value is sent only with its Set button.
Sending a calibration offset overwrites the station's current one, which cannot be
recovered afterwards; the dialog asks first. How the station takes negative offsets
(`C61-05` is sent for −5) has not been verified yet.

## Development

`tools/fake_station.py` simulates a station on a pseudo-terminal, so the GUI can be
developed without the hardware:

```bash
tools/fake_station.py               # prints e.g. /dev/pts/7; "o" + Enter: station off/on
ATTEN_DEV=/dev/pts/7 PYTHONPATH=../atten-ms-900-helper python -m atten_gui
```

## Status

Checked on one station (firmware version unknown) in December 2026, and against the
simulator. Not yet verified on a station: negative calibration offsets and what the
factory reset (`C00`) resets.

## License

[MIT](LICENSE).
