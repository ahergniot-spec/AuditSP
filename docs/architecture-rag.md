# Architecture du socle RAG Droit & Fiscalité (AuditSP)

## 1. Modèle de déploiement retenu : Client privé + Socle de connaissances hébergé

Afin de maximiser la confidentialité des pièces de DSP (conventions, CEP Excel, annexes sociales art. L. 1224-1 C. trav.) tout en garantissant une mise à jour continue du droit :

- **Côté client (local ou serveur privé du client)** :
  - Ingestion & parsing PDF/Excel, moteur déterministe Python/Pandas, Playbook privé et dossiers DSP.
  - Appels LLM directement vers l'endpoint **IA entreprise** du client (avec garantie *Zero Data Retention*).
  - **Aucune donnée client brute** ne transite vers les serveurs d'AuditSP.
- **Côté AuditSP hébergé (API en lecture seule)** :
  - **RAG Droit & Fiscalité** (codes ciblés, BOFiP ciblé, jurisprudence structurante CE/CAA).
  - **Base 100 % Open Data publique** (ratios financiers/sectoriels en SQL + clauses types de DSP/RAD publics en vecteurs).
- **Articulation par *Query Rewriting*** : le client envoie uniquement des **requêtes juridiques abstraites** (jamais de clause brute de contrat) à la base RAG hébergée.

---

## 2. Périmètre V1 du RAG Droit & Fiscalité (5 blocs + filet MCP)

Le périmètre est volontairement **fermé et ciblé** pour éviter le bruit vectoriel (notamment la confusion entre marchés publics et concessions), complété à la demande par le connecteur MCP Légifrance :

| Bloc | Sources officielles | Périmètre exact V1 | Enjeux DSP couverts |
| :--- | :--- | :--- | :--- |
| **1. Concessions** | Code de la commande publique (CCP) | Définition (`L. 1121-1` à `L. 1121-4`) + Troisième partie Concessions (`L. 3000-1` à `L. 3137-5`, `R. 3111-1` à `R. 3137-5`) | Risque d'exploitation, durée, biens de retour/reprise, RAD, seuils d'avenants 10 % / 50 %, résiliation |
| **2. DSP locales** | CGCT | `L. 1411-1` à `L. 1411-19`, `R. 1411-1` à `R. 1411-8`, `L. 2224-1` à `L. 2224-2` | Commission DSP, délibérations, rapport du délégataire, interdiction/exceptions subventions SPIC |
| **3. Social & domaine** | Code du travail & CG3P | `L. 1224-1` à `L. 1224-4` C. trav., `L. 2125-1` à `L. 2125-6` CG3P | Reprise du personnel (annexe sociale), redevances d'occupation du domaine public |
| **4. Fiscalité DSP** | CGI & BOFiP ciblé | TVA subventions (`BOI-TVA-BASE-10-10-10`), déduction (`BOI-TVA-DED`), IS/BIC biens concédés & amortissements de caducité (`BOI-BIC-AMT`, `BOI-BIC-PROV`), art. 266 et 42 septies CGI | Subvention liée au prix vs équilibre, prorata TVA, amortissements de caducité, provisions renouvellement |
| **5. Jurisprudence** | Conseil d'État & CAA | Corpus curaté de grands arrêts DSP (*Commune de Douai*, *Commune d'Olivet*, *Béziers I/II*, *CCI de Nîmes*, etc.) | Biens de retour, durée, modification substantielle, imprévision, indemnité de résiliation |

**Filet de sécurité MCP (niveau 2)** : toute référence sectorielle hors V1 (environnement, transports, sport, jurisprudence très récente) est interrogée en direct via l'API Légifrance (PISTE).

---

## 3. Mécanismes techniques anti-perte de subtilités

1. **Séparation *Skills* vs *RAG*** : les grilles `skills/` décomposent chaque notion ambiguë (ex. une subvention → 4 sous-requêtes : TVA lien au prix, prorata déduction, IS équipement, `L. 2224-2` + risque d'exploitation) ; la base RAG fournit exclusivement les **textes primaires officiels** opposables.
2. **Découpage structurel + *Parent-Child Retrieval*** : recherche fine au niveau de l'article ou du paragraphe BOFiP (`LegalChunk`), avec restitution de la section parente complète (`LegalDocument`) pour conserver le principe **et** ses exceptions ensemble.
3. **Filtrage temporel (`effective_from` / `effective_to`)** : permet d'interroger le droit en vigueur à la date de signature ou d'exécution du contrat audité.
4. **Recherche hybride** : recherche plein texte exacte (BM25 / FTS5, indispensable pour les cotes exactes `L. 3135-1`, `L. 2224-2`, `BOI-TVA-BASE-10-10-10`) + filtres métadonnées (`source_type`, `themes`, `as_of_date`), prête pour l'ajout d'embeddings (`pgvector`) en production.
