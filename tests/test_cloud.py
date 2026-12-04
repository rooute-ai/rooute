"""CloudPhone: decision-model client, provider selection, key hygiene. HTTP is mocked; no network."""

import json
import logging

import httpx
import pytest

from app.worker import describe, route
from app.worker.phone import CloudPhone, Phone, PhoneError, PhoneRequestTooBig, provider_from_env
from test_worker import conn, env_factory, job_of, new_report  # noqa: F401 (fixtures)

KEY = "sk-super-secret-123"
IMG = "data:image/jpeg;base64,AAAA"


def cloud(reply, seen=None, status=200):
    def handler(request):
        if seen is not None:
            seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": "bad key sk-super-secret-123"})
        content = reply(json.loads(request.content)) if callable(reply) else reply
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})
    return CloudPhone(url="https://llm.test/v1", key=KEY, summary_model="m", vision_model="decision-model",
                      embedder=Phone(), client=httpx.Client(transport=httpx.MockTransport(handler)))


QS = {"real": {"type": "noul", "instructions": "?"}}


def decision(seen, answers=None):
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"answers": answers or {"real": {"noul": 0.99}}})
    return CloudPhone(url="https://llm.test/v1", key=KEY, vision_model="decision-model", embedder=Phone(),
                      client=httpx.Client(transport=httpx.MockTransport(handler)))


def failing(status):
    return CloudPhone(url="https://llm.test/v1", key=KEY, embedder=Phone(), client=httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"error": f"bad key {KEY}"}))))


