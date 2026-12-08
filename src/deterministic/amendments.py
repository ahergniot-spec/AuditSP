"""Calculateur deterministe des seuils d'avenants DSP / concessions (Python pur + Decimal).

Implemente sans aucun LLM les regles chiffrees du Code de la commande publique
(art. L. 3135-1, R. 3135-1 a R. 3135-9) et du CGCT (art. L. 1411-6 : avis CDSP > 5 %).
Toutes les comparaisons de seuils sont effectuees en arithmetique exacte Decimal
avant tout arrondi d'affichage.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

# Seuil europeen des concessions 2026-2027 (Reglement delegue UE 2025/2151,
# Avis NOR ECOM2600976V annexe au CCP, applicable a compter du 1er janvier 2026).
DEFAULT_EU_CONCESSION_THRESHOLD_EUR = Decimal("5404000")

LOW_VALUE_THRESHOLD_PCT = Decimal("10")
MAX_UNITARY_THRESHOLD_PCT = Decimal("50")
CDSP_OPINION_THRESHOLD_PCT = Decimal("5")

_HUNDRED = Decimal("100")
_DISPLAY_QUANT = Decimal("0.01")


class AuthorityType(StrEnum):
    """Qualite de l'autorite concedante (impacte le plafond de 50 % de l'art. R. 3135-3 CCP)."""

    POUVOIR_ADJUDICATEUR = "pouvoir_adjudicateur"
    ENTITE_ADJUDICATRICE = "entite_adjudicatrice"


class AmendmentLegalBasis(StrEnum):
    """Fondement juridique invoque pour la modification (art. L. 3135-1 & R. 3135-1 a R. 3135-9)."""

    CLAUSE_REEXAMEN = "clause_reexamen"  # R. 3135-1
    TRAVAUX_SERVICES_SUPPLEMENTAIRES = "travaux_services_supplementaires"  # R. 3135-2 & R. 3135-3
    CIRCONSTANCES_IMPREVUES = "circonstances_imprevues"  # R. 3135-5 & R. 3135-3
    SUBSTITUTION_CONCESSIONNAIRE = "substitution_concessionnaire"  # R. 3135-6
    MODIFICATION_NON_SUBSTANTIELLE = "modification_non_substantielle"  # R. 3135-7
    FAIBLE_MONTANT = "faible_montant"  # R. 3135-8 & R. 3135-9


class ComplianceVerdict(StrEnum):
    """Verdict deterministe de conformite chiffree du projet d'avenant."""

    CONFORME = "conforme"
    ALERTE_VIGILANCE = "alerte_vigilance"
    NON_CONFORME = "non_conforme"


class AmendmentItem(BaseModel):
    """Avenant signe ou projet d'avenant soumis au controle de seuils."""

    amendment_id: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1)
    amount_eur: Decimal = Field(
        ...,
        description="Montant HT de la modification (positif ou negatif).",
    )
    basis: AmendmentLegalBasis
    signed_date: date | None = None


class ContractAmendmentContext(BaseModel):
    """Contexte financier et juridique complet d'une DSP pour l'audit d'un projet d'avenant."""

    contract_id: str = Field(..., min_length=1)
    initial_amount_eur: Decimal = Field(..., gt=Decimal("0"))
    updated_initial_amount_eur: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Montant initial actualise (art. R. 3135-4 CCP : indexation / inflation).",
    )
    authority_type: AuthorityType = AuthorityType.POUVOIR_ADJUDICATEUR
    is_local_dsp: bool = True
    european_threshold_eur: Decimal = Field(
        default=DEFAULT_EU_CONCESSION_THRESHOLD_EUR,
        gt=Decimal("0"),
    )
    existing_amendments: list[AmendmentItem] = Field(default_factory=list)
    proposed_amendment: AmendmentItem

    @model_validator(mode="after")
    def _validate_unique_amendment_ids(self) -> ContractAmendmentContext:
        ids = [a.amendment_id for a in self.existing_amendments] + [
            self.proposed_amendment.amendment_id
        ]
        if len(ids) != len(set(ids)):
            raise ValueError("Les identifiants d'avenants doivent etre uniques dans le dossier.")
        return self

    @property
    def reference_amount_eur(self) -> Decimal:
        """Montant de reference au sens de l'article R. 3135-4 CCP."""
        return (
            self.updated_initial_amount_eur
            if self.updated_initial_amount_eur is not None
            else self.initial_amount_eur
        )


class ThresholdCheckResult(BaseModel):
    """Resultat detaille d'une regle de seuil deterministe."""

    rule_code: str
    legal_reference: str
    triggered: bool
    is_blocking: bool
    computed_value: Decimal
    threshold_value: Decimal
    unit: str
    message: str


