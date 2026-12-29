# Système expert
import asyncio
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
MARQUE = ""                                
M2_PAR_HECTARE = 10000.0                   # conversion hectare → m² (alerte conso, voir alerte_expert)
FRACTION_MOUILLEE = 0.30                   # part du sol réellement humectée par le goutte-à-goutte.
SEUIL_APPORT_MIN_POINTS = 1.0              # hausse minimale d'humidité comptabilisée comme apport d'eau 1 point = 1,8 mm
DOSE_MAX_MM = 20.0                         # plafond de sécurité d'UNE dose d'irrigation (mm) — sert de référence à l'alerte 
                                   




_colonnes_connues: dict[str, bool] = {} 
def _colonne_existe(sb, table: str, colonne: str) -> bool: # on vérifie si les tables et colonnes utiliseés existe en base de données
    cle = f"{table}.{colonne}"
    if cle not in _colonnes_connues:
        try:
            sb.table(table).select(colonne).limit(1).execute()
            _colonnes_connues[cle] = True
        except Exception:
            _colonnes_connues[cle] = False
    return _colonnes_connues[cle]





# estimer la profondeur des racines de la culture en fonction du nombre de jours depuis le début de la culture.
def profondeur_racinaire_dynamique(jour_culture: int) -> float:
    if jour_culture <= 10:
        return 200.0
    elif jour_culture >= 90:
        return 1000.0
    else:
        return 200.0 + (jour_culture - 10) * (800.0 / 80.0)

def calculer_ru_rfu(sol: dict, prof_racinaire_mm: float) -> tuple[float, float]:
    fc = float(sol.get("capacite_champ", 22.0)) # capacité au champ
    pwp = float(sol.get("point_fletrissement", 10.0)) # point de fletrissement
    da = float(sol.get("densite_apparente", 1.45)) # la densité 
    
    ru = (fc - pwp) * prof_racinaire_mm * da / 100.0 # réserve utilisable
    rfu = ru * 0.4    # réserve de fonctionnement
    return ru, rfu


# Calcul de l'évaporisation du sol fonction de la chaleur pour savoir combien le sol libère d'eau sous l'effet du soleil
# Quantité d'eau que le sol libère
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
        # FALLBACK: same as frontend _CYCLE_REPLI_BRUT si la table est vide
        profils = [
            {"stade": "Préparation du sol", "debut_jour": 1, "fin_jour": 7, "seuil_bas": 50, "seuil_cible": 65, "kc": 1.0},
            {"stade": "Semis", "debut_jour": 8, "fin_jour": 17, "seuil_bas": 55, "seuil_cible": 70, "kc": 1.0},
            {"stade": "Levée / reprise", "debut_jour": 18, "fin_jour": 25, "seuil_bas": 55, "seuil_cible": 70, "kc": 1.0},
            {"stade": "Croissance végétative", "debut_jour": 26, "fin_jour": 50, "seuil_bas": 52, "seuil_cible": 70, "kc": 1.0},
            {"stade": "Floraison", "debut_jour": 51, "fin_jour": 65, "seuil_bas": 58, "seuil_cible": 75, "kc": 1.0},
            {"stade": "Fructification", "debut_jour": 66, "fin_jour": 85, "seuil_bas": 60, "seuil_cible": 78, "kc": 1.0},
            {"stade": "Maturation", "debut_jour": 86, "fin_jour": 97, "seuil_bas": 50, "seuil_cible": 65, "kc": 1.0},
            {"stade": "Récolte", "debut_jour": 98, "fin_jour": 112, "seuil_bas": 45, "seuil_cible": 60, "kc": 1.0}
        ]
    for p in profils:
        if p.get("debut_jour", 0) <= jour_culture <= p.get("fin_jour", 999):
            return p
    return profils[0] if jour_culture < profils[0].get("debut_jour", 0) else profils[-1]

