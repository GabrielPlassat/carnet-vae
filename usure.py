"""Transforme les trajets et les remplacements en indicateurs d'usure.
Les durées de référence sont des HYPOTHÈSES DE DÉPART : dès qu'une pièce est
remplacée pour usure, la durée réellement observée prend leur place."""
from statistics import median

# organe : (mesure cumulée, unité, durée de départ)
ORGANES = {
    "Plaquettes de frein": ("freinage_kj", "kJ dissipés", 8000),
    "Pneu avant": ("km", "km", 4000),
    "Pneu arrière": ("km", "km", 3000),
    "Chaîne": ("km", "km", 2500),
    "Cassette / pignons": ("km", "km", 6000),
    "Batterie": ("cycles", "cycles équivalents", 500),
    "Moteur": ("energie_moteur_wh", "Wh", None),
    "Cadre, fourche, roues": (None, "", None),
    "Autre": (None, "", None),
}


def lignes_actives(lignes):
    annulees = {l["contenu"]["ligne"] for l in lignes if l["type"] == "annulation"}
    return [l for l in lignes if l["numero"] not in annulees]


def _segments(lignes, mesure):
    """Usure cumulée entre deux relevés du compteur du véhicule.
    Si des kilomètres n'ont pas été enregistrés, on les ajoute au rythme moyen des trajets connus."""
    trajets = [l["contenu"] for l in lignes if l["type"] == "trajet"]
    km_total = sum(t["km"] for t in trajets)
    moyen = 1.0 if mesure == "km" else (sum(t.get(mesure) or 0 for t in trajets) / km_total if km_total else 0)
    releve, km, ajout = None, 0.0, {}
    for l in lignes:
        c = l["contenu"]
        if l["type"] == "trajet":
            km += c["km"]
            ajout[l["numero"]] = c.get(mesure) or 0
        odo = c.get("compteur_km")
        if odo is not None:
            if releve is not None and odo - releve > km:
                ajout[l["numero"]] = ajout.get(l["numero"], 0) + (odo - releve - km) * moyen
            releve, km = odo, 0.0
    return ajout


def tableau(lignes):
    lignes = lignes_actives(lignes)
    out = []
    for organe, (mesure, unite, depart) in ORGANES.items():
        if not mesure:
            continue
        cumul, durees, ajout = 0.0, [], _segments(lignes, mesure)
        for l in lignes:
            cumul += ajout.get(l["numero"], 0)
            if l["type"] == "intervention":
                motifs = [p.get("motif") for p in l["contenu"].get("pieces", []) if p["organe"] == organe]
                if motifs:
                    # une pièce changée après un choc n'apprend rien sur l'usure
                    if "usure" in motifs and cumul > 0:
                        durees.append(cumul)
                    cumul = 0.0
        ref = median(durees) if durees else depart
        out.append({"Organe": organe, "Depuis le remplacement": round(cumul, 1), "Unité": unite,
                    "Durée de référence": round(ref, 1) if ref else None,
                    "Origine": f"observée ({len(durees)})" if durees else ("hypothèse" if depart else "à apprendre"),
                    "Usure estimée (%)": round(100 * cumul / ref) if ref else None})
    return out


def alertes(lignes, seuil_choc=5.0):
    lignes = lignes_actives(lignes)
    out = []
    dernier_controle = max((l["numero"] for l in lignes if l["type"] == "intervention"
                            and "Cadre, fourche, roues" in l["contenu"].get("organes", [])), default=0)
    trajets = [l for l in lignes if l["type"] == "trajet"]
    for l in trajets:
        c = l["contenu"].get("chocs")
        if c and c["pic_g"] >= seuil_choc and l["numero"] > dernier_controle:
            out.append(f"Choc de {c['pic_g']} g (ligne {l['numero']}) sans contrôle du cadre, "
                       "de la fourche et des roues depuis.")
    for r in tableau(lignes):
        if r["Usure estimée (%)"] is not None and r["Usure estimée (%)"] >= 90:
            out.append(f"{r['Organe']} : {r['Usure estimée (%)']} % de la durée de référence ({r['Origine']}).")
    for cle, texte in (("ecart_energie", "Consommation batterie"), ("vibration", "Vibrations")):
        val = []
        for l in trajets:
            x = l["contenu"].get(cle) if cle == "ecart_energie" else (l["contenu"].get("chocs") or {}).get("vibration_g")
            if x:
                val.append((l["numero"], x))
        if len(val) >= 4:
            base = median(x for _, x in val[:-1])
            if val[-1][1] > 1.3 * base:
                out.append(f"{texte} : {val[-1][1] / base:.1f} fois l'habitude de ce véhicule (ligne {val[-1][0]}).")
    return out
