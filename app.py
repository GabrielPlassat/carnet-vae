import hmac
import io
import json
import time
import zipfile

import pandas as pd
import plotly.graph_objects as go
import segno
import streamlit as st
from PIL import Image, ImageOps

import can_outil
import modele
import trajet
import usure
import voix
from journal import Journal, empreinte
from stockage import StockageGitHub, StockageLocal

st.set_page_config(page_title="Carnet de vie", page_icon="🔧", layout="centered")

try:
    S = st.secrets.to_dict()
except FileNotFoundError:
    S = {}
DEMO = not S.get("personnes")
PERSONNES = S.get("personnes") or {
    "Utilisateur démo": {"code": "demo", "role": "utilisateur"},
    "Atelier démo": {"code": "demo", "role": "professionnel"}}
if DEMO and S.get("github"):
    st.error("Un dépôt GitHub est relié, mais aucune personne n'est déclarée dans les secrets.")
    st.stop()
if not DEMO and not S.get("cle_journal"):
    st.error("Il manque « cle_journal » dans les secrets de l'application.")
    st.stop()


@st.cache_resource
def stockage():
    g = S.get("github")
    return StockageGitHub(g["depot"], g["jeton"], g.get("branche", "main")) if g else StockageLocal()


def photo(f):
    """Réduit la photo et retire ses métadonnées (dont la position GPS)."""
    im = ImageOps.exif_transpose(Image.open(f)).convert("RGB")
    im.thumbnail((1280, 1280))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=80)
    return b.getvalue()


# ---------- connexion ----------
if "qui" not in st.session_state:
    st.title("🔧 Carnet de vie")
    if DEMO:
        st.info("Mode démonstration : le code est « demo ».")
    with st.form("connexion"):
        nom = st.selectbox("Qui êtes-vous ?", list(PERSONNES))
        code = st.text_input("Code personnel", type="password")
        if st.form_submit_button("Entrer", type="primary"):
            if hmac.compare_digest(str(PERSONNES[nom]["code"]).encode(), code.encode()):
                st.session_state.qui = nom
                st.rerun()
            time.sleep(2)
            st.error("Code incorrect.")
    st.stop()

QUI, ROLE = st.session_state.qui, PERSONNES[st.session_state.qui]["role"]
with open("vehicules.json", encoding="utf-8") as f:
    VEHICULES = json.load(f)
demande = st.query_params.get("v")
ids = list(VEHICULES)
veh = st.sidebar.selectbox("Véhicule", ids, index=ids.index(demande) if demande in ids else 0,
                           format_func=lambda i: f"{i} · {VEHICULES[i]['nom']}")
page = st.sidebar.radio("Menu", ["Carnet", "Intervention", "Trajet", "Modèle", "Trames CAN", "Preuve et export"],
                        index=1 if demande else 0)
st.sidebar.caption(f"{QUI} ({ROLE})")
if not stockage().durable:
    st.sidebar.warning("Stockage temporaire : tout s'efface au redémarrage. Reliez un dépôt GitHub privé.")

J = Journal(stockage(), veh, S.get("cle_journal", "demo"))
try:
    LIGNES = J.lignes()
except Exception as e:
    st.error(f"Lecture du journal impossible : {e}")
    st.stop()
P = dict(VEHICULES[veh])
for l in usure.lignes_actives(LIGNES):
    if l["type"] == "calage":
        P.update(l["contenu"]["parametres"])
if "message" in st.session_state:
    st.success(st.session_state.pop("message"))


def enregistrer(type_, contenu, fichiers=()):
    try:
        l = J.ajouter(type_, contenu, QUI, ROLE, fichiers)
    except Exception as e:
        st.error(f"Rien n'a été enregistré : {e}")
        return
    st.session_state.message = f"Enregistré : ligne {l['numero']}."
    st.session_state.version = st.session_state.get("version", 0) + 1
    st.rerun()


