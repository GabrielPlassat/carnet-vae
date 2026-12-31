"""Lecture d'un trajet enregistré au téléphone et repérage des chocs.
Aucune position n'est conservée : seul un résumé part dans le carnet."""
import io
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pandas as pd


def _csv(z, nom):
    for n in z.namelist():
        if n.split("/")[-1].lower() == nom.lower():
            return pd.read_csv(z.open(n))


def lire(nom, octets, unite="auto"):
    """-> dict(t, v, alt, acc_t, acc_g, debut)."""
    if nom.lower().endswith(".zip"):
        return _sensor_logger(octets, unite)
    if nom.lower().endswith(".gpx"):
        return _gpx(octets)
    d = pd.read_csv(io.BytesIO(octets), sep=None, engine="python")
    d.columns = [c.strip().lower() for c in d.columns]
    if not {"t", "vitesse_kmh"} <= set(d.columns):
        raise ValueError("Le CSV doit avoir les colonnes t (secondes) et vitesse_kmh (et altitude si possible).")
    return {"t": d["t"].to_numpy(float), "v": d["vitesse_kmh"].to_numpy(float) / 3.6,
            "alt": d["altitude"].to_numpy(float) if "altitude" in d else None,
            "acc_t": None, "acc_g": None, "debut": None}


def _sensor_logger(octets, unite):
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        loc, acc = _csv(z, "Location.csv"), _csv(z, "Accelerometer.csv")
        ref = _csv(z, "Gravity.csv")
        if ref is None:
            ref = _csv(z, "TotalAcceleration.csv")
    if loc is None:
        raise ValueError("Pas de Location.csv dans le zip : activez « Location » dans Sensor Logger.")
    loc = loc[loc["speed"] >= 0].drop_duplicates("seconds_elapsed").sort_values("seconds_elapsed")
    if len(loc) < 10:
        raise ValueError("Trop peu de points GPS avec une vitesse.")
    out = {"t": loc["seconds_elapsed"].to_numpy(float), "v": loc["speed"].to_numpy(float),
           "alt": loc["altitude"].to_numpy(float) if "altitude" in loc else None,
           "acc_t": None, "acc_g": None, "debut": None}
    if "time" in loc:
        out["debut"] = pd.to_datetime(int(loc["time"].iloc[0]), unit="ns", utc=True).isoformat()
    if acc is not None and len(acc) > 10:
        norme = np.sqrt(acc["x"] ** 2 + acc["y"] ** 2 + acc["z"] ** 2).to_numpy(float)
        if unite == "auto":
            # la pesanteur vaut 9,81 en m/s² et 1 en g : elle révèle l'unité du téléphone
            unite = "m/s²"
            if ref is not None and np.nanmedian(np.sqrt(ref["x"]**2 + ref["y"]**2 + ref["z"]**2)) < 3:
                unite = "g"
        out["acc_t"] = acc["seconds_elapsed"].to_numpy(float)
        out["acc_g"] = norme / (9.81 if unite == "m/s²" else 1)
    return out


def _gpx(octets):
    if b"<!DOCTYPE" in octets[:2000] or b"<!ENTITY" in octets:
        raise ValueError("GPX refusé.")
    pts = [e for e in ET.fromstring(octets).iter() if e.tag.endswith("trkpt")]
    lat = np.array([float(e.get("lat")) for e in pts])
    lon = np.array([float(e.get("lon")) for e in pts])
    enf = [{c.tag.split("}")[-1]: c.text for c in e} for e in pts]
    if len(pts) < 10 or not all("time" in e for e in enf):
        raise ValueError("GPX sans heures ou trop court.")
    tt = pd.to_datetime([e["time"] for e in enf], utc=True)
    t = (tt - tt[0]).total_seconds().to_numpy(float)
    la, lo = np.radians(lat), np.radians(lon)
    h = np.sin(np.diff(la) / 2) ** 2 + np.cos(la[1:]) * np.cos(la[:-1]) * np.sin(np.diff(lo) / 2) ** 2
    d = np.r_[0, 2 * 6371000 * np.arcsin(np.sqrt(h))]
    ok = np.r_[True, np.diff(t) > 0]
    t, d = t[ok], np.cumsum(d)[ok]
    alt = np.array([float(e["ele"]) for e in enf])[ok] if all("ele" in e for e in enf) else None
    return {"t": t, "v": np.gradient(d, t).clip(0), "alt": alt,
            "acc_t": None, "acc_g": None, "debut": tt[0].isoformat()}


def chocs(tr, seuils=(1.5, 3.0, 5.0)):
    """Regroupe les pics séparés de moins de 0,5 s en un seul choc."""
    if tr["acc_g"] is None:
        return None
    t, g = tr["acc_t"], tr["acc_g"]
    idx = np.flatnonzero(g >= seuils[0])
    ev = []
    for i in idx:
        if ev and t[i] - ev[-1]["fin"] < 0.5:
            ev[-1]["fin"] = t[i]
            if g[i] > ev[-1]["pic_g"]:
                ev[-1].update(pic_g=float(g[i]), t=float(t[i]))
        else:
            ev.append({"t": float(t[i]), "fin": t[i], "pic_g": float(g[i])})
    for e in ev:
        e["vitesse_kmh"] = round(float(np.interp(e["t"], tr["t"], tr["v"])) * 3.6, 1)
        e["pic_g"], e["t"] = round(e["pic_g"], 2), round(e["t"], 1)
        del e["fin"]
    pics = [e["pic_g"] for e in ev]
    return {"legers": sum(seuils[0] <= p < seuils[1] for p in pics),
            "moyens": sum(seuils[1] <= p < seuils[2] for p in pics),
            "forts": sum(p >= seuils[2] for p in pics),
            "pic_g": max(pics, default=round(float(g.max()), 2)),
            "vibration_g": round(float(np.sqrt(np.mean(g ** 2))), 3),
            "plus_forts": sorted(ev, key=lambda e: -e["pic_g"])[:5]}
