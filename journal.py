"""Journal infalsifiable : chaque ligne contient l'empreinte de la précédente.
On ne modifie jamais une ligne : on en ajoute une autre qui la corrige."""
import hashlib
import hmac
import json
from datetime import datetime, timezone

import requests

from stockage import DejaEcrit

ZERO = "0" * 64


def empreinte(octets):
    return hashlib.sha256(octets).hexdigest()


def _canonique(ligne):
    d = {k: v for k, v in ligne.items() if k not in ("empreinte", "sceau")}
    return json.dumps(d, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


class Journal:
    def __init__(self, stockage, vehicule, cle):
        self.st, self.veh, self.cle = stockage, vehicule, cle.encode()

    def _sceau(self, emp):
        return hmac.new(self.cle, emp.encode(), hashlib.sha256).hexdigest()

    def lignes(self):
        return [json.loads(self.st.lire(p)) for p in self.st.lister(f"journal/{self.veh}")]

    def ajouter(self, type_, contenu, auteur, role, fichiers=()):
        """fichiers : liste de (usage, extension, octets)."""
        refs = []
        for usage, ext, octets in fichiers:
            e = empreinte(octets)
            chemin = f"fichiers/{self.veh}/{e}.{ext}"
            try:
                self.st.ecrire(chemin, octets)
            except DejaEcrit:
                pass                       # même contenu déjà rangé
            refs.append({"usage": usage, "chemin": chemin, "sha256": e})
        for _ in range(5):
            avant = self.lignes()
            ligne = {"numero": len(avant) + 1, "vehicule": self.veh, "type": type_,
                     "date_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "auteur": auteur, "role": role, "contenu": contenu, "fichiers": refs,
                     "precedente": avant[-1]["empreinte"] if avant else ZERO}
            ligne["empreinte"] = empreinte(_canonique(ligne))
            ligne["sceau"] = self._sceau(ligne["empreinte"])
            try:
                self.st.ecrire(f"journal/{self.veh}/{ligne['numero']:06d}.json",
                               json.dumps(ligne, ensure_ascii=False, indent=1).encode())
                return ligne
            except DejaEcrit:
                continue                   # quelqu'un vient d'écrire : on relit et on recommence
        raise RuntimeError("Écriture impossible, réessayez.")

    def verifier(self, avec_fichiers=True):
        """Renvoie la liste des anomalies (vide si tout est intact)."""
        pb, prec = [], ZERO
        lignes = self.lignes()
        for i, l in enumerate(lignes, 1):
            n = l.get("numero")
            if n != i:
                pb.append(f"Ligne {i} : numéro {n} inattendu (ligne supprimée ?)")
            if l["precedente"] != prec:
                pb.append(f"Ligne {n} : la chaîne est rompue")
            if empreinte(_canonique(l)) != l["empreinte"]:
                pb.append(f"Ligne {n} : contenu modifié")
            if not hmac.compare_digest(self._sceau(l["empreinte"]), l["sceau"]):
                pb.append(f"Ligne {n} : sceau invalide (non écrite par l'application)")
            if avec_fichiers:
                for f in l["fichiers"]:
                    try:
                        if empreinte(self.st.lire(f["chemin"])) != f["sha256"]:
                            pb.append(f"Ligne {n} : fichier « {f['usage']} » modifié")
                    except (FileNotFoundError, OSError):
                        pb.append(f"Ligne {n} : fichier « {f['usage']} » manquant")
            prec = l["empreinte"]
        for p in self.st.lister(f"horodatages/{self.veh}"):
            num, emp = p.split("/")[-1].removesuffix(".tsr").split("_")
            if int(num) > len(lignes) or lignes[int(num) - 1]["empreinte"] != emp:
                pb.append(f"Horodatage de la ligne {int(num)} : le journal a changé depuis")
            elif bytes.fromhex(emp) not in self.st.lire(p):
                pb.append(f"Horodatage de la ligne {int(num)} : jeton incohérent")
        return pb

    def horodater(self, url="https://freetsa.org/tsr"):
        """Fait dater par un tiers (RFC 3161) la dernière ligne, donc tout ce qui précède."""
        lignes = self.lignes()
        if not lignes:
            raise ValueError("Journal vide")
        d = lignes[-1]
        chemin = f"horodatages/{self.veh}/{d['numero']:06d}_{d['empreinte']}.tsr"
        r = requests.post(url, data=requete_tsa(d["empreinte"]), timeout=20,
                          headers={"Content-Type": "application/timestamp-query"})
        r.raise_for_status()
        if not jeton_accorde(r.content, d["empreinte"]):
            raise RuntimeError("Réponse du service d'horodatage invalide")
        try:
            self.st.ecrire(chemin, r.content)
        except DejaEcrit:
            pass
        return d["numero"]


def requete_tsa(emp_hex):
    """Demande RFC 3161 minimale pour une empreinte SHA-256."""
    return (bytes.fromhex("3039020101" "3031300d060960864801650304020105000420")
            + bytes.fromhex(emp_hex) + bytes.fromhex("0101ff"))


def jeton_accorde(rep, emp_hex):
    if len(rep) < 10 or rep[0] != 0x30:
        return False
    debut = 2 + (rep[1] & 0x7F if rep[1] & 0x80 else 0)   # saute l'en-tête extérieur
    statut_ok = rep[debut] == 0x30 and rep[debut + 2:debut + 4] == b"\x02\x01" and rep[debut + 4] in (0, 1)
    return statut_ok and bytes.fromhex(emp_hex) in rep