# ---------- pages ----------
def page_carnet():
    st.title(P["nom"])
    actives = usure.lignes_actives(LIGNES)
    trajets = [l["contenu"] for l in actives if l["type"] == "trajet"]
    a, b, c = st.columns(3)
    a.metric("Distance suivie", f"{sum(t['km'] for t in trajets):.0f} km")
    b.metric("Trajets", len(trajets))
    c.metric("Interventions", sum(l["type"] == "intervention" for l in actives))
    for x in usure.alertes(LIGNES):
        st.warning(x)
    st.subheader("Usure estimée")
    st.dataframe(pd.DataFrame(usure.tableau(LIGNES)), hide_index=True, width="stretch")
    st.caption("Relevez le compteur de temps en temps : les trajets non enregistrés sont alors ajoutés au rythme moyen. "
               "« Hypothèse » : durée de départ arbitraire. Elle est remplacée par la durée observée "
               "dès que vous changez une pièce pour usure.")
    st.subheader("Historique")
    annulees = {l["contenu"]["ligne"] for l in LIGNES if l["type"] == "annulation"}
    confirme = {l["contenu"]["ligne"]: l["auteur"] for l in LIGNES if l["type"] == "confirmation"}
    if not LIGNES:
        st.info("Carnet vide. Commencez par une intervention ou un trajet.")
    for l in reversed(LIGNES):
        k, n = l["contenu"], l["numero"]
        if l["type"] in ("confirmation", "annulation"):
            continue
        titre = {"intervention": f"🔧 {k.get('action', '')} : {', '.join(k.get('organes', []))}",
                 "trajet": f"🚲 Trajet de {k.get('km')} km", "calage": "📐 Calage du modèle",
                 "can": "🔌 Trames CAN identifiées"}.get(l["type"], l["type"])
        niveau = (f"confirmé par {confirme[n]}" if n in confirme
                  else "signé (professionnel)" if l["role"] == "professionnel" else "déclaré")
        with st.expander(f"{l['date_utc'][:10]} · {titre}" + (" · ANNULÉ" if n in annulees else "")):
            st.caption(f"Ligne {n} · {l['date_utc']} · {l['auteur']} · {niveau}")
            if l["type"] == "intervention":
                if k.get("compteur_km") is not None:
                    st.write(f"Compteur : {k['compteur_km']} km")
                if k.get("note"):
                    st.write(k["note"])
                if k.get("pieces"):
                    st.dataframe(pd.DataFrame(k["pieces"]), hide_index=True, width="stretch")
                g, d = st.columns(2)
                for col, u in ((g, "avant"), (d, "après")):
                    for f in l["fichiers"]:
                        if f["usage"] == u:
                            col.image(stockage().lire(f["chemin"]), caption=u.capitalize())
                for f in l["fichiers"]:
                    if f["usage"] == "voix":
                        st.audio(stockage().lire(f["chemin"]))
            else:
                st.json(k, expanded=False)
            if n not in annulees:
                x, y = st.columns(2)
                if l["auteur"] != QUI and n not in confirme and x.button("Confirmer", key=f"c{n}"):
                    enregistrer("confirmation", {"ligne": n})
                if l["auteur"] == QUI and y.button("Annuler cette ligne", key=f"a{n}",
                                                   help="La ligne reste visible, marquée annulée."):
                    enregistrer("annulation", {"ligne": n})


