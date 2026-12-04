from pathlib import Path

import pytest

from app import jail


SCRIPT = Path("/data/commands/x.sh")


def _pairs(argv, flag):
    return [argv[i + 1] for i, a in enumerate(argv) if a == flag]


def test_identity_mounts_and_command(settings, ws_id):
    argv = jail.build_argv(settings, ws_id, SCRIPT, 10, lib64_exists=False)
    ws = f"{settings.data_dir}/workspaces/{ws_id}"
    assert argv[:6] == ["nsenter", f"--net=/run/netns/echo-{ws_id}", "--", "nsjail", "-Mo", "--really_quiet"]
    assert _pairs(argv, "-u") == ["1000:1000"] and _pairs(argv, "-g") == ["1000:1000"]
    assert _pairs(argv, "-R") == [
        "/bin", "/lib", "/usr", "/etc", "/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", str(SCRIPT),
        f"{settings.data_dir}/net/resolv/{ws_id}.conf:/etc/resolv.conf",
    ]
    assert _pairs(argv, "-B") == [ws, f"{settings.data_dir}/homes/{ws_id}:/home/echo"]
    assert _pairs(argv, "--cwd") == [ws]
    assert _pairs(argv, "-t") == ["10"] and _pairs(argv, "--rlimit_cpu") == ["10"]
    assert _pairs(argv, "--rlimit_as") == ["max"]
    assert "--use_cgroupv2" in argv and _pairs(argv, "--cgroupv2_mount") == ["/sys/fs/cgroup/jails"]
    assert _pairs(argv, "--cgroup_mem_max") == [str(4096 * 1024 * 1024)] and _pairs(argv, "--cgroup_mem_swap_max") == ["0"]
    assert _pairs(argv, "--cgroup_pids_max") == ["1024"]
    assert argv[-3:] == ["--", "/bin/sh", str(SCRIPT)]


def test_lib64_only_when_present(settings, ws_id):
    assert "/lib64" in _pairs(jail.build_argv(settings, ws_id, SCRIPT, 5, lib64_exists=True), "-R")


def test_env_is_an_allowlist(settings, ws_id):
    argv = jail.build_argv(settings, ws_id, SCRIPT, 5, env={"FOO": "a b=c"})
    env = _pairs(argv, "-E")
    assert "HOME=/home/echo" in env and "FOO=a b=c" in env
    assert not any(e.startswith(("ANTHROPIC", "OPENAI", "RUNNER_")) for e in env)


@pytest.mark.parametrize("env", [{"1BAD": "x"}, {"A-B": "x"}, {"OK": "a\0b"}, {"": "x"}])
def test_bad_env_rejected(settings, ws_id, env):
    with pytest.raises(jail.JailError) as e:
        jail.build_argv(settings, ws_id, SCRIPT, 5, env=env)
    assert e.value.code == "invalid_env"


def test_jails_stay_in_the_workspace_namespace(settings, ws_id):
    # With or without the internet, every jail of a workspace shares its namespace and loopback.
    off = jail.Settings(settings.data_dir, network=False, timeout_max=30, memory_mb=4096)
    for s in (settings, off):
        argv = jail.build_argv(s, ws_id, SCRIPT, 5)
        assert argv[1] == f"--net=/run/netns/echo-{ws_id}" and "--disable_clone_newnet" in argv
    # Without the internet there is no gateway resolver to point at.
    assert not any(r.endswith(":/etc/resolv.conf") for r in _pairs(jail.build_argv(off, ws_id, SCRIPT, 5), "-R"))


def test_cwd_inside_workspace(settings, ws_id):
    ws = f"{settings.data_dir}/workspaces/{ws_id}"
    assert _pairs(jail.build_argv(settings, ws_id, SCRIPT, 5, cwd=f"{ws}/src/../app"), "--cwd") == [f"{ws}/app"]


@pytest.mark.parametrize("cwd", ["relative", "/etc", "{ws}/../other", "{ws}x", "{ws}/\0"])
def test_cwd_outside_workspace_rejected(settings, ws_id, cwd):
    ws = f"{settings.data_dir}/workspaces/{ws_id}"
    with pytest.raises(jail.JailError) as e:
        jail.build_argv(settings, ws_id, SCRIPT, 5, cwd=cwd.format(ws=ws))
    assert e.value.code == "invalid_cwd"


@pytest.mark.parametrize("bad", ["", "ABCDEF" * 6, "../" + "a" * 29, "a" * 31, "a" * 33, "g" * 32])
def test_workspace_id_checked(settings, bad):
    with pytest.raises(jail.JailError):
        jail.build_argv(settings, bad, SCRIPT, 5)


def test_nul_in_command_rejected(settings):
    with pytest.raises(jail.JailError):
        jail.write_script(settings, "echo\0")


