#!/usr/bin/env bash
# Run on the central server, after rebuilding the server container.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $EUID == 0 ]] || { echo "Запустите под root"; exit 1; }
[[ $PWD == /opt/iptv-monitor ]] || { echo "Служба рассчитана на /opt/iptv-monitor"; exit 1; }
grep -Eq '^SERVER_HOST=[a-zA-Z0-9.-]+' server/.env || { echo "Задайте SERVER_HOST в server/.env"; exit 1; }
if ! command -v sshpass >/dev/null; then
  apt-get update
  apt-get -y --no-remove install sshpass
fi
for cmd in ssh ssh-keygen python3 git docker gzip systemctl; do
  command -v "$cmd" >/dev/null || { echo "На центре отсутствует $cmd"; exit 1; }
done
install -d -m 700 state state/ssh state/buildx
install -m 644 tools/iptv-updater.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable iptv-updater
systemctl restart iptv-updater
for i in {1..25}; do
  if systemctl is-active --quiet iptv-updater && python3 - <<'PY'
import socket
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(1)
    try:
        s.connect("server/data/install.sock")
        s.sendall(b'{"ping":true}\n')
        assert s.recv(16) == b"ready"
    except (OSError, AssertionError):
        raise SystemExit(1)
PY
  then
    echo "Служба готова. Откройте раздел «Пробники» в WebGUI."
    exit 0
  fi
  sleep 1
done
journalctl -u iptv-updater -n 15 --no-pager
exit 1
