"""Deterministic investigation rules (Task 08): ticket lifecycle, eligibility, transaction checks and evaluation.

Everything here is a pure function of the evidence the investigator's policy lets the server read. No language model
is consulted: the model may later EXPLAIN an outcome through the privacy gateway, but never decides one.

Versions are recorded on every execution (``WORKFLOW_VERSION``) and every check (``CHECKS_VERSION``), so a result can
always be traced to the exact rules that produced it. Thresholds live in ``THRESHOLDS`` and are documented in
``docs/INVESTIGATION_AGENT_ARCHITECTURE.md``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.models.enums import CheckResult, ExecutionOutcome, FraudCaseStatus, FraudSeverity

WORKFLOW_VERSION = "fraud-investigation/1.0"
CHECKS_VERSION = "checks-2026.10"

# ------------------------------------------------------------------------------------------- lifecycle

S = FraudCaseStatus
TERMINAL = frozenset({S.AGENT_RESOLVED, S.CLOSED})
ACTIVE = frozenset({S.QUEUED, S.RUNNING})
# Statuses from which an execution may be requested (then: -> queued).
EXECUTABLE_FROM = frozenset({S.OPEN, S.FAILED, S.AWAITING_EVIDENCE})
TRANSITIONS: dict[FraudCaseStatus, frozenset[FraudCaseStatus]] = {
    S.OPEN: frozenset({S.QUEUED}),
    S.FAILED: frozenset({S.QUEUED}),
    S.AWAITING_EVIDENCE: frozenset({S.QUEUED}),
    # cancel restores the status the case had before it was queued
    S.QUEUED: frozenset({S.RUNNING, S.OPEN, S.FAILED, S.AWAITING_EVIDENCE}),
    S.RUNNING: frozenset({S.AGENT_RESOLVED, S.HUMAN_REVIEW, S.AWAITING_EVIDENCE, S.ESCALATED, S.FAILED, S.OPEN}),
    S.HUMAN_REVIEW: frozenset({S.CLOSED, S.ESCALATED}),
    S.ESCALATED: frozenset({S.CLOSED}),
    S.AGENT_RESOLVED: frozenset(),
    S.CLOSED: frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    try:
        return FraudCaseStatus(target) in TRANSITIONS[FraudCaseStatus(current)]
    except ValueError:
        return False


# ------------------------------------------------------------------------------------------- configuration

THRESHOLDS: dict[str, Any] = {
    "high_value_amount": Decimal("200000"),  # INR; a single debit at or above this is a high-value indicator
    "velocity_window_minutes": 60,  # +/- around the alerted transaction
    "velocity_min_count": 5,  # transactions of the customer inside the window
    "failed_window_hours": 24,  # before the alerted transaction
    "failed_min_count": 3,  # failed transactions inside the window (card-testing pattern)
    "unusual_hours": (0, 1, 2, 3, 4),  # transaction hour (UTC, as stored)
    "correlation_days": 30,  # other alerts of the same customer within +/- this many days
    "escalation_score": 6,  # risk score (sum of flagged check weights) at or above which the case is escalated
}
SEVERITY_WEIGHT = {FraudSeverity.LOW: 1, FraudSeverity.MEDIUM: 2, FraudSeverity.HIGH: 3, FraudSeverity.CRITICAL: 4}
# The bank's merchant directory used by the merchant-category check (synthetic demo merchants).
MERCHANT_CATEGORIES: dict[str, str] = {
    "Lotus Grocers": "groceries", "FreshCart Mart": "groceries", "Annapurna Stores": "groceries",
    "Metro Fuel Station": "fuel", "Highway Fuels": "fuel",
    "City Power Board": "utilities", "Bluewave Telecom": "utilities", "Aqua Water Board": "utilities",
    "Greenleaf Cafe": "dining", "Saffron Restaurant": "dining", "Sunrise Pharmacy": "health", "CareWell Clinic": "health",
    "Rapid Rail Tickets": "travel", "SkyHigh Airways": "travel", "Harbour Electronics": "electronics", "Circuit World": "electronics",
    "Self transfer": "transfer", "Rent - Landlord": "transfer", "School Fees - Vidya Trust": "transfer",
}  # fmt: skip
HIGH_RISK_CATEGORIES = frozenset({"electronics", "travel"})
# Alert types the system cannot verify: it stores no location or device data, so a human must review them.
HUMAN_ONLY_ALERT_TYPES = frozenset({"geo_anomaly", "new_device"})
# Alert types for which the resolution policy permits an automated close when no indicator is found.
AUTO_RESOLVABLE_TYPES = frozenset({"high_value", "velocity", "card_testing", "merchant_risk"})
AUTO_RESOLVABLE_SEVERITIES = frozenset({FraudSeverity.LOW, FraudSeverity.MEDIUM})
# Knowledge categories that count as an applicable policy citation for an automated close.
POLICY_CATEGORIES = frozenset({"fraud_policy", "investigation_sop", "escalation_guideline", "card_transaction_policy", "risk_procedure"})
# Fields that must be visible UNMASKED to run the mandatory checks (else the case awaits evidence).
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "fraud_alerts": ("id", "customer_id", "transaction_id", "alert_type", "severity", "detected_at"),
    "transactions": ("id", "customer_id", "amount", "status", "occurred_at", "txn_type"),
}


# ------------------------------------------------------------------------------------------- eligibility

AGENT_EXECUTABLE = "agent_executable"
HUMAN_REQUIRED = "human_required"
AWAITING_EVIDENCE = "awaiting_evidence"
BLOCKED = "blocked"
ELIGIBILITY_TEXT = {
    "ok": "All conditions for an automated investigation are met.",
    "already_running": "An execution is already queued or running for this case.",
    "terminal_status": "The case is already resolved or closed.",
    "retry_limit": "The case failed too many times; a human must take it over.",
    "not_assigned_to_you": "Only the investigator the case is assigned to can run it.",
    "unassigned": "The case is not assigned yet; claim it first.",
    "awaiting_decision": "The case waits for an investigator's decision.",
    "escalated": "The case is escalated and waits for an investigator's decision.",
    "critical_requires_human": "Critical alerts are always investigated by a human.",
    "no_location_or_device_data": "This alert type needs location or device data, which the system does not hold.",
    "no_linked_transaction": "The alert is not linked to a transaction, so there is no evidence to check.",
    "evidence_fields_masked": "Required evidence fields are masked or denied for your role (ask for temporary access or a policy change).",
    "not_permitted": "Your role cannot run investigations.",
}


@dataclass(frozen=True)
class Eligibility:
    label: str
    reason: str

    @property
    def explanation(self) -> str:
        return ELIGIBILITY_TEXT.get(self.reason, self.reason)

    def out(self) -> dict[str, str]:
        return {"label": self.label, "reason": self.reason, "explanation": self.explanation}


def eligibility(
    *, status: str, retry_count: int, max_retries: int, severity: str | None, alert_type: str | None, has_transaction: bool,
    masked_fields: Sequence[str], assigned_to: int | None, viewer_id: int | None, can_execute: bool,
) -> Eligibility:  # fmt: skip
    """The eligibility label of a case, from backend conditions only. ``viewer_id=None`` evaluates the case itself
    (e.g. for an administrator's overview) without the assignment condition. Priority never makes a case eligible."""
    st = FraudCaseStatus(status)
    if st in ACTIVE:
        return Eligibility(BLOCKED, "already_running")
    if st in TERMINAL:
        return Eligibility(BLOCKED, "terminal_status")
    if st is S.HUMAN_REVIEW:
        return Eligibility(HUMAN_REQUIRED, "awaiting_decision")
    if st is S.ESCALATED:
        return Eligibility(HUMAN_REQUIRED, "escalated")
    if st is S.FAILED and retry_count >= max_retries:
        return Eligibility(BLOCKED, "retry_limit")
    if severity == FraudSeverity.CRITICAL.value:
        return Eligibility(HUMAN_REQUIRED, "critical_requires_human")
    if alert_type in HUMAN_ONLY_ALERT_TYPES:
        return Eligibility(HUMAN_REQUIRED, "no_location_or_device_data")
    if not has_transaction:
        return Eligibility(AWAITING_EVIDENCE, "no_linked_transaction")
    if masked_fields:
        return Eligibility(AWAITING_EVIDENCE, "evidence_fields_masked")
    if viewer_id is not None:
        if not can_execute:
            return Eligibility(BLOCKED, "not_permitted")
        if assigned_to is None:
            return Eligibility(BLOCKED, "unassigned")
        if assigned_to != viewer_id:
            return Eligibility(BLOCKED, "not_assigned_to_you")
    return Eligibility(AGENT_EXECUTABLE, "ok")


# ------------------------------------------------------------------------------------------- evidence and checks


@dataclass
class Evidence:
    """Masked records as the investigator's policy returns them, with the strategy of every returned field."""

    alert: dict[str, Any] | None = None
    alert_fields: dict[str, str] = field(default_factory=dict)
    transaction: dict[str, Any] | None = None
    transaction_fields: dict[str, str] = field(default_factory=dict)
    customer: dict[str, Any] | None = None
    customer_fields: dict[str, str] = field(default_factory=dict)
    accounts: list[dict[str, Any]] = field(default_factory=list)
    account_fields: dict[str, str] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)  # the customer's transactions
    history_fields: dict[str, str] = field(default_factory=dict)
    other_alerts: list[dict[str, Any]] = field(default_factory=list)
    other_alert_fields: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)  # reason codes of evidence that could not be loaded
    refs: list[str] = field(default_factory=list)  # "table#id" references actually loaded


