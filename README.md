# Carnet de vie : POC sur un VAE

Suivi d'un véhicule léger avec un téléphone : interventions (dictée, photos avant/après, pièces changées),
trajets, chocs, usure estimée, modèle dynamique, recherche de trames CAN, journal infalsifiable.

## 1. Essayer (mode démonstration)
1. Sur GitHub, créez un dépôt, puis **Add file > Upload files** et glissez tout le contenu de ce dossier.
2. Sur share.streamlit.io : **Create app**, choisissez le dépôt et `app.py`.
3. Entrez avec le code `demo`. Les données s'effacent au redémarrage.

## 2. Garder les données
1. Créez un **second dépôt GitHub, privé**, par exemple `carnet-donnees` (cochez « Add a README »).
2. GitHub > Settings > Developer settings > Fine-grained tokens : un jeton limité à **ce seul dépôt**,
   permission **Contents : Read and write**.
3. Dans Streamlit Cloud, **Settings > Secrets**, collez en adaptant (jamais dans GitHub) :

```toml
cle_journal = "une longue phrase au hasard, à ne jamais changer"
albert_cle = ""                     # facultatif : clé API Albert pour la dictée
adresse_app = "https://votre-app.streamlit.app"

[github]
depot = "votre-nom/carnet-donnees"
jeton = "github_pat_..."
branche = "main"

[personnes.Gabriel]
code = "un code long"
role = "utilisateur"

[personnes."Atelier du coin"]
code = "un autre code long"
role = "professionnel"
```
Conservez une copie de `cle_journal` : sans elle, le carnet ne peut plus être vérifié.

## 3. Enregistrer un trajet
Application **Sensor Logger** : activez *Location*, *Accelerometer* et *Gravity*. Fixez le téléphone
**fermement au cadre ou au guidon** (dans une poche, les chocs ne veulent rien dire). Exportez en zip CSV.

## 4. Adapter le véhicule
Modifiez `vehicules.json` : masses, capacité de batterie (Wh). `crr` (roulement) et `cda` (air) se mesurent
dans l'application, page Modèle > Caler sur un essai.

## Limites
- Durées d'usure de départ arbitraires ; elles deviennent fiables après un premier remplacement observé.
- L'accéléromètre d'un téléphone sature souvent vers 8 g et n'est pas étalonné : comparez un vélo à lui-même.
- Le journal prouve qui a déclaré quoi et quand, pas la qualité du travail.
- La recherche CAN teste les champs de 1 et 2 octets non signés, pas les champs de quelques bits.
- `exemples/` contient des données **fictives** (créées par `fabriquer_exemples.py`).

Tests : `python -m pytest test_poc.py`
