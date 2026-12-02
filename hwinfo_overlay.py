
# -*- coding: utf-8 -*-
"""
hwinfo_overlay.py — Overlay discret des températures HWiNFO (Windows 10/11).

Lit la mémoire partagée de HWiNFO ("Shared Memory" doit être activé dans
HWiNFO : Sensors -> appears in... cocher "Shared Memory") et affiche
températures CPU/GPU + ventilos dans une petite fenêtre épinglée en
premier plan, déplaçable à la souris (position mémorisée).

Aucune dépendance externe : Python 3.8+ standard (tkinter inclus).

Usage :
    python hwinfo_overlay.py            # lance l'overlay
    python hwinfo_overlay.py --list     # liste tous les capteurs HWiNFO
    python hwinfo_overlay.py --debug    # overlay + trace des valeurs

Quitter : clic droit -> Quitter (ou Échap).
"""

import re
import sys
import json
import os
import struct
import ctypes
import tkinter as tk
from collections import deque

# ----------------------------------------------------------------------------
# Configuration (modifiable librement)
# ----------------------------------------------------------------------------

UPDATE_MS = 1000          # période de rafraîchissement (ms)

# Capteurs à afficher. Chaque entrée est résolue par regex (insensible à la
# casse) contre : le nom du "sensor" HWiNFO (ex. "CPU [0]: AMD Ryzen...")
# puis le libellé de la reading (ex. "CPU Package", "GPU Fan").
# type : TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7, OTHER=8
SENSORS = [
    {"name": "CPU",     "sensor": r": DTS",   "reading": r"^CPU\b",        "type": 1},
    {"name": "GPU",     "sensor": r"dGPU",    "reading": r"rature GPU$",  "type": 1},
    {"name": "Fan CPU", "sensor": r"NCT679",  "reading": r"^CPU$",        "type": 3},
    {"name": "Fan GPU", "sensor": r"dGPU",    "reading": r"Ventilateur1", "type": 3},
]

# Couleur selon la température (°C)
TEMP_COLORS = [(60, "#9ecfa8"), (80, "#e8c66a"), (999, "#e87a6a")]
FAN_COLOR = "#8fb6d9"
FG_DIM = "#8a8f98"
BG = "#1c1f26"             # couleur de fond de la fenêtre
BG_TRANSPARENT = "#010101" # couleur rendue totalement transparente

FONT = ("Segoe UI", 9)
FONT_SMALL = ("Segoe UI", 7)
CORNER = "bottom-right"    # coin initial : top-left, top-right, bottom-left, bottom-right
OPACITY = 0.92             # opacité globale de la fenêtre (0.0-1.0)

# Sparkline (mini-graphe d'évolution entre le libellé et la valeur)
GRAPH_SECONDS = 60         # fenêtre glissante affichée (1 point par tick UPDATE_MS)
GRAPH_WIDTH = 40            # largeur en pixels
GRAPH_HEIGHT = 12           # hauteur en pixels
GRAPH_RANGE = 10.0          # amplitude verticale pour les températures (±5°C autour de la moyenne)

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "hwinfo_overlay.json")

# ----------------------------------------------------------------------------
# Accès à la mémoire partagée HWiNFO (aucune dépendance)
# ----------------------------------------------------------------------------

SM_NAME = "Global\\HWiNFO_SENS_SM2"
MUTEX_NAME = "Global\\HWiNFO_SM2_MUTEX"
FILE_MAP_READ = 0x0004

HEADER_FMT = "<IIIqIIIIII"
SENSOR_FMT = "<II128s128s"
READING_FMT = "<III128s128s16sdddd"

TYPE_NAMES = {0: "NONE", 1: "TEMP", 2: "VOLT", 3: "FAN", 4: "CURRENT",
              5: "POWER", 6: "CLOCK", 7: "USAGE", 8: "OTHER", 9: "FLOW",
              10: "CONTROL", 11: "LEVEL", 12: "WH"}