def _visible(fields: Mapping[str, str], *names: str) -> bool:
    return all(fields.get(n) == "none" for n in names)


def _dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v)
        except ValueError:
            return None
    return None


def _money(v: Any) -> Decimal | None:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


@dataclass(frozen=True)
class CheckOutcome:
    key: str
    name: str
    mandatory: bool
    result: CheckResult
    severity: FraudSeverity
    explanation: str
    evidence_refs: list[str]
    version: str = CHECKS_VERSION

    def out(self) -> dict[str, Any]:
        return {"key": self.key, "name": self.name, "mandatory": self.mandatory, "result": self.result.value,
                "severity": self.severity.value, "explanation": self.explanation, "evidence_refs": self.evidence_refs,
                "rule_version": self.version}  # fmt: skip


def _unavailable(key: str, name: str, mandatory: bool, what: str) -> CheckOutcome:
    return CheckOutcome(key, name, mandatory, CheckResult.EVIDENCE_UNAVAILABLE, FraudSeverity.LOW,
                        f"{what} is masked, denied or missing for your role, so this check could not run.", [])  # fmt: skip


def _txn_ref(ev: Evidence) -> list[str]:
    return [f"transactions#{ev.transaction['id']}"] if ev.transaction and "id" in ev.transaction else []


def check_high_value(ev: Evidence) -> CheckOutcome:
    key, name = "high_value", "High-value transaction threshold"
    if not ev.transaction or not _visible(ev.transaction_fields, "amount", "txn_type"):
        return _unavailable(key, name, True, "The transaction amount")
    amount = _money(ev.transaction["amount"])
    limit = THRESHOLDS["high_value_amount"]
    if amount is None:
        return _unavailable(key, name, True, "The transaction amount")
    if ev.transaction["txn_type"] == "debit" and amount >= limit:
        return CheckOutcome(key, name, True, CheckResult.FLAG, FraudSeverity.HIGH,
                            f"Debit of {amount:,.2f} INR is at or above the {limit:,.0f} INR high-value threshold.", _txn_ref(ev))  # fmt: skip
    return CheckOutcome(key, name, True, CheckResult.PASS, FraudSeverity.LOW,
                        f"Amount {amount:,.2f} INR ({ev.transaction['txn_type']}) is below the {limit:,.0f} INR threshold.", _txn_ref(ev))  # fmt: skip


