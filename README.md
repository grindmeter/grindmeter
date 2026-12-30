# Grindmeter

**English** · [Français](#français)

Grindmeter tracks your **Minecraft Java** playtime on Windows, in the background, whatever the launcher
(official, Modrinth, CurseForge, Prism, Lunar…). Singleplayer, multiplayer, queue and AFK time are
kept apart, with stats and a dashboard.

> NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.

![Stats page, demo data](docs/img/stats-en.png)

### Installation

1. Download `Grindmeter-setup.exe` from the [**Releases** page](https://github.com/grindmeter/grindmeter/releases/latest) and run it (no administrator rights needed: it installs into your
   Windows profile).
2. On first launch, a 3-step wizard lets you pick the language, check the instances found, import your
   history from old logs, and set the start-with-Windows option.
3. An icon appears in the notification area (the ^ arrow on the taskbar): the plain symbol = no game running,
   **green** dot = game tracked, **orange** = AFK, **grey** = paused, **red** = error. Click it to open the window.

**Windows will probably warn you** (“Windows protected your PC”): the installer is not signed, because a certificate is
expensive for a free project. You can compare its SHA-256 with `SHA256SUMS.txt` on the release page
(`Get-FileHash Grindmeter-setup.exe`), then choose *More info > Run anyway*. If Smart App Control is on, Windows blocks
unsigned apps altogether: please don't turn it off just for Grindmeter.

Requirements: Windows 10 or 11 (64-bit) and Microsoft's **WebView2** component (already included in
Windows 11 and most up-to-date Windows 10). Without it, tracking works but the window won't open: the
installer tells you where to download it.

### Using it

- **Home**: tracking on / paused, running games. “Off” stays off, even after a restart.
- **Stats**: playtime per day, server, world and instance; solo vs multiplayer; queue time.
- **Settings**: language, start with Windows, whether to count AFK (2 / 5 / 10 / 15 min threshold),
  automatic import, manually added instance folders, display names for servers and worlds.
- **What the app reads**: the full list of what Grindmeter looks at, and what it never looks at.

A game that is detected but whose folder can't be found (Lunar, unusual instances) is counted as
“Unknown instance”: a button lets you add its folder (the one containing `logs` and `saves`).

### Privacy

