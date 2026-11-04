# TP6 IHM – Mini-moteur de fission multimodale

Moteur de fission multimodale (UPSSITECH, SRI 5A, IHM, [TP6](https://github.com/truillet/upssitech/blob/master/SRI/5A/IHM/TP/lab6_multimodalite.md)).
Il présente un document HTML sur trois médias, qui communiquent tous par le bus **Ivy** :

| Média | Réalisation |
|---|---|
| Écran | fenêtre tkinter, mise en forme selon les attributs (titre, gras, italique, souligné) |
| Voix | agent `ppilot5` (SSML, prosodie variable) |
| Plage braille | agent Processing `Braille_display` (10 cellules, simulée) |

## Prérequis

- Windows (`ppilot5` est un agent SAPI5)
- Python 3.10+ avec tkinter, puis `pip install ivy-python`
- [Processing](https://processing.org) pour lancer la plage braille
- [ppilot5](https://github.com/truillet/ivy/blob/master/agents/ppilot5_3.3.zip) : à dézipper dans `ppilot5_3.3/` à la racine du projet
- Un dossier `Braille_display/` contenant le sketch Processing (déjà fourni ici)

## Lancement

1. Ouvrir `Braille_display/Braille_display.pde` dans Processing et cliquer sur ▶.
2. Lancer le moteur :
   ```powershell
   python code.py              # lance aussi ppilot5.exe
   python code.py --no-ppilot  # ppilot5 déjà lancé à la main
   ```
3. Choisir le mode, cocher les médias voulus, puis cliquer sur **▶ Play**.

Le bus par défaut est `127.255.255.255:2010`, modifiable avec la variable d'environnement `IVY_BUS`.
Si rien ne communique, vérifier que le pare-feu autorise Python, Processing et ppilot5 (UDP 2010).

## Fonctionnement

1. **Analyse du HTML** : `DocParser` découpe le document en *blocs* (`h1`–`h3`, `p`, `li`). Chaque bloc garde ses segments stylés (`b`/`strong` → gras, `i`/`em` → italique, `u` → souligné).
2. **Lecture** : un bloc à la fois est diffusé sur les médias. Quand `ppilot5` répond `Answer=Finished`, le moteur passe au bloc suivant. Sans voix, il avance sur une minuterie.
3. **Commandes** : boutons Début / Play / Pause, plus des commandes sur le bus :
   - `Fission Command=play|pause|restart`
   - `Fission Mode=concurrent|synergique`

### Messages Ivy utilisés

| Direction | Message |
|---|---|
| moteur → voix | `ppilot5 SaySSML=<ssml>`, `ppilot5 Command=Stop\|Pause\|Resume\|Quit` |
| voix → moteur | `ppilot5 Answer=Finished` |
| moteur → braille | `Braille_display Text=<9 caractères max>` |

### Modes CARE

| | **Concurrent** (équivalence d'effet) | **Synergique** (complémentarité) |
|---|---|---|
| Écran | mis en forme : titres gros et bleus, gras rouge, italique | texte brut |
| Voix | prosodie : pauses, volume et débit selon l'attribut (titre plus fort et lent avec pauses avant et après, gras lent et très fort, italique plus aigu) | annonce orale des attributs : « titre de niveau 2 : … », « en gras : … » |
| Braille | texte du bloc | texte du bloc |
| Attributs portés par | les trois médias | la voix seule |

### Braille

Le texte du bloc est découpé en morceaux de 9 caractères (accents retirés, mots longs coupés) qui défilent sur la plage.
La synchronisation avec la voix est **approximative** : le défilement n'est pas piloté par la position réelle de la synthèse.

## Fichiers

- `code.py` : moteur (analyse HTML, SSML, braille, interface tkinter, bus Ivy)
- `Toulouse.html` : document d'exemple
- `Braille_display/` : agent Processing de plage braille (fourni avec le TP)