def _history_ok(ev: Evidence) -> bool:
    return bool(ev.transaction) and _visible(ev.transaction_fields, "occurred_at") and _visible(ev.history_fields, "id", "occurred_at", "status")


def check_velocity(ev: Evidence) -> CheckOutcome:
    key, name = "velocity", "Unusual transaction frequency"
    if not _history_ok(ev):
        return _unavailable(key, name, True, "The customer's transaction history")
    at = _dt(ev.transaction["occurred_at"])
    w = timedelta(minutes=THRESHOLDS["velocity_window_minutes"])
    near = [t for t in ev.history if (d := _dt(t.get("occurred_at"))) is not None and at is not None and abs(d - at) <= w]
    refs = [f"transactions#{t['id']}" for t in near][:20]
    n, need = len(near), THRESHOLDS["velocity_min_count"]
    if n >= need:
        return CheckOutcome(key, name, True, CheckResult.FLAG, FraudSeverity.HIGH,
                            f"{n} transactions within {w.seconds // 60} minutes of the alerted one (threshold {need}).", refs)  # fmt: skip
    return CheckOutcome(key, name, True, CheckResult.PASS, FraudSeverity.LOW,
                        f"{n} transaction(s) within {w.seconds // 60} minutes (threshold {need}).", refs)  # fmt: skip


