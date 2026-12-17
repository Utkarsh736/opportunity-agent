"""Static invariants that keep outbound network paths on the safe client."""

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "opportunity_agent"


def test_no_unsafe_outbound_network_bypass_in_server_code():
    for path in SRC.rglob("*.py"):
        text = path.read_text()
        assert "follow_redirects=True" not in text, path
        if path.name == "ui.py":
            # Streamlit UI talks to the local API over configurable localhost URL.
            continue
        assert "on_event" not in text, path
        if path.name != "client.py":
            assert "httpx.AsyncClient" not in text, path
            assert "httpx.Client" not in text, path
            assert "requests." not in text, path
            assert "urllib.request" not in text, path
            assert "aiohttp" not in text, path
            assert "import http.client" not in text, path
            assert "from http.client" not in text, path


def test_dockerfile_binds_localhost_by_default():
    dockerfile = (SRC.parents[1] / "Dockerfile").read_text()
    assert '"--host", "127.0.0.1"' in dockerfile
    assert "--host 0.0.0.0" not in dockerfile
