#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
host=${1:?Укажите root@IP_ПРОБНИКА}
url=${2:?Укажите https://ИМЯ_ЦЕНТРА:8080}
[[ $host != -* && $url == https://* ]] || { echo "Проверьте адрес SSH и URL центра https://..." >&2; exit 1; }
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
tmp=$(mktemp -d)
sock=$tmp/ssh
cleanup() {
  ssh -S "$sock" -O exit "$host" >/dev/null 2>&1 || true
  rm -f "$sock"
  rmdir "$tmp"
}
trap cleanup EXIT
echo "Подключение к $host"
ssh -oServerAliveInterval=20 -oServerAliveCountMax=3 -M -S "$sock" -o ControlPersist=no -fNT "$host"
remote() { ssh -S "$sock" "$@"; }
echo "Проверка прав, архитектуры и программ на $host"
remote "$host" "sh -s -- $machine" < tools/prepare-probe.sh
echo "Передача сертификата и проверка HTTPS"
scp -o "ControlPath=$sock" "$cert" "$host:$dir/data/cert.pem"
printf -v target '%q' "$url"
remote "$host" "curl -sS --connect-timeout 8 --max-time 15 --cacert $dir/data/cert.pem -o /dev/null $target"
id=$(docker image inspect -f '{{.Id}}' "$image")
if ! remote "$host" "docker image inspect '$id' >/dev/null 2>&1"; then
  echo "Передача сжатого образа"
  python3 tools/image_transfer.py "$id" ssh -T -S "$sock" -oControlMaster=auto -oControlPersist=90 -oConnectTimeout=12 -oServerAliveInterval=20 -oServerAliveCountMax=3 "$host"
fi
echo "Проверка запуска образа пробника"
remote "$host" "docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges:true $id python -c 'import agent, threading; threading.Thread().start()'" ||
  { echo "Образ не запускается. Проверьте версию Docker и libseccomp на пробнике." >&2; exit 1; }
remote -t "$host" "bash -c 'set -eu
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
