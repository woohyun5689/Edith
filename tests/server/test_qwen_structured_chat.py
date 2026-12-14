"""Exercise Qwen arithmetic, formatting and reasoning through desktop chat."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from openjarvis.agents.simple import SimpleAgent
from openjarvis.core.config import JarvisConfig
from openjarvis.engine.multi import MultiEngine
from openjarvis.engine.ollama import OllamaEngine
from openjarvis.server.app import create_app

MODEL = "qwen3.5:4b-q4_K_M"
CLOCK = (
    "23:42부터 21분, 34분, 19분씩 순서대로 작업해. 작업 사이마다 8분 쉬며 "
    "마지막 작업 뒤에는 쉬지 않아. 끝나는 시각을 HH:MM 한 줄로 써 줘."
)
BUNDLE = (
    "44명에게 카드 3장씩 주고 예비 8장도 둬. 창고에 37장이 있고 추가 구매는 16장 묶음으로만 가능해. "
    "최소 구매 묶음 수와 남는 카드를 “N묶음 | N장” 형식으로만 써 줘."
)


def ask(question, upstream_content, *, stream=True, finish="stop", model=MODEL, calls=1):
    payloads = []

    def upstream(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": model}]})
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        payloads.append(payload)
        data = {
            "model": model,
            "message": {"role": "assistant", "content": upstream_content},
            "done": True,
            "done_reason": finish,
        }
        if payload["stream"]:
            return httpx.Response(200, text=json.dumps(data) + "\n")
        return httpx.Response(200, json=data)

    local = OllamaEngine(host="http://test.invalid")
    transport = httpx.MockTransport(upstream)
    local._client.close()
    local._client = httpx.Client(base_url="http://test.invalid", transport=transport)
    local._async_transport = transport
    engine = MultiEngine([("ollama", local)])
    config = JarvisConfig()
    config.security.enabled = config.analytics.enabled = config.traces.enabled = False
    app = create_app(engine, model, agent=SimpleAgent(engine, model), config=config)
    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json={
            "model": model, "stream": stream,
            "messages": [{"role": "user", "content": question}],
        })
        response.raise_for_status()
    if stream:
        chunks = [
            json.loads(line[6:]) for line in response.text.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
        ]
        assert all(chunk["model"] == model for chunk in chunks)
        output = "".join(chunk["choices"][0]["delta"].get("content") or "" for chunk in chunks)
        reason = chunks[-1]["choices"][0]["finish_reason"]
    else:
        result = response.json()
        assert result["model"] == model
        output = result["choices"][0]["message"]["content"]
        reason = result["choices"][0]["finish_reason"]
    assert len(payloads) == calls
    assert all(payload["model"] == model for payload in payloads)
    return output, reason, payloads[0] if payloads else None


@pytest.mark.parametrize("stream", [True, False])
def test_calculates_a_schedule_across_midnight(stream):
    fields = {
        "start_hhmm": "23:42", "task_minutes": [21, 34, 19],
        "break_between_minutes": 8, "break_after_last_minutes": 0,
    }
    text, finish, request = ask(CLOCK, json.dumps(fields), stream=stream)
    assert (text, finish) == ("01:12", "stop")
    assert not request["think"]
    assert set(request["format"]["required"]) == fields.keys()


def test_calculates_minimum_purchase_and_renders_the_delimited_answer():
    text, _, request = ask(BUNDLE, json.dumps(dict(people=44, each=3, reserve=8, stock=37, pack_size=16)))
    assert text == "7묶음 | 9장"
    assert not request["think"]


def test_explicit_unit_conversion_needs_no_model_inference():
    text, finish, request = ask("2.5km를 미터로 환산해 줘. 숫자만", "", calls=0)
    assert (text, finish, request) == ("2500", "stop", None)


def test_preserves_both_digits_of_a_repeated_break():
    question = (
        "18:37에 시작해 53분, 48분, 36분씩 작업해. 작업 사이마다 17분 휴식하고 "
        "마지막 작업 뒤에는 휴식하지 않아. 마치는 시각을 HH:MM만 써 줘."
    )
    fields = {
        "start_hhmm": "18:37", "task_minutes": [53, 48, 36],
        "break_between_minutes": 17, "break_after_last_minutes": 0,
    }
    text, _, _ = ask(question, json.dumps(fields))
    assert text == "21:28"


def test_refuses_to_calculate_from_operands_that_disagree_with_the_source():
    text, _, _ = ask(BUNDLE, json.dumps(dict(people=37, each=3, reserve=8, stock=44, pack_size=16)))
    assert text.startswith("계산에 필요한 값을 확인하기 어려워요.")


def test_exact_missing_value_and_output_field_order():
    for value in ('null', '"null"'):
        text, _, _ = ask('기록에 없으면 “기록 없음”이라고만 답해 줘.', '{"value":' + value + '}')
        assert text == "기록 없음"
    text, _, request = ask(
        '최종 기록의 값은 다온실, 3층이야. “이름 | 위치” 형식으로만 답해 줘.',
        '{"values":["다온실","3층"]}',
    )
    assert text == "다온실 | 3층"
    assert request["format"]["properties"]["values"]["minItems"] == 2


def test_explicit_json_keys_reach_ollama_and_are_rendered_as_json():
    text, _, request = ask(
        "최종 내용은 3층과 4500원이야. room, fee 키를 쓰는 JSON 객체 하나로 답해 줘.",
        '{\n"room":"3층","fee":4500\n}',
    )
    assert text == '{"room": "3층", "fee": 4500}'
    assert request["format"]["required"] == ["room", "fee"]


def test_reasoning_is_selective_and_a_truncated_answer_is_visible():
    text, _, request = ask("안녕!", "안녕하세요!")
    assert text == "안녕하세요!" and not request["think"]
    text, _, request = ask("인과관계가 뭐야?", "한 현상이 다른 현상의 원인이 되는 관계예요.")
    assert text and not request["think"]
    for stream in (True, False):
        text, reason, request = ask("여러 조건을 모두 만족하는 배치를 논리적으로 추론해 줘.", "",
                                    stream=stream, finish="length")
        assert request["think"]
        assert request["options"]["num_predict"] >= 6144
        assert reason == "length"
        assert "추론 중 응답 한도" in text


def test_backward_time_question_avoids_the_forward_calculator():
    text, _, request = ask("도착 시각은 15:00이야. 30분 걸리면 몇 시에 출발해야 해?", "14:30")
    assert text == "14:30"
    assert "format" not in request
