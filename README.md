# hwinfo-overlay

**Petit overlay Windows discret affichant les températures CPU/GPU et la vitesse des ventilateurs, avec mini-graphe d'évolution (sparkline).** Fonctionne avec HWiNFO (gratuit ou Pro) et son API Shared Memory.

![Aperçu de l'overlay](overlay.png)

📥 **Téléchargement** : l'exécutable prêt à l'emploi (aucun Python requis) est disponible sur la page des [Releases](https://github.com/dalbertini/hwinfo-overlay/releases/latest) — voir `hwinfo_overlay.exe` dans les assets.

> ⚠️ **Antivirus** : l'exécutable n'est pas signé. SmartScreen peut afficher « Windows a protégé votre ordinateur » (*Informations complémentaires* → *Exécuter quand même*), et certains antivirus peuvent le signaler (faux positif connu des exécutables PyInstaller non signés). Vérifiez l'empreinte SHA256 affichée dans les assets de la release, puis ajoutez le fichier aux exclusions si nécessaire.

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6) ![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-3776AB) ![Zero dependency](https://img.shields.io/badge/dependencies-zero-success) ![License MIT](https://img.shields.io/badge/licence-MIT-green)

[English below](#english)

## FR — Présentation

Un badge sombre, sans bordure, aux coins arrondis, épinglé en permanence au premier plan dans un coin de l'écran (déplaçable à la souris, position mémorisée) :

- Températures **CPU** et **GPU** avec code couleur (vert → orange → rouge selon seuils)
- Vitesse des **ventilateurs** CPU et GPU
- **Sparkline** : une ligne d'évolution sur les 60 dernières secondes pour chaque capteur
- **Sélection des capteurs** par simple clic dans un arbre (plus besoin d'éditer des regex)
- **Transparence réglable** : molette sur le badge ou curseur (clic droit → Transparence…)
- Aucune dépendance : Python standard uniquement (tkinter + ctypes)

## Prérequis

1. [HWiNFO](https://www.hwinfo.com/) (gratuit ou Pro) installé et lancé
2. Dans HWiNFO : onglet *Sensors* → *Settings* → cocher **"Shared Memory Support"** (support mémoire partagée), puis relancer le monitoring
3. Python 3.8+ pour Windows

> **Note** : HWiNFO gratuit limite l'accès à la mémoire partagée à 12 h par session ; la licence Pro est illimitée.

## Utilisation

```bat
python hwinfo_overlay.py --list     :: liste tous les capteurs disponibles (noms exacts)
python hwinfo_overlay.py            :: lance l'overlay
```

- **Déplacer** : glisser la fenêtre à la souris (position sauvegardée dans `hwinfo_overlay.json`)
- **Choisir les capteurs** : clic droit → *Choisir les capteurs…* (arbre avec recherche et filtres par type)
- **Renommer un capteur** : double-clic dans l'arbre (nom libre, mémorisé ; les doublons reçoivent un suffixe automatique)
- **Régler la transparence** : molette sur le badge (après un clic dessus), ou clic droit → *Transparence…*
- **Exporter / importer la config** : clic droit → *Exporter la config…* / *Importer une config…* (JSON portable : capteurs, noms, transparence, position — pratique en changeant de machine ou de version de l'exe)
- **À propos** : clic droit → *À propos…* (version, licence, lien GitHub)
- **Démarrage automatique** : clic droit → *Démarrage automatique* (clé registre utilisateur, sans droits admin)
- **Quitter** : Échap ou clic droit → Quitter
- Si HWiNFO n'est pas lancé, l'overlay affiche `--` et se reconnecte automatiquement

![Sélection des capteurs](picker.png)

## Configuration

La sélection des capteurs et la transparence se règlent **directement dans l'interface** (clic droit) et sont mémorisées dans `hwinfo_overlay.json`. En tête du fichier restent les constantes de style :

| Constante | Rôle | Défaut |
|---|---|---|
| `UPDATE_MS` | période de rafraîchissement | 1000 ms |
| `TEMP_COLORS` | seuils de couleur des températures | 60 / 80 °C |
| `GRAPH_SECONDS` | fenêtre de la sparkline | 60 s |
| `CORNER` | coin de départ | `bottom-right` |
| `CORNER_RADIUS` | rayon des coins arrondis | 6 px |
| `OPACITY` | opacité par défaut | 0.92 |

Types de capteurs : TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7.

## Exécutable autonome (sans Python installé)

```bat
pip install pyinstaller
pyinstaller --onefile --noconsole hwinfo_overlay.py
```

**Le `.exe` fonctionne tel quel**, Windows 10 comme Windows 11 — aucun Python requis. Pour le lancer au démarrage de Windows, activez simplement *Démarrage automatique* dans le menu clic droit de l'overlay.

## Crédits

Développé par **David Albertini** avec l'aide de [Vibe](https://vibe.ai), l'agent IA de [Mistral AI](https://mistral.ai) — le programme a été conçu, écrit et débogué en collaboration homme-machine.

Capteurs fournis par [HWiNFO](https://www.hwinfo.com) (logiciel tiers, non affilié).

## Compatibilité

Windows 10 Pro et Windows 11 Pro. Le programme ne lit que la mémoire partagée de HWiNFO (API `Global\HWiNFO_SENS_SM2`), aucune injection ni driver : très léger (~0 % CPU).

## Licence

MIT — voir [LICENSE](LICENSE).
HWiNFO est un produit de Martin Malíč (REALiX) ; ce projet est indépendant et non affilié.

---

## English

**A small, discreet Windows overlay showing CPU/GPU temperatures and fan speeds, with an evolution sparkline.** Works with HWiNFO's Shared Memory API.

### Setup

1. Install and run [HWiNFO](https://www.hwinfo.com/) (Free or Pro)
2. In HWiNFO: *Sensors* tab → *Settings* → enable **"Shared Memory Support"**, restart monitoring
3. Python 3.8+ for Windows

📥 **Download**: the ready-to-run executable (no Python required) is available on the [Releases](https://github.com/dalbertini/hwinfo-overlay/releases/latest) page — see `hwinfo_overlay.exe` in the assets.

> ⚠️ **Antivirus**: the executable is unsigned. SmartScreen may show "Windows protected your PC" (*More info* → *Run anyway*), and some antivirus tools may flag it (a known false positive for unsigned PyInstaller executables). Check the SHA256 fingerprint listed in the release assets, then add the file to your antivirus exclusions if needed.

### Usage

```bat
python hwinfo_overlay.py --list     :: list all available sensors (exact names)
python hwinfo_overlay.py            :: run the overlay
```

- **Move**: drag the window anywhere (position is saved)
- **Pick sensors**: right-click → *Choisir les capteurs…* (searchable tree, type filters)
- **Rename a sensor**: double-click it in the tree (custom name, remembered; duplicates get an automatic suffix)
- **Adjust transparency**: mouse wheel over the badge (click it first), or right-click → *Transparence…*
- **Export / import settings**: right-click → *Exporter la config…* / *Importer une config…* (portable JSON: sensors, names, transparency, position — handy when switching machines or exe versions)
- **About**: right-click → *À propos…* (version, license, GitHub link)
- **Auto-start**: right-click → *Démarrage automatique* (per-user registry key, no admin rights needed)
- **Quit**: Esc or right-click → Quit
- If HWiNFO is not running, the overlay shows `--` and reconnects automatically

![Sensor picker](picker.png)

Sensor selection and transparency are configured **in the UI** and remembered in `hwinfo_overlay.json`. Remaining constants (refresh rate, color thresholds, sparkline window, corner, radius, default opacity) sit at the top of the file. Sensor types: TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7.

### Standalone executable

```bat
pip install pyinstaller
pyinstaller --onefile --noconsole hwinfo_overlay.py
```

The resulting `.exe` runs as-is on Windows 10 and 11. To launch it at logon, simply enable *Démarrage automatique* in the overlay's right-click menu.

### Credits

Developed by **David Albertini** with the help of [Vibe](https://vibe.ai), the AI agent by [Mistral AI](https://mistral.ai) — the program was designed, written and debugged as a human-machine collaboration.

Sensors provided by [HWiNFO](https://www.hwinfo.com) (third-party software, unaffiliated).

### License

MIT — see [LICENSE](LICENSE).
HWiNFO is a product of Martin Malíč (REALiX); this project is independent and unaffiliated.
