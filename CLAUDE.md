# Investment Intelligence System — IG France (CTO)

Instructions permanentes pour Claude Code. En cas de contradiction avec `docs/vision.md` (document de vision initial), ce fichier prime.

## 1. Le projet en bref

Système personnel d'aide à la décision d'investissement pour un compte-titres ordinaire (CTO) chez IG France : actions et ETF au comptant, quantités fractionnaires. Le système collecte, analyse, recommande et mesure. Il n'exécute jamais d'ordre : je valide et passe les ordres moi-même sur IG.

Pipeline cible (un seul pipeline, construit phase par phase) :

1. Données : snapshots du portefeuille IG + données de marché.
2. Filtres et scores Python déterministes et explicables (pourquoi un instrument est retenu ou rejeté).
3. Analyse LLM via les interfaces web (ChatGPT, Claude) : Python prépare un Research Pack et un prompt, je fais le copier-coller, Python importe et valide la réponse JSON.
4. Dimensionnement et risque calculés par Python, jamais par le LLM. Verdicts : HOLD, ADD, TRIM, EXIT, WATCH.
5. Suivi de la performance des recommandations.

Objectif : la performance. Le système doit montrer en continu s'il fait mieux que l'alternative passive, net de frais et d'impôt. Ne jamais présenter une performance comme acquise ou garantie. Le mécanisme exact de mesure est un point ouvert (section 4).

## 2. Décisions actées

Ne pas les remettre en question sans élément nouveau.

- Utiliser les skills ponytail pour le développement et anthropic pour le frontend.
- Projet repris de zéro.
- Un seul pipeline, appuyé sur LLM. Pas de stratégie systématique séparée.
- Pas de backtest pour l'instant (pas d'accès aux fondamentaux historiques).
- Pas d'exécution automatique d'ordres.
- Les snapshots IG sont la source de vérité du portefeuille (positions, quantités, valorisation, liquidités) et la base du suivi du prix de chaque position en euros.
- Stack : Python, uv + venv, FastAPI + Jinja2 + HTMX pour l'UI (Streamlit abandonné le 2026-11-23, voir `docs/decisions.md`), SQLite, Parquet pour le cache de données de marché (DuckDB optionnel), Pydantic, ECharts (graphiques, servi en local), Playwright pour IG.
- Configuration non secrète dans `config.yaml` (commité) ; `.env` uniquement pour les secrets (décision du 2026-11-24). No tunable value is hard-coded in the code: paths, IG addresses and endpoint patterns, selectors, timings, tolerances, limits and the currency are read from `config.yaml` through `investment_buddy.config`.
- Indicateurs techniques codés à la main (pas de TA-Lib ni pandas-ta).
- Pas de Docker au MVP. Automatisation via le Planificateur de tâches Windows : les commandes proposées doivent fonctionner sous Windows (PowerShell).
- LLM via les interfaces web, sans automatisation de ces interfaces. Le copier-coller est un adaptateur derrière un contrat stable : Research Pack en entrée, schéma Pydantic en sortie.
- Principes : Python calcule, le LLM interprète ; toute donnée est datée et sourcée ; aucune décision fondée uniquement sur un score LLM ; recommandations traçables et évaluables ; gestion explicite des données manquantes ou obsolètes.

## 3. Règles de travail

### 3.1 Agile et incrémental

