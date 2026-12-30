# Performance — base de 10 ans (≈ 50 000 sessions)

Outil : `tools/perf.py` (`gen` / `stats` / `import` / `mem`), toujours dans un dossier dédié
(`MCTRACKER_HOME` et APPDATA redirigés : la vraie base n'est jamais ouverte). Base générée : 50 000 sessions,
223 140 segments, 28 Mo, 30 serveurs, 6 instances, répartie sur 10 ans. Machine de dev (Windows natif, Python 3.14),
meilleur de 3 passes. Commandes :

```powershell
.\.venv-win\Scripts\python tools\perf.py gen    C:\Users\joueur\dev\perf-data
.\.venv-win\Scripts\python tools\perf.py stats  C:\Users\joueur\dev\perf-data
.\.venv-win\Scripts\python tools\perf.py import C:\Users\joueur\dev\perf-data 2000   # 2000 .log.gz fabriqués
.\.venv-win\Scripts\python tools\perf.py mem    C:\Users\joueur\dev\perf-data
```

## Résultats

| Mesure | Avant | Après | Gain |
|---|---|---|---|
| Stats, 30 jours (ouverture de l'onglet) | 1 868 ms | **344 ms** (409 ms au dernier passage) | ×5 |
| Stats, 365 jours | 2 325 ms | **479 ms** | ×5 |
| Stats, tout l'historique (10 ans) | 8 442 ms | **2 026 ms** (2,5 s au dernier passage) | ×4 |
| Stats, tout + filtre serveur | 1 966 ms | 1 172 ms | ×1,7 |
| Stats, tout + filtre instance | 3 074 ms | 1 050 ms | ×3 |
| Import : plan (2 000 fichiers de logs, 50 000 sessions en base) | 3 515 ms | 2 125 ms | ×1,7 |
| Import : **écriture** de 2 000 sessions | **18 822 ms** | **265 ms** | ×70 |
| Import : plan quand tout est déjà connu (démarrage du tray) | — | 141 ms | — |
| Mémoire du tray au repos, base de 50 000 sessions | 49 Mo | 47 Mo | = |
| Mémoire, pic après un Stats « tout l'historique » | 86 Mo | 148 Mo | **+62 Mo** (voir ci-dessous) |
| Mémoire après 4 Stats d'affilée | 95 Mo | 153 Mo | pas de fuite (+5 Mo / 4 passes, comme avant) |

*Mémoire « tray » = AppCore + suivi + base ; pystray et la fenêtre pywebview (WebView2, hors du processus Python) s'y ajoutent.*

## Causes et corrections

1. **Stats : l'historique entier était chargé en tranches Python à chaque ouverture**, même pour 30 jours, juste pour
   l'ordre des couleurs des serveurs, les lanceurs, le premier jour et la série. Pour une période bornée,
   `stats.history_summary` fait maintenant ces calculs en **agrégats SQL** (sommes par serveur / instance, jours joués par
   couples jour de début / jour de fin) ; équivalence vérifiée contre le calcul par tranches (`tests/test_history_summary.py`,
   y compris données aléatoires avec minuits, segments > 24 h, session ouverte, alias, filtres).
2. **Chargement des tranches** (`stats.load`) : pré-filtre par session avec un **nouvel index `sessions("end")`**
   (créé au démarrage de l'appli sur les bases existantes, sans changer la version du schéma : une base copiée reste lisible par la v0.1) ;
   construction directe des objets `Slice` (au lieu de `dataclasses.replace`, 330 000 appels) ; `Slice` avec `__slots__`.
3. **Période « tout »** : l'historique n'était chargé qu'une fois mais découpé **cinq fois** aux minuits, plus une fois aux heures :
   découpage unique (`split_days`) réutilisé, carte jour × heure remplie sans fabriquer de tranches (`_fill_hours`), minuit suivant mis en cache.
4. **Import, écriture** : pour *chaque* session à ajouter, le code parcourait *toutes* les sessions de la base en normalisant leur chemin
   à chaque fois (≈ 100 millions d'appels). Remplacé par un index de couverture par dossier (début trié + fin maximale cumulée,
   recherche dichotomique) : `importer._Coverage`, équivalence vérifiée contre la version brute.
5. **Import, plan** : normalisation des chemins des sessions une seule fois (et non une fois par dossier de jeu) ;
   `os.scandir` au lieu de `iterdir` + `stat` + `lstat` (taille, date et « lien symbolique ? » viennent de la liste du dossier).

## Ce qui reste (acceptable, à surveiller)

- **Stats « tout l'historique » : ~2 s** et un pic de mémoire d'environ 150 Mo (330 000 tranches vivantes pour le calcul).
  Le pic est plus haut qu'avant (86 Mo) : c'est le prix d'un calcul 4× plus rapide (découpage conservé au lieu d'être refait) ;
  il retombe en partie après le calcul. Pour 10 ans de jeu *intensif* (50 000 sessions = ~14 sessions par jour pendant 10 ans) :
  un vrai joueur en a plutôt 1 000 à 5 000, soit 10 à 50× moins. Piste si besoin : pré-agréger les jours clos dans une table
  `daily` (invalidée à l'import), ce qui ferait de « tout » une requête d'une dizaine de ms.
- **Import, plan initial** (2 s pour 2 000 fichiers) : coût de décompression + analyse des logs, linéaire, une seule fois ;
  les démarrages suivants coûtent ~140 ms.
- Les mesures sous WSL sont **non représentatives** (`/mnt/c` rend chaque `stat` ~2 ms) : toujours mesurer sous Windows natif.
