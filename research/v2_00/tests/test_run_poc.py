"""Deney betiği yalnızca kendi kanıt klasörünü siler."""

import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest
import run_poc


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """Geçici kanıt klasörü ve yalnızca dosya yazan iki deney."""
    evidence = tmp_path / "v2" / "evidence"

    for folder in (evidence / "POC-01", evidence / "POC-08", tmp_path / "v2"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "eski.txt").write_text("eski", encoding="utf-8")

    def experiment(poc):
        (poc.folder / "yeni.txt").write_text(poc.name, encoding="utf-8")
        poc.checks["yazıldı"] = True

    monkeypatch.setattr(run_poc, "EVIDENCE", evidence)
    monkeypatch.setattr(
        run_poc, "EXPERIMENTS", {"POC-01": experiment, "POC-02": experiment}
    )

    return tmp_path / "v2"


def files(folder):
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


def junction(link, target):
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=True,
        capture_output=True,
    )


def test_known_experiment_replaces_only_its_own_folder(workspace):
    assert run_poc.run("POC-01")["status"] == "PASS"
    assert files(workspace) == {
        "eski.txt": b"eski",
        "evidence/POC-01/yeni.txt": b"POC-01",
        "evidence/POC-08/eski.txt": b"eski",
    }


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "POC-08", "POC-99", "poc-01", "POC-01/..", "POC-02/../POC-08"],
)
def test_direct_run_of_an_unknown_name_changes_nothing(workspace, name):
    before = files(workspace)

    with pytest.raises(ValueError, match="bilinmeyen deney"):
        run_poc.run(name)

    assert files(workspace) == before
    assert not (workspace / "evidence" / "POC-02").exists()


def test_direct_run_of_an_absolute_path_changes_nothing(workspace):
    before = files(workspace)

    with pytest.raises(ValueError, match="bilinmeyen deney"):
        run_poc.run(str(workspace))

    assert files(workspace) == before


@pytest.mark.parametrize("linked", ["evidence", "evidence/POC-02"])
def test_linked_evidence_folder_is_refused(
    workspace, tmp_path, monkeypatch, linked
):
    """Bağlantının gösterdiği klasöre dokunulmaz."""
    outside = tmp_path / "baska"
    (outside / "POC-02").mkdir(parents=True)
    (outside / "belge.txt").write_text("korunur", encoding="utf-8")
    (outside / "POC-02" / "belge.txt").write_text("korunur", encoding="utf-8")
    before = files(outside)
    link = tmp_path / "bagli" / linked
    link.parent.mkdir(parents=True)
    junction(link, outside)
    monkeypatch.setattr(run_poc, "EVIDENCE", tmp_path / "bagli" / "evidence")

    with pytest.raises(OSError, match="bağlantı"):
        run_poc.run("POC-02")

    assert files(outside) == before


def test_link_inside_the_folder_is_removed_but_not_followed(
    workspace, tmp_path
):
    outside = tmp_path / "baska"
    outside.mkdir()
    (outside / "belge.txt").write_text("korunur", encoding="utf-8")
    junction(workspace / "evidence" / "POC-01" / "bag", outside)

    run_poc.run("POC-01")

    assert files(outside) == {"belge.txt": b"korunur"}
    assert set(files(workspace / "evidence" / "POC-01")) == {"yeni.txt"}


def test_repeated_name_runs_once(workspace, monkeypatch):
    started = []
    run = run_poc.run
    monkeypatch.setattr(
        run_poc, "run", lambda name: started.append(name) or run(name)
    )
    # Geçici klasör ayrı sürece taşınmaz.
    monkeypatch.setattr(run_poc, "ProcessPoolExecutor", ThreadPoolExecutor)

    assert run_poc.main(["POC-02", "POC-01", "POC-02"]) == 0
    assert sorted(started) == ["POC-01", "POC-02"]
    assert (workspace / "evidence" / "POC-02" / "results.json").is_file()


@pytest.mark.parametrize("name", ["..", "POC-99", "C:/klasor"])
def test_unknown_experiment_never_starts(monkeypatch, name):
    """Deney, adını taşıyan klasörü silerek başlar."""
    monkeypatch.setattr(
        run_poc, "ProcessPoolExecutor", lambda _: pytest.fail("deney başladı")
    )

    assert run_poc.main(["POC-01", name]) == 2
