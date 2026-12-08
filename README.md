# AuditSP

**AuditSP** est une plateforme SaaS B2B d'audit juridique et fiscal automatisé dédiée aux **Délégations de Service Public (DSP)** et contrats de concession de la commande publique française.

---

## 1. Vision & périmètre métier

Les dossiers de DSP concentrent des volumes documentaires importants, des enjeux financiers pluriannuels et des risques juridiques et fiscaux imbriqués entre pièces contractuelles et modèles chiffrés. **AuditSP** combine analyse juridique assistée par IA et contrôles Python déterministes pour sécuriser chaque étape du cycle de vie d'une concession.

### Phase consultation (DCE)
Analyse croisée des pièces du Dossier de Consultation des Entreprises :
- **Convention de DSP** (durée, équilibre économique, clauses de révision/indexation, pénalités, partage des risques, résiliation, clauses de retour).
- **Règlement de Consultation (RC)** (critères de jugement, variantes, exigences de recevabilité et calendrier).
- **Compte d'Exploitation Prévisionnel (CEP Excel)** (cohérence arithmétique, hypothèses de recettes/charges, investissements, provisions et équilibre financier).
- **Inventaire des biens** (qualification et régime juridique/fiscal des **biens de retour**, **biens de reprise** et **biens propres**, amortissements de caducité).
- **Annexe sociale** (reprise du personnel au titre de l'**art. L. 1224-1 du Code du travail**, masse salariale, risques prud'homaux et charges transférées).

### Phase exécution
Suivi de la conformité juridique, financière et fiscale pendant toute la vie du contrat :
- **Rapports Annuels du Délégataire (RAD / CAR)** : contrôle de cohérence entre engagements contractuels, prévisions du CEP initial et réalisations du Compte Annuel de Résultat (CAR), suivi des renouvellements et amortissements.
- **Projets d'avenants** : contrôle déterministe des **seuils légaux (10 % / 50 %)** en cumulé et analyse du **risque de modification substantielle** au sens du Code de la commande publique (art. L. 3135-1 et R. 3135-1 à R. 3135-8).

---

## 2. Principes de confidentialité (Zéro partage)

La confidentialité des dossiers de consultation, offres, modèles financiers et données sociales est une exigence fondatrice d'AuditSP :

- **Architecture multi-tenant strictement cloisonnée** : séparation logique et technique par client des fichiers, bases de données, index de recherche, Playbooks internes et historiques d'audit.
- **Zéro partage inter-clients** : aucune donnée issue d'un client ne peut être exposée, agrégée ou réutilisée au bénéfice d'un autre client.
- **Zéro anonymisation croisée** : les documents clients ne sont jamais anonymisés pour alimenter une base mutualisée.
- **Zéro réentraînement** : aucun document client n'est utilisé pour entraîner ou affiner des modèles d'IA.
- **Sources exclusives des comparatifs et benchmarks** :
  1. **Le Playbook et l'historique privés du client** (ses propres standards contractuels, positions de négociation et dossiers antérieurs).
  2. **Une base de référence 100 % Open Data publique** (DSP et RAD publiés en open data).

---

## 3. Architecture cible (5 couches + socle de connaissances)

```text
+------------------------------------------------------------------------------+
| 1. ENTREES (Espace client cloisonne - multi-tenant)                          |
|    - Dossier DSP : Convention, RC, CEP Excel, Inventaire biens, Annexe soc.  |
|    - Suivi execution : RAD / CAR, projets d'avenants, versions successives   |
|    - Playbook interne & historique prives du client                          |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
| 2. INGESTION & PARSING                                                       |
|    - Parseur PDF fidele : structure, hierarchie, tableaux, numeros de pages  |
|    - Extracteur Excel CEP / CAR : feuilles, formules, series financieres     |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
| 3. ORCHESTRATEUR IA                                                          |
|    - Chargement des Skills metier declaratifs (Juridique & Fiscal)           |
|    - Routage LLM : modele rapide (JSON, Query Rewriting) / raisonnement      |
|    - Connecteurs MCP : API BOAMP, Legifrance, execution Python               |
+------------------+-------------------------------------------+---------------+
                   |                                           ^
                   | Interrogation lecture seule               |
                   | (apres Query Rewriting juridique)         |
                   v                                           |
+------------------------------------------------------+       |
| SOCLE DE CONNAISSANCES (Lecture seule, mutualise)    |       |
|  - RAG Droit & Fiscalite :                           |       |
|    Code de la commande publique, CGCT, BOFiP         |-------+
|    (TVA / amortissements), jurisprudence CE / CAA    |
|  - Base 100 % Open Data publique (DSP & RAD) :       |
|    Ratios financiers/sectoriels (SQL)                |
|    Clauses types publiques (vecteurs)                |
+------------------------------------------------------+
                   |
                   v
+------------------------------------------------------------------------------+
| 4. MOTEUR DETERMINISTE (Python / Pandas - 100 % testable)                    |
|    - Audit Excel CEP / CAR (calculs, ratios, equilibres, ecarts)             |
|    - Arbres de regles metier & controle strict des seuils avenants (10%/50%) |
|    - Diffing exact entre versions de documents                               |
|    - Verificateur anti-hallucination : citations mot pour mot, numeros de    |
|      pages PDF source et controle des renvois internes                       |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
| 5. LIVRABLES                                                                 |
|    - Matrice de risques juridique & fiscale (sourcee a la page)              |
|    - Alertes d'incoherences Contrat vs CEP / RAD                             |
|    - Exports PDF / Excel & synthese decisionnelle Go / No-Go                 |
+------------------------------------------------------------------------------+
```

