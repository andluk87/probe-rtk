# Установка удалённых пробников на Debian 10 и новее

Одна машина на пробник. Команды рассчитаны на Bash под root и обычный Docker Engine без Compose. Центр и площадка должны иметь одинаковую архитектуру (amd64 или arm64). С центра нужен SSH на площадку под root, с площадки — TCP 8080 до центра. Если вход root запрещён, используйте принятый у вас способ администрирования и [ручную установку](#ручная-установка). На пробнике нужен доступ к IPTV. Входящий порт 8080 на пробнике открывать не требуется.

## 1. На каждой новой площадке

При установке через tools/install-probe.sh достаточно рабочего SSH под root и базовой Debian 10 или новее с APT. Если пакетов не хватает, площадке нужен доступ к репозиториям. Установщик проверяет версию ОС и архитектуру, устанавливает недостающие программы, запускает Docker и проверяет образ до ввода токена. Работающий Docker сохраняется. На Debian 10 скрипт использует временный список архивных репозиториев и отдельные индексы APT. Системные источники пакетов остаются без изменений. Архивный Docker может оказаться слишком старым для образа.

Для автоматической установки узнайте имя интерфейса IPTV и перейдите к шагу 2. Команды ручной установки пакетов ниже нужны для самостоятельной подготовки площадки.

```bash
cat /etc/os-release
uname -m
ip -br -4 addr
ip route
docker version
command -v curl gzip python3
```

Если есть клиент и сервер Docker, curl, gzip и Python 3.7+, переходите к шагу 2. Существующий Docker переустанавливать не нужно. Python нужен для последующих обновлений по SSH.

### Debian 11, 12, 13 и более новые выпуски

На чистой системе с работающими репозиториями Debian выполните

```bash
apt-get update &&
apt-get install -y docker.io curl gzip ca-certificates python3 openssh-server &&
systemctl enable --now docker ssh &&
docker version
```

Если Docker уже установлен из другого источника, исключите docker.io из команды. При ошибках зеркал проверьте срок поддержки выпуска.

### Debian 10 Buster

Поддержка Buster завершена. Для новых установок предпочтителен поддерживаемый Debian. На машине с работающим Docker 20.10.10 можно сразу использовать шаг 2 при наличии утилит из шага 1.

Если штатные зеркала возвращают 404, для установки недостающих утилит используйте архив только для этих команд. Основной sources.list останется прежним. Выполняйте в одном терминале.

```bash
printf '%s\n' 'deb [check-valid-until=no] http://archive.debian.org/debian buster main' > /root/iptv-buster.list
opts=(-o Dir::Etc::sourcelist=/root/iptv-buster.list -o Dir::Etc::sourceparts=-)
apt-get "${opts[@]}" update &&
apt-get "${opts[@]}" install -y curl gzip ca-certificates python3 openssh-server &&
systemctl enable --now ssh
```

Если Docker отсутствует, для старого хоста доступен архивный пакет Debian. Он устарел и может быть несовместим с современными образами. Выполните в том же терминале

```bash
apt-get "${opts[@]}" install -y docker.io &&
systemctl enable --now docker &&
docker version
```

Если архив недоступен, подпись не проверяется или контейнер завершается с ошибками системных вызовов, обновите ОС и Docker. Не отключайте проверку подписей или seccomp.

## 2. Один раз на центральном сервере

```bash
cd /opt/iptv-monitor &&
git pull --ff-only origin main &&
docker build -t iptv-monitor-probe:latest ./probe
```

Нужен доступ к источникам пакетов для сборки. Центральный контейнер продолжит работу. Проверьте, что server/data/cert.pem соответствует адресу HTTPS центра.

## 3. Для каждой новой машины

1. В WebGUI центра войдите как admin, откройте «Пробники» и добавьте запись с уникальным именем и площадкой. Укажите интерфейс приёма IPTV из шага 1, например ens18. Сохраните выданный токен. У каждого пробника свой токен.
2. **На центральном сервере** выполните команды ниже. Укажите IPv4 центра из сертификата и IP новой площадки. При первом подключении проверьте отпечаток ключа SSH. При запросе токена вставьте токен этой записи. Символы не отображаются.

```bash
cd /opt/iptv-monitor
read -rp 'IP центра: ' center
read -rp 'IP нового пробника: ' site
bash tools/install-probe.sh "root@$site" "https://$center:8080"
```

Скрипт проверяет архитектуру и HTTPS, копирует только публичный сертификат, передаёт сжатый образ при отсутствии нужной версии, создаёт data/token.txt и запускает iptv-monitor-probe с автозапуском. При наличии установки останавливается. Не запускайте local.sh на площадке.

3. Дождитесь Connected. В WebGUI проверьте ONLINE, назначьте или импортируйте каналы для нового пробника. Откройте канал и нажмите «Запросить кадр и данные». Для следующей машины повторите шаги 1 и 3.

## Ручная установка

Если нет прямого SSH под root, на центре выполните после шага 2

```bash
cd /opt/iptv-monitor
docker save iptv-monitor-probe:latest | gzip -1 > probe.tar.gz
```

Передайте probe.tar.gz и server/data/cert.pem по доверенному каналу на новую машину в /root. Закрытый ключ и базу не копируйте. Создайте запись в WebGUI, как в шаге 3. Только на новой площадке под root выполните

```bash
(
set -euo pipefail
umask 077
dir=/opt/iptv-monitor/probe
test ! -e /opt/iptv-monitor/server
test ! -e "$dir/data/token.txt"
install -d -m 700 "$dir/data"
install -m 600 /root/cert.pem "$dir/data/cert.pem"
read -rp 'IP центра: ' center
curl -sS --max-time 15 --cacert "$dir/data/cert.pem" "https://$center:8080/" -o /dev/null
gzip -dc /root/probe.tar.gz | docker load
read -rsp 'Токен нового пробника: ' token
echo
test -n "$token"
printf '%s\n' "$token" > "$dir/data/token.txt"
unset token
docker run -d --name iptv-monitor-probe --restart unless-stopped --network host \
  --cap-drop ALL --security-opt no-new-privileges:true \
  -v "$dir/data:/app/data" -e PROBE_TOKEN_FILE=/app/data/token.txt \
  -e SERVER_URL="https://$center:8080" iptv-monitor-probe:latest
)
```

## Проверка и восстановление на площадке

```bash
docker ps -a --filter name=iptv-monitor-probe
docker logs --tail 30 iptv-monitor-probe
```

* При ошибке сертификата проверьте время, адрес центра и актуальность cert.pem.
* При ONLINE без сигнала проверьте интерфейс канала, VLAN, IGMP и доступность потока.
* При 401 или отсутствии token.txt у созданного контейнера получите «Новый токен» **только для этой площадки** и выполните на ней

```bash
(
set -e
cd /opt/iptv-monitor/probe/data
umask 077
read -rsp 'Новый токен: ' token
echo
test -n "$token"
printf '%s\n' "$token" > token.txt
docker restart iptv-monitor-probe
)
docker logs --since 30s iptv-monitor-probe
```

## Обновление по медленному каналу

На центре выполняйте для выбранной площадки. Передаются только изменения модулей Python. При смене зависимостей требуется новая сборка и пересоздание контейнера с сохранением data. [Подробнее об обновлении и откате](../README.md#обновление-пробника-по-медленному-каналу).

```bash
cd /opt/iptv-monitor &&
git pull --ff-only origin main &&
read -rp 'IP пробника: ' site &&
python3 tools/update-probe.py "root@$site" --check &&
python3 tools/update-probe.py "root@$site"
```

## Обновление всех пробников одной командой

На центре один раз добавьте каждую ранее установленную площадку в список SSH. Замените адреса в примере. Для контейнера с другим именем используйте --container.

```bash
cd /opt/iptv-monitor
git pull --ff-only origin main
python3 tools/update-probe.py --add root@192.0.2.10
python3 tools/update-probe.py --add operator@192.0.2.11 --container iptv-site-probe-1
cat state/probes.ssh
```

Новая версия tools/install-probe.sh добавляет площадку после Connected. При ручной установке используйте --add. Удалить площадку из рассылки можно удалением её строки из state/probes.ssh. Список хранится только на центре, отдельно от WebGUI. Используйте доверенные SSH-адреса и алиасы. Для запуска без запросов паролей настройте вход по SSH-ключу и заранее проверьте ключи хостов.

Для проверки без установки на площадках выполните

```bash
/opt/iptv-monitor/update-probes.sh --check
```

Для установки выполните

```bash
/opt/iptv-monitor/update-probes.sh
```

Обе команды сначала обновляют локальный репозиторий из main. Для работы без доступа к GitHub используйте python3 /opt/iptv-monitor/tools/update-probe.py --all с текущей локальной версией. Пробники обрабатываются по очереди. При ошибке SSH или установки обработка продолжается. В конце выводится сводка, при наличии ошибок команда завершается с ненулевым кодом. После устранения ошибки повторите команду. Если файлы совпадают, контейнер не перезапускается. Размер пакетов относится к сжатому коду без служебного трафика SSH. Ограничения обновления модулей и порядок отката описаны выше.

## Обновление из WebGUI

После обновления контейнера центра установите службу на хосте под root. Пример рассчитан на Linux с systemd, путь /opt/iptv-monitor и стандартную установку центра с SQLite в server/data. Для SQLite WAL каталог должен находиться на локальной файловой системе. Нужны Python 3.7+, SSH и доступ Git к origin/main без запроса пароля.

```bash
cd /opt/iptv-monitor &&
install -m 644 tools/iptv-updater.service /etc/systemd/system/ &&
systemctl daemon-reload &&
systemctl enable --now iptv-updater
```

При изменении кода службы после git pull перезапустите её командой systemctl restart iptv-updater, когда очередь пуста. Не запускайте обновление через CLI одновременно с WebGUI.

Адреса берутся из state/probes.ssh. Для каждой площадки заранее проверьте ключ хоста SSH и вход без запроса пароля от root центра. У удалённого пользователя должны быть права на Docker. Для установки с root и существующим ключом на центре выполните

```bash
cd /opt/iptv-monitor &&
read -rp 'IP пробника: ' site &&
ssh-copy-id "root@$site" &&
ssh -o BatchMode=yes "root@$site" 'docker version && python3 --version' &&
python3 tools/update-probe.py --add "root@$site"
```

В WebGUI под администратором откройте «Пробники» и в каждой строке через «Настроить SSH» назначьте адрес и контейнер. Для выбора доступны только адреса из локального списка. Каждый адрес с контейнером можно назначить одному пробнику. Проверка токена до передачи файлов предотвращает обновление другого пробника при ошибке привязки. Официальный контейнер должен быть запущен с PROBE_TOKEN_FILE.

«Обновить» ставит в очередь один пробник. «Обновить все» включает привязанные площадки с действующими токенами, кроме уже занятых. Версия main фиксируется на всю группу. В таблице видны очередь, установка и последний результат. Хеш относится к версии Git, по которой сверяли модули. Отдельно проверяйте ONLINE. Подробный журнал доступен через journalctl -u iptv-updater -n 50 --no-pager. При изменении зависимостей используйте полную пересборку.
