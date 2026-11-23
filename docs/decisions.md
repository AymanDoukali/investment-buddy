# Décisions

Format : date, décision, raison. Les décisions de départ viennent de `CLAUDE.md` section 2.

## 2026-11-23 — Décisions de départ

- Projet repris de zéro, un seul pipeline appuyé sur LLM, sans stratégie systématique séparée. Raison : rester simple et traçable.
- Pas de backtest pour l'instant. Raison : pas d'accès aux fondamentaux historiques.
- Pas d'exécution automatique d'ordres. Raison : je valide et passe les ordres moi-même sur IG.
- Les snapshots IG sont la source de vérité du portefeuille. Raison : l'API publique IG ne prend pas en charge les comptes au comptant.
- Stack : Python, uv + venv, Streamlit (pas de FastAPI au MVP), SQLite, Parquet pour le cache de marché (DuckDB optionnel), Pydantic, Plotly, Playwright pour IG. Raison : stack minimale pour un usage personnel.
- Indicateurs techniques codés à la main (pas de TA-Lib ni pandas-ta). Raison : éviter les dépendances lourdes.
- Pas de Docker au MVP ; automatisation par le Planificateur de tâches Windows.
- LLM via les interfaces web, sans automatisation de celles-ci. Raison : copier-coller derrière un contrat stable (Research Pack en entrée, schéma Pydantic en sortie).
- Principes : Python calcule, le LLM interprète ; toute donnée est datée et sourcée ; aucune décision fondée uniquement sur un score LLM ; données manquantes ou obsolètes gérées explicitement.

## 2026-11-23 — Incrément 0

- Structure du repo : `src/investment_buddy/` pour la logique, `app/` pour l'UI Streamlit (point d'entrée `app/streamlit_app.py`, pages dans `app/pages/`). Raison : UI fine, logique testable.
- Ajout de la dépendance `streamlit`. `main.py` (hello world de `uv init`) supprimé.