def page_intervention():
    st.title("Nouvelle intervention")
    v = st.session_state.get("version", 0)
    k_texte, k_org, k_act, k_km, k_pre = (f"{x}{v}" for x in ("texte", "org", "act", "km", "pre"))

    def remplir():
        r = voix.comprendre(st.session_state.get(k_texte, ""))
        st.session_state[k_org] = r["organes"]
        if r["action"]:
            st.session_state[k_act] = r["action"]
        if r["km"] is not None:
            st.session_state[k_km] = r["km"]
        st.session_state[k_pre] = r["pieces"]

    st.subheader("1. Racontez")
    son = st.audio_input("Dictez ce que vous avez fait", key=f"son{v}")
    if son and S.get("albert_cle"):
        def dicter():
            try:
                st.session_state[k_texte] = voix.transcrire(son.getvalue(), S["albert_cle"])
                remplir()
            except Exception as e:
                st.session_state.erreur_voix = str(e)
        st.button("Transcrire et pré-remplir", on_click=dicter)
        if "erreur_voix" in st.session_state:
            st.error(f"Transcription impossible : {st.session_state.pop('erreur_voix')}. Tapez le texte ci-dessous.")
    elif son:
        st.info("Pas de clé Albert dans les secrets : l'enregistrement peut être gardé, mais pas transcrit.")
    st.text_area("Texte (modifiable)", key=k_texte,
                 placeholder="J'ai changé la chaîne et contrôlé les freins, 1250 km au compteur.")
    st.button("Pré-remplir depuis le texte", on_click=remplir)

    st.subheader("2. Vérifiez")
    action = st.selectbox("Action", ["Contrôle", "Réglage", "Réparation", "Remplacement"], key=k_act)
    organes = st.multiselect("Organes concernés", list(usure.ORGANES), key=k_org)
    km = st.number_input("Compteur (km)", min_value=0, step=1, value=None, key=k_km)
    st.write("**Pièces changées**")
    depart = pd.DataFrame([{"organe": o, "reference": "", "quantite": 1, "etat": "neuve", "motif": "usure",
                            "cout_eur": None} for o in st.session_state.get(k_pre, [])],
                          columns=["organe", "reference", "quantite", "etat", "motif", "cout_eur"])
    pieces = st.data_editor(
        depart, num_rows="dynamic", hide_index=True, width="stretch",
        key=f"pieces{v}{'|'.join(st.session_state.get(k_pre, []))}",
        column_config={
            "organe": st.column_config.SelectboxColumn("Organe", options=list(usure.ORGANES), required=True),
            "reference": st.column_config.TextColumn("Marque, référence"),
            "quantite": st.column_config.NumberColumn("Qté", min_value=1, step=1, default=1),
            "etat": st.column_config.SelectboxColumn("Pièce posée", options=["neuve", "réemploi", "reconditionnée"], default="neuve"),
            "motif": st.column_config.SelectboxColumn("Motif", options=["usure", "casse ou choc", "préventif"], default="usure"),
            "cout_eur": st.column_config.NumberColumn("Coût (€)", min_value=0.0)})

    st.subheader("3. Photos")
    types = ["jpg", "jpeg", "png", "webp"]
    g, d = st.columns(2)
    avant = g.file_uploader("Avant", types, accept_multiple_files=True, key=f"av{v}")
    apres = d.file_uploader("Après", types, accept_multiple_files=True, key=f"ap{v}")
    garder = st.checkbox("Garder aussi l'enregistrement vocal", value=False, key=f"garder{v}",
                         help="Une voix est une donnée personnelle : le texte suffit en général.")
    if st.button("Enregistrer dans le carnet", type="primary", width="stretch"):
        liste = [{c: (None if pd.isna(x) else x) for c, x in r.items()}
                 for r in pieces.to_dict("records") if isinstance(r["organe"], str) and r["organe"]]
        tous = list(dict.fromkeys(organes + [p["organe"] for p in liste]))
        if not tous:
            st.error("Choisissez au moins un organe.")
        elif action == "Remplacement" and not liste:
            st.error("Indiquez la pièce changée : c'est elle qui remet le compteur d'usure à zéro.")
        else:
            try:
                fichiers = [("avant", "jpg", photo(f)) for f in avant] + [("après", "jpg", photo(f)) for f in apres]
            except Exception:
                st.error("Une des photos est illisible.")
                return
            if garder and son:
                fichiers.append(("voix", "wav", son.getvalue()))
            enregistrer("intervention", {"action": action, "organes": tous, "pieces": liste, "compteur_km": km,
                                         "note": st.session_state.get(k_texte, "").strip()}, fichiers)


