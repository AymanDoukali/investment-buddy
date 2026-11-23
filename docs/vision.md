# Projet : Investment Intelligence System — IG France (CTO)

## 1. Contexte et objectif

Je souhaite développer un système personnel d'aide à l'investissement, inspiré notamment d'**Investing.com AI ProPicks**.

J'investis via un **CTO chez IG France**, principalement sur des actions et ETF au comptant.

L'objectif est de construire une plateforme intelligente capable de :

1. Surveiller et analyser automatiquement mon portefeuille IG.
2. Gérer mes positions existantes : conserver, renforcer, alléger ou vendre.
3. Détecter de nouvelles opportunités d'investissement sur les marchés.
4. Effectuer un screening déterministe configurable avant toute analyse IA.
5. Réaliser des recherches approfondies grâce aux LLM et au Web Search.
6. Proposer des décisions d'investissement argumentées, avec quantités et montants suggérés.
7. Suivre les performances des recommandations et des stratégies dans le temps.

Le système est avant tout un outil de décision et d'aide à l'investissement. Je conserve la validation et l'exécution manuelles des ordres sur IG.

## 2. Particularité importante : IG CTO

L'API officielle de trading IG est destinée aux comptes CFD et ne permet pas de récupérer directement les informations de mon CTO au comptant.

Je dois donc trouver une solution pour extraire automatiquement les données de mon portefeuille.

J'utilise actuellement l'extension Chrome « Web Scraper - Free Web Scraping », mais je souhaite automatiser cette extraction.

### Piste privilégiée : reverse-engineering des appels réseau IG

Je souhaite explorer une approche potentiellement plus fiable que le scraping HTML classique :

- Inspecter les requêtes HTTP effectuées par la plateforme IG dans Chrome DevTools (Network / Fetch / XHR).
- Identifier les endpoints qui retournent les informations du portefeuille.
- Examiner les réponses JSON.
- Comprendre les mécanismes d'authentification, cookies, tokens et sessions.
- Reproduire les requêtes en Python si leur utilisation est autorisée.
- Automatiser la synchronisation des données.

Cette approche pourrait fournir des données structurées, plus complètes et moins sensibles aux changements de l'interface.

Playwright pourrait être utilisé pour gérer la session authentifiée et comme mécanisme de secours.

Ne pas présupposer que les endpoints internes sont stables ou officiellement supportés. Vérifier également les conditions d'utilisation d'IG.

## 3. Informations disponibles sur mon portefeuille

Capture de la plateforme IG :

- Valeur totale du portefeuille : 3 557,81 €.
- Montant disponible : 214,43 €.
- Performance affichée sur le dernier mois : +169,01 €.

Exemples de positions visibles :

| Instrument |  Valeur |  Quantité | Prix actuel | Prix moyen | Coût d'achat |
| ---------- | ------: | --------: | ----------: | ---------: | -----------: |
| WEBN       | 92,10 € | 7,2879... |     12,64 € |    13,04 € |         95 € |
| VWRA       | 19,37 € | 0,1174... |    164,98 € |   170,38 € |         20 € |

Les quantités sont fractionnaires. Il faut récupérer leur précision exacte, et non se contenter des valeurs tronquées dans l'interface.

Informations à extraire :

- Ticker, ISIN, nom, place boursière et devise.
- Quantité exacte.
- Prix moyen d'achat.
- Prix actuel.
- Valeur actuelle.
- Coût d'achat.
- Plus-value / moins-value.
- Liquidités disponibles.
- Historique des transactions.
- Dividendes et frais si disponibles.

Conserver des snapshots historiques du portefeuille pour suivre son évolution.

## 4. Architecture fonctionnelle envisagée

Le système repose sur trois grands blocs.

### A. Data & Screening Engine

Collecte et traitement des données via Python :

- Market data : OHLCV, prix, volumes.
- Données fondamentales : P/E, P/S, ROE, ROIC, marges, dette, croissance, cash flow.
- Indicateurs techniques : RSI, MACD, SMA 50/200, momentum, ATR.
- Actualités et événements financiers.
- Données du portefeuille IG.

Le screening doit être déterministe et configurable.

Paramètres envisagés :

- Univers géographique et marchés.
- Actions et ETF.
- Capitalisation minimale.
- Liquidité et volume moyen.
- Valorisation.
- Qualité financière.
- Croissance.
- Indicateurs techniques.
- Volatilité et risque.
- Événements financiers.

Trois stratégies initiales :

1. Quality & Growth.
2. Value Investing.
3. Momentum.

Le moteur applique des hard filters, puis classe les candidats selon des scores calculés par Python.

Il doit expliquer pourquoi chaque instrument est retenu ou rejeté.

Seuls les meilleurs candidats sont transmis au moteur d'analyse IA.

### B. AI Research Engine

Je souhaite utiliser des LLM directement depuis leurs interfaces web (ChatGPT, Claude...) plutôt que payer des API à chaque requête.

Le fonctionnement envisagé :

1. Python prépare un Research Pack contenant toutes les données pertinentes.
2. Un Prompt Builder génère un prompt structuré.
3. Je transmets le dossier au LLM depuis son interface.
4. Le LLM effectue l'analyse et le Web Search.
5. Je récupère sa réponse structurée (JSON).
6. Python importe et valide le résultat.

