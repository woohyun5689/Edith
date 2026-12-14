from unittest.mock import Mock

from openjarvis.server.chat_code import CheckedCodeAgent, _measure, minimum_code_lines


def test_explicit_minimum_and_complete_python_blocks():
    assert minimum_code_lines("코딩 줄 100줄 이상으로 사물을 움직이는 코드 짜봐") == 100
    assert minimum_code_lines("Write a Python script with at least 120 lines") == 120
    assert minimum_code_lines("기존 코드 100줄 이상 읽었어") is None
    assert minimum_code_lines("100줄 이내로 코드를 짜줘") is None
    assert _measure("```python\nx = 1\n\nprint(x)\n```", True) == (True, 2)
    assert _measure("```python\nif True:\n```", True) == (False, 1)
    assert _measure("```python\nx = 1", True) == (False, 0)


def test_short_first_attempt_is_replaced_with_checked_code():
    engine = Mock()
    engine.generate.side_effect = [
        {"content": "```python\nx = 1\n```"},
        {"content": "```python\nx = 1\nx += 1\nprint(x)\n```"},
    ]
    agent = CheckedCodeAgent(engine, "jarvis-ko:test", minimum=3)
    result = agent.run("파이썬으로 최소 3줄 코드를 작성해 줘.")
    assert result.turns == 2
    assert "print(x)" in result.content
    assert "확인하지 못했습니다" not in result.content
