# MOTEUR EXPERT 
import logging
import math
from datetime import datetime, timedelta, timezone

from app.config.config import get_settings
from app.config.database import get_supabase
from app.services import alerte_expert
from app.services.mesure_service import extraire_grandeurs
from app.websocket.manager import manager

logger = logging.getLogger("terra.moteur") # création du journal de bord pour enregistrer les informations que fait le programme
FRAICHEUR_MESURE_H = 24                    # après 24h sans mesure on signifie une anomalie a l'utilisateur
HORIZON_PLUIE_H = 24                       # prévision de pluie sur 24h
SEUIL_CANICULE_C = 35.0                    # chaleur max
SEUIL_HUMIDITE_AIR_MALADIE = 85.0          # humidité max pour les maladies
MARQUE = "[Moteur expert]"

_colonnes_connues: dict[str, bool] = {}    # petite mémoire,Le moteur va y enregistrer pour eviter de vérifier plusieurs fois la même chose

def _colonne_existe(sb, table: str, colonne: str) -> bool: # on vérifie si les tables et colonnes utiliseés existe en base de données
    cle = f"{table}.{colonne}"
    if cle not in _colonnes_connues:
        try:
            sb.table(table).select(colonne).limit(1).execute()
            _colonnes_connues[cle] = True
        except Exception:
            _colonnes_connues[cle] = False
    return _colonnes_connues[cle]

# 1) CALCULS AGRONOMIQUES (FAO-56)
# Calcul de l'a taille de la racine selon l'age de la plante
def profondeur_racinaire_dynamique(jour_culture: int) -> float:
    """Interpolation linéaire de la profondeur racinaire de la Tomate.
    De 200 mm (semis/repiquage) à 1000 mm (maturité)."""
    # Cycle typique tomate : ~120 jours
    if jour_culture <= 10:
        return 200.0
    elif jour_culture >= 90:
        return 1000.0
    else:
        return 200.0 + (jour_culture - 10) * (800.0 / 80.0)

# La RU (Réserve Utile), c'est la quantité totale d'eau dans le sol.
# La RFU (Réserve Facilement Utilisable), c'est l'eau que la plante peut aspirer.
# Cette fonction calcule la réserve Utilite et la Réserve Facilement Utilisable
def calculer_ru_rfu(sol: dict, prof_racinaire_mm: float) -> tuple[float, float]:
    """Calcule la Réserve Utile (RU) et Facilement Utilisable (RFU) en mm.
    RU = (FC - PWP) * prof_racinaire * densite_apparente / 100
    RFU = p * RU (p = 0.4 pour la tomate)"""
    fc = float(sol.get("capacite_champ", 22.0))
    pwp = float(sol.get("point_fletrissement", 10.0))
    da = float(sol.get("densite_apparente", 1.45))
    
    ru = (fc - pwp) * prof_racinaire_mm * da / 100.0
    rfu = ru * 0.4
    return ru, rfu


# Calcul de l'évaporisation de sol dans le sol en fonction de la chaleur pour savoir combien le sol libère d'eau sous l'effet du soleil
def rayonnement_extraterrestre(latitude_deg: float, jour_julien: int) -> float:
    phi = math.radians(latitude_deg)
    dr = 1 + 0.033 * math.cos(2 * math.pi * jour_julien / 365)
    delta = 0.409 * math.sin(2 * math.pi * jour_julien / 365 - 1.39)
    x = max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta)))
    omega_s = math.acos(x)
    gsc = 0.0820
    ra_mj = (24 * 60 / math.pi) * gsc * dr * (
        omega_s * math.sin(phi) * math.sin(delta)
        + math.cos(phi) * math.cos(delta) * math.sin(omega_s)
    )
    return 0.408 * ra_mj

def et0_hargreaves(tmoy: float, tmin: float, tmax: float, lat: float, jour_julien: int) -> float:
    amplitude = max(1.0, tmax - tmin)
    ra = rayonnement_extraterrestre(lat, jour_julien)
    et0 = 0.0023 * ra * (tmoy + 17.8) * math.sqrt(amplitude)
    return max(0.0, round(et0, 2))

# 2) DONNÉES RÉELLES (Base de données / IoT)

# Récupération du stade du cycle de la plante
def _stade_courant(profils: list[dict], jour_culture: int) -> dict | None:
    if not profils:
        return None
    for p in profils:
        if p.get("debut_jour", 0) <= jour_culture <= p.get("fin_jour", 999):
            return p
    return profils[0] if jour_culture < profils[0].get("debut_jour", 0) else profils[-1]