Fonctionnalités envisagées :

- Générer le prompt.
- Copier les données et le prompt.
- Ouvrir ChatGPT ou Claude.
- Importer le résultat.
- Comparer les analyses de plusieurs modèles.

Le système doit distinguer les faits vérifiés, les interprétations et les hypothèses. Il doit citer ses sources et pouvoir signaler les informations manquantes.

Ne pas dépendre d'une automatisation fragile des interfaces LLM pour le fonctionnement central.

### C. Portfolio Intelligence Engine

Ce moteur surveille les positions existantes indépendamment du screening.

Pour chaque position :

- Évaluer la thèse d'investissement initiale.
- Analyser les fondamentaux.
- Analyser la dynamique technique.
- Examiner les actualités.
- Détecter les risques et catalyseurs.
- Évaluer la pertinence de conserver la position.

Verdicts possibles :

- HOLD : conserver.
- ADD : envisager un renforcement.
- TRIM : réduire partiellement.
- EXIT : envisager de vendre.
- WATCH : surveiller.

Le système doit aussi proposer :

- Quantité à acheter ou vendre.
- Montant correspondant.
- Prix cible éventuel.
- Justification.
- Niveau de risque.
- Conditions d'invalidation de la thèse.

Le dimensionnement doit être calculé par un Risk Engine Python indépendant du LLM.

Il doit prendre en compte :

- Cash disponible.
- Taille et poids des positions.
- Concentration sectorielle.
- Corrélations.
- Exposition globale.
- Frais et change.
- Contraintes de quantité et de négociation des instruments.

Aucune exécution automatique des ordres dans le MVP.

## 5. Architecture technique envisagée

| Composant              | Technologie                     |
| ---------------------- | ------------------------------- |
| Backend                | Python + FastAPI                |
| Interface MVP          | Streamlit                       |
| Scraping IG            | Playwright                      |
| Base de données        | SQLite                          |
| Analytics              | DuckDB + Parquet                |
| Data processing        | Pandas / Polars                 |
| Validation             | Pydantic                        |
| Indicateurs techniques | pandas-ta / TA-Lib              |
| Visualisation          | Plotly                          |
| LLM                    | Interfaces web ChatGPT / Claude |
| Recherche              | Web Search + RSS                |
| Automatisation         | Windows Task Scheduler          |
| Déploiement            | Docker                          |

Éviter une architecture multi-agents complexe au début. Privilégier des pipelines explicites, modulaires et testables.

## 6. Dashboard envisagé

Six sections :

1. Portfolio : positions, valorisation, performances et allocations.
2. Screening : filtres configurables, résultats et classement.
3. AI Research : rapports, analyses et comparaisons des LLM.
4. Analytics : performances, benchmarks et backtesting.
5. Risk Management : concentration, exposition et risques.
6. Investment Journal : historique des décisions et évolution des thèses.

## 7. Roadmap

Phase 1 : IG Data Extraction

- Explorer les appels réseau de la plateforme IG.
- Identifier les endpoints pertinents.
- Automatiser l'extraction.
- Construire le schéma de données.
- Stocker les snapshots et transactions.

Phase 2 : Screening Engine

- Sélectionner les fournisseurs de données.
- Construire les filtres déterministes.
- Implémenter les stratégies Quality/Growth, Value et Momentum.
- Développer le ranking.

Phase 3 : AI Research

- Construire les Research Packs.
- Intégrer le Web Search.
- Développer le Prompt Builder et le LLM Bridge.
- Gérer les réponses structurées.

Phase 4 : Portfolio Intelligence

- Analyse des positions.
- Propositions d'achat et de vente.
- Dimensionnement des positions.
- Risk Management.
- Alertes et journal.

Phase 5 : Backtesting & Evaluation

- Tester les stratégies sur des données historiques sans biais de look-ahead.
- Comparer les performances aux benchmarks.
- Évaluer les recommandations IA.
- Mesurer les performances nettes des frais.

## 8. Principes fondamentaux

- Python calcule, le LLM interprète.
- Les données IG constituent la source de vérité du portefeuille.
- Toutes les données doivent être datées et sourcées.
- Pas de décision basée uniquement sur un score généré par un LLM.
- Les recommandations doivent être traçables et évaluables.
- Prévoir une gestion robuste des données manquantes et obsolètes.
- Pas d'exécution automatique des ordres dans la première version.

## 9. Travail à poursuivre

La priorité immédiate est d'explorer techniquement les communications entre le navigateur et les serveurs IG.

Je souhaite commencer par comprendre comment récupérer les données de mon CTO directement depuis les appels réseau de la plateforme, puis concevoir un connecteur Python fiable.

Ensuite, concevoir le schéma de base de données et développer progressivement les différents moteurs.

**Approche attendue :** agir comme un architecte logiciel senior spécialisé en Python, data engineering, quant investing et systèmes IA. Être critique sur les choix techniques, privilégier les solutions pragmatiques, justifier les décisions et avancer étape par étape. Ne pas développer prématurément l'ensemble du projet avant d'avoir validé les fondations.
