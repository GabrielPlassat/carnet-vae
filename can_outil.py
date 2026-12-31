"""Cherche dans un enregistrement CAN quelle trame porte la vitesse et le SOC.
Principe : on compare chaque octet (et paire d'octets) à la vitesse du téléphone.
Analyse un fichier, n'envoie jamais rien au véhicule."""
import io
import re

import numpy as np
import pandas as pd


def lire(octets):
    """candump « (12.3) can0 123#0011 » ou CSV avec colonnes temps, id, donnees (hexa)."""
    texte = octets.decode("utf-8", "replace")
    lignes = re.findall(r"\((\d+\.?\d*)\)\s+\S+\s+([0-9A-Fa-f]+)#([0-9A-Fa-f]*)\b", texte)
    if lignes:
        d = pd.DataFrame(lignes, columns=["t", "id", "data"])
        d["ext"] = d["id"].str.len() > 3
    else:
        d = pd.read_csv(io.StringIO(texte), sep=None, engine="python", dtype=str)
        d.columns = [c.strip().lower() for c in d.columns]
        d = d.rename(columns={"temps": "t", "timestamp": "t", "time": "t", "donnees": "data", "données": "data"})
        if not {"t", "id", "data"} <= set(d.columns):
            raise ValueError("Format non reconnu : il faut du candump, ou un CSV avec temps, id, donnees.")
        d["id"] = d["id"].str.lower().str.replace("0x", "", regex=False)
        d["ext"] = d["id"].map(lambda s: int(s, 16) > 0x7FF)
        d["data"] = d["data"].str.replace(r"0x|[\s:]", "", regex=True)
    d["t"] = d["t"].astype(float)
    d["id"] = d["id"].map(lambda s: int(s, 16))
    d = d[d["data"].str.len().between(2, 16) & (d["data"].str.len() % 2 == 0)]
    if len(d) < 50:
        raise ValueError("Trop peu de trames lisibles.")
    d["t"] -= d["t"].min()
    return d


def champs(d):
    """Tous les champs candidats : 1 octet, ou 2 octets dans les deux ordres."""
    for (ident, ext), g in d.groupby(["id", "ext"]):
        n = g["data"].str.len().mode()[0]
        g = g[g["data"].str.len() == n]
        if len(g) < 20:
            continue
        m = np.array([list(bytes.fromhex(x)) for x in g["data"]], float)
        t = g["t"].to_numpy()
        for i in range(m.shape[1]):
            yield ident, ext, n // 2, i, 1, "-", t, m[:, i]
            if i + 1 < m.shape[1]:
                yield ident, ext, n // 2, i, 2, "gros-boutiste", t, m[:, i] * 256 + m[:, i + 1]
                yield ident, ext, n // 2, i, 2, "petit-boutiste", t, m[:, i] + 256 * m[:, i + 1]


def _corr(a, b):
    a, b = a - a.mean(), b - b.mean()
    d = np.sqrt((a @ a) * (b @ b))
    return float(a @ b / d) if d > 0 else 0.0


def chercher_vitesse(d, t_ref, v_kmh, decalage_max=30):
    """Le téléphone et l'enregistreur CAN ne démarrent pas en même temps :
    on essaie tous les décalages jusqu'à decalage_max secondes."""
    t_ref = np.asarray(t_ref, float) - t_ref[0]
    v_kmh = np.asarray(v_kmh, float)
    out = []
    for ident, ext, taille, i, lon, ordre, t, x in champs(d):
        if len(np.unique(x)) < 6:
            continue
        def essai(dec):
            g = np.arange(max(0, dec, t[0]), min(t_ref[-1] + dec, t[-1]), 0.5)
            if len(g) < 60:
                return 0.0, None, None
            a, b = np.interp(g, t, x), np.interp(g - dec, t_ref, v_kmh)
            return _corr(a, b), a, b
        gros = max(range(-decalage_max, decalage_max + 1), key=lambda s: abs(essai(s)[0]))
        dec = max(np.arange(gros - 1, gros + 1.01, 0.25), key=lambda s: abs(essai(s)[0]))
        r, a, b = essai(dec)
        if a is None or abs(r) < 0.5:
            continue
        ech, dec0 = np.polyfit(a, b, 1)
        err = float(np.sqrt(np.mean((a * ech + dec0 - b) ** 2)))
        out.append({"id": ident, "etendu": bool(ext), "taille": int(taille), "octet": i, "longueur": lon, "ordre": ordre,
                    "correlation": round(r, 4), "echelle": float(f"{ech:.4g}"), "origine": round(float(dec0), 2),
                    "erreur_kmh": round(err, 2), "decalage_s": float(dec)})
    # à qualité égale, on préfère le champ le plus précis (2 octets) puis l'erreur la plus faible
    return sorted(out, key=lambda c: (-round(abs(c["correlation"]), 3), c["erreur_kmh"]))


def chercher_soc(d, soc_debut, soc_fin):
    """Un octet compris entre 0 et 100 qui part et arrive aux valeurs lues sur l'afficheur."""
    out = []
    for ident, ext, taille, i, lon, ordre, t, x in champs(d):
        if lon != 1 or x.max() > 100:
            continue
        ecart = abs(np.median(x[:10]) - soc_debut) + abs(np.median(x[-10:]) - soc_fin)
        pas = np.diff(x)
        if ecart <= 4 and len(np.unique(x)) > 1 and (pas > 0).mean() < 0.02 and abs(pas).max() <= 3:
            out.append({"id": ident, "etendu": bool(ext), "taille": int(taille), "octet": i, "longueur": 1, "ordre": "-",
                        "ecart_points": float(ecart), "echelle": 1.0, "origine": 0.0})
    return sorted(out, key=lambda c: c["ecart_points"])


def dbc(signaux):
    """signaux : liste de (nom, unité, champ) -> texte DBC lisible par SavvyCAN, cantools…"""
    par_id = {}
    for nom, unite, c in signaux:
        par_id.setdefault((c["id"], c["etendu"]), []).append((nom, unite, c))
    s = 'VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: VAE\n\n'
    for (ident, ext), sig in par_id.items():
        s += f"BO_ {ident + (0x80000000 if ext else 0)} TRAME_{ident:X}: {sig[0][2]["taille"]} VAE\n"
        for nom, unite, c in sig:
            gros = c["ordre"] == "gros-boutiste"
            debut = c["octet"] * 8 + (7 if gros else 0)
            s += (f' SG_ {nom} : {debut}|{c["longueur"] * 8}@{0 if gros else 1}+ '
                  f'({c["echelle"]:.10g},{c["origine"]:.10g}) [0|0] "{unite}" Vector__XXX\n')
        s += "\n"
    return s
