-- =========================================================================
-- TERRA — Comptabilité continue de l'eau apportée
--
-- Le compteur `parcelle.eau_utilisee` suit désormais l'humidité du sol en
-- CONTINU : toute hausse durable d'humidité correspond à de l'eau réellement
-- apportée (le sol ne se remplit pas tout seul), qu'une irrigation ait été
-- prescrite ou non. Le compteur monte donc PENDANT l'arrosage, et plus
-- seulement une fois la mission terminée.
--
-- Pour compter chaque millimètre UNE SEULE FOIS quel que soit le nombre
-- d'exécutions du moteur, il faut mémoriser le niveau d'humidité jusqu'auquel
-- l'eau a déjà été comptabilisée : c'est le rôle de `humidite_creditee`.
--   - le sol se dessèche → la référence descend avec lui (sans créditer) ;
--   - le sol se recharge → on crédite la hausse depuis la référence.
--
-- Voir docs/MOTEUR_EXPERT.md §9 et services/moteur_expert._crediter_eau_apportee
-- =========================================================================

ALTER TABLE parcelle
ADD COLUMN IF NOT EXISTS humidite_creditee DECIMAL(5,2);

COMMENT ON COLUMN parcelle.humidite_creditee IS
  'Niveau d''humidité du sol (%) jusqu''auquel l''eau apportée a déjà été comptabilisée dans eau_utilisee. Géré par le moteur expert.';

-- Initialisation : NULL = « aucune référence encore posée ». Le moteur la
-- posera à sa prochaine exécution, sans rien créditer ce tour-là.
