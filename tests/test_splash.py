import json
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

import src.SERVICEStiller as SERVICES
import src.WDBtiller as WDB
import src.ELEMENTStiller as ELEMENTS


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("Linux", "x86_64", "splash-linux-amd64"),
        ("Linux", "aarch64", "splash-linux-arm64"),
        ("Darwin", "arm64", "splash-darwin-arm64"),
        ("Darwin", "AMD64", "splash-darwin-amd64"),
        ("Windows", "AMD64", "splash-amd64.exe"),
        ("FreeBSD", "x86_64", "splash-freebsd-amd64"),
        ("Windows", "arm64", None),
        ("FreeBSD", "arm64", None),
    ],
)
def test_splash_release_asset(system, machine, expected):
    assert SERVICES.splash_release_asset(system, machine) == expected


def test_splash_user_data_dir_is_per_user(tmp_path):
    path = SERVICES.splash_user_data_dir(
        "Linux", {"XDG_DATA_HOME": str(tmp_path / "user-data")}, tmp_path
    )
    assert path == tmp_path / "user-data" / "rototiller" / "splash"


def test_uninstall_removes_only_rototiller_managed_files(tmp_path, monkeypatch):
    install_dir = tmp_path / "managed"
    config_dir = tmp_path / "config"
    install_dir.mkdir()
    config_dir.mkdir()
    manager = SERVICES.SplashManager(
        install_dir=install_dir,
        db_path=tmp_path / "offers.db",
        config_dir=config_dir,
    )
    if manager.binary_name is None:
        pytest.skip("Splash does not publish a binary for this platform")
    managed_binary = install_dir / manager.binary_name
    managed_binary.write_text("managed executable")
    version_file = install_dir / "version.txt"
    assert manager.managed_binary() is None
    with pytest.raises(RuntimeError, match="Rototiller-managed"):
        manager.uninstall()
    version_file.write_text("0.3.0")
    partial_file = install_dir / f"{manager.binary_name}.part"
    partial_file.write_text("partial")
    identity_file = config_dir / "identity.json"
    identity_file.write_text("{}")
    log_file = config_dir / "splash.log"
    log_file.write_text("log")
    system_binary = tmp_path / "system-splash"
    system_binary.write_text("system executable")
    monkeypatch.setattr(SERVICES.shutil, "which", lambda _name: str(system_binary))

    assert manager.managed_binary() == managed_binary
    assert manager.uninstall() == managed_binary
    assert not managed_binary.exists()
    assert not version_file.exists()
    assert not partial_file.exists()
    assert identity_file.exists()
    assert log_file.exists()
    assert system_binary.exists()

    with pytest.raises(RuntimeError, match="Rototiller-managed"):
        manager.uninstall()


def test_offer_database_deduplicates_and_searches_literal_text(tmp_path):
    db_path = tmp_path / "offers.db"
    first_hash = WDB.save_splash_offer("offer1_alpha%beta", db_path, seen_at=10)
    assert WDB.save_splash_offer("offer1_alpha%beta", db_path, seen_at=20) == first_hash
    WDB.save_splash_offer("offer1_other", db_path, seen_at=90_000)

    def load(text):
        rest, after, before = WDB.split_splash_dates(text)
        return [row["offer"] for row in WDB.load_splash_offers(
            ELEMENTS.parse_filter(rest), after, before, db_path=db_path)]

    offers = WDB.load_splash_offers(ELEMENTS.parse_filter("alpha%beta"), db_path=db_path)
    assert len(offers) == 1
    assert offers[0]["offer_digest"] == first_hash
    assert offers[0]["first_seen"] == 10
    assert offers[0]["last_seen"] == 20
    assert offers[0]["sightings"] == 2
    assert WDB.splash_offer_count(db_path) == 2
    assert load("after:1970-01-02") == ["offer1_other"]
    assert load("before:1970-01-01") == ["offer1_alpha%beta"]
    # and, or, not, exact text (rule 4 of docs/ui-rules.md), ASCII case ignored
    assert load("OFFER1 -other") == ["offer1_alpha%beta"]
    assert load("nothing | other") == ["offer1_other"]
    assert load('"_alpha%" beta') == ["offer1_alpha%beta"]
    assert load("alpha other") == []
    assert load(first_hash[:12]) == ["offer1_alpha%beta"]
    assert load("offer1 after:1970-01-02") == ["offer1_other"]
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        WDB.split_splash_dates("after:not-a-date")


def test_local_offer_hook_persists_only_valid_offer_payloads(tmp_path):
    db_path = tmp_path / "offers.db"
    server = ThreadingHTTPServer(("127.0.0.1", 0), SERVICES.SplashManager._offer_handler())
    server.daemon_threads = True
    server.db_path = db_path
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/offers"
    try:
        body = json.dumps({"offer": "offer1_from_splash"}).encode()
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=3) as response:
            assert response.status == 204
        assert WDB.splash_offer_count(db_path) == 1

        request = urllib.request.Request(url, data=b'{"wrong":"value"}')
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        assert error.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
