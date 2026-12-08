# AGENTS.md — Source unique de vérité (AuditSP)

Ce fichier définit les règles d'ingénierie impératives pour tous les agents IA (**Antigravity** et **Claude Code**) intervenant sur **AuditSP**. `CLAUDE.md` pointe uniquement vers ce fichier ; toute évolution des règles se fait exclusivement ici. Ce document doit rester concis (< 10 Ko).

---

## 1. Contexte produit & architecture cible

**AuditSP** est un SaaS B2B d'audit juridique et fiscal de **Délégations de Service Public (DSP / concessions de la commande publique française)** couvrant :
1. **Phase consultation (DCE)** : Convention de DSP, Règlement de Consultation (RC), Compte d'Exploitation Prévisionnel (CEP Excel), Inventaire des biens (biens de retour / reprise / propres), Annexe sociale (art. L. 1224-1 C. trav.).
2. **Phase exécution** : Rapports Annuels du Délégataire (RAD / CAR) et projets d'avenants (seuils légaux 10 % / 50 % et risque de modification substantielle).

### Pipeline en 5 couches + socle lecture seule
1. **Entrées** : espace client cloisonné (dossier DSP + Playbook privé).
2. **Ingestion & Parsing** (`src/ingestion/`) : parseur PDF conservant structure, tableaux et numéros de pages + extracteur Excel CEP/CAR.
3. **Orchestrateur IA** (`src/agent/`) : Skills métier (`skills/`) + connecteurs MCP (API BOAMP, Légifrance, exécution Python).
4. **Moteur déterministe** (`src/deterministic/`) : audit Excel Python/Pandas, arbres de règles métier, calcul des seuils d'avenants, diffing exact entre versions, vérificateur anti-hallucination (citations mot pour mot et renvois internes).
5. **Livrables** (`src/export/`) : matrice de risques juridique/fiscale, alertes Contrat vs CEP/RAD, export PDF/Excel, synthèse Go/No-Go.
- **Socle en lecture seule** (`src/rag/`) :
  - **RAG Droit & Fiscalité** : Code de la commande publique (CCP), CGCT, BOFiP (TVA / amortissements), jurisprudence Conseil d'État / CAA.
  - **Base 100 % Open Data publique** : ratios financiers/sectoriels en SQL + clauses types de DSP/RAD publics en vecteurs.

### Arborescence cible
- `docs/` : spécifications, architecture, ADR.
- `data/` : documents locaux de travail (**ignoré par Git**).
- `skills/juridique/` et `skills/fiscal/` : grilles d'audit métier (Markdown / YAML).
- `src/ingestion/`, `src/rag/`, `src/agent/`, `src/deterministic/`, `src/export/` : code applicatif modulaire.
- `tests/` : suite `pytest` sur fixtures synthétiques uniquement.

---

## 2. Confidentialité & cloisonnement multi-tenant (non négociable)

- **Cloisonnement strict par tenant** : tout stockage (fichiers, tables SQL, collections vectorielles, caches, Playbook, historique) doit être isolé par identifiant de tenant obligatoire dans chaque requête et chaque service.
- **Zéro partage inter-clients** : aucun document, extrait, ratio ou métadonnée d'un client ne doit être accessible à un autre client.
- **Zéro anonymisation croisée** : interdiction d'anonymiser des documents clients pour alimenter une base mutualisée.
- **Zéro réentraînement** : les fournisseurs/endpoints LLM utilisés doivent garantir l'absence de réentraînement sur les données clients.
- **Comparatifs autorisés uniquement** :
  1. le Playbook et l'historique privés du client concerné ;
  2. la base de référence 100 % Open Data publique (DSP et RAD publics).

---

## 3. Séparation stricte IA vs Moteur déterministe

**Interdiction formelle** d'utiliser un LLM pour exécuter ou valider :
- tout calcul financier ou arithmétique (CEP, CAR, marges, TVA chiffrée, amortissements, provisions, écarts prévisionnel vs réalisé) ;
- tout calcul de pourcentage ou de cumul d'avenants (seuils légaux 10 % / 50 %) ;
- tout diffing exact entre deux versions d'un document ;
- toute validation finale d'une citation textuelle ou d'un renvoi interne d'article/annexe.

**Exigences obligatoires pour `src/deterministic/` :**
- Implémenter en Python déterministe (Python pur / Pandas) tous les calculs financiers, arbres de règles métier, seuils d'avenants, diffs de versions et contrôles anti-hallucination.
- Le vérificateur anti-hallucination doit vérifier **mot pour mot** chaque citation proposée par le LLM contre le texte extrait du PDF source, confirmer le **numéro de page exact** et valider la cible de chaque renvoi interne. Toute citation non confirmée est bloquée ou explicitement rejetée avant export.
- Couvrir intégralement chaque règle, formule, borne de seuil (ex. 9,99 %, 10,00 %, 10,01 %, 50,00 %, cumul multi-avenants), diff et contrôle de citation par des tests `pytest`.

