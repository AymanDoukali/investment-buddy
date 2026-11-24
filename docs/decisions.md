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

- Scope: positions, instruments, ISIN and derived cash (see below). The cash-flow ledger (orders, transactions, dividends, deposits) is deferred to an increment 2b.
- SQLite through the standard `sqlite3` module, no ORM and no migration tool; schema version in `PRAGMA user_version`. Decimals are stored as TEXT because SQLite numerics are floats (CLAUDE.md 3.9).
- Tables `instrument`, `snapshot`, `position`. Snapshots and positions are insert-only. `instrument` is reference data, completed later (ISIN, type).
- A snapshot is the complete set of assets pages (page 0 to `totalPages - 1`), checked against `totalResults` and the summary value. An incomplete set is rejected and reported, never stored partially. The import is idempotent: a snapshot is identified by its capture instant (`captured_at_utc` of page 0), not by its content. The first version deduplicated on content hashes and merged identical payloads captured at different times (closed markets, weekend), which would have left holes in the history; fixed on 2026-11-24. `source_digest` now covers file names and hashes.
- Only EUR is accepted: another currency fails validation instead of being stored as euros.
- Fixtures are real captures anonymized: identifiers replaced, quantities and amounts multiplied by one common factor, summary recomputed, meta rewritten for 2 pages. The owner reviews them before commit.
- `pydantic` declared as a direct dependency.
- Cash added (decided 2026-11-24, schema v2): `snapshot.total_value` and `total_value_date` hold the last point of the value history captured within 60 seconds of the snapshot's first page (the platform requests it 0.5 to 1.8 s after). Cash = total value minus positions value, computed in Python on read, and shown as derived, not as an IG field. No paired history means no cash, never an estimate. The owner confirmed the figure matches the platform for one capture; the platform's two other cash figures (uninvested, available) are not understood yet.
- Migration v1 to v2 adds the two nullable columns and only runs from the import button, never from a page load. A later import may fill a `total_value` that was NULL; no other column of an existing snapshot is ever updated.
- Increment 2b, ledger (schema v3, 2026-11-24): tables `ledger_entry` (insert-only, key `referenceId`) and `ledger_capture` (period requested and size of each transactions capture). A truncated capture (`resultsIncomplete` or a count mismatch) is refused; an entry that differs from the stored one is reported and the stored one kept. Dividends received = category `DIVIDEND`, with `CASH_DIVIDEND`, `DIVIDEND_OPTION` and `CAPITAL_DISTRIBUTION` all included and shown separately (owner's decision). Totals are computed on read and always shown with the period they cover.
- Deposits are NOT derived from `VIRTUAL_CASH_INCREASE`: the owner checked, and that type also contains credits that are not deposits (7 of 18 entries). Decided on 2026-11-24 (option A, schema v4): the owner classifies each credit himself in a table `ledger_role` (two roles only, `deposit` and `other`, the owner's choice on 2026-11-24; an opening bonus is one of the credits and goes in `other`. The database CHECK of schema v4 still lists `bonus`, the application never writes it). No automatic rule, because nothing in the payload tells them apart. The roles are the owner's decisions, not captured data, so they can be changed. Credits not classified yet are flagged on the portfolio page and the deposits total is shown as incomplete. The role page is `/cash-flows`.
- Observed facts used: `totalProfitAndLossRatio` is a fraction (pnl / book cost), and the summary ratio is the sum of the P&L over the sum of the book costs (111 of 111 positions, checked locally).

## 2026-11-24 — Increment 3: collector

- One click on the Sync page starts `python -m investment_buddy.collect` in a subprocess (never inside the web server). It opens Edge on the persistent profile, loads the portfolio page, then the activity page, then the page of the instruments that have no ISIN yet, captures the JSON responses with the same recorder as the exploration, and imports them into the database. Login stays manual: when the session has expired the visible browser waits (300 s) for the owner to log in, 2FA included. Auto-login is the sub-increment 1b, after observing the real login form.
- Non-secret settings live in `config.yaml` (committed): the page addresses and the collector limits. `.env` is reserved for secrets (owner's decision). `pyyaml` added as a dependency, a consequence of that choice.
- Instrument pages: only instruments without ISIN, at most 10 per run, 5 s between two pages (numbers chosen by the assistant, editable in `config.yaml`; about 34 ISINs are missing, so 4 runs).
- Headless: implemented as a `--headless` flag of the collector but not exposed in the UI. It is enabled only after the whole IG stage has been validated (owner's decision). In headless, an expired session ends the run with `login_required`.
- A run is `success` when a new complete snapshot is stored and nothing else failed, `partial` when the snapshot is stored but the transactions or some instrument pages are missing, `login_required` or `error` otherwise. The result is in `data/sync_status.json` (no secret in it) and the Sync page also shows the age of the last snapshot.
- The exploration and the sync use the same browser profile, so each refuses to start while the other runs.
- The "executed orders" page is recorded in `docs/ig_endpoints.md` but not visited yet: there is no orders parser.
- First real run (2026-11-24, failed): the portfolio page loaded, page 0 of the positions and the value history arrived, page 1 never did, so no snapshot was stored. The session was valid. Cause (probable, to confirm on the next run): the list requests its next page when it is scrolled or when the window is big enough, and the collector used Playwright's 1280x720 viewport without scrolling. My plan had assumed both pages load by themselves, an inference from timestamps that was not verified. Fix: maximized window (1920x1080 in headless) and a wheel scroll once a second while the pages are missing.
- Auto-login implemented (2026-11-24, sub-increment 1b), with selectors taken from the probe of the real login page: `#account_id`, `#nonEncryptedPassword`, `#loginbutton` inside `#loginForm`. The collector logs in only when, after opening the portfolio page, the data does not arrive and the login page (by address or by `#loginForm`) is showing. Credentials come from `.env` (`IG_EMAIL`, `IG_PASSWORD`, template in `.env.example`), are never printed, logged or written to the status file. One attempt per run: a rejected login ends the run as `login_failed` without retry, to avoid locking the account. The "remember me" box is never ticked. If IG ends the session later in the run, the run stops as `partial` (`IG ended the session during the run`), with no second login. Without credentials: visible mode waits for a manual login, headless ends as `login_required`.
- Owner's facts of 2026-11-24: IG has no 2FA, and IG logs the account out very quickly. So the session cannot be relied on between runs and the login must be automated (sub-increment 1b, `IG_EMAIL`/`IG_PASSWORD` in `.env`, one attempt per run). The form fields are observed first with `python -m investment_buddy.probe` on a throw-away profile (structure only, nothing typed), never guessed.
