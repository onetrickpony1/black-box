"""scripts/privacy_check.py finds the owner's real data in what is about to be committed. Everything here is made up."""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("privacy_check", Path(__file__).parent.parent / "scripts/privacy_check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.fixture
def real(tmp_path, monkeypatch):
    box, config = tmp_path / "real-box", tmp_path / "real-config"
    for folder in ("people", "mail/2026/12", "receipts"):
        (box / folder).mkdir(parents=True)
    (config / "calendar-cache").mkdir(parents=True)
    (box / "people/zebedee.md").write_text("Would love a copper kettle with a whistle.\n")
    (box / "people/dad.md").write_text("Nothing.\n")
    (box / "mail/2026/12/01.jsonl").write_text(json.dumps(
        {"subject": "Orchestra rehearsal moved upstairs because of flooding", "address": "zeb@orchestra.nl"}) + "\n")
    (box / "receipts/receipts.csv").write_text("date,merchant,total\n2026-12-01,Kettleworks Ltd,63.17\n")
    (box / "bills.json").write_text(json.dumps([{"refs": ["48271935"], "company": "Gasworks"}]))
    (config / "trips.json").write_text(json.dumps({"trips": [{"start": "2026-12-03T06:55", "title": "Ferry"}]}))
    (config / "calendar-cache/ahead.json").write_text(json.dumps([
        {"title": "Advanced Puppetry Workshop", "where": "Hall Q7.31"},
        {"title": "New Year's Day", "calendar": "Holidays in Spain"}]))
    (config / "private-words.txt").write_text("# mine\nquillfeather\n")
    monkeypatch.setenv("BLACK_BOX_DATA", str(box))
    monkeypatch.setenv("BLACK_BOX_HOME", str(config))
    return config


def verdict(tmp_path, text, *more):
    path = tmp_path / "text.txt"
    path.write_text(text)
    return check.main(["--text", str(path), *more])


@pytest.mark.parametrize("text", [
    "a copper kettle with a whistle", "Rehearsal moved upstairs because of flooding", "to zeb@orchestra.nl", "Ask Zebedee's sister",
    'photo("Kettleworks", 63.17)', "Kettleworks: € 63,17", "file 48271935", 'departs="2026-12-03T06:55"',
    "advanced = 'Advanced Puppetry Workshop'", "in Hall Q7.31", "Dear Ms Quillfeather"])
def test_what_is_real_is_found(real, tmp_path, text, capsys):
    assert verdict(tmp_path, text) == 1
    assert "text.txt" not in capsys.readouterr().out


@pytest.mark.parametrize("text", [
    "Dad said so", "EUR 63.17 at Example Shop", "Kettleworks 12.00", "New Year's Day", "2026-12-03T07:00", "jane@example.com",
    "what is the date of the day"])
def test_what_is_invented_passes(real, tmp_path, text):
    assert verdict(tmp_path, text) == 0


def test_what_was_allowed_stays_allowed(real, tmp_path):
    assert verdict(tmp_path, "Ask Zebedee", "--allow") == 0
    assert verdict(tmp_path, "Ask Zebedee") == 0 and verdict(tmp_path, "zeb@orchestra.nl") == 1


def test_only_what_is_staged_is_looked_at(real, tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.chdir(repo)
    subprocess.run(["git", "init", "-q"], check=True)
    (repo / "a.py").write_text("x = 1\nname = 'Zebedee'\n")
    assert check.main(["--staged"]) == 0
    subprocess.run(["git", "add", "a.py"], check=True)
    assert check.main(["--staged"]) == 1 and "a.py:2" in capsys.readouterr().err


def test_without_a_data_folder_it_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("BLACK_BOX_DATA", str(tmp_path / "none"))
    monkeypatch.setenv("BLACK_BOX_HOME", str(tmp_path / "none"))
    monkeypatch.setattr(check.Path, "home", lambda: Path("/home/user"))
    assert verdict(tmp_path, "Ask Zebedee") == 0