def stade_actuel(sb, id_parcelle: int) -> dict | None:
    """Récupère le stade actuel pour une parcelle donnée."""
    parcelles = sb.table("parcelle").select("date_plantation").eq("id", id_parcelle).execute().data
    if not parcelles or not parcelles[0].get("date_plantation"):
        return None
    
    date_plantation = datetime.fromisoformat(str(parcelles[0]["date_plantation"]).split("T")[0]).date()
    jour_culture = (datetime.now(timezone.utc).date() - date_plantation).days + 1
    
    profils = sb.table("profil_culture").select("*").order("debut_jour").execute().data
    return _stade_courant(profils, jour_culture)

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
        logger.warning(
            "Aucune prévision météo valide en base (horizon %s h) — moteur en mode dégradé : "
            "ET0 estimée sur la dernière température, pluie non prise en compte. "
            "Vérifiez la synchronisation OpenWeather.", HORIZON_PLUIE_H,
        )
        return {"disponible": False, "tmin": None, "tmax": None, "tmoy": None, "pluie_mm": 0.0}
    temps = [p["temperature"] for p in prevs if p["temperature"] is not None]
    pluie = sum(p["pluie_3h"] or 0.0 for p in prevs)
    return {"disponible": True, "tmin": min(temps), "tmax": max(temps), "tmoy": sum(temps) / len(temps), "pluie_mm": round(pluie, 1)}

def _temperature_actuelle(sb) -> float | None:
    rows = sb.table("meteo_mesures").select("temperature").order("mesure_le", desc=True).limit(1).execute().data
    return rows[0]["temperature"] if rows else None






# 3) FRACTIONNEMENT & VALIDATION AUTOMATIQUE
# A partir du débit de la pompe on fractione l'irrigatiion en plusieurs dose pour ne pas que l'eau ruisselle  dans le sol 
def fractionner_irrigation(dose_mm: float, surface_m2: float, debit_lh: float, cycle_actuel: int, cycles_total: int) -> tuple[str, float, dict]:
    if surface_m2 <= 0:
        return (f"Apportez {dose_mm} mm d'eau. (Surface inconnue)", dose_mm, {})
    
    litres_total = round(dose_mm * surface_m2, 2)
    
    # Lecture du débit de la pompe
    debit_total_lh = debit_lh
    
    duree_heures = litres_total / debit_total_lh
    duree_min_float = duree_heures * 60
    
    parcelle_updates = {}
    
    # Détermination du nombre de cycles selon la surface de la parcelle
    if cycle_actuel == 0:
        if surface_m2 > 5000:
            cycles = 3
        elif surface_m2 >= 1000:
            cycles = 2
        else:
            cycles = 1
            
        cycle_actuel = 1
        cycles_total = cycles
        parcelle_updates = {"irrigation_cycle_actuel": cycle_actuel, "irrigation_cycles_total": cycles_total}
    elif cycle_actuel > 0:
        # On s'assure d'enregistrer l'incrémentation si elle a eu lieu
        parcelle_updates = {"irrigation_cycle_actuel": cycle_actuel, "irrigation_cycles_total": cycles_total}
        
    cycles_restants = (cycles_total - cycle_actuel + 1)
    duree_par_cycle = (duree_min_float / cycles_restants) if cycles_restants > 0 else duree_min_float
    
    restant = cycles_total - cycle_actuel

    


    #------------------------------------------------------------------------------------------------------------------
    # Formatage de la durée (minutes/secondes) pour les petites quantités
    if duree_par_cycle < 1.0:
        d_sec = round(duree_par_cycle * 60)
        txt_duree = f"{d_sec} secondes"
    else:
        d_min = int(duree_par_cycle)
        d_sec = round((duree_par_cycle - d_min) * 60)
        txt_duree = f"{d_min} minute(s)"
        if d_sec > 0:
            txt_duree += f" et {d_sec} secondes"
    
    action = f"Cycle {cycle_actuel}/{cycles_total}, lancez l irrigation pendant {txt_duree}"
        
    return action, round(duree_par_cycle, 2), parcelle_updates
   #------------------------------------------------------------------------------------------------------------------




