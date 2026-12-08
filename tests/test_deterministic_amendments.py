"""Tests exhaustifs du calculateur deterministe des seuils d'avenants DSP (CCP & CGCT)."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.deterministic.amendments import (
    DEFAULT_EU_CONCESSION_THRESHOLD_EUR,
    AmendmentItem,
    AmendmentLegalBasis,
    AuthorityType,
    ComplianceVerdict,
    ContractAmendmentContext,
    evaluate_amendment_thresholds,
)


def _check_by_code(report_checks: list, code: str):
    return next(c for c in report_checks if c.rule_code == code)


@pytest.mark.parametrize(
    ("amount_str", "expected_exceeds_10", "expected_verdict"),
    [
        # 9,99 % : conforme au seuil R. 3135-8 (< 10 %), mais > 5 % -> alerte CDSP
        ("99900", False, ComplianceVerdict.ALERTE_VIGILANCE),
        # 9,9999 % : strictement < 10 % meme si l'affichage arrondi vaut 10,00 %
        ("99999", False, ComplianceVerdict.ALERTE_VIGILANCE),
        # 10,00 % exact : NON CONFORME (art. R. 3135-8 exige STRICTEMENT inferieur a 10 %)
        ("100000", True, ComplianceVerdict.NON_CONFORME),
        # 10,01 % : NON CONFORME
        ("100100", True, ComplianceVerdict.NON_CONFORME),
    ],
)
def test_low_value_10_percent_exact_boundaries(
    amount_str: str,
    expected_exceeds_10: bool,
    expected_verdict: ComplianceVerdict,
) -> None:
    """Verifie les bornes exactes 9,99 %, 9,9999 %, 10,00 % et 10,01 % (art. R. 3135-8)."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-EAU-01",
        initial_amount_eur=Decimal("1000000"),
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Extension perimetre",
            amount_eur=Decimal(amount_str),
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    check_10 = _check_by_code(report.checks, "CCP_R3135_8_10PCT")

    assert check_10.triggered is expected_exceeds_10
    assert check_10.is_blocking is expected_exceeds_10
    assert report.verdict == expected_verdict


def test_low_value_multi_amendment_accumulation_r3135_9() -> None:
    """Cumul de plusieurs avenants R. 3135-8 (4 % + 4 % + 2 % = 10,00 % -> NON CONFORME)."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-TRANSPORTS-02",
        initial_amount_eur=Decimal("2000000"),
        existing_amendments=[
            AmendmentItem(
                amendment_id="AV-1",
                label="Avenant 1 faible montant",
                amount_eur=Decimal("80000"),  # 4 %
                basis=AmendmentLegalBasis.FAIBLE_MONTANT,
            ),
            AmendmentItem(
                amendment_id="AV-2",
                label="Avenant 2 clause de reexamen (hors cumul R. 3135-9)",
                amount_eur=Decimal("300000"),  # 15 % sous R. 3135-1
                basis=AmendmentLegalBasis.CLAUSE_REEXAMEN,
            ),
            AmendmentItem(
                amendment_id="AV-3",
                label="Avenant 3 faible montant",
                amount_eur=Decimal("80000"),  # 4 % -> cumul faible montant = 8 %
                basis=AmendmentLegalBasis.FAIBLE_MONTANT,
            ),
        ],
        proposed_amendment=AmendmentItem(
            amendment_id="AV-4",
            label="Avenant 4 faible montant (+2 %)",
            amount_eur=Decimal("40000"),  # cumul faible montant = 200 000 = 10,00 %
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)

    assert report.cumulative_low_value_eur == Decimal("200000")
    assert report.cumulative_low_value_pct == Decimal("10.00")
    assert report.cumulative_total_eur == Decimal("500000")
    assert report.cumulative_total_pct == Decimal("25.00")
    assert report.verdict == ComplianceVerdict.NON_CONFORME
    assert _check_by_code(report.checks, "CCP_R3135_8_10PCT").is_blocking is True


@pytest.mark.parametrize(
    ("amount_str", "expected_exceeds_eu"),
    [
        ("5403999.99", False),
        ("5404000.00", True),
        ("5404000.01", True),
    ],
)
def test_low_value_european_threshold_2026_2027(
    amount_str: str,
    expected_exceeds_eu: bool,
) -> None:
    """Meme sous 10 % (grosse concession de 100 M EUR), le seuil UE (5 404 000 EUR HT) bloque."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-AUTOROUTE-03",
        initial_amount_eur=Decimal("100000000"),  # 100 M EUR -> 5,4 % < 10 %
        is_local_dsp=False,
        european_threshold_eur=DEFAULT_EU_CONCESSION_THRESHOLD_EUR,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Modification faible montant sur grande concession",
            amount_eur=Decimal(amount_str),
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    check_eu = _check_by_code(report.checks, "CCP_R3135_8_EU_THRESHOLD")
    check_10 = _check_by_code(report.checks, "CCP_R3135_8_10PCT")

    assert check_10.triggered is False
    assert check_eu.triggered is expected_exceeds_eu
    assert check_eu.is_blocking is expected_exceeds_eu
    if expected_exceeds_eu:
        assert report.verdict == ComplianceVerdict.NON_CONFORME
    else:
        assert report.verdict == ComplianceVerdict.CONFORME


