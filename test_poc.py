import json, os, subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
import base64, hashlib, threading
import numpy as np
import pytest
import can_outil, journal, modele, trajet, usure, voix
from stockage import DejaEcrit, StockageGitHub, StockageLocal

P = json.load(open("vehicules.json"))["VAE-01"]
Z = open("exemples/trajet_fictif.zip", "rb").read()


def j(tmp_path): return journal.Journal(StockageLocal(str(tmp_path)), "VAE-01", "cle")


def test_journal_et_falsifications(tmp_path):
    a = j(tmp_path)
    for i in range(3):
        a.ajouter("intervention", {"note": f"é{i}"}, "A", "utilisateur", [("avant", "jpg", b"img%d" % i)])
    assert a.verifier() == []
    f = tmp_path / "journal/VAE-01/000002.json"
    orig = f.read_text(); d = json.loads(orig)
    d["contenu"]["note"] = "x"; f.write_text(json.dumps(d)); assert any("modifié" in x for x in a.verifier())
    # même en recalculant l'empreinte, sans la clé, on est pris
    d["empreinte"] = journal.empreinte(journal._canonique(d)); f.write_text(json.dumps(d))
    assert any("sceau" in x for x in a.verifier())
    f.unlink(); assert a.verifier(); f.write_text(orig); assert a.verifier() == []
    img = next((tmp_path / "fichiers/VAE-01").iterdir()); img.write_bytes(b"faux")
    assert any("fichier" in x for x in a.verifier())


def test_horodatage_openssl(tmp_path):
    """Vraie autorité d'horodatage locale (openssl) derrière un petit serveur."""
    d = tmp_path / "tsa"; d.mkdir()
    run = lambda c: subprocess.run(c, cwd=d, check=True, capture_output=True, shell=True)
    (d / "e.cnf").write_text("[tsa]\ndefault_tsa=t\n[t]\nserial=s\ncrypto_device=builtin\nsigner_cert=c.pem\nsigner_key=k.pem\ncerts=c.pem\nsigner_digest=sha256\ndefault_policy=1.2.3.4\ndigests=sha256\naccuracy=secs:1\n[req]\ndistinguished_name=dn\n[dn]\n[x]\nextendedKeyUsage=critical,timeStamping\n")
    (d / "s").write_text("01")
    run("openssl req -x509 -newkey rsa:2048 -nodes -keyout k.pem -out c.pem -subj /CN=tsa -config e.cnf -extensions x")
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            (d / "q").write_bytes(self.rfile.read(int(self.headers["Content-Length"])))
            run("openssl ts -reply -queryfile q -out r -config e.cnf")
            self.send_response(200); self.end_headers(); self.wfile.write((d / "r").read_bytes())
        def log_message(self, *a): pass
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    a = j(tmp_path / "c"); a.ajouter("x", {}, "A", "u"); a.ajouter("x", {}, "A", "u")
    s_ = os.environ.pop("HTTP_PROXY", None); os.environ["NO_PROXY"] = "127.0.0.1"
    assert a.horodater(f"http://127.0.0.1:{s.server_port}/") == 2
    run("openssl ts -verify -in r -queryfile q -CAfile c.pem")
    assert a.verifier() == []
    (tmp_path / "c/journal/VAE-01/000002.json").unlink()      # fin du journal tronquée
    assert any("Horodatage" in x for x in a.verifier())


def test_github_simule():
    os.environ["NO_PROXY"] = "127.0.0.1"
    F = {}
    class H(BaseHTTPRequestHandler):
        def rep(self, c, o): self.send_response(c); self.end_headers(); self.wfile.write(json.dumps(o).encode())
        def do_GET(self):
            if "/git/trees/" in self.path:
                if not F: return self.rep(409, {})
                return self.rep(200, {"tree": [{"path": p, "type": "blob", "sha": hashlib.sha1(c).hexdigest()} for p, c in F.items()]})
            sha = self.path.split("/")[-1]
            self.rep(200, {"content": base64.b64encode(next(c for c in F.values() if hashlib.sha1(c).hexdigest() == sha)).decode()})
        def do_PUT(self):
            b = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); p = self.path.split("/contents/")[1]
            if p in F: return self.rep(422, {})
            F[p] = base64.b64decode(b["content"]); self.rep(201, {"content": {"sha": hashlib.sha1(F[p]).hexdigest()}})
        def log_message(self, *a): pass
    s = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    st = StockageGitHub("a/b", "t", api=f"http://127.0.0.1:{s.server_port}")
    a = journal.Journal(st, "V", "k")
    a.ajouter("x", {"n": 1}, "A", "u", [("avant", "jpg", b"i")]); a.ajouter("x", {"n": 2}, "A", "u", [("avant", "jpg", b"i")])
    assert len(a.lignes()) == 2 and a.verifier() == []
    with pytest.raises(DejaEcrit): st.ecrire("journal/V/000001.json", b"z")