# Récupération des données collecté par les capteurs 
def _mesures_capteurs(sb, id_parcelle: int) -> dict:
    capteurs = sb.table("capteur").select("id, type").eq("id_parcelle", id_parcelle).eq("etat", "actif").execute().data
    if not capteurs:
        return {"humidite_sol": None, "temperature": None, "humidite_air": None}
    types = {c["id"]: c["type"] for c in capteurs}
    limite = (datetime.now(timezone.utc) - timedelta(hours=FRAICHEUR_MESURE_H)).isoformat()
    mesures = sb.table("mesure").select("id_capteur, donnees, date").in_("id_capteur", list(types)).gte("date", limite).order("date", desc=True).limit(30).execute().data
    
    hum_sol, res = [], {"humidite_sol": None, "temperature": None, "humidite_air": None}
    for m in mesures:
        g = extraire_grandeurs(types.get(m["id_capteur"], ""), m["donnees"])
        if "humidite_sol" in g and len(hum_sol) < 3:
            hum_sol.append(g["humidite_sol"])
        for cle in ("temperature", "humidite_air"):
            if cle in g and res[cle] is None:
                res[cle] = g[cle]
    if hum_sol:
        res["humidite_sol"] = round(sum(hum_sol) / len(hum_sol), 1)
    return res

# Récupération de la donnée météologique depuis l'APi de OpenWeather
def _meteo_24h(sb) -> dict:
    maintenant = datetime.now(timezone.utc)
    horizon = maintenant + timedelta(hours=HORIZON_PLUIE_H)
    prevs = sb.table("meteo_previsions").select("prevu_pour, temperature, pluie_3h").gte("prevu_pour", maintenant.isoformat()).lte("prevu_pour", horizon.isoformat()).order("prevu_pour").execute().data
    if not prevs:
        return {"disponible": False, "tmin": None, "tmax": None, "tmoy": None, "pluie_mm": 0.0}
    temps = [p["temperature"] for p in prevs if p["temperature"] is not None]
    pluie = sum(p["pluie_3h"] or 0.0 for p in prevs)
    return {"disponible": True, "tmin": min(temps), "tmax": max(temps), "tmoy": sum(temps) / len(temps), "pluie_mm": round(pluie, 1)}

def _temperature_actuelle(sb) -> float | None:
    rows = sb.table("meteo_mesures").select("temperature").order("mesure_le", desc=True).limit(1).execute().data
    return rows[0]["temperature"] if rows else None

# 3) FRACTIONNEMENT & VALIDATION AUTOMATIQUE
# A partir du débit de la pompe on fractione l'irrigatiion en plusieurs dose applicable pour ne pas que l'eau ruisselle en grande quatité dans le sol 
def fractionner_irrigation(dose_mm: float, parcelle: dict) -> tuple[str, float]:
    """Divise l'irrigation en cycles si le sol est argilo-sableux (Ferrallitique)
    afin d'éviter le ruissellement.
    Calcule la durée totale à partir du débit goutteur et de la densité."""
    # Surface
    sup_ha = parcelle.get("superficie")
    if not sup_ha or sup_ha <= 0:
        return (f"Apportez {dose_mm} mm d'eau. (Surface inconnue)", dose_mm)
    
    surface_m2 = sup_ha * 10000.0
    litres_total = dose_mm * surface_m2
    
    # Paramètres goutteurs
    debit_lh = float(parcelle.get("debit_goutteur") or 2.0)
    densite = float(parcelle.get("densite_plantation") or 20000)
    goutteurs_par_ha = densite # 1 goutteur par plant
    goutteurs_total = goutteurs_par_ha * sup_ha
    
    debit_total_lh = goutteurs_total * debit_lh
    if debit_total_lh == 0:
        return (f"Apportez {litres_total} Litres (Vérifiez les paramètres de plantation).", dose_mm)
        
    duree_heures = litres_total / debit_total_lh
    duree_min = round(duree_heures * 60)
    
    # Fractionnement (Max 30 min par cycle sur sol ferrallitique pour éviter ruissellement)
    if duree_min > 30:
        nb_cycles = math.ceil(duree_min / 30.0)
        duree_par_cycle = round(duree_min / nb_cycles)
        action = (f"Dose fractionnée requise ({litres_total} Litres au total). "
                  f"Lancez l'irrigation pour un 1er cycle de {duree_par_cycle} minutes. "
                  f"Ne vous inquiétez pas si le sol ne revient pas immédiatement à la normale. "
                  f"{nb_cycles - 1} cycle(s) supplémentaire(s) seront nécessaires aujourd'hui.")
        return action, duree_par_cycle
    else:
        action = f"Lancez l'irrigation pendant {duree_min} minutes ({litres_total} Litres)."
        return action, duree_min

