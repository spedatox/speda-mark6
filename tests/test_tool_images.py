# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A tool result can carry a picture (the browser's screenshot). Every provider
must still get a request it accepts: Anthropic takes image blocks inside
tool_result as they are; the others take text there, so the picture follows as
a user image part — or a note, for a model that cannot see."""

from types import SimpleNamespace

from app.services.llm_protocol import request_body, tool_images, tool_text

PIC = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}}
RESULT = [{"type": "text", "text": "page text"}, PIC]


def _policy(protocol, vision=True):
    spec = SimpleNamespace(protocol=protocol, vision=vision, ref="p:m", supports_summary=False)
    return SimpleNamespace(spec=spec, wire={}, show_thinking=False)


def _messages():
    return [
        {"role": "user", "content": "look at the page"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "browse_page",
                                           "input": {"url": "https://x"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": RESULT}]},
    ]


def test_helpers_split_text_and_pictures():
    assert tool_text(RESULT) == "page text"
    assert tool_text("plain") == "plain"
    assert tool_images(RESULT) == [PIC]
    assert tool_images("plain") == []


def test_anthropic_keeps_the_picture_inside_the_tool_result():
    body = request_body(_policy("anthropic"), "sys", _messages(), [], 100)
    block = body["messages"][-1]["content"][0]
    assert block["type"] == "tool_result" and block["content"] == RESULT


def test_chat_completions_get_text_then_a_user_image():
    body = request_body(_policy("openai"), "sys", _messages(), [], 100)
    tool = next(m for m in body["messages"] if m["role"] == "tool")
    assert tool["content"] == "page text"
    assert body["messages"][-1] == {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJD"}}]}


def test_responses_get_text_output_then_an_input_image():
    body = request_body(_policy("responses"), "sys", _messages(), [], 100)
    out = next(i for i in body["input"] if i.get("type") == "function_call_output")
    assert out["output"] == "page text"
    assert body["input"][-1]["content"][0]["type"] == "input_image"


def test_google_gets_text_response_then_inline_data():
    body = request_body(_policy("google"), "sys", _messages(), [], 100)
    parts = body["contents"][-1]["parts"]
    assert parts[0]["functionResponse"]["response"]["result"] == "page text"
    assert parts[1]["inlineData"]["data"] == "QUJD"


def test_a_blind_model_gets_a_note_not_an_error():
    body = request_body(_policy("openai", vision=False), "sys", _messages(), [], 100)
    assert "cannot see images" in body["messages"][-1]["content"]
