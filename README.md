# hwinfo-overlay

**Petit overlay Windows discret affichant les températures CPU/GPU et la vitesse des ventilateurs, avec mini-graphe d'évolution (sparkline).** Fonctionne avec HWiNFO (gratuit ou Pro) et son API Shared Memory.

![Aperçu de l'overlay](overlay.png)

![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6) ![Python 3.8+](https://img.shields.io/badge/Python-3.8%2B-3776AB) ![Zero dependency](https://img.shields.io/badge/dependencies-zero-success) ![License MIT](https://img.shields.io/badge/licence-MIT-green)

[English below](#english)

## FR — Présentation

Un badge sombre, sans bordure, épinglé en permanence au premier plan dans un coin de l'écran (déplaçable à la souris, position mémorisée) :

- Températures **CPU** et **GPU** avec code couleur (vert → orange → rouge selon seuils)
- Vitesse des **ventilateurs** CPU et GPU
- **Sparkline** : une ligne d'évolution sur les 60 dernières secondes pour chaque capteur
- Transparence, opacité et coin de départ réglables
- Aucune dépendance : Python standard uniquement (`tkinter` + `ctypes`)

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
- **Quitter** : Échap ou clic droit → Quitter
- Si HWiNFO n'est pas lancé, l'overlay affiche `--` et se reconnecte automatiquement

## Configuration

Tout est en tête du fichier, section `Configuration` :

| Constante | Rôle | Défaut |
|---|---|---|
| `SENSORS` | capteurs affichés (regex sur le nom du capteur et le libellé) | CPU, GPU, Fan CPU, Fan GPU |
| `UPDATE_MS` | période de rafraîchissement | 1000 ms |
| `TEMP_COLORS` | seuils de couleur des températures | 60 / 80 °C |
| `GRAPH_SECONDS` | fenêtre de la sparkline | 60 s |
| `CORNER` | coin de départ | `bottom-right` |
| `OPACITY` | opacité de la fenêtre | 0.92 |

Pour ajouter un capteur (charge, fréquence, puissance...), lancez d'abord `--list` pour repérer son nom, puis ajoutez une entrée dans `SENSORS`. Types : TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7.

## Exécutable autonome (sans Python installé)

```bat
pip install pyinstaller
pyinstaller --onefile --noconsole hwinfo_overlay.py
```

Le `.exe` dans `dist\` fonctionne tel quel, Windows 10 comme Windows 11. Pour le lancer au démarrage : `Win+R` → `shell:startup` → coller un raccourci.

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

### Usage

```bat
python hwinfo_overlay.py --list     :: list all available sensors (exact names)
python hwinfo_overlay.py            :: run the overlay
```

Drag the window anywhere (position is saved), press Esc or right-click → Quit to close. If HWiNFO is not running, the overlay shows `--` and reconnects automatically.

Every setting (sensors, colors, refresh rate, sparkline window, corner, opacity) is a constant at the top of the file. Sensor types: TEMP=1, VOLT=2, FAN=3, CURRENT=4, POWER=5, CLOCK=6, USAGE=7.

### Standalone executable

```bat
pip install pyinstaller
pyinstaller --onefile --noconsole hwinfo_overlay.py
```

The resulting `.exe` runs as-is on Windows 10 and 11. Drop a shortcut into `shell:startup` to launch at logon.

### License

MIT — see [LICENSE](LICENSE).
HWiNFO is a product of Martin Malíč (REALiX); this project is independent and unaffiliated.