# 4) ANALYSE ET DÉCISION (Boucle Principale)
# Récupère toutes les informations relative a la culture, au sol
def analyser_parcelle(sb, parcelle: dict, profils: list[dict], meteo: dict, sol: dict, actives_moteur: list[dict]) -> dict:
    settings = get_settings()
    
    # Gestion des cycles d'irrigation
    cycle_actuel = int(parcelle.get("irrigation_cycle_actuel") or 0)
    cycles_total = int(parcelle.get("irrigation_cycles_total") or 0)
    
    # Si on est dans un cycle et qu'il n'y a plus de prescription active (terminée par l'utilisateur)
    if cycle_actuel > 0 and not actives_moteur:
        cycle_actuel += 1
        if cycle_actuel > cycles_total:
            cycle_actuel = 0
            cycles_total = 0
            
    parcelle_updates = {}
    if cycle_actuel != int(parcelle.get("irrigation_cycle_actuel") or 0):
        parcelle_updates = {"irrigation_cycle_actuel": cycle_actuel, "irrigation_cycles_total": cycles_total}
    
    # Contexte
    date_plantation = datetime.fromisoformat(str(parcelle["date_plantation"])).date()
    jour_culture = (datetime.now(timezone.utc).date() - date_plantation).days + 1
    stade = _stade_courant(profils, jour_culture)
    if not stade:
        return {"prescription": None, "etc_mm": None, "et0_mm": None, "duree_min": None, "parcelle_updates": parcelle_updates}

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
    
    if humidite_volum is None:
        return {"prescription": {"action": "Vérifiez les capteurs.", "justification": f"{MARQUE}\nAucune mesure récente. Sécurité activée.", "volume_eau": 0.0, "priorite": "moyenne"}, "etc_mm": etc, "et0_mm": et0, "duree_min": None, "parcelle_updates": parcelle_updates}

    # Seuils métier
    pwp = float(sol.get("point_fletrissement", 10.0))
    fc = float(sol.get("capacite_champ", 22.0))
    seuil_cible = float(stade.get("seuil_cible") or fc)
    seuil_bas = float(stade.get("seuil_bas") or pwp + (fc - pwp) * 0.4)

    # GARDE-FOU CAPTEUR DÉBRANCHÉ
    if humidite_volum < (pwp / 2.0):
        justif = f"L'humidité mesurée ({humidite_volum}%) est anormalement basse (terre morte). Le capteur est probablement hors du sol ou défectueux. L'irrigation est bloquée par sécurité."
        return {"prescription": {"action": "Vérifiez l'installation du capteur.", "justification": f"{MARQUE}\n{justif}", "volume_eau": 0.0, "priorite": "haute"}, "etc_mm": etc, "et0_mm": et0, "duree_min": None, "parcelle_updates": parcelle_updates}

    # Grandeurs physiques (proportionnalité)
    sup_ha = parcelle.get("superficie")
    if sup_ha and sup_ha > 0:
        surface_m2 = sup_ha * 10000.0
    else:
        surface_m2 = parcelle.get("surface", 100.0)

    # Colonne réelle de la table sol : profondeur_racinaire_effective (mm)
    prof_racinaire = float(sol.get("profondeur_racinaire_effective") or 600.0)
    
    # Correction agronomique :
    mm_par_pourcent = (1.0 / 100.0) * prof_racinaire * FRACTION_MOUILLEE
    litres_par_pourcent = mm_par_pourcent * surface_m2
    etc_heure_mm = etc / 24.0 if etc > 0 else 0.1


    #------------------------------------------------------------------------------------------------------------------
    # Calcul de l'Autonomie Hydrique (Chronomètre du Dashboard)
    date_critique = None
    ancienne_date_str = parcelle.get("date_seuil_critique")
    
    if humidite_volum > seuil_bas:
        diff_pct = humidite_volum - seuil_bas
        mm_restant = diff_pct * mm_par_pourcent
        heures_restantes = (mm_restant / etc_heure_mm)
        nouvelle_date_critique = datetime.now(timezone.utc) + timedelta(hours=heures_restantes)
        
        if not ancienne_date_str:
            parcelle_updates["date_seuil_critique"] = nouvelle_date_critique.isoformat()
        else:
            # Mise à jour continue de l'autonomie hydrique
            parcelle_updates["date_seuil_critique"] = nouvelle_date_critique.isoformat()
            
            # On vérifie si l'ancien délai est dépassé
            ancienne_dt = datetime.fromisoformat(ancienne_date_str.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) >= ancienne_dt:
                justif = "Le temps estimé est écoulé, mais le capteur indique toujours un sol humide. Les capteurs sont potentiellement bloqués ou défectueux."
                return {"prescription": {"action": "Vérifiez les capteurs.", "justification": f"{MARQUE}\n{justif}", "volume_eau": 0.0, "priorite": "haute"}, "etc_mm": etc, "et0_mm": et0, "duree_min": None, "parcelle_updates": parcelle_updates}
        
    def presc(action, justification, priorite, duree_min=None, volume_eau=0.0):
        return {
            "prescription": {"action": action, "justification": f"{MARQUE}\n{justification}", "volume_eau": float(volume_eau), "priorite": priorite},
            "etc_mm": etc, "et0_mm": et0, "duree_min": duree_min,
            "parcelle_updates": parcelle_updates
        }
 #------------------------------------------------------------------------------------------------------------------


    # RECOMMANDATIONS MÉTÉO / AIR
    reco_air = ""
    t_air = capteurs.get("temperature")
    h_air = capteurs.get("humidite_air")
    if t_air is not None and h_air is not None:
        if t_air >= SEUIL_CANICULE_C:
            reco_air = f"Forte chaleur a {t_air} degres.\nLa plante transpire beaucoup, surveillez les feuilles."
        elif h_air >= SEUIL_HUMIDITE_AIR_MALADIE:
            reco_air = f"Air tres humide a {h_air} pourcents.\nRisque de maladies."
        else:
            reco_air = f"Climat ambiant sain.\nTemperature {t_air} degres.\nHumidite {h_air} pourcents."

    if humidite_volum > seuil_cible + 2.0:
        if cycle_actuel > 0:
            parcelle_updates.update({"irrigation_cycle_actuel": 0, "irrigation_cycles_total": 0})
        return {"prescription": None, "etc_mm": etc, "et0_mm": et0, "duree_min": None, "parcelle_updates": parcelle_updates}

    # ANALYSE 2 : STRESS HYDRIQUE (Sous le seuil critique)
    elif humidite_volum <= seuil_bas:
        manque_pourcent = seuil_cible - humidite_volum
        dose_mm_theorique = manque_pourcent * mm_par_pourcent
        dose_mm = max(0.0, round(dose_mm_theorique + etc - pluie, 1))
        
        if pluie > 0 and pluie >= dose_mm_theorique:
            return presc("Aucune irrigation requise", f"La pluie prevue couvrira le manque.\n{reco_air}", "basse")
        debit_goutteur_lh = float(parcelle.get("debit_goutteur") or 2.0)
        nb_goutteurs = float(parcelle.get("nombre_plant") or 0)
        if nb_goutteurs <= 0:
            densite = float(parcelle.get("densite_plantation") or 0)
            if densite > 0 and sup_ha and sup_ha > 0:
                nb_goutteurs = densite * sup_ha
        debit_lh = debit_goutteur_lh * nb_goutteurs if nb_goutteurs > 0 else debit_goutteur_lh
        action, duree, modifs = fractionner_irrigation(dose_mm, surface_m2, debit_lh, cycle_actuel, cycles_total)
        parcelle_updates.update(modifs)
        litres_total = round(dose_mm * surface_m2, 2)
        
        justif = (
            f"Pour atteindre la stabilite, il faut remonter de <span style='color: #0ea5e9; font-weight: 600;'>{round(manque_pourcent, 1)} %</span>.\n"
            f"Volume d eau exact requis : <span style='color: #0ea5e9; font-weight: 600;'>{litres_total} Litres</span>."
        )
        
        current_c = modifs.get("irrigation_cycle_actuel", cycle_actuel)
        tot_c = modifs.get("irrigation_cycles_total", cycles_total)

        restants_c = max(1, tot_c - current_c + 1)
        litres_par_cycle = round(litres_total / restants_c, 2)

        gain_humidite = ((litres_par_cycle / surface_m2) / mm_par_pourcent) if surface_m2 > 0 and mm_par_pourcent > 0 else 0
        humidite_attendue = round(humidite_volum + gain_humidite, 1)
        
        cycle_txt = f"le cycle {current_c}"
        justif += f"\nMais {cycle_txt} demande <span style='color: #0ea5e9; font-weight: 600;'>{litres_par_cycle} Litres</span> qui permettront d'atteindre <span style='color: #0ea5e9; font-weight: 600;'>{humidite_attendue} %</span> d'humidite."
        
        restant_c = tot_c - current_c
        if restant_c > 0:
            justif += f"\nIl restera donc {restant_c} cycle(s) d'arrosage dans la journee."
            
        return presc(action.split('.')[0], justif, "haute", duree, litres_par_cycle)
        
    # ANALYSE 3 : ENTRE LES DEUX (Suivi de progression ou confort)
    else:
        # Aucun arrosage requis, le sol est dans la plage optimale.
        if cycle_actuel > 0:
            parcelle_updates.update({"irrigation_cycle_actuel": 0, "irrigation_cycles_total": 0})
        return {"prescription": None, "etc_mm": etc, "et0_mm": et0, "duree_min": None, "parcelle_updates": parcelle_updates}
