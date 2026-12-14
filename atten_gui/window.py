"""The main window: channel panels, chart, command line and message log."""
import time

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from atten_ms900 import (AIR_RANGE, CAL_RANGE, ERRORS, SLEEP_RANGE, TEMP_RANGE,
                         is_heating_command)

from .chart import WINDOWS, Chart, Recorder, hex_color
from .worker import Worker

STATE_TEXT = {"normal": "Normal", "sleep": "Sleep", "H-E": "H-E: heater error",
              "S-E": "S-E: sensor error / no tool", "starting": "Starting"}

HELP = """Commands (sent to the station as typed; parameters are three digits):
  C10            read all channels          C11 C12 C13   read one channel
  C21 C22 C23    channel on (heats!)        C20           all on (heats!)
  C31 C32 C33    channel off                C30           all off
  C24 / C34      desoldering pen on / off
  C41 + 0|1      unit °C / °F               C42 + 0|1     key beep on / off
  C51..C53 + NNN set temperature            C54 + NNN     hot-air flow 25-99
  C61..C63 + NNN calibration offset         C71 C72 + NNN sleep timer, min (0 = never)
  C80..C83 + 0|1 unlock / lock (front panel only)
  C00            restore factory settings
C2x (except C24) and C00 ask for confirmation. "help" shows this text, "clear" clears the log."""


def confirm(parent, heading, body, action, callback, destructive=True):
    """Ask before doing something; callback() runs only on the explicit action."""
    d = Adw.AlertDialog(heading=heading, body=body)
    d.add_response("cancel", "Cancel")
    d.add_response("ok", action)
    d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                              else Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("cancel")
    d.set_close_response("cancel")
    d.connect("response", lambda _d, r: r == "ok" and callback())
    d.present(parent)


class Guard:
    """Suppresses widget signal handlers while the program itself updates the widget."""

    def __init__(self):
        self.active = False

    def __enter__(self):
        self.active = True

    def __exit__(self, *a):
        self.active = False


class ValueSetter(Gtk.Box):
    """Spin button + Set button. Follows the station's value until the user edits it."""

    def __init__(self, lo, hi, on_set, width=4):
        super().__init__(spacing=6)
        self.guard = Guard()
        self.dirty = False
        self.on_set = on_set
        self.spin = Gtk.SpinButton.new_with_range(lo, hi, 1)
        self.spin.set_width_chars(width)
        self.spin.set_numeric(True)
        self.spin.connect("value-changed", self._changed)
        self.spin.connect("activate", lambda *_: self._send())
        self.button = Gtk.Button(label="Set")
        self.button.connect("clicked", lambda *_: self._send())
        self.append(self.spin)
        self.append(self.button)

    def _changed(self, *_):
        if not self.guard.active:
            self.dirty = True
            self.spin.add_css_class("accent")

    def _send(self):
        self.spin.update()
        self.on_set(int(self.spin.get_value()), self)

    def sent(self):
        self.dirty = False
        self.spin.remove_css_class("accent")

    def set_range(self, lo, hi):
        with self.guard:
            self.spin.set_range(lo, hi)
        self.sent()

    def follow(self, value):
        if not self.dirty and int(self.spin.get_value()) != value:
            with self.guard:
                self.spin.set_value(value)


class GuardedSwitch(Gtk.Switch):
    """A switch that only shows the station's state; a click calls on_request(wanted)
    and leaves the switch as it was until the station reports the change."""

    def __init__(self, on_request):
        super().__init__(valign=Gtk.Align.CENTER)
        self.guard = Guard()
        self.on_request = on_request
        self.connect("state-set", self._state_set)

    def _state_set(self, _sw, wanted):
        if self.guard.active:
            return False  # let the program's own change through

        def later():
            self.show_state(self.get_state())  # undo the click
            self.on_request(wanted)
            return False
        GLib.idle_add(later)
        return True

    def show_state(self, on):
        if self.get_active() != on or self.get_state() != on:
            with self.guard:
                self.set_active(on)
                self.set_state(on)


