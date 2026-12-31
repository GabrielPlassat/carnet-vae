"""Modèle simplifié (dynamique longitudinale) d'un véhicule léger.
Force aux roues = inertie + roulement + air + pente."""
import numpy as np
from scipy.optimize import curve_fit

G, RHO = 9.81, 1.2


def lisser(x, n):
    x = np.asarray(x, float)
    n = int(max(1, min(n, len(x))))
    if n == 1:
        return x
    k = np.ones(n)
    return np.convolve(x, k, "same") / np.convolve(np.ones(len(x)), k, "same")


def masse(p):
    return p["masse_vehicule"] + p["masse_personne"] + p.get("charge", 0)


def bilan(t, v, alt, p):
    """t (s), v (m/s), alt (m ou None) -> bilan énergétique du trajet."""
    t, v = np.asarray(t, float), np.asarray(v, float)
    grille = np.arange(t[0], t[-1], 1.0)
    v = lisser(np.interp(grille, t, v), 3).clip(0)
    v[v < 0.5] = 0
    dist = np.cumsum(v)
    a = np.gradient(v)
    pente = np.zeros_like(v)
    if alt is not None:
        z = lisser(np.interp(grille, t, np.asarray(alt, float)), 25)
        # pente calculée sur ~60 m : l'altitude du GPS est trop bruitée pour moins
        for i in range(len(v)):
            j0, j1 = np.searchsorted(dist, [dist[i] - 30, dist[i] + 30])
            j1 = min(j1, len(v) - 1)
            if dist[j1] - dist[j0] > 20:
                pente[i] = np.clip((z[j1] - z[j0]) / (dist[j1] - dist[j0]), -0.2, 0.2)
    m = masse(p)
    force = m * 1.02 * a + (v > 0) * m * G * (p["crr"] + pente) + 0.5 * RHO * p["cda"] * v ** 2
    puiss = force * v
    traction = puiss.clip(0)
    frein = (-puiss).clip(0) * (1 - p.get("regen", 0))
    aide = np.minimum(traction * p["part_moteur"], p["puissance_moteur"])
    if p.get("coupure_kmh"):
        aide = aide * (v * 3.6 <= p["coupure_kmh"] + 0.5)
    elec = aide.sum() / p["rendement"] - (-puiss).clip(0).sum() * p.get("regen", 0) * p["rendement"]
    arrets = int(((v[1:] > 0) & (v[:-1] == 0)).sum())
    return {"km": round(dist[-1] / 1000, 3), "duree_min": round(len(v) / 60, 1),
            "v_max_kmh": round(v.max() * 3.6, 1), "demarrages": arrets,
            "energie_roue_wh": round(traction.sum() / 3600, 1),
            "energie_moteur_wh": round(max(elec, 0) / 3600, 1),
            "freinage_kj": round(frein.sum() / 1000, 1),
            "courbe": {"t": grille - grille[0], "v_kmh": v * 3.6, "puissance_w": puiss}}


def simuler(p, km, v_cible_kmh, pente=0.0, arrets_par_km=1.0, humain_w=80):
    """Trajet type sans aucune mesure : accélère, tient la vitesse, freine à chaque arrêt."""
    m, dt, v, x, t = masse(p), 0.5, 0.0, 0.0, 0.0
    cible, freinage = v_cible_kmh / 3.6, 1.2
    pas = 1000 / arrets_par_km if arrets_par_km > 0 else float("inf")
    prochain = min(pas, km * 1000)
    ts, vs, zs = [0.0], [0.0], [0.0]
    while x < km * 1000 - 0.5 and t < 6 * 3600:
        reste = prochain - x
        if v ** 2 / (2 * freinage) >= reste:
            a = -freinage
        else:
            aide = p["puissance_moteur"]
            if p.get("coupure_kmh") and v * 3.6 > p["coupure_kmh"]:
                aide = 0
            f = min((humain_w * (p["part_moteur"] < 1) + aide) / max(v, 1.0), 0.35 * m * G)
            a = (f - m * G * (p["crr"] + pente) - 0.5 * RHO * p["cda"] * v ** 2) / (m * 1.02)
            if a <= 0 and v < 0.3:
                raise ValueError("Le véhicule n'a pas la puissance pour cette pente.")
            a = min(a, 1.5, (cible - v) / dt)
        v = max(v + a * dt, 0.0)
        x += v * dt
        t += dt
        if reste < 1.0 or (v == 0 and a < 0):
            x, v = max(x, prochain), 0.0
            prochain = min(prochain + pas, km * 1000)
            for _ in range(10):                # 5 s d'arrêt
                t += dt
                ts.append(t); vs.append(0.0); zs.append(x * pente)
        ts.append(t); vs.append(v); zs.append(x * pente)
    return np.array(ts), np.array(vs), np.array(zs)


def _roue_libre(t, v0, A, B):
    k = np.sqrt(A * B)
    return np.sqrt(A / B) * np.tan(np.clip(np.arctan(v0 * np.sqrt(B / A)) - k * t, 0, 1.55))


def caler_roue_libre(essais, p):
    """essais : liste de (t, v m/s), sans pédaler ni freiner, à faire dans les DEUX sens
    (la moyenne annule en partie la pente et le vent)."""
    crr, cda = [], []
    m = masse(p)
    for t, v in essais:
        t, v = np.asarray(t, float) - t[0], np.asarray(v, float)
        if len(t) < 6 or v[0] - v[-1] < 2:
            raise ValueError("Essai trop court : il faut perdre au moins 7 km/h.")
        (v0, A, B), _ = curve_fit(_roue_libre, t, v, p0=[v[0], 0.08, 0.003],
                                  bounds=([0.5, 0.005, 1e-4], [20, 0.6, 0.03]))
        crr.append(A * 1.02 / G)
        cda.append(B * 1.02 * 2 * m / RHO)
    return {"crr": round(float(np.mean(crr)), 4), "cda": round(float(np.mean(cda)), 3)}
