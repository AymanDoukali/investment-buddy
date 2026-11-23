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

## 2026-11-23 — Incrément 1 : décisions de cadrage

- Capture réseau par script Playwright de journalisation (pas de HAR fourni). Raison : un HAR contient cookies et tokens ; le script ne stocke aucun en-tête.
- Navigateur : Edge installé (`channel="msedge"`), la plateforme IG ne fonctionne pas correctement sur Chrome. Profil dédié `data/browser_profile/`. Mode visible d'abord, `--headless` après validation.
- Connexion automatique depuis `.env` (`IG_EMAIL`, `IG_PASSWORD`), qui remplace la règle « ne jamais stocker mon mot de passe ». Garde-fous : une seule tentative par run, jamais loggé, 2FA manuelle, sélecteurs issus d'une observation réelle. Découpage : incrément 1 avec connexion manuelle, 1b pour l'auto-login. Les conditions d'utilisation d'IG restent à vérifier par moi.
- UI : Streamlit abandonné au profit de FastAPI + Jinja2 + HTMX (JS vanilla, Plotly.js), sans Node ni build. Playwright tourne dans un sous-processus lancé par le serveur. Raison : contrôle total des pages et du suivi d'un run long. Les 3 pages Streamlit de l'incrément 0 sont à réécrire.
- Stockage des captures : `data/snapshots/<YYYY-MM-DD>/` (date UTC), fichiers `<YYYYMMDDTHHMMSSmmmZ>_<seq>_<host>_<slug>.json` triables alphabétiquement, plus un `index.jsonl` par jour.
- Langue : à partir de cette date, messages de commit, structure du repo, identifiants, textes de l'UI et nouveaux documents en anglais. Ce qui est déjà rédigé reste en français.

## 2026-11-23 — Incrément 0

- Structure du repo : `src/investment_buddy/` pour la logique, `app/` pour l'UI Streamlit (point d'entrée `app/streamlit_app.py`, pages dans `app/pages/`). Raison : UI fine, logique testable.
- Ajout de la dépendance `streamlit`. `main.py` (hello world de `uv init`) supprimé.
