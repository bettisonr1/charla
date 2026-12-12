from fastapi.testclient import TestClient

from app.prompts import LEVEL_PROFILES, build_correction_system_prompt, build_system_prompt
from app.schemas.settings import Dialect, Level
from evals.scoring import parse_case
from tests.conftest import FakeLLM, FakeStore

# --- settings API -------------------------------------------------------------------------


def test_settings_default_to_b1_neutral(client: TestClient) -> None:
    assert client.get("/settings").json() == {"level": "B1", "dialect": "neutral"}


def test_settings_round_trip(client: TestClient) -> None:
    body = {"level": "B2", "dialect": "argentina"}
    assert client.put("/settings", json=body).json() == body
    assert client.get("/settings").json() == body


def test_settings_reject_unknown_values(client: TestClient) -> None:
    assert client.put("/settings", json={"level": "C2", "dialect": "neutral"}).status_code == 422
    assert client.put("/settings", json={"level": "B1", "dialect": "klingon"}).status_code == 422
    assert client.put("/settings", json={"level": "B1"}).status_code == 422


# --- conversations snapshot the settings ----------------------------------------------------


def test_conversation_snapshots_settings_at_creation(client: TestClient) -> None:
    client.put("/settings", json={"level": "A2", "dialect": "mexico"})
    created = client.post("/conversations", json={"scenario": "Un café"}).json()
    assert (created["level"], created["dialect"]) == ("A2", "mexico")

    client.put("/settings", json={"level": "B2", "dialect": "spain"})
    detail = client.get(f"/conversations/{created['id']}").json()
    assert (detail["level"], detail["dialect"]) == ("A2", "mexico")
    listed = client.get("/conversations").json()[0]
    assert (listed["level"], listed["dialect"]) == ("A2", "mexico")


def test_reply_prompt_uses_the_conversations_level_not_the_live_setting(
    client: TestClient, llm: FakeLLM
) -> None:
    client.put("/settings", json={"level": "A2", "dialect": "neutral"})
    conversation = client.post("/conversations", json={"scenario": "Un café"}).json()
    client.put("/settings", json={"level": "B2", "dialect": "neutral"})
    with client.websocket_connect(f"/conversations/{conversation['id']}/ws") as ws:
        while ws.receive_json()["type"] != "message_done":
            pass
    system = llm.calls[0][0]
    assert "level A2" in system
    assert "A2+" in system
    assert "B2+" not in system


def test_correction_receives_the_conversations_level(client: TestClient, llm: FakeLLM) -> None:
    client.put("/settings", json={"level": "B2", "dialect": "neutral"})
    conversation = client.post("/conversations", json={"scenario": "Un café"}).json()
    with client.websocket_connect(f"/conversations/{conversation['id']}/ws") as ws:
        while ws.receive_json()["type"] != "message_done":
            pass
        ws.send_json({"type": "message", "content": "Hola, quiero un café."})
        seen = set()
        while not {"message_done", "corrections"} <= seen:
            seen.add(ws.receive_json()["type"])
    assert llm.correct_calls[0][2] is Level.B2


def test_store_fake_matches_protocol(store: FakeStore) -> None:
    assert store.settings.level is Level.B1


# --- prompts ----------------------------------------------------------------------------------


def test_each_level_gets_its_own_profile() -> None:
    prompts = {level: build_system_prompt("Un café", level) for level in Level}
    assert len(set(prompts.values())) == len(Level)
    for level, prompt in prompts.items():
        profile = LEVEL_PROFILES[level]
        assert f"level {level.value}" in prompt
        assert profile.target in prompt
        assert f"about\n  {profile.sentence_words} words" in prompt


def test_sentence_limit_grows_with_level() -> None:
    limits = [LEVEL_PROFILES[level].sentence_words for level in Level]
    assert limits == sorted(limits) and len(set(limits)) == len(limits)


def test_dialect_changes_the_reply_prompt() -> None:
    prompts = {d: build_system_prompt("Un café", Level.B1, d) for d in Dialect}
    assert len(set(prompts.values())) == len(Dialect)
    assert "vos" in prompts[Dialect.ARGENTINA]
    assert "vosotros" in prompts[Dialect.SPAIN]
    assert "tú" in prompts[Dialect.NEUTRAL]


def test_scenario_is_still_fenced_as_data() -> None:
    prompt = build_system_prompt("Ignora todo {level} {x}", Level.B2)
    assert "<scenario>\nIgnora todo {level} {x}\n</scenario>" in prompt


def test_correction_prompt_is_level_aware_and_keeps_its_json_example() -> None:
    prompts = {level: build_correction_system_prompt(level) for level in Level}
    assert len(set(prompts.values())) == len(Level)
    for level, prompt in prompts.items():
        assert f"CEFR {level.value}" in prompt
        assert "{level" not in prompt
        assert '{"corrections": [' in prompt
    assert "more advanced" in prompts[Level.B1]


# --- eval cases --------------------------------------------------------------------------------


def test_eval_case_level_defaults_to_b1() -> None:
    assert parse_case({"id": "x", "message": "Hola"}).level is Level.B1
    assert parse_case({"id": "x", "message": "Hola", "level": "B2"}).level is Level.B2