# 4) ANALYSE ET DÉCISION (Boucle Principale)
# Récupère toutes les informations relative a la culture, au sol
def analyser_parcelle(sb, parcelle: dict, profils: list[dict], meteo: dict, sol: dict) -> dict:
    settings = get_settings()
    
    # Contexte
    date_plantation = datetime.fromisoformat(str(parcelle["date_plantation"])).date()
    jour_culture = (datetime.now(timezone.utc).date() - date_plantation).days + 1
    stade = _stade_courant(profils, jour_culture)
    if not stade:
        return {"prescription": None, "etc_mm": None, "et0_mm": None, "duree_min": None}

    kc = float(stade.get("kc") or 1.0)
    prof_racinaire = profondeur_racinaire_dynamique(jour_culture)
    ru, rfu = calculer_ru_rfu(sol, prof_racinaire)
    
    # ETc et Climat
    lat = parcelle.get("lat") or settings.default_lat
    jour_julien = datetime.now(timezone.utc).timetuple().tm_yday
    if meteo["disponible"]:
        tmoy, tmin, tmax = meteo["tmoy"], meteo["tmin"], meteo["tmax"]
    else:
        t_actuelle = _temperature_actuelle(sb) or 28.0
        tmoy, tmin, tmax = t_actuelle, t_actuelle - 4, t_actuelle + 4
        
    et0 = et0_hargreaves(tmoy, tmin, tmax, lat, jour_julien)
    
    # Ajustement ANADER : si T > 35°C, ETc majoré de 15%
    canicule = meteo["tmax"] is not None and meteo["tmax"] >= SEUIL_CANICULE_C
    ajustement = 1.15 if canicule else 1.0
    etc = round(et0 * kc * ajustement, 1)
    pluie = meteo["pluie_mm"]

    # Mesures
    capteurs = _mesures_capteurs(sb, parcelle["id"])
    humidite_volum = capteurs["humidite_sol"]
    
    def presc(action, justification, priorite, duree_min=None):
        return {
            "prescription": {"action": action, "justification": f"{MARQUE} {justification}", "volume_eau": 0.0, "priorite": priorite},
            "etc_mm": etc, "et0_mm": et0, "duree_min": duree_min,
        }

    if humidite_volum is None:
        return presc("Vérifiez les capteurs.", "Aucune mesure récente. Sécurité activée.", "moyenne")

    # GARDE-FOU CAPTEUR DÉBRANCHÉ 
    pwp = float(sol.get("point_fletrissement", 10.0))
    if humidite_volum < (pwp / 2.0): # Si l'humidité est inférieure à la moitié du point de flétrissement (ex: 2%)
        return presc(
            "Vérifiez l'installation du capteur.", 
            f"L'humidité mesurée ({humidite_volum}%) est anormalement basse (terre morte). Le capteur est probablement hors du sol ou défectueux. L'irrigation automatique est bloquée par sécurité.", 
            "haute"
        )

    # Conversion humidité volumétrique (%) en réserve (mm) sur la profondeur racinaire
    reserve_actuelle = (humidite_volum / 100.0) * prof_racinaire * float(sol.get("densite_apparente", 1.45))
    seuil_annulation_pluie = ru - reserve_actuelle
    
    # Décision stricte Bilan Hydrique
    if reserve_actuelle < (ru - rfu):
        # Stress ! Besoin d'irrigation
        if pluie > 0 and pluie >= seuil_annulation_pluie:
            return presc("Aucune irrigation requise.", f"La pluie prévue ({pluie} mm) suffira à restaurer la réserve utile.", "basse")
        
        dose_mm = round(ru - reserve_actuelle + etc - pluie, 1)
        if dose_mm > 0:
            action, duree = fractionner_irrigation(dose_mm, parcelle)
            justif = f"La réserve d'eau du sol ({round(reserve_actuelle)} mm) est sous la RFU. Le stade actuel nécessite {etc} mm/j."
            return presc(action, justif, "haute", duree)
            
    # Sinon, pas d'irrigation
    return {"prescription": None, "etc_mm": etc, "et0_mm": et0, "duree_min": None}

