"""Simulate remote Debian shells without modifying the host or invoking real APT."""

from pathlib import Path
import tempfile
import subprocess

source = (Path(__file__).resolve().parents[1] / "tools/prepare-probe.sh").read_text()
with tempfile.TemporaryDirectory() as name:
    root = Path(name)
    script = (
        source.replace("/etc/os-release", str(root / "release"))
        .replace("/opt/iptv-monitor", str(root / "site"))
        .replace("/run/systemd/system", name)
    )
    mock = """
id() { echo 0; }
uname() { echo x86_64; }
install() { echo prepared; }
dpkg-query() { test "$3" = ca-certificates && echo "install ok installed"; }
docker() {
 case "$1" in
  info) [ "$running" = yes ];;
  container) return 1;;
  --version) echo docker-ok;;
 esac
}
systemctl() { echo "service $*"; running=yes; }
apt-get() {
 echo "apt $*"
 case " $* " in *" install "*) missing_tools="";; esac
}
has() { case " $missing_tools " in *" $1 "*) return 1;; *) return 0;; esac; }
"""
    script = script.replace('[ "$(id -u)"', mock + '\n[ "$(id -u)"')

    script = script.replace("dpkg-query", "mock_query").replace("apt-get", "mock_apt")

    def simulate(version, missing="", running="yes", os="debian", fail=False):
        (root / "release").write_text(f"ID={os}\nVERSION_ID={version}\n")
        result = subprocess.run(
            ["/bin/sh", "-s", "--", "x86_64"],
            input=f"running={running}\nmissing_tools='{missing}'\n" + script,
            text=True,
            capture_output=True,
        )
        assert bool(result.returncode) == fail, (result.stdout, result.stderr)
        return result.stdout

    for v in (10, 11, 12, 13, 14):
        out = simulate(v, "docker dockerd python3 curl", "no")
        assert (
            "install curl python3 docker.io" in out
            and "service enable --now docker" in out
            and "prepared" in out
        )
        assert ("buster.list" in out) == (v == 10)
        assert ("docker-cli" in out) == (v >= 13)
        assert "apt " not in simulate(v)
    assert "docker.io" not in simulate(10, "curl")
    assert "apt " not in simulate(12, "", "no")
    assert "apt " not in simulate(9, fail=True)
    assert "apt " not in simulate(22, os="ubuntu", fail=True)
    (root / "site/server").mkdir(parents=True)
    assert "apt " not in simulate(12, "curl", fail=True)
print("Debian versions, missing packages, existing Docker and host checks OK")