def chat_cloud(reply, seen):
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
    return CloudPhone(url="https://llm.test/v1", key=KEY, summary_model="m", embedder=Phone(),
                      client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_text_only_uses_the_real_decision_model_endpoint():
    seen = []
    assert decision(seen).systemone("s", QS) == {"real": {"noul": 0.99}}
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://llm.test/v1/systemone" and body["model"] == "decision-model"
    assert "images" not in body and seen[0].headers["authorization"] == f"Bearer {KEY}"


def test_images_go_to_the_decision_model_as_data_base64_objects():
    seen = []
    decision(seen).systemone("s", QS, images=[IMG])
    assert json.loads(seen[0].content)["images"] == [{"data_base64": "AAAA"}]


def test_invalid_answers_shape_raises():
    with pytest.raises(PhoneError):
        decision([], answers="nope").systemone("s", QS)


def test_chat_json_strips_phone_knobs_and_raises_floor():
    seen = []
    chat_cloud("{}", seen).chat_json({"max_tokens": 100, "chat_template_kwargs": {"enable_thinking": False}, "messages": []})
    body = json.loads(seen[0].content)
    assert "chat_template_kwargs" not in body and body["max_tokens"] >= 1024 and body["model"] == "m"


def test_http_400_is_too_big_and_key_never_leaks(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(PhoneRequestTooBig):
        failing(400).systemone("s", QS)
    for status in (401, 500):
        for call in (lambda c: c.systemone("s", QS, images=[IMG]), lambda c: c.chat_json({})):
            with pytest.raises(PhoneError) as e:
                call(failing(status))
            assert KEY not in str(e.value) and "llm.test" not in str(e.value) and "Bearer" not in repr(e.value)
    assert KEY not in repr(failing(200)) and KEY not in caplog.text


def test_embed_delegates_to_the_phone():
    calls = []

    class P(Phone):
        def embed(self, texts):
            calls.append(texts)
            return [[1.0]]
    c = CloudPhone(url="u", key=KEY, embedder=P(embed_model="emb"), embed_model="emb")
    assert c.embed(["x"]) == [[1.0]] and calls == [["x"]]


def test_provider_selection(monkeypatch):
    for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL", "LLM_TIMEOUT_S", "LLM_DECISION_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert type(provider_from_env()) is Phone
    monkeypatch.setenv("LLM_BASE_URL", "https://x.test/v1/")
    assert type(provider_from_env()) is Phone  # key missing: still the phone
    monkeypatch.setenv("LLM_API_KEY", KEY)
    p = provider_from_env()
    assert isinstance(p, CloudPhone) and p.url == "https://x.test/v1"
    assert p.summary_model == "qwen4-max" and p.vision_model == "decision-model"
    assert p.timeout_s == 60 and p.image_side == 1024 and not p.small_context
    monkeypatch.setenv("LLM_MODEL", "glm-5.4")
    monkeypatch.setenv("LLM_DECISION_MODEL", "dm2")
    monkeypatch.setenv("LLM_TIMEOUT_S", "15")
    p = provider_from_env()
    assert p.summary_model == "glm-5.4" and p.vision_model == "dm2" and p.timeout_s == 15


def test_describe_stage_runs_unchanged_with_cloudphone(conn, env_factory):
    kinds = describe.kind_criteria(conn)
    first = next(iter(kinds))
    seen = []
    answers = {"kind": {"choice": first, "probabilities": {first: 0.9, "other": 0.1}},
               "real_problem": {"noul": 0.95},
               "severity": {"score": 0.5, "legend": {"0": "Cosmetic", "1": "Annoying", "2": "Needs fixing soon",
                                                     "3": "Dangerous now"},
                            "probabilities": {"0": 0, "1": 0.1, "2": 0.9, "3": 0}}}
    rid = new_report(conn)
    describe.stage_describe(conn, job_of(conn, "describe", rid), env_factory(decision(seen, answers)))
    v = json.loads(conn.execute("SELECT ai_vision FROM reports WHERE id = ?", (rid,)).fetchone()[0])
    assert v["kind"] == first and v["severity"] == "Needs fixing soon"
    img = json.loads(seen[0].content)["images"][0]["data_base64"]
    assert not img.startswith("data:") and len(img) > 100


def test_budget_guard_can_be_lifted(conn):
    conn.execute("INSERT INTO departments (id, name, contact_email, description) VALUES ('dX', 'Big', 'a@b.c', ?)",
                 ("word " * 2000,))
    small, _ = route.department_options(conn)
    unlimited, _ = route.department_options(conn, 10**9)
    assert len(json.dumps(unlimited)) >= len(json.dumps(small))


# ---- LLM_DECISIONS=chat ----
CHAT_QS = {"kind": {"type": "choice", "instructions": "?", "criteria": {"road": "roads", "park": "parks"}},
           "real": {"type": "noul", "instructions": "?"},
           "sev": {"type": "score", "instructions": "?", "criteria": ["Cosmetic", "Annoying", "Dangerous"]}}


def good():
    return {"kind": {"choice": "road", "confidence": 0.8, "probabilities": {"road": 0.6, "park": 0.2}},
            "real": {"noul": 0.9},
            "sev": {"score": 0.5, "confidence": 0.6, "legend": {"0": "x", "1": "y", "2": "z"},
                    "probabilities": {"0": 0.2, "1": 0.5, "2": 0.3}}}


def chatdec(reply, seen=None):
    c = chat_cloud(reply if isinstance(reply, str) else json.dumps(reply), [] if seen is None else seen)
    c.decisions = "chat"
    return c


def test_chat_decisions_shapes_images_and_normalised_sums():
    seen = []
    a = chatdec(good(), seen).systemone("report", CHAT_QS, images=[IMG])
    assert a["kind"] == {"type": "choice", "choice": "road", "confidence": 0.8, "probabilities": {"road": 0.75, "park": 0.25}}
    assert a["real"] == {"type": "noul", "noul": 0.9}
    assert a["sev"]["legend"] == {"0": "Cosmetic", "1": "Annoying", "2": "Dangerous"} and a["sev"]["type"] == "score"
    body = json.loads(seen[0].content)
    assert str(seen[0].url).endswith("/chat/completions") and body["model"] == "m"
    assert body["response_format"]["json_schema"]["strict"] is True
    parts = body["messages"][0]["content"]
    assert parts[1] == {"type": "image_url", "image_url": {"url": IMG}} and "untrusted" in parts[0]["text"]


@pytest.mark.parametrize("mutate", [
    lambda g: g["kind"]["probabilities"].update(extra=0.1),
    lambda g: g["kind"].update(choice="nope"),
    lambda g: g["real"].update(noul=1.5),
    lambda g: g["sev"]["probabilities"].pop("2"),
    lambda g: g.pop("real"),
])
def test_chat_decisions_invalid_output_raises(mutate):
    g = good()
    mutate(g)
    with pytest.raises(PhoneError) as e:
        chatdec(g).systemone("s", CHAT_QS)
    assert KEY not in str(e.value)


def test_chat_decisions_not_json_raises():
    with pytest.raises(PhoneError):
        chatdec("not json").systemone("s", CHAT_QS)


def test_decisions_switch_default_unchanged(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://x.test/v1")
    monkeypatch.setenv("LLM_API_KEY", KEY)
    monkeypatch.delenv("LLM_DECISIONS", raising=False)
    assert provider_from_env().decisions == "systemone"
    monkeypatch.setenv("LLM_DECISIONS", "chat")
    assert provider_from_env().decisions == "chat"
