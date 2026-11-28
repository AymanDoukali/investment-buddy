# Les filtres du screening, en mots simples

La page Screening lit ce fichier : chaque entrée ci-dessous s'affiche à côté du réglage, de la colonne ou du motif de rejet
correspondant. C'est la version française de `filters.md` (mêmes clés). Format d'une entrée : un titre `###` avec la clé entre
accents graves et un intitulé, une explication courte, puis une ligne `Exemple :`. Modifiez un texte ici et rechargez la page :
aucun changement de code.

Le parcours d'une action : les premières étapes (1 à 6) écartent des actions, les suivantes classent celles qui restent, la
dernière ajoute seulement des alertes. Chaque rejet est listé, avec son motif, en bas de la page Screening.

## 1. Les filtres, dans l'ordre où ils s'appliquent

### `countries` — Pays
Garde seulement les entreprises basées dans ces pays (là où l'entreprise est établie, pas la bourse où elle se négocie). Vide = le monde entier.
Exemple : `United States, Canada` garde les entreprises nord-américaines. Stellantis est cotée à Milan mais établie aux Pays-Bas : elle compte comme néerlandaise.

### `region` — Raccourci de région
Ajoute à la liste les pays d'une région, pour ne pas les saisir un par un. Les régions sont définies dans config.yaml.
Exemple : choisir `Europe` ajoute les pays européens.

### `excluded_sectors` — Secteurs écartés
Écarte des secteurs entiers dont les comptes ne se comparent pas aux autres. Les banques et les assurances, par exemple, ont des dettes et des marges qui ne veulent pas dire la même chose que pour une entreprise industrielle.
Exemple : `Finance` écarte banques, assurances et courtiers.

### `excluded_exchanges` — Places écartées
Écarte les actions négociées sur ces places. Les marchés de gré à gré (OTC) ont peu d'échanges et peu de transparence.
Exemple : `OTC` écarte les actions qui ne se négocient que de gré à gré.

### `only_in_ig` — Seulement les actions proposées par IG
Garde uniquement les actions présentes dans la liste d'IG (le catalogue capturé depuis la page Sync). Sans catalogue, la case ne fait rien : toutes les actions restent et la colonne « IG » affiche « ? ». Le rapprochement utilise le code et le nom de l'action : une société qu'IG écrit très différemment peut être manquée.
Exemple : Sanofi (code SAN) est dans la liste d'IG, elle reste ; une action qu'IG ne vend pas est rejetée « absente d'IG ».

### `market_cap_min` — Capitalisation minimale
Écarte les petites entreprises : la capitalisation est la valeur de toutes les actions, en dollars américains. Les très petites entreprises ont des données bruitées et sont faciles à faire bouger, et beaucoup d'« anomalies » publiées viennent d'elles.
Exemple : `1000000000` = 1 milliard de dollars : une entreprise qui vaut 400 millions est écartée.

### `max_fundamentals_age_days` — Âge des résultats
Écarte les actions dont les derniers résultats publiés sont trop anciens, car leurs ratios décrivent alors une situation passée. 0 désactive le contrôle (pour une stratégie qui n'utilise que les prix).
Exemple : `120` rejette une entreprise dont les derniers résultats datent de plus de quatre mois.

### `gates` — Filtres de sécurité
Règles réussi / échoué appliquées avant tout classement. Elles écartent les entreprises qui perdent de l'argent ou paraissent fragiles. Vous pouvez activer ou désactiver chaque règle et changer sa valeur.
Exemple : « marge opérationnelle > 0 » écarte les entreprises qui perdent de l'argent sur leur activité principale.

### `on_missing` — Si le chiffre manque
Que faire quand une action n'a pas de valeur pour le chiffre d'un filtre. `reject` compte cela comme un échec, `ignore` saute la règle pour cette action.
Exemple : le score d'Altman n'est pas calculé pour certains secteurs : son filtre est en `ignore` plutôt que d'écarter tous ces titres.

### `min_peer_group` — Plus petit groupe
Une action est classée par rapport à des actions comparables (voir « Comparer à l'intérieur de »). Un groupe qui compte moins d'actions que ce nombre est trop petit pour servir de référence : on utilise alors le groupe plus large suivant.
Exemple : `15` : s'il ne reste que 9 actions éligibles d'un secteur dans un pays, elles sont classées par rapport à tout ce secteur dans la capture.

### `peer_scope` — Comparer à l'intérieur de
Avec quelles actions une action est comparée. « Le secteur du même pays » compare une société japonaise de logiciels aux sociétés japonaises de logiciels ; « le secteur, tous pays confondus » la compare aux sociétés de logiciels de tous les pays.
Exemple : un P/E de 20 peut être habituel dans un pays et élevé dans un autre : comparer dans le même pays évite de les mélanger.

### `components` — Thèmes du score
Le score est construit à partir de thèmes (rentabilité, croissance, solidité...). Un thème fait la moyenne de quelques indicateurs, chacun étant un rang parmi des actions comparables. Cochez ou décochez un indicateur pour l'utiliser ou non.
Exemple : le thème « rentabilité » moyenne profit brut / actifs, ROIC et marge opérationnelle.

### `weight` — Poids
L'importance d'un thème dans le score final. 0 désactive le thème.
Exemple : des poids `2` et `1` font compter le premier thème deux fois plus que le second.

### `higher_is_better` — Sens
Si une valeur haute ou basse d'un indicateur est une bonne chose.
Exemple : pour la marge opérationnelle, plus haut est mieux ; pour la dette / fonds propres, plus bas est mieux.

### `valuation_cap` — Plafond de valorisation
Rejette les actions les plus chères de leur groupe, pour ne pas payer la qualité à n'importe quel prix. Une action dont la valorisation est inconnue n'est pas rejetée, elle reçoit seulement une note.
Exemple : `80` garde les 80 % les moins chères selon EV/EBIT et écarte les 20 % les plus chères de chaque groupe.

### `flags` — Alertes
Notes affichées à côté d'une action, jamais un rejet : quelque chose à regarder avant de se fier à son score.
Exemple : « actifs en hausse de plus de 30 % en un an » peut signaler une grosse acquisition ou de fortes dépenses.

## 2. Lire les résultats

### `in_ig` — IG
Indique si IG propose cette action : « Dans IG » quand la liste d'IG contient le même code et un nom compatible, « Pas dans IG » sinon, « ? » tant qu'aucun catalogue n'a été capturé (inconnu ne veut pas dire non). Le calcul utilise le dernier catalogue : il change après une nouvelle capture du catalogue, pas après une nouvelle capture TradingView.
Exemple : Nvidia (NVDA) affiche « Dans IG » ; une petite société asiatique absente de la liste d'IG affiche « Pas dans IG ».

### `score` — Score
De 0 à 100 : la moyenne des rangs de l'action sur chaque thème, comparée aux actions comparables qui ont passé les filtres. C'est un rang, pas une note.
Exemple : 90 signifie que l'action est, en moyenne, meilleure que 90 % des actions auxquelles elle est comparée.

### `rank` — Rang
Position dans le classement de cette capture avec ce profil : 1 est le meilleur score.
Exemple : le rang 20 est la vingtième meilleure des actions classées.

### `watch` — Suivre
Ajoute l'action à votre liste de suivi. La prochaine synchro la cherche chez IG par son ISIN et récupère ses cours en euros.
Exemple : après « Watch » sur une action, la page Watchlist indique si IG la propose.

### `results_age` — Âge des résultats (jours)
Nombre de jours depuis la dernière publication de résultats de l'entreprise.
Exemple : 45 signifie que le dernier rapport date d'environ six semaines.

### `market_cap_basic` — Capitalisation
La valeur de toutes les actions, en milliards de dollars américains.
Exemple : 12,5 correspond à 12,5 milliards de dollars.

### `change` — Jour %
Variation du cours sur la dernière séance, en %, dans la devise de l'action.
Exemple : +1,2 signifie que le cours a gagné 1,2 % depuis la clôture d'hier.

### `Perf.W` — Semaine %
Variation du cours sur une semaine, en %.
Exemple : -3,5 signifie que le cours a perdu 3,5 % en une semaine.

### `Perf.1M` — 1M %
Variation du cours sur un mois, en %.
Exemple : +8 signifie que le cours a gagné 8 % en un mois.

### `Perf.3M` — 3M %
Variation du cours sur trois mois, en %.
Exemple : +15 signifie que le cours a gagné 15 % en trois mois.

### `Perf.6M` — 6M %
Variation du cours sur six mois, en %. C'est aussi le second indicateur du thème momentum.
Exemple : -10 signifie que le cours a perdu 10 % en six mois.

### `Perf.YTD` — Depuis janvier %
Variation du cours depuis le 1er janvier, en %.
Exemple : +20 signifie que le cours est 20 % au-dessus de son niveau du début d'année.

### `Perf.Y` — 1 an %
Variation du cours sur un an, en %.
Exemple : +30 signifie que le cours a gagné 30 % en un an.

### `Perf.5Y` — 5 ans %
Variation du cours sur cinq ans, en %.
Exemple : +100 signifie que le cours a doublé en cinq ans.

## 3. Thèmes du score

### `theme_profitability` — Rentabilité
Ce que l'entreprise gagne avec ce qu'elle possède et vend. Indicateurs : profit brut / actifs, ROIC, marge opérationnelle.
Exemple : une entreprise qui gagne beaucoup sur son capital obtient un score élevé.

### `theme_growth` — Croissance
La vitesse à laquelle les ventes et les profits progressent. Indicateurs : croissance du profit brut, croissance des ventes, croissance des ventes sur cinq ans.
Exemple : des ventes qui croissent de 20 % par an obtiennent mieux que des ventes à +2 %.

### `theme_safety` — Solidité
La solidité du bilan. Indicateurs : dette / fonds propres (plus bas est mieux), score d'Altman, score de Piotroski.
Exemple : une entreprise peu endettée avec un score de Piotroski élevé est plus solide.

### `theme_earnings_quality` — Qualité des résultats
Si le profit déclaré est appuyé par de la trésorerie. Indicateur : accruals (plus bas est mieux).
Exemple : une entreprise dont la trésorerie dépasse le profit obtient un score élevé.

### `theme_valuation` — Valorisation
À quel point l'action est bon marché : des rendements (profit par unité de prix), plus haut = moins cher. Indicateurs : rendement EBIT, rendement du flux de trésorerie libre, rendement des bénéfices.
Exemple : une entreprise qui gagne 12 pour 100 de sa valeur est moins chère qu'une qui gagne 3.

### `theme_shareholder_yield` — Rendement actionnaire
Ce que l'entreprise rend chaque année à ses actionnaires, par dividendes et rachats d'actions.
Exemple : 3 % de dividende plus 2 % de rachats font 5 %.

### `theme_quality` — Qualité
Vérifie qu'une action bon marché ne l'est pas pour une mauvaise raison (un « piège à valeur »). Indicateurs : score de Piotroski, profit brut / actifs.
Exemple : une entreprise bon marché avec un score de Piotroski élevé est plus fiable qu'une avec un score bas.

### `theme_momentum` — Momentum
Les actions qui montent ont tendance à continuer un temps. Indicateurs : variation sur un an sans le dernier mois, variation sur six mois.
Exemple : une action en hausse de 60 % sur l'année obtient mieux qu'une en baisse de 20 %.

### `theme_high_proximity` — Proximité du plus haut annuel
Les actions proches de leur plus haut sur 52 semaines ont tendance à continuer de bien faire. Indicateur : cours / plus haut 52 semaines.
Exemple : une action à 0,98 de son plus haut obtient mieux qu'une à 0,60.

## 4. Les indicateurs

### `ttm` — TTM et FQ
Les noms qui finissent par `_ttm` couvrent les douze derniers mois, ceux qui finissent par `_fq` le dernier trimestre publié.
Exemple : `operating_margin_ttm` est la marge opérationnelle sur les douze derniers mois.

### `operating_margin_ttm` — Marge opérationnelle
Part des ventes qui reste en profit d'exploitation une fois payés les coûts de fonctionnement de l'entreprise, en %.
Exemple : 15 signifie 15 de profit pour 100 de ventes ; sous 0, l'entreprise perd de l'argent sur son activité principale.

### `free_cash_flow_margin_ttm` — Marge de flux de trésorerie libre
Trésorerie restante après avoir payé l'exploitation et les investissements, en part des ventes, en %.
Exemple : 10 signifie 10 de trésorerie libre pour 100 de ventes.

### `return_on_invested_capital_fq` — ROIC
Profit réalisé pour chaque unité d'argent investie dans l'entreprise, en %.
Exemple : 15 signifie que 100 investis rapportent environ 15 de profit par an.

### `altman_z_score_ttm` — Score Z d'Altman
Un score de risque de faillite calculé à partir du bilan et des profits. Au-dessus d'environ 3, on le juge sûr ; sous 1,8, c'est la zone de détresse (seuils classiques d'Altman, conçus pour des entreprises industrielles). Il n'est pas calculé pour tous les secteurs.
Exemple : 5 est confortable, 1,2 est un signal d'alerte.

### `piotroski_f_score_ttm` — Score de Piotroski
Compte neuf bons signes dans les comptes (profits, dette, efficacité), de 0 à 9.
Exemple : 8 ou 9 est solide, 0 à 2 est faible.

### `gross_profit_to_assets` — Profit brut / actifs
Le profit brut (ventes moins le coût direct de ce qui est vendu) divisé par le total des actifs : ce que l'entreprise gagne avec ce qu'elle possède, avant les frais généraux et le coût de la dette.
Exemple : 0,40 signifie 40 de profit brut pour 100 d'actifs.

### `accruals` — Accruals (écart profit / trésorerie)
L'écart entre le profit déclaré et la trésorerie réellement gagnée, rapporté aux actifs : (résultat net - flux de trésorerie d'exploitation) / total des actifs. Plus bas est mieux.
Exemple : 0,10 signifie que le profit déclaré dépasse la trésorerie de 10 % des actifs, un signe d'alerte ; -0,02 signifie que la trésorerie devance le profit.

### `gross_profit_yoy_growth_ttm` — Croissance du profit brut
Variation du profit brut par rapport à un an plus tôt, en %.
Exemple : 12 signifie 12 % de profit brut en plus qu'il y a un an.

### `total_revenue_yoy_growth_ttm` — Croissance des ventes (1 an)
Variation des ventes par rapport à un an plus tôt, en %.
Exemple : 8 signifie des ventes 8 % plus élevées qu'il y a un an.

### `total_revenue_cagr_5y` — Croissance des ventes (5 ans)
Croissance annuelle moyenne des ventes sur cinq ans, en %.
Exemple : 10 signifie que les ventes ont progressé d'environ 10 % par an en moyenne.

### `debt_to_equity_fq` — Dette / fonds propres
La dette comparée à l'argent des actionnaires. Plus bas = moins endettée.
Exemple : 0,5 signifie 50 de dette pour 100 d'argent des actionnaires ; 3 est très endetté.

### `ebit_yield` — Rendement EBIT
Le profit d'exploitation (EBIT) en part de la valeur totale de l'entreprise (actions plus dette nette), en %. L'inverse de EV/EBIT : plus haut = moins cher.
Exemple : 12 signifie que l'entreprise gagne 12 pour 100 de sa valeur ; une perte donne un rendement négatif et se classe dernière.

### `fcf_yield` — Rendement du flux de trésorerie libre
Le flux de trésorerie libre en part du prix, en %. Plus haut = moins cher.
Exemple : 8 signifie 8 de trésorerie libre pour 100 de capitalisation.

### `earnings_yield` — Rendement des bénéfices
Le profit en part du prix, en % : l'inverse du P/E. Plus haut = moins cher.
Exemple : un P/E de 10 donne un rendement de 10 % ; un P/E de 50 donne 2 % ; une perte donne un rendement négatif.

### `shareholder_yield` — Rendement actionnaire (indicateur)
Rendement du dividende plus rendement des rachats d'actions, en %. Une valeur négative signifie que l'entreprise a émis plus d'actions qu'elle n'en a rachetées.
Exemple : 3 % de dividendes et 2 % de rachats donnent 5 %.

### `enterprise_value_to_ebit_ttm` — EV / EBIT
La valeur totale de l'entreprise (actions plus dette nette) divisée par son profit d'exploitation : combien d'années de profit représente le prix. Plus bas = moins cher.
Exemple : 10 signifie que le prix vaut 10 ans de profit d'exploitation.

### `momentum_12_1` — Momentum 12-1
Variation du cours sur l'année écoulée sans le dernier mois, en %. Le dernier mois est écarté car les cours s'inversent souvent en partie après un mois.
Exemple : +40 signifie que l'action a gagné environ 40 % entre il y a un an et il y a un mois.

### `high_proximity` — Cours / plus haut 52 semaines
Où se situe le cours par rapport à son niveau le plus haut de l'année ; 1,00 signifie au plus haut.
Exemple : 0,80 signifie que le cours est 20 % sous son plus haut annuel.

### `total_assets_yoy_growth_fq` — Croissance des actifs
Croissance de tout ce que possède l'entreprise sur un an, en %. Des recherches ont trouvé que les entreprises dont les actifs croissent très vite font ensuite plutôt moins bien.
Exemple : 40 signifie que les actifs ont grandi de 40 % en un an, au-dessus de l'alerte à 30 %.

## 5. Pourquoi une action a été rejetée

### `reason_country` — Pays
L'entreprise n'est pas basée dans l'un des pays de la liste.
Exemple : une entreprise néerlandaise quand la liste est `United States`.

### `reason_not_on_ig` — Absente d'IG
L'action n'est pas dans la liste d'IG et le profil ne garde que les actions proposées par IG.
Exemple : une action coréenne qu'IG ne vend pas est rejetée ici.

### `reason_sector` — Secteur
Son secteur fait partie des secteurs écartés.
Exemple : une banque quand `Finance` est écarté.

### `reason_exchange` — Place
Elle se négocie sur l'une des places écartées.
Exemple : une action négociée de gré à gré (OTC).

### `reason_missing_cap` — Capitalisation inconnue
Les données n'ont pas de capitalisation pour cette action : le filtre de taille ne peut pas s'appliquer.
Exemple : une introduction en bourse très récente.

### `reason_missing_date` — Date des résultats inconnue
Les données ne disent pas quand l'entreprise a publié ses derniers résultats : leur âge est inconnu.
Exemple : une entreprise qui n'a pas encore publié de résultats.

### `reason_not_enough_data` — Données insuffisantes
A passé les filtres, mais tout un thème du score n'a aucun chiffre exploitable pour cette action : elle ne peut pas être classée équitablement.
Exemple : aucun chiffre pour les indicateurs de croissance.

### `reason_missing_field` — Chiffre manquant
Le chiffre nécessaire à un filtre de sécurité est inconnu pour cette action, et le filtre est réglé pour rejeter dans ce cas.
Exemple : aucune marge opérationnelle publiée.

### `reason_gate` — Filtre de sécurité non réussi
L'action ne passe pas un filtre de sécurité.
Exemple : une marge opérationnelle de -4 face à la règle « > 0 ».

## 6. Profils prêts à l'emploi

### `profile_default` — default : qualité et croissance
Cherche des entreprises rentables, en croissance et solides, achetées à un prix raisonnable. Thèmes : rentabilité, croissance, solidité, qualité des résultats, et un plafond sur les plus chères. États-Unis par défaut.
Exemple : une entreprise à ROIC élevé, aux ventes en croissance, peu endettée et dont les profits sont appuyés par la trésorerie se classe haut.

### `profile_value` — value : valeur
Cherche des entreprises bon marché qui ne le sont pas pour une mauvaise raison. Thèmes : valorisation (rendements), rendement actionnaire, qualité. États-Unis par défaut.
Exemple : une entreprise qui gagne 12 pour 100 de sa valeur, verse des dividendes et a un score de Piotroski élevé se classe haut.

### `profile_momentum` — momentum
Cherche des actions qui montent et sont proches de leur plus haut annuel. Prix seulement : l'âge des résultats n'est pas contrôlé. États-Unis par défaut.
Exemple : une action en hausse de 50 % sur l'année et près de son plus haut se classe haut.

### `profile_all-three` — all-three : les trois
Mélange qualité, valeur et momentum, avec le même poids pour chaque famille. Les filtres de sécurité sont ceux de la qualité et de la valeur. États-Unis par défaut.
Exemple : une bonne entreprise, à prix raisonnable, dont le cours a aussi monté se classe haut.

## 7. La capture

### `capture` — La capture
Une requête à TradingView renvoie le monde entier : actions ordinaires à cotation primaire, de capitalisation au moins égale au plancher de config.yaml, montants en dollars américains. Les filtres ci-dessus sont ensuite appliqués ici, sur la capture enregistrée : changer un réglage ne demande donc aucune nouvelle requête.
Exemple : la même capture peut être classée pour les États-Unis aujourd'hui et pour l'Europe demain.

## 4. ETFs (la page ETFs)

### `etf_match` — Trouvé chez TradingView
La liste d'ETFs d'IG n'a ni prix ni frais. Chaque ETF d'IG est cherché parmi les fonds de TradingView avec son code et son nom (un fonds est coté sur plusieurs places, et l'une d'elles porte le code d'IG). Un ETF introuvable n'a aucun chiffre à filtrer : il est affiché comme rejeté au lieu d'être caché.
Exemple : un code IG écrit avec un suffixe comme `.USD` peut passer à côté.

### `etf_asset_class` — Fonds actions
Garde les fonds dont la classe d'actifs, telle que TradingView la donne, est « actions ». Les obligations, matières premières, devises et fonds multi-actifs sont écartés. TradingView ne documente pas ses codes de classe : le code du groupe actions a été lu sur les noms des fonds.
Exemple : un ETF d'obligations d'État est rejeté comme « not an equity fund ».

### `etf_aum` — Encours (AUM)
La taille du fonds, en millions de dollars américains, telle que TradingView la donne. Un petit fonds a plus de risque de fermer ou de se négocier avec un écart acheteur-vendeur large. Le minimum est dans config.yaml.
Exemple : un fonds de 40 millions de dollars est sous un minimum de 100 millions.

### `etf_fee` — Frais
Le coût annuel du fonds (son ratio de frais), en pourcentage, prélevé sur la valeur du fonds. Ce n'est pas un frais d'IG. Le maximum est dans config.yaml.
Exemple : 0,20 veut dire 20 euros par an pour 10 000 euros investis.

### `etf_dividend` — Dividendes
Le libellé d'IG. Un fonds à capitalisation garde les dividendes dans le fonds, un fonds à distribution les verse.
Exemple : « Capitalisation » pour un fonds qui réinvestit ses dividendes.

### `etf_countries` — Premier pays (IG)
Le premier des pays qu'IG liste pour le fonds (10 au plus, sans pondération). L'ordre ressemble à un classement par poids (la plupart des fonds S&P 500 commencent par les États-Unis) mais IG ne le dit pas, et ce n'est pas une mesure d'exposition. Survole la cellule pour voir toute la liste.
Exemple : un fonds monde commence par les États-Unis.

### `etf_score` — Score et rang
Compare les ETFs affichés : par défaut la moitié du score est le percentile des frais (le moins cher est le meilleur) et l'autre moitié le percentile de l'encours (le plus gros est le meilleur) ; les poids sont dans config.yaml. Le score est recalculé sur les lignes que la zone de filtre laisse : taper `S&P 500` classe les fonds S&P 500 entre eux. Il mesure le coût et la taille du fonds, pas ce dans quoi il investit, ni la fidélité avec laquelle il suit son indice. Avec une seule ligne il n'y a rien à comparer.
Exemple : parmi les fonds S&P 500, le moins cher et le plus gros a un score proche de 100.

## 8. Glossaire

Définitions générales des termes employés dans les pages. Elles ne donnent aucun chiffre du système : les chiffres sont dans les pages.

### `term_snapshot` — Relevé du compte
Une photo de votre compte IG à un instant donné : positions, quantités, valeur et liquidités. Un relevé n'est jamais modifié ensuite ; l'historique du compte est la suite de ces photos.
Exemple : chaque synchronisation enregistre un relevé.

### `term_pnl` — Gain ou perte
Ce que vaut un investissement maintenant moins ce que vous avez payé, taxe sur les transactions comprise. Il est latent tant que vous détenez la valeur et réalisé une fois vendue.
Exemple : acheté 1 000 EUR et valant 1 100 EUR : un gain de 100 EUR, soit +10 %.

### `term_gain` — Gain
La valeur du compte moins tout l'argent que vous y avez versé (les crédits que vous avez classés comme versements). Il compte tout : ventes, lignes encore détenues, dividendes, impôt et frais. C'est le chiffre des pages Aujourd'hui et Performance, lu à la dernière valeur donnée par IG.
Exemple : 4 000 EUR versés et un compte qui vaut 3 600 EUR : un gain de -400 EUR.

### `term_gain_lines` — Gain, ligne par ligne
Le même gain du compte, réparti par action et par ETF : ce que les ventes ont rapporté, ce que la part encore détenue vaut au-dessus ou au-dessous de son coût, et les dividendes. Il est lu au dernier jour clôturé de l'ETF de référence, pour que la comparaison avec l'ETF se fasse le même jour des deux côtés : il peut différer de la page Aujourd'hui des mouvements d'une journée.
Exemple : une ligne achetée 100 EUR, moitié vendue 60 EUR, l'autre moitié valant 45 EUR : +5 EUR pour cette ligne.

### `term_unrealized` — Plus-value latente des lignes détenues
Le gain calculé par IG sur les positions que vous détenez encore, au dernier relevé : leur valeur moins ce qu'elles ont coûté. Ce que vos ventes passées ont gagné ou perdu et les dividendes n'y sont pas.
Exemple : une ligne vendue le mois dernier avec 50 EUR de perte : cette perte n'est plus dans ce chiffre, elle reste dans le gain du compte.

### `term_twr` — Rendement pondéré par le temps
La performance du compte lui-même, sans l'effet de vos versements et retraits. C'est le chiffre à comparer à un ETF ou à un autre investisseur.
Exemple : un gros versement juste avant une baisse ne le change pas, car chaque période est enchaînée à la suivante.

### `term_xirr` — Rendement pondéré par les flux (XIRR)
Le taux annuel auquel l'argent que vous avez versé aurait grossi pour atteindre la valeur d'aujourd'hui, chaque versement étant compté depuis sa date. Il dépend du moment de vos versements. Sur une courte période, le chiffre annuel est extrapolé et peu fiable.
Exemple : 5 % veut dire que vos versements ont grossi comme s'ils avaient rapporté 5 % par an.

### `term_flat_tax` — Flat tax (PFU)
En France, le taux unique qui taxe les gains de vente de titres et les dividendes d'un compte-titres ordinaire. La page Performance ne fait qu'une estimation, avec le taux de config.yaml : ce n'est pas une déclaration d'impôt.
Exemple : un gain réalisé net de 1 000 EUR est taxé au taux unique, et une perte nette est reportée pour réduire les gains suivants.

### `term_shadow` — Portefeuille témoin
Ce que vaudraient aujourd'hui vos versements si chacun avait été placé, à la même date, dans un ETF de référence plutôt que dans vos propres choix. Il répond à la question : ne rien faire de malin aurait-il été mieux ?
Exemple : si votre compte vaut moins que le portefeuille témoin, l'ETF a fait mieux.

### `term_spread` — Spread
L'écart entre le prix auquel vous pouvez acheter et celui auquel vous pouvez vendre au même instant. C'est un coût payé à chaque transaction.
Exemple : acheté à 100,10 puis revendu juste après à 100,00 : le spread a coûté 0,10 par action.

### `term_isin` — ISIN
Le code international qui identifie un titre : deux lettres pour le pays, neuf caractères et une clé de contrôle. Il est le même sur toutes les places, il désigne donc la société ou le fonds, contrairement à un ticker.
Exemple : une même action cotée sur deux places a deux tickers mais un seul ISIN.

### `term_pack` — Dossier d'analyse
Le fichier que Python prépare pour une analyse : vos positions, les chiffres de la valeur, ses prix et les règles. Il ne contient que des faits calculés par Python. Vous ne l'écrivez jamais vous-même.
Exemple : le dossier d'une action contient son historique de prix, ses ratios et la taille de votre position.

### `term_prompt` — Prompt
Le texte que vous copiez dans ChatGPT ou Claude : les règles, la tâche, le format de la réponse et le dossier. Copiez-le tel quel, en entier.
Exemple : le bouton Copier le prompt le place dans votre presse-papiers ; vous le collez dans la conversation du modèle.

### `term_verdict` — Verdicts
La décision proposée par le modèle. Pour une valeur que vous détenez : HOLD (garder), ADD (acheter plus), TRIM (vendre une partie), EXIT (tout vendre). Pour une valeur que vous ne détenez pas : BUY (acheter), WATCH (la suivre sans acheter), AVOID (éviter). Python applique ses propres règles avant d'afficher le verdict final, et vous passez l'ordre vous-même.
Exemple : TRIM sur une valeur devenue une très grosse part du compte.

### `term_conviction` — Conviction
Le degré de certitude que le modèle déclare pour son verdict : faible, moyenne ou forte. C'est une déclaration du modèle, pas une probabilité mesurée.
Exemple : une conviction forte doit quand même passer les règles de Python avant qu'un ordre soit dimensionné.

### `term_thesis` — Thèse
La raison de détenir ou d'acheter une valeur, en quelques phrases : ce que fait bien l'entreprise, pourquoi le cours devrait monter, et ce que le marché ne voit peut-être pas.
Exemple : un leader de son secteur dont les marges progressent et que le cours ne reflète pas encore.

### `term_kill` — Signal d'invalidation
Un fait qui, s'il se produit, prouve que la thèse est fausse et demande de revoir la valeur, quoi que fasse le cours.
Exemple : le chiffre d'affaires baisse deux trimestres de suite.

### `term_entry` — Condition d'entrée
Ce qui doit être vrai avant d'acheter une valeur seulement suivie : un prix, ou un événement comme de nouveaux résultats.
Exemple : acheter si le cours passe sous 40.

### `term_max_buy` — Prix d'achat maximal
Le prix le plus haut auquel, selon l'analyse, acheter vaut encore la peine. Au-dessus, le conseil est d'attendre.
Exemple : avec un prix d'achat maximal de 50, une action à 55 n'est pas encore un achat.

### `term_p_beat` — Probabilité de battre la référence
L'estimation du modèle lui-même que l'action fera mieux que l'ETF de référence sur l'horizon de l'analyse. C'est un avis du modèle, pas un résultat mesuré : la page Qualité des avis vérifie ensuite si ces avis étaient justes.
Exemple : 60 % veut dire que le modèle juge plus probable qu'improbable que l'action batte l'ETF.