def test_trajet_modele_chocs():
    tr = trajet.lire("a.zip", Z); b = modele.bilan(tr["t"], tr["v"], tr["alt"], P); c = trajet.chocs(tr)
    print(b["km"], b["energie_roue_wh"], b["energie_moteur_wh"], b["freinage_kj"], b["demarrages"], c)
    assert 4.1 < b["km"] < 4.5 and 5 < b["energie_moteur_wh"] / b["km"] < 15
    assert (c["legers"], c["moyens"], c["forts"]) == (1, 1, 1)


def test_physique():
    t = np.arange(0, 601.); v = np.full(601, 6.0)
    b = modele.bilan(t, v, None, P)
    f = 100 * 9.81 * P["crr"] + 0.6 * P["cda"] * 36
    assert abs(b["energie_roue_wh"] - f * 3600 / 3600) / f < 0.02 and b["freinage_kj"] == 0
    # un arrêt depuis 6 m/s dissipe environ 1/2 m v²
    v2 = np.r_[np.full(60, 6.0), np.linspace(6, 0, 6), np.zeros(20)]
    assert 1.2 < modele.bilan(np.arange(len(v2)), v2, None, P)["freinage_kj"] < 1.9


def test_roue_libre():
    vrai = {"crr": 0.007, "cda": 0.55}; m, essais = 100, []
    for pente in (0.002, -0.002):
        v, L = 7.5, []
        for _ in range(3000):
            L.append(v); v -= 0.01 * (m * 9.81 * (vrai["crr"] + pente) + 0.6 * vrai["cda"] * v * v) / (m * 1.02)
        essais.append((np.arange(30.), np.array(L[::100]) + np.random.default_rng(1).normal(0, .05, 30)))
    r = modele.caler_roue_libre(essais, P); print(r)
    assert abs(r["crr"] - .007) < .002 and abs(r["cda"] - .55) < .12


def test_simuler_tous():
    for p in json.load(open("vehicules.json")).values():
        t, v, z = modele.simuler(p, 5, 24, 0.02, 2); b = modele.bilan(t, v, z, p)
        print(p["nom"], b["energie_moteur_wh"] / 5, b["freinage_kj"], b["demarrages"]); assert abs(b["km"] - 5) < .1


def test_can():
    import cantools
    d = can_outil.lire(open("exemples/can_fictif.log", "rb").read()); tr = trajet.lire("a.zip", Z)
    r = can_outil.chercher_vitesse(d, tr["t"], tr["v"] * 3.6); print(r[:3]); b = r[0]
    assert (b["id"], b["octet"], b["longueur"], b["ordre"]) == (0x02A10001, 0, 2, "petit-boutiste")
    assert abs(b["echelle"] - .01) < .0005 and abs(b["decalage_s"] - 7) <= 1
    s = can_outil.chercher_soc(d, 88, 79); assert (s[0]["id"], s[0]["octet"]) == (0x02A10002, 0) and len(s) == 1
    db = cantools.database.load_string(can_outil.dbc([("Vitesse", "km/h", b), ("SOC", "%", s[0])]), "dbc")
    assert abs(db.decode_message(0x02A10001, (2000).to_bytes(2, "little") + b"\0\0")["Vitesse"] - 20) < .8


def test_voix():
    r = voix.comprendre("J'ai changé la chaîne et la cassette, contrôlé les freins, je n'ai pas changé le pneu avant. 1 250 km au compteur")
    assert r == {"organes": ["Chaîne", "Cassette / pignons", "Plaquettes de frein"], "pieces": ["Chaîne", "Cassette / pignons"], "action": "Remplacement", "km": 1250}


def test_usure():
    n = [0]
    def l(t, c): n[0] += 1; return {"numero": n[0], "type": t, "contenu": c}
    T = lambda km, g=1: l("trajet", {"km": km, "chocs": {"pic_g": g, "vibration_g": .2}})
    x = [T(1800), l("intervention", {"organes": ["Chaîne"], "pieces": [{"organe": "Chaîne", "motif": "usure"}]}), T(900, 6)]
    r = {a["Organe"]: a for a in usure.tableau(x)}["Chaîne"]
    assert r["Usure estimée (%)"] == 50 and r["Origine"] == "observée (1)"
    assert any("Choc" in a for a in usure.alertes(x))
    x.append(l("intervention", {"organes": ["Cadre, fourche, roues"], "pieces": []})); assert not any("Choc" in a for a in usure.alertes(x))
    x.append(l("annulation", {"ligne": 3})); assert {a["Organe"]: a for a in usure.tableau(x)}["Chaîne"]["Depuis le remplacement"] == 0


def test_trajets_oublies():
    L = [{"numero": 1, "type": "intervention", "contenu": {"compteur_km": 1000, "pieces": [{"organe": "Chaîne", "motif": "usure"}]}},
         {"numero": 2, "type": "trajet", "contenu": {"km": 10, "freinage_kj": 50, "compteur_km": None}},
         {"numero": 3, "type": "trajet", "contenu": {"km": 10, "freinage_kj": 70, "compteur_km": 1100}}]
    r = {a["Organe"]: a["Depuis le remplacement"] for a in usure.tableau(L)}
    assert r["Chaîne"] == 100 and r["Plaquettes de frein"] == 600