def _clean(raw: bytes) -> str:
    s = raw.split(b"\x00", 1)[0]
    # HWiNFO écrit en ANSI/cp1252 (° = 0xB0) ; on essaie UTF-8 puis cp1252
    for enc in ("utf-8", "cp1252"):
        try:
            return s.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return s.decode("cp1252", errors="replace").strip()


class HwInfoError(Exception):
    pass


class HwInfoSharedMem:
    """Lecteur minimaliste de la mémoire partagée HWiNFO (via kernel32)."""

    def __init__(self):
        if sys.platform != "win32" or not hasattr(ctypes, "windll"):
            raise HwInfoError("Windows uniquement (mémoire partagée HWiNFO).")
        self.k32 = ctypes.windll.kernel32
        # --- prototypes explicites : les HANDLE et pointeurs sont 64 bits,
        # sans restype ctypes les tronquerait en int 32 bits (access violation)
        self.k32.OpenFileMappingW.restype = ctypes.c_void_p
        self.k32.OpenFileMappingW.argtypes = [ctypes.c_ulong,
                                              ctypes.c_int, ctypes.c_wchar_p]
        self.k32.MapViewOfFile.restype = ctypes.c_void_p
        self.k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                                           ctypes.c_ulong, ctypes.c_ulong,
                                           ctypes.c_size_t]
        self.k32.OpenMutexW.restype = ctypes.c_void_p
        self.k32.OpenMutexW.argtypes = [ctypes.c_ulong, ctypes.c_int,
                                        ctypes.c_wchar_p]
        self.k32.WaitForSingleObject.argtypes = [ctypes.c_void_p,
                                                  ctypes.c_ulong]
        self.k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        self.k32.CloseHandle.argtypes = [ctypes.c_void_p]
        self.k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        self.handle = None
        self.map = None
        self._open()

    def _open(self):
        self.handle = self.k32.OpenFileMappingW(FILE_MAP_READ, False, SM_NAME)
        if not self.handle:
            raise HwInfoError(
                "Impossible d'ouvrir la mémoire partagée HWiNFO. "
                "Vérifiez que HWiNFO tourne et que l'option "
                "'Shared Memory Support' est activée (Sensors -> Settings).")
        self.map = self.k32.MapViewOfFile(self.handle, FILE_MAP_READ, 0, 0, 0)
        if not self.map:
            self.close()
            raise HwInfoError("MapViewOfFile a échoué.")

    def close(self):
        if self.map:
            self.k32.UnmapViewOfFile(self.map)
            self.map = None
        if self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None

    # -- verrou HWiNFO ------------------------------------------------------

    def _acquire(self, ms=50):
        m = self.k32.OpenMutexW(0x001F0001, False, MUTEX_NAME)  # SYNCHRONIZE|access
        if not m:
            return None
        try:
            r = self.k32.WaitForSingleObject(m, ms)
            if r != 0:  # WAIT_OBJECT_0
                self.k32.CloseHandle(m)
                return None
        except Exception:
            self.k32.CloseHandle(m)
            return None
        return m

    def _release(self, m):
        self.k32.ReleaseMutex(m)
        self.k32.CloseHandle(m)

    # -- lecture -----------------------------------------------------------

    def read_all(self):
        """Retourne (liste_sensors, liste_readings) sans allocation inutile."""
        if not self.map:
            self._open()
        mtx = self._acquire()
        try:
            base = ctypes.string_at(self.map, 64)
            sig, ver, rev, poll, off_s, size_s, n_s, off_r, size_r, n_r = \
                struct.unpack_from(HEADER_FMT, base, 0)
            # signature 'HWSi' attendue (HWiNFO v2) — pas de contrôle bloquant
            size_s = size_s or struct.calcsize(SENSOR_FMT)
            size_r = size_r or struct.calcsize(READING_FMT)

            sensors = []
            for i in range(min(n_s, 512)):
                b = ctypes.string_at(self.map + off_s + i * size_s, size_s)
                sid, inst, name_o, name_u = struct.unpack_from(SENSOR_FMT, b, 0)
                sensors.append((sid, inst, _clean(name_u) or _clean(name_o)))

            readings = []
            for i in range(min(n_r, 2048)):
                b = ctypes.string_at(self.map + off_r + i * size_r, size_r)
                rtype, sidx, rid, lbl_o, lbl_u, unit, val, vmin, vmax, vavg = \
                    struct.unpack_from(READING_FMT, b, 0)
                readings.append({
                    "type": rtype, "sensor": sidx, "value": val,
                    "label": _clean(lbl_u) or _clean(lbl_o),
                    "unit": _clean(unit),
                })
            return sensors, readings
        finally:
            if mtx:
                self._release(mtx)


