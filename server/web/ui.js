const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const pages = ["Мультивьюер", "Пробники", "Каналы", "Настройки"];
const controls = [
  "search",
  "probe",
  "site",
  "issues",
  "status",
  "sort",
  "cols",
];
const options = (pairs, v) =>
  pairs
    .map(
      ([k, t]) =>
        '<option value="' +
        esc(k) +
        '" ' +
        (k == v ? "selected" : "") +
        ">" +
        esc(t) +
        "</option>",
    )
    .join("");
const clock = (t) => (t ? new Date(t * 1000).toLocaleTimeString("ru-RU") : "—");
const btn = (a, t, i = "", cls = "") =>
  '<button type="button" class="' +
  cls +
  '" data-action="' +
  a +
  '" data-id="' +
  esc(i) +
  '">' +
  t +
  "</button>";
const table = (head, rows) =>
  "<table><thead><tr>" +
  head.map((x) => "<th>" + x + "</th>").join("") +
  "</tr></thead><tbody>" +
  rows
    .map((r) => "<tr>" + r.map((x) => "<td>" + x + "</td>").join("") + "</tr>")
    .join("") +
  "</tbody></table>";
const field = (key, label, value = "", type = "text", extra = "") =>
  "<label>" +
  label +
  '<input name="' +
  key +
  '" type="' +
  type +
  '" value="' +
  esc(value) +
  '" ' +
  extra +
  "></label>";
const select = (key, label, values, v) =>
  "<label>" +
  label +
  '<select name="' +
  key +
  '">' +
  options(values, v) +
  "</select></label>";
let me,
  admin,
  page = 0,
  state,
  ws,
  debounce,
  toast,
  first = true,
  last = 0,
  probes = {};
function notify(x) {
  $("notice").textContent = x;
  clearTimeout(toast);
  toast = setTimeout(() => ($("notice").textContent = ""), 4500);
}
window.onunhandledrejection = (e) => notify(e.reason.message);
async function api(url, body, method = body ? "POST" : "GET") {
  let r = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json", "X-Monitor": "1" },
    body: JSON.stringify(body),
  });
  if (r.status === 401) {
    $("login").hidden = false;
    $("app").hidden = true;
    throw Error("Требуется вход");
  }
  let out = await r.json();
  if (!r.ok)
    throw Error(
      typeof out.detail === "string" ? out.detail : "Проверьте значения полей",
    );
  return out;
}
$("login").onsubmit = async (e) => {
  e.preventDefault();
  await api("/login", Object.fromEntries(new FormData(e.target)));
  location.reload();
};
$("logout").onclick = async () => {
  await api("/logout", {});
  location.reload();
};
$("full").onclick = () =>
  document.fullscreenElement
    ? document.exitFullscreen()
    : document.documentElement.requestFullscreen();
