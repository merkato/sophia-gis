"""Wtyczki: manifest, zgodność wersji, zależności, ładowanie routera."""
import json
from pathlib import Path

from fastapi import FastAPI

from app import plugins


def _plugin(root: Path, pid: str, **manifest) -> Path:
    d = root / pid
    d.mkdir()
    (d / "sophia-plugin.json").write_text(json.dumps({"id": pid, "name": pid, "version": "1.0", **manifest}),
                                          encoding="utf-8")
    return d


def test_version_ok():
    assert plugins.version_ok("", "0.1.0")
    assert plugins.version_ok(">=0.1", "0.1.0")
    assert plugins.version_ok(">=1.0, <2", "1.4.2")
    assert not plugins.version_ok(">=1.0, <2", "2.0")
    assert not plugins.version_ok("==1.0", "1.1")
    assert not plugins.version_ok("~1.0", "1.0")


def test_discover_checks_manifest_and_dependencies(tmp_path):
    _plugin(tmp_path, "baza", capabilities=[{"id": "baza.podglad", "title": "Podgląd"}],
            settings=[{"id": "projekt", "type": "project"}, {"id": "zly_typ", "type": "plik"}, {"title": "bez id"}],
            web={"windows": [{"id": "okno", "title": "Okno"}], "windowsInProject": "projekt"})
    _plugin(tmp_path, "nad", requires={"baza": ">=1.0"})
    _plugin(tmp_path, "zla_wersja", requires={"baza": ">=2"})
    _plugin(tmp_path, "brak", requires={"nieistniejaca": ""})
    _plugin(tmp_path, "lancuch", requires={"brak": ""})
    _plugin(tmp_path, "obca", capabilities=[{"id": "inna.cos"}])
    _plugin(tmp_path, "sophia_za_stara", sophia=">=99")
    d = tmp_path / "zly_katalog"
    d.mkdir()
    (d / "sophia-plugin.json").write_text('{"id": "inna_nazwa"}', encoding="utf-8")
    ukryty = tmp_path / ".baza.old"                       # kopia z podmiany wtyczki — pomijana
    ukryty.mkdir()
    (ukryty / "sophia-plugin.json").write_text('{"id": "baza"}', encoding="utf-8")
    found = plugins.discover(tmp_path)
    assert ".baza.old" not in found
    assert found["baza"].windows_in_project == "projekt" and found["nad"].windows_in_project is None
    assert found["baza"].error is None and found["nad"].error is None
    assert [s["id"] for s in found["baza"].settings] == ["projekt"]     # tylko znane typy, z identyfikatorem
    assert "nie spełnia" in found["zla_wersja"].error
    assert "brak wtyczki" in found["brak"].error
    assert "nie działa" in found["lancuch"].error
    assert "zaczynać się" in found["obca"].error
    assert "Wymaga Sophii" in found["sophia_za_stara"].error
    assert "nazwa katalogu" in found["zly_katalog"].error


def test_load_mounts_router_under_plugin_prefix(tmp_path):
    d = _plugin(tmp_path, "demo_ladowania", api={"package": "demo_ladowania_api"}, web={"entry": "web/index.js"})
    pkg = d / "api" / "demo_ladowania_api"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/ping')\nasync def ping():\n    return 'pong'\n",
        encoding="utf-8")
    _plugin(tmp_path, "zepsuta", api={"package": "nie_ma_takiego_pakietu"})
    app = FastAPI()
    plugins.load_into(app, tmp_path)
    paths = set(app.openapi()["paths"])
    assert "/api/plugins/demo_ladowania/ping" in paths
    assert plugins.REGISTRY["demo_ladowania"].error is None
    assert "Błąd ładowania" in plugins.REGISTRY["zepsuta"].error
    assert plugins.REGISTRY["demo_ladowania"].web_entry == "web/index.js"


def test_plugin_scope_provider(monkeypatch):
    """Wtyczka podaje zakres użytkownika w projekcie: None — nie dotyczy, "*" — całość, lista — kody."""
    import asyncio
    import types

    from app.security import CurrentUser

    async def scope_codes(user, slug):
        return {"lasy": ["n1620", "n1620", "n1601"], "caly": "*"}.get(slug)

    mod = types.SimpleNamespace(scope_codes=scope_codes)
    monkeypatch.setattr(plugins, "REGISTRY", {"zakres": plugins.Plugin(id="zakres", path=Path("."), module=mod)})

    async def enabled():
        return {"zakres"}
    monkeypatch.setattr(plugins, "enabled_ids", enabled)
    user = CurrentUser(id=5, login="jan", full_name=None, is_admin=False, group_ids=[], group_names=[])
    run = lambda slug: asyncio.run(plugins.plugin_scope(user, slug))
    assert run("lasy") == (True, ["n1601", "n1620"])
    assert run("caly") == (True, None)
    assert run("inny") == (False, None)

    async def disabled():
        return set()
    monkeypatch.setattr(plugins, "enabled_ids", disabled)
    assert run("lasy") == (False, None)


def test_theme_provider(monkeypatch):
    """Wygląd z wtyczki: tylko włączona, tylko znane pola; błąd wtyczki — wygląd domyślny."""
    import asyncio
    import types

    async def theme():
        return {"css": "/api/plugins/wyglad/motyw.css?v=3", "title": "Portal", "logo": "", "obce": "x"}

    async def zepsuty():
        raise RuntimeError("baza niedostępna")

    monkeypatch.setattr(plugins, "REGISTRY", {
        "a_zepsuta": plugins.Plugin(id="a_zepsuta", path=Path("."), module=types.SimpleNamespace(theme=zepsuty)),
        "wyglad": plugins.Plugin(id="wyglad", path=Path("."), module=types.SimpleNamespace(theme=theme)),
    })

    async def enabled():
        return {"a_zepsuta", "wyglad"}
    monkeypatch.setattr(plugins, "enabled_ids", enabled)
    assert asyncio.run(plugins.theme()) == {"css": "/api/plugins/wyglad/motyw.css?v=3", "title": "Portal"}

    async def none():
        return set()
    monkeypatch.setattr(plugins, "enabled_ids", none)
    assert asyncio.run(plugins.theme()) == {}


def test_theme_for_project(monkeypatch):
    """theme(project) dostaje slug projektu z mapy; theme() bez parametru działa jak dotąd."""
    import asyncio
    import types

    async def theme(project):
        return {"css": f"/m.css?p={project}"}

    monkeypatch.setattr(plugins, "REGISTRY", {"w": plugins.Plugin(id="w", path=Path("."), module=types.SimpleNamespace(theme=theme))})

    async def enabled():
        return {"w"}
    monkeypatch.setattr(plugins, "enabled_ids", enabled)
    assert asyncio.run(plugins.theme("lasy")) == {"css": "/m.css?p=lasy"}
    assert asyncio.run(plugins.theme()) == {"css": "/m.css?p=None"}