# ----------------------------------------------------------------------------
# Sélection des capteurs demandés
# ----------------------------------------------------------------------------

def resolve(sensors, readings, spec):
    """Trouve la reading correspondant à un capteur de la config.
    Retourne (valeur, unité, type) ou None."""
    pat_s = re.compile(spec["sensor"], re.I)
    pat_r = re.compile(spec["reading"], re.I)
    best = None
    for r in readings:
        if r["type"] != spec["type"] or r["sensor"] >= len(sensors):
            continue
        sname = sensors[r["sensor"]][2]
        if not pat_s.search(sname):
            continue
        if pat_r.search(r["label"]):
            # priorité au sensor avec l'index le plus bas (capteur principal)
            if best is None or r["sensor"] < best["sensor"]:
                best = r
    if best is None:
        return None
    return best["value"], best["unit"], best


# ----------------------------------------------------------------------------
# Overlay Tkinter
# ----------------------------------------------------------------------------

class Overlay:
    def __init__(self, root):
        self.root = root
        self.shmem = None
        self.rows = {}
        self.load_config()

        root.title("HWiNFO Overlay")
        root.overrideredirect(True)          # sans bordure
        root.attributes("-topmost", True)     # toujours en premier plan
        root.attributes("-transparentcolor", BG_TRANSPARENT)
        root.attributes("-alpha", OPACITY)
        root.configure(bg=BG_TRANSPARENT)

        try:  # rendu net en haute résolution (Windows 10/11)
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        panel = tk.Frame(root, bg=BG, padx=8, pady=5)
        panel.pack(padx=4, pady=4)

        for spec in SENSORS:
            f = tk.Frame(panel, bg=BG)
            f.pack(fill="x", pady=1)
            name = tk.Label(f, text=spec["name"], font=FONT_SMALL,
                            fg=FG_DIM, bg=BG, width=6, anchor="w")
            name.pack(side="left")
            cv = tk.Canvas(f, width=GRAPH_WIDTH, height=GRAPH_HEIGHT,
                           bg=BG, highlightthickness=0)
            cv.pack(side="left", padx=(2, 4))
            val = tk.Label(f, text="--", font=FONT, bg=BG, width=7, anchor="e")
            val.pack(side="right")
            self.rows[spec["name"]] = (val, cv, deque(maxlen=GRAPH_SECONDS), spec)

        root.bind("<Escape>", lambda e: self.quit())
        root.bind("<ButtonPress-1>", self.on_press)
        root.bind("<B1-Motion>", self.on_drag)
        root.bind("<ButtonRelease-1>", self.on_release)
        root.bind("<Button-3>", self.popup)
        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label="Quitter", command=self.quit)

        self.place_window()
        self.refresh()

    # -- position ------------------------------------------------------------

    def load_config(self):
        self.pos = None
        try:
            with open(CONFIG_PATH) as f:
                self.pos = json.load(f).get("pos")
        except Exception:
            pass

    def place_window(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if self.pos:
            x, y = self.pos
        else:
            m = 16
            x = {"top-left": m, "top-right": sw - w - m,
                 "bottom-left": m, "bottom-right": sw - w - m}[CORNER]
            y = {"top-left": m, "top-right": m,
                 "bottom-left": sh - h - m - 48,
                 "bottom-right": sh - h - m - 48}[CORNER]
        self.root.geometry(f"+{x}+{y}")

    def on_press(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def on_drag(self, e):
        dx, dy = self._drag
        self.root.geometry(f"+{e.x_root - dx}+{e.y_root - dy}")

    def on_release(self, e):
        self.pos = [self.root.winfo_x(), self.root.winfo_y()]
        try:
            with open(CONFIG_PATH, "w") as f:
                json.dump({"pos": self.pos}, f)
        except Exception:
            pass

    def popup(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def quit(self):
        try:
            if self.shmem:
                self.shmem.close()
        except Exception:
            pass
        self.root.destroy()

    # -- rafraîchissement ----------------------------------------------------

    def temp_color(self, c):
        for limit, color in TEMP_COLORS:
            if c <= limit:
                return color
        return TEMP_COLORS[-1][1]

    def draw_spark(self, cv, hist, spec, value, color):
        """Mini-graphe : ligne d'évolution sur les GRAPH_SECONDS derniers points.
        Échelle : ±GRAPH_RANGE/2 autour de la moyenne (températures) pour que
        la pente reste honnête ; min/max observés avec marge pour le reste."""
        cv.delete("all")
        vals = list(hist)
        if len(vals) < 2:
            return
        if spec["type"] == 1:
            center = sum(vals) / len(vals)
            lo, hi = center - GRAPH_RANGE / 2, center + GRAPH_RANGE / 2
        else:
            lo, hi = min(vals), max(vals)
            span = (hi - lo) or 10.0
            lo, hi = lo - span * 0.1, hi + span * 0.1
        span = (hi - lo) or 1.0
        n = len(vals)
        pts = []
        for i, v in enumerate(vals):
            x = 1 + (GRAPH_WIDTH - 2) * i / (n - 1)
            y = GRAPH_HEIGHT - 1 - (GRAPH_HEIGHT - 2) * \
                max(0.0, min(1.0, (v - lo) / span))
            pts += [x, y]
        cv.create_line(*pts, fill=color, width=2, capstyle="round")

    def refresh(self):
        try:
            if self.shmem is None:
                self.shmem = HwInfoSharedMem()
            sensors, readings = self.shmem.read_all()
            for name, (lbl, cv, hist, spec) in self.rows.items():
                r = resolve(sensors, readings, spec)
                if r is None:
                    lbl.config(text="n/a", fg=FG_DIM)
                    continue
                val, unit, _ = r
                hist.append(val)
                if spec["type"] == 1:
                    color = self.temp_color(val)
                    lbl.config(text=f"{val:.0f} {unit or '°C'}", fg=color)
                elif spec["type"] == 3:
                    color = FAN_COLOR
                    lbl.config(text=f"{val:.0f} {unit or 'RPM'}", fg=color)
                else:
                    color = FG_DIM
                    lbl.config(text=f"{val:.1f} {unit}", fg=color)
                self.draw_spark(cv, hist, spec, val, color)
        except HwInfoError as err:
            for lbl, cv, hist, spec in self.rows.values():
                lbl.config(text="--", fg="#e87a6a")
            self.root.title(str(err))
            # réessaie de rouvrir au prochain tick (HWiNFO pas lancé ?)
            try:
                if self.shmem:
                    self.shmem.close()
            except Exception:
                pass
            self.shmem = None
        except Exception:
            if "--debug" in sys.argv:
                raise
        self.root.after(UPDATE_MS, self.refresh)


# ----------------------------------------------------------------------------
# Mode listing
# ----------------------------------------------------------------------------

def list_sensors():
    sh = HwInfoSharedMem()
    try:
        sensors, readings = sh.read_all()
        print(f"{'#':>3}  {'TYPE':<8} {'SENSOR':<40} LABEL / VALEUR")
        for i, r in enumerate(readings):
            sname = sensors[r["sensor"]][2] if r["sensor"] < len(sensors) else "?"
            print(f"{r['sensor']:>3}  {TYPE_NAMES.get(r['type'], '?'):<8} "
                  f"{sname[:40]:<40} {r['label']:<32} {r['value']:>10.1f} {r['unit']}")
    finally:
        sh.close()


def main():
    if "--list" in sys.argv:
        list_sensors()
        return
    root = tk.Tk()
    Overlay(root)
    root.mainloop()


if __name__ == "__main__":
    main()