class AmendmentAuditReport(BaseModel):
    """Rapport chiffre deterministe produit pour un projet d'avenant DSP."""

    contract_id: str
    proposed_amendment_id: str
    legal_basis: AmendmentLegalBasis
    reference_amount_eur: Decimal
    proposed_amount_eur: Decimal
    proposed_pct: Decimal
    cumulative_total_eur: Decimal
    cumulative_total_pct: Decimal
    cumulative_low_value_eur: Decimal
    cumulative_low_value_pct: Decimal
    cumulative_50pct_regime_eur: Decimal
    cumulative_50pct_regime_pct: Decimal
    cdsp_opinion_required: bool
    deliberative_assembly_vote_required: bool
    verdict: ComplianceVerdict
    checks: list[ThresholdCheckResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _exact_pct(amount: Decimal, reference: Decimal) -> Decimal:
    return (amount * _HUNDRED) / reference


def _round_display(value: Decimal) -> Decimal:
    return value.quantize(_DISPLAY_QUANT, rounding=ROUND_HALF_UP)


def evaluate_amendment_thresholds(context: ContractAmendmentContext) -> AmendmentAuditReport:
    """Evalue deterministement tous les seuils legaux CCP & CGCT pour un projet d'avenant."""
    ref_amount = context.reference_amount_eur
    proposed = context.proposed_amendment
    all_amendments = [*context.existing_amendments, proposed]

    # Calculs exacts (non arrondis) pour les comparaisons aux bornes
    proposed_pct_exact = _exact_pct(proposed.amount_eur, ref_amount)
    proposed_abs_pct_exact = _exact_pct(abs(proposed.amount_eur), ref_amount)

    cumulative_total_eur = sum((a.amount_eur for a in all_amendments), Decimal("0"))
    cumulative_total_pct_exact = _exact_pct(cumulative_total_eur, ref_amount)

    low_value_amendments = [
        a for a in all_amendments if a.basis == AmendmentLegalBasis.FAIBLE_MONTANT
    ]
    cumulative_low_value_eur = sum((a.amount_eur for a in low_value_amendments), Decimal("0"))
    cumulative_low_value_pct_exact = _exact_pct(cumulative_low_value_eur, ref_amount)
    cumulative_low_value_abs_eur = abs(cumulative_low_value_eur)
    cumulative_low_value_abs_pct_exact = _exact_pct(cumulative_low_value_abs_eur, ref_amount)

    regime_50_bases = {
        AmendmentLegalBasis.TRAVAUX_SERVICES_SUPPLEMENTAIRES,
        AmendmentLegalBasis.CIRCONSTANCES_IMPREVUES,
    }
    regime_50_amendments = [a for a in all_amendments if a.basis in regime_50_bases]
    cumulative_50_eur = sum((a.amount_eur for a in regime_50_amendments), Decimal("0"))
    cumulative_50_pct_exact = _exact_pct(cumulative_50_eur, ref_amount)

    checks: list[ThresholdCheckResult] = []
    warnings: list[str] = []

    # 1. Regime faible montant (art. R. 3135-8 et R. 3135-9 CCP) :
    #    montant cumule STRICTEMENT inferieur a 10 % ET STRICTEMENT inferieur au seuil UE.
    if proposed.basis == AmendmentLegalBasis.FAIBLE_MONTANT:
        exceeds_10_pct = cumulative_low_value_abs_pct_exact >= LOW_VALUE_THRESHOLD_PCT
        checks.append(
            ThresholdCheckResult(
                rule_code="CCP_R3135_8_10PCT",
                legal_reference="Art. R. 3135-8 & R. 3135-9 CCP",
                triggered=exceeds_10_pct,
                is_blocking=exceeds_10_pct,
                computed_value=_round_display(cumulative_low_value_abs_pct_exact),
                threshold_value=LOW_VALUE_THRESHOLD_PCT,
                unit="%",
                message=(
                    "Cumul des modifications de faible montant >= 10 % du montant de reference : "
                    "le fondement R. 3135-8 n'est pas applicable."
                    if exceeds_10_pct
                    else "Cumul des modifications de faible montant strictement inferieur a 10 %."
                ),
            )
        )

        exceeds_eu_threshold = cumulative_low_value_abs_eur >= context.european_threshold_eur
        checks.append(
            ThresholdCheckResult(
                rule_code="CCP_R3135_8_EU_THRESHOLD",
                legal_reference="Art. R. 3135-8 & R. 3135-9 CCP (seuil europeen)",
                triggered=exceeds_eu_threshold,
                is_blocking=exceeds_eu_threshold,
                computed_value=_round_display(cumulative_low_value_abs_eur),
                threshold_value=context.european_threshold_eur,
                unit="EUR",
                message=(
                    "Cumul des modifications de faible montant >= seuil europeen des concessions "
                    f"({context.european_threshold_eur} EUR HT) : fondement R. 3135-8 inapplicable."
                    if exceeds_eu_threshold
                    else "Cumul des modifications de faible montant inferieur au seuil europeen."
                ),
            )
        )

    # 2. Regime travaux/services supplementaires (R. 3135-2) ou circonstances imprevues (R. 3135-5)
    #    Plafond de 50 % par modification pour les pouvoirs adjudicateurs (R. 3135-3).
    if proposed.basis in regime_50_bases:
        if context.authority_type == AuthorityType.POUVOIR_ADJUDICATEUR:
            exceeds_50_pct = proposed_abs_pct_exact > MAX_UNITARY_THRESHOLD_PCT
            checks.append(
                ThresholdCheckResult(
                    rule_code="CCP_R3135_3_50PCT",
                    legal_reference="Art. R. 3135-3 & R. 3135-5 CCP",
                    triggered=exceeds_50_pct,
                    is_blocking=exceeds_50_pct,
                    computed_value=_round_display(proposed_abs_pct_exact),
                    threshold_value=MAX_UNITARY_THRESHOLD_PCT,
                    unit="%",
                    message=(
                        "Modification unitaire strictement superieure au plafond legal de 50 % "
                        "(pouvoir adjudicateur)."
                        if exceeds_50_pct
                        else "Modification unitaire inferieure ou egale au plafond legal de 50 %."
                    ),
                )
            )

            # Alerte anti-contournement (R. 3135-3 al. 2) si cumul > 50 % sur plusieurs avenants
            if (
                len(regime_50_amendments) > 1
                and not exceeds_50_pct
                and abs(cumulative_50_pct_exact) > MAX_UNITARY_THRESHOLD_PCT
            ):
                checks.append(
                    ThresholdCheckResult(
                        rule_code="CCP_R3135_3_CIRCUMVENTION_ALERT",
                        legal_reference="Art. R. 3135-3 al. 2 CCP",
                        triggered=True,
                        is_blocking=False,
                        computed_value=_round_display(abs(cumulative_50_pct_exact)),
                        threshold_value=MAX_UNITARY_THRESHOLD_PCT,
                        unit="%",
                        message=(
                            "Plusieurs modifications successives R. 3135-2/R. 3135-5 cumulent "
                            "plus de 50 % : verifier l'absence de contournement des obligations "
                            "de publicite et de mise en concurrence."
                        ),
                    )
                )
                warnings.append(
                    "Vigilance R. 3135-3 al. 2 : cumul multi-avenants > 50 % sous le regime "
                    "travaux supplementaires / circonstances imprevues."
                )
        else:
            warnings.append(
                "Entite adjudicatrice : le plafond chiffre de 50 % (art. R. 3135-3 CCP) ne "
                "s'applique pas, sous reserve du maintien de la nature globale du contrat."
            )

    # 3. Seuil procedural local : avis obligatoire de la CDSP si augmentation > 5 % (L. 1411-6 CGCT)
    cdsp_opinion_required = False
    deliberative_assembly_vote_required = context.is_local_dsp
    if context.is_local_dsp:
        # L. 1411-6 vise l'augmentation du montant global superieure a 5 %
        effective_increase_pct = max(proposed_pct_exact, cumulative_total_pct_exact)
        cdsp_opinion_required = effective_increase_pct > CDSP_OPINION_THRESHOLD_PCT
        checks.append(
            ThresholdCheckResult(
                rule_code="CGCT_L1411_6_CDSP_5PCT",
                legal_reference="Art. L. 1411-6 CGCT",
                triggered=cdsp_opinion_required,
                is_blocking=False,
                computed_value=_round_display(effective_increase_pct),
                threshold_value=CDSP_OPINION_THRESHOLD_PCT,
                unit="%",
                message=(
                    "Augmentation du montant global strictement superieure a 5 % : "
                    "avis prealable obligatoire de la Commission DSP (art. L. 1411-5/L. 1411-6) "
                    "avant vote de l'assemblee deliberante."
                    if cdsp_opinion_required
                    else "Augmentation inferieure ou egale a 5 % : pas d'avis CDSP requis au titre "
                    "du seuil chiffre (vote de l'assemblee deliberante toujours requis)."
                ),
            )
        )
        if cdsp_opinion_required:
            warnings.append(
                "Formalite substantielle (art. L. 1411-6 CGCT) : saisir la Commission DSP pour "
                "avis prealable avant deliberation."
            )

    # Verdict deterministe global
    has_blocking = any(c.is_blocking for c in checks)
    has_alert = any(c.triggered and not c.is_blocking for c in checks) or bool(warnings)
    if has_blocking:
        verdict = ComplianceVerdict.NON_CONFORME
    elif has_alert:
        verdict = ComplianceVerdict.ALERTE_VIGILANCE
    else:
        verdict = ComplianceVerdict.CONFORME

    return AmendmentAuditReport(
        contract_id=context.contract_id,
        proposed_amendment_id=proposed.amendment_id,
        legal_basis=proposed.basis,
        reference_amount_eur=ref_amount,
        proposed_amount_eur=proposed.amount_eur,
        proposed_pct=_round_display(proposed_pct_exact),
        cumulative_total_eur=cumulative_total_eur,
        cumulative_total_pct=_round_display(cumulative_total_pct_exact),
        cumulative_low_value_eur=cumulative_low_value_eur,
        cumulative_low_value_pct=_round_display(cumulative_low_value_pct_exact),
        cumulative_50pct_regime_eur=cumulative_50_eur,
        cumulative_50pct_regime_pct=_round_display(cumulative_50_pct_exact),
        cdsp_opinion_required=cdsp_opinion_required,
        deliberative_assembly_vote_required=deliberative_assembly_vote_required,
        verdict=verdict,
        checks=checks,
        warnings=warnings,
    )