@pytest.mark.parametrize(
    ("amount_str", "expected_exceeds_50"),
    [
        ("499900", False),  # 49,99 % -> legal
        ("500000", False),  # 50,00 % exact -> legal ("ne peut etre superieur a 50 %")
        ("500100", True),  # 50,01 % -> NON CONFORME
    ],
)
def test_50_percent_unitary_cap_boundaries_r3135_3(
    amount_str: str,
    expected_exceeds_50: bool,
) -> None:
    """Verifie les bornes 49,99 %, 50,00 % (conforme) et 50,01 % (non conforme) de R. 3135-3."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-DECHETS-04",
        initial_amount_eur=Decimal("1000000"),
        is_local_dsp=False,
        authority_type=AuthorityType.POUVOIR_ADJUDICATEUR,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Circonstances imprevues",
            amount_eur=Decimal(amount_str),
            basis=AmendmentLegalBasis.CIRCONSTANCES_IMPREVUES,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    check_50 = _check_by_code(report.checks, "CCP_R3135_3_50PCT")

    assert check_50.triggered is expected_exceeds_50
    assert check_50.is_blocking is expected_exceeds_50
    assert report.verdict == (
        ComplianceVerdict.NON_CONFORME if expected_exceeds_50 else ComplianceVerdict.CONFORME
    )


def test_50_percent_successive_modifications_trigger_circumvention_warning_not_block() -> None:
    """Deux avenants de 35 % chacun sont conformes unitairement mais declenchent l'alerte al. 2."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-CHALEUR-05",
        initial_amount_eur=Decimal("1000000"),
        is_local_dsp=False,
        existing_amendments=[
            AmendmentItem(
                amendment_id="AV-1",
                label="Travaux supplementaires 1",
                amount_eur=Decimal("350000"),  # 35 %
                basis=AmendmentLegalBasis.TRAVAUX_SERVICES_SUPPLEMENTAIRES,
            )
        ],
        proposed_amendment=AmendmentItem(
            amendment_id="AV-2",
            label="Circonstances imprevues 2",
            amount_eur=Decimal("350000"),  # 35 % -> cumul 70 % > 50 %
            basis=AmendmentLegalBasis.CIRCONSTANCES_IMPREVUES,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    assert _check_by_code(report.checks, "CCP_R3135_3_50PCT").is_blocking is False
    alert = _check_by_code(report.checks, "CCP_R3135_3_CIRCUMVENTION_ALERT")
    assert alert.triggered is True
    assert alert.is_blocking is False
    assert report.verdict == ComplianceVerdict.ALERTE_VIGILANCE


def test_entite_adjudicatrice_exempt_from_50_percent_cap() -> None:
    """Pour une entite adjudicatrice, R. 3135-3 ne fixe pas le plafond de 50 %."""
    ctx = ContractAmendmentContext(
        contract_id="CONC-RESEAU-06",
        initial_amount_eur=Decimal("1000000"),
        is_local_dsp=False,
        authority_type=AuthorityType.ENTITE_ADJUDICATRICE,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Travaux supplementaires operateur reseau",
            amount_eur=Decimal("600000"),  # 60 %
            basis=AmendmentLegalBasis.TRAVAUX_SERVICES_SUPPLEMENTAIRES,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    assert all(c.rule_code != "CCP_R3135_3_50PCT" for c in report.checks)
    assert report.verdict == ComplianceVerdict.ALERTE_VIGILANCE
    assert any("Entite adjudicatrice" in w for w in report.warnings)


@pytest.mark.parametrize(
    ("amount_str", "expected_cdsp"),
    [
        ("50000", False),  # 5,00 % exact -> pas d'avis CDSP requis ("superieure a 5 %")
        ("50100", True),  # 5,01 % -> avis prealable CDSP obligatoire
    ],
)
def test_cgct_l1411_6_cdsp_5_percent_boundary(amount_str: str, expected_cdsp: bool) -> None:
    """Verifie la borne exacte 5,00 % vs 5,01 % de saisine CDSP (art. L. 1411-6 CGCT)."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-PISCINE-07",
        initial_amount_eur=Decimal("1000000"),
        is_local_dsp=True,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Ajustement tarification",
            amount_eur=Decimal(amount_str),
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    assert report.cdsp_opinion_required is expected_cdsp
    assert report.deliberative_assembly_vote_required is True
    assert report.verdict == (
        ComplianceVerdict.ALERTE_VIGILANCE if expected_cdsp else ComplianceVerdict.CONFORME
    )


def test_r3135_4_updated_initial_amount_changes_reference_base() -> None:
    """L'actualisation R. 3135-4 releve la base de calcul (105 000 / 1 200 000 = 8,75 % < 10 %)."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-PARKING-08",
        initial_amount_eur=Decimal("1000000"),
        updated_initial_amount_eur=Decimal("1200000"),
        is_local_dsp=False,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Avenant indexe",
            amount_eur=Decimal("105000"),
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    assert report.reference_amount_eur == Decimal("1200000")
    assert report.proposed_pct == Decimal("8.75")
    assert report.verdict == ComplianceVerdict.CONFORME


def test_negative_amendment_reduction_does_not_trigger_cdsp() -> None:
    """Un avenant de diminution (-4 %) ne declenche pas l'avis CDSP (> +5 %)."""
    ctx = ContractAmendmentContext(
        contract_id="DSP-EAU-09",
        initial_amount_eur=Decimal("1000000"),
        is_local_dsp=True,
        proposed_amendment=AmendmentItem(
            amendment_id="AV-1",
            label="Reduction du perimetre",
            amount_eur=Decimal("-40000"),
            basis=AmendmentLegalBasis.FAIBLE_MONTANT,
        ),
    )
    report = evaluate_amendment_thresholds(ctx)
    assert report.proposed_pct == Decimal("-4.00")
    assert report.cdsp_opinion_required is False
    assert report.verdict == ComplianceVerdict.CONFORME


def test_validation_rejects_non_positive_initial_amount_and_duplicate_ids() -> None:
    """Pydantic rejette un montant initial <= 0 ou des IDs d'avenants en doublon."""
    with pytest.raises(ValidationError):
        ContractAmendmentContext(
            contract_id="BAD-1",
            initial_amount_eur=Decimal("0"),
            proposed_amendment=AmendmentItem(
                amendment_id="AV-1",
                label="Test",
                amount_eur=Decimal("100"),
                basis=AmendmentLegalBasis.FAIBLE_MONTANT,
            ),
        )

    with pytest.raises(ValidationError, match="uniques"):
        ContractAmendmentContext(
            contract_id="BAD-2",
            initial_amount_eur=Decimal("1000000"),
            existing_amendments=[
                AmendmentItem(
                    amendment_id="AV-1",
                    label="Existant",
                    amount_eur=Decimal("10000"),
                    basis=AmendmentLegalBasis.FAIBLE_MONTANT,
                )
            ],
            proposed_amendment=AmendmentItem(
                amendment_id="AV-1",
                label="Doublon",
                amount_eur=Decimal("10000"),
                basis=AmendmentLegalBasis.FAIBLE_MONTANT,
            ),
        )