Everything stays on your PC. Grindmeter never reads the game's command line (where your token and
account ID live) or your account files, and never records your username or chat (even though they
appear in the game's logs). It sends no personal data, has no account and no
usage statistics. The only network requests are DNS lookups, the same ones the game makes: the address
of the Minecraft server you join; and, only while the game is connected to a server its log doesn't name
(Lunar, unknown instance), the addresses in your saved server list, until the right one is found (result
kept for an hour). It only reads the titles of Java programs' windows. Details in the **What the app
reads** tab.

Your data: settings in `%APPDATA%\Grindmeter`, history (with its backups, `backups` subfolder) and
technical log and the window's profile (`webview` subfolder, emptied on close and removed on uninstall)
in `%LOCALAPPDATA%\Grindmeter`. The technical log (`tracker.log`) masks anything that looks like
a token and replaces your user folder (which contains your Windows name) with `~`. Starting with Windows is
a “Grindmeter” value in your account's registry key `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
(can be turned off in Settings, removed on uninstall).

### Uninstalling

*Settings > Apps > Grindmeter > Uninstall*. The uninstaller asks whether to **keep** (default) or delete
your data, and removes its start-with-Windows entry.

### Coming from the old tracker (v0.1)

If you used “MC Playtime Tracker”, the wizard offers to **bring over its history** (a copy: the old version
is never modified). Quit the old tracker first: while it runs, Grindmeter counts nothing to avoid counting
everything twice.

### Contact

Grindmeter is made by **Vidar**, who is solely responsible for it. Contact: **grindmeter@proton.me**. Bugs and ideas are also
welcome in the repository's [Issues](https://github.com/grindmeter/grindmeter/issues).

### Development

[docs/DEVELOPPEMENT.md](docs/DEVELOPPEMENT.md) (in French): commands, tests, building the installer. Third-party
licenses are installed next to the app (`THIRD-PARTY-LICENSES.txt`).

### License

[GPL-3.0](LICENSE). Copyright © 2026 Vidar.

---

## Français

Grindmeter compte ton temps de jeu **Minecraft Java** sur Windows, en arrière-plan, quel que soit le
launcher (officiel, Modrinth, CurseForge, Prism, Lunar…). Solo, multijoueur, file d'attente, AFK :
tout est séparé, avec des stats et un tableau de bord.

> NOT AN OFFICIAL MINECRAFT PRODUCT. NOT APPROVED BY OR ASSOCIATED WITH MOJANG OR MICROSOFT.

![Page Stats, données de démo](docs/img/stats-fr.png)

### Installation

1. Télécharge `Grindmeter-setup.exe` depuis la [page **Releases**](https://github.com/grindmeter/grindmeter/releases/latest) et lance-le (pas besoin d'être administrateur : l'appli s'installe
   dans ton profil Windows).
2. Au premier lancement, un assistant en 3 étapes te propose de choisir la langue, de vérifier les
   instances trouvées, d'importer ton historique depuis les anciens logs et de régler le démarrage
   automatique.
3. Une icône apparaît dans la zone de notification (flèche ^ de la barre des tâches) : symbole seul = aucun
   jeu, pastille **verte** = jeu suivi, **orange** = AFK, **grise** = pause, **rouge** = erreur. Clic sur l'icône = fenêtre.

**Windows affichera sans doute un avertissement** (« Windows a protégé votre ordinateur ») : l'installeur n'est pas signé,
car un certificat coûte cher pour un projet gratuit. Tu peux comparer son SHA-256 à celui de `SHA256SUMS.txt`, sur la
page de la version (`Get-FileHash Grindmeter-setup.exe`), puis choisir *Informations complémentaires > Exécuter quand
même*. Si le Contrôle intelligent des applications est actif, Windows bloque toutes les applis non signées : ne le
désactive pas juste pour Grindmeter.

Prérequis : Windows 10 ou 11 (64 bits) et le composant Microsoft **WebView2** (déjà présent sur
Windows 11 et la plupart des Windows 10 à jour). Sans lui, le suivi fonctionne mais la fenêtre ne
s'ouvre pas : l'installeur t'indique où le télécharger.

### Utilisation

- **Accueil** : suivi activé / en pause, jeux en cours. « Off » reste Off, même après un redémarrage.
- **Stats** : temps de jeu par jour, serveur, monde, instance ; solo contre multi ; temps en file d'attente.
- **Réglages** : langue, démarrage avec Windows, compter ou non l'AFK (seuil 2 / 5 / 10 / 15 min),
  import automatique, dossiers d'instances ajoutés à la main, noms affichés des serveurs et des mondes.
- **Ce que l'appli lit** : la liste complète de ce que Grindmeter regarde, et de ce qu'il ne regarde jamais.

Un jeu détecté mais dont le dossier est introuvable (Lunar, instance exotique) est compté en
« Instance inconnue » : un bouton te laisse ajouter son dossier (celui qui contient `logs` et `saves`).

### Vie privée

Tout reste sur ton PC. Grindmeter ne lit jamais la ligne de commande du jeu (où se trouvent ton jeton
et ton identifiant), ni tes fichiers de compte, et n'enregistre jamais ton pseudo ni le chat (même s'ils
apparaissent dans les logs du jeu). Il n'envoie aucune donnée personnelle,
n'a ni compte ni statistiques d'usage. Les seules requêtes réseau sont des recherches DNS, les mêmes que
fait le jeu : l'adresse du serveur Minecraft rejoint ; et, seulement quand le jeu est connecté à un serveur
que son journal ne nomme pas (Lunar, instance inconnue), les adresses de ta liste de serveurs enregistrés,
jusqu'à trouver la bonne (résultat gardé une heure). Il ne lit le titre que des fenêtres des programmes
Java. Détail dans l'onglet **Ce que l'appli lit**.

Tes données : réglages dans `%APPDATA%\Grindmeter`, historique (avec ses sauvegardes, sous-dossier
`backups`), journal technique et profil de la fenêtre (sous-dossier `webview`, vidé à la fermeture et
supprimé à la désinstallation) dans `%LOCALAPPDATA%\Grindmeter`. Le journal technique (`tracker.log`) masque
tout ce qui ressemble à un jeton et remplace ton dossier utilisateur (qui contient ton nom Windows) par `~`.
Le démarrage avec Windows est une valeur « Grindmeter » dans la clé de registre de ton compte
`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (désactivable dans Réglages, retirée à la
désinstallation).

### Désinstallation

*Paramètres > Applications > Grindmeter > Désinstaller*. L'appli propose de **conserver** (par défaut)
ou de supprimer tes données, et retire son entrée de démarrage automatique.

### Depuis l'ancien tracker (v0.1)

Si tu utilisais « MC Playtime Tracker », l'assistant propose de **reprendre son historique** (copie : l'ancienne
version n'est jamais modifiée). Ferme l'ancien tracker avant : tant qu'il tourne, Grindmeter ne compte
rien pour éviter de tout compter en double.

### Contact

Grindmeter est réalisé par **Vidar**, seul responsable de l'appli. Contact : **grindmeter@proton.me**. Les bugs et les idées
sont aussi les bienvenus dans les [Issues](https://github.com/grindmeter/grindmeter/issues) du dépôt.

### Licence

[GPL-3.0](LICENSE). Copyright © 2026 Vidar.