def _serie_humidite_sol(sb, id_parcelle: int, lignes_max: int = 500) -> list[float]:
    capteurs = (
        sb.table("capteur").select("id")
        .eq("id_parcelle", id_parcelle).eq("type", "humidite_sol").eq("etat", "actif")
        .execute().data
    )
    if not capteurs:
        return []
    ids = [c["id"] for c in capteurs]
    limite = (datetime.now(timezone.utc) - timedelta(hours=FRAICHEUR_MESURE_H)).isoformat()
    rows = (
        sb.table("mesure").select("donnees, date")
        .in_("id_capteur", ids).gte("date", limite)
        .order("date", desc=True).limit(lignes_max).execute().data
    )
    serie = []
    for r in rows:
        v = extraire_grandeurs("humidite_sol", r["donnees"]).get("humidite_sol")
        if v is not None:
            serie.append(v)
    return serie
def _humidite_lissee(serie: list[float]) -> float | None:
    if not serie:
        return None
    trois = serie[:3]
    return round(sum(trois) / len(trois), 1)
def _mm_par_pourcent(sol: dict) -> float:
    """Conversion : 1 point d'humidité → mm de lame d'eau."""
    prof_racinaire = float(sol.get("profondeur_racinaire_effective") or 600.0)
    return (1.0 / 100.0) * prof_racinaire * FRACTION_MOUILLEE
