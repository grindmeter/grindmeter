# Développement (CLI, commandes, tests)

Notes développeur de Grindmeter (ex « MC Playtime Tracker »). Le README utilisateur est à la racine.

> La CLI (`mctracker`, `mctime`) n'est livrée qu'en dev ; depuis les sources l'appli n'écrit jamais dans le registre.

Tracker de temps de jeu Minecraft Java pour Windows, indépendant du launcher
(officiel, Modrinth, CurseForge, Prism, Lunar…) : il détecte le **processus du jeu**.

## Installation (PowerShell)

```powershell
cd C:\chemin\vers\grindmeter
py -m venv .venv-win
.\.venv-win\Scripts\python -m pip install -e .[dev]
.\.venv-win\Scripts\mctracker install
```

`mctracker install` (une seule fois) active le démarrage avec Windows et lance le tracker
en arrière-plan, sans console : une icône apparaît dans la zone de notification.
Ensuite il démarre tout seul à chaque ouverture de session.

Icône : **gris** = le tracker tourne, aucun jeu ; **vert** = jeu suivi ; **orange** = jeu
suivi mais AFK ; **rouge** = erreur (détail dans l'info-bulle et dans le log). Pas d'icône =
le temps n'est pas compté.

## Commandes

| Commande | Rôle |
|---|---|
| `mctracker install` | active le démarrage auto et lance le tracker en arrière-plan |
| `mctracker autostart [on\|off\|status]` | démarrage avec Windows (config + registre ; aussi dans le menu de l'icône) |
| `mctracker tray` | suivi en arrière-plan avec icône (normalement lancé par Windows via pythonw) |
| `mctracker run [-v]` | suivi dans la console, sans icône (`-v` : log dans la console) ; refusé si le tray tourne |
| `mctracker sessions [-n 20] [-s]` | dernières sessions (`-s` : détail des segments) |
| `mctracker instances` | dossiers d'instances détectés (auto + manuels) |
| `mctracker scan` | Minecraft Java en cours |
| `mctracker scan --watch -v` | surveillance continue, avec coût CPU |
| `mctime [today\|week\|stats\|export]` | temps de jeu dans la console (`--include-afk`) |
| `mctime dashboard` | dashboard dans le navigateur (http://127.0.0.1:8765/) |
| `mctime --demo …`, `mctime dashboard --demo` | même chose sur une base de démo en mémoire (ta vraie base n'est pas ouverte) |
| `mctracker config [--init]` | emplacements ; `--init` crée `%APPDATA%\mc-tracker\config.toml` |

## Sécurité

La ligne de commande du jeu contient le jeton de connexion et l'identifiant du compte : l'appli ne la lit
**jamais** (ni `cmdline()`, ni `cwd()`), un test le garantit. Le journal interne masque tout ce qui ressemble à
un jeton. Voir [AUDIT-SECURITE.md](AUDIT-SECURITE.md).

## Développement (WSL)

```bash
python3 -m venv .venv-wsl && .venv-wsl/bin/pip install -e '.[dev]'
.venv-wsl/bin/pytest
```

## Construire l'installeur (Windows)

```powershell
.\.venv-win\Scripts\python -m pip install -e .[build]
.\.venv-win\Scripts\python packaging\build.py      # -> release\Grindmeter-setup.exe (Inno Setup 6 requis)
```

## Publier une version

1. Renseigner `PUBLISHER` et `CONTACT` dans `src/mctracker/brand.py`, et la version dans `pyproject.toml` et
   `src/mctracker/__init__.py`.
2. `python tools/public_snapshot.py <dossier vide>` : copie publiable, sans les notes internes ni l'historique git.
3. Sur le dépôt public, pousser un tag `v<version>` : `.github/workflows/release.yml` construit l'installeur, calcule
   son SHA-256 et crée une version **en brouillon**, à relire puis publier à la main.
