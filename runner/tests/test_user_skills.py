import pytest
from fastapi.testclient import TestClient

from app import jail, main, user_skills

USER = "b" * 32
SKILL = {"SKILL.md": "---\nname: x\ndescription: d\n---\nDo it.", "scripts/run.sh": "echo hi"}


@pytest.fixture
def client(fake_settings):
    return TestClient(main.create_app(fake_settings))


def test_put_list_replace_and_delete(client, fake_settings):
    assert client.get(f"/users/{USER}/skills").json()["data"] == {}
    assert client.put(f"/users/{USER}/skills/report", json={"files": SKILL}).status_code == 200
    assert client.get(f"/users/{USER}/skills").json()["data"] == {"report": SKILL}
    # A put replaces the whole skill, and leaves no temporary folder behind.
    client.put(f"/users/{USER}/skills/report", json={"files": {"SKILL.md": "new"}})
    assert client.get(f"/users/{USER}/skills").json()["data"] == {"report": {"SKILL.md": "new"}}
    assert [p.name for p in user_skills.skills_dir(fake_settings, USER).iterdir()] == ["report"]
    assert client.delete(f"/users/{USER}/skills/report").status_code == 200
    assert client.delete(f"/users/{USER}/skills/report").json()["error"]["code"] == "skill_not_found"


@pytest.mark.parametrize("files", [
    {"SKILL.md": "x", "../escape": "x"},
    {"SKILL.md": "x", "/etc/passwd": "x"},
    {"SKILL.md": "x", "a/./b": "x"},
    {"run.sh": "no SKILL.md"},
    {"SKILL.md": "x", **{f"f{i}": "x" for i in range(10)}},
    {"SKILL.md": "x" * (64 * 1024 + 1)},
])
def test_bad_skills_are_refused(client, fake_settings, tmp_path, files):
    r = client.put(f"/users/{USER}/skills/report", json={"files": files})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_skill"
    assert not (tmp_path / "escape").exists() and client.get(f"/users/{USER}/skills").json()["data"] == {}


@pytest.mark.parametrize("user, name", [("../" + "a" * 29, "x"), ("A" * 32, "x"), (USER, "Bad_Name"), (USER, ".new-x")])
def test_bad_ids_and_names_are_refused(client, user, name):
    assert client.put(f"/users/{user}/skills/{name}", json={"files": {"SKILL.md": "x"}}).status_code in (400, 404)


def test_links_are_not_listed(fake_settings, tmp_path):
    folder = user_skills.ensure_dir(fake_settings, USER)
    (tmp_path / "secret").write_text("s")
    (folder / "linked").symlink_to(tmp_path)
    (folder / "real").mkdir()
    (folder / "real" / "SKILL.md").symlink_to(tmp_path / "secret")
    assert user_skills.list_skills(fake_settings, USER) == {"real": {}}


def test_a_protected_jail_with_a_user_mounts_their_skills_read_only(settings, ws_id):
    (settings.data_dir / "workspaces" / ws_id).mkdir(parents=True)
    argv = jail.build_argv(settings, ws_id, None, 5, program=["true"], protect_learned=True, user_id=USER)
    ro = [argv[i + 1] for i, a in enumerate(argv) if a == "-R"]
    assert f"{settings.data_dir}/users/{USER}/skills:/user-skills" in ro
    assert (settings.data_dir / "users" / USER / "skills").is_dir()
    # Only the agent's own commands get them; a terminal or an unprotected command does not.
    assert not any("user-skills" in a for a in jail.build_argv(settings, ws_id, None, 5, program=["true"], user_id=USER))
    with pytest.raises(jail.JailError):
        jail.build_argv(settings, ws_id, None, 5, program=["true"], protect_learned=True, user_id="../x")


def test_deleting_a_workspace_removes_skills_frozen_under_its_id(client, fake_settings):
    copy = "c" * 32
    jail.workspace_dir(fake_settings, copy).mkdir(parents=True)
    client.put(f"/users/{copy}/skills/report", json={"files": SKILL})
    client.put(f"/users/{USER}/skills/report", json={"files": SKILL})
    assert client.delete(f"/workspaces/{copy}").status_code == 200
    assert not (fake_settings.data_dir / "users" / copy).exists() and client.get(f"/users/{USER}/skills").json()["data"] == {"report": SKILL}
    # A user's id is never a workspace, so deleting it as one finds nothing and keeps their skills.
    assert client.delete(f"/workspaces/{USER}").status_code == 404
    assert client.get(f"/users/{USER}/skills").json()["data"] == {"report": SKILL}
