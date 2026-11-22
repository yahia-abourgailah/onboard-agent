"""Tests for the /chat response helpers."""

from langchain_core.messages import AIMessage, HumanMessage

from api.endpoints import _message_text, _total_usage


def test_plain_string_content_passes_through() -> None:
    message = AIMessage(content="HR is on the first floor.")
    assert _message_text(message) == "HR is on the first floor."


def test_list_content_is_flattened() -> None:
    """Regression: `.content` is str | list, and handing the list form to a
    str-typed response field raised a validation error and returned a 500."""
    message = AIMessage(
        content=[
            {"type": "text", "text": "HR is on "},
            {"type": "text", "text": "the first floor."},
        ]
    )
    assert _message_text(message) == "HR is on the first floor."


def test_missing_message_is_empty_string() -> None:
    """An empty message list must not raise IndexError on the way out."""
    assert _message_text(None) == ""


def test_usage_is_summed_across_every_model_call() -> None:
    """A tool-calling turn invokes the model more than once. Reporting only the
    final message undercounted exactly the expensive requests."""
    first = AIMessage(
        content="",
        usage_metadata={"input_tokens": 100, "output_tokens": 10, "total_tokens": 110},
    )
    second = AIMessage(
        content="done",
        usage_metadata={"input_tokens": 150, "output_tokens": 25, "total_tokens": 175},
    )

    assert _total_usage([HumanMessage(content="hi"), first, second]) == {
        "input_tokens": 250,
        "output_tokens": 35,
        "total_tokens": 285,
    }


def test_usage_is_none_when_the_model_reported_none() -> None:
    assert _total_usage([AIMessage(content="hi")]) is None