class ChannelPanel(Gtk.Frame):
    def __init__(self, win, ch):
        super().__init__(hexpand=True)
        self.win, self.ch = win, ch
        self.add_css_class("view")
        grid = Gtk.Grid(row_spacing=8, column_spacing=12, margin_top=12, margin_bottom=12,
                        margin_start=12, margin_end=12)
        self.set_child(grid)

        title = Gtk.Label(xalign=0, use_markup=True, hexpand=True)
        title.set_markup(f'<span foreground="{hex_color(ch)}">●</span> <b>Channel {ch}</b>'
                         + (" · hot air" if ch == 3 else ""))
        self.tool = Gtk.Label(xalign=1, css_classes=["dim-label"])
        grid.attach(title, 0, 0, 1, 1)
        grid.attach(self.tool, 1, 0, 1, 1)

        self.actual = Gtk.Label(xalign=0, css_classes=["title-1", "numeric"], label="—")
        self.state = Gtk.Label(xalign=1, valign=Gtk.Align.CENTER, wrap=True, justify=Gtk.Justification.RIGHT)
        grid.attach(self.actual, 0, 1, 1, 1)
        grid.attach(self.state, 1, 1, 1, 1)

        row = 2

        def add(label, widget, tooltip=None):
            nonlocal row
            lab = Gtk.Label(label=label, xalign=0)
            if tooltip:
                lab.set_tooltip_text(tooltip)
                widget.set_tooltip_text(tooltip)
            grid.attach(lab, 0, row, 1, 1)
            widget.set_halign(Gtk.Align.END)
            grid.attach(widget, 1, row, 1, 1)
            row += 1

        self.open = GuardedSwitch(self._request_open)
        add("Heating", self.open, "Turn the channel on (heats) or off")
        self.lock = GuardedSwitch(lambda on: win.send(f"ch{ch} panel {'lock' if on else 'unlock'}",
                                                     lambda s: s.lock(ch, on)))
        add("Lock panel", self.lock, "Lock the channel's keys on the station's front panel "
            "(the PC can still change everything)")
        self.set_label = Gtk.Label(css_classes=["numeric"])
        add("Set temperature", self.set_label)
        self.setter = ValueSetter(*TEMP_RANGE["C"], self._set_temp)
        add("New set value", self.setter)
        if ch == 2:
            self.pen = GuardedSwitch(lambda on: win.send("pen " + ("on" if on else "off"),
                                                         lambda s: s.pen(on)))
            add("Desoldering pen", self.pen, "Vacuum pump of the desoldering pen")
        if ch == 3:
            self.air_label = Gtk.Label(css_classes=["numeric"])
            add("Air flow", self.air_label)
            self.air = ValueSetter(*AIR_RANGE, self._set_air, width=3)
            add("New air flow", self.air)

    def _request_open(self, on):
        win, ch = self.win, self.ch
        if not on:
            win.send(f"ch{ch} off", lambda s: s.off(ch))
            return
        s = win.status
        c = s["channels"][ch]
        tool = c["tool"] or "no tool plugged in"
        confirm(win, f"Turn on channel {ch}?",
                f"{tool}, set to {c['set']} °{s['unit']}.\n\nThis starts heating. "
                "Make sure the tool is in its stand.",
                "Turn on and heat", lambda: win.turn_on(ch))

    def _set_temp(self, value, setter):
        unit = self.win.status["unit"]
        self.win.send(f"ch{self.ch} set {value} °{unit}",
                      lambda s: s.set_temp(self.ch, value, unit), lambda r, e: e or setter.sent())

    def _set_air(self, value, setter):
        self.win.send(f"air flow {value}", lambda s: s.set_air(value),
                      lambda r, e: e or setter.sent())

    def update(self, s):
        c = s["channels"][self.ch]
        u = "°" + s["unit"]
        if self.ch != 3:
            self.tool.set_label(c["tool"] or "no tool")
        self.actual.set_label(f"{c['actual']} {u}" if c["tool"] else "—")
        st = "Starting" if s["starting"] else STATE_TEXT.get(c["state"], c["state"])
        self.state.set_label(("ON · " if c["on"] else "off · ") + st)
        for cls in ("success", "warning", "error", "dim-label"):
            self.state.remove_css_class(cls)
        self.state.add_css_class("error" if c["state"] in ("H-E", "S-E") else
                                 "dim-label" if c["state"] == "sleep" or not c["on"] else "success")
        self.open.show_state(c["on"])
        self.lock.show_state(c["locked"])
        self.set_label.set_label(f"{c['set']} {u}")
        self.setter.follow(c["set"])
        if self.ch == 2:
            self.pen.show_state(s["pen"])
        if self.ch == 3:
            self.air_label.set_label(str(s["air"]))
            self.air.follow(s["air"])

    def set_unit(self, unit):
        self.setter.set_range(*TEMP_RANGE[unit])

    def clear(self):
        """No connection: do not leave old readings on show."""
        self.actual.set_label("—")
        self.state.set_label("")


