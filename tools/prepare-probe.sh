#!/bin/sh
# Sent over SSH to a fresh probe. Use POSIX sh until Bash is installed.
set -eu
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
fail() { echo "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }
installed() { [ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" = "install ok installed" ]; }

[ "$(id -u)" = 0 ] || fail "Нужен вход под root"
[ -r /etc/os-release ] || fail "Нет /etc/os-release. Требуется Debian 10 или новее"
. /etc/os-release
[ "${ID:-}" = debian ] || fail "Обнаружена ОС ${PRETTY_NAME:-неизвестно}. Требуется Debian 10 или новее"
major=${VERSION_ID:-}
major=${major%%.*}
case "$major" in ''|*[!0-9]*) fail "Не удалось определить версию Debian";; esac
[ "$major" -ge 10 ] || fail "Debian $major не поддерживается. Требуется Debian 10 или новее"
echo "Обнаружен Debian $major, архитектура $(uname -m)"
[ "$(uname -m)" = "$1" ] || fail "Архитектура образа центра — $1. Соберите образ для $(uname -m)"
check_site() {
  if [ -e /opt/iptv-monitor/server ] || [ -e /opt/iptv-monitor/probe/data/token.txt ] ||
     docker container inspect iptv-monitor-probe >/dev/null 2>&1 ||
     docker container inspect iptv-site-probe-1 >/dev/null 2>&1; then
    fail "Обнаружена существующая установка. Проверьте адрес хоста."
  fi
}
check_site
missing=""
for cmd in curl gzip bash python3 grep; do
  has "$cmd" || missing="$missing $cmd"
done
has install || missing="$missing coreutils"
has ip || missing="$missing iproute2"
installed ca-certificates || missing="$missing ca-certificates"
if ! has docker || ! docker info >/dev/null 2>&1; then
  if ! has dockerd; then
    if installed docker-ce-cli; then
      missing="$missing docker-ce"
    else
      missing="$missing docker.io"
    fi
  fi
  if ! has docker; then
    if installed docker-ce; then
      missing="$missing docker-ce-cli"
    elif [ "$major" -ge 13 ]; then
      missing="$missing docker-cli"
    fi
  fi
fi

if [ -n "$missing" ]; then
  echo "Установка пакетов на пробнике:$missing"
  export DEBIAN_FRONTEND=noninteractive
  has apt-get || fail "Не найден apt-get"
  install_missing() {
    apt-get "$@" update </dev/null &&
      apt-get "$@" -y --no-remove install $missing </dev/null
  }
  if [ "$major" = 10 ]; then
    echo "Debian 10 Buster. Использую временный список архивных репозиториев Debian"
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    chmod 755 "$tmp"
    printf '%s\n' 'deb [check-valid-until=no] http://archive.debian.org/debian buster main' \
      'deb [check-valid-until=no] http://archive.debian.org/debian-security buster/updates main' >"$tmp/buster.list"
    mkdir -p "$tmp/lists/partial"
    install_missing -o "Dir::Etc::sourcelist=$tmp/buster.list" -o Dir::Etc::sourceparts=- \
      -o "Dir::State::lists=$tmp/lists" || fail "Ошибка APT. Проверьте доступ к archive.debian.org и подписи архива"
  else
    install_missing || fail "Ошибка APT. Проверьте доступ к репозиториям Debian $major"
  fi
else
  echo "Все необходимые программы уже установлены"
fi
for cmd in docker curl gzip bash python3 grep install ip; do
  has "$cmd" || fail "Не найдена команда $cmd после установки"
done
python3 -c 'import sys; sys.exit(sys.version_info < (3,7))' || fail "Для обновлений нужен Python 3.7 или новее"
if ! docker info >/dev/null 2>&1; then
  echo "Запуск Docker"
  if [ -d /run/systemd/system ]; then
    systemctl enable --now docker </dev/null || fail "Не удалось запустить Docker. Проверьте journalctl -u docker"
  else
    service docker start </dev/null || fail "Не удалось запустить Docker"
  fi
fi
docker info >/dev/null || fail "Docker недоступен"
check_site
docker --version
install -d -m 700 /opt/iptv-monitor/probe/data
