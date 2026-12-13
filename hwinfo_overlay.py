
# -*- coding: utf-8 -*-
"""
hwinfo_overlay.py — Overlay discret des températures HWiNFO (Windows 10/11).

Lit la mémoire partagée de HWiNFO ("Shared Memory" doit être activé dans
HWiNFO : Sensors -> Settings -> cocher "Shared Memory") et affiche
températures CPU/GPU + ventilos dans une petite fenêtre épinglée en
premier plan, déplaçable à la souris (position mémorisée).

Clic droit -> "Choisir les capteurs" : fenêtre de sélection avec cases
à cocher, recherche et filtre par type ; la sélection est mémorisée.

Aucune dépendance externe : Python 3.8+ standard (tkinter inclus).

Usage :
    python hwinfo_overlay.py            # lance l'overlay
    python hwinfo_overlay.py --list     # liste tous les capteurs HWiNFO

Quitter : clic droit -> Quitter (ou Échap).
"""

import re
import sys
import json
import os
import struct
import ctypes
import traceback
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont
from tkinter import filedialog, messagebox
from collections import deque
import webbrowser

try:                              # registre Windows (démarrage auto) ;
    import winreg                 # absent sur Linux / tests hors Windows
except ImportError:
    winreg = None

# ----------------------------------------------------------------------------
# Configuration (modifiable librement)
# ----------------------------------------------------------------------------

__version__ = "1.3.4"

# démarrage automatique (registre HKCU, sans droits admin)
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "HWiNFOOverlay"

UPDATE_MS = 1000          # période de rafraîchissement (ms)