def page_trajet():
    st.title("Ajouter un trajet")
    st.write("Zip de l'application **Sensor Logger** (Location, Accelerometer, Gravity), fichier GPX, "
             "ou CSV avec les colonnes `t`, `vitesse_kmh`, `altitude`.")
    f = st.file_uploader("Trajet", ["zip", "gpx", "csv"], key=f"tr{st.session_state.get('version', 0)}")
    with open("exemples/trajet_fictif.zip", "rb") as ex:
        st.download_button("Télécharger un trajet fictif pour essayer", ex.read(), "trajet_fictif.zip")
    if not f:
        return
    unite = st.radio("Unité de l'accéléromètre", ["auto", "m/s²", "g"], horizontal=True,
                     help="« auto » s'appuie sur Gravity.csv, sinon suppose des m/s².")
    try:
        tr = trajet.lire(f.name, f.getvalue(), unite)
        b, c = modele.bilan(tr["t"], tr["v"], tr["alt"], P), trajet.chocs(tr)
    except Exception as e:
        st.error(f"Trajet illisible : {e}")
        return
    st.session_state.ref_can = (tr["t"], tr["v"] * 3.6)
    courbe = b.pop("courbe")
    m = st.columns(4)
    m[0].metric("Distance", f"{b['km']:.1f} km")
    m[1].metric("Batterie (modèle)", f"{b['energie_moteur_wh']:.0f} Wh")
    m[2].metric("Freinage", f"{b['freinage_kj']:.0f} kJ")
    m[3].metric("Choc le plus fort", f"{c['pic_g']} g" if c else "–")
    fig = go.Figure(go.Scatter(x=courbe["t"], y=courbe["v_kmh"], name="Vitesse", line_color="#2563eb"))
    if c and c["plus_forts"]:
        fig.add_scatter(x=[e["t"] for e in c["plus_forts"]], y=[e["vitesse_kmh"] for e in c["plus_forts"]],
                        mode="markers+text", text=[f"{e['pic_g']} g" for e in c["plus_forts"]],
                        textposition="top center", name="Chocs", marker=dict(color="#dc2626", size=10))
    fig.update_layout(height=300, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="secondes",
                      yaxis_title="km/h", legend=dict(orientation="h", y=1.15))
    st.plotly_chart(fig, width="stretch")
    st.write("**Batterie lue sur l'afficheur** (facultatif)")
    x, y = st.columns(2)
    d0 = x.number_input("Départ (%)", 0, 100, value=None)
    d1 = y.number_input("Arrivée (%)", 0, 100, value=None)
    b["cycles"] = round(b["energie_moteur_wh"] / P["capacite_wh"], 4)
    if d0 is not None and d1 is not None and d0 > d1:
        b["soc_depart"], b["soc_arrivee"], b["cycles"] = d0, d1, round((d0 - d1) / 100, 4)
        if d0 - d1 >= 10 and b["energie_moteur_wh"] > 0:
            b["ecart_energie"] = round((d0 - d1) / 100 * P["capacite_wh"] / b["energie_moteur_wh"], 2)
            st.write(f"Consommation réelle / modèle : **{b['ecart_energie']}**. Ce rapport compte surtout par son "
                     "évolution : s'il monte, cherchez un pneu dégonflé, un frein qui frotte ou une batterie fatiguée.")
        else:
            st.caption("Il faut au moins 10 points de batterie d'écart pour comparer au modèle.")
    b["compteur_km"] = st.number_input("Compteur du véhicule à l'arrivée (km, facultatif)", min_value=0, step=1, value=None,
                                       help="Permet de compter aussi les trajets que vous n'avez pas enregistrés.")
    b["chocs"], b["debut"], b["source_sha256"] = c, tr["debut"], empreinte(f.getvalue())
    if any(l["contenu"].get("source_sha256") == b["source_sha256"] for l in usure.lignes_actives(LIGNES)
           if l["type"] == "trajet"):
        st.error("Ce trajet est déjà dans le carnet.")
    elif st.button("Ajouter au carnet", type="primary", width="stretch"):
        enregistrer("trajet", b)
    st.caption("Seul ce résumé est conservé. Aucune position n'est enregistrée.")