$("cols").innerHTML = options(
  [2, 3, 4, 5, 6, 8, 10].map((n) => [n, "Сетка × " + n]),
  5,
);
function prefs() {
  clearTimeout(debounce);
  debounce = setTimeout(
    () =>
      api(
        "/api/prefs",
        Object.fromEntries(
          controls.map((k) => [k, k === "issues" ? $(k).checked : $(k).value]),
        ),
        "PUT",
      ),
    300,
  );
}
$("filters").oninput = () => {
  prefs();
  render();
};
function connect() {
  ws = new WebSocket("wss://" + location.host + "/wall");
  ws.onmessage = (e) => {
    state = JSON.parse(e.data);
    last = Date.now();
    $("connection").textContent = me.name + " · " + clock(last / 1000);
    probes = Object.fromEntries(state.probes.map((p) => [p.id, p]));
    for (let [k, opts] of [
      [
        "probe",
        [["", "Все пробники"], ...state.probes.map((p) => [p.id, p.name])],
      ],
      [
        "site",
        [
          ["", "Все площадки"],
          ...Array.from(new Set(state.probes.map((p) => p.site)), (s) => [
            s,
            s,
          ]),
        ],
      ],
    ]) {
      let key = JSON.stringify(opts);
      if ($(k).dataset.key !== key) {
        $(k).dataset.key = key;
        $(k).innerHTML = options(opts, $(k).value);
      }
    }
    if (first) {
      for (let k of controls)
        if (k in me.prefs) {
          if (k === "issues") $(k).checked = !!me.prefs[k];
          else if (
            k === "search" ||
            Array.from($(k).options).some((o) => o.value === me.prefs[k])
          )
            $(k).value = me.prefs[k];
        }
      first = false;
    }
    render();
  };
  ws.onclose = (e) => {
    if (e.code === 4003) {
      location.reload();
      return;
    }
    setTimeout(connect, 2500);
  };
}
setInterval(() => {
  if (state && Date.now() - last > 4500) {
    $("connection").textContent = "Нет связи с сервером";
    state.channels.forEach((c) => {
      if (c.enabled) {
        c.status = "UNKNOWN";
        c.rate = 0;
      }
    });
    state.probes.forEach((p) => (p.online = false));
    render();
  }
}, 1500);
async function init() {
  try {
    me = await api("/api/me");
  } catch {
    return;
  }
  admin = me.role === "Administrator";
  $("app").hidden = false;
  connect();
}
function badge(status) {
  return (
    '<span class="' +
    esc(status) +
    '" style="color:var(--c)"><i class="dot"></i> ' +
    esc(status) +
    "</span>"
  );
}
function render() {
  if (!state) return;
  let { channels, settings, probes: sites } = state;
  $("nav").innerHTML = pages
    .map((t, i) => btn("page", t, i, i === page ? "active" : ""))
    .join("");
  $("filters").hidden = page === 1 || page === 3;
  $("counts").hidden = page !== 0;
  $("cols").hidden = $("full").hidden = page !== 0;
  $("counts").innerHTML = [
    ["Каналы", channels.length],
    ...["ONLINE", "OFFLINE", "WARNING"].map((s) => [
      s,
      channels.filter((x) => x.status === s).length,
    ]),
    ["Пробники", sites.filter((x) => x.online).length + " / " + sites.length],
  ]
    .map(
      ([s, n]) =>
        '<div class="' +
        s +
        '"><i class="dot"></i><small>' +
        s +
        "</small><b>" +
        n +
        "</b></div>",
    )
    .join("");
  let rows = channels.filter(
    (c) =>
      (!$("probe").value || $("probe").value === c.probe) &&
      (!$("site").value || $("site").value === probes[c.probe].site) &&
      (!$("status").value || c.status === $("status").value) &&
      (!$("issues").checked ||
        ["WARNING", "OFFLINE", "UNKNOWN"].includes(c.status)) &&
      (c.name + " " + c.ip)
        .toLowerCase()
        .includes($("search").value.toLowerCase()),
  );
  let k = $("sort").value;
  rows.sort((a, b) =>
    k === "rate"
      ? b.rate - a.rate
      : String(a[k]).localeCompare(String(b[k]), "ru", { numeric: true }),
  );
  $("actions").innerHTML = "";
  let html = "";
  if (page !== 0) $("tiles").replaceChildren();
  if (page === 0) {
    $("tiles").style.setProperty("--cols", $("cols").value);
    let ids = new Set(rows.map((c) => "t" + c.id));
    for (let el of [...$("tiles").children]) if (!ids.has(el.id)) el.remove();
    rows.forEach((c, j) => {
      let el = $("t" + c.id);
      if (!el) {
        el = document.createElement("article");
        el.id = "t" + c.id;
      }
      if ($("tiles").children[j] !== el)
        $("tiles").insertBefore(el, $("tiles").children[j] || null);
      let key = JSON.stringify([
        c.name,
        c.status,
        c.shot,
        c.ip,
        c.port,
        probes[c.probe].name,
        c.error,
        c.protocol,
      ]);
      if (el.dataset.key !== key) {
        el.dataset.key = key;
        el.className = c.status;
        el.title = c.status + " " + c.error;
        el.innerHTML =
          "<figure>" +
          (c.status === "ONLINE"
            ? '<img loading="lazy" alt="Кадр" src="/api/frame/' +
              c.id +
              "?v=" +
              encodeURIComponent(c.shot) +
              '">'
            : c.status === "OFFLINE"
              ? "NO SIGNAL"
              : esc(c.status)) +
          "<time>" +
          clock(c.shot) +
          '</time></figure><div><i class="dot"></i><b>' +
          esc(c.name) +
          "</b><span></span></div><footer><small>" +
          esc(probes[c.probe].name) +
          "</small><small>" +
          c.protocol.toUpperCase() +
          " · " +
          c.ip +
          ":" +
          c.port +
          "</small></footer>";
      }
      el.querySelector("span").textContent =
        Number(c.rate).toFixed(2) + " Мбит/с";
    });
    if (!rows.length)
      html =
        '<div class="blank">' +
        (channels.length
          ? "Нет совпадений"
          : sites.length
            ? "Добавьте каналы во вкладке «Каналы»"
            : "Добавьте первый пробник во вкладке «Пробники»") +
        "</div>";
  } else if (page === 1) {
    if (admin)
      $("actions").innerHTML = btn("probe", "+ Пробник", "", "primary");
    html = table(
      [
        "Пробник / IP",
        "Площадка",
        "Статус",
        "Активны / все",
        "Мбит/с",
        "CPU / RAM",
        "Связь",
        "Версия / конфиг",
        "",
      ],
      sites.map((p) => {
        let list = channels.filter((c) => c.probe === p.id),
          s = p.stats || {};
        return [
          esc(p.name) + "<br><small>" + esc(p.ip) + "</small>",
          esc(p.site) + "<br><small>" + esc(p.iface) + "</small>",
          badge(p.online ? "ONLINE" : "OFFLINE") +
            (p.revoked ? " · отозван" : ""),
          btn(
            "list",
            list.filter((c) => c.rate > 0).length + " / " + list.length,
            p.id,
          ),
          list.reduce((v, c) => v + Number(c.rate), 0).toFixed(2),
          esc(s.cpu ?? "—") + "% / " + esc(s.ram ?? "—") + "%",
          clock(p.last),
          esc(s.version) + " · " + esc(p.ack ?? 0) + "/" + p.revision,
          admin
            ? btn("probe", "Правка", p.id) +
              btn("restart", "Перезапуск", p.id) +
              btn("rotate", "Новый токен", p.id) +
              btn("revoke", "Отозвать", p.id) +
              btn("delete", "Удалить", p.id)
            : "",
        ];
      }),
    );
  } else if (page === 2) {
    $("actions").innerHTML =
      (admin
        ? btn("channel", "+ Канал", "", "primary") +
          btn("import", "Импорт XSPF / M3U / CSV")
        : "") + '<a class="link" href="/api/export">↓ CSV</a>';
    html = table(
      [
        "Канал",
        "Пробник",
        "Адрес",
        "Источник / интерфейс",
        "Service ID",
        "Кадр, с",
        "Статус",
        "Мбит/с",
        "",
      ],
      rows.map((c) => [
        esc(c.name),
        esc(probes[c.probe].name),
        c.protocol + "://" + c.ip + ":" + c.port,
        esc(c.source || "—") + " / " + esc(c.iface || "—"),
        c.service || "—",
        c.interval || settings.interval,
        badge(c.status),
        Number(c.rate).toFixed(2),
        admin
          ? btn("channel", "Правка", c.id) +
            btn("copy", "Копия", c.id) +
            btn("toggle", c.enabled ? "Отключить" : "Включить", c.id) +
            btn("remove", "Удалить", c.id)
          : "",
      ]),
    );
  } else {
    html = table(
      ["Параметр", "Значение"],
      Object.entries(labels).map(([k, t]) => [t, settings[k]]),
    );
    if (admin)
      $("actions").innerHTML =
        btn("settings", "Параметры мониторинга", "", "primary") +
        btn("viewer", "Создать / изменить Viewer");
  }
  if ($("content").innerHTML !== html) $("content").innerHTML = html;
}
const labels = {
  width: "Ширина, px",
  height: "Высота, px",
  quality: "Качество JPEG, %",
  interval: "Интервал кадров, с",
  timeout: "Потеря сигнала, с",
  warning: "Срок актуальности кадра, с",
};
function modal(title, body, submit) {
  let f = $("edit");
  f.innerHTML =
    "<h2>" +
    title +
    "</h2>" +
    body +
    '<small class="wide" id="err"></small><div class="row">' +
    (submit ? '<button class="primary">Сохранить</button>' : "") +
    btn("close", "Закрыть") +
    "</div>";
  f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      let result = await submit(Object.fromEntries(new FormData(f)));
      $("dialog").close();
      if (result?.token) token(result.token);
      else if (result?.imported) notify("Добавлено каналов — " + result.imported);
      else notify("Сохранено");
    } catch (err) {
      $("err").textContent = err.message;
    }
  };
  $("dialog").showModal();
}
function token(t) {
  modal(
    "Токен показывается один раз",
    '<label class="wide">Сохраните в probe/data/token.txt<textarea readonly>' +
      esc(t) +
      "</textarea></label>",
  );
}
document.addEventListener("click", async (e) => {
  let { action: a, id: i } = e.target.dataset;
  if (!a) return;
  if (a === "close") return $("dialog").close();
  if (a === "page") {
    page = Number(i);
    return render();
  }
  if (a === "list") {
    page = 2;
    for (let k of ["search", "site", "status"]) $(k).value = "";
    $("issues").checked = false;
    $("probe").value = i;
    prefs();
    return render();
  }
  if (!admin) return;
  let p = probes[i] || {},
    c = state.channels.find((x) => x.id === i) || {},
    choices = state.probes.map((x) => [x.id, x.name + " · " + x.site]);
  if (a === "probe")
    modal(
      "Пробник",
      field("name", "Название", p.name, "text", "required") +
        field("site", "Площадка", p.site, "text", "required") +
        field("iface", "Интерфейс", p.iface, "text", 'list="interfaces"') +
        '<datalist id="interfaces">' +
        options((p.stats?.interfaces || []).map((x) => [x, x])) +
        "</datalist>",
      (b) => api("/api/probes" + (i ? "/" + i : ""), b, i ? "PUT" : "POST"),
    );
  if (
    ["restart", "rotate", "revoke", "delete"].includes(a) &&
    confirm(
      e.target.textContent +
        " · " +
        p.name +
        (a === "delete" ? " и все каналы" : "") +
        "?",
    )
  ) {
    let r = await api("/api/probes/" + i + "/" + a, {});
    if (r.token) token(r.token);
  }
  if (a === "remove" && confirm("Удалить " + c.name + "?"))
    await api("/api/channels/" + i, null, "DELETE");
  if (a === "toggle")
    await api("/api/channels", [{ ...c, enabled: !c.enabled }]);
  if (["copy", "channel"].includes(a)) {
    if (!choices.length) return notify("Сначала добавьте пробник");
    modal(
      "Канал",
      field("name", "Название", c.name, "text", "required") +
        select("probe", "Пробник", choices, c.probe || $("probe").value) +
        select(
          "protocol",
          "Протокол",
          [
            ["udp", "UDP"],
            ["rtp", "RTP"],
          ],
          c.protocol,
        ) +
        field("ip", "IPv4", c.ip, "text", "required") +
        field(
          "port",
          "Порт",
          c.port || 1234,
          "number",
          'min="1" max="65535" required',
        ) +
        field("source", "Источник IPv4", c.source) +
        field("iface", "Интерфейс", c.iface) +
        field("service", "Service ID", c.service, "number") +
        field(
          "interval",
          "Интервал кадров, с",
          c.interval,
          "number",
          'min="1"',
        ) +
        '<label><input type="checkbox" name="enabled" ' +
        (c.enabled !== false ? "checked" : "") +
        "> Включён</label>",
      (b) =>
        api("/api/channels", [
          {
            ...b,
            id: a === "copy" ? "" : i,
            source: b.source || null,
            interval: b.interval || null,
            service: b.service || null,
            enabled: !!b.enabled,
          },
        ]),
    );
  }
  if (a === "settings")
    modal(
      "Мониторинг",
      Object.entries(labels)
        .map(([k, t]) => field(k, t, state.settings[k], "number", "required"))
        .join(""),
      (b) => api("/api/settings", b, "PUT"),
    );
  if (a === "viewer")
    modal(
      "Viewer",
      field("name", "Логин", "", "text", "required") +
        field(
          "password",
          "Пароль (1–256 символов)",
          "",
          "password",
          'required minlength="1" maxlength="256"',
        ),
      (b) => api("/api/viewer", b),
    );
  if (a === "import")
    modal(
      "Массовое добавление",
      select(
        "probe",
        "Назначить пробнику",
        [["", "Из CSV"], ...choices],
        $("probe").value,
      ) +
        '<label>Файл<input type="file" id="file" accept=".xspf,.m3u,.m3u8,.csv,.txt"></label><label class="wide">Или вставьте XSPF, M3U, список URL либо CSV<textarea name="text" rows="8" placeholder="name,protocol,ip,port"></textarea></label>',
      async (b) => {
        let f = $("file").files[0];
        const ids = await api("/api/import", {
          probe: b.probe,
          text: f ? await f.text() : b.text,
        });
        return { imported: ids.length };
      },
    );
});
init();
