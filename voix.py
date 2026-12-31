"""Dictée d'une intervention : transcription par l'API Albert, puis pré-remplissage
par mots-clés. La personne relit et valide toujours avant l'enregistrement."""
import re

import requests

ALBERT = "https://albert.api.etalab.gouv.fr/v1"
MOTS = {
    "Plaquettes de frein": r"plaquettes?|patins?|freins?",
    "Pneu avant": r"pneus? avant|chambre à air avant|crevaison avant",
    "Pneu arrière": r"pneus? arrière|chambre à air arrière|crevaison arrière",
    "Chaîne": r"cha[iî]nes?",
    "Cassette / pignons": r"cassettes?|pignons?|plateaux?",
    "Batterie": r"batteries?",
    "Moteur": r"moteurs?",
    "Cadre, fourche, roues": r"cadres?|fourches?|roues?|rayons?|jantes?|voile",
}
ACTIONS = [("Remplacement", r"chang|rempla|neuf|neuve"), ("Réparation", r"répar|recoll|soud|rustine"),
           ("Réglage", r"régl|ajust|resserr|retendu|dévoil"), ("Contrôle", r"contrôl|vérifi|inspect")]


def transcrire(wav, cle):
    h = {"Authorization": f"Bearer {cle}"}
    r = requests.get(f"{ALBERT}/models", headers=h, timeout=15)
    r.raise_for_status()
    asr = [m["id"] for m in r.json()["data"] if m.get("type") == "automatic-speech-recognition"]
    if not asr:
        raise RuntimeError("Aucun modèle de transcription disponible sur Albert.")
    r = requests.post(f"{ALBERT}/audio/transcriptions", headers=h, timeout=120,
                      files={"file": ("dictee.wav", wav, "audio/wav")},
                      data={"model": asr[0], "language": "fr", "response_format": "json"})
    r.raise_for_status()
    return r.json()["text"].strip()


def comprendre(texte):
    """-> dict(organes, action, pieces, km). Ignore les morceaux de phrase négatifs."""
    organes, pieces, actions, verbe = [], [], [], None
    for bout in re.split(r"[.,;]|\bet\b|\bpuis\b|\bmais\b", texte.lower()):
        if re.search(r"\bpas\b|\brien\b", bout):
            continue
        action = next((a for a, m in ACTIONS if re.search(m, bout)), None)
        trouves = [o for o, m in MOTS.items() if re.search(rf"\b(?:{m})\b", bout)]
        verbe = action or verbe            # « changé la chaîne et la cassette »
        if action:
            actions.append(action)
        for o in trouves:
            if o not in organes:
                organes.append(o)
                if verbe == "Remplacement":
                    pieces.append(o)
    km = re.search(r"(\d[\d \u202f\u00a0]*)\s*(?:km\b|kilom)", texte.lower())
    ordre = [a for a, _ in ACTIONS]
    return {"organes": organes, "pieces": pieces,
            "action": min(actions, key=ordre.index) if actions else None,
            "km": int(re.sub(r"\D", "", km.group(1))) if km else None}