def page_modele():
    st.title("Modèle du véhicule")
    a, b = st.tabs(["Simuler", "Caler sur un essai"])
    with a:
        choix = st.multiselect("Comparer", ids, default=[veh], format_func=lambda i: VEHICULES[i]["nom"])
        c = st.columns(4)
        km = c[0].number_input("Distance (km)", 1.0, 50.0, 5.0)
        vit = c[1].number_input("Vitesse (km/h)", 10, 80, 24)
        pente = c[2].number_input("Pente (%)", 0.0, 12.0, 0.0)
        arr = c[3].number_input("Arrêts par km", 0.0, 10.0, 1.0)
        res, fig = [], go.Figure()
        for i in choix:
            p = P if i == veh else VEHICULES[i]
            try:
                t, v, z = modele.simuler(p, km, vit, pente / 100, arr)
            except ValueError as e:
                st.warning(f"{p['nom']} : {e}")
                continue
            r = modele.bilan(t, v, z, p)
            fig.add_scatter(x=t, y=v * 3.6, name=p["nom"])
            res.append({"Véhicule": p["nom"], "Batterie (Wh/km)": round(r["energie_moteur_wh"] / km, 1),
                        "Freinage (kJ/km)": round(r["freinage_kj"] / km, 1), "Durée (min)": r["duree_min"],
                        "Autonomie (km)": round(P["capacite_wh"] / r["energie_moteur_wh"] * km) if i == veh
                        else round(p["capacite_wh"] / r["energie_moteur_wh"] * km)} if r["energie_moteur_wh"] else {})
        if res:
            st.dataframe(pd.DataFrame(res), hide_index=True, width="stretch")
            fig.update_layout(height=280, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="secondes",
                              yaxis_title="km/h", legend=dict(orientation="h", y=1.2))
            st.plotly_chart(fig, width="stretch")
        st.caption("Les véhicules « type » portent des valeurs génériques à remplacer dans vehicules.json.")
        with st.expander(f"Paramètres utilisés pour {veh}"):
            st.json(P)
    with b:
        st.write("Sur une route plate et sans circulation, lancez-vous à 22-25 km/h puis **ne pédalez plus et "
                 "ne freinez plus**. Refaites-le aussitôt **dans l'autre sens**, pour annuler la pente et le vent.")
        f = st.file_uploader("Trajet contenant les deux essais", ["zip", "gpx", "csv"], key="calage")
        if not f:
            return
        try:
            tr = trajet.lire(f.name, f.getvalue())
        except Exception as e:
            st.error(f"Trajet illisible : {e}")
            return
        fig = go.Figure(go.Scatter(x=tr["t"], y=tr["v"] * 3.6))
        fig.update_layout(height=260, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="secondes", yaxis_title="km/h")
        st.plotly_chart(fig, width="stretch")
        fin, essais = float(tr["t"][-1]), []
        for nom in ("Aller", "Retour"):
            d = st.slider(f"{nom} : début et fin de la roue libre (s)", 0.0, fin, (0.0, fin), step=1.0)
            q = (tr["t"] >= d[0]) & (tr["t"] <= d[1])
            essais.append((tr["t"][q], tr["v"][q]))
        poids = st.number_input("Votre poids avec sac et vêtements (kg)", 30, 200, int(P["masse_personne"]))
        if st.button("Calculer"):
            try:
                st.session_state.cal = {**modele.caler_roue_libre(essais, {**P, "masse_personne": poids}),
                                        "masse_personne": poids}
            except Exception as e:
                st.session_state.pop("cal", None)
                st.error(f"Calage impossible : {e}")
        if "cal" in st.session_state:
            r = st.session_state.cal
            st.write(f"Roulement : **{r['crr']}** · Air (surface × Cx) : **{r['cda']} m²**")
            if not (0.003 < r["crr"] < 0.02 and 0.3 < r["cda"] < 1.2):
                st.warning("Valeurs inhabituelles pour un VAE : refaites plutôt l'essai.")
            if st.button("Utiliser ces valeurs pour ce véhicule"):
                enregistrer("calage", {"parametres": st.session_state.pop("cal")})