- Travailler par incréments courts. Chaque incrément livre quelque chose qui fonctionne et que je peux tester dans l'UI.
- Au début de chaque incrément, présenter un plan court : objectif, fichiers touchés, décisions éventuelles, comment je testerai. Attendre mon accord avant de coder.
- Ne jamais commencer une phase suivante sans mon accord explicite.
- Ne pas coder pour les phases futures (pas d'abstractions « pour plus tard »).

### 3.2 Décisions importantes : me les remonter

Est une décision importante, à me soumettre AVANT de l'implémenter :

- architecture, structure du repo, schéma de données ou migration ;
- ajout ou changement de dépendance ;
- choix d'une source de données ou d'un fournisseur ;
- tout ce qui touche à mon compte IG, à la session, à la sécurité ou à la confidentialité de mes données ;
- changement de périmètre, ou contournement d'un problème qui modifie le comportement attendu ;
- toute action difficile à annuler.

Format : contexte en deux lignes, 2 à 3 options, recommandation argumentée, impact et réversibilité. Puis t'arrêter et attendre ma réponse.
Une fois la décision validée, la consigner dans `docs/decisions.md` (date, décision, raison).

Les petits problèmes, tu les règles seul sans me demander : bug dans le code que tu viens d'écrire, test qui échoue, import manquant, coquille, refactor local. Tu les mentionnes en une ligne dans ton compte rendu.

### 3.3 Ne pas inventer

- Ne jamais inventer un endpoint, un nom de champ, une structure de réponse IG, un comportement d'API, une donnée financière ou un chiffre. Tout ce qui concerne IG vient de captures réellement observées.
- Ne pas fabriquer de payload IG fictif. Les fixtures de test sont des captures réelles anonymisées, que je valide.
- Si une information manque : le dire, proposer comment l'obtenir, et me demander. Toujours distinguer fait observé et hypothèse.
- Ne pas présumer que les endpoints internes IG sont stables ou officiellement supportés.

### 3.4 Runs réels : mon autorisation d'abord

Run réel = tout ce qui contacte IG (Playwright sur la plateforme, connexion, requêtes), tout appel réseau vers un fournisseur de données, toute écriture dans la base réelle, toute création ou modification de tâche planifiée.

Avant un run réel : donner la commande exacte, ce qu'elle fait et ce qu'elle écrit, puis attendre mon accord. En cas de doute, considérer que c'est un run réel.

Autorisé sans demander : tests sur fixtures, lancement de l'UI sur une base de test.

### 3.5 Tests minimalistes

- pytest, peu de tests, ciblés sur ce qui peut casser silencieusement : parsing des payloads, précision des quantités et montants, validation Pydantic, calculs.
- Aucun accès réseau dans les tests. Pas de mocks élaborés, pas de suite exhaustive, pas de tests d'UI.

### 3.6 Git : proposer, ne jamais exécuter

Après TOUTE modification de fichiers, terminer la réponse par les commandes à lancer :

```
git add <fichier1> <fichier2> ...
git commit -m "<short descriptive message, in English>"
```

- Les messages de commit sont en anglais.

- Ne jamais exécuter toi-même `git add`, `git commit` ou `git push`.
- Lister les fichiers explicitement, pas de `git add .`.
- Ne jamais inclure de secrets, de données personnelles ni de fichiers générés (voir 3.8).

### 3.7 UI incrémentale dès le départ

- Une app web (FastAPI) existe dès le premier incrément, même presque vide. Playwright ne tourne jamais dans le processus du serveur : il est lancé dans un sous-processus.
- Chaque incrément ajoute ou modifie quelque chose de visible, pour que je teste directement dans l'UI.
- Tout run réel lancé depuis l'UI passe par un bouton que je clique moi-même, jamais au chargement d'une page.
- États vides et erreurs affichés clairement : pas de page blanche, pas d'exception brute.

### 3.8 Sécurité et confidentialité

- Connexion IG (décision du 2026-11-23, remplace « ne jamais stocker mon mot de passe ») : `IG_EMAIL` et `IG_PASSWORD` peuvent être lus depuis `.env` (exclu de git) pour remplir le formulaire de connexion dans Playwright. Jamais loggés, jamais écrits dans les captures, jamais envoyés ailleurs. Une seule tentative par run, aucun réessai automatique. La 2FA reste manuelle (aucun secret TOTP stocké) ; un profil persistant dédié (`data/browser_profile/`, navigateur Edge) conserve la session. Les sélecteurs du formulaire viennent d'une observation réelle, jamais d'une supposition.
- Ne jamais logger ni écrire cookies, tokens ou en-têtes d'authentification.
- Exclus de git (`.gitignore`) : profil navigateur, base SQLite, payloads bruts, fichiers Parquet, `.env`, logs, fichiers HAR.
- Aucun envoi automatique de mes données vers un service externe.

### 3.9 Données

- Quantités et montants en `Decimal`, jamais en float, stockés sans perte de précision.
- Horodatage UTC pour chaque capture ; chaque donnée garde sa source et sa date.
- Un snapshot n'est jamais modifié après coup. Un jour sans snapshot reste un trou signalé, jamais une valeur interpolée.
- Conserver chaque réponse JSON brute (URL, date, hash) avant parsing, pour pouvoir re-parser si le format IG change.

### 3.10 Communication

- Répondre en français.
- Tout ce qui est écrit dans le repo à partir du 2026-11-23 est en anglais : noms de fichiers et dossiers, identifiants, textes de l'UI, nouveaux documents, commentaires. Seul ce qui était déjà rédigé en français avant cette date reste en français.
- Compte rendu de fin d'incrément, dans cet ordre : ce qui a été fait ; décisions à valider ; petits problèmes réglés ; comment tester dans l'UI ; commandes git.

## 4. Phase 1 : extraction des données IG

Objectif : un snapshot quotidien du portefeuille IG, capturé automatiquement, stocké, consultable dans l'UI, avec un document des endpoints observés.

Contexte vérifié :

- L'API publique IG ne prend pas en charge les comptes au comptant (erreur `error.public-api.failure.stockbroking-not-supported`). Il faut passer par la plateforme web.

Approche prévue (à confirmer avec moi après l'exploration) :

- Playwright (Edge, `channel="msedge"`) avec profil persistant, mode visible d'abord puis `--headless` une fois validé ; connexion manuelle pour l'incrément 1, connexion automatique depuis `.env` à l'incrément 1b (voir 3.8) ; le script ouvre les pages utiles et capture les réponses JSON reçues par le navigateur (`page.on("response")`).
- Rejouer les requêtes directement en Python (httpx) seulement si l'interception ne suffit pas, et après ma validation.
- Fréquence basse : pas de requêtes répétées vers IG.

Données à récupérer, selon ce que les payloads exposent réellement :

- par position : ticker, ISIN, nom, place de cotation, devise, quantité exacte (précision complète, pas la valeur tronquée affichée), prix moyen d'achat, prix actuel en euros (et en devise d'origine si disponible), valeur actuelle, coût d'achat, plus ou moins-value ;
- liquidités disponibles et valeur totale du portefeuille ;
- si disponibles : historique des transactions, dividendes, frais.

Incréments proposés (chacun validé avant de commencer, l'ordre peut être ajusté) :

0. Squelette : structure du repo, uv, `.gitignore`, app Streamlit avec navigation, `docs/decisions.md`.
1. Exploration : outil d'observation des réponses réseau IG (script Playwright qui journalise les réponses JSON pendant que je navigue, ou analyse d'un HAR que je fournis nettoyé de ses cookies et tokens : à choisir avec moi). Livrables : `docs/ig_endpoints.md`, rédigé uniquement à partir de ce qui a été observé, et une page UI « Données brutes » pour parcourir les captures.
2. Schéma et parsing : proposition de schéma à partir des payloads observés, validée par moi avant implémentation ; payloads bruts vers modèles Pydantic vers SQLite ; tests sur fixtures anonymisées. Page UI « Portefeuille » (dernier snapshot).
3. Collecteur : capture d'un snapshot complet. Page UI « Synchronisation » : statut de la session, dernier run, erreurs, bouton de lancement.
4. Historique : page UI montrant la valeur totale et le prix en euros de chaque position dans le temps.
5. Planification quotidienne via le Planificateur de tâches Windows. Si la session a expiré : alerte visible dans l'UI, pas de tentative de reconnexion automatique.

Points ouverts (ne pas trancher seul ; me les soumettre quand ils deviennent nécessaires) :

- pandas ou Polars (un seul des deux).
- Table des flux de trésorerie (dépôts, retraits, dividendes) : proposée, car un snapshot seul ne distingue pas un versement d'un gain, ce qui empêche de mesurer la performance nette. Non validée.
- Heure et fréquence du snapshot quotidien.
- Mesure de la performance : portefeuille fantôme (mêmes versements, mêmes dates, placés dans un ETF monde), performance nette de spread et d'impôt, règle de repli fixée à l'avance en cas de sous-performance. Proposé, non validé.
- Ordre des phases suivantes.
- Source externe de données de marché (historique, indicateurs) : phase ultérieure.
- Conditions d'utilisation d'IG : c'est moi qui les vérifie ; ne pas conclure à ma place sur ce qui est autorisé.

## 5. Phases suivantes

Ne pas commencer sans mon accord. Détails dans `docs/vision.md`, sous réserve des décisions ci-dessus.

- Screening déterministe configurable (filtres durs, scores, explication des rejets).
- AI Research : Research Packs, Prompt Builder, LLM Bridge, import et validation des réponses JSON, distinction faits / interprétations / hypothèses, sources citées.
- Portfolio Intelligence et Risk Engine : verdicts par position, dimensionnement calculé par Python, risques, journal des décisions.
