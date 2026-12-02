#!/usr/bin/env python3
"""
FM Radio para FuriPhone FLX1 (FuriOS).

Receptor FM del chip de conectividad MediaTek MT6635 (CONNAC2x) via /dev/fm.
Audio: I2S del combo -> AFE "Connsys I2S" -> memif UL2 (hw:0,11) -> paplay.

No usa el modem.
"""
import ctypes as C
import fcntl
import json
import math
import os
import subprocess
import sys
import threading
from collections import Counter, deque
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

DEV = "/dev/fm"
CARD = "hw:0,11"
RATE = 48000
CH = 2
CONF = os.path.expanduser("~/.config/fmradio.json")


# ---------------------------------------------------------------- ioctls ----
def _iowr(nr, size=8):
    return (3 << 30) | (size << 16) | (0xF5 << 8) | nr


IOC_POWERUP = _iowr(0)
IOC_POWERDOWN = _iowr(1)
IOC_TUNE = _iowr(2)
IOC_SETVOL = _iowr(4)
IOC_MUTE = _iowr(6)
IOC_GETRSSI = _iowr(7)
IOC_GETCHIPID = _iowr(10)
IOC_GETMONO = _iowr(13)
IOC_RDS_ONOFF = _iowr(18)
IOC_RDS_SUP = _iowr(19)
IOC_ISPOWERED = _iowr(24)
IOC_SOFTMUTE = _iowr(63)

BAND_UE, SPACE_100K = 1, 1
FMIN, FMAX = 6500, 10800


class TuneParm(C.LittleEndianStructure):
    _layout_ = "ms"
    _fields_ = [("err", C.c_ubyte), ("band", C.c_ubyte), ("space", C.c_ubyte),
                ("hilo", C.c_ubyte), ("deemphasis", C.c_ubyte), ("freq", C.c_ushort)]


class SoftMute(C.Structure):
    _fields_ = [("rssi", C.c_int), ("freq", C.c_ushort), ("valid", C.c_int)]


class CT(C.Structure):
    _fields_ = [("Month", C.c_ushort), ("Day", C.c_ushort), ("Year", C.c_ushort),
                ("Hour", C.c_ushort), ("Minute", C.c_ushort),
                ("sign", C.c_ubyte), ("half", C.c_ubyte)]


class Flag(C.Structure):
    _fields_ = [("v", C.c_ubyte * 8), ("status", C.c_uint)]


class AF(C.Structure):
    _fields_ = [("num", C.c_short), ("af", (C.c_short * 25) * 2),
                ("addr_cnt", C.c_ubyte), ("method_a", C.c_ubyte), ("got", C.c_ubyte)]


class PS(C.Structure):
    _fields_ = [("ps", (C.c_ubyte * 8) * 4), ("addr_cnt", C.c_ubyte)]


class RT(C.Structure):
    _fields_ = [("txt", (C.c_ubyte * 64) * 4), ("getlen", C.c_ubyte),
                ("display", C.c_ubyte), ("textlen", C.c_ubyte), ("type_a", C.c_ubyte),
                ("bufcnt", C.c_ubyte), ("addr_cnt", C.c_ushort)]


class GC(C.Structure):
    _fields_ = [("total", C.c_uint), ("ga", C.c_uint * 16), ("gb", C.c_uint * 16)]


class Rds(C.Structure):
    _fields_ = [("ct", CT), ("flag", Flag), ("pi", C.c_ushort),
                ("tp", C.c_ubyte), ("pty", C.c_ubyte),
                ("af", AF), ("afon", AF), ("rpc", C.c_ubyte), ("pinc", C.c_ushort),
                ("ecc", C.c_ubyte), ("lang", C.c_ushort),
                ("ps", PS), ("ps_on", C.c_ubyte * 8), ("rt", RT),
                ("event", C.c_ushort), ("gc", GC)]


def ioctl(fd, req, obj):
    n = len(bytes(obj))
    buf = bytearray(max(n, 8))
    buf[:n] = bytes(obj)
    fcntl.ioctl(fd, req, buf, True)
    C.memmove(C.addressof(obj), bytes(buf[:n]), n)
    return obj


def clean_rds(b):
    """PS: 8 caracteres, se pueden colapsar espacios."""
    s = bytes(b).decode("latin-1", "ignore").replace("\x00", " ")
    s = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in s)
    return " ".join(s.split())


def rds_text(b):
    """RadioText: conserva los espacios internos (colapsarlos desplaza el texto)."""
    raw = bytes(b)
    cut = raw.find(b"\x00")
    if cut < 0:
        cut = len(raw)
    s = raw[:cut].decode("latin-1", "ignore")
    s = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in s)
    return s.rstrip()


RT_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
            "0123456789 .,:;-+/()¿?'!\"%ºª")


def rt_clean(t):
    """El RDS con errores de bit produce texto basura: filtro conservador."""
    if len(t) < 8 or "  " in t:
        return False
    return all(c in RT_OK for c in t)


def best_rt(r):
    """De los 4 buffers de RT, el que tenga menos huecos."""
    best, best_score = "", -1
    for i in range(4):
        t = rds_text(r.rt.txt[i])
        if len(t) > best_score:
            best, best_score = t, len(t)
    return best


