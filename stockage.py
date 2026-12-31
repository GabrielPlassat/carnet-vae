"""Où sont rangés le journal et les photos.
Deux possibilités, avec les mêmes fonctions :
- StockageLocal  : un dossier (essais ; effacé à chaque redémarrage de Streamlit Cloud)
- StockageGitHub : un dépôt GitHub PRIVÉ (à utiliser pour de vrai)
Un fichier déjà écrit n'est jamais remplacé."""
import base64
import os
import time

import requests


class DejaEcrit(Exception):
    """Le fichier existe déjà : quelqu'un a écrit juste avant."""


class StockageLocal:
    durable = False

    def __init__(self, dossier="donnees"):
        self.dossier = dossier

    def lister(self, prefixe):
        base = os.path.join(self.dossier, prefixe)
        out = []
        for racine, _, noms in os.walk(base):
            for n in noms:
                out.append(os.path.relpath(os.path.join(racine, n), self.dossier).replace(os.sep, "/"))
        return sorted(out)

    def lire(self, chemin):
        with open(os.path.join(self.dossier, chemin), "rb") as f:
            return f.read()

    def ecrire(self, chemin, contenu):
        p = os.path.join(self.dossier, chemin)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        try:
            with open(p, "xb") as f:
                f.write(contenu)
        except FileExistsError:
            raise DejaEcrit(chemin)


class StockageGitHub:
    durable = True

    def __init__(self, depot, jeton, branche="main", api="https://api.github.com"):
        self.base = f"{api}/repos/{depot}"
        self.branche = branche
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {jeton}",
                               "Accept": "application/vnd.github+json"})
        self._cache = {}   # empreinte git -> contenu (un contenu ne change jamais)
        self._arbre = {}

    def _charger_arbre(self):
        r = self.s.get(f"{self.base}/git/trees/{self.branche}",
                       params={"recursive": "1"}, timeout=20)
        if r.status_code == 409:          # dépôt encore vide
            self._arbre = {}
            return
        r.raise_for_status()
        rep = r.json()
        if rep.get("truncated"):
            raise RuntimeError("Dépôt trop gros : GitHub ne renvoie pas toute la liste des fichiers.")
        self._arbre = {e["path"]: e["sha"] for e in rep["tree"] if e["type"] == "blob"}

    def lister(self, prefixe):
        self._charger_arbre()
        return sorted(p for p in self._arbre if p.startswith(prefixe.rstrip("/") + "/"))

    def lire(self, chemin):
        if chemin not in self._arbre:
            self._charger_arbre()
        if chemin not in self._arbre:
            raise FileNotFoundError(chemin)
        sha = self._arbre[chemin]
        if sha not in self._cache:
            r = self.s.get(f"{self.base}/git/blobs/{sha}", timeout=30)
            r.raise_for_status()
            self._cache[sha] = base64.b64decode(r.json()["content"])
        return self._cache[sha]

    def ecrire(self, chemin, contenu):
        corps = {"message": f"carnet : {chemin}", "branch": self.branche,
                 "content": base64.b64encode(contenu).decode()}
        for essai in range(4):
            r = self.s.put(f"{self.base}/contents/{chemin}", json=corps, timeout=60)
            if r.status_code in (200, 201):
                self._arbre[chemin] = r.json()["content"]["sha"]
                return
            if r.status_code == 422:      # le fichier existe déjà
                raise DejaEcrit(chemin)
            if r.status_code == 409:      # deux écritures en même temps
                time.sleep(0.5 * (essai + 1))
                continue
            r.raise_for_status()
        raise RuntimeError("GitHub refuse l'écriture (conflits répétés). Réessayez.")
