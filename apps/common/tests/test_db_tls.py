"""config/db_tls.py: the DB_SSLMODE switch and the verify-full probe."""

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command

from config.db_tls import RDS_CA_BUNDLE, apply_tls, probe
from config.redis_url import with_auth

PG = "django.db.backends.postgresql"


def _dbs():
    return {
        "default": {"ENGINE": PG, "OPTIONS": {"connect_timeout": 10}},
        "other": {"ENGINE": "x.sqlite3"},
    }


def test_unset_changes_nothing():
    dbs = _dbs()
    assert apply_tls(dbs, "") == _dbs()


def test_verify_full_sets_mode_and_bundle_on_postgres_only():
    dbs = apply_tls(_dbs(), "verify-full")
    assert dbs["default"]["OPTIONS"] == {
        "connect_timeout": 10,
        "sslmode": "verify-full",
        "sslrootcert": str(RDS_CA_BUNDLE),
    }
    assert "OPTIONS" not in dbs["other"]


def test_setting_overrides_url_sslmode_and_rollback_drops_rootcert():
    dbs = _dbs()
    dbs["default"]["OPTIONS"].update(sslmode="disable", sslrootcert="/old.pem")
    assert apply_tls(dbs, "require")["default"]["OPTIONS"]["sslmode"] == "require"
    assert "sslrootcert" not in dbs["default"]["OPTIONS"]


def test_bundle_ships_with_the_code_and_holds_the_labs_rds_ca():
    pem = RDS_CA_BUNDLE.read_text()
    assert pem.count("BEGIN CERTIFICATE") > 10
    # labs-jj-postgres uses rds-ca-rsa2048-g1 (infra/labs-core.yml).
    from cryptography import x509

    subjects = [c.subject.rfc4514_string() for c in x509.load_pem_x509_certificates(pem.encode())]
    assert any("Amazon RDS us-east-1 Root CA RSA2048 G1" in s for s in subjects)


def test_verifying_mode_without_bundle_refuses_to_start(tmp_path):
    with pytest.raises(ImproperlyConfigured, match="missing"):
        apply_tls(_dbs(), "verify-full", tmp_path / "nope.pem")


def test_unknown_mode_refuses():
    with pytest.raises(ImproperlyConfigured):
        apply_tls(_dbs(), "verify_full")


def _unreachable_pg(monkeypatch):
    """ace-web's tests run on SQLite: probe a Postgres wrapper whose server is not there."""
    from django.db.backends.postgresql.base import DatabaseWrapper

    settings_dict = {
        "ENGINE": PG,
        "NAME": "x",
        "USER": "u",
        "PASSWORD": "never-printed",
        "HOST": "127.0.0.1",
        "PORT": "1",
        "OPTIONS": {"pool": {"min_size": 1}},
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False,
        "AUTOCOMMIT": True,
        "ATOMIC_REQUESTS": False,
        "TIME_ZONE": None,
        "TEST": {},
    }
    monkeypatch.setattr("django.db.connections", {"pg": DatabaseWrapper(settings_dict, "pg")})


def test_probe_reports_a_failure_instead_of_raising_and_never_prints_the_password(monkeypatch):
    _unreachable_pg(monkeypatch)
    result = probe("pg", sslmode="verify-full")
    assert not result.ok
    assert result.line().startswith("DB_TLS_PROBE alias=pg ok=false configured_sslmode=unset")
    assert "never-printed" not in result.line()


def test_command_skips_non_postgres_and_no_fail_exits_zero(capsys):
    call_command("db_tls_check", "--no-fail")  # the SQLite test database: nothing to probe
    assert "DB_TLS_PROBE" not in capsys.readouterr().out


# --- config/redis_url.py ------------------------------------------------------


@pytest.mark.parametrize(
    "url, token, expected",
    [
        ("redis://h:6379/0", "", "redis://h:6379/0"),
        ("rediss://h:6379/0", "t0k", "rediss://:t0k@h:6379/0"),
        ("rediss://h/2", "a/b+c", "rediss://:a%2Fb%2Bc@h/2"),
        ("rediss://:already@h:6379/0", "t0k", "rediss://:already@h:6379/0"),
        ("rediss://default@h:6379/0", "t0k", "rediss://default:t0k@h:6379/0"),
        ("", "t0k", ""),
    ],
)
def test_redis_with_auth(url, token, expected):
    assert with_auth(url, token) == expected