def test_script_is_readable_by_the_jail_only_as_a_file(settings):
    jail.commands_dir(settings).mkdir()
    script = jail.write_script(settings, "echo hi")
    assert script.read_text() == "echo hi" and oct(script.stat().st_mode & 0o777) == "0o644"


def test_timeout_capped(settings):
    assert jail.effective_timeout(settings, 9999) == 30
    assert jail.effective_timeout(settings, None) == 30
    assert jail.effective_timeout(settings, 7) == 7
    with pytest.raises(jail.JailError):
        jail.effective_timeout(settings, 0)


def test_file_size_limit_and_full_workspace(settings, ws_id):
    argv = jail.build_argv(settings, ws_id, SCRIPT, 10, lib64_exists=False)
    assert _pairs(argv, "--rlimit_fsize") == ["1024"] and "GIT_OPTIONAL_LOCKS=0" not in argv
    # A workspace over its disk limit: nothing can be written, and git status must not try to.
    argv = jail.build_argv(settings, ws_id, SCRIPT, 10, lib64_exists=False, fsize_mb=0)
    assert _pairs(argv, "--rlimit_fsize") == ["0"] and "GIT_OPTIONAL_LOCKS=0" in _pairs(argv, "-E")


def _workspace(settings, ws_id):
    ws = jail.workspace_dir(settings, ws_id)
    ws.mkdir(parents=True)
    return ws


def test_no_learned_mounts_without_the_flag(settings, ws_id):
    ws = _workspace(settings, ws_id)
    argv = jail.build_argv(settings, ws_id, SCRIPT, 5)
    assert not any(".agent" in a for a in argv)
    assert argv[-3:] == ["--", "/bin/sh", str(SCRIPT)]
    assert not (ws / ".agent").exists()


def test_learned_files_are_mounted_read_only(settings, ws_id):
    ws = _workspace(settings, ws_id)
    (ws / ".agent" / "skills").mkdir(parents=True)
    (ws / "AGENTS.md").write_text("rules")
    argv = jail.build_argv(settings, ws_id, SCRIPT, 5, protect_learned=True)
    ro = _pairs(argv, "-R")
    assert f"{ws}/.agent" in ro and f"{ws}/AGENTS.md" in ro
    # After the workspace's own mount, so they cover its paths.
    assert argv.index(f"{ws}/.agent") > argv.index(str(ws))
    # The command runs only after the guard has checked each mount is the folder checked here.
    info = (ws / ".agent").stat()
    assert argv[-4:-2] == ["/bin/sh", "-c"] and argv[-1] == str(SCRIPT)
    assert f"{info.st_dev}:{info.st_ino}" in argv[-2] and 'exec /bin/sh "$0"' in argv[-2]


def test_missing_skills_folder_is_created(settings, ws_id):
    ws = _workspace(settings, ws_id)
    argv = jail.build_argv(settings, ws_id, SCRIPT, 5, protect_learned=True)
    assert (ws / ".agent" / "skills").is_dir()
    # A missing AGENTS.md is not created; the api's end of turn check covers it.
    assert not (ws / "AGENTS.md").exists() and f"{ws}/AGENTS.md" not in _pairs(argv, "-R")


@pytest.mark.parametrize("which", [".agent", ".agent/skills"])
def test_a_linked_learned_folder_is_refused(settings, ws_id, tmp_path, which):
    ws = _workspace(settings, ws_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    if which == ".agent/skills":
        (ws / ".agent").mkdir()
    (ws / which).symlink_to(outside)
    with pytest.raises(jail.JailError) as error:
        jail.build_argv(settings, ws_id, SCRIPT, 5, protect_learned=True)
    assert error.value.code == "learned_unprotectable" and error.value.status == 409
    assert list(outside.iterdir()) == []


def test_a_linked_agents_md_is_not_mounted(settings, ws_id, tmp_path):
    ws = _workspace(settings, ws_id)
    (tmp_path / "elsewhere.md").write_text("x")
    (ws / "AGENTS.md").symlink_to(tmp_path / "elsewhere.md")
    argv = jail.build_argv(settings, ws_id, SCRIPT, 5, protect_learned=True)
    assert not any("AGENTS.md" in a or "elsewhere" in a for a in _pairs(argv, "-R"))


def test_a_protected_program_runs_after_the_guard(settings, ws_id):
    _workspace(settings, ws_id)
    argv = jail.build_argv(settings, ws_id, None, 5, program=["npx", "server; rm -rf /"], protect_learned=True)
    # The program's words stay separate arguments, never part of the shell text.
    assert argv[-2:] == ["npx", "server; rm -rf /"] and argv[-3] == "sh"
    assert 'exec /usr/bin/env -- "$@"' in argv[-4]
