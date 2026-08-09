import json
import os
import google.generativeai as genai

# Ce fichier est l'ANCIENNE version du moteur expert (qui utilisait l'IA Gemini).
# Il a été sauvegardé ici à titre d'archive, mais n'est plus utilisé par l'application.
# Le VRAI moteur expert déterministe se trouve dans moteur_expert.py.

genai.configure(api_key=os.environ.get("GEMINI_API_KEY", ""))

def generer_prescription_ia(parcelle, capteurs, meteo, profils_culture):
    """
    Ancienne logique IA qui générait des recommandations sous forme de pourcentages 
    (ex: +20% d'eau) de manière non-déterministe.
    """
    prompt = f"""
    En tant qu'expert agronome, analyse ces données :
    - Parcelle: {parcelle}
    - Capteurs: {capteurs}
    - Météo: {meteo}
    
    Donne une recommandation d'irrigation.
    """
    try:
        model = genai.GenerativeModel("gemini-1.5-flash")
        response = model.generate_content(prompt)
        return {
            "recommandation": response.text,
            "action": "irriguer",
            "statut": "en attente"
        }
    except Exception as e:
        return {"erreur": str(e)}