def check_failed_pattern(ev: Evidence) -> CheckOutcome:
    key, name = "failed_pattern", "Multiple failed transactions"
    if not _history_ok(ev):
        return _unavailable(key, name, True, "The customer's transaction history")
    at = _dt(ev.transaction["occurred_at"])
    w = timedelta(hours=THRESHOLDS["failed_window_hours"])
    failed = [t for t in ev.history if t.get("status") == "failed" and (d := _dt(t.get("occurred_at"))) is not None
              and at is not None and at - w <= d <= at + timedelta(minutes=5)]  # fmt: skip
    refs = [f"transactions#{t['id']}" for t in failed][:20]
    n, need = len(failed), THRESHOLDS["failed_min_count"]
    if n >= need:
        return CheckOutcome(key, name, True, CheckResult.FLAG, FraudSeverity.HIGH,
                            f"{n} failed transactions in the {w.seconds // 3600 or 24} hours up to the alert (threshold {need}): card-testing pattern.", refs)  # fmt: skip
    return CheckOutcome(key, name, True, CheckResult.PASS, FraudSeverity.LOW, f"{n} failed transaction(s) in that window (threshold {need}).", refs)


def check_status_consistency(ev: Evidence) -> CheckOutcome:
    key, name = "status_consistency", "Transaction status consistency"
    if not ev.transaction or not ev.alert or not _visible(ev.transaction_fields, "status", "occurred_at") or not _visible(ev.alert_fields, "detected_at"):
        return _unavailable(key, name, True, "The transaction status or the alert time")
    refs = _txn_ref(ev) + [f"fraud_alerts#{ev.alert['id']}"]
    occurred, detected = _dt(ev.transaction["occurred_at"]), _dt(ev.alert["detected_at"])
    if occurred and detected and detected < occurred:
        return CheckOutcome(key, name, True, CheckResult.FLAG, FraudSeverity.MEDIUM,
                            "Contradiction: the alert was raised before the transaction it refers to.", refs)  # fmt: skip
    status = ev.transaction["status"]
    if status in ("pending", "reversed"):
        return CheckOutcome(key, name, True, CheckResult.FLAG, FraudSeverity.MEDIUM,
                            f"Contradiction: the transaction is {status}, so the outcome of the alerted activity is not final.", refs)  # fmt: skip
    return CheckOutcome(key, name, True, CheckResult.PASS, FraudSeverity.LOW, f"Transaction status '{status}' is consistent with the alert.", refs)


def check_merchant_category(ev: Evidence) -> CheckOutcome:
    key, name = "merchant_category", "Merchant-category risk"
    if not ev.transaction or not _visible(ev.transaction_fields, "counterparty"):
        return _unavailable(key, name, False, "The counterparty")
    category = MERCHANT_CATEGORIES.get(str(ev.transaction["counterparty"]))
    if category is None:
        return CheckOutcome(key, name, False, CheckResult.NOT_APPLICABLE, FraudSeverity.LOW,
                            "The counterparty is not in the bank's merchant directory; its category is unknown.", _txn_ref(ev))  # fmt: skip
    if category in HIGH_RISK_CATEGORIES:
        return CheckOutcome(key, name, False, CheckResult.FLAG, FraudSeverity.MEDIUM,
                            f"Counterparty category '{category}' is on the high-risk list.", _txn_ref(ev))  # fmt: skip
    return CheckOutcome(key, name, False, CheckResult.PASS, FraudSeverity.LOW, f"Counterparty category '{category}' is not high-risk.", _txn_ref(ev))


def check_unusual_hour(ev: Evidence) -> CheckOutcome:
    key, name = "unusual_hour", "Unusual transaction hour"
    if not ev.transaction or not _visible(ev.transaction_fields, "occurred_at"):
        return _unavailable(key, name, False, "The transaction time")
    at = _dt(ev.transaction["occurred_at"])
    if at is not None and at.hour in THRESHOLDS["unusual_hours"]:
        return CheckOutcome(key, name, False, CheckResult.FLAG, FraudSeverity.LOW, f"Transaction at {at:%H:%M}, inside the 00:00-04:59 window.", _txn_ref(ev))
    return CheckOutcome(key, name, False, CheckResult.PASS, FraudSeverity.LOW, "Transaction outside the 00:00-04:59 window.", _txn_ref(ev))


