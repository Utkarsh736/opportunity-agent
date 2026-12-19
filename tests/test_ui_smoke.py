"""Smoke-test the Streamlit UI renders (and onboarding works) with no API running.

AppTest executes the script in-process; every API call in the UI is guarded,
so a down API must degrade to empty states rather than exceptions.
"""

from pathlib import Path

from streamlit.testing.v1 import AppTest

UI_PATH = str(Path(__file__).parent.parent / "src" / "opportunity_agent" / "ui.py")


def test_ui_renders_without_api():
    at = AppTest.from_file(UI_PATH)
    at.run(timeout=60)
    assert not at.exception
    labels = [button.label for button in at.button]
    assert "Rank all opportunities" in labels
    assert any("Load example" in label for label in labels)


def test_example_profile_button_populates_sidebar():
    at = AppTest.from_file(UI_PATH)
    at.run(timeout=60)
    example_buttons = [b for b in at.button if "Load example" in b.label]
    assert example_buttons
    example_buttons[0].click().run(timeout=60)
    assert not at.exception
    values = [widget.value for widget in at.text_input]
    assert "Applied AI/ML Engineer" in values