# ------------------------------------------------------------ FM engine ----
class FmEngine:
    def __init__(self):
        self.fd = -1
        self.freq = None
        self.chip = 0
        self.volume = 60
        self.output = None            # sink de PulseAudio (None = defecto)
        self.port = None              # puerto del sink del teléfono
        self.rds = {"ps": "", "rt": "", "pi": 0, "pty": 0, "stereo": False}
        self._ps_votes = {}
        self._rt_votes = {}
        self._rt_hist = deque(maxlen=60)
        self._lock = threading.RLock()
        self._proc_rec = None
        self._proc_play = None
        self._thread = None
        self._stop = threading.Event()
        self._want_audio = False

    # -- device ------------------------------------------------------------
    def open(self):
        self.fd = os.open(DEV, os.O_RDWR)
        ok = False
        for _ in range(6):
            p = TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, deemphasis=1,
                         freq=self.freq or 10030)
            ioctl(self.fd, IOC_POWERUP, p)
            st = C.c_uint32(0)
            ioctl(self.fd, IOC_ISPOWERED, st)
            if st.value:
                ok = True
                break
            try:
                os.close(self.fd)
            except OSError:
                pass
            time.sleep(0.8)
            self.fd = os.open(DEV, os.O_RDWR)
        if not ok:
            raise RuntimeError("no se pudo encender el chip de FM")
        cid = C.c_uint16(0)
        ioctl(self.fd, IOC_GETCHIPID, cid)
        self.chip = cid.value
        ioctl(self.fd, IOC_SETVOL, C.c_uint32(15))
        ioctl(self.fd, IOC_MUTE, C.c_uint32(0))
        self._tune_now(self.freq or 10030)

    def _tune_now(self, freq):
        p = TuneParm(band=BAND_UE, space=SPACE_100K, hilo=0, deemphasis=1,
                     freq=int(freq))
        ioctl(self.fd, IOC_TUNE, p)
        self.freq = int(freq)
        self.rds = {"ps": "", "rt": "", "pi": 0, "pty": 0, "stereo": False}
        self._ps_votes = {}
        self._rt_votes = {}
        self._rt_hist.clear()
        return p.err

    def tune(self, freq):
        with self._lock:
            return self._tune_now(freq)

    def close(self):
        self.stop_audio()
        with self._lock:
            if self.fd >= 0:
                try:
                    ioctl(self.fd, IOC_POWERDOWN, C.c_int(0))
                except OSError:
                    pass
                try:
                    os.close(self.fd)
                except OSError:
                    pass
                self.fd = -1

    # -- audio -------------------------------------------------------------
    def start_audio(self):
        if self._proc_rec:
            return
        self._want_audio = True
        self._stop.clear()
        env = dict(os.environ)
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        self._proc_rec = subprocess.Popen(
            ["arecord", "-q", "-D", CARD, "-f", "S16_LE", "-r", str(RATE),
             "-c", str(CH), "-t", "raw", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        cmd = ["paplay", "--raw", "--format=s16le", "--rate", str(RATE),
               "--channels", str(CH), "--volume", str(int(self.volume * 655.36))]
        if self.output:
            cmd += ["--device", self.output]
        self._proc_play = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, env=env)
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def set_volume(self, v):
        self.volume = v
        if self._proc_play:
            self.restart_audio()

    def set_output(self, sink):
        self.output = sink        # None = sink del teléfono
        if self._proc_play:
            self.restart_audio()

    def set_port(self, port):
        self.port = port
        try:
            subprocess.run(["pactl", "set-sink-port", "audio-manager-output", port],
                           capture_output=True, timeout=3)
        except Exception:
            pass

    def restart_audio(self):
        if not self._want_audio:
            return
        self.stop_audio()
        self.start_audio()

    def stop_audio(self):
        self._want_audio = False
        self._stop.set()
        for p in (self._proc_rec, self._proc_play):
            if p:
                try:
                    p.terminate()
                except OSError:
                    pass
        for p in (self._proc_rec, self._proc_play):
            if p:
                try:
                    p.wait(timeout=2)
                except Exception:
                    p.kill()
        self._proc_rec = self._proc_play = None

    def _pump(self):
        rec, play = self._proc_rec, self._proc_play
        chunk = RATE * CH * 2 // 10
        try:
            while not self._stop.is_set():
                data = rec.stdout.read(chunk)
                if not data:
                    break
                try:
                    play.stdin.write(data)
                    play.stdin.flush()
                except (BrokenPipeError, ValueError):
                    break
        except Exception:
            pass
        finally:
            if not self._stop.is_set() and self._want_audio:
                time.sleep(0.4)
                if not self._stop.is_set():
                    GLib.idle_add(self._restart_cb)

    def _restart_cb(self):
        if self._want_audio:
            self.restart_audio()
        return False

    # -- medidas -----------------------------------------------------------
    def get_rssi(self, nonblock=False):
        if nonblock:
            if not self._lock.acquire(blocking=False):
                return None
        else:
            self._lock.acquire()
        try:
            r = C.c_int(0)
            try:
                ioctl(self.fd, IOC_GETRSSI, r)
                return r.value
            except OSError:
                return -999
        finally:
            self._lock.release()

    def set_mute(self, on):
        with self._lock:
            try:
                ioctl(self.fd, IOC_MUTE, C.c_uint32(1 if on else 0))
            except OSError:
                pass

    # -- RDS ---------------------------------------------------------------
    def start_rds(self):
        sup = C.c_int(0)
        with self._lock:
            try:
                ioctl(self.fd, IOC_RDS_SUP, sup)
                if sup.value:
                    ioctl(self.fd, IOC_RDS_ONOFF, C.c_uint16(1))
            except OSError:
                pass

    def wait_pi(self, timeout=1.6):
        t0 = time.time()
        pi = 0
        votes = {}
        while time.time() - t0 < timeout:
            with self._lock:
                try:
                    d = os.read(self.fd, C.sizeof(Rds))
                except OSError:
                    return pi, ""
            if len(d) == C.sizeof(Rds):
                r = Rds.from_buffer_copy(d)
                if r.pi:
                    pi = r.pi
                blocks = [clean_rds(r.ps.ps[i]) for i in range(4)]
                good = [b for b in blocks if len(b) >= 2]
                if good:
                    ps = max(set(good), key=lambda x: (good.count(x), len(x)))
                    votes[ps] = votes.get(ps, 0) + 1
            else:
                time.sleep(0.03)
        ps = max(votes, key=lambda k: (votes[k], len(k))) if votes else ""
        return pi, ps

    def poll_rds(self):
        if not self._lock.acquire(blocking=False):
            return self.rds
        try:
            try:
                data = os.read(self.fd, C.sizeof(Rds))
            except OSError:
                return self.rds
        finally:
            self._lock.release()
        if len(data) != C.sizeof(Rds):
            return self.rds
        r = Rds.from_buffer_copy(data)
        blocks = [clean_rds(r.ps.ps[i]) for i in range(4)]
        good = [b for b in blocks if len(b) >= 2]
        if good:
            ps = max(set(good), key=lambda x: (good.count(x), len(x)))
            if len(ps) >= 2:
                # votación entre lecturas: el PS con errores de bit no gana
                self._ps_votes[ps] = self._ps_votes.get(ps, 0) + 1
                # gana el PS más repetido; a igualdad, el más largo
                best = max(self._ps_votes,
                           key=lambda k: (self._ps_votes[k], len(k)))
                self.rds["ps"] = best
        rt = best_rt(r)
        if rt_clean(rt):
            self._rt_votes[rt] = self._rt_votes.get(rt, 0) + 1
            cand = [k for k, v in self._rt_votes.items() if v >= 2]
            if cand:
                self.rds["rt"] = max(cand, key=lambda k: (self._rt_votes[k], len(k)))
            if os.environ.get("FMRADIO_DEBUG"):
                try:
                    with open("/tmp/fmrt.log", "a") as fh:
                        fh.write(repr(rt) + "\n")
                except Exception:
                    pass
        self.rds.update({"pi": r.pi, "pty": r.pty, "stereo": bool(r.flag.v[3])})
        return self.rds


# ---------------------------------------------------------------- pantalla --
# 7 segmentos: A arriba, B sup.der, C inf.der, D abajo, E inf.izq, F sup.izq, G medio
SEG = {
    0: "ABCDEF", 1: "BC", 2: "ABDEG", 3: "ABCDG", 4: "BCFG",
    5: "ACDFG", 6: "ACDEFG", 7: "ABC", 8: "ABCDEFG", 9: "ABCDFG",
}


class LcdDisplay(Gtk.DrawingArea):
    """Display LCD de 7 segmentos, barra de señal y botones por dígito."""

    AMBER = (1.00, 0.66, 0.10)
    DIM = (0.13, 0.10, 0.05)
    PANEL = (0.035, 0.05, 0.035)
    EDGE = (0.10, 0.22, 0.12)

    def __init__(self):
        super().__init__()
        self.set_content_height(204)
        self.set_draw_func(self._draw)
        self.freq = 10030
        self.level = 0.0
        self.tuning = False
        self.on_digit = None
        self._cells = []
        self._top_zone = (0, 0)
        self._bot_zone = (0, 0)
        self._press = None
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_press)
        click.connect("released", self._on_release)
        self.add_controller(click)

    # -- geometría ---------------------------------------------------------
    def _digits(self):
        v = int(self.freq)                  # unidades de 10 kHz
        if v >= 10000:                      # 100.00 MHz o más
            return ([v // 10000, (v // 1000) % 10, (v // 100) % 10,
                     (v // 10) % 10, v % 10],
                    [10000, 1000, 100, 10, 1])
        return ([(v // 1000) % 10, (v // 100) % 10, (v // 10) % 10, v % 10],
                [1000, 100, 10, 1])

    def _on_press(self, _g, _n, x, y):
        for i, (x0, x1, _w) in enumerate(self._cells):
            if x0 <= x <= x1:
                if y <= self._top_zone[1]:
                    self._press = (i, +1)
                elif y >= self._bot_zone[0]:
                    self._press = (i, -1)
                self.queue_draw()

    def _on_release(self, _g, _n, x, y):
        if not self._press:
            return
        i, delta = self._press
        self._press = None
        self.queue_draw()
        for j, (x0, x1, _w) in enumerate(self._cells):
            if j == i and x0 <= x <= x1:
                if delta > 0 and y <= self._top_zone[1]:
                    self.on_digit(i, +1)
                elif delta < 0 and y >= self._bot_zone[0]:
                    self.on_digit(i, -1)
                return

    # -- dibujo ------------------------------------------------------------
    def _draw(self, _area, cr, w, h):
        cr.set_source_rgb(*self.PANEL)
        self._rounded(cr, 0, 0, w, h, 18)
        cr.fill()
        cr.set_source_rgb(*self.EDGE)
        cr.set_line_width(1.4)
        self._rounded(cr, 0.7, 0.7, w - 1.4, h - 1.4, 18)
        cr.stroke()

        pad = 16
        bar_w = max(14.0, w * 0.055)
        bar_top = pad + 30
        bar_bot = h - pad - 30
        self._draw_bar(cr, pad, bar_top, bar_w, bar_bot - bar_top)

        dx0 = pad + bar_w + 20
        dx1 = w - pad
        digits, weights = self._digits()
        nd = len(digits)
        cell_w = (dx1 - dx0) / (nd + 0.45)
        top_btn = 22
        bot_btn = 22
        band0 = pad + top_btn + 6
        band1 = h - pad - bot_btn - 6
        avail = band1 - band0
        dw = cell_w * 0.82
        cell_h = min(avail, dw * 1.8)     # factor de forma de 7 segmentos
        dy0 = band0 + (avail - cell_h) / 2
        dy1 = dy0 + cell_h

        self._cells = []
        self._top_zone = (pad, pad + top_btn)
        self._bot_zone = (h - pad - bot_btn, h - pad)
        x = dx0
        for i, d in enumerate(digits):
            self._cells.append((x, x + cell_w, weights[i]))
            pressed = self._press[0] == i if self._press else False
            self._draw_arrow(cr, x + cell_w / 2, pad + top_btn / 2, cell_w * 0.20,
                             up=True, hot=pressed and self._press[1] > 0)
            self._draw_arrow(cr, x + cell_w / 2, h - pad - bot_btn / 2, cell_w * 0.20,
                             up=False, hot=pressed and self._press[1] < 0)
            self._draw_digit(cr, d, x, dy0, cell_w * 0.84, cell_h)
            x += cell_w
            if i == nd - 3:
                px = x + cell_w * 0.22
                cr.set_source_rgb(*(tuple(c * (0.5 if self.tuning else 1.0)
                                          for c in self.AMBER)))
                cr.arc(px, dy1 - cell_h * 0.07, max(3.0, cell_w * 0.05), 0, 2 * math.pi)
                cr.fill()
                x += cell_w * 0.45

        cr.set_source_rgb(*tuple(c * 0.55 for c in self.AMBER))
        cr.select_font_face("Sans", 0, 1)
        cr.set_font_size(max(10.0, h * 0.058))
        cr.move_to(pad, h - pad - 6)
        cr.show_text("MHz")

    def _draw_arrow(self, cr, cx, cy, r, up=True, hot=False):
        cr.set_source_rgb(*(self.AMBER if hot else (0.60, 0.46, 0.20)))
        if up:
            cr.move_to(cx, cy - r)
            cr.line_to(cx - r, cy + r * 0.75)
            cr.line_to(cx + r, cy + r * 0.75)
        else:
            cr.move_to(cx, cy + r)
            cr.line_to(cx - r, cy - r * 0.75)
            cr.line_to(cx + r, cy - r * 0.75)
        cr.close_path()
        cr.fill()

    def _draw_digit(self, cr, d, x, y, w, h):
        t = w * 0.15
        gap = t * 0.55
        x0, x1 = x + gap, x + w - gap
        y0, y1 = y, y + h
        ym = (y0 + y1) / 2

        def hseg(yy, xa, xb):
            cr.move_to(xa, yy)
            cr.line_to(xa + t * 0.6, yy - t / 2)
            cr.line_to(xb - t * 0.6, yy - t / 2)
            cr.line_to(xb, yy)
            cr.line_to(xb - t * 0.6, yy + t / 2)
            cr.line_to(xa + t * 0.6, yy + t / 2)
            cr.close_path()
            cr.fill()

        def vseg(xx, ya, yb):
            cr.move_to(xx, ya)
            cr.line_to(xx + t / 2, ya + t * 0.6)
            cr.line_to(xx + t / 2, yb - t * 0.6)
            cr.line_to(xx, yb)
            cr.line_to(xx - t / 2, yb - t * 0.6)
            cr.line_to(xx - t / 2, ya + t * 0.6)
            cr.close_path()
            cr.fill()

        on = SEG.get(d, "")
        lit = tuple(c * (0.5 if self.tuning else 1.0) for c in self.AMBER)
        for name in "ABCDEFG":
            cr.set_source_rgb(*(lit if name in on else self.DIM))
            if name == "A":
                hseg(y0 + t / 2, x0 + t * 0.6, x1 - t * 0.6)
            elif name == "G":
                hseg(ym, x0 + t * 0.6, x1 - t * 0.6)
            elif name == "D":
                hseg(y1 - t / 2, x0 + t * 0.6, x1 - t * 0.6)
            elif name == "F":
                vseg(x0, y0 + t * 0.8, ym - t * 0.4)
            elif name == "B":
                vseg(x1, y0 + t * 0.8, ym - t * 0.4)
            elif name == "E":
                vseg(x0, ym + t * 0.4, y1 - t * 0.8)
            elif name == "C":
                vseg(x1, ym + t * 0.4, y1 - t * 0.8)

    def _draw_bar(self, cr, x, y0, w, h):
        n = 14
        gap = 3.0
        seg_h = (h - gap * (n - 1)) / n
        lit_n = int(round(self.level * n))
        for i in range(n):
            yy = y0 + h - (i + 1) * seg_h - i * gap
            if i < lit_n:
                frac = i / (n - 1)
                if frac < 0.55:
                    col = (0.30, 0.85, 0.35)
                elif frac < 0.8:
                    col = self.AMBER
                else:
                    col = (0.95, 0.25, 0.15)
                cr.set_source_rgb(*col)
            else:
                cr.set_source_rgb(*self.DIM)
            self._rounded(cr, x, yy, w, seg_h, 2.5)
            cr.fill()

    @staticmethod
    def _rounded(cr, x, y, w, h, r):
        r = min(r, w / 2, h / 2)
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()


# ------------------------------------------------------------------ scan ---
def scan_band(engine, progress_cb, done_cb, cancel):
    freqs = list(range(FMIN, FMAX + 1, 10))

    def run():
        cands, errs = [], []
        for i, f in enumerate(freqs):
            if cancel.is_set():
                GLib.idle_add(done_cb, [])
                return
            s = SoftMute(freq=f)
            try:
                with engine._lock:
                    ioctl(engine.fd, IOC_SOFTMUTE, s)
            except OSError as ex:
                errs.append(repr(ex))
                continue
            if s.valid == 1 and s.rssi > -165:
                cands.append((s.rssi, f))
            if i % 10 == 0:
                GLib.idle_add(progress_cb, 0.35 * i / len(freqs))

        if cands:
            top = max(r for r, _f in cands)
            cands = [(r, f) for r, f in cands if r >= top - 35]
        cands.sort(reverse=True)
        uniq = []
        for rssi, f in cands:
            if any(abs(f - g) <= 30 for _, g in uniq):
                continue
            uniq.append((rssi, f))
        cands = uniq[:24]

        stations = []
        for i, (_r, f) in enumerate(sorted(cands, key=lambda x: x[1])):
            if cancel.is_set():
                break
            engine.tune(f)
            pi, ps = engine.wait_pi(1.6)
            if pi:
                stations.append((f, ps, pi))
            GLib.idle_add(progress_cb, 0.35 + 0.65 * (i + 1) / max(1, len(cands)))
        if os.environ.get("FMRADIO_DEBUG"):
            try:
                with open("/tmp/fmscan.log", "w") as fh:
                    fh.write(f"cands={cands}\nerrs={errs[:5]} n_err={len(errs)}\n"
                             f"stations={stations}\n")
            except Exception:
                pass
        GLib.idle_add(done_cb, stations)

    threading.Thread(target=run, daemon=True).start()


def list_outputs():
    """Devuelve (puertos, sinks_bt).

    puertos: [(puerto, descripcion, disponible)] del sink del teléfono.
    sinks_bt: [(nombre, descripcion)] del resto de sinks (Bluetooth).
    """
    try:
        out = subprocess.run(["pactl", "list", "sinks"], capture_output=True,
                             text=True, timeout=3).stdout
    except Exception:
        return [], []
    ports, bt = [], []
    name = desc = active = None
    in_ports = False
    for raw in out.splitlines():
        line = raw.strip()
        if line.startswith("Name:"):
            name = line.split(":", 1)[1].strip()
            in_ports = False
        elif line.startswith("Description:"):
            desc = line.split(":", 1)[1].strip()
        elif line == "Ports:":
            in_ports = True
        elif line.startswith("Active Port:"):
            active = line.split(":", 1)[1].strip()
            in_ports = False
        elif in_ports and line.startswith("output-"):
            # output-speaker: Built-in Speaker (type: Speaker, priority: 300, available)
            pname, rest = line.split(":", 1)
            pdesc = rest.split("(type", 1)[0].strip()
            avail = "not available" not in rest
            if name == "audio-manager-output":
                ports.append((pname.strip(), pdesc, avail))
        elif line.startswith("Sink #"):
            if name and name.startswith("bluez"):
                bt.append((name, desc or name))
            name = desc = active = None
            in_ports = False
    if name and name.startswith("bluez"):
        bt.append((name, desc or name))
    return ports, bt


# ------------------------------------------------------------------- UI ----
class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="FM Radio")
        self.engine = FmEngine()
        self.set_default_size(380, 780)
        self.scanning = False
        self._scan_origin = None
        self._pending = None
        self._tuning_thread = None
        self._rssi_smooth = 0.0

        conf = {}
        try:
            conf = json.load(open(CONF))
        except Exception:
            pass
        self.start_freq = int(conf.get("freq", 10030))
        self.engine.output = conf.get("output") or None
        self.engine.port = conf.get("port") or None
        self.presets = list(conf.get("presets") or [])
        self.volume = int(conf.get("volume", 60))
        self.engine.volume = self.volume
        self.engine.freq = self.start_freq

        hb = Adw.HeaderBar()
        hb.set_title_widget(Gtk.Label(label="FM Radio"))
        mb = Gtk.MenuButton(icon_name="open-menu-symbolic")
        m = Gio.Menu()
        m.append("Acerca de", "app.about")
        mb.set_menu_model(m)
        hb.pack_end(mb)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(10)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self.lcd = LcdDisplay()
        self.lcd.freq = self.start_freq
        self.lcd.on_digit = self.on_digit
        box.append(self.lcd)

        self.ps_lbl = Gtk.Label(label="—")
        self.ps_lbl.add_css_class("title-2")
        box.append(self.ps_lbl)

        self.rt_lbl = Gtk.Label(label="")
        self.rt_lbl.add_css_class("dim-label")
        self.rt_lbl.set_visible(False)

        row = Gtk.Box(spacing=10)
        row.set_halign(Gtk.Align.CENTER)
        self.prev = Gtk.Button(icon_name="go-previous-symbolic")
        self.prev.connect("clicked", lambda *_: self.step(-10))
        self.play = Gtk.ToggleButton(icon_name="media-playback-stop-symbolic")
        self.play.set_active(True)
        self.play.connect("toggled", self.on_play)
        self.next = Gtk.Button(icon_name="go-next-symbolic")
        self.next.connect("clicked", lambda *_: self.step(10))
        self.scanb = Gtk.Button(icon_name="edit-find-symbolic")
        self.scanb.set_tooltip_text("Buscar emisoras")
        self.scanb.connect("clicked", self.on_scan)
        self.starb = Gtk.Button(icon_name="starred-symbolic")
        self.starb.set_tooltip_text("Guardar en memorias")
        self.starb.connect("clicked", lambda *_: self.save_preset())
        for wdg in (self.prev, self.play, self.next, self.scanb, self.starb):
            wdg.set_size_request(50, 46)
            row.append(wdg)

        self.out_btn = Gtk.MenuButton(icon_name="audio-speakers-symbolic")
        self.out_btn.set_tooltip_text("Salida de audio")
        self.out_pop = Gtk.Popover()
        self.out_list = Gtk.ListBox()
        self.out_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.out_list.add_css_class("boxed-list")
        self.out_list.connect("row-activated", self.on_output_row)
        self.out_pop.set_child(self.out_list)
        self.out_btn.set_popover(self.out_pop)
        self.out_pop.connect("map", self.refresh_outputs)
        self.out_btn.set_size_request(56, 46)
        row.append(self.out_btn)
        box.append(row)

        self.prog = Gtk.ProgressBar()
        self.prog.set_visible(False)
        box.append(self.prog)

        vrow = Gtk.Box(spacing=8)
        vrow.append(Gtk.Image(icon_name="audio-volume-medium-symbolic"))
        self.vscale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.vscale.set_value(self.volume)
        self.vscale.set_draw_value(False)
        self.vscale.set_hexpand(True)
        self.vscale.connect("value-changed", self.on_volume)
        vrow.append(self.vscale)
        box.append(vrow)

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        self.list.connect("row-activated", self.on_row)
        sw = Gtk.ScrolledWindow()
        sw.set_vexpand(True)
        sw.set_child(self.list)
        box.append(sw)

        self.info = Gtk.Label(label="")
        self.info.add_css_class("dim-label")
        box.append(self.info)
        self.status = Gtk.Label(label="")
        self.status.add_css_class("dim-label")
        box.append(self.status)

        # --- página de memorias ---
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        pbox.set_margin_top(10)
        pbox.set_margin_bottom(12)
        pbox.set_margin_start(12)
        pbox.set_margin_end(12)
        self.presets_list = Gtk.ListBox()
        self.presets_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.presets_list.add_css_class("boxed-list")
        self.presets_list.connect("row-activated", self.on_preset_row)
        psw = Gtk.ScrolledWindow()
        psw.set_vexpand(True)
        psw.set_child(self.presets_list)
        pbox.append(psw)
        savebtn = Gtk.Button(label="Guardar emisora actual")
        savebtn.add_css_class("suggested-action")
        savebtn.connect("clicked", lambda *_: self.save_preset())
        pbox.append(savebtn)

        stack = Adw.ViewStack()
        stack.add_titled(box, "radio", "Radio")
        stack.get_page(box).set_icon_name("radio-symbolic")
        stack.add_titled(pbox, "presets", "Memorias")
        stack.get_page(pbox).set_icon_name("starred-symbolic")
        self.stack = stack
        switcher = Adw.ViewSwitcherBar()
        switcher.set_stack(stack)
        switcher.set_reveal(True)

        tv = Adw.ToolbarView()
        tv.add_top_bar(hb)
        tv.set_content(stack)
        tv.add_bottom_bar(switcher)
        self.set_content(tv)
        self.rebuild_presets()

        self.connect("close-request", self.on_close)
        GLib.timeout_add(250, self.tick)
        GLib.idle_add(self.boot)

    # -- memorias ----------------------------------------------------------
    def save_preset(self):
        f = int(self.engine.freq or self.lcd.freq)
        name = (self.engine.rds.get("ps") or "").strip()
        if len(name) < 3:
            name = ""
        for p in self.presets:
            if p["freq"] == f:
                if name:
                    p["name"] = name
                break
        else:
            self.presets.append({"freq": f, "name": name})
        self.presets.sort(key=lambda p: p["freq"])
        self.rebuild_presets()
        self.save()
        self.status.set_text(f"guardada {f/100:.2f} MHz")

    def rebuild_presets(self):
        while self.presets_list.get_first_child():
            self.presets_list.remove(self.presets_list.get_first_child())
        if not self.presets:
            r = Adw.ActionRow(title="Sin memorias todavía",
                              subtitle="Sintoniza una emisora y pulsa la estrella")
            r.set_activatable(False)
            self.presets_list.append(r)
            return
        for p in self.presets:
            r = Adw.ActionRow(title=f"{p['freq']/100:.2f} MHz",
                              subtitle=p.get("name") or "")
            r.freq = p["freq"]
            b = Gtk.Button(icon_name="user-trash-symbolic")
            b.add_css_class("flat")
            b.connect("clicked", self.on_preset_delete, p["freq"])
            r.add_suffix(b)
            r.set_activatable(True)
            self.presets_list.append(r)

    def on_preset_delete(self, _b, freq):
        self.presets = [p for p in self.presets if p["freq"] != freq]
        self.rebuild_presets()
        self.save()

    def on_preset_row(self, _lb, row):
        f = getattr(row, "freq", None)
        if f is None:
            return
        self.stack.set_visible_child_name("radio")
        self.request_tune(f)

    # -- arranque ----------------------------------------------------------
    def boot(self):
        self.set_mixer()
        self.status.set_text("encendiendo el chip de FM…")
        threading.Thread(target=self._boot_worker, daemon=True).start()
        if os.environ.get("FMRADIO_AUTOSCAN"):
            GLib.timeout_add(2500, self._autoscan)
        if os.environ.get("FMRADIO_UI_TEST"):
            if os.environ["FMRADIO_UI_TEST"] == "1":
                GLib.timeout_add(3000, self._selftest)
            if os.environ["FMRADIO_UI_TEST"] == "popover":
                GLib.timeout_add(4000, self._selftest_popover)
            if os.environ["FMRADIO_UI_TEST"] == "presets":
                GLib.timeout_add(4500, self._selftest_presets)
        return False

    def _selftest_popover(self):
        self.out_pop.popup()
        return False

    def _selftest_presets(self):
        self.save_preset()
        self.stack.set_visible_child_name("presets")
        return False

    def _selftest(self):
        """Simula pulsaciones en las flechas para validar el hit-testing."""
        def log(*a):
            print("[selftest]", *a, file=sys.stderr, flush=True)

        t0 = time.time()
        self.request_tune(self.lcd.freq)
        log(f"request_tune tardo {(time.time()-t0)*1000:.1f} ms")

        alloc = self.lcd.get_allocation()
        w, h = alloc.width, alloc.height
        log("alloc", w, h, "cells", self.lcd._cells, "freq", self.lcd.freq)
        if not self.lcd._cells:
            return False
        for idx, delta, zone in ((len(self.lcd._cells) - 1, +1, "top"),
                                 (len(self.lcd._cells) - 1, -1, "bot"),
                                 (1, +1, "top"), (1, -1, "bot")):
            x0, x1, _w = self.lcd._cells[idx]
            x = (x0 + x1) / 2
            y = 8 if zone == "top" else h - 8
            before = self.lcd.freq
            self.lcd._on_press(None, 1, x, y)
            self.lcd._on_release(None, 1, x, y)
            log(f"digit {idx} {delta:+d} ({zone}) -> {before} => {self.lcd.freq}")
        return False

    def _boot_worker(self):
        try:
            self.engine.open()
            self.engine.start_audio()
            self.engine.start_rds()
            GLib.idle_add(self._boot_ok)
        except Exception as ex:
            GLib.idle_add(self._boot_fail, str(ex))

    def _boot_ok(self):
        if self.engine.port:
            ports, _bts = list_outputs()
            avail = {p for p, _d, a in ports if a}
            if self.engine.port in avail:
                self.engine.set_port(self.engine.port)
        self.lcd.freq = self.engine.freq
        self.lcd.queue_draw()
        self.status.set_text("")
        return False

    def _boot_fail(self, msg):
        self.status.set_text(f"error: {msg}")
        self.play.set_active(False)
        return False

    def _autoscan(self):
        self.on_scan(None)
        return False

    def set_mixer(self):
        for n in (60, 74, 429):
            subprocess.run(["amixer", "-c0", "cset", f"numid={n}", "1"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def save(self):
        try:
            os.makedirs(os.path.dirname(CONF), exist_ok=True)
            json.dump({"freq": self.engine.freq or self.start_freq,
                       "volume": int(self.vscale.get_value()),
                       "output": self.engine.output,
                       "port": self.engine.port,
                       "presets": self.presets}, open(CONF, "w"))
        except Exception:
            pass

    # -- sintonía ----------------------------------------------------------
    def on_digit(self, idx, delta):
        weights = self.lcd._digits()[1]
        w = weights[idx]
        v = int(self.lcd.freq)                      # unidades de 10 kHz
        # suma/resta con acarreo natural (dial mecánico)
        nv = max(FMIN, min(FMAX, v + delta * w))
        self.request_tune(nv)

    def step(self, delta):
        self.request_tune(self.lcd.freq + delta)

    def request_tune(self, freq):
        """Pinta la nueva frecuencia y sintoniza en segundo plano (coalescente)."""
        freq = max(FMIN, min(FMAX, int(freq)))
        self.lcd.freq = freq
        self.lcd.tuning = True
        self.lcd.queue_draw()
        self.ps_lbl.set_text("—")
        self._pending = freq
        if self._tuning_thread is None or not self._tuning_thread.is_alive():
            self._tuning_thread = threading.Thread(target=self._tune_worker, daemon=True)
            self._tuning_thread.start()

    def _tune_worker(self):
        while self._pending is not None:
            f = self._pending
            self._pending = None
            try:
                self.engine.tune(f)
            except OSError as ex:
                GLib.idle_add(self.status.set_text, f"tune: {ex}")
            GLib.idle_add(self._tuned, f)

    def _tuned(self, f):
        if self.lcd.freq == f:
            self.lcd.tuning = False
            self.lcd.queue_draw()
        return False

    # -- audio -------------------------------------------------------------
    def on_play(self, btn):
        if btn.get_active():
            btn.set_icon_name("media-playback-stop-symbolic")
            self.engine.start_audio()
        else:
            btn.set_icon_name("media-playback-start-symbolic")
            self.engine.stop_audio()

    def on_volume(self, s):
        self._vol_timer = getattr(self, "_vol_timer", 0)
        if self._vol_timer:
            GLib.source_remove(self._vol_timer)
        self._vol_timer = GLib.timeout_add(450, self._apply_volume)

    def _apply_volume(self):
        self._vol_timer = 0
        self.engine.set_volume(int(self.vscale.get_value()))
        self.save()
        return False

    def refresh_outputs(self, *_a):
        while self.out_list.get_first_child():
            self.out_list.remove(self.out_list.get_first_child())
        ports, bts = list_outputs()
        cur_sink = self.engine.output or ""
        cur_port = self.engine.port
        rows = [("auto", "", "Automático (auriculares si están puestos)",
                 "audio-card-symbolic")]
        icons = {"output-speaker": "audio-speakers-symbolic",
                 "output-headphones": "audio-headphones-symbolic",
                 "output-headset": "audio-headphones-symbolic",
                 "output-earpiece": "audio-headset-symbolic"}
        for pname, pdesc, avail in ports:
            if not avail:
                continue
            rows.append(("port", pname, pdesc, icons.get(pname, "audio-card-symbolic")))
        for n, d in bts:
            rows.append(("sink", n, "Bluetooth · " + d, "bluetooth-active-symbolic"))
        for kind, ident, title, icon in rows:
            r = Adw.ActionRow(title=title,
                              subtitle={"auto": "según el conector",
                                        "port": ident, "sink": "Bluetooth"}[kind])
            r.kind, r.ident = kind, ident
            r.add_prefix(Gtk.Image(icon_name=icon))
            sel = ((kind == "auto" and not cur_sink and not cur_port) or
                   (kind == "port" and not cur_sink and cur_port == ident) or
                   (kind == "sink" and cur_sink == ident))
            if sel:
                r.add_suffix(Gtk.Image(icon_name="object-select-symbolic"))
            r.set_activatable(True)
            self.out_list.append(r)

    def on_output_row(self, _lb, row):
        ports, _bts = list_outputs()
        avail = {p for p, _d, a in ports if a}
        if row.kind == "sink":
            self.engine.set_output(row.ident)
        else:
            self.engine.set_output(None)
            if row.kind == "auto":
                for cand in ("output-headset", "output-headphones", "output-speaker"):
                    if cand in avail:
                        self.engine.set_port(cand)
                        break
            else:
                self.engine.set_port(row.ident)
        self.out_pop.popdown()
        self.save()

    # -- RDS / nivel -------------------------------------------------------
    def tick(self):
        if self.scanning:
            return True
        r = self.engine.poll_rds()
        if r:
            ps = r["ps"] if len(r["ps"]) >= 2 else "—"
            if ps != self.ps_lbl.get_text():
                self.ps_lbl.set_text(ps)
            extra = " · estéreo" if r["stereo"] else ""
            if r["pi"]:
                self.info.set_text(f"PI {r['pi']:04X} · PTY {r['pty']}{extra}")
        rssi = self.engine.get_rssi(nonblock=True)
        if rssi is not None and rssi > -900:
            norm = max(0.0, min(1.0, (rssi + 80) / 50.0))
            self._rssi_smooth = 0.7 * self._rssi_smooth + 0.3 * norm
            self.lcd.level = self._rssi_smooth
            self.lcd.queue_draw()
        return True

    # -- barrido -----------------------------------------------------------
    def on_scan(self, _b):
        if self.scanning:
            return
        self._scan_origin = self.engine.freq
        self.scanning = True
        self.engine.set_mute(True)
        self.scanb.set_sensitive(False)
        self.prog.set_visible(True)
        self.status.set_text("barriendo la banda…")
        self._scan_cancel = threading.Event()
        scan_band(self.engine, self._scan_prog, self._scan_done, self._scan_cancel)

    def _scan_prog(self, frac):
        self.prog.set_fraction(frac)
        return False

    def _scan_done(self, stations):
        self.scanning = False
        self.engine.set_mute(False)
        self.prog.set_visible(False)
        self.scanb.set_sensitive(True)
        while self.list.get_first_child():
            self.list.remove(self.list.get_first_child())
        for f, ps, pi in sorted(stations):
            name = ps if len(ps) >= 4 else f"PI {pi:04X}"
            r = Adw.ActionRow(title=f"{f/100:.2f} MHz", subtitle=name)
            r.freq = f
            r.set_activatable(True)
            self.list.append(r)
        self.status.set_text(f"{len(stations)} emisoras" if stations else "sin emisoras")
        if self._scan_origin:
            self.request_tune(self._scan_origin)
        return False

    def on_row(self, _lb, row):
        self.request_tune(row.freq)

    def on_close(self, *_a):
        self.save()
        self.engine.close()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="es.umu.gaia.FmRadio",
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_activate(self):
        if not self.win:
            self.win = Window(self)
        self.win.present()

    def do_startup(self):
        Adw.Application.do_startup(self)
        act = Gio.SimpleAction.new("about", None)
        act.connect("activate", self.on_about)
        self.add_action(act)

    def on_about(self, *_):
        dlg = Adw.AboutDialog(
            application_name="FM Radio",
            application_icon="radio",
            developer_name="GAIA · UMU",
            version="1.1",
            comments="Receptor FM del chip de conectividad MT6635 "
                     "(CONNAC2x), sin usar el módem.")
        dlg.present(self.win)


def main():
    Adw.init()
    return App().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
