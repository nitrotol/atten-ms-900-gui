"""Temperature recording and its real-time chart."""
import csv
import math
import time

from gi.repository import Gtk

# Channel colours: blue, purple, orange (Adwaita palette), distinguishable for most
# kinds of colour blindness and on light and dark backgrounds.
COLORS = {1: (0x35, 0x84, 0xE4), 2: (0x91, 0x41, 0xAC), 3: (0xE6, 0x61, 0x00)}
GAP = 3.0  # seconds without readings that break a curve
WINDOWS = [("1 min", 60), ("5 min", 300), ("15 min", 900), ("1 h", 3600), ("All", None)]


def hex_color(c):
    return "#%02x%02x%02x" % COLORS[c]


class Recorder:
    """Every C10 reading since start (or since clear()), for the chart and the CSV file."""

    def __init__(self):
        self.samples = []  # (unix time, monotonic time, status dict)

    def add(self, status):
        self.samples.append((time.time(), time.monotonic(), status))

    def clear(self):
        self.samples.clear()

    def save_csv(self, path):
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            head = ["time", "seconds", "unit"]
            for c in (1, 2, 3):
                head += [f"ch{c}_actual", f"ch{c}_set", f"ch{c}_on", f"ch{c}_state"]
            head += ["ch1_tool", "ch2_tool", "air", "pen"]
            w.writerow(head)
            t0 = self.samples[0][1] if self.samples else 0
            for wall, mono, s in self.samples:
                ch = s["channels"]
                row = [time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(wall))
                       + f".{int(wall * 1000) % 1000:03d}", f"{mono - t0:.2f}", s["unit"]]
                for c in (1, 2, 3):
                    present = bool(ch[c]["tool"])
                    row += [ch[c]["actual"] if present else "", ch[c]["set"],
                            int(ch[c]["on"]), ch[c]["state"]]
                row += [ch[1]["tool"] or "", ch[2]["tool"] or "", s["air"], int(s["pen"])]
                w.writerow(row)
        return len(self.samples)


def _nice_step(span, target=6):
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


class Chart(Gtk.DrawingArea):
    """Actual temperature of each visible channel over time; dashed: its set value
    while the channel is on."""

    def __init__(self, recorder):
        super().__init__(hexpand=True, vexpand=True)
        self.recorder = recorder
        self.visible = {1: True, 2: True, 3: True}
        self.window = 300
        self.set_content_height(220)
        self.set_draw_func(self._draw)

    def _draw(self, area, cr, width, height):
        fg = self.get_color()
        samples = self.recorder.samples
        L, R, T, B = 52, 12, 10, 24
        pw, ph = width - L - R, height - T - B
        if pw < 20 or ph < 20:
            return

        now = time.monotonic()
        if self.window is None:
            t0 = samples[0][1] if samples else now - 60
            span = max(now - t0, 10)
        else:
            span = self.window
        t0 = now - span
        vis = [s for s in samples if s[1] >= t0 - 2]
        k = len(vis) // (2 * pw) + 1
        if k > 1:  # more points than pixels: thin them out
            vis = vis[::-k][::-1]

        vals = []
        for _, _, s in vis:
            for c in (1, 2, 3):
                ch = s["channels"][c]
                if self.visible[c]:
                    if ch["tool"]:
                        vals.append(ch["actual"])
                    if ch["on"]:
                        vals.append(ch["set"])
        top = max(vals + [100])
        bot = min(vals + [0])
        step = _nice_step(top - bot)
        top = math.ceil(top / step) * step
        bot = math.floor(bot / step) * step
        if top == bot:
            top = bot + step

        def X(t):
            return L + (t - t0) / span * pw

        def Y(v):
            return T + (top - v) / (top - bot) * ph

        unit = "°" + (vis[-1][2]["unit"] if vis else "C")
        cr.set_line_width(1)
        cr.select_font_face("sans")
        cr.set_font_size(11)

        # horizontal grid and temperature labels
        v = bot
        while v <= top + 1e-9:
            y = round(Y(v)) + 0.5
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.12)
            cr.move_to(L, y)
            cr.line_to(L + pw, y)
            cr.stroke()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.7)
            text = f"{v:g}{unit}" if v == top else f"{v:g}"
            ext = cr.text_extents(text)
            cr.move_to(L - 6 - ext.width, y + ext.height / 2)
            cr.show_text(text)
            v += step

        # vertical grid and clock labels
        tstep = _nice_step(span, 6)
        for nice in (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200):
            if nice >= tstep:
                tstep = nice
                break
        wall_now = time.time()
        first = math.ceil((wall_now - span) / tstep) * tstep
        w = first
        while w <= wall_now:
            x = round(X(now - (wall_now - w))) + 0.5
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.12)
            cr.move_to(x, T)
            cr.line_to(x, T + ph)
            cr.stroke()
            label = time.strftime("%H:%M:%S" if tstep < 60 else "%H:%M", time.localtime(w))
            ext = cr.text_extents(label)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.7)
            cr.move_to(x - ext.width / 2, T + ph + 16)
            cr.show_text(label)
            w += tstep

        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.35)
        cr.rectangle(L + 0.5, T + 0.5, pw, ph)
        cr.stroke()

        cr.save()
        cr.rectangle(L, T, pw, ph)
        cr.clip()
        for c in (1, 2, 3):
            if not self.visible[c]:
                continue
            r, g, b = (x / 255 for x in COLORS[c])
            # set value, dashed, only while on
            cr.set_source_rgba(r, g, b, 0.7)
            cr.set_line_width(1.2)
            cr.set_dash([5, 4])
            pen, last = False, None
            for _, mono, s in vis:
                ch = s["channels"][c]
                if pen and mono - last > GAP:  # no readings in between: leave a gap
                    cr.stroke()
                    pen = False
                last = mono
                if ch["on"]:
                    (cr.line_to if pen else cr.move_to)(X(mono), Y(ch["set"]))
                    pen = True
                elif pen:
                    cr.stroke()
                    pen = False
            if pen:
                if now - last <= GAP:
                    cr.line_to(X(now), Y(vis[-1][2]["channels"][c]["set"]))
                cr.stroke()
            # actual value, solid; gaps where no tool is plugged in
            cr.set_dash([])
            cr.set_source_rgb(r, g, b)
            cr.set_line_width(2)
            pen, last = False, None
            for _, mono, s in vis:
                ch = s["channels"][c]
                if pen and mono - last > GAP:  # no readings in between: leave a gap
                    cr.stroke()
                    pen = False
                last = mono
                if ch["tool"]:
                    (cr.line_to if pen else cr.move_to)(X(mono), Y(ch["actual"]))
                    pen = True
                elif pen:
                    cr.stroke()
                    pen = False
            if pen:
                cr.stroke()
        cr.restore()