def check_alert_correlation(ev: Evidence) -> CheckOutcome:
    key, name = "alert_correlation", "Existing fraud-alert correlation"
    if not ev.alert or not _visible(ev.other_alert_fields, "id", "detected_at") or not _visible(ev.alert_fields, "detected_at"):
        return _unavailable(key, name, False, "The customer's other alerts")
    at = _dt(ev.alert["detected_at"])
    w = timedelta(days=THRESHOLDS["correlation_days"])
    related = [a for a in ev.other_alerts if a.get("id") != ev.alert.get("id") and (d := _dt(a.get("detected_at"))) is not None
               and at is not None and abs(d - at) <= w]  # fmt: skip
    refs = [f"fraud_alerts#{a['id']}" for a in related][:20]
    if related:
        return CheckOutcome(key, name, False, CheckResult.FLAG, FraudSeverity.MEDIUM,
                            f"{len(related)} other alert(s) on the same customer within {w.days} days.", refs)  # fmt: skip
    return CheckOutcome(key, name, False, CheckResult.PASS, FraudSeverity.LOW, f"No other alert on the customer within {w.days} days.", refs)


def check_account_status(ev: Evidence) -> CheckOutcome:
    key, name = "account_status", "Account status"
    if not _visible(ev.account_fields, "id", "status"):
        return _unavailable(key, name, False, "The customer's account status")
    if not ev.accounts:
        return CheckOutcome(key, name, False, CheckResult.NOT_APPLICABLE, FraudSeverity.LOW, "No account record exists for the customer.", [])
    odd = [a for a in ev.accounts if a.get("status") in ("frozen", "dormant")]
    refs = [f"accounts#{a['id']}" for a in ev.accounts][:10]
    if odd:
        return CheckOutcome(key, name, False, CheckResult.FLAG, FraudSeverity.MEDIUM,
                            f"{len(odd)} of the customer's accounts are frozen or dormant yet show activity.", refs)  # fmt: skip
    return CheckOutcome(key, name, False, CheckResult.PASS, FraudSeverity.LOW, "All of the customer's accounts are active or closed normally.", refs)


def check_location(ev: Evidence) -> CheckOutcome:
    return CheckOutcome("location_consistency", "Location consistency", False, CheckResult.NOT_APPLICABLE, FraudSeverity.LOW,
                        "The system stores no transaction location or device data, so location consistency cannot be verified.", [])  # fmt: skip


CHECKS = (check_high_value, check_velocity, check_failed_pattern, check_status_consistency, check_merchant_category,
          check_unusual_hour, check_alert_correlation, check_account_status, check_location)  # fmt: skip
CONTRADICTION_CHECKS = frozenset({"status_consistency"})


# ------------------------------------------------------------------------------------------- evaluation


@dataclass(frozen=True)
class Evaluation:
    outcome: ExecutionOutcome
    risk_score: int
    coverage: tuple[int, int]  # (checks that produced a result, checks run)
    reasons: list[str]
    questions: list[str]
    conditions: dict[str, bool]  # the automated-resolution conditions and whether each holds
    human_approval_required: bool

    def out(self) -> dict[str, Any]:
        return {"outcome": self.outcome.value, "risk_score": self.risk_score,
                "risk_score_method": "sum of flagged check weights (low 1, medium 2, high 3, critical 4); not a probability",
                "coverage": {"determined": self.coverage[0], "total": self.coverage[1]}, "reasons": self.reasons,
                "questions": self.questions, "auto_resolution_conditions": self.conditions,
                "human_approval_required": self.human_approval_required}  # fmt: skip