### Principes clés d'articulation
- **Ce que fait l'IA (`src/agent/`)** : compréhension contextuelle, *Query Rewriting* juridique vers le RAG, qualification de risques complexes et rédaction de synthèses sourcées à partir des grilles `skills/`.
- **Ce que fait le moteur déterministe (`src/deterministic/`)** : tous les calculs financiers, contrôles de seuils d'avenants, comparaisons exactes de versions et vérifications finales de citations mot pour mot et de renvois internes.

---

## 4. Arborescence cible du dépôt

```text
AuditSP/
├── README.md                 # Presentation du projet (ce fichier)
├── AGENTS.md                 # Source unique de verite pour Antigravity et Claude Code
├── CLAUDE.md                 # Pointeur unique vers AGENTS.md
├── pyproject.toml            # Configuration Python, dependances uv, pytest et ruff (a venir)
├── docs/                     # Specifications fonctionnelles, architecture, ADR
├── data/                     # Donnees locales de travail (STRICTEMENT IGNORE PAR GIT)
├── skills/
│   ├── juridique/            # Grilles d'audit, checklists et criteres juridiques (MD/YAML)
│   └── fiscal/               # Grilles d'audit et regles fiscales TVA/amortissements (MD/YAML)
├── src/
│   ├── ingestion/            # Parseur PDF (structure/tableaux/pages) & extracteur Excel CEP/CAR
│   ├── rag/                  # Query Rewriting, RAG Droit/Fiscalite & Base Open Data (SQL/vecteurs)
│   ├── agent/                # Orchestrateur IA, chargement des skills, connecteurs MCP
│   ├── deterministic/        # Audit Pandas CEP/CAR, regles metier, seuils 10%/50%, diffing, verif. citations
│   └── export/               # Generation matrice de risques, exports PDF/Excel, synthese Go/No-Go
└── tests/                    # Suite pytest (fixtures synthetiques uniquement, aucune donnee reelle)
```

---

## 5. Prérequis & installation (Python avec `uv`)

> **Statut actuel du dépôt :** phase d'initialisation documentaire et de gouvernance (seuls `README.md`, `AGENTS.md` et `CLAUDE.md` sont présents). Le socle Python (`pyproject.toml`, modules `src/` et suite `tests/`) sera initialisé dans le jalon suivant.

### Prérequis
- **Python 3.12+**
- **[`uv`](https://docs.astral.sh/uv/)** (gestionnaire de paquets et d'environnements virtuels Python)
- **Git**

### Installation cible (une fois `pyproject.toml` créé)

```bash
# 1. Cloner le depot prive
git clone git@github.com:ahergniot-spec/AuditSP.git
cd AuditSP

# 2. Installer l'environnement et les dependances avec uv
uv sync

# 3. Configurer les variables d'environnement locales (jamais commitees)
cp .env.example .env
```

### Commandes standard de vérification

```bash
# Lancer la suite de tests (notamment le moteur deterministe)
uv run pytest

# Verifier le linting et le style Python
uv run ruff check .
```

---

## 6. Roadmap — V1 vs V2

### V1 — Audit DCE & Contrôle d'avenants (MVP)
- **Ingestion fidèle** : parsing PDF conservant titres, tableaux et numéros de pages + extraction structurée des classeurs Excel CEP.
- **Cloisonnement multi-tenant & Playbook privé** : chargement isolé des critères propres au client.
- **Skills métier V1** : grilles `skills/juridique/` (biens de retour/reprise/propres, durée, clauses financières, reprise L. 1224-1, risques d'avenant) et `skills/fiscal/` (TVA, subventions, amortissements de caducité).
- **Moteur déterministe V1** : audit Excel CEP sous Pandas, calcul exact des seuils d'avenants (10 % / 50 %), diffing exact de versions, vérificateur anti-hallucination des citations mot pour mot et des renvois internes.
- **Socle juridique lecture seule** : RAG Droit & Fiscalité (CCP, CGCT, BOFiP, jurisprudence CE/CAA) interrogé via *Query Rewriting* + connecteurs MCP (BOAMP, Légifrance, exécution Python).
- **Livrables V1** : matrice de risques juridique et fiscale sourcée à la page, alertes d'incohérences Contrat vs CEP, exports PDF/Excel et synthèse Go/No-Go.

### V2 — Suivi d'exécution (RAD/CAR), Benchmark Open Data & Industrialisation
- **Audit des RAD / CAR** : analyse annuelle automatisée des Rapports Annuels du Délégataire, suivi des écarts CEP prévisionnel vs CAR réalisé, contrôle des provisions de renouvellement et de l'inventaire des biens en cours d'exécution.
- **Suivi cumulatif multi-avenants** : consolidation chronologique de l'ensemble des avenants sur la durée de la DSP et détection proactive du risque de modification substantielle.
- **Base 100 % Open Data enrichie** : comparatifs sectoriels par ratios (SQL) et bibliothèque de clauses types publiques (vecteurs) issus exclusivement de DSP et RAD publics.
- **Industrialisation SaaS B2B** : connecteurs documentaires, workflows de revue juridique/fiscale (commentaires, arbitrages, piste d'audit) et templates d'export personnalisés par organisation.

---

## Gouvernance technique

Les règles d'architecture, de sécurité, de routage de modèles et de développement sont centralisées dans [`AGENTS.md`](AGENTS.md).