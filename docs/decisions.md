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
- Stockage des captures : `data/snapshots/<YYYY-MM-DD>/` (date en heure locale, choix de l'utilisateur plutôt que UTC), fichiers `<YYYYMMDDTHHMMSSmmm>_<seq>_<host>_<slug>.json` en heure locale, triables alphabétiquement, plus un `index.jsonl` par jour qui garde `captured_at_utc` et `captured_at_local` (règle 3.9). Limite connue : lors du passage à l'heure d'hiver, une heure locale se répète et le tri par nom peut se mélanger sur cette heure ; `captured_at_utc` fait foi.
- Langue : à partir de cette date, messages de commit, structure du repo, identifiants, textes de l'UI et nouveaux documents en anglais. Ce qui est déjà rédigé reste en français.

## 2026-11-23 — Incrément 0

- Structure du repo : `src/investment_buddy/` pour la logique, `app/` pour l'UI Streamlit (point d'entrée `app/streamlit_app.py`, pages dans `app/pages/`). Raison : UI fine, logique testable.
- Ajout de la dépendance `streamlit`. `main.py` (hello world de `uv init`) supprimé.

## 2026-11-24 — Increment 2: snapshot schema and parsing

- Scope: positions, instruments and ISIN only. The cash-flow ledger (orders, transactions, dividends, deposits) is deferred to an increment 2b, and cash to a later look (the owner says it is shown on the portfolio page, which loads the positions and the value history).
- SQLite through the standard `sqlite3` module, no ORM and no migration tool; schema version in `PRAGMA user_version`. Decimals are stored as TEXT because SQLite numerics are floats (CLAUDE.md 3.9).
- Tables `instrument`, `snapshot`, `position`. Snapshots and positions are insert-only. `instrument` is reference data, completed later (ISIN, type).
- A snapshot is the complete set of assets pages (page 0 to `totalPages - 1`), checked against `totalResults` and the summary value. An incomplete set is rejected and reported, never stored partially. The import is idempotent (digest of the source file hashes).
- Only EUR is accepted: another currency fails validation instead of being stored as euros.
- Fixtures are real captures anonymized: identifiers replaced, quantities and amounts multiplied by one common factor, summary recomputed, meta rewritten for 2 pages. The owner reviews them before commit.
- `pydantic` declared as a direct dependency.
- Observed facts used: `totalProfitAndLossRatio` is a fraction (pnl / book cost), and the summary ratio is the sum of the P&L over the sum of the book costs (111 of 111 positions, checked locally).