def _detecter_irrigation_automatique(sb, parcelle: dict, meteo_actuelle: dict, sol: dict):
    """
    Détecte une hausse soudaine de l'humidité du sol pour valider automatiquement
    l'irrigation sans intervention manuelle.
    """
    # 1. Obtenir les 2 dernières mesures capacitives espacées d'au moins 30 minutes
    capteurs = sb.table("capteur").select("id").eq("id_parcelle", parcelle["id"]).eq("type", "humidite_sol").execute().data
    if not capteurs:
        return
        
    ids = [c["id"] for c in capteurs]
    mesures = sb.table("mesure").select("donnees, date").in_("id_capteur", ids).order("date", desc=True).limit(5).execute().data
    if len(mesures) < 2:
        return
        
    # On compare la plus récente avec une plus ancienne
    m_recente = extraire_grandeurs("humidite_sol", mesures[0]["donnees"]).get("humidite_sol")
    m_ancienne = extraire_grandeurs("humidite_sol", mesures[-1]["donnees"]).get("humidite_sol")
    
    if m_recente is None or m_ancienne is None:
        return
        
    # Si hausse de +3% d'humidité volumétrique
    if m_recente - m_ancienne >= 3.0:
        pluie = meteo_actuelle.get("pluie_1h", 0)
        # Si pas de pluie, c'est une irrigation
        if pluie == 0:
            # Calculer le volume mm
            prof = 400.0 # valeur moyenne pour l'historique
            da = float(sol.get("densite_apparente", 1.45))
            apport_mm = ((m_recente - m_ancienne) / 100.0) * prof * da
            
            # Mettre à jour la consommation
            eau_utilisee = float(parcelle.get("eau_utilisee") or 0.0) + apport_mm
            sb.table("parcelle").update({"eau_utilisee": eau_utilisee}).eq("id", parcelle["id"]).execute()
            
            # On marque les prescriptions "a_faire" comme "terminee" (ou ignoree)
            anciennes = sb.table("prescription").select("id").eq("id_parcelle", parcelle["id"]).eq("etat", "a_faire").execute().data
            if anciennes:
                sb.table("prescription").update({"etat": "terminee", "volume_eau": apport_mm}).in_("id", [p["id"] for p in anciennes]).execute()
            logger.info(f"Irrigation automatique détectée sur {parcelle['nom']}: {apport_mm} mm apportés.")

# COmmunication avec la base de données
async def executer(ids_parcelles: list[int] | None = None) -> dict:
    sb = get_supabase()
    bilan = {"parcelles_analysees": 0, "prescriptions_creees": 0, "details": []}

    profils = sb.table("profil_culture").select("*").order("debut_jour").execute().data
    sols_data = sb.table("sol").select("*").execute().data
    sols = {s["id"]: s for s in sols_data} if sols_data else {}

    requete = sb.table("parcelle").select("*")
    if ids_parcelles:
        requete = requete.in_("id", ids_parcelles)
    parcelles = requete.execute().data

    meteo = _meteo_24h(sb)
    # Météo actuelle pour détection de pluie
    meteo_actuelle_rows = sb.table("meteo_mesures").select("pluie_1h").order("mesure_le", desc=True).limit(1).execute().data
    meteo_act = meteo_actuelle_rows[0] if meteo_actuelle_rows else {"pluie_1h": 0}

    for parcelle in parcelles:
        bilan["parcelles_analysees"] += 1
        try:
            sol = sols.get(parcelle.get("id_sol"), {})
            _detecter_irrigation_automatique(sb, parcelle, meteo_act, sol)
            resultat = analyser_parcelle(sb, parcelle, profils, meteo, sol)

            if resultat["etc_mm"] is not None:
                try:
                    sb.table("parcelle").update({"evaporation_mm": resultat["etc_mm"]}).eq("id", parcelle["id"]).execute()
                    parcelle["evaporation_mm"] = resultat["etc_mm"]
                    await manager.broadcast({"type": "parcelle_update", "data": parcelle})
                except Exception:
                    pass

            anciennes = sb.table("prescription").select("id, justification, action, priorite").eq("id_parcelle", parcelle["id"]).eq("etat", "a_faire").execute().data
            actives_moteur = [p for p in anciennes if (p["justification"] or "").startswith(MARQUE)]

            prescription = resultat["prescription"]
            if prescription is None:
                if actives_moteur:
                    sb.table("prescription").update({"etat": "ignoree"}).in_("id", [p["id"] for p in actives_moteur]).execute()
                continue

            stable = any(a["action"] == prescription["action"] and a["justification"] == prescription["justification"] for a in actives_moteur)
            if stable:
                continue

            if actives_moteur:
                sb.table("prescription").update({"etat": "ignoree"}).in_("id", [p["id"] for p in actives_moteur]).execute()

            ligne = {
                "id_parcelle": parcelle["id"],
                "date": datetime.now(timezone.utc).date().isoformat(),
                "etat": "a_faire",
                **prescription,
            }
            if resultat.get("duree_min") is not None and _colonne_existe(sb, "prescription", "duree_irrigation_minutes"):
                ligne["duree_irrigation_minutes"] = resultat["duree_min"]

            insere = sb.table("prescription").insert(ligne).execute().data[0]
            await manager.broadcast({"type": "prescription_update", "data": insere})
            bilan["prescriptions_creees"] += 1
        except Exception as exc:
            logger.warning("Erreur Moteur Expert sur %s: %s", parcelle.get("nom"), exc)

    return bilan
