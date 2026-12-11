"""ace-web on an RSA-4096 canopy signing key (PS256), with the Ed25519 key it replaces
kept verifiable through the rollover window (``CANOPY_RETIRED_PUBLIC_KEYS``), and the
accepted-algorithm policy (``CANOPY_ACCEPTED_JWS_ALGORITHMS``).
"""
from __future__ import annotations

import os
from unittest import mock

import jwt
import pytest
from canopy_sdk import consumer, contract
from canopy_sdk.keys import (
    generate_private_key,
    load_private_key,
    private_pem,
    public_jwk,
    public_pem,
)
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from jwt import PyJWK

from apps.canopy import client as canopy_client
from apps.canopy.client import CanopyError

User = get_user_model()

CANOPY = "https://labs.connect.dimagi.com/canopy"
ISSUER = "https://labs.connect.dimagi.com/ace"
RESOURCE = ISSUER + "/api/mcp/"
TOKEN_ENDPOINT = ISSUER + "/api/canopy/oauth/token"
CANOPY_CLIENT_ID = "https://canopy.test/oauth/client.json"  # the conformance fixtures'


@pytest.fixture(scope="module")
def rsa_key():
    return generate_private_key("PS256")


@pytest.fixture
def old_key():
    return generate_private_key("EdDSA")


@pytest.fixture
def rsa_host(settings, rsa_key, old_key):
    settings.CANOPY_SIGNING_KEY = private_pem(rsa_key)
    settings.CANOPY_RETIRED_PUBLIC_KEYS = public_pem(old_key)
    settings.CANOPY_BASE_URL = CANOPY
    settings.CANOPY_APP_NAME = "ace-web"
    settings.CANOPY_ASSERTION_AUDIENCE = ""
    settings.CANOPY_AGENT_SLUG = "ace"
    settings.ACE_PUBLIC_BASE_URL = ISSUER
    settings.CANOPY_CLIENT_ID = ""
    settings.CANOPY_ACCEPTED_JWS_ALGORITHMS = []
    return rsa_key


def test_the_assertion_is_ps256_named_by_the_rsa_keys_thumbprint(rsa_host):
    header = jwt.get_unverified_header(canopy_client._assertion("a@dimagi.com"))
    assert header["alg"] == "PS256" and header["kid"] == public_jwk(rsa_host)["kid"]


def test_the_jwks_publishes_the_rsa_key_first_and_the_retired_key_after(rsa_host, old_key):
    served = Client().get("/api/canopy/jwks").json()["keys"]
    assert [k["kty"] for k in served] == ["RSA", "OKP"]
    assert served[0]["alg"] == "PS256" and served[0]["kid"] == public_jwk(rsa_host)["kid"]
    assert served[1]["kid"] == public_jwk(old_key)["kid"]
    assert not contract.PRIVATE_JWK_MEMBERS & set(served[0])


def test_canopy_verifies_the_new_and_the_in_flight_old_assertion(rsa_host, old_key, settings):
    # An assertion signed just before the switch, by the old key.
    settings.CANOPY_SIGNING_KEY = private_pem(old_key)
    settings.CANOPY_RETIRED_PUBLIC_KEYS = ""
    in_flight = canopy_client._assertion("a@dimagi.com")
    settings.CANOPY_SIGNING_KEY = private_pem(rsa_host)
    settings.CANOPY_RETIRED_PUBLIC_KEYS = public_pem(old_key)

    keys = [PyJWK.from_dict(k).key for k in Client().get("/api/canopy/jwks").json()["keys"]]
    for token in (canopy_client._assertion("a@dimagi.com"), in_flight):
        claims = consumer.verify_visitor_assertion(token, keys, audience=CANOPY)
        assert claims["sub"] == "a@dimagi.com"


@pytest.mark.django_db
def test_a_grant_round_trips_on_the_rsa_key(rsa_host, settings, canopy_client_documents,
                                            canopy_redeem):
    settings.CANOPY_CLIENT_ID = CANOPY_CLIENT_ID
    User.objects.create_user(email="alice@dimagi.com")
    with mock.patch("canopy_sdk.host.client_keys.fetch.get_json",
                    side_effect=canopy_client_documents.__getitem__):
        id_jag = canopy_client.arrival("alice@dimagi.com", scopes=("opps:read",))["id_jag"]
        assert jwt.get_unverified_header(id_jag)["alg"] == "PS256"
        form, proof = canopy_redeem(id_jag, TOKEN_ENDPOINT, RESOURCE, ISSUER)
        r = Client().post("/api/canopy/oauth/token", form, headers={"DPoP": proof})
    assert r.status_code == 200, r.content
    assert r.json()["token_type"] == "DPoP"


def test_the_policy_reaches_the_sdk(rsa_host, settings):
    settings.CANOPY_ACCEPTED_JWS_ALGORITHMS = ["PS256"]
    assert canopy_client._host_config().accepted_algorithms == ("PS256",)
    settings.CANOPY_ACCEPTED_JWS_ALGORITHMS = ["PS265"]
    with pytest.raises(CanopyError) as info:
        canopy_client._host_config()
    assert info.value.status == 503


def test_a_small_rsa_key_is_refused(rsa_host, settings):
    settings.CANOPY_SIGNING_KEY = private_pem(rsa.generate_private_key(public_exponent=65537,
                                                                       key_size=2048))
    with pytest.raises(CanopyError):
        canopy_client._host_config()


def test_the_command_writes_an_rsa_4096_key_and_prints_only_its_public_half(tmp_path, capsys):
    out = tmp_path / "canopy-signing.pem"
    call_command("canopy_signing_key", "--out", str(out))
    printed = capsys.readouterr().out
    assert "PRIVATE" not in printed and "BEGIN PUBLIC KEY" in printed and "PS256" in printed
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"
    assert load_private_key(out.read_text()).key_size == 4096
