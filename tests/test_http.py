"""The client stays on the public hosts and does not inherit a proxy."""

from urllib.parse import urlsplit

from region_hopper.errors import RegionHopperError
from region_hopper.fx import ER_API_URL, FRANKFURTER_URL
from region_hopper.http import ALLOWED_HOSTS, USER_AGENT, PoliteClient


def test_fx_hosts_are_allowed():
    assert urlsplit(ER_API_URL).hostname in ALLOWED_HOSTS
    assert urlsplit(FRANKFURTER_URL).hostname in ALLOWED_HOSTS


def test_client_refuses_other_hosts_and_ignores_env_proxy():
    client = PoliteClient()
    try:
        assert client._client.trust_env is False
        assert "Mozilla" not in USER_AGENT
        assert "region-hopper" in client._client.headers["User-Agent"]
        try:
            client.get_text("https://example.com/price")
        except RegionHopperError as exc:
            assert "not allowed" in str(exc)
        else:
            raise AssertionError("example.com should not be requested")
    finally:
        client.close()