# Capteurs PAR DÉFAUT (utilisés si aucune sélection n'a été mémorisée).
# Chaque entrée est résolue par regex (insensible à la casse) contre : le nom
# du "sensor" HWiNFO puis le libellé de la reading. Une sélection faite dans
# la fenêtre "Choisir les capteurs" (match exact) remplace ces valeurs.
# type : TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7, OTHER=8
DEFAULT_SENSORS = [
    {"name": "CPU",     "sensor": r": DTS",   "reading": r"^CPU\b",       "type": 1},
    {"name": "GPU",     "sensor": r"dGPU",    "reading": r"rature GPU$", "type": 1},
    {"name": "Fan CPU", "sensor": r"NCT679",  "reading": r"^CPU$",       "type": 3},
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

def app_dir():
    """Dossier stable du programme : celui de l'exe (PyInstaller onefile
    extrait __file__ dans un %TEMP%\\_MEIxxxx éphémère, différent à chaque
    lancement — la config était donc perdue au démarrage automatique)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


CONFIG_PATH = os.path.join(app_dir(), "hwinfo_overlay.json")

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
# types affichés par défaut dans la fenêtre de sélection
PICKER_TYPES = [1, 3, 6, 7, 5]   # TEMP, FAN, CLOCK, USAGE, POWER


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
        """Retourne (liste_sensors, liste_readings)."""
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
# Sélection des capteurs
# ----------------------------------------------------------------------------

def resolve(sensors, readings, spec):
    """Trouve la reading correspondant à un capteur de la config.
    1. correspondance exacte (capteurs choisis dans la fenêtre de sélection)
    2. regex (config par défaut ou personnalisée)
    Retourne (valeur, unité, reading) ou None."""
    # --- 1. match exact -----------------------------------------------------
    for r in readings:
        if r["type"] != spec["type"] or r["sensor"] >= len(sensors):
            continue
        if sensors[r["sensor"]][2] == spec["sensor"] \
                and r["label"] == spec["reading"]:
            return r["value"], r["unit"], r
    # --- 2. regex -----------------------------------------------------------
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


def match_any(sensors, readings, specs):
    """Retourne l'ensemble des indices de readings qui correspondent à au
    moins un spec (pour pré-cocher la fenêtre de sélection)."""
    idx = set()
    for r in readings:
        if r["sensor"] >= len(sensors):
            continue
        for spec in specs:
            if spec.get("type") != r["type"]:
                continue
            sname = sensors[r["sensor"]][2]
            # exact
            if spec["sensor"] == sname and spec["reading"] == r["label"]:
                idx.add(id(r))
                break
            # regex
            try:
                if re.search(spec["sensor"], sname, re.I) \
                        and re.search(spec["reading"], r["label"], re.I):
                    idx.add(id(r))
                    break
            except re.error:
                continue
    return idx


def short_name(label, maxlen=10):
    return label if len(label) <= maxlen else label[:maxlen - 1] + "…"


# ----------------------------------------------------------------------------
# Configuration persistante (position + capteurs)
# ----------------------------------------------------------------------------

def load_cfg():
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
            return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def save_cfg(cfg):
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# Overlay Tkinter
# ----------------------------------------------------------------------------

class Overlay:
    def __init__(self, root):
        self.root = root
        self.shmem = None
        self.rows = {}
        self.picker = None
        self.cfg = load_cfg()
        if not isinstance(self.cfg.get("sensors"), list) \
                or not self.cfg["sensors"]:
            self.cfg["sensors"] = [dict(s) for s in DEFAULT_SENSORS]
        self.opacity = 0.25
        try:
            self.opacity = min(1.0, max(0.25, float(self.cfg.get("opacity",
                                                                OPACITY))))
        except (TypeError, ValueError):
            self.opacity = OPACITY
        self._save_after = None
        self.owin = None

        root.title("HWiNFO Overlay")
        root.overrideredirect(True)          # sans bordure
        root.attributes("-topmost", True)     # toujours en premier plan
        root.attributes("-transparentcolor", BG_TRANSPARENT)
        root.attributes("-alpha", self.opacity)
        root.configure(bg=BG_TRANSPARENT)

        try:  # rendu net en haute résolution (Windows 10/11)
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        try:  # Win11 : pas d'arrondi ni de bordure DWM ajoutés — on gère
              # déjà nos coins ; la bordure auto laissait un pixel parasite
              # au coin sur certains PC (DWMWA_WINDOW_CORNER_PREFERENCE=33
              # -> DONOTROUND, DWMWA_BORDER_COLOR=34 -> NONE)
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            dwm = ctypes.windll.dwmapi
            pref = ctypes.c_int(1)          # DWMWCP_DONOTROUND
            dwm.DwmSetWindowAttribute(hwnd, 33,
                                      ctypes.byref(pref), ctypes.sizeof(pref))
            none = ctypes.c_uint(0xFFFFFFFE)  # DWMWA_COLOR_NONE
            dwm.DwmSetWindowAttribute(hwnd, 34,
                                      ctypes.byref(none), ctypes.sizeof(none))
        except Exception:
            pass

        # plateau arrondi dessiné DANS la fenêtre (colorkey pour les coins) :
        # SetWindowRgn est incompatible avec une fenêtre superposée (rendu
        # noir), donc la zone hors plateau porte la couleur transparente.
        self.panel = tk.Canvas(root, bg=BG_TRANSPARENT,
                               highlightthickness=0, bd=0)
        self.panel.pack()
        self.build_rows(self.cfg["sensors"])

        root.bind("<Escape>", lambda e: self.quit())
        root.bind("<ButtonPress-1>", self.on_press)
        root.bind("<B1-Motion>", self.on_drag)
        root.bind("<ButtonRelease-1>", self.on_release)
        root.bind("<Button-3>", self.popup)
        root.bind("<MouseWheel>", self._wheel)

        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label="Choisir les capteurs…",
                              command=self.open_picker)
        self.menu.add_command(label="Capteurs par défaut",
                              command=self.reset_sensors)
        self.menu.add_command(label="Transparence…",
                              command=self.open_opacity)
        self.menu.add_command(label="Démarrage automatique",
                              command=self.toggle_autostart)
        self.menu.add_separator()
        self.menu.add_command(label="Exporter la config…",
                              command=self.export_config)
        self.menu.add_command(label="Importer une config…",
                              command=self.import_config)
        self.menu.add_separator()
        self.menu.add_command(label="À propos…", command=self.show_about)
        self.menu.add_separator()
        self.menu.add_command(label="Quitter", command=self.quit)
        if self.autostart_enabled():       # coche si déjà activé
            self.menu.entryconfigure("Démarrage automatique",
                                     label="✓ Démarrage automatique")
        # remonte périodique : d'autres fenêtres topmost (Gestionnaire des
        # tâches, overlays de jeux, popups système) passent au-dessus du
        # badge au fil du temps ; on ré-affirme la position sans voler le
        # focus toutes les 15 s
        self.root.after(15000, self._reassert_topmost)

        self.place_window()
        self.refresh()

    # -- lignes ---------------------------------------------------------------

    def build_rows(self, specs):
        """(Re)construit le plateau arrondi et les lignes en éléments canvas.
        La largeur du libellé s'adapte au nom le plus long de la sélection."""
        self.panel.delete("all")
        self.rows = {}
        self._ypos = {}
        f_big = tkfont.Font(font=FONT)
        f_small = tkfont.Font(font=FONT_SMALL)
        # déduplication : rows est indexé par nom, deux capteurs homonymes
        # s'écraseraient (le premier n'affichait plus rien)
        keys, seen = [], {}
        for s in specs:
            base = s["name"]
            key, i = base, 2
            while key in seen:
                key = f"{base} ({i})"
                i += 1
            seen[key] = True
            keys.append(key)
        name_n = max(6, min(20, max((len(k) for k in keys), default=6)))
        name_w = name_n * f_small.measure("M")
        val_w = 0
        for s in specs:
            sample = "9999 RPM" if s["type"] == 3 else \
                     ("999 °C" if s["type"] == 1 else "888.8 XX")
            val_w = max(val_w, f_big.measure(sample))
        PADX, PADY, LINE_H = 10, 6, 18
        spark_x = PADX + name_w + 6
        W = spark_x + GRAPH_WIDTH + 8 + val_w + PADX
        H = PADY * 2 + len(specs) * LINE_H
        self.panel.configure(width=W, height=H)
        r = CORNER_RADIUS
        # plateau : 4 quarts de cercle + 2 bandes (fond BG, reste transparent)
        for x0, y0 in ((0, 0), (W - 2 * r, 0), (0, H - 2 * r),
                       (W - 2 * r, H - 2 * r)):
            self.panel.create_oval(x0, y0, x0 + 2 * r, y0 + 2 * r,
                                  fill=BG, outline="")
        self.panel.create_rectangle(r, 0, W - r, H, fill=BG, outline="")
        self.panel.create_rectangle(0, r, W, H - r, fill=BG, outline="")
        y = PADY
        for spec, key in zip(specs, keys):
            mid = y + LINE_H / 2
            self.panel.create_text(PADX, mid, text=key,
                                   font=FONT_SMALL, fill=FG_DIM, anchor="w")
            val = self.panel.create_text(W - PADX, mid, text="--",
                                         font=FONT, fill=FG_DIM, anchor="e")
            ln = self.panel.create_line(0, 0, 0, 0, fill=FG_DIM, width=2,
                                        capstyle="round", state="hidden")
            self.rows[key] = (val, ln,
                              deque(maxlen=GRAPH_SECONDS), spec)
            self._ypos[key] = (y, mid)
            y += LINE_H
        self._lay = {"W": W, "spark_x": spark_x, "line_h": LINE_H,
                     "padx": PADX}

    def set_sensors(self, specs):
        self.cfg["sensors"] = specs
        save_cfg(self.cfg)
        self.build_rows(specs)

    def reset_sensors(self):
        self.set_sensors([dict(s) for s in DEFAULT_SENSORS])

    # -- position ------------------------------------------------------------

    def place_window(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        pos = self.cfg.get("pos")
        if pos:
            x, y = pos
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
        self.cfg["pos"] = [self.root.winfo_x(), self.root.winfo_y()]
        save_cfg(self.cfg)

    def popup(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    # -- transparence ----------------------------------------------------------

    def set_opacity(self, a):
        """Ajuste l'opacité en direct (0.25 à 1.0) et mémorise (différé)."""
        self.opacity = max(0.25, min(1.0, a))
        self.root.attributes("-alpha", self.opacity)
        self.cfg["opacity"] = round(self.opacity, 2)
        if self._save_after is not None:
            try:
                self.root.after_cancel(self._save_after)
            except Exception:
                pass
        self._save_after = self.root.after(500, lambda: save_cfg(self.cfg))

    def _wheel(self, e):
        """Molette sur l'overlay : opacité ±5 % (haut = plus opaque)."""
        step = 0.05 if e.delta > 0 else -0.05
        self.set_opacity(self.opacity + step)

    def open_opacity(self):
        """Petite fenêtre avec curseur de transparence (25-100 %)."""
        if self.owin is not None and self.owin.winfo_exists():
            self.owin.lift()
            return
        w = tk.Toplevel(self.root)
        self.owin = w
        w.title("Transparence")
        w.configure(bg="#242830")
        w.transient(self.root)
        w.grab_set()
        w.resizable(False, False)
        w.protocol("WM_DELETE_WINDOW", w.destroy)

        lbl = tk.Label(w, text=f"{int(self.opacity * 100)} %",
                       font=("Segoe UI", 11), bg="#242830", fg="#c8cdd6")
        lbl.pack(pady=(14, 2))

        def on_move(v):
            self.set_opacity(float(v))
            lbl.config(text=f"{int(self.opacity * 100)} %")

        s = ttk.Scale(w, from_=0.25, to=1.0, value=self.opacity,
                      command=on_move)
        s.pack(fill="x", padx=16, pady=4)
        tk.Button(w, text="Fermer", command=w.destroy,
                  bg="#33363e", fg="#c8cdd6", relief="flat",
                  activebackground="#3d4048").pack(pady=(8, 12))

    def _reassert_topmost(self):
        """Remonte le badge au sommet de la bande topmost. Windows ne
        garantit pas l'ordre dans le temps ; SWP_NOACTIVATE évite de
        voler le focus."""
        try:
            if sys.platform == "win32":
                hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
                # HWND_TOPMOST, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE|SWP_SHOWWINDOW
                ctypes.windll.user32.SetWindowPos(
                    hwnd, -1, 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
            else:
                self.root.attributes("-topmost", True)
        except Exception:
            log_err("topmost: " + traceback.format_exc())
        self.root.after(15000, self._reassert_topmost)

    # -- démarrage automatique (registre HKCU\...\Run) --------------------------

    def autostart_path(self):
        """Commande enregistrée : l'exe tel quel (PyInstaller), ou
        pythonw.exe + script pour ne pas ouvrir de console."""
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}"'
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        return f'"{pyw}" "{os.path.abspath(sys.argv[0])}"'

    def autostart_enabled(self):
        if winreg is None or sys.platform != "win32":
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                AUTOSTART_KEY) as k:
                winreg.QueryValueEx(k, AUTOSTART_NAME)
            return True
        except OSError:
            return False

    def toggle_autostart(self):
        if winreg is None or sys.platform != "win32":
            messagebox.showwarning(
                "hwinfo-overlay",
                "Démarrage automatique indisponible sur ce système.",
                parent=self.root)
            return
        try:
            on = not self.autostart_enabled()
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                                  AUTOSTART_KEY) as k:
                if on:
                    winreg.SetValueEx(k, AUTOSTART_NAME, 0,
                                      winreg.REG_SZ, self.autostart_path())
                else:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
            self.menu.entryconfigure(
                "Démarrage automatique",
                label=("✓ " if on else "") + "Démarrage automatique")
            messagebox.showinfo(
                "hwinfo-overlay",
                "L'overlay se lancera au démarrage de Windows."
                if on else
                "L'overlay ne se lancera plus au démarrage de Windows.",
                parent=self.root)
        except OSError as err:
            messagebox.showerror("hwinfo-overlay",
                                 f"Impossible de modifier le démarrage "
                                 f"automatique :\n{err}", parent=self.root)
            log_err("autostart: " + traceback.format_exc())

    # -- export / import de la configuration ------------------------------------

    def export_config(self):
        """Sauve la sélection, les noms, la transparence et la position
        dans un fichier au choix : portable d'un exe/dossier à l'autre."""
        path = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".json",
            initialfile="hwinfo_overlay_config.json",
            filetypes=[("Config hwinfo-overlay", "*.json"), ("Tous", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=2)
            messagebox.showinfo(
                "hwinfo-overlay",
                f"Configuration exportée :\n{path}", parent=self.root)
        except Exception as err:
            messagebox.showerror("hwinfo-overlay",
                                 f"Export impossible :\n{err}",
                                 parent=self.root)

    def import_config(self):
        """Charge un fichier de config exporté et l'applique."""
        path = filedialog.askopenfilename(
            parent=self.root,
            filetypes=[("Config hwinfo-overlay", "*.json"), ("Tous", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) \
                    or not isinstance(data.get("sensors"), list):
                raise ValueError("fichier de configuration invalide")
            self.cfg.update(data)
            self.opacity = min(1.0, max(0.25,
                              float(self.cfg.get("opacity", self.opacity))))
            save_cfg(self.cfg)
            self.build_rows(self.cfg["sensors"])
            self.root.attributes("-alpha", self.opacity)
            pos = self.cfg.get("pos")
            if isinstance(pos, list) and len(pos) == 2:
                self.root.geometry(f"+{int(pos[0])}+{int(pos[1])}")
            self.root.update_idletasks()
            messagebox.showinfo(
                "hwinfo-overlay",
                f"Configuration importée : {len(self.cfg['sensors'])} "
                "capteur(s).", parent=self.root)
        except Exception as err:
            messagebox.showerror("hwinfo-overlay",
                                 f"Import impossible :\n{err}",
                                 parent=self.root)

    # -- à propos ----------------------------------------------------------------

    def show_about(self):
        w = tk.Toplevel(self.root)
        w.title("À propos")
        w.configure(bg="#242830")
        w.resizable(False, False)
        w.attributes("-topmost", True)
        tk.Label(w, text="hwinfo-overlay", font=("Segoe UI", 14, "bold"),
                 bg="#242830", fg="#e8eaf0").pack(pady=(16, 2))
        tk.Label(w, text=f"v{__version__}", font=("Segoe UI", 10),
                 bg="#242830", fg="#8a8f98").pack()
        tk.Label(w, text="© 2026 David Albertini — licence MIT",
                 font=("Segoe UI", 9), bg="#242830",
                 fg="#c8cdd6").pack(pady=(10, 0))
        tk.Label(w, text="Powered by Vibe (Mistral AI)",
                 font=("Segoe UI", 9), bg="#242830",
                 fg="#8a8f98").pack()
        link = tk.Label(w, text="github.com/dalbertini/hwinfo-overlay",
                        font=("Segoe UI", 9, "underline"), bg="#242830",
                        fg="#8fb6d9", cursor="hand2")
        link.pack(pady=(10, 0))
        link.bind("<Button-1>", lambda e:
                  webbrowser.open("https://github.com/dalbertini/hwinfo-overlay"))
        tk.Button(w, text="Fermer", command=w.destroy, bg="#33363e",
                  fg="#c8cdd6", relief="flat",
                  activebackground="#3d4048").pack(pady=(14, 14))

    def quit(self):
        try:
            if self.shmem:
                self.shmem.close()
        except Exception:
            pass
        self.root.destroy()

    # -- fenêtre de sélection des capteurs -----------------------------------

    def open_picker(self):
        if self.picker is not None and self.picker.winfo_exists():
            self.picker.lift()
            return
        try:
            if self.shmem is None:
                self.shmem = HwInfoSharedMem()
            sensors, readings = self.shmem.read_all()
        except HwInfoError as err:
            box = tk.Toplevel(self.root)
            tk.Label(box, text=str(err), fg="#e87a6a", padx=16, pady=12).pack()
            tk.Button(box, text="OK", command=box.destroy).pack(pady=8)
            box.attributes("-topmost", True)
            return
        self.picker = SensorPicker(self, sensors, readings)

    # -- rafraîchissement ----------------------------------------------------

    def temp_color(self, c):
        for limit, color in TEMP_COLORS:
            if c <= limit:
                return color
        return TEMP_COLORS[-1][1]

    def draw_spark(self, item, hist, spec, value, color, name):
        """Mini-graphe : ligne d'évolution sur les GRAPH_SECONDS derniers points.
        Échelle : ±GRAPH_RANGE/2 autour de la moyenne (températures) pour que
        la pente reste honnête ; min/max observés avec marge pour le reste."""
        vals = list(hist)
        if len(vals) < 2:
            self.panel.itemconfig(item, state="hidden")
            return
        self.panel.itemconfig(item, state="normal", fill=color)
        lay = self._lay
        x0, x1 = lay["spark_x"], lay["spark_x"] + GRAPH_WIDTH
        y_top, _ = self._ypos[name]
        y0 = y_top + (lay["line_h"] - GRAPH_HEIGHT) / 2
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
            pts += [x0 + 1 + (GRAPH_WIDTH - 2) * i / (n - 1),
                    y0 + GRAPH_HEIGHT - 1 - (GRAPH_HEIGHT - 2) *
                    max(0.0, min(1.0, (v - lo) / span))]
        self.panel.coords(item, *pts)

    def refresh(self):
        try:
            if self.shmem is None:
                self.shmem = HwInfoSharedMem()
            sensors, readings = self.shmem.read_all()
            for name, (lbl, ln, hist, spec) in self.rows.items():
                r = resolve(sensors, readings, spec)
                if r is None:
                    self.panel.itemconfig(lbl, text="n/a", fill=FG_DIM)
                    # capteur absent : masquer la sparkline, sinon elle
                    # restait en (0,0) — un point de 2 px au coin haut-gauche
                    self.panel.itemconfig(ln, state="hidden")
                    continue
                val, unit, _ = r
                hist.append(val)
                if spec["type"] == 1:
                    color = self.temp_color(val)
                    self.panel.itemconfig(lbl, text=f"{val:.0f} {unit or '°C'}",
                                         fill=color)
                elif spec["type"] == 3:
                    color = FAN_COLOR
                    self.panel.itemconfig(lbl, text=f"{val:.0f} {unit or 'RPM'}",
                                         fill=color)
                else:
                    color = FG_DIM
                    self.panel.itemconfig(lbl, text=f"{val:.1f} {unit}",
                                         fill=color)
                self.draw_spark(ln, hist, spec, val, color, name)
        except HwInfoError as err:
            for lbl, ln, hist, spec in self.rows.values():
                self.panel.itemconfig(lbl, text="--", fill="#e87a6a")
                self.panel.itemconfig(ln, state="hidden")
            # réessaie de rouvrir au prochain tick (HWiNFO pas lancé ?)
            try:
                if self.shmem:
                    self.shmem.close()
            except Exception:
                pass
            self.shmem = None
        except Exception:
            pass
        self.root.after(UPDATE_MS, self.refresh)


# ----------------------------------------------------------------------------
# Fenêtre de sélection des capteurs
# ----------------------------------------------------------------------------

class SensorPicker(tk.Toplevel):
    """Arbre dépliant des capteurs HWiNFO : un nœud par matériel (CPU, GPU,
    carte mère...), pliable/dépliable, avec une case à cocher par lecture.
    Recherche et filtres par type en haut, boutons en bas (toujours visibles)."""

    CHK_ON = "☑"
    CHK_OFF = "☐"

    def __init__(self, overlay, sensors, readings):
        super().__init__(overlay.root)
        self.overlay = overlay
        self.sensors = sensors
        self.readings = readings
        self.title("Choisir les capteurs")
        self.geometry("800x640")
        self.minsize(620, 420)
        self.configure(bg="#242830")
        self.transient(overlay.root)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self._close)

        self.selected = match_any(sensors, readings, overlay.cfg["sensors"])
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.populate())
        self.type_vars = {t: tk.BooleanVar(value=True) for t in PICKER_TYPES}
        self.rid_of_item = {}
        self.last_item = None
        # noms personnalisés déjà enregistrés (config -> readings du snapshot)
        self.names = {}
        for spec in overlay.cfg["sensors"]:
            for r in readings:
                if r["sensor"] < len(sensors) \
                        and sensors[r["sensor"]][2] == spec.get("sensor") \
                        and r["label"] == spec.get("reading"):
                    self.names[id(r)] = spec.get("name", r["label"])

        # -- barre du bas D'ABORD : jamais masquée par le reste --------------
        bottom = tk.Frame(self, bg="#242830")
        bottom.pack(side="bottom", fill="x", padx=10, pady=8)
        self.count_lbl = tk.Label(bottom, text="", bg="#242830", fg="#9ecfa8")
        self.count_lbl.pack(side="left")
        tk.Button(bottom, text="Renommer…", command=self._rename,
                  bg="#33363e", fg="#c8cdd6", relief="flat",
                  activebackground="#3d4048").pack(side="right", padx=(6, 0))
        tk.Button(bottom, text="Réinitialiser", command=self._reset,
                  bg="#33363e", fg="#c8cdd6", relief="flat",
                  activebackground="#3d4048").pack(side="right", padx=(6, 0))
        tk.Button(bottom, text="Appliquer", command=self._apply,
                  bg="#2e5d3a", fg="white", relief="flat",
                  activebackground="#3a7449").pack(side="right")

        # -- barre du haut : recherche + filtres ------------------------------
        top = tk.Frame(self, bg="#242830")
        top.pack(side="top", fill="x", padx=10, pady=(10, 4))
        tk.Label(top, text="Recherche :", bg="#242830",
                 fg="#c8cdd6").pack(side="left")
        e = tk.Entry(top, textvariable=self.search, width=24)
        e.pack(side="left", padx=(6, 16))
        tk.Label(top, text="Types :", bg="#242830",
                 fg="#c8cdd6").pack(side="left")
        for t in PICKER_TYPES:
            cb = tk.Checkbutton(top, text=TYPE_NAMES.get(t, str(t)),
                                variable=self.type_vars[t], bg="#242830",
                                fg="#c8cdd6", selectcolor="#1c1f26",
                                activebackground="#242830",
                                command=self.populate)
            cb.pack(side="left", padx=3)

        # -- arbre dépliant ----------------------------------------------------
        style = ttk.Style(self)
        try:
            # PIÈGE Windows : le thème natif "vista" IGNORE les couleurs de
            # fond du Treeview (champ blanc) mais applique la couleur du texte
            # -> texte clair invisible sur blanc. Le thème "clam" respecte
            # toutes les couleurs : on l'utilise pour cette fenêtre.
            style.theme_use("clam")
        except Exception:
            pass
        try:
            style.configure("Picker.Treeview", background="#242830",
                            foreground="#c8cdd6", fieldbackground="#1e2128",
                            rowheight=22, borderwidth=0)
            style.configure("Picker.Treeview.Heading", background="#2c3038",
                            foreground="#9ecfa8", relief="flat")
            style.map("Picker.Treeview",
                     background=[("selected", "#32475d")],
                     foreground=[("selected", "#ffffff")])
            style.map("Picker.Treeview.Heading",
                     background=[("active", "#33363e")])
        except Exception:
            pass
        self.tree = ttk.Treeview(self, style="Picker.Treeview",
                                  columns=("value",), selectmode="none")
        self.tree.column("#0", width=470, stretch=True)
        self.tree.column("value", width=190, anchor="e")
        self.tree.heading("#0", text="Capteur (clic : cocher/décocher)")
        self.tree.heading("value", text="Valeur")
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", pady=4)
        self.tree.pack(side="top", fill="both", expand=True, padx=(10, 0), pady=4)
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<Double-1>", self._dblclick)
        self.tree.bind("<space>", self._keyspace)
        # nœuds parents avec au moins une lecture sélectionnée -> texte vert
        self.tree.tag_configure("has_sel", foreground="#9ecfa8")

        self.populate()

    # -- construction de l'arbre -----------------------------------------------

    def _type_ok(self, rtype):
        v = self.type_vars.get(rtype)
        return v is None or v.get()

    def _item_text(self, r, chk):
        """Texte d'une ligne lecture : case + type + libellé, et le nom
        personnalisé s'il existe (« CPU Entier → Temp CPU »)."""
        base = f"{chk}  {TYPE_NAMES.get(r['type'], '?'):<7} {r['label']}"
        name = self.names.get(id(r))
        return f"{base}   →  {name}" if name else base

    def populate(self):
        """Reconstruit l'arbre selon la recherche et les filtres de type.
        Les nœuds parents (matériel) sont dépliables ; un clic sur une
        lecture coche/décoche sa case ☑/☐ ; les nœuds avec au moins une
        lecture sélectionnée sont affichés en vert avec un compteur."""
        self.tree.delete(*self.tree.get_children())
        self.rid_of_item = {}
        q = self.search.get().strip().lower()
        for si in range(len(self.sensors)):
            sname = self.sensors[si][2]
            children = [r for r in self.readings
                        if r["sensor"] == si
                        and self._type_ok(r["type"])
                        and (not q or q in sname.lower()
                             or q in r["label"].lower())]
            if not children:
                continue
            n_sel = sum(1 for r in children if id(r) in self.selected)
            parent = self.tree.insert(
                "", "end",
                text=f"{sname}   ({n_sel}/{len(children)})" if n_sel else sname,
                open=(q != ""),
                tags=("has_sel",) if n_sel else ())
            for r in children:
                chk = self.CHK_ON if id(r) in self.selected else self.CHK_OFF
                item = self.tree.insert(
                    parent, "end", text=self._item_text(r, chk),
                    values=(f"{r['value']:.1f} {r['unit']}",))
                self.rid_of_item[item] = r
        self._update_count()

    # -- coche/décoche ---------------------------------------------------------

    def _toggle(self, item, r):
        if id(r) in self.selected:
            self.selected.discard(id(r))
            chk = self.CHK_OFF
        else:
            self.selected.add(id(r))
            chk = self.CHK_ON
        self.tree.item(item, text=self._item_text(r, chk))
        self._refresh_parent(item)
        self._update_count()

    def _refresh_parent(self, item):
        """Met à jour le nœud parent : compteur (n/m) et couleur verte
        dès qu'une de ses lectures est sélectionnée."""
        parent = self.tree.parent(item)
        if not parent:
            return
        kids = self.tree.get_children(parent)
        n_sel = sum(1 for k in kids
                    if id(self.rid_of_item.get(k)) in self.selected)
        # nom du matériel : avant le compteur éventuel
        name = self.tree.item(parent, "text").split("   (")[0]
        text = f"{name}   ({n_sel}/{len(kids)})" if n_sel else name
        self.tree.item(parent, text=text,
                       tags=("has_sel",) if n_sel else ())

    def _click(self, e):
        item = self.tree.identify("item", e.x, e.y)
        r = self.rid_of_item.get(item)
        if r is not None:
            self.last_item = item
            self._toggle(item, r)
            return "break"  # ne pas développer/réduire sur un clic lecture

    def _dblclick(self, e):
        """Double-clic sur une lecture : renommage direct.
        Tk délivre d'abord <Button-1> (qui bascule la case), puis
        <Double-1> : on restaure l'état de la case avant de renommer,
        sinon un simple double-clic désactivait le capteur."""
        item = self.tree.identify("item", e.x, e.y)
        r = self.rid_of_item.get(item)
        if r is not None:
            self.last_item = item
            self._toggle(item, r)      # annule le basculement du 1er clic
            self._rename()
            return "break"

    def _rename(self):
        """Renomme le dernier capteur cliqué (nom affiché dans l'overlay)."""
        r = self.rid_of_item.get(getattr(self, "last_item", None))
        if r is None:
            self.count_lbl.config(
                text="Cliquez d'abord sur une lecture dans l'arbre, puis Renommer…",
                fg="#e8c66a")
            return
        from tkinter import simpledialog
        cur = self.names.get(id(r), short_name(r["label"]))
        new = simpledialog.askstring(
            "Nom affiché",
            f"Nom affiché pour « {r['label']} » :",
            initialvalue=cur, parent=self)
        if new is None:
            return
        new = new.strip()
        if new:
            self.names[id(r)] = new
            self.count_lbl.config(
                text=f"« {new} » affiché pour {r['label']}", fg="#9ecfa8")
        else:
            self.names.pop(id(r), None)
            self.count_lbl.config(
                text=f"Nom par défaut restauré pour {r['label']}",
                fg="#9ecfa8")
        # met à jour la ligne dans l'arbre (suffixe « → nom »)
        item = getattr(self, "last_item", None)
        if item is not None and self.rid_of_item.get(item) is r:
            chk = self.CHK_ON if id(r) in self.selected else self.CHK_OFF
            self.tree.item(item, text=self._item_text(r, chk))

    def _keyspace(self, e):
        for item in self.tree.selection():
            r = self.rid_of_item.get(item)
            if r is not None:
                self._toggle(item, r)
        return "break"

    def _update_count(self):
        n = len(self.selected)
        self.count_lbl.config(
            text=f"{n} capteur{'s' if n > 1 else ''} sélectionné{'s' if n > 1 else ''}")

    def _reset(self):
        self.selected = set()
        self.populate()

    def _apply(self):
        if not self.selected:
            self.count_lbl.config(text="Aucun capteur sélectionné !",
                                  fg="#e87a6a")
            return
        specs = []
        for r in self.readings:
            if id(r) in self.selected:
                sname = self.sensors[r["sensor"]][2]
                specs.append({
                    "name": self.names.get(id(r))
                            or short_name(r["label"])
                            or TYPE_NAMES.get(r["type"], "?"),
                    "sensor": sname,
                    "reading": r["label"],
                    "type": r["type"],
                })
        self.overlay.set_sensors(specs)
        self._close()

    def _close(self):
        self.destroy()


# ----------------------------------------------------------------------------
# Affichage "fenêtre superposée" : fond semi-transparent, texte opaque,
# coins arrondis (UpdateLayeredWindow + GDI+, zéro dépendance).
# Repli automatique sur l'affichage tkinter classique en cas d'échec.
# ----------------------------------------------------------------------------

LAYERED = False         # badge natif ULW : non composé sur le PC de David
                        # (hook DWM probable : overlay NVIDIA/RTSS/Game Bar) ;
                        # False = badge tkinter + plateau arrondi (colorkey)
CORNER_RADIUS = 6       # rayon des coins arrondis (px)
LOG_PATH = os.path.join(app_dir(), "hwinfo_overlay.log")


_LOGGED = set()


def log_err(msg):
    """Journalise dans hwinfo_overlay.log ; chaque message unique n'est
    écrit qu'une fois (pas de spam une trace par seconde)."""
    key = msg.strip().splitlines()[-1] if msg.strip() else msg
    if key in _LOGGED:
        return
    _LOGGED.add(key)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def log_banner():
    import time
    log_err(f"=== hwinfo_overlay v{__version__} démarrage — "
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} "
            f"— LAYERED={LAYERED} — Python {sys.version.split()[0]} ===")


def _argb(hex_color, alpha=255):
    """'#9ecfa8' -> ARGB int (alpha 255 par défaut = opaque)."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (alpha << 24) | (r << 16) | (g << 8) | b


# --- constantes Win32 / GDI+ -------------------------------------------------
WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WM_NCHITTEST = 0x0084
WM_MOUSEWHEEL = 0x020A
WM_RBUTTONUP = 0x0205
WM_TIMER = 0x0113
WM_DESTROY = 0x0002
WM_EXITSIZEMOVE = 0x0232
HTCAPTION = 2
ULW_ALPHA = 2
AC_SRC_ALPHA = 1
DIB_RGB_COLORS = 0
BI_RGB = 0
SM_CXSCREEN, SM_CYSCREEN = 0, 1
PixelPARGB = 0xE200B          # GDI+ : 32 bits pré-multipliés (exigé par ULW)
UnitPixel = 2
SmoothingModeAntiAlias = 4
TextRenderingHintAntiAlias = 4
StringAlignmentFar = 2
StringFormatFlagsNoWrap = 0x00001000
CS_VREDRAW, CS_HREDRAW = 1, 2
IDC_ARROW = 32512
SW_SHOWNOACTIVATE = 4

T_HANDLE = ctypes.c_void_p
T_LPCWSTR = ctypes.c_wchar_p


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", T_HANDLE), ("hIcon", T_HANDLE),
                ("hCursor", T_HANDLE), ("hBackground", T_HANDLE),
                ("lpszMenuName", T_LPCWSTR), ("lpszClassName", T_LPCWSTR)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", ctypes.c_uint), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_uint),
                ("biSizeImage", ctypes.c_uint), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint),
                ("biClrImportant", ctypes.c_uint)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", ctypes.c_ubyte * 4)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte),
                ("AlphaFormat", ctypes.c_ubyte)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", ctypes.c_uint)]


class PointF(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float)]


class RectF(ctypes.Structure):
    _fields_ = [("x", ctypes.c_float), ("y", ctypes.c_float),
                ("w", ctypes.c_float), ("h", ctypes.c_float)]


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", T_HANDLE),
                ("SuppressBackgroundThread", ctypes.c_int),
                ("SuppressExternalCodecs", ctypes.c_int)]


class LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", ctypes.c_long), ("lfWidth", ctypes.c_long),
                ("lfEscapement", ctypes.c_long), ("lfOrientation", ctypes.c_long),
                ("lfWeight", ctypes.c_long), ("lfItalic", ctypes.c_ubyte),
                ("lfUnderline", ctypes.c_ubyte), ("lfStrikeOut", ctypes.c_ubyte),
                ("lfCharSet", ctypes.c_ubyte), ("lfOutPrecision", ctypes.c_ubyte),
                ("lfClipPrecision", ctypes.c_ubyte), ("lfQuality", ctypes.c_ubyte),
                ("lfPitchAndFamily", ctypes.c_ubyte),
                ("lfFaceName", ctypes.c_wchar * 32)]


class OverlayLayered:
    """Badge natif Windows : fond semi-transparent (molette/menus), texte et
    sparklines opaques, coins arrondis. Les fenêtres annexes (sélection des
    capteurs, transparence) restent en tkinter."""

    PAD = 8
    LINE_H = 20
    FONT_BIG_PX = 16      # hauteur police des valeurs
    FONT_SMALL_PX = 13    # hauteur police des libellés

    def __init__(self, tkroot):
        self.root = tkroot
        self.shmem = None
        self.picker = None
        self.rows = {}
        self._save_after = None
        self.cfg = load_cfg()
        if not isinstance(self.cfg.get("sensors"), list) \
                or not self.cfg["sensors"]:
            self.cfg["sensors"] = [dict(s) for s in DEFAULT_SENSORS]
        try:
            self.opacity = min(1.0, max(0.25,
                                float(self.cfg.get("opacity", OPACITY))))
        except (TypeError, ValueError):
            self.opacity = OPACITY

        self.user32 = ctypes.windll.user32
        self.gdi32 = ctypes.windll.gdi32
        self.k32 = ctypes.windll.kernel32
        self.gpp = ctypes.windll.gdiplus
        self.hwnd = None
        self.memdc = None
        self.dib = None
        self.bits = None
        self.bmp_w = self.bmp_h = 0
        self.token = None
        self.font_big = self.font_small = self.fmt_left = self.fmt_right = None
        self._wp = None
        self.menu = None

        self._prototypes()
        self._init_gdiplus()
        self._init_fonts()
        self._init_window()
        self.build_rows(self.cfg["sensors"])
        self.place_window()
        self.tick()
        self.user32.SetTimer(self.hwnd, 1, UPDATE_MS, None)
        self.menu = self._build_menu()

    # -- prototypes ctypes -----------------------------------------------------

    def _prototypes(self):
        u, g, gp = self.user32, self.gdi32, self.gpp
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DefWindowProcW.argtypes = [T_HANDLE, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_ssize_t]
        u.CreateWindowExW.restype = T_HANDLE
        # PIÈGE : CreateWindowExW prend 12 arguments, le dernier (lpParam)
        # est un pointeur brut et non un handle
        u.CreateWindowExW.argtypes = [ctypes.c_uint, T_LPCWSTR, T_LPCWSTR,
                                      ctypes.c_uint] + [ctypes.c_int] * 4 \
                                     + [T_HANDLE] * 3 + [ctypes.c_void_p]
        u.RegisterClassW.restype = ctypes.c_ushort
        u.RegisterClassW.argtypes = [ctypes.c_void_p]
        u.LoadCursorW.restype = T_HANDLE
        # PIÈGE : IDC_ARROW est un ORDINAL (MAKEINTRESOURCE), pas une chaîne
        u.LoadCursorW.argtypes = [T_HANDLE, ctypes.c_void_p]
        # PIÈGE : GetModuleHandleW est dans kernel32, PAS dans user32
        self.k32.GetModuleHandleW.restype = T_HANDLE
        self.k32.GetModuleHandleW.argtypes = [T_LPCWSTR]
        u.SetTimer.restype = ctypes.c_size_t
        u.SetTimer.argtypes = [T_HANDLE, ctypes.c_size_t, ctypes.c_uint,
                               T_HANDLE]
        u.UpdateLayeredWindow.restype = ctypes.c_int
        u.UpdateLayeredWindow.argtypes = [T_HANDLE, T_HANDLE, ctypes.c_void_p,
                                         ctypes.c_void_p, T_HANDLE,
                                         ctypes.c_void_p, ctypes.c_uint,
                                         ctypes.c_void_p, ctypes.c_uint]
        u.WindowFromPoint.restype = T_HANDLE
        u.WindowFromPoint.argtypes = [ctypes.c_void_p]   # POINT*
        u.SetLayeredWindowAttributes.restype = ctypes.c_int
        u.SetLayeredWindowAttributes.argtypes = [T_HANDLE, ctypes.c_uint,
                                                ctypes.c_ubyte, ctypes.c_uint]
        u.GetDC.restype = T_HANDLE
        u.GetDC.argtypes = [T_HANDLE]
        u.ReleaseDC.restype = ctypes.c_int
        u.ReleaseDC.argtypes = [T_HANDLE, T_HANDLE]
        g.GetPixel.restype = ctypes.c_uint
        g.GetPixel.argtypes = [T_HANDLE, ctypes.c_int, ctypes.c_int]
        g.CreateCompatibleDC.restype = T_HANDLE
        g.CreateCompatibleDC.argtypes = [T_HANDLE]
        g.CreateDIBSection.restype = T_HANDLE
        g.CreateDIBSection.argtypes = [T_HANDLE, ctypes.c_void_p, ctypes.c_uint,
                                      ctypes.POINTER(ctypes.c_void_p),
                                      T_HANDLE, ctypes.c_uint]
        g.SelectObject.restype = T_HANDLE
        g.SelectObject.argtypes = [T_HANDLE, T_HANDLE]
        g.DeleteObject.argtypes = [T_HANDLE]
        g.DeleteDC.argtypes = [T_HANDLE]
        # --- GDI+ (flat API) : prototypes explicites obligatoires, car
        # Python 3.13+ ne convertit plus implicitement les flottants
        # (GdipCreatePen1 attend une largeur REAL = float 32 bits) ---
        P = ctypes.c_void_p
        PP = ctypes.c_void_p   # params by byref() : accepte pointeur vers
                               # structure (GdiplusStartup) ou vers c_void_p
                               # (sorties) ; POINTER(c_void_p) est trop strict
        gp.GdiplusStartup.argtypes = [PP, PP, P]
        gp.GdiplusShutdown.argtypes = [PP]
        gp.GdipCreateStringFormat.argtypes = [ctypes.c_int, ctypes.c_ushort, PP]
        gp.GdipSetStringFormatFlags.argtypes = [P, ctypes.c_int]
        gp.GdipSetStringFormatAlign.argtypes = [P, ctypes.c_int]
        gp.GdipCreateFontFromLogfontW.argtypes = [T_HANDLE, P, PP]
        gp.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int,
                                                 ctypes.c_int, ctypes.c_int,
                                                 P, PP]
        gp.GdipGetImageGraphicsContext.argtypes = [P, PP]
        gp.GdipMeasureString.argtypes = [P, ctypes.c_wchar_p, ctypes.c_int,
                                         P, PP, P, PP, PP, PP]
        gp.GdipSetSmoothingMode.argtypes = [P, ctypes.c_int]
        gp.GdipSetTextRenderingHint.argtypes = [P, ctypes.c_int]
        gp.GdipCreateSolidFill.argtypes = [ctypes.c_uint, PP]
        gp.GdipFillRectangleI.argtypes = [P, P] + [ctypes.c_int] * 4
        gp.GdipFillPieI.argtypes = [P, P] + [ctypes.c_int] * 4 \
            + [ctypes.c_float, ctypes.c_float]
        gp.GdipDeleteBrush.argtypes = [P]
        gp.GdipCreatePen1.argtypes = [ctypes.c_uint, ctypes.c_float,
                                      ctypes.c_int, PP]
        gp.GdipDrawLinesI.argtypes = [P, P, P, ctypes.c_int]
        gp.GdipDeletePen.argtypes = [P]
        gp.GdipDrawString.argtypes = [P, ctypes.c_wchar_p, ctypes.c_int,
                                      P, PP, P, P]
        gp.GdipDeleteGraphics.argtypes = [P]
        gp.GdipDisposeImage.argtypes = [P]
        gp.GdipDeleteFont.argtypes = [P]
        gp.GdipDeleteStringFormat.argtypes = [P]

    # -- initialisation GDI+ / polices ------------------------------------------

    def _init_gdiplus(self):
        inp = GdiplusStartupInput()
        inp.GdiplusVersion = 1
        token = ctypes.c_void_p()
        if self.gpp.GdiplusStartup(ctypes.byref(token), ctypes.byref(inp),
                                   None) != 0:
            raise HwInfoError("GdiplusStartup a échoué")
        self.token = token

    def _init_fonts(self):
        screen = self.user32.GetDC(0)
        try:
            self.font_big = self._make_font(screen, self.FONT_BIG_PX)
            self.font_small = self._make_font(screen, self.FONT_SMALL_PX)
        finally:
            self.user32.ReleaseDC(0, screen)
        fmt = ctypes.c_void_p()
        self.gpp.GdipCreateStringFormat(0, 0, ctypes.byref(fmt))
        self.gpp.GdipSetStringFormatFlags(fmt, StringFormatFlagsNoWrap)
        self.fmt_left = fmt
        fmt2 = ctypes.c_void_p()
        self.gpp.GdipCreateStringFormat(0, 0, ctypes.byref(fmt2))
        self.gpp.GdipSetStringFormatFlags(fmt2, StringFormatFlagsNoWrap)
        # PIÈGE : la fonction flat API s'appelle GdipSetStringFormatAlign
        # (sans « ment »), pas GdipSetStringFormatAlignment
        self.gpp.GdipSetStringFormatAlign(fmt2, StringAlignmentFar)
        self.fmt_right = fmt2

    def _make_font(self, hdc, px):
        lf = LOGFONTW()
        lf.lfHeight = -px
        lf.lfQuality = 5  # CLEARTYPE_QUALITY
        lf.lfFaceName = "Segoe UI"
        font = ctypes.c_void_p()
        if self.gpp.GdipCreateFontFromLogfontW(hdc, ctypes.byref(lf),
                                              ctypes.byref(font)) != 0:
            raise HwInfoError("GdipCreateFontFromLogfontW a échoué")
        return font

    # -- fenêtre native ----------------------------------------------------------

    def _init_window(self):
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, T_HANDLE,
                                     ctypes.c_uint, ctypes.c_size_t,
                                     ctypes.c_ssize_t)
        self._wp = WNDPROC(self._proc)
        wc = WNDCLASSW()
        wc.style = CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = ctypes.cast(self._wp, ctypes.c_void_p)
        wc.hInstance = self.k32.GetModuleHandleW(None)
        wc.hCursor = self.user32.LoadCursorW(0, IDC_ARROW)
        wc.lpszClassName = "HWiNFOOverlayWnd"
        if not self.user32.RegisterClassW(ctypes.byref(wc)):
            raise HwInfoError("RegisterClassW a échoué")
        self.hwnd = self.user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            "HWiNFOOverlayWnd", "HWiNFO Overlay", WS_POPUP,
            0, 0, 200, 120, None, None, wc.hInstance, None)
        if not self.hwnd:
            raise HwInfoError("CreateWindowExW a échoué")

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_NCHITTEST:
                return HTCAPTION               # toute la zone = zone de drag
            if msg == WM_TIMER:
                self.tick()
                return 0
            if msg == WM_MOUSEWHEEL:
                d = ctypes.c_short(wparam >> 16).value
                self.set_bg_alpha(self.opacity + (0.05 if d > 0 else -0.05))
                return 0
            if msg == WM_RBUTTONUP:
                pt = POINT()
                self.user32.GetCursorPos(ctypes.byref(pt))
                self.root.after(0, lambda: self.menu.tk_popup(pt.x, pt.y))
                return 0
            if msg == WM_EXITSIZEMOVE:
                r = RECT()
                self.user32.GetWindowRect(hwnd, ctypes.byref(r))
                self.cfg["pos"] = [r.left, r.top]
                save_cfg(self.cfg)
                return 0
        except Exception:
            log_err("wndproc: " + traceback.format_exc())
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def place_window(self):
        w = self.bmp_w or 200
        h = self.bmp_h or 100
        sw = self.user32.GetSystemMetrics(SM_CXSCREEN)
        sh = self.user32.GetSystemMetrics(SM_CYSCREEN)
        pos = self.cfg.get("pos")
        if pos:
            x, y = pos
        else:
            m = 16
            x = {"top-left": m, "top-right": sw - w - m,
                 "bottom-left": m, "bottom-right": sw - w - m}[CORNER]
            y = {"top-left": m, "top-right": m,
                 "bottom-left": sh - h - m - 48,
                 "bottom-right": sh - h - m - 48}[CORNER]
        self.user32.MoveWindow(self.hwnd, x, y, w, h, True)
        self.user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        # TOPMOST explicite : le style seul à la création ne suffit pas
        # toujours (HWND_TOPMOST=-1 ; NOMOVE|NOSIZE|SHOWWINDOW)
        self.user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0,
                                 0x0003 | 0x0040)

    # -- bitmap ------------------------------------------------------------------

    def _alloc(self, w, h):
        if self.dib is not None:
            self.gdi32.SelectObject(self.memdc, None)
            self.gdi32.DeleteObject(self.dib)
            self.dib = None
        if self.memdc is None:
            self.memdc = self.gdi32.CreateCompatibleDC(None)
        bmi = BITMAPINFO()
        hdr = bmi.bmiHeader
        hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        hdr.biWidth, hdr.biHeight = w, -h   # top-down
        hdr.biPlanes, hdr.biBitCount = 1, 32
        hdr.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        self.dib = self.gdi32.CreateDIBSection(self.memdc, ctypes.byref(bmi),
                                               DIB_RGB_COLORS,
                                               ctypes.byref(bits), None, 0)
        if not self.dib or not bits:
            raise HwInfoError("CreateDIBSection a échoué")
        self.gdi32.SelectObject(self.memdc, self.dib)
        self.bits = bits
        self.bmp_w, self.bmp_h = w, h

    def _measure(self, text, font, fmt):
        """Largeur du texte en pixels (GdipMeasureString sur un scratch)."""
        if self.bits is None:
            self._alloc(200, 80)
        bmp = ctypes.c_void_p()
        self.gpp.GdipCreateBitmapFromScan0(self.bmp_w, self.bmp_h,
                                          4 * self.bmp_w, PixelPARGB,
                                          self.bits, ctypes.byref(bmp))
        g = ctypes.c_void_p()
        self.gpp.GdipGetImageGraphicsContext(bmp, ctypes.byref(g))
        layout = RectF(0.0, 0.0, 2000.0, 100.0)
        bound = RectF()
        n, m = ctypes.c_int(), ctypes.c_int()
        self.gpp.GdipMeasureString(g, text, -1, font, ctypes.byref(layout),
                                   fmt, ctypes.byref(bound),
                                   ctypes.byref(n), ctypes.byref(m))
        self.gpp.GdipDeleteGraphics(g)
        self.gpp.GdipDisposeImage(bmp)
        return bound.w

    # -- lignes / sélection (interface partagée avec la fenêtre de choix) ------

    def build_rows(self, specs):
        name_w = max(6, min(20, max((len(s["name"]) for s in specs),
                                    default=6))) * 7
        val_w = 0
        for s in specs:
            sample = "9999 RPM" if s["type"] == 3 else \
                     ("999 °C" if s["type"] == 1 else "888.8 XX")
            val_w = max(val_w, self._measure(sample, self.font_big,
                                             self.fmt_right))
        self.lay = {"x0": self.PAD, "nameX": self.PAD,
                    "nameW": name_w, "sparkX": self.PAD + name_w + 4,
                    "sparkW": GRAPH_WIDTH, "sparkH": GRAPH_HEIGHT,
                    "valX": self.PAD + name_w + 8 + GRAPH_WIDTH + 4,
                    "valW": int(val_w) + 6}
        w = self.lay["valX"] + self.lay["valW"] + self.PAD
        h = self.PAD * 2 + len(specs) * self.LINE_H
        # déduplication des noms (rows indexé par nom) : homonymes suffixés
        keys, seen = [], {}
        for s in specs:
            base = s["name"]
            key, i = base, 2
            while key in seen:
                key = f"{base} ({i})"
                i += 1
            seen[key] = True
            keys.append(key)
        self.rows = {key: (spec, deque(maxlen=GRAPH_SECONDS), "--",
                           FG_DIM) for key, spec in zip(keys, specs)}
        self._alloc(w, h)
        r = RECT()
        self.user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        self.user32.MoveWindow(self.hwnd, r.left, r.top, w, h, False)
        self.render()

    def set_sensors(self, specs):
        self.cfg["sensors"] = specs
        save_cfg(self.cfg)
        self.build_rows(specs)

    def reset_sensors(self):
        self.set_sensors([dict(s) for s in DEFAULT_SENSORS])

    # -- opacité du fond -----------------------------------------------------------

    def set_bg_alpha(self, a):
        self.opacity = max(0.25, min(1.0, a))
        self.cfg["opacity"] = round(self.opacity, 2)
        if self._save_after is not None:
            self.root.after_cancel(self._save_after)
        self._save_after = self.root.after(500, lambda: save_cfg(self.cfg))
        self.render()

    def open_opacity(self):
        w = tk.Toplevel(self.root)
        w.title("Transparence du fond")
        w.configure(bg="#242830")
        w.transient(self.root)
        w.grab_set()
        w.resizable(False, False)
        lbl = tk.Label(w, text=f"{int(self.opacity * 100)} %",
                       font=("Segoe UI", 11), bg="#242830", fg="#c8cdd6")
        lbl.pack(pady=(14, 2))

        def on_move(v):
            self.set_bg_alpha(float(v))
            lbl.config(text=f"{int(self.opacity * 100)} %")

        s = ttk.Scale(w, from_=0.25, to=1.0, value=self.opacity,
                      command=on_move)
        s.pack(fill="x", padx=16, pady=4)
        tk.Button(w, text="Fermer", command=w.destroy, bg="#33363e",
                  fg="#c8cdd6", relief="flat",
                  activebackground="#3d4048").pack(pady=(8, 12))

    # -- menu / fenêtre de sélection ----------------------------------------------

    def _build_menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="Choisir les capteurs…", command=self.open_picker)
        m.add_command(label="Capteurs par défaut", command=self.reset_sensors)
        m.add_command(label="Transparence…", command=self.open_opacity)
        m.add_separator()
        m.add_command(label="Quitter", command=self.quit)
        return m

    def open_picker(self):
        if self.picker is not None and self.picker.winfo_exists():
            self.picker.lift()
            return
        try:
            if self.shmem is None:
                self.shmem = HwInfoSharedMem()
            sensors, readings = self.shmem.read_all()
        except HwInfoError as err:
            box = tk.Toplevel(self.root)
            tk.Label(box, text=str(err), fg="#e87a6a", padx=16, pady=12).pack()
            tk.Button(box, text="OK", command=box.destroy).pack(pady=8)
            box.attributes("-topmost", True)
            return
        self.picker = SensorPicker(self, sensors, readings)

    # -- rendu --------------------------------------------------------------------

    def tick(self):
        try:
            if self.shmem is None:
                self.shmem = HwInfoSharedMem()
            sensors, readings = self.shmem.read_all()
            for name, (spec, hist, text, color) in self.rows.items():
                r = resolve(sensors, readings, spec)
                if r is None:
                    self.rows[name] = (spec, hist, "n/a", FG_DIM)
                    continue
                val, unit, _ = r
                hist.append(val)
                if spec["type"] == 1:
                    t, c = f"{val:.0f} {unit or '°C'}", self.temp_color(val)
                elif spec["type"] == 3:
                    t, c = f"{val:.0f} {unit or 'RPM'}", FAN_COLOR
                else:
                    t, c = f"{val:.1f} {unit}", FG_DIM
                self.rows[name] = (spec, hist, t, c)
        except HwInfoError as err:
            for name, (spec, hist, _, _) in self.rows.items():
                self.rows[name] = (spec, hist, "--", "#e87a6a")
            try:
                if self.shmem:
                    self.shmem.close()
            except Exception:
                pass
            self.shmem = None
        except Exception:
            log_err("tick: " + traceback.format_exc())
        self.render()

    def temp_color(self, c):
        for limit, color in TEMP_COLORS:
            if c <= limit:
                return color
        return TEMP_COLORS[-1][1]

    def render(self):
        if self.bits is None or not self.hwnd:
            return
        gp = self.gpp
        w, h = self.bmp_w, self.bmp_h
        ctypes.memset(self.bits.value, 0, w * h * 4)  # tout transparent
        bmp = ctypes.c_void_p()
        gp.GdipCreateBitmapFromScan0(w, h, 4 * w, PixelPARGB, self.bits,
                                     ctypes.byref(bmp))
        g = ctypes.c_void_p()
        gp.GdipGetImageGraphicsContext(bmp, ctypes.byref(g))
        gp.GdipSetSmoothingMode(g, SmoothingModeAntiAlias)
        gp.GdipSetTextRenderingHint(g, TextRenderingHintAntiAlias)

        # fond : rectangle arrondi, alpha réglable
        bg = ctypes.c_void_p()
        gp.GdipCreateSolidFill(_argb(BG, int(self.opacity * 255)),
                               ctypes.byref(bg))
        r = CORNER_RADIUS
        gp.GdipFillRectangleI(g, bg, r, 0, w - 2 * r, h)
        gp.GdipFillRectangleI(g, bg, 0, r, w, h - 2 * r)
        gp.GdipFillPieI(g, bg, 0, 0, 2 * r, 2 * r, 180, 90)
        gp.GdipFillPieI(g, bg, w - 2 * r, 0, 2 * r, 2 * r, 270, 90)
        gp.GdipFillPieI(g, bg, 0, h - 2 * r, 2 * r, 2 * r, 90, 90)
        gp.GdipFillPieI(g, bg, w - 2 * r, h - 2 * r, 2 * r, 2 * r, 0, 90)
        gp.GdipDeleteBrush(bg)

        lay = self.lay
        y = self.PAD
        for name, (spec, hist, text, color) in self.rows.items():
            # libellé (petite police, gauche, opaque)
            b = ctypes.c_void_p()
            gp.GdipCreateSolidFill(_argb(FG_DIM), ctypes.byref(b))
            rect = RectF(float(lay["nameX"]), float(y),
                         float(lay["nameW"]), float(self.LINE_H))
            gp.GdipDrawString(g, name, -1, self.font_small,
                             ctypes.byref(rect), self.fmt_left, b)
            gp.GdipDeleteBrush(b)
            # sparkline
            pts = self._spark_points(hist, lay, y)
            if pts is not None:
                pen = ctypes.c_void_p()
                gp.GdipCreatePen1(_argb(color), 2.0, UnitPixel,
                                  ctypes.byref(pen))
                gp.GdipDrawLinesI(g, pen, ctypes.cast(pts, ctypes.c_void_p),
                                  len(hist))
                gp.GdipDeletePen(pen)
            # valeur (grande police, droite, opaque)
            b2 = ctypes.c_void_p()
            gp.GdipCreateSolidFill(_argb(color), ctypes.byref(b2))
            vr = RectF(float(lay["valX"]), float(y),
                       float(lay["valW"]), float(self.LINE_H))
            gp.GdipDrawString(g, text, -1, self.font_big,
                              ctypes.byref(vr), self.fmt_right, b2)
            gp.GdipDeleteBrush(b2)
            y += self.LINE_H

        gp.GdipDeleteGraphics(g)
        gp.GdipDisposeImage(bmp)

        size = POINT(w, h)
        blend = BLENDFUNCTION(0, 0, 255, AC_SRC_ALPHA)
        self.user32.UpdateLayeredWindow(self.hwnd, None, None,
                                        ctypes.byref(size), self.memdc,
                                        None, 0, ctypes.byref(blend),
                                        ULW_ALPHA)
    def _spark_points(self, hist, lay, y):
        vals = list(hist)
        if len(vals) < 2:
            return None
        if vals[0] == "--":
            return None
        try:
            nums = [float(v) for v in vals]
        except (TypeError, ValueError):
            return None
        spec_type = None
        for s, h, t, c in self.rows.values():
            if h is hist:
                spec_type = s["type"]
                break
        if spec_type == 1:
            center = sum(nums) / len(nums)
            lo, hi = center - GRAPH_RANGE / 2, center + GRAPH_RANGE / 2
        else:
            lo, hi = min(nums), max(nums)
            span = (hi - lo) or 10.0
            lo, hi = lo - span * 0.1, hi + span * 0.1
        span = (hi - lo) or 1.0
        n = len(nums)
        x0, x1 = lay["sparkX"], lay["sparkX"] + lay["sparkW"]
        y_mid = y + (self.LINE_H - lay["sparkH"]) / 2
        y0, y1 = y_mid, y_mid + lay["sparkH"]
        arr = (POINT * n)()
        for i, v in enumerate(nums):
            arr[i].x = int(x0 + (x1 - x0 - 2) * i / (n - 1)) + 1
            f = max(0.0, min(1.0, (v - lo) / span))
            arr[i].y = int(y1 - 1 - (y1 - y0 - 2) * f)
        return arr

    # -- fermeture -----------------------------------------------------------------

    def quit(self):
        try:
            self.user32.KillTimer(self.hwnd, 1)
            self.user32.DestroyWindow(self.hwnd)
        except Exception:
            pass
        try:
            if self.shmem:
                self.shmem.close()
        except Exception:
            pass
        try:
            self.gpp.GdipDeleteFont(self.font_big)
            self.gpp.GdipDeleteFont(self.font_small)
            self.gpp.GdipDeleteStringFormat(self.fmt_left)
            self.gpp.GdipDeleteStringFormat(self.fmt_right)
            self.gpp.GdiplusShutdown(ctypes.byref(self.token))
        except Exception:
            pass
        try:
            if self.dib:
                self.gdi32.DeleteObject(self.dib)
            if self.memdc:
                self.gdi32.DeleteDC(self.memdc)
        except Exception:
            pass
        self.root.destroy()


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
    log_banner()
    try:  # rendu net en haute résolution (Windows 10/11)
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    if LAYERED and sys.platform == "win32" and hasattr(ctypes, "windll"):
        try:
            tkroot = tk.Tk()
            tkroot.withdraw()          # la fenêtre overlay est native ; tk
            OverlayLayered(tkroot)      # ne sert que pour les menus/fenêtres
            tkroot.mainloop()
            return
        except Exception:
            log_err("affichage superposé impossible, repli tkinter :\n"
                     + traceback.format_exc())
    root = tk.Tk()
    Overlay(root)
    root.mainloop()


if __name__ == "__main__":
    main()
