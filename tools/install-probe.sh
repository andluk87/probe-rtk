#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
host=${1:?Укажите root@IP_ПРОБНИКА}
url=${2:?Укажите https://ИМЯ_ЦЕНТРА:8080}
[[ $host != -* && $url == https://* ]] || exit 1
cert=server/data/cert.pem
test -s "$cert" || { echo "Нет $cert"; exit 1; }
image=iptv-monitor-probe:latest
dir=/opt/iptv-monitor/probe
arch=$(docker image inspect -f '{{.Architecture}}' "$image")
case "$arch" in
  amd64) machine=x86_64 ;;
  arm64) machine=aarch64 ;;
  *) echo "Проверьте архитектуру образа"; exit 1 ;;
esac
ssh "$host" "test \$(uname -m) = $machine" || { echo "Проверьте SSH и архитектуру машины ($machine)"; exit 1; }
ssh "$host" 'set -eu
test "$(id -u)" = 0
for cmd in docker curl gzip bash; do command -v "$cmd" >/dev/null; done
docker info >/dev/null
if test -e /opt/iptv-monitor/server || test -e /opt/iptv-monitor/probe/data/token.txt || docker inspect iptv-monitor-probe >/dev/null 2>&1 || docker inspect iptv-site-probe-1 >/dev/null 2>&1; then
  echo "Обнаружена существующая установка. Проверьте адрес хоста."
  exit 1
fi
install -d -m 700 /opt/iptv-monitor/probe/data'
scp "$cert" "$host:$dir/data/cert.pem"
printf -v target '%q' "$url"
ssh "$host" "curl -sS --connect-timeout 8 --max-time 15 --cacert $dir/data/cert.pem -o /dev/null $target"
id=$(docker image inspect -f '{{.Id}}' "$image")
if ! ssh "$host" "docker image inspect '$id' >/dev/null 2>&1"; then
  echo "Передача сжатого образа"
  docker save "$image" | gzip -1 | ssh "$host" 'gzip -dc | docker load'
fi
ssh -t "$host" "bash -c 'set -eu
cd $dir
umask 077
read -rsp \"Токен нового пробника: \" token
echo
[[ \$token =~ [^[:space:]] ]] || exit 1
echo \"\$token\" > data/token.txt
unset token
docker run -d --name iptv-monitor-probe --restart unless-stopped --network host \
  --cap-drop ALL --security-opt no-new-privileges:true \
  -v $dir/data:/app/data -e PROBE_TOKEN_FILE=/app/data/token.txt \
  -e SERVER_URL=\"\$1\" $id
for i in {1..20}; do
  if docker logs iptv-monitor-probe 2>&1 | grep -q Connected; then echo Connected; exit 0; fi
  sleep 1
done
docker logs --tail 15 iptv-monitor-probe
exit 1' bash $target"
python3 tools/update-probe.py --add "$host"
