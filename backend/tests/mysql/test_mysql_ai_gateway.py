"""Real MySQL: the AI assistant endpoint (Task 05). The external model is a recording fake injected on the app,
so the tests can prove that only sanitised text crosses the boundary. No network call is made."""

from __future__ import annotations

import logging

import pytest

from app.models.enums import RoleCode
from tests.mysql.admin_env import clean, make_env
from tests.mysql.support_env import RAW, SUPPORT, agent, assign, seed

PII_PROMPT = "Draft a reply to Ravi Kumar about card 4111 1111 1111 1111; his phone is +91 98765 43210."


class Recorder:
    name = "fake:recorder"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()
    clean(mysql_engine)


@pytest.fixture
def world(env):
    data = seed(env)
    admin = env.login(RoleCode.ADMIN)
    a, a_id = agent(env, "a")
    assign(env, admin, a_id, data["customers"][0])
    return {**data, "a": a}


def _ask(env, c, **body):  # noqa: ANN001, ANN202
    return env.unsafe(c, "POST", f"{SUPPORT}/assistant", json={"mode": "draft_email", "prompt": PII_PROMPT} | body)


def test_status_reports_no_model_when_no_key_is_configured(world):
    s = world["a"].get(f"{SUPPORT}/assistant/status").json()
    assert s["model_configured"] is False and s["model"] is None and s["email_service"] is None and "not NER" in s["detector"]


def test_without_a_model_nothing_is_sent_and_the_draft_is_a_labelled_template(world, env):
    r = _ask(env, world["a"])
    body = r.json()
    assert r.status_code == 200 and body["status"] == "completed" and body["engine"] == "local_template" and body["sent"] is False
    stages = {s["key"]: s for s in body["stages"]}
    assert stages["model"]["status"] == "skipped" and "nothing was sent" in stages["model"]["detail"]
    for raw in ("4111 1111 1111 1111", "98765", "Ravi"):
        assert raw not in body["sanitized_prompt"]
    assert "4111 1111 1111 1111" not in body["output"] and "Ravi Kumar" in body["output"]
    explain = _ask(env, world["a"], mode="explain").json()
    assert explain["status"] == "model_unavailable" and explain["output"] is None


def test_external_model_receives_only_sanitised_text(world, env):
    fake = Recorder("Dear [PERSON_1], we reviewed card [CARD_1] and will call [PHONE_1]. Also [CARD_7].")
    env.app.state.ai_gateway.model = fake
    body = _ask(env, world["a"]).json()
    assert body["status"] == "completed" and body["engine"] == "fake:recorder" and len(fake.calls) == 1
    system, user = fake.calls[0]
    for raw in RAW + ["4111 1111 1111 1111", "+91 98765 43210"]:
        assert raw not in user and raw not in system
    assert "[PERSON_1]" in user and "[CARD_1]" in user and "[PHONE_1]" in user
    out = body["output"]
    assert out.startswith("Dear Ravi Kumar,") and "4111 1111 1111 1111" not in out and "[CARD_7]" not in out
    assert body["warnings"] and {s["status"] for s in body["stages"]} == {"done"}


def test_analyze_with_record_context_uses_only_policy_masked_values(world, env):
    fake = Recorder("Summary for [PERSON_1].")
    env.app.state.ai_gateway.model = fake
    r = _ask(env, world["a"], mode="analyze", prompt="Summarise this customer.", table="customers", record_id=world["customers"][0])
    assert r.status_code == 200 and r.json()["status"] == "completed"
    user = fake.calls[0][1]
    assert "Record context (customers" in user
    for raw in RAW:
        assert raw not in user  # the record arrived masked by policy and was tokenised again
    # a record the policy does not let the agent open cannot be used as context
    with env.engine.begin() as c:
        c.exec_driver_sql("UPDATE privacy_policy_rules SET is_active = 0 WHERE resource = 'customers'")
    r = _ask(env, world["a"], mode="analyze", prompt="Summarise.", table="customers", record_id=world["customers"][0])
    assert r.status_code == 422 and r.json()["code"] == "invalid_request" and len(fake.calls) == 1


def test_model_failure_and_validation(world, env):
    class Down:
        name = "fake:down"

        def complete(self, system, user):  # noqa: ANN001, ANN202
            from app.services.ai_gateway import ModelError

            raise ModelError("ConnectError")

    env.app.state.ai_gateway.model = Down()
    body = _ask(env, world["a"]).json()
    assert body["status"] == "failed" and body["output"] is None
    for bad in ({"mode": "chat"}, {"prompt": ""}, {"prompt": "x" * 4001}, {"table": "customers"}, {"api_key": "x"}):
        r = _ask(env, world["a"], **bad)
        assert r.status_code == 422, bad
        assert "4111" not in r.text  # the prompt is never echoed


def test_audit_and_logs_hold_no_prompt_text(world, env, caplog):
    caplog.set_level(logging.DEBUG)
    env.app.state.ai_gateway.model = Recorder("Dear [PERSON_1], noted card [CARD_1].")
    _ask(env, world["a"])
    ev = env.audit("ai_request")[-1]
    assert ev["reason"] == "draft_email:completed" and ev["outcome"] == "success"
    for raw in ("4111", "98765", "Ravi", "Kumar"):
        assert raw not in str(ev) and raw not in caplog.text


def test_assistant_is_rate_limited(world, env):
    for _ in range(20):
        assert _ask(env, world["a"], mode="explain", prompt="What does masking mean?").status_code == 200
    r = _ask(env, world["a"], mode="explain", prompt="again")
    assert r.status_code == 429 and env.audit("ai_request")[-1]["outcome"] == "denied"
