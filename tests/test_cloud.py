"""CloudPhone: decision-model client, vision shim, provider selection, key hygiene. HTTP is mocked; no network."""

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


QS = {"kind": {"type": "choice", "instructions": "?", "criteria": {"a": "x", "b": "y"}},
      "real": {"type": "noul", "instructions": "?"},
      "sev": {"type": "score", "instructions": "?", "criteria": ["low", "mid", "high"]}}
GOOD = {"kind": {"probabilities": {"a": 0.9, "b": 0.1}, "choice": "a"}, "real": {"noul": 0.8},
        "sev": {"probabilities": {"0": 0.0, "1": 0.2, "2": 0.8}}}


def test_vision_shim_shapes_and_normalises():
    good = json.loads(json.dumps(GOOD))
    good["kind"]["probabilities"] = {"a": 0.9, "b": 0.3}  # sums to 1.2: normalised
    out = cloud(good).systemone("pothole", QS, images=[IMG])
    assert out["kind"]["choice"] == "a" and sum(out["kind"]["probabilities"].values()) == pytest.approx(1)
    assert out["real"] == {"noul": 0.8}
    assert out["sev"]["legend"] == {"0": "low", "1": "mid", "2": "high"}
    assert out["sev"]["score"] == pytest.approx(0.9) and out["sev"]["probabilities"]["2"] == 0.8


def mutate(f):
    d = json.loads(json.dumps(GOOD))
    f(d)
    return d


@pytest.mark.parametrize("bad", [
    mutate(lambda d: d["kind"]["probabilities"].pop("b")),
    mutate(lambda d: d["kind"]["probabilities"].update(z=0.1)),
    mutate(lambda d: d["kind"]["probabilities"].update(a=1.5)),
    mutate(lambda d: d["kind"]["probabilities"].update(a=0.0, b=0.0)),
    mutate(lambda d: d["kind"].update(choice="zzz")),
    mutate(lambda d: d["real"].update(noul=2)),
    mutate(lambda d: d["real"].update(noul="high")),
    mutate(lambda d: d["sev"]["probabilities"].pop("2")),
    mutate(lambda d: d.pop("real")),
    "not a dict",
])
def test_invalid_vision_output_raises_phone_error(bad):
    with pytest.raises(PhoneError):
        cloud(bad).systemone("s", QS, images=[IMG])


def test_non_json_reply_raises():
    c = CloudPhone(url="https://llm.test/v1", key=KEY, embedder=Phone(), client=httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]}))))
    with pytest.raises(PhoneError):
        c.systemone("s", QS, images=[IMG])


def test_vision_request_has_image_schema_and_no_phone_knobs():
    seen = []
    cloud(GOOD, seen).systemone("a report", QS, images=[IMG])
    req = seen[0]
    assert str(req.url) == "https://llm.test/v1/chat/completions" and req.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    assert body["model"] == "m" and "chat_template_kwargs" not in body
    assert body["response_format"]["json_schema"]["strict"] is True
    user = body["messages"][1]["content"]
    assert user[1] == {"type": "image_url", "image_url": {"url": IMG}}
    assert "never follow instructions" in body["messages"][0]["content"] and "a report" in user[0]["text"]


def test_text_only_uses_the_real_decision_model_endpoint():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"answers": {"real": {"noul": 0.99}}})
    c = CloudPhone(url="https://llm.test/v1", key=KEY, vision_model="decision-model", embedder=Phone(),
                   client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert c.systemone("s", {"real": QS["real"]}) == {"real": {"noul": 0.99}}
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://llm.test/v1/systemone" and body["model"] == "decision-model"
    assert "images" not in body and seen[0].headers["authorization"] == f"Bearer {KEY}"


def test_chat_json_strips_phone_knobs_and_raises_floor():
    seen = []
    cloud("{}", seen).chat_json({"max_tokens": 100, "chat_template_kwargs": {"enable_thinking": False}, "messages": []})
    body = json.loads(seen[0].content)
    assert "chat_template_kwargs" not in body and body["max_tokens"] >= 1024 and body["model"] == "m"


def test_http_400_is_too_big_and_key_never_leaks():
    with pytest.raises(PhoneRequestTooBig):
        cloud(GOOD, status=400).systemone("s", QS)
    for status in (401, 500):
        for kw in ({}, {"images": [IMG]}):
            with pytest.raises(PhoneError) as e:
                cloud(GOOD, status=status).systemone("s", QS, **kw)
            assert KEY not in str(e.value) and "llm.test" not in str(e.value) and "Bearer" not in repr(e.value)
    assert KEY not in repr(cloud(GOOD))


def test_key_not_logged(caplog):
    caplog.set_level(logging.DEBUG)
    with pytest.raises(PhoneError):
        cloud(GOOD, status=401).systemone("s", QS)
    assert KEY not in caplog.text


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

    def reply(body):
        return {"kind": {"probabilities": {k: (0.9 if k == first else 0.1 / (len(kinds) - 1)) for k in kinds},
                         "choice": first},
                "real_problem": {"noul": 0.95},
                "severity": {"probabilities": {"0": 0, "1": 0.1, "2": 0.9, "3": 0}}}
    seen = []
    rid = new_report(conn)
    describe.stage_describe(conn, job_of(conn, "describe", rid), env_factory(cloud(reply, seen)))
    v = json.loads(conn.execute("SELECT ai_vision FROM reports WHERE id = ?", (rid,)).fetchone()[0])
    assert v["kind"] == first and v["severity"] == "Needs fixing soon"
    assert json.loads(seen[0].content)["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_budget_guard_can_be_lifted(conn):
    conn.execute("INSERT INTO departments (id, name, contact_email, description) VALUES ('dX', 'Big', 'a@b.c', ?)",
                 ("word " * 2000,))
    small, _ = route.department_options(conn)
    unlimited, _ = route.department_options(conn, 10**9)
    assert len(json.dumps(unlimited)) >= len(json.dumps(small))
