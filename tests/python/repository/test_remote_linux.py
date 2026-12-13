import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO, Fence

if sys.platform != "win32":
    import pty

SH = shutil.which("sh")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(SH is None or sys.platform != "linux", reason="remote.sh targets Linux")]

# SSH public wire format with synthetic key bytes. No private key is used.
KEY_BLOB = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + bytes(32)).decode("ascii")
KEY = f"ssh-ed25519 {KEY_BLOB} host"

# Give the shell a controlling terminal while its stdin is still the script pipe.
START_SHELL = """
import fcntl, os, sys, termios

terminal = int(sys.argv[1])
os.setsid()
fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)
os.close(terminal)
os.execv(sys.argv[2], sys.argv[2:])
"""

FAKE = """#!/bin/sh
case ${0##*/} in
    id)
        case "$*" in
            -u) printf '%s\\n' "${FAKE_UID:-0}" ;;
            '-Gn legion') printf '%s\\n' "${FAKE_GROUPS:-legion}" ;;
            *) exit 2 ;;
        esac ;;
    getent)
        case "$*" in
            'passwd legion')
                printf '%s\\n' "$*" >> "$FAKE_ROOT/lookups"
                test -f "$FAKE_ROOT/account" || exit 2
                cat "$FAKE_ROOT/account" ;;
            'group sudo'|'group wheel'|'group admin') exit 2 ;;
            *) exit 2 ;;
        esac ;;
    passwd) printf '%s\\n' 'legion L 01/01/2025 0 99999 7 -1' ;;
    useradd)
        if [ "$1" = -D ]; then printf 'HOME=%s\\n' "$FAKE_ROOT/home"; exit; fi
        printf 'useradd %s\\n' "$*" >> "$FAKE_ROOT/actions"
        mkdir -p "$FAKE_ROOT/home/legion"
        printf 'legion:x:1200:1200:Legion worker:%s/home/legion:/bin/bash\\n' "$FAKE_ROOT" > "$FAKE_ROOT/account" ;;
    userdel)
        printf 'userdel %s\\n' "$*" >> "$FAKE_ROOT/actions"
        rm -rf "$FAKE_ROOT/home/legion" "$FAKE_ROOT/account" ;;
    usermod) printf 'usermod %s\\n' "$*" >> "$FAKE_ROOT/actions" ;;
    ps)
        printf 'USER RUSER STAT\\n'
        if [ "${FAKE_BUSY:-0}" = 1 ]; then printf 'legion legion %s\\n' "${FAKE_STAT:-S}"; fi ;;
    su)
        test "$1 $2 $3" = '-s /bin/sh -c' && test "$5" = legion || exit 2
        commands=$4
        shift 5
        FAKE_WORKER=1 exec sh -c "$commands" "$@" ;;
    stat)
        test "${FAKE_WORKER:-0}" = 1 || exit 2
        case "$2" in
            %u) printf '0\\n' ;;
            %h) printf '1\\n' ;;
            %a)
                if [ -f "$3" ]; then printf '600\\n'; else grep -F " $3" "$FAKE_ROOT/modes" | tail -n 1 | cut -d ' ' -f 1; fi ;;
            *) exit 2 ;;
        esac ;;
    chmod)
        test "${FAKE_WORKER:-0}" = 1 || exit 2
        printf '%s %s\\n' "$1" "$2" >> "$FAKE_ROOT/modes" ;;
    systemctl)
        case "$1" in
            show) case " $* " in *' ssh.service '*) printf 'LoadState=loaded\\n';; esac ;;
            is-enabled) test "$3" = ssh.service && test -f "$FAKE_ROOT/enabled" ;;
            is-active) test "$3" = ssh.service && test -f "$FAKE_ROOT/active" ;;
            enable|start)
                printf 'systemctl %s\\n' "$*" >> "$FAKE_ROOT/actions"
                case "$1" in enable) touch "$FAKE_ROOT/enabled" ;; start) touch "$FAKE_ROOT/active" ;; esac ;;
            *) exit 2 ;;
        esac ;;
    ufw)
        case "$*" in
            status)
                printf 'Status: active\\n'
                if [ -f "$FAKE_ROOT/firewall" ]; then printf '22/tcp  ALLOW  Anywhere\\n'; fi ;;
            'allow 22/tcp') printf 'ufw %s\\n' "$*" >> "$FAKE_ROOT/actions"; touch "$FAKE_ROOT/firewall" ;;
            *) exit 2 ;;
        esac ;;
    firewall-cmd)
        case "$*" in
            --state) printf 'running\\n' ;;
            --get-default-zone) printf 'home\\n' ;;
            '--zone=home --query-service=ssh') test -f "$FAKE_ROOT/firewall-runtime" ;;
            '--zone=home --permanent --query-service=ssh') test -f "$FAKE_ROOT/firewall-permanent" ;;
            '--zone=home --add-service=ssh'|'--zone=home --permanent --add-service=ssh')
                printf 'firewall-cmd %s\\n' "$*" >> "$FAKE_ROOT/actions"
                case "$*" in *--permanent*) touch "$FAKE_ROOT/firewall-permanent" ;; *) touch "$FAKE_ROOT/firewall-runtime" ;; esac ;;
            *) exit 2 ;;
        esac ;;
    apt-get|dnf|yum|zypper|apk)
        printf '%s %s\\n' "${0##*/}" "$*" >> "$FAKE_ROOT/actions"
        for package do
            case "$package" in
                openssh-server) ln -s fake "$FAKE_ROOT/bin/sshd" ;;
                git|curl) ln -s fake "$FAKE_ROOT/bin/$package" ;;
            esac
        done ;;
    ssh-keygen)
        test "$*" = '-lf /etc/ssh/ssh_host_ed25519_key.pub' || exit 2
        printf '256 SHA256:fakefingerprint remote (ED25519)\\n' ;;
    ip) printf '2: eth0: <UP>\\n    inet 192.0.2.10/24 scope global eth0\\n' ;;
    base64) "$FAKE_BASE64" -D ;;
    sshd|git|curl|rc-service|rc-update) exit 0 ;;
    *) exit 2 ;;
esac
"""


