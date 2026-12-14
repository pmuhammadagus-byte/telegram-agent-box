from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from tgagent import agent


class R:
    def __init__(self, msgs):
        self._m = msgs

    def new_messages(self):
        return self._m


def _call(name):
    return ModelResponse(parts=[ToolCallPart(tool_name=name, args={})])


def test_claim_without_edit_gets_note():
    out = agent._honest("Kedua bug diperbaiki.", R([_call("read_file")]))
    assert "belum diterapkan" in out


def test_claim_with_edit_is_untouched():
    out = agent._honest("Bug sudah diperbaiki.", R([_call("edit_file")]))
    assert out == "Bug sudah diperbaiki."


def test_mcp_github_write_counts():
    out = agent._honest("Sudah diupdate.", R([_call("github_create_or_update_file")]))
    assert "Catatan" not in out


def test_no_claim_no_note():
    out = agent._honest("Ini usulan perbaikannya.", R([ModelResponse(parts=[TextPart("x")])]))
    assert out == "Ini usulan perbaikannya."


def test_result_without_messages_is_safe():
    assert agent._honest("diperbaiki", object()) == "diperbaiki"