def _surface_m2(parcelle: dict) -> float:
    sup_ha = parcelle.get("superficie")
    return (sup_ha * 10000.0) if sup_ha and sup_ha > 0 else float(parcelle.get("surface", 100.0))

def _crediter_eau_apportee(sb, parcelle: dict, sol: dict, humidite: float | None, pluie_1h) -> float:
    if humidite is None:
        return 0.0
    if not _colonne_existe(sb, "parcelle", "humidite_creditee"):
        logger.warning(
            "Comptabilité de l'eau inactive sur %s : colonne parcelle.humidite_creditee "
            "absente — exécutez db/migration_eau_utilisee.sql.", parcelle.get("nom"),
        )
        return 0.0

    reference = parcelle.get("humidite_creditee")

    # Première observation : on pose la référence, sans rien créditer.
    if reference is None:
        sb.table("parcelle").update({"humidite_creditee": humidite}).eq("id", parcelle["id"]).execute()
        parcelle["humidite_creditee"] = humidite
        return 0.0

    reference = float(reference)

    # Le sol se dessèche : la référence suit la descente (aucun crédit).
    if humidite < reference:
        sb.table("parcelle").update({"humidite_creditee": humidite}).eq("id", parcelle["id"]).execute()
        parcelle["humidite_creditee"] = humidite
        return 0.0

    montee = humidite - reference
    if montee < SEUIL_APPORT_MIN_POINTS:
        return 0.0  # bruit de mesure, pas un apport d'eau

    # Pluie en cours : le sol se remplit, mais ce n'est pas de l'eau apportée.
    if (pluie_1h or 0) > 0:
        sb.table("parcelle").update({"humidite_creditee": humidite}).eq("id", parcelle["id"]).execute()
        parcelle["humidite_creditee"] = humidite
        return 0.0

    apport_l = round(montee * _mm_par_pourcent(sol) * _surface_m2(parcelle), 2)
    eau_utilisee = round(float(parcelle.get("eau_utilisee") or 0.0) + apport_l, 1)
    sb.table("parcelle").update(
        {"eau_utilisee": eau_utilisee, "humidite_creditee": humidite}
    ).eq("id", parcelle["id"]).execute()
    parcelle["eau_utilisee"] = eau_utilisee
    parcelle["humidite_creditee"] = humidite

    logger.info(
        "Eau apportée sur %s : %.1f%% → %.1f%% (+%.1f point) = %s L (total %s L).",
        parcelle["nom"], reference, humidite, montee, apport_l, eau_utilisee,
    )
    return apport_l