def page_can():
    st.title("Trouver les trames CAN")
    st.write("Donnez un enregistrement CAN et le trajet du téléphone fait **en même temps**. L'outil cherche "
             "quelle trame suit la vitesse, puis laquelle suit la batterie. Il lit un fichier : rien n'est envoyé au vélo.")
    f = st.file_uploader("Enregistrement CAN (candump ou CSV temps, id, donnees)", ["log", "txt", "csv"])
    tf = st.file_uploader("Trajet du téléphone au même moment", ["zip", "gpx", "csv"], key="refcan")
    with open("exemples/can_fictif.log", "rb") as ex:
        st.download_button("Télécharger un CAN fictif (va avec le trajet fictif)", ex.read(), "can_fictif.log")
    x, y = st.columns(2)
    d0 = x.number_input("Batterie au départ (%)", 0, 100, 88)
    d1 = y.number_input("Batterie à l'arrivée (%)", 0, 100, 79)
    if f and tf and st.button("Chercher", type="primary"):
        try:
            d = can_outil.lire(f.getvalue())
            tr = trajet.lire(tf.name, tf.getvalue())
            with st.spinner("Comparaison de toutes les trames…"):
                st.session_state.can = (can_outil.chercher_vitesse(d, tr["t"], tr["v"] * 3.6),
                                        can_outil.chercher_soc(d, d0, d1), d["id"].nunique())
        except Exception as e:
            st.error(f"Analyse impossible : {e}")
    if "can" not in st.session_state:
        return
    vit, soc, nb = st.session_state.can
    st.write(f"{nb} identifiants différents sur le bus.")
    voir = lambda c: pd.DataFrame(c[:5]).assign(id=lambda q: q["id"].map(lambda i: f"0x{i:X}"))
    sig = []
    st.subheader("Vitesse")
    if vit:
        st.dataframe(voir(vit), hide_index=True, width="stretch")
        if abs(vit[0]["correlation"]) >= 0.95:
            sig.append(("Vitesse", "km/h", vit[0]))
        else:
            st.warning("Corrélation trop faible pour conclure. Roulez plus longtemps en variant la vitesse.")
    else:
        st.warning("Aucune trame ne suit la vitesse.")
    st.subheader("Batterie")
    if soc:
        st.dataframe(voir(soc), hide_index=True, width="stretch")
        sig.append(("SOC", "%", soc[0]))
        if len(soc) > 1:
            st.warning("Plusieurs candidats : refaites un essai avec une autre plage de batterie.")
    else:
        st.warning("Aucun candidat. Videz au moins 10 points de batterie pendant l'essai.")
    if sig:
        st.download_button("Télécharger le fichier DBC", can_outil.dbc(sig), f"{veh}.dbc")
        if st.button("Noter ces trames dans le carnet"):
            enregistrer("can", {"signaux": [{"nom": n, "unite": u, **c} for n, u, c in sig]})


def page_preuve():
    st.title("Preuve et export")
    if st.button("Vérifier tout le carnet", type="primary"):
        with st.spinner("Recalcul de toutes les empreintes…"):
            pb = J.verifier()
        if pb:
            for x in pb:
                st.error(x)
        else:
            st.success(f"{len(LIGNES)} lignes intactes, photos comprises.")
    st.write("**Horodatage par un tiers** : envoie la seule empreinte de la dernière ligne au service gratuit "
             "freeTSA. Il date d'un coup tout le carnet jusque-là.")
    if st.button("Horodater maintenant", disabled=not LIGNES):
        try:
            st.success(f"Carnet daté jusqu'à la ligne {J.horodater()}.")
        except Exception as e:
            st.error(f"Horodatage impossible : {e}")
    st.write(f"{len(stockage().lister(f'horodatages/{veh}'))} horodatage(s) conservé(s).")
    if LIGNES and st.button("Préparer l'export complet"):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            for d in ("journal", "fichiers", "horodatages"):
                for p in stockage().lister(f"{d}/{veh}"):
                    z.writestr(p, stockage().lire(p))
        st.download_button("Télécharger l'export", b.getvalue(), f"carnet_{veh}.zip")
    st.subheader("Étiquette du véhicule")
    base = S.get("adresse_app") or st.text_input("Adresse de votre application", "https://votre-app.streamlit.app")
    url = f"{base.rstrip('/')}/?v={veh}"
    q = io.BytesIO()
    segno.make(url, error="m").save(q, kind="png", scale=8)
    st.image(q.getvalue(), width=220, caption=url)
    st.caption("Imprimez ce QR code, ou écrivez cette adresse dans une étiquette NFC.")


{"Carnet": page_carnet, "Intervention": page_intervention, "Trajet": page_trajet, "Modèle": page_modele,
 "Trames CAN": page_can, "Preuve et export": page_preuve}[page]()
