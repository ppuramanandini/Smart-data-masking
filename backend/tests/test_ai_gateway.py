"""AI privacy gateway (Task 05), no database: detection, tokenisation, the model boundary, validation, restoration.

The external model is replaced by recording fakes (and ``httpx.post`` by a stub for the Groq client), so these
tests prove what WOULD be sent; no network call is made.
"""

from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.services import ai_gateway as g

PROMPT = ("Dear Ravi Kumar, about card 4111 1111 1111 1111 and email ravi.kumar@example.test, call +91 98765 43210. "
          "Customer CUS-5001 asked Mr. Sharma for help.")  # fmt: skip
RAW = ["Ravi", "Kumar", "4111", "ravi.kumar", "98765", "43210", "Sharma"]


class Recorder:
    name = "fake:recorder"

    def __init__(self, reply: str = "Dear [PERSON_1], we checked card [CARD_1]. Regards") -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply


def _pipeline(model, mode="draft_email", text=PROMPT, detector=g.DEFAULT_DETECTOR):  # noqa: ANN001, ANN202
    gw = g.AiGateway(lambda: None, None, None, None, model)  # type: ignore[arg-type]
    run = g._Run()
    return gw._pipeline(run, mode, g._normalize(text), detector), run  # noqa: SLF001


def test_detects_structured_identifiers_and_names():
    cats = {s.category for s in g.detect(PROMPT)}
    assert {"person", "card_number", "email", "phone", "customer_ref"} <= cats
    names = [PROMPT[s.start:s.end] for s in g.detect(PROMPT) if s.category == "person"]
    assert "Ravi Kumar" in names and "Sharma" in names
    assert not [s for s in g.detect("Please check the Customer Records page and Privacy Shield status.") if s.category == "person"]


def test_tokens_are_stable_per_value_and_cover_everything_detected():
    text = "Ravi Kumar called and then Ravi Kumar emailed ravi@example.test and ravi@example.test again."
    sanitized, mapping = g.tokenize(text, g.detect(text))
    assert sanitized.count("[PERSON_1]") == 2 and sanitized.count("[EMAIL_1]") == 2 and "[PERSON_2]" not in sanitized
    assert "Ravi" not in sanitized and "ravi@" not in sanitized
    assert mapping["[PERSON_1]"] == ("person", "Ravi Kumar")
    # A capitalised sentence-initial word may be absorbed into the name (over-redaction is the safe direction):
    sanitized, _ = g.tokenize("Later Ravi Kumar emailed.", g.detect("Later Ravi Kumar emailed."))
    assert "Ravi" not in sanitized and "Kumar" not in sanitized


def test_model_receives_only_sanitised_text():
    model = Recorder()
    out, run = _pipeline(model)
    assert out["status"] == "completed" and len(model.calls) == 1
    system, user = model.calls[0]
    for raw in RAW:
        assert raw not in user and raw not in system
    assert "[PERSON_1]" in user and "[CARD_1]" in user
    assert {s.key: s.status for s in run.stages} == dict.fromkeys(("detect", "tokenize", "model", "validate", "restore", "ready"), "done")


def test_restoration_never_returns_a_full_card_number():
    out, _ = _pipeline(Recorder("Dear [PERSON_1], your card [CARD_1] and [EMAIL_1] and [PHONE_1] are noted."))
    text = out["output"]
    assert text.startswith("Dear Ravi Kumar,")
    assert "4111 1111 1111 1111" not in text and "4111111111111111" not in text and "1111" in text  # last 4 only
    assert "ravi.kumar@example.test" not in text and "example.test" in text
    assert "98765" not in text and "3210" in text


def test_unknown_and_malformed_placeholders_are_removed():
    out, run = _pipeline(Recorder("Hello [PERSON_1], card [CARD_9], ref [CARD_1 and [SECRET_2]."))
    assert "[CARD_9]" not in out["output"] and "[SECRET_2]" not in out["output"] and "[REMOVED]" in out["output"]
    assert any("placeholder" in w for w in out["warnings"])
    assert run.stage("validate").status == "done"


def test_identifiers_invented_by_the_model_are_redacted():
    out, _ = _pipeline(Recorder("Dear [PERSON_1], we also found card 5500 0055 5555 5559 and x@evil.test."))
    assert "5559" not in out["output"] and "x@evil.test" not in out["output"] and out["output"].count("[REDACTED]") == 2


def test_fail_closed_when_detection_breaks():
    class Broken:
        def detect(self, text):  # noqa: ANN001, ANN202
            raise RuntimeError("detector down")

    model = Recorder()
    out, run = _pipeline(model, detector=Broken())
    assert out["status"] == "blocked" and model.calls == [] and out["sanitized_prompt"] is None
    assert run.stage("detect").status == "failed"


def test_fail_closed_when_personal_data_survives_tokenisation(monkeypatch):
    real = g.detect
    calls = {"n": 0}

    def leaky(text, detector=g.DEFAULT_DETECTOR):  # noqa: ANN001, ANN202
        calls["n"] += 1
        spans = real(text, detector)
        return spans[:-1] if calls["n"] == 1 else spans  # first pass "misses" one span

    monkeypatch.setattr(g, "detect", leaky)
    model = Recorder()
    out, run = _pipeline(model)
    assert out["status"] == "blocked" and model.calls == [] and run.stage("tokenize").status == "failed"