---

## 4. Routage des modèles & stratégie RAG

### Routage LLM dans le produit
- **Modèle rapide / économique** : extraction structurée vers des schémas JSON (validés par Pydantic), classification légère et *Query Rewriting* vers le RAG.
- **Modèle de raisonnement avancé** : réservé exclusivement à l'analyse juridique et fiscale complexe (qualification des risques, articulation contractuelle, risque de modification substantielle, synthèse Go/No-Go).

### Règle stricte d'interrogation du RAG Droit & Fiscalité
- **Jamais de comparaison vectorielle directe** entre une clause brute de contrat et le RAG Droit & Fiscalité (vocabulaire contractuel ≠ formulations normatives/jurisprudentielles).
- **Obligation de passer par une étape de *Query Rewriting* juridique** : transformer d'abord la clause ou le problème détecté en questions/concepts de droit positif (articles CCP, CGCT, doctrines BOFiP, notions jurisprudentielles CE/CAA) avant d'interroger le RAG.

### Connecteurs MCP
- Les connecteurs MCP (**API BOAMP**, **Légifrance**, **exécution Python**) sont orchestrés depuis `src/agent/` avec des entrées/sorties typées (Pydantic) et un accès strictement en lecture seule au socle de connaissances.

---

## 5. Séparation du métier (`skills/`) et du code (`src/`)

- **Toutes les grilles d'audit juridique et fiscale** (points de contrôle, niveaux de sévérité, critères de qualification, grilles TVA/amortissements, consignes métier) vivent **exclusivement dans `skills/juridique/` et `skills/fiscal/`** au format Markdown ou YAML.
- **Interdiction absolue** de coder en dur des grilles d'audit, des listes de risques juridiques/fiscaux ou des prompts métier dans `src/`.
- `src/` reste agnostique du contenu des grilles : il charge, valide (Pydantic) et exécute les définitions issues de `skills/`.

---

## 6. Hygiène sécurité, traçabilité & Git

- **Secrets** : ne jamais commiter de fichier `.env`, de clé API, de jeton MCP ou de secret en dur ; ne jamais les journaliser.
- **Données clients & données personnelles** : ne jamais commiter de PDF/Excel réels ni de données personnelles (notamment annexes sociales L. 1224-1). Le dossier `data/` doit toujours être ignoré par Git. Les tests utilisent uniquement des fixtures synthétiques anonymes.
- **Traçabilité des citations** : toute citation affichée dans un livrable (matrice de risques, alerte, export PDF/Excel) doit référencer une pièce source et un **numéro de page vérifié** dans le PDF source par `src/deterministic/`.
- **Logs** : ne jamais écrire de contenu confidentiel de contrat ou de tableau CEP/CAR brut dans les logs applicatifs.

---

## 7. Conventions techniques & workflow

- **Python typé** : `type hints` obligatoires sur toutes les fonctions, méthodes et structures ; **Pydantic** obligatoire pour tous les schémas JSON (sorties LLM, échanges inter-couches, configurations de skills).
- **Dépendances** : gestion exclusive via **`uv`** (`uv add`, `uv sync`, `uv run`). Ne pas utiliser `pip install` manuellement.
- **Commandes de validation standard** (à exécuter avant chaque commit/PR dès que le code Python existe) :
  - `uv run pytest`
  - `uv run ruff check .`
- **Workflow Git** : travailler sur des branches dédiées par fonctionnalité (`feat/<sujet>`, `fix/<sujet>`, `docs/<sujet>`). Ne jamais pousser de développements directement sur `main` sans instruction explicite.
- **Cohérence multi-agents** : ne pas modifier `CLAUDE.md` (qui doit rester exactement `@AGENTS.md`) ; maintenir `AGENTS.md` sous la limite de 10 Ko.

---

## 8. Pédagogie & double explication (informatique + juridique)

L'utilisateur réalise l'un de ses premiers projets de développement logiciel. Pour chaque action technique significative (architecture, Git, outils, fichiers créés, code, tests), tout agent IA doit expliquer clairement et simplement sur **deux plans complémentaires** :

1. **Plan informatique (pédagogique)** : ce qui est créé ou modifié, à quoi sert chaque outil/fichier/concept (ex. branche Git, `.gitignore`, `pyproject.toml`, `uv`, `pytest`, `ruff`, Pydantic, CI) et pourquoi ce choix est fait, en évitant le jargon non expliqué.
2. **Plan juridique & contractuel (métier DSP)** : à quel besoin concret d'audit DSP cela correspond, quels éléments contractuels, financiers ou réglementaires sont manipulés ou protégés (ex. convention de DSP, CEP/CAR, inventaire des biens de retour/reprise/propres, annexe sociale L. 1224-1, seuils d'avenants 10 % / 50 %, confidentialité client, traçabilité des citations).