def _detecter_irrigation_automatique(sb, parcelle: dict, meteo_actuelle: dict, sol: dict, stade: dict | None, serie: list[float] | None = None) -> float:

    if not stade:
        return 0.0
    seuil_bas = float(stade.get("seuil_bas") or 0)
    if seuil_bas <= 0:
        return 0.0

    if serie is None:
        serie = _serie_humidite_sol(sb, parcelle["id"])
    if len(serie) < 2:
        return 0.0
    h_actuelle = serie[0]

    # 1. Le sol doit avoir QUITTÉ la zone rouge (sinon l'irrigation n'est
    #    pas terminée : on attend qu'il repasse au-dessus du seuil bas).
    if h_actuelle <= seuil_bas:
        return 0.0

    # 2. Une irrigation devait être faite (ancre : une validation par épisode).
    anciennes = (
        sb.table("prescription").select("id, volume_eau")
        .eq("id_parcelle", parcelle["id"]).eq("etat", "a_faire")
        .order("cree_le", desc=True).execute().data
    )
    if not anciennes:
        return 0.0

    # 3. Sans pluie en cours — sinon la remontée vient du ciel, pas du goutteur.
    if (meteo_actuelle.get("pluie_1h") or 0) > 0:
        return 0.0

    # 4. Point de départ = minimum de l'épisode rouge qui vient de se terminer.
    #    On remonte le temps : on saute la remontée récente (au-dessus du
    #    seuil), on relève le minimum de la plongée, on s'arrête dès que le
    #    sol était de nouveau au-dessus du seuil (début de l'épisode).
    h_min = None
    for v in serie:
        if v <= seuil_bas:
            h_min = v if h_min is None else min(h_min, v)
        elif h_min is not None:
            break
    if h_min is None:
        return 0.0  # aucun passage en zone rouge dans la fenêtre observée

    montee = h_actuelle - h_min
    if montee <= 0:
        return 0.0

    # Volume attribué à cette irrigation (pour l'historique), avec exactement
    # la même conversion que la prescription.
    apport_l = round(montee * _mm_par_pourcent(sol) * _surface_m2(parcelle), 2)

    # Borné par le volume prescrit : une mission ne peut pas afficher plus
    # d'eau que ce qui avait été demandé.
    vol_prescrit = float(anciennes[0].get("volume_eau") or 0.0)
    if vol_prescrit > 0:
        apport_l = min(apport_l, vol_prescrit)

    # Mission accomplie : état « faite » (visible dans l'historique). Les
    # éventuelles autres prescriptions en attente sont soldées à 0 L pour
    # que l'historique ne compte pas la même irrigation plusieurs fois.
    aujourd_hui = datetime.now(timezone.utc).date().isoformat()
    sb.table("prescription").update(
        {"etat": "faite", "date_faite": aujourd_hui, "volume_eau": apport_l}
    ).eq("id", anciennes[0]["id"]).execute()
    autres = [p["id"] for p in anciennes[1:]]
    if autres:
        sb.table("prescription").update(
            {"etat": "faite", "date_faite": aujourd_hui, "volume_eau": 0}
        ).in_("id", autres).execute()

    logger.info(
        "Irrigation reconnue sur %s : remontée %.1f%% → %.1f%% (seuil bas %.1f%%), mission close (%s L).",
        parcelle["nom"], h_min, h_actuelle, seuil_bas, apport_l,
    )
    return apport_l





_VERROU_EXECUTION = asyncio.Lock() # Exécution une seule fois

async def executer(ids_parcelles: list[int] | None = None) -> dict:
    async with _VERROU_EXECUTION:
        return await _executer(ids_parcelles)


