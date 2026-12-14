"""The thread that owns the serial port: runs queued commands and polls the station."""
import queue
import threading
import time

from gi.repository import GLib

from atten_ms900 import PortError, Station, StationError

POLL_INTERVAL = 0.5   # seconds between C10 polls while connected
RETRY_INTERVAL = 2.0  # seconds between attempts while there is no connection


def _ui(fn, *args):
    """Run fn(*args) in the GTK main loop."""
    def call():
        fn(*args)
        return False
    GLib.idle_add(call)


class Worker(threading.Thread):
    """Talks to the station from its own thread; reports back through the callbacks,
    which are always called in the GTK main loop:

      on_status(status_dict)                a fresh C10 reading
      on_connection(connected, message)     connection gained or lost
      on_trace(direction, bytes)            raw frames, if tracing is on
    """

    def __init__(self, dev, on_status, on_connection, on_trace):
        super().__init__(daemon=True, name="atten-worker")
        self.station = Station(dev)
        self.on_status = on_status
        self.on_connection = on_connection
        self.on_trace = on_trace
        self.jobs = queue.Queue()
        self.enabled = threading.Event()
        self.enabled.set()
        self.stopping = False
        self.connected = None  # unknown until the first poll
        self._wake = threading.Event()

    @property
    def dev(self):
        return self.station.dev

    def set_trace(self, on: bool):
        self.station.trace = (lambda d, b: _ui(self.on_trace, d, b)) if on else None

    def submit(self, fn, done=None):
        """Queue fn(station); done(result, error) is called in the main loop afterwards."""
        if not self.enabled.is_set():
            if done:
                _ui(done, None, StationError("the port is released"))
            return
        self.jobs.put((fn, done))
        self._wake.set()

    def set_enabled(self, on: bool):
        """False releases the port for other programs; True takes it again."""
        if on:
            self.enabled.set()
        else:
            self.enabled.clear()
        self._wake.set()

    def stop(self):
        self.stopping = True
        self.enabled.set()
        self._wake.set()

    # thread

    def _set_connected(self, ok, message=""):
        if ok != self.connected or not ok:
            self.connected = ok
            _ui(self.on_connection, ok, message)

    def _fail_jobs(self, message):
        while True:
            try:
                _, done = self.jobs.get_nowait()
            except queue.Empty:
                return
            if done:
                _ui(done, None, StationError(message))

    def run(self):
        next_poll = 0.0
        while not self.stopping:
            if not self.enabled.is_set():
                self.station.close()
                self._fail_jobs("the port is released")
                self.connected = None
                _ui(self.on_connection, False, "released")
                while not self.enabled.is_set():
                    self.enabled.wait()
                next_poll = 0.0
                continue

            try:
                fn, done = self.jobs.get_nowait()
            except queue.Empty:
                fn = None
            if fn is not None:
                if self.connected is False:
                    if done:
                        _ui(done, None, StationError("no connection to the station"))
                    continue
                try:
                    result, error = fn(self.station), None
                except (StationError, ValueError) as e:
                    result, error = None, e
                if done:
                    _ui(done, result, error)
                if isinstance(error, PortError):
                    self._set_connected(False, str(error))
                next_poll = 0.0  # show the effect at once
                continue

            delay = next_poll - time.monotonic()
            if delay > 0:
                self._wake.wait(delay)
                self._wake.clear()
                continue

            try:
                status = self.station.status()
            except PortError as e:
                self.station.close()
                self._set_connected(False, str(e))
                next_poll = time.monotonic() + RETRY_INTERVAL
                continue
            except StationError as e:
                self._set_connected(False, str(e))
                next_poll = time.monotonic() + RETRY_INTERVAL
                continue
            self._set_connected(True)
            _ui(self.on_status, status)
            next_poll = time.monotonic() + POLL_INTERVAL
        self.station.close()