def test_without_a_model_nothing_is_sent():
    out, run = _pipeline(None, mode="explain")
    assert out["status"] == "model_unavailable" and out["output"] is None
    assert run.stage("model").status == "skipped" and "nothing was sent" in run.stage("model").detail
    draft, run = _pipeline(None, mode="draft_email")
    assert draft["status"] == "completed" and draft["engine"] == "local_template"
    assert draft["output"].startswith("Dear Ravi Kumar,") and "4111 1111 1111 1111" not in draft["output"]


def test_model_failure_is_reported_not_hidden():
    class Down:
        name = "fake:down"

        def complete(self, system, user):  # noqa: ANN001, ANN202
            raise g.ModelError("TimeoutException")

    out, run = _pipeline(Down())
    assert out["status"] == "failed" and out["output"] is None and run.stage("model").status == "failed"


def test_groq_client_sends_key_only_in_header_and_hides_it_on_errors(monkeypatch):
    sent = {}

    def fake_post(url, *, headers, json, timeout):  # noqa: ANN001, ANN202, A002
        sent.update(url=url, headers=headers, json=json, timeout=timeout)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok [PERSON_1]"}}]})

    monkeypatch.setattr(g.httpx, "post", fake_post)
    client = g.GroqClient(Settings(_env_file=None, groq_api_key="gsk-test-secret-value"))
    assert client.complete("sys", "user [PERSON_1]") == "ok [PERSON_1]"
    assert sent["url"].startswith("https://api.groq.com/") and sent["headers"]["Authorization"] == "Bearer gsk-test-secret-value"
    assert "gsk-test-secret-value" not in str(sent["json"])

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("connection refused with Authorization: Bearer gsk-test-secret-value")

    monkeypatch.setattr(g.httpx, "post", boom)
    with pytest.raises(g.ModelError) as exc:
        client.complete("sys", "user")
    assert "gsk-test-secret-value" not in str(exc.value) and exc.value.__cause__ is None
    assert "gsk-test-secret-value" not in repr(Settings(_env_file=None, groq_api_key="gsk-test-secret-value"))


@pytest.mark.parametrize("make,kind", [
    (lambda: httpx.Response(401, json={"error": {"message": "Invalid API Key gsk-test-secret-value"}}), "invalid_api_key"),
    (lambda: httpx.Response(403, text="forbidden"), "invalid_api_key"),
    (lambda: httpx.Response(429, headers={"retry-after": "30"}, text="slow down"), "rate_limited"),
    (lambda: httpx.Response(404, text="model not found"), "model_not_found"),
    (lambda: httpx.Response(503, text="overloaded"), "provider_error"),
    (lambda: httpx.Response(200, text="not json"), "bad_response"),
    (lambda: httpx.Response(200, json={"choices": []}), "bad_response"),
])  # fmt: skip
def test_groq_errors_are_classified_without_leaking(monkeypatch, make, kind):
    calls = []
    monkeypatch.setattr(g.httpx, "post", lambda *a, **k: calls.append(1) or make())
    client = g.GroqClient(Settings(_env_file=None, groq_api_key="gsk-test-secret-value"))
    with pytest.raises(g.ModelError) as exc:
        client.complete("sys", "user")
    assert exc.value.kind == kind and "gsk-test-secret-value" not in str(exc.value) and len(calls) == 1  # no retry


@pytest.mark.parametrize("error,kind", [(httpx.ReadTimeout("t"), "timeout"), (httpx.ConnectTimeout("t"), "timeout"),
                                        (httpx.ConnectError("refused"), "network_error")])  # fmt: skip
def test_groq_timeouts_and_network_errors(monkeypatch, error, kind):
    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise error

    monkeypatch.setattr(g.httpx, "post", boom)
    with pytest.raises(g.ModelError) as exc:
        g.GroqClient(Settings(_env_file=None, groq_api_key="gsk-test-secret-value", ai_timeout_seconds=3)).complete("s", "u")
    assert exc.value.kind == kind


def test_model_failures_are_reported_in_the_stage_with_a_safe_reason():
    class Limited:
        name = "fake:limited"

        def complete(self, system, user):  # noqa: ANN001, ANN202
            raise g.ModelError("rate_limited")

    out, run = _pipeline(Limited())
    assert out["status"] == "failed" and out["output"] is None and out["warnings"] == ["model_error:rate_limited"]
    assert "rate-limiting" in run.stage("model").detail


def test_diagnose_runs_the_full_pipeline_without_database():
    model = Recorder("Card [CARD_1] is masked to protect [PERSON_1].")
    gw = g.AiGateway(lambda: None, None, None, None, model)  # type: ignore[arg-type]
    out = gw.diagnose("Synthetic: Asha Verma, card 4000 0012 3456 7899.")
    assert out["status"] == "completed" and "4000 0012 3456 7899" not in model.calls[0][1]
    assert "Asha Verma" in out["output"] and "4000 0012 3456 7899" not in out["output"]