class Window(Adw.ApplicationWindow):
    def __init__(self, app, dev=None, connect=True):
        super().__init__(application=app, title="Atten MS-900", default_width=1100,
                         default_height=860)
        self.status = None
        self.unit = None
        self.listeners = set()  # callables(status) of open dialogs
        self.recorder = Recorder()
        self.history, self.hpos = [], 0

        self.worker = Worker(dev, self.on_status, self.on_connection, self.on_trace)

        # header
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="Atten MS-900", subtitle=self.worker.dev)
        header.set_title_widget(self.title)
        self.all_off = Gtk.Button(label="All off", css_classes=["destructive-action"],
                                  tooltip_text="Turn all three channels off")
        self.all_off.connect("clicked", lambda *_: self.send("all off", lambda s: s.off(0)))
        header.pack_start(self.all_off)
        menu = Gio.Menu()
        menu.append("Machine settings…", "win.machine")
        menu.append("Parameters: sleep and calibration…", "win.params")
        section = Gio.Menu()
        section.append("Use the port", "win.connect")
        menu.append_section(None, section)
        about = Gio.Menu()
        about.append("About", "win.about")
        menu.append_section(None, about)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       primary=True, tooltip_text="Menu"))
        self._actions()

        self.banner = Adw.Banner(title="Connecting…", revealed=True)

        # channels
        self.panels = {c: ChannelPanel(self, c) for c in (1, 2, 3)}
        chans = Gtk.Box(spacing=12, homogeneous=True)
        for p in self.panels.values():
            chans.append(p)
        self.controls = chans

        # chart
        self.chart = Chart(self.recorder)
        bar = Gtk.Box(spacing=12)
        bar.append(Gtk.Label(label="<b>Temperature</b>", use_markup=True))
        for c in (1, 2, 3):
            chk = Gtk.CheckButton(active=True)
            lab = Gtk.Label(use_markup=True)
            lab.set_markup(f'<span foreground="{hex_color(c)}">━━</span> Ch{c}')
            chk.set_child(lab)
            chk.connect("toggled", self._toggle_series, c)
            bar.append(chk)
        bar.append(Gtk.Box(hexpand=True))
        win_drop = Gtk.DropDown.new_from_strings([w[0] for w in WINDOWS])
        win_drop.set_selected(1)
        win_drop.set_tooltip_text("Time span shown")
        win_drop.connect("notify::selected", self._window_changed)
        bar.append(win_drop)
        clear = Gtk.Button(label="Clear", tooltip_text="Forget the recorded curve")
        clear.connect("clicked", self._clear_chart)
        bar.append(clear)
        save = Gtk.Button(label="Save CSV…", tooltip_text="Save the whole recorded curve")
        save.connect("clicked", self._save_csv)
        bar.append(save)
        self.samples_label = Gtk.Label(css_classes=["dim-label", "numeric"])
        bar.append(self.samples_label)
        chart_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        chart_box.append(bar)
        chart_box.append(self.chart)

        # command line and log
        self.cmd = Gtk.Entry(hexpand=True, placeholder_text="Command, e.g. C10 (help for the list)")
        self.cmd.add_css_class("monospace")
        self.cmd.connect("activate", self._command)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._history_key)
        self.cmd.add_controller(keys)
        send = Gtk.Button(label="Send")
        send.connect("clicked", self._command)
        self.trace_btn = Gtk.CheckButton(label="Raw frames",
                                         tooltip_text="Log every frame sent and received")
        self.trace_btn.connect("toggled", lambda b: self.worker.set_trace(b.get_active()))
        cmd_row = Gtk.Box(spacing=6)
        cmd_row.append(self.cmd)
        cmd_row.append(send)
        cmd_row.append(self.trace_btn)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, monospace=True,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=4,
                                     bottom_margin=4, left_margin=6, right_margin=6)
        self.log_buf = self.log_view.get_buffer()
        self.log_buf.create_tag("err", foreground="#e01b24")
        self.log_buf.create_tag("dim", foreground="#808080")
        self.log_buf.create_tag("tx", weight=Pango.Weight.BOLD)
        self.log_end = self.log_buf.create_mark(None, self.log_buf.get_end_iter(), False)
        log_scroll = Gtk.ScrolledWindow(child=self.log_view, vexpand=True, min_content_height=120)
        log_scroll.add_css_class("card")
        log_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        log_box.append(cmd_row)
        log_box.append(log_scroll)

        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, vexpand=True,
                          start_child=chart_box, end_child=log_box, position=330,
                          resize_end_child=False, shrink_start_child=False,
                          shrink_end_child=False)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12,
                       margin_bottom=12, margin_start=12, margin_end=12)
        body.append(chans)
        body.append(paned)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.append(self.banner)
        outer.append(body)
        tv = Adw.ToolbarView(content=outer)
        tv.add_top_bar(header)
        self.set_content(tv)

        self._set_live(False)
        self.connect("close-request", self._closing)
        GLib.timeout_add(1000, self._tick)
        self.log("Atten MS-900 GUI. Nothing is turned on at start; heating always asks first.",
                 "dim")
        self.worker.set_enabled(connect)
        self.lookup_action("connect").set_state(GLib.Variant.new_boolean(connect))
        self.worker.start()

    # menu actions

    def _actions(self):
        def act(name, fn):
            a = Gio.SimpleAction(name=name)
            a.connect("activate", lambda *_: fn())
            self.add_action(a)
            return a

        self.machine_action = act("machine", self.machine_dialog)
        self.params_action = act("params", self.params_dialog)
        act("about", self.about_dialog)
        a = Gio.SimpleAction.new_stateful("connect", None, GLib.Variant.new_boolean(True))
        a.connect("change-state", self._connect_changed)
        self.add_action(a)

    def _connect_changed(self, action, value):
        action.set_state(value)
        on = value.get_boolean()
        self.worker.set_enabled(on)
        self.log("Taking the port" if on else "Releasing the port for other programs", "dim")

    # station traffic

    def send(self, what, fn, done=None):
        """Run fn(station) in the worker; log what happens. done(result, error) if given."""
        self.log("> " + what, "tx")

        def finished(result, error):
            if error:
                self.log(f"  {error}", "err")
            if done:
                done(result, error)
        self.worker.submit(fn, finished)

    def turn_on(self, ch):
        def check(reply, error):
            if not error and reply and not reply[0] & (1 << ch):
                self.log(f"  channel {ch} did not turn on (no tool plugged in?)", "err")
        self.send(f"ch{ch} ON", lambda s: s.on(ch), check)

    def on_status(self, s):
        first = self.status is None
        self.status = s
        self.recorder.add(s)
        if s["unit"] != self.unit:
            self.unit = s["unit"]
            for p in self.panels.values():
                p.set_unit(self.unit)
        for p in self.panels.values():
            p.update(s)
        if s["starting"]:
            self.banner.set_title("The station is starting up: the values are not settled yet")
            self.banner.set_revealed(True)
        elif self.worker.connected:
            self.banner.set_revealed(False)
        if first:
            self._set_live(True)
        for fn in list(self.listeners):
            fn(s)
        self.chart.queue_draw()

    def on_connection(self, ok, message):
        if ok:
            self.log(f"Connected to {self.worker.dev}", "dim")
            self.banner.set_revealed(False)
            self.title.set_subtitle(f"{self.worker.dev} · connected")
            return
        was = self.status is not None
        self.status = None
        self._set_live(False)
        for p in self.panels.values():
            p.clear()
        if message == "released":
            self.banner.set_title("The port is released (menu → Use the port)")
            self.title.set_subtitle(f"{self.worker.dev} · released")
        else:
            self.banner.set_title(f"No connection: {message}. Retrying…")
            self.title.set_subtitle(f"{self.worker.dev} · no connection")
        self.banner.set_revealed(True)
        if was or message == "released":
            self.log(f"Connection lost: {message}" if message != "released"
                     else "Port released", "err" if message != "released" else "dim")

    def on_trace(self, direction, data):
        self.log(("TX " if direction == "tx" else "RX ") + data.hex(" "), "dim")

    def _set_live(self, live):
        self.controls.set_sensitive(live)
        self.all_off.set_sensitive(live)
        self.machine_action.set_enabled(live)
        self.params_action.set_enabled(live)

    # chart

    def _toggle_series(self, chk, c):
        self.chart.visible[c] = chk.get_active()
        self.chart.queue_draw()

    def _window_changed(self, drop, _):
        self.chart.window = WINDOWS[drop.get_selected()][1]
        self.chart.queue_draw()

    def _tick(self):
        n = len(self.recorder.samples)
        self.samples_label.set_label(f"{n} samples")
        self.chart.queue_draw()
        return True

    def _clear_chart(self, *_):
        self.recorder.clear()
        self.chart.queue_draw()

    def _save_csv(self, *_):
        if not self.recorder.samples:
            self.log("Nothing recorded yet", "err")
            return
        d = Gtk.FileDialog(title="Save the temperature curve",
                           initial_name=time.strftime("atten-%Y%m%d-%H%M%S.csv"))
        f = Gtk.FileFilter(name="CSV files")
        f.add_suffix("csv")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(f)
        d.set_filters(filters)

        def chosen(dialog, result):
            try:
                path = dialog.save_finish(result).get_path()
            except GLib.Error:
                return  # cancelled
            try:
                n = self.recorder.save_csv(path)
            except OSError as e:
                self.log(f"Cannot save {path}: {e.strerror}", "err")
                return
            self.log(f"Saved {n} samples to {path}", "dim")
        d.save(self, None, chosen)

    # command line

    def _history_key(self, ctl, keyval, keycode, state):
        from gi.repository import Gdk
        if keyval not in (Gdk.KEY_Up, Gdk.KEY_Down) or not self.history:
            return False
        self.hpos = max(0, min(len(self.history), self.hpos + (-1 if keyval == Gdk.KEY_Up else 1)))
        self.cmd.set_text(self.history[self.hpos] if self.hpos < len(self.history) else "")
        self.cmd.set_position(-1)
        return True

    def _command(self, *_):
        text = self.cmd.get_text().strip()
        if not text:
            return
        self.cmd.set_text("")
        if not self.history or self.history[-1] != text:
            self.history.append(text)
        self.hpos = len(self.history)
        if text.lower() in ("help", "?", "c?0"):
            self.log(HELP, "dim")
            return
        if text.lower() == "clear":
            self.log_buf.set_text("")
            return
        cmd = text.upper() if text[:1] in "cC" else text
        if not cmd.isascii() or not cmd.isprintable():
            self.log(f"Not sent: {text!r} is not printable ASCII", "err")
            return
        if is_heating_command(cmd):
            what = ("restores the factory settings" if cmd == "C00"
                    else "turns heating on")
            confirm(self, f"Send {cmd}?", f"{cmd} {what}.", "Send", lambda: self._raw(cmd))
            return
        self._raw(cmd)

    def _raw(self, cmd):
        def done(p, error):
            if error:
                return
            text = p.hex(" ")
            if p[1:2] == b"N":
                code = p[4:6].decode("ascii", "replace")
                text += f"   refused: {ERRORS.get(code, 'error ' + code)}"
            elif p[1:2] == b"P":
                text += "   accepted"
            self.log("  " + text)
        self.send(cmd, lambda s: s.xfer(cmd), done)

    def log(self, text, tag=None):
        buf = self.log_buf
        end = buf.get_end_iter()
        stamp = time.strftime("%H:%M:%S ")
        if tag:
            buf.insert_with_tags_by_name(end, stamp + text + "\n", tag)
        else:
            buf.insert(end, stamp + text + "\n")
        if buf.get_line_count() > 3000:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_line(500)[1])
        self.log_view.scroll_mark_onscreen(self.log_end)

    # dialogs

    def machine_dialog(self):
        s = self.status
        dlg = Adw.PreferencesDialog(title="Machine settings")
        page = Adw.PreferencesPage()
        dlg.add(page)
        group = Adw.PreferencesGroup(description="Applied at once.")
        page.add(group)
        guard = Guard()

        beep = Adw.SwitchRow(title="Key beep", active=s["beep"])
        group.add(beep)
        unit = Adw.ComboRow(title="Temperature unit",
                            model=Gtk.StringList.new(["°C (Celsius)", "°F (Fahrenheit)"]),
                            selected=1 if s["unit"] == "F" else 0)
        group.add(unit)

        def refresh(st):
            # follow the station; skip while a change of ours is still on its way
            if pending[0]:
                return
            with guard:
                if beep.get_active() != st["beep"]:
                    beep.set_active(st["beep"])
                if unit.get_selected() != (1 if st["unit"] == "F" else 0):
                    unit.set_selected(1 if st["unit"] == "F" else 0)
        pending = [0]

        def sent(*_):
            pending[0] -= 1

        def set_beep(*_):
            if not guard.active:
                on = beep.get_active()
                pending[0] += 1
                self.send("beep " + ("on" if on else "off"), lambda st: st.beep(on), sent)

        def set_unit(*_):
            if not guard.active:
                u = "F" if unit.get_selected() == 1 else "C"
                pending[0] += 1
                self.send(f"unit °{u}", lambda st: st.set_unit(u), sent)
        beep.connect("notify::active", set_beep)
        unit.connect("notify::selected", set_unit)
        self.listeners.add(refresh)
        dlg.connect("closed", lambda *_: self.listeners.discard(refresh))

        lock_group = Adw.PreferencesGroup(title="Front panel lock")
        page.add(lock_group)
        for title, on in (("Lock all channels", True), ("Unlock all channels", False)):
            row = Adw.ActionRow(title=title)
            b = Gtk.Button(label="Lock" if on else "Unlock", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, on=on: self.send(
                "panel lock all" if on else "panel unlock all", lambda st: st.lock(0, on)))
            row.add_suffix(b)
            lock_group.add(row)

        reset_group = Adw.PreferencesGroup(title="Factory settings")
        page.add(reset_group)
        row = Adw.ActionRow(title="Restore factory settings",
                            subtitle="Sends C00. Which settings it resets has not been "
                                     "checked on a station yet.")
        b = Gtk.Button(label="Restore…", valign=Gtk.Align.CENTER,
                       css_classes=["destructive-action"])
        b.connect("clicked", lambda *_: confirm(
            dlg, "Restore factory settings?",
            "The station's settings go back to the factory defaults, possibly calibration "
            "and sleep timers too. Those cannot be read back, so they cannot be restored "
            "afterwards.", "Restore", lambda: self.send(
                "factory reset", lambda st: st.factory_reset())))
        row.add_suffix(b)
        reset_group.add(row)
        dlg.present(self)

    def params_dialog(self):
        u = self.status["unit"]
        dlg = Adw.PreferencesDialog(title="Parameters")
        page = Adw.PreferencesPage()
        dlg.add(page)
        note = ("The station cannot report these values, so the fields do not show the "
                "current settings: a value is sent only with its Set button.")

        sleep = Adw.PreferencesGroup(title="Sleep time",
                                     description=note + " 0 = never sleep. The hot-air gun "
                                     "has no timer: it sleeps in its stand.")
        page.add(sleep)
        for ch in (1, 2):
            row = Adw.ActionRow(title=f"Channel {ch}", subtitle="minutes")
            setter = ValueSetter(*SLEEP_RANGE, lambda v, w, ch=ch: self.send(
                f"ch{ch} sleep {v} min", lambda st: st.set_sleep(ch, v),
                lambda r, e, w=w: e or w.sent()), width=3)
            setter.set_valign(Gtk.Align.CENTER)
            with setter.guard:
                setter.spin.set_value(0)
            row.add_suffix(setter)
            sleep.add(row)

        lo, hi = CAL_RANGE[u]
        cal = Adw.PreferencesGroup(
            title="Temperature calibration",
            description=f"Offset added to the measured temperature, {lo}…{hi} °{u}. "
                        "Sending one replaces the station's current offset, which cannot "
                        "be read back. Negative offsets are not yet verified on a station.")
        page.add(cal)
        for ch in (1, 2, 3):
            row = Adw.ActionRow(title=f"Channel {ch}" + (" (hot air)" if ch == 3 else ""),
                                subtitle=f"°{u}")

            def do(v, w, ch=ch):
                confirm(dlg, f"Calibrate channel {ch}?",
                        f"Set the calibration offset of channel {ch} to {v:+d} °{u}. The "
                        "current offset is overwritten and cannot be read back.", "Set offset",
                        lambda: self.send(f"ch{ch} calibration {v:+d} °{u}",
                                          lambda st: st.calibrate(ch, v, u),
                                          lambda r, e: e or w.sent()))
            setter = ValueSetter(lo, hi, do, width=3)
            setter.set_valign(Gtk.Align.CENTER)
            with setter.guard:
                setter.spin.set_value(0)
            row.add_suffix(setter)
            cal.add(row)
        dlg.present(self)

    def about_dialog(self):
        from . import __version__
        Adw.AboutDialog(application_name="Atten MS-900", version=__version__,
                        comments="Control and monitor the Atten MS-900 soldering and rework "
                                 "station over its USB port.",
                        website="https://github.com/nitrotol/atten-ms-900-gui",
                        license_type=Gtk.License.MIT_X11).present(self)

    def _closing(self, *_):
        self.worker.stop()
        return False