def evaluate(
    ev: Evidence, checks: Sequence[CheckOutcome], citations: Sequence[Mapping[str, Any]], *, severity: str, alert_type: str,
) -> Evaluation:  # fmt: skip
    determined = sum(1 for c in checks if c.result in (CheckResult.PASS, CheckResult.FLAG))
    flagged = [c for c in checks if c.result is CheckResult.FLAG]
    contradictions = [c for c in flagged if c.key in CONTRADICTION_CHECKS]
    indicators = [c for c in flagged if c.key not in CONTRADICTION_CHECKS]
    missing_mandatory = [c for c in checks if c.mandatory and c.result is CheckResult.EVIDENCE_UNAVAILABLE]
    score = sum(SEVERITY_WEIGHT[c.severity] for c in flagged)
    policy_cited = any(c.get("category") in POLICY_CATEGORIES for c in citations)
    evidence_complete = not ev.missing and not missing_mandatory
    conditions = {
        "workflow_authorised_for_auto_resolution": alert_type in AUTO_RESOLVABLE_TYPES and FraudSeverity(severity) in AUTO_RESOLVABLE_SEVERITIES,
        "required_evidence_available": evidence_complete,
        "mandatory_checks_passed": evidence_complete and not any(c.mandatory and c.result is CheckResult.FLAG for c in checks),
        "no_unresolved_contradiction": not contradictions,
        "applicable_policy_cited": policy_cited,
        "no_mandatory_human_approval": not indicators,
    }
    reasons: list[str] = []
    questions: list[str] = []
    if not evidence_complete:
        reasons.append("Required evidence could not be loaded or is masked for your role: " + ", ".join(
            sorted({*ev.missing, *(c.name for c in missing_mandatory)})))  # fmt: skip
        questions.append("Request temporary access to the masked evidence fields, or ask an administrator to review the policy.")
        return Evaluation(ExecutionOutcome.AWAITING_EVIDENCE, score, (determined, len(checks)), reasons, questions, conditions, True)
    if score >= THRESHOLDS["escalation_score"] or any(c.severity is FraudSeverity.CRITICAL for c in flagged):
        reasons.append(f"Risk score {score} reaches the escalation threshold {THRESHOLDS['escalation_score']}: "
                       + ", ".join(c.name for c in flagged) + ".")  # fmt: skip
        questions.append("Contact the customer through a verified channel to confirm or deny the activity.")
        questions.append("Decide whether to block the card or account under the escalation guideline.")
        return Evaluation(ExecutionOutcome.ESCALATED, score, (determined, len(checks)), reasons, questions, conditions, True)
    if contradictions:
        reasons.append("Contradictory evidence: " + " ".join(c.explanation for c in contradictions))
        questions.append("Confirm the final status of the transaction before deciding.")
    if indicators:
        reasons.append("Risk indicators found: " + ", ".join(c.name for c in indicators) + ".")
        questions.append("Review the flagged checks and the evidence references, then record a decision.")
    if not policy_cited:
        reasons.append("No approved policy passage was retrieved, so an automated close is not permitted.")
        questions.append("Upload or index the applicable fraud policy in the Knowledge Base.")
    if all(conditions.values()):
        reasons.append("No risk indicator was found, all mandatory checks passed, and the cited policy permits an automated close "
                       f"for {alert_type.replace('_', ' ')} alerts of {severity} severity.")  # fmt: skip
        return Evaluation(ExecutionOutcome.AGENT_RESOLVED, score, (determined, len(checks)), reasons, [], conditions, False)
    if not conditions["workflow_authorised_for_auto_resolution"] and not indicators and not contradictions:
        reasons.append(f"The resolution policy does not permit an automated close for {alert_type.replace('_', ' ')} alerts of {severity} severity.")
        questions.append("Review the evidence and record a decision.")
    return Evaluation(ExecutionOutcome.HUMAN_REVIEW, score, (determined, len(checks)), reasons, questions, conditions, True)


OUTCOME_STATUS = {
    ExecutionOutcome.AGENT_RESOLVED: FraudCaseStatus.AGENT_RESOLVED,
    ExecutionOutcome.HUMAN_REVIEW: FraudCaseStatus.HUMAN_REVIEW,
    ExecutionOutcome.AWAITING_EVIDENCE: FraudCaseStatus.AWAITING_EVIDENCE,
    ExecutionOutcome.ESCALATED: FraudCaseStatus.ESCALATED,
    ExecutionOutcome.FAILED: FraudCaseStatus.FAILED,
}


def summary_text(ev_case_ref: str, evaluation: Evaluation, checks: Sequence[CheckOutcome], citations: Sequence[Mapping[str, Any]]) -> str:
    """The resolution summary, built from the deterministic result only (never from model output)."""
    flagged = [c.name for c in checks if c.result is CheckResult.FLAG]
    head = {
        ExecutionOutcome.AGENT_RESOLVED: "Resolved by the investigation workflow: no risk indicator found.",
        ExecutionOutcome.HUMAN_REVIEW: "Needs human review.",
        ExecutionOutcome.AWAITING_EVIDENCE: "Awaiting evidence.",
        ExecutionOutcome.ESCALATED: "Escalated: strong risk indicators.",
        ExecutionOutcome.FAILED: "The investigation failed.",
    }[evaluation.outcome]
    cites = "; ".join(f"{c['title']} v{c['version']} §{c['ordinal']}" for c in citations[:3]) or "no approved policy passage retrieved"
    return (f"{ev_case_ref}: {head} Risk score {evaluation.risk_score} ({len(flagged)} flagged: {', '.join(flagged) or 'none'}). "
            f"Evidence coverage {evaluation.coverage[0]}/{evaluation.coverage[1]} checks. Policy: {cites}.")[:1000]  # fmt: skip
