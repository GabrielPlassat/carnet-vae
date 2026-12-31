"""Crée un trajet FICTIF au format Sensor Logger et un enregistrement CAN FICTIF."""
import io
import json
import zipfile

import numpy as np
import pandas as pd

import modele

rng = np.random.default_rng(4)
p = json.load(open("vehicules.json"))["VAE-01"]
morceaux, t0, z0 = [], 0, 0
for km, vit, pente in [(1.5, 23, 0), (0.8, 16, 0.04), (0.8, 24, -0.04), (1.2, 22, 0)]:
    t, v, z = modele.simuler(p, km, vit, pente, arrets_par_km=1.5)
    morceaux.append((t + t0, v, z + z0))
    t0, z0 = morceaux[-1][0][-1] + 0.5, morceaux[-1][2][-1]
t, v, z = (np.concatenate([m[i] for m in morceaux]) for i in range(3))
ts = np.arange(0, t[-1], 1.0)
vs = (np.interp(ts, t, v) + rng.normal(0, 0.12, len(ts))).clip(0)
debut = 1798700000 * 10**9
loc = pd.DataFrame({"time": debut + (ts * 1e9).astype("int64"), "seconds_elapsed": ts, "speed": vs,
                    "altitude": 100 + np.interp(ts, t, z) + rng.normal(0, 0.8, len(ts)),
                    "longitude": 0.0, "latitude": 0.0})
ta = np.arange(0, t[-1], 0.01)
acc = rng.normal(0, 1, (len(ta), 3)) * (0.3 + 0.35 * np.interp(ta, t, v))[:, None]
for inst, g in [(200, 2.2), (410, 3.6), (700, 6.1)]:
    acc[int(inst * 100):int(inst * 100) + 4, 2] = g * 9.81
acc = pd.DataFrame(acc, columns=["x", "y", "z"]).assign(time=debut + (ta * 1e9).astype("int64"), seconds_elapsed=ta)
grav = pd.DataFrame({"seconds_elapsed": ta[::100], "x": 0.0, "y": 0.0, "z": 9.81})
b = io.BytesIO()
with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as f:
    for n, d in (("Location", loc), ("Accelerometer", acc), ("Gravity", grav)):
        f.writestr(n + ".csv", d.round(4).to_csv(index=False))
open("exemples/trajet_fictif.zip", "wb").write(b.getvalue())

# CAN fictif : démarre 7 s AVANT le téléphone ; vitesse en 0,01 km/h ; SOC de 88 à 79 %
lignes = []
for k, tc in enumerate(np.arange(0, ts[-1], 0.1)):
    kmh = np.interp(tc - 7, t, v, left=0) * 3.6
    n = int(kmh * 100)
    lignes.append(f"({tc:.6f}) can0 02A10001#{n & 255:02X}{n >> 8:02X}{k % 256:02X}{rng.integers(0, 256):02X}")
    if k % 5 == 0:
        soc = round(88 - 9 * tc / ts[-1])
        lignes.append(f"({tc + .01:.6f}) can0 02A10002#{soc:02X}{36 + rng.integers(0, 2):02X}0A00")
        lignes.append(f"({tc + .02:.6f}) can0 321#{rng.integers(0, 65536):04X}00FF")
open("exemples/can_fictif.log", "w").write("\n".join(lignes))
