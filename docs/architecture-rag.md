# Architecture du socle RAG Droit & Fiscalité (AuditSP)

## 1. Modèle de déploiement retenu : Client privé + Socle de connaissances hébergé

Afin de maximiser la confidentialité des pièces de DSP (conventions, CEP Excel, annexes sociales art. L. 1224-1 C. trav.) tout en garantissant une mise à jour continue du droit :

- **Côté client (local ou serveur privé du client)** :
  - Ingestion & parsing PDF/Excel, moteur déterministe Python/Pandas, Playbook privé et dossiers DSP.
  - Appels LLM directement vers l'endpoint **IA entreprise** du client (avec garantie *Zero Data Retention*).
  - **Aucune donnée client brute** ne transite vers les serveurs d'AuditSP.
- **Côté AuditSP hébergé (API en lecture seule)** :
  - **RAG Droit & Fiscalité** (codes ciblés, BOFiP ciblé, jurisprudence structurante CE/CAA/CJUE).
  - **Base 100 % Open Data publique** (ratios financiers/sectoriels en SQL + clauses types de DSP/RAD publics en vecteurs).
- **Articulation par *Query Rewriting*** : le client envoie uniquement des **requêtes juridiques abstraites** (jamais de clause brute de contrat) à la base RAG hébergée.

---

## 2. Périmètre V1.1 du RAG Droit & Fiscalité (après checkup théorique)

Le périmètre est volontairement **fermé et ciblé** pour éviter le bruit vectoriel (notamment la confusion entre marchés publics Partie II CCP et concessions Partie III), complété à la demande par le connecteur MCP Légifrance :

| Bloc | Sources officielles | Périmètre exact V1.1 (`src/rag/corpus_scope.yaml`) | Enjeux DSP couverts |
| :--- | :--- | :--- | :--- |
| **1. Concessions** | CCP | Titre préliminaire (`L. 1` à `L. 6`), Titre II Concessions (`L. 1120-1` à `L. 1121-4`), Troisième partie Concessions (`L. 3000-1` et s., `R. 3111-1` et s.) | Risque d'exploitation, **imprévision (`L. 6`)**, durée, biens de retour/reprise, RAD, seuils d'avenants 10 % / 50 %, résiliation |
| **2. DSP locales & FCTVA** | CGCT | `L. 1411-1` à `L. 1411-19`, `R. 1411-1` à `R. 1411-8`, **CCSPL (`L. 1413-1`)**, SPIC (`L. 2224-1`, `L. 2224-2`), **FCTVA (`L. 1615-1` et s.)** | Commission DSP, avis CCSPL obligatoire, RAD, subventions SPIC, éligibilité FCTVA des biens concédés |
| **3. Social & domaine** | Code du travail & CG3P | `L. 1224-1` à `L. 1224-4` C. trav., `L. 2125-1` et s. CG3P | Reprise du personnel (annexe sociale), redevances d'occupation du domaine public |
| **4. Fiscalité DSP** | **CGI (5 articles ciblés)** & **BOFiP (12 fiches vérifiées)** | CGI `256 B`, `266`, `39`, `42 septies`, `1382` + BOFiP `BOI-TVA-BASE-10-10-50`, `BOI-TVA-CHAMP-10-20-10-10/20/30`, `BOI-TVA-DED-20-10-20`, `BOI-BIC-AMT-20-40-40`, `BOI-BIC-PROV-30-30-20-10/20`, `BOI-BIC-PDSTK-10-30-10-10/20`, `BOI-IF-TFB-10-50-10-20/30` | TVA subventions & indemnités, personnes publiques, prorata, amortissements de caducité, provisions renouvellement, étalement 42 septies, TFPB biens concédés |
| **5. Jurisprudence** | CE & CJUE | 9 arrêts fondateurs (*Lambesc*, *Office des produits wallons*, *Olivet*, *Béziers I & II*, *CCI de Nîmes*, *Douai*, *Mont-Saint-Michel*, *Alliance*) | Risque d'exploitation, critères TVA subventions, durée, loyauté/résiliation, biens de retour, modification substantielle |

### Angles morts identifiés hors V1.1 (à suivre ou couvrir par MCP / V1.2)
- **Taux réduits sectoriels TVA** (`art. 278-0 bis` / `279` CGI + BOFiP `BOI-TVA-LIQ-30-20`) : eau, assainissement, transports, déchets, réseaux de chaleur — à ajouter par profil sectoriel ou via MCP Légifrance.
- **Plan Comptable Général (PCG / ANC)** : écritures comptables des concessions (comptes de biens mis en concession, amortissement de caducité vs technique) — non codifié dans Légifrance, partiellement couvert par les fiches `BOI-BIC-AMT-20-40-40` et `BOI-BIC-PROV-30-30-20-10/20`.
- **Codes sectoriels** (Code de l'environnement, Code des transports, Code de la santé publique, Code du sport) : volontairement hors socle cœur pour éviter le bruit, interrogés en direct via le filet de sécurité MCP Légifrance.

---

## 3. Mécanismes techniques anti-perte de subtilités

1. **Séparation *Skills* vs *RAG*** : les grilles `skills/` décomposent chaque notion ambiguë (ex. une subvention → 4 sous-requêtes : TVA lien au prix, prorata déduction, IS équipement 42 septies, `L. 2224-2` + risque d'exploitation) ; la base RAG fournit exclusivement les **textes primaires officiels** opposables.
2. **Découpage structurel + *Parent-Child Retrieval*** :
   - Codes (Légifrance) : recherche sur l'article (`LegalChunk`), restitution de la section complète (`LegalDocument`).
   - BOFiP (Open Data DGFiP) : recherche sur le paragraphe numéroté officiel (`§ 10`, `§ 140`…), restitution de la division `<h1>` complète (principe + exceptions réunis).
3. **Filtrage temporel (`effective_from` / `effective_to`)** : permet d'interroger le droit en vigueur à la date de signature ou d'exécution du contrat audité.
4. **Recherche hybride** : recherche plein texte exacte (BM25 / FTS5 avec boost exact sur les cotes `L. 3135-1`, `L. 2224-2`, `BOI-TVA-BASE-10-10-50`) + filtres métadonnées (`source_type`, `themes`, `as_of_date`), prête pour l'ajout d'embeddings (`pgvector`) en production.
