import json

from app.services.speech_text import plain_text, prepare_for_speech


class Model:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    async def create_message(self, **kwargs):
        self.asked.append(json.loads(kwargs["messages"][0]["content"]))
        return type("M", (), {"content": [type("B", (), {"type": "text", "text": self.reply})()]})()


async def test_the_model_decides_language_and_how_digits_are_said():
    # The production sentence that was read as "seventh günü" under an English toggle.
    model = Model(json.dumps({"locale": "tr-TR", "spoken": "Kritik uyarı: yedinci günü geçmeden iptal et."},
                             ensure_ascii=False))
    text = "Kritik uyarı: **7. günü** geçmeden iptal et."
    assert await prepare_for_speech(model, text, "en-US", user_id=1) == (
        "Kritik uyarı: yedinci günü geçmeden iptal et.", "tr-TR")
    assert model.asked == [{"requested_locale": "en-US", "reply": text}]


async def test_no_answer_still_speaks_plain_text_in_the_requested_locale():
    text = "## Plan\n\n- **Toplantı** 14:30'da\n\n```py\nprint(1)\n```\n| a | b |\n|---|---|"
    expected = "Plan\n\nToplantı 14:30'da\n\nkod atlandı\ntablo atlandı"
    assert await prepare_for_speech(Model("not json"), text, "tr-TR", user_id=1) == (expected, "tr-TR")
    assert await prepare_for_speech(None, text, "tr-TR", user_id=1) == (expected, "tr-TR")


async def test_a_malformed_locale_from_the_model_falls_back_to_the_requested_one():
    model = Model(json.dumps({"locale": "<script>", "spoken": "nine o'clock"}))
    assert await prepare_for_speech(model, "9:00", "en-US", user_id=1) == ("nine o'clock", "en-US")


def test_plain_text_names_code_and_tables_in_english_too():
    assert plain_text("> quote\n```\nx\n```", "en-US") == "quote\ncode omitted"