async def _executer(ids_parcelles: list[int] | None = None) -> dict:
    sb = get_supabase()
    bilan = {"parcelles_analysees": 0, "prescriptions_creees": 0, "details": []}

    profils = await asyncio.to_thread(
        lambda: sb.table("profil_culture").select("*").order("debut_jour").execute().data
    )
    sols_data = await asyncio.to_thread(lambda: sb.table("sol").select("*").execute().data)
    sols = {s["id"]: s for s in sols_data} if sols_data else {}

    def _charger_parcelles():
        requete = sb.table("parcelle").select("*")
        if ids_parcelles:
            requete = requete.in_("id", ids_parcelles)
        return requete.execute().data
    parcelles = await asyncio.to_thread(_charger_parcelles)

    meteo = await asyncio.to_thread(_meteo_24h, sb)
    meteo_actuelle_rows = await asyncio.to_thread(
        lambda: sb.table("meteo_mesures").select("pluie_1h").order("mesure_le", desc=True).limit(1).execute().data
    )
    meteo_act = meteo_actuelle_rows[0] if meteo_actuelle_rows else {"pluie_1h": 0}

    for parcelle in parcelles:
        bilan["parcelles_analysees"] += 1
        try:
            sol = sols.get(parcelle.get("id_sol"), {})

            # Stade en cours : la détection d'irrigation a besoin du seuil bas
            date_plantation = datetime.fromisoformat(str(parcelle["date_plantation"])).date()
            jour_culture = (datetime.now(timezone.utc).date() - date_plantation).days + 1
            stade_courant = _stade_courant(profils, jour_culture)

            # Une seule lecture des mesures pour les deux traitements.
            serie_sol = await asyncio.to_thread(_serie_humidite_sol, sb, parcelle["id"])

            # 1) COMPTABILITÉ DE L'EAU : toute hausse d'humidité = eau apportée
            apport_l = await asyncio.to_thread(
                _crediter_eau_apportee, sb, parcelle, sol,
                _humidite_lissee(serie_sol), meteo_act.get("pluie_1h"),
            )
            # 2) VALIDATION DE LA MISSION : le sol a quitté la zone rouge.
            mission_close = await asyncio.to_thread(
                _detecter_irrigation_automatique, sb, parcelle, meteo_act, sol, stade_courant, serie_sol
            )
            if apport_l:
                # Compteur d'eau mis à jour : les dashboards ouverts le voient tout de suite.
                await manager.broadcast({"type": "parcelle_update", "data": parcelle})
            if mission_close:
                await manager.broadcast({"type": "prescription_update", "data": {"id_parcelle": parcelle["id"]}})
            anciennes = await asyncio.to_thread(
                lambda: sb.table("prescription").select("id, justification, action, priorite, etat").eq("id_parcelle", parcelle["id"]).in_("etat", ["a_faire", "en_cours"]).execute().data
            )
            actives_moteur = [p for p in anciennes if (p["justification"] or "").startswith(MARQUE)]

            resultat = await asyncio.to_thread(
                analyser_parcelle, sb, parcelle, profils, meteo, sol, actives_moteur
            )

            # Application des mises à jour de la parcelle (cycles, etc, et chrono)
            p_updates = resultat.get("parcelle_updates", {})
            if resultat["etc_mm"] is not None:
                p_updates["evaporation_mm"] = resultat["etc_mm"]

            if p_updates:
                try:
                    await asyncio.to_thread(
                        lambda: sb.table("parcelle").update(p_updates).eq("id", parcelle["id"]).execute()
                    )
                    for k, v in p_updates.items():
                        parcelle[k] = v
                    await manager.broadcast({"type": "parcelle_update", "data": parcelle})
                except Exception as e:
                    logger.error(f"Erreur update parcelle: {e}")


            prescription = resultat["prescription"]
            if prescription is None:
                if actives_moteur:
                    await asyncio.to_thread(
                        lambda: sb.table("prescription").update({"etat": "ignoree"}).in_("id", [p["id"] for p in actives_moteur]).execute()
                    )
                    await manager.broadcast({"type": "prescription_update", "data": {"id_parcelle": parcelle["id"]}})
                continue

            stable = any(a["action"] == prescription["action"] and a["justification"] == prescription["justification"] for a in actives_moteur)
            if stable:
                continue

            if actives_moteur:
                await asyncio.to_thread(
                    lambda: sb.table("prescription").update({"etat": "ignoree"}).in_("id", [p["id"] for p in actives_moteur]).execute()
                )

            ligne = {
                "id_parcelle": parcelle["id"],
                "date": datetime.now(timezone.utc).date().isoformat(),
                "etat": "a_faire",
                **prescription,
            }
            if resultat.get("duree_min") is not None and await asyncio.to_thread(
                _colonne_existe, sb, "prescription", "duree_irrigation_minutes"
            ):
                ligne["duree_irrigation_minutes"] = resultat["duree_min"]

            insere = (await asyncio.to_thread(
                lambda: sb.table("prescription").insert(ligne).execute()
            )).data[0]
            await manager.broadcast({"type": "prescription_update", "data": insere})
            bilan["prescriptions_creees"] += 1
        except Exception as exc:
            logger.warning("Erreur Moteur Expert sur %s: %s", parcelle.get("nom"), exc)

    return bilan