class Remote:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir(parents=True)
        self.home = root / "home/legion"
        self.home.parent.mkdir()
        self.keys = self.home / ".ssh/authorized_keys"
        self.log = root / "actions"
        self.modes = root / "modes"
        self.modes.touch()
        fake = self.bin / "fake"
        fake.write_text(FAKE, encoding="utf-8")
        fake.chmod(0o755)
        for tool in ("id", "getent", "passwd", "useradd", "userdel", "usermod", "ps", "su", "stat", "chmod", "systemctl", "ufw", "apt-get", "ssh-keygen", "ip", "sshd", "git", "curl"):
            (self.bin / tool).symlink_to(fake.name)
        for tool in ("sh", "awk", "base64", "cat", "cut", "grep", "ln", "mkdir", "mktemp", "mv", "od", "rm", "sed", "tail", "touch", "tr", "wc"):
            installed = shutil.which(tool)
            assert installed, tool
            (self.bin / tool).symlink_to(fake.name if tool == "base64" and sys.platform == "darwin" else installed)

    def account(self, comment: str = "Legion worker") -> None:
        self.home.mkdir(parents=True)
        (self.root / "account").write_text(f"legion:x:1200:1200:{comment}:{self.home}:/bin/bash\n", encoding="utf-8")

    def run(self, *options: str, answers: str = "", **settings: str) -> subprocess.CompletedProcess[str]:
        if sys.platform == "win32":
            pytest.skip("requires a POSIX terminal")
        assert SH
        source = (REPO / "remote.sh").read_text(encoding="utf-8")
        master, terminal = pty.openpty()
        try:
            # An explicit terminal EOF lets a mistaken extra prompt fail without hanging.
            os.write(master, (answers + "\x04").encode("ascii"))
            return subprocess.run(
                [sys.executable, "-c", START_SHELL, str(terminal), SH, "-s", "--", *options],
                pass_fds=(terminal,),
                input=source,
                cwd=self.root,
                env={**os.environ, "PATH": str(self.bin), "FAKE_ROOT": str(self.root), "FAKE_BASE64": shutil.which("base64") or "", **settings},
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        finally:
            os.close(terminal)
            os.close(master)


@pytest.fixture
def remote(fence: Fence) -> Remote:
    return Remote(fence.home / "remote-linux")


def test_install_and_repeat(remote: Remote) -> None:
    result = remote.run(answers=f"1\n\n{KEY}\ny\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == "REMOTE setup complete."
    assert "192.0.2.10" in result.stdout
    assert "SHA256:fakefingerprint" in result.stdout
    assert "legion account add <tool> --remote build-box" in result.stdout
    assert remote.keys.read_text(encoding="utf-8") == KEY + "\n"
    assert f"700 {remote.keys.parent}\n" in remote.modes.read_text(encoding="utf-8")
    actions = remote.log.read_text(encoding="utf-8")
    assert "useradd -m -U -G  -d " in actions
    assert "-s /bin/bash -c Legion worker -p *locked* legion" in actions
    assert "systemctl enable ssh.service\nsystemctl start ssh.service\n" in actions
    assert "ufw allow 22/tcp\n" in actions

    second = remote.run("--install", "--user", "legion", answers=f"{KEY}-renamed\n")
    assert second.returncode == 0, second.stdout + second.stderr
    steps = ("local user legion", "worker password", "OpenSSH Server", "Git", "curl", "SSH service enabled", "SSH service running", "ufw SSH rule", "authorized_keys", "authorized_keys permissions")
    for step in steps:
        assert f"skip: {step} (already done)" in second.stdout
    assert remote.log.read_text(encoding="utf-8") == actions
    assert remote.keys.read_text(encoding="utf-8") == KEY + "\n"


@pytest.mark.parametrize(
    ("comment", "groups", "message"),
    [("Other account", "legion", "lacks the Legion worker"), ("Legion worker", "legion wheel", "belongs to wheel")],
)
def test_install_refuses_other_or_admin_user(remote: Remote, comment: str, groups: str, message: str) -> None:
    remote.account(comment)
    result = remote.run("--install", "--user", "legion", FAKE_GROUPS=groups)
    assert result.returncode != 0
    assert message in result.stdout + result.stderr
    assert not remote.log.exists()
    assert not remote.keys.exists()


@pytest.mark.parametrize("key", ["ssh-ed25519 !!!", "ssh-rsa " + KEY_BLOB, "command=whoami " + KEY])
def test_install_refuses_bad_key(remote: Remote, key: str) -> None:
    result = remote.run("--install", "--user", "legion", answers=key + "\n")
    assert result.returncode != 0
    assert "Use one public key line starting with ssh-ed25519 or ssh-rsa" in result.stdout + result.stderr
    assert not remote.log.exists()
    assert not remote.home.exists()


def test_install_refuses_non_root(remote: Remote) -> None:
    result = remote.run("--install", "--user", "legion", FAKE_UID="1200")
    assert result.returncode != 0
    assert "run setup with sudo sh" in result.stderr
    assert not remote.log.exists()


def test_install_refuses_linked_authorized_keys(remote: Remote) -> None:
    remote.account()
    remote.keys.parent.mkdir()
    target = remote.root / "other-keys"
    target.write_text("other key\n", encoding="utf-8")
    remote.keys.symlink_to(target)
    result = remote.run("--install", "--user", "legion", answers=f"{KEY}\n")
    assert result.returncode != 0
    assert "Use an ordinary folder or file in place of the link" in result.stderr
    assert not remote.log.exists()
    assert remote.keys.is_symlink()
    assert target.read_text(encoding="utf-8") == "other key\n"


def test_no_service_manager_names_the_ssh_service(remote: Remote) -> None:
    (remote.bin / "ufw").unlink()
    (remote.bin / "systemctl").unlink()
    result = remote.run("--install", "--user", "legion", answers=f"{KEY}\n")
    assert result.returncode == 0, result.stdout + result.stderr
    # Debian and Ubuntu name the service ssh; other systems use sshd.
    service = "ssh" if Path("/etc/init.d/ssh").exists() else "sshd"
    assert f"  service {service} start" in result.stdout.splitlines()


def test_firewalld_approval_and_openrc_instructions(remote: Remote) -> None:
    (remote.bin / "ufw").unlink()
    (remote.bin / "systemctl").unlink()
    for command in ("firewall-cmd", "rc-service", "rc-update"):
        (remote.bin / command).symlink_to("fake")
    declined = remote.run("--install", "--user", "legion", answers=f"{KEY}\nn\n")
    assert declined.returncode == 0, declined.stdout + declined.stderr
    assert "firewall-cmd --zone=home --add-service=ssh" in declined.stdout
    assert "firewall-cmd --zone=home --permanent --add-service=ssh" in declined.stdout
    assert not remote.log.exists()

    approved = remote.run("--install", "--user", "legion", answers=f"{KEY}\ny\n")
    assert approved.returncode == 0, approved.stdout + approved.stderr
    assert "rc-update add sshd default" in approved.stdout
    assert "rc-service sshd start" in approved.stdout
    assert (remote.root / "firewall-runtime").exists()
    assert (remote.root / "firewall-permanent").exists()

    repeated = remote.run("--install", "--user", "legion", answers=f"{KEY}\n")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert "skip: firewalld SSH rule (already done)" in repeated.stdout


@pytest.mark.parametrize(
    ("manager", "install"),
    [("apt-get", "install -y"), ("dnf", "install -y"), ("yum", "install -y"), ("zypper", "--non-interactive install"), ("apk", "add")],
)
def test_package_install_needs_approval(remote: Remote, manager: str, install: str) -> None:
    (remote.bin / "apt-get").unlink()
    (remote.bin / manager).symlink_to("fake")
    (remote.bin / "git").unlink()
    command = f"{manager} {install} git"
    declined = remote.run("--install", "--user", "legion", answers=f"{KEY}\nn\n")
    assert declined.returncode == 0, declined.stdout + declined.stderr
    assert command in declined.stdout
    assert declined.stdout.splitlines()[-1] == "REMOTE setup cancelled."
    assert not remote.log.exists()

    approved = remote.run("--install", "--user", "legion", answers=f"{KEY}\ny\ny\n")
    assert approved.returncode == 0, approved.stdout + approved.stderr
    assert command in approved.stdout
    assert command in remote.log.read_text(encoding="utf-8").splitlines()


def test_uninstall_removes_worker_and_home(remote: Remote) -> None:
    remote.account()
    cancelled = remote.run("--uninstall", "--user", "legion", answers="n\n")
    assert cancelled.returncode == 0, cancelled.stdout + cancelled.stderr
    lines = cancelled.stdout.splitlines()
    assert lines.index("  legion account remove <id>") < lines.index("  legion remote remove <alias>") < lines.index("Remove the worker user and its home? [y/N]")
    assert lines[-1] == "REMOTE uninstall cancelled."
    assert remote.home.is_dir()
    assert not remote.log.exists()

    result = remote.run("--uninstall", "--user", "legion", answers="y\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OpenSSH Server and installed packages stay" in result.stdout
    assert result.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert remote.log.read_text(encoding="utf-8") == "userdel -r legion\n"
    assert (remote.root / "lookups").read_text(encoding="utf-8").splitlines() == ["passwd legion"] * 2
    assert not remote.home.exists()

    repeated = remote.run("--uninstall", "--user", "legion")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert "skip: local user and home for legion (already done)" in repeated.stdout
    assert remote.log.read_text(encoding="utf-8") == "userdel -r legion\n"


def test_uninstall_ignores_finished_sessions(remote: Remote) -> None:
    remote.account()
    result = remote.run("--uninstall", "--user", "legion", answers="y\n", FAKE_BUSY="1", FAKE_STAT="Z+")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == "REMOTE uninstall complete."
    assert remote.log.read_text(encoding="utf-8") == "userdel -r legion\n"
    assert not remote.home.exists()


@pytest.mark.parametrize(
    ("comment", "groups", "busy", "message"),
    [("Other account", "legion", "0", "lacks the Legion worker"), ("Legion worker", "legion", "1", "stop its sessions"), ("Legion worker", "legion sudo", "0", "belongs to sudo")],
)
def test_uninstall_refuses_other_busy_or_admin_user(remote: Remote, comment: str, groups: str, busy: str, message: str) -> None:
    remote.account(comment)
    result = remote.run("--uninstall", "--user", "legion", FAKE_GROUPS=groups, FAKE_BUSY=busy)
    assert result.returncode != 0
    assert message in result.stdout + result.stderr
    assert remote.home.is_dir()
    assert not remote.log.exists()
