const $ = (id) => document.getElementById(id);
const esc = (x) =>
  String(x ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const pages = [
  "Мультивьюер",
  "Пробники",
  "Каналы",
  "Настройки",
  "Запуск пробника",
];
const controls = [
  "search",
  "probe",
  "site",
  "issues",
  "status",
  "sort",
  "cols",
  "layout",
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
        {
          tableSort,
          ...Object.fromEntries(
            controls.map((k) => [
              k,
              k === "issues" ? $(k).checked : $(k).value,
            ]),
          ),
        },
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
      const saved = me.prefs.tableSort;
      if (
        saved &&
        Object.hasOwn(sortValues, saved.key) &&
        (admin || saved.key !== "action")
      ) {
        tableSort = { key: saved.key, descending: saved.descending === true };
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
  render();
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
const routes = ["wall", "probes", "channels", "settings", "probe-setup"];
$("guideOrigin").textContent = location.origin;
for (const block of $("guide").querySelectorAll("pre")) {
  const button = document.createElement("button");
  button.textContent = "Скопировать команды";
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(block.textContent);
      notify("Команды скопированы");
    } catch {
      window.getSelection().selectAllChildren(block);
      notify("Команды выделены. Скопируйте их вручную");
    }
  };
  block.after(button);
}
const channelUrl = (channel) => "#/channels/" + channel.slug;
$("pollMode").onchange = () => render();
const pollLabel = () => $("pollMode").selectedOptions[0].textContent;
function pollState(c) {
  const p = probes[c.probe];
  if (!c.enabled) return "Мониторинг отключён";
  if (!p.online) return "Пробник отключён";
  if (!p.stats?.on_demand) return "Нужно обновить пробник";
  if ($("pollMode").value !== "all" && !p.stats?.selective)
    return "Обновите пробник до версии 1.3";
  if (c.active) return "Идёт опрос";
  if (c.queued) return "В очереди";
  return "";
}
const stamp = (t) => (t ? new Date(t * 1000).toLocaleString("ru-RU") : "—");
function detail(path) {
  const box = $("detail");
  const c = state.channels.find((x) => x.slug === path || x.id === path);
  if (!c) {
    delete box.dataset.id;
    box.innerHTML =
      '<a class="link" href="#/channels">Все каналы</a><p>Канал не найден</p>';
    return;
  }
  const id = c.id;
  if (location.hash !== channelUrl(c))
    history.replaceState(null, "", channelUrl(c));
  const p = probes[c.probe];
  document.title = c.name + " · IPTV Monitor";
  if (box.dataset.id !== id) {
    box.dataset.id = id;
    box.innerHTML =
      '<a href="#/channels">Каналы</a> / <small id="crumb"></small><h1 id="channelName"></h1><div class="split"><div><figure id="preview"></figure><div class="row"><button id="refresh" class="primary" data-action="refresh" data-id="' +
      id +
      '">Запросить кадр и данные</button><button data-action="copy-link">Копировать ссылку</button><span id="feedback" aria-live="polite"></span></div></div><dl id="facts"></dl></div>';
  }
  $("channelName").textContent = c.name;
  $("crumb").textContent = p.site + " · " + p.name;
  const preview = $("preview");
  const key = JSON.stringify([c.status, c.shot]);
  if (preview.dataset.key !== key) {
    preview.className = c.status;
    preview.dataset.key = key;
    preview.innerHTML =
      (c.shot
        ? '<img alt="Последний кадр" src="/api/frame/' +
          id +
          "?v=" +
          encodeURIComponent(c.shot) +
          '">'
        : c.status === "OFFLINE"
          ? "NO SIGNAL"
          : esc(c.status)) +
      "<time>" +
      stamp(c.shot) +
      "</time>";
  }
  const reason = pollState(c);
  $("refresh").textContent =
    $("pollMode").value === "all"
      ? "Запросить кадр и данные"
      : "Обновить " + pollLabel().toLowerCase();
  $("refresh").hidden = !admin;
  $("refresh").disabled = !!reason;
  $("feedback").textContent = reason || c.error || "";
  const facts = [
    ["Статус", badge(c.status)],
    [
      "Битрейт",
      c.rate_time && p.online ? Number(c.rate).toFixed(2) + " Мбит/с" : "—",
    ],
    ["Проверка статуса", stamp(c.status_time)],
    ["Замер битрейта", stamp(c.rate_time)],
    ["Последний опрос", stamp(c.measured)],
    ["Кадр", stamp(c.shot)],
    ["Следующий опрос", stamp(c.next_poll)],
    ["Интервал", (c.interval || state.settings.interval) + " с"],
    ["Площадка", esc(p.site)],
    ["Пробник", esc(p.name)],
    ["Адрес", esc(c.protocol + "://" + c.ip + ":" + c.port)],
    ["Источник", esc(c.source || "Любой")],
    ["Интерфейс", esc(c.iface || p.iface || "Авто")],
    ["Service ID", c.service || "Авто"],
  ];
  $("facts").innerHTML = facts
    .map(([k, v]) => "<dt>" + k + "</dt><dd>" + v + "</dd>")
    .join("");
}
function duration(seconds) {
  const t = Math.max(0, seconds);
  return [Math.floor(t / 3600), Math.floor(t / 60) % 60, t % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
}
const collator = new Intl.Collator("ru", {
  numeric: true,
  sensitivity: "base",
});
let tableSort = { key: "name", descending: false };
// Absolute timestamps keep the order stable as both timers tick.
const sortValues = {
  frame: (c) => Number(!!c.shot),
  name: (c) => c.name,
  ip: (c) => c.ip + ":" + c.port,
  probe: (c) => probes[c.probe].name,
  site: (c) => probes[c.probe].site,
  status: (c) => c.status,
  rate: (c) => (c.rate_time ? Number(c.rate) : null),
  age: (c) => (c.last_frame == null ? null : -c.last_frame),
  remaining: (c) => (probes[c.probe].online ? c.next_poll : null),
  last_frame: (c) => c.last_frame,
  action: (c) => Number(!!pollState(c)),
};
const headers = $("monitorTable").querySelectorAll("th button[data-sort]");
for (const button of headers)
  button.onclick = () => {
    const key = button.dataset.sort;
    tableSort = {
      key,
      descending: key === tableSort.key && !tableSort.descending,
    };
    $("monitorTable").scrollTop = 0;
    prefs();
    render();
  };
function sortTable(rows) {
  const { key, descending } = tableSort;
  for (const button of headers) {
    const th = button.parentElement;
    if (button.dataset.sort === key)
      th.setAttribute("aria-sort", descending ? "descending" : "ascending");
    else th.removeAttribute("aria-sort");
  }
  const value = sortValues[key];
  rows.sort((a, b) => {
    const x = value(a),
      y = value(b);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    const cmp = typeof x === "number" ? x - y : collator.compare(x, y);
    return descending ? -cmp : cmp;
  });
}
const zoom = $("frameZoom");
$("monitorRows").addEventListener("pointerover", (e) => {
  if (e.target.tagName !== "IMG" || e.pointerType === "touch") return;
  const r = e.target.getBoundingClientRect();
  zoom.src = e.target.src;
  zoom.hidden = false;
  zoom.style.left =
    Math.min(r.right + 10, innerWidth - zoom.offsetWidth - 8) + "px";
  zoom.style.top =
    Math.max(
      4,
      Math.min(r.top, innerHeight - (zoom.offsetWidth * 9) / 16 - 12),
    ) + "px";
});
$("monitorRows").addEventListener("pointerout", () => (zoom.hidden = true));
$("monitorTable").addEventListener("scroll", () => (zoom.hidden = true));
window.addEventListener("scroll", () => (zoom.hidden = true));

function wallItem(c, tabular) {
  const link = channelUrl(c),
    p = probes[c.probe];
  const address = c.protocol.toUpperCase() + " · " + c.ip + ":" + c.port;
  const frame = c.shot
    ? '<img loading="lazy" alt="Кадр" src="/api/frame/' +
      c.id +
      "?v=" +
      encodeURIComponent(c.shot) +
      '">'
    : c.status === "OFFLINE"
      ? "NO SIGNAL"
      : esc(c.status);
  const button = admin
    ? '<button type="button" class="' +
      (tabular ? "row-refresh" : "tile-refresh") +
      '" data-action="refresh" data-id="' +
      c.id +
      '" aria-label="Обновить канал — ' +
      esc(c.name) +
      '">' +
      (tabular ? "↻ Обновить" : "↻") +
      "</button>"
    : "";
  if (tabular)
    return (
      '<td><a aria-label="Кадр — ' +
      esc(c.name) +
      '" href="' +
      link +
      '"><figure>' +
      (c.shot ? frame : "") +
      "</figure></a></td>" +
      '<td><a href="' +
      link +
      '"><b>' +
      esc(c.name) +
      "</b></a></td><td>" +
      esc(address) +
      "</td>" +
      "<td>" +
      esc(p.name) +
      "</td><td>" +
      esc(p.site) +
      "</td>" +
      "<td>" +
      badge(c.status) +
      '<span class="row-state" hidden></span></td><td class="rate"></td>' +
      '<td><time class="age"></time></td><td><time class="remaining"></time></td><td>' +
      clock(c.last_frame) +
      "</td>" +
      (admin ? "<td>" + button + "</td>" : "")
    );
  return (
    '<a class="open-channel" href="' +
    link +
    '" aria-label="' +
    esc(c.name) +
    '"></a><figure>' +
    frame +
    "<time>" +
    clock(c.shot) +
    '</time></figure><div><i class="dot"></i><b>' +
    esc(c.name) +
    '</b><span class="rate"></span></div>' +
    "<footer><small>" +
    esc(p.name) +
    "</small><small>" +
    esc(address) +
    "</small></footer>" +
    '<div class="timers"><small>Возраст кадра<time class="age"></time></small><small>До опроса<time class="remaining"></time></small></div>' +
    '<em class="poll-label" hidden></em>' +
    button
  );
}
function updateTimers(el, c, now) {
  const age = el.querySelector(".age"),
    remaining = el.querySelector(".remaining");
  age.textContent = c.last_frame
    ? duration(Math.floor(now - c.last_frame))
    : "—";
  age.title = stamp(c.last_frame);
  remaining.textContent =
    !c.next_poll || !probes[c.probe].online
      ? "—"
      : c.next_poll <= now
        ? c.active
          ? "Опрос"
          : "Ожидание"
        : duration(Math.ceil(c.next_poll - now));
  remaining.title = stamp(c.next_poll);
}
function progressBar(label, value, max = 100, error = false) {
  return (
    '<div class="job-meter' +
    (error ? " failed" : "") +
    '"><span>' +
    esc(label) +
    '</span><progress aria-label="' +
    esc(label) +
    '" max="' +
    max +
    '" value="' +
    value +
    '"></progress></div>'
  );
}
let queuePeak = 0;
function showJobLog(kind, subject) {
  const install = kind === "install";
  const name = install ? subject : probes[subject]?.name || subject;
  modal(
    (install ? "Журнал установки · " : "Журнал обновления · ") + esc(name),
    '<small class="wide" id="logInfo">Загрузка…</small><pre class="wide" id="jobLog" tabindex="0"></pre>' +
      '<div class="row"><label><input id="followLog" type="checkbox" checked> Автопрокрутка</label>' +
      '<button type="button" id="saveLog" disabled>Скачать .txt</button>' +
      (install ? btn("retry-install", "Повторить установку", subject) : "") +
      "</div>",
  );
  const box = $("jobLog"),
    info = $("logInfo"),
    follow = $("followLog");
  const retry = $("edit").querySelector('[data-action="retry-install"]');
  if (retry) retry.hidden = true;
  const save = $("saveLog");
  save.onclick = () => {
    const file = new Blob([box.textContent], {
      type: "text/plain;charset=utf-8",
    });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = kind + "-" + subject + ".txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  };
  let cursor = 0;
  async function poll() {
    if (!box.isConnected || !$("dialog").open) return;
    const job = install
      ? state.updates?.installs?.find((x) => x.ip === subject)
      : state.updates?.jobs?.[subject];
    if (retry) retry.hidden = job?.phase !== "error";
    try {
      const lines = await api(
        "/api/joblog/" +
          kind +
          "/" +
          encodeURIComponent(subject) +
          "?after=" +
          cursor,
      );
      for (const row of lines) {
        box.append(
          document.createTextNode(stamp(row.stamp) + "  " + row.line + "\n"),
        );
        cursor = row.seq;
      }
      if (lines.length && follow.checked) box.scrollTop = box.scrollHeight;
      if (lines.length === 500) {
        info.textContent =
          "Загрузка журнала · " + box.childNodes.length + " строк";
        save.disabled = true;
        return setTimeout(poll, 0);
      }
      save.disabled = !cursor;
      info.textContent =
        (job?.message || "Журнал") +
        " · " +
        (cursor
          ? "Строк в журнале — " + box.childNodes.length
          : "ожидание записей");
    } catch (error) {
      info.textContent = error.message;
    }
    if (box.isConnected && $("dialog").open) setTimeout(poll, 1000);
  }
  follow.onchange = () => {
    if (follow.checked) box.scrollTop = box.scrollHeight;
  };
  poll();
}
function jobSummary(updates) {
  const installs = updates.installs || [];
  let html = installs
    .map(
      (j) =>
        "<div>" +
        progressBar(
          j.ip + " · " + j.percent + "% · " + j.message,
          j.percent,
          100,
          j.phase === "error",
        ) +
        btn("install-log", "Журнал установки", j.ip) +
        (j.phase === "error"
          ? btn("retry-install", "Повторить установку", j.ip, "primary")
          : "") +
        "</div>",
    )
    .join("");
  const batches = new Map();
  for (const job of Object.values(updates.jobs || {})) {
    if (!job.batch) continue;
    if (!batches.has(job.batch)) batches.set(job.batch, []);
    batches.get(job.batch).push(job);
  }
  for (const batch of batches.values()) {
    const done = batch.filter(
      (j) => !["queued", "running"].includes(j.phase),
    ).length;
    const failed = batch.filter((j) => j.phase === "error").length;
    if (batch.length > 1 && done < batch.length)
      html += progressBar(
        "Обновление пробников · " +
          done +
          " из " +
          batch.length +
          " · ошибок " +
          failed,
        done,
        batch.length,
      );
  }
  return html;
}
function render() {
  const [route, ...parts] = location.hash.slice(2).split("/");
  const id = parts.join("/");
  page = Math.max(0, routes.indexOf(route));
  document.title = pages[page] + " · IPTV Monitor";
  if ($("nav").dataset.page !== String(page)) {
    $("nav").dataset.page = page;
    $("nav").innerHTML = pages
      .map(
        (t, i) =>
          '<a href="#/' +
          routes[i] +
          '" class="' +
          (page === i ? "active" : "") +
          '">' +
          t +
          "</a>",
      )
      .join("");
  }
  $("manualPoll").hidden = !admin || !state || ![0, 2].includes(page);
  $("guide").hidden = route !== "probe-setup";
  if (!$("guide").hidden) {
    $("overview").hidden = $("detail").hidden = zoom.hidden = true;
    return;
  }
  if (!state) return;
  let { channels, settings, probes: sites } = state;
  const opened = page === 2 && !!id;
  $("pollAll").hidden = opened;
  const waiting = channels.filter((c) => c.queued).length;
  queuePeak = Math.max(queuePeak, waiting);
  $("queueCount").innerHTML = opened
    ? ""
    : waiting
      ? progressBar("В очереди — " + waiting, queuePeak - waiting, queuePeak)
      : "Очередь пуста";
  if (!waiting) queuePeak = 0;
  $("jobs").hidden = page !== 1 || !admin;
  const tabular = $("layout").value === "table";
  const showTable = page === 0 && tabular;
  $("sort").hidden = showTable;
  if (!showTable) zoom.hidden = true;
  $("tiles").hidden = page !== 0 || tabular;
  if ($("tiles").hidden && $("tiles").childElementCount)
    $("tiles").replaceChildren();
  $("monitorTable").hidden = !showTable;
  if (!showTable && $("monitorRows").childElementCount)
    $("monitorRows").replaceChildren();
  $("refreshHeader").hidden = !admin;
  $("overview").hidden = opened;
  $("detail").hidden = !opened;
  if (opened) {
    return detail(id);
  }
  $("detail").replaceChildren();
  delete $("detail").dataset.id;
  $("filters").hidden = page === 1 || page === 3;
  $("counts").hidden = page !== 0;
  $("layout").hidden = $("full").hidden = page !== 0;
  $("cols").hidden = page !== 0 || tabular;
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
  if (showTable) sortTable(rows);
  else
    rows.sort((a, b) =>
      k === "rate"
        ? b.rate - a.rate
        : String(a[k]).localeCompare(String(b[k]), "ru", { numeric: true }),
    );
  $("actions").innerHTML = "";
  let html = "";

  $("polling").hidden = page !== 0;
  if (page === 0) {
    const active = channels.filter((c) => c.active && probes[c.probe].online);
    const activity = active.length
      ? active
          .map(
            (c) =>
              '<a href="' +
              channelUrl(c) +
              '">' +
              esc(probes[c.probe].name) +
              " · " +
              esc(c.name) +
              "</a>",
          )
          .join("")
      : "<small>Ожидание следующего опроса</small>";
    if ($("polling").dataset.list !== activity) {
      $("polling").dataset.list = activity;
      $("polling").innerHTML =
        (active.length ? "<strong>Сейчас опрашивается</strong>" : "") +
        activity;
    }
    $("tiles").style.setProperty("--cols", $("cols").value);
    const list = tabular ? $("monitorRows") : $("tiles");
    const now = state.now + (Date.now() - last) / 1000;
    $("monitorTable").hidden = !tabular || !rows.length;
    let ids = new Set(rows.map((c) => "t" + c.id));
    for (let el of [...list.children]) if (!ids.has(el.id)) el.remove();
    rows.forEach((c, j) => {
      let el = $("t" + c.id);
      if (!el) {
        el = document.createElement(tabular ? "tr" : "article");
        el.id = "t" + c.id;
      }
      if (list.children[j] !== el)
        list.insertBefore(el, list.children[j] || null);
      let key = JSON.stringify([
        c.name,
        c.slug,
        c.status,
        c.shot,
        c.last_frame,
        probes[c.probe].site,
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
        el.innerHTML = wallItem(c, tabular);
      }
      updateTimers(el, c, now);
      const reason = pollState(c);
      const polling = c.active && probes[c.probe].online;
      el.classList.toggle("polling", polling);
      const label = el.querySelector(".poll-label, .row-state");
      label.hidden = !polling && !c.queued;
      label.textContent = reason;
      const refresh = el.querySelector("[data-action=refresh]");
      if (refresh) {
        refresh.disabled = !!reason;
        refresh.title = reason || "Обновить — " + pollLabel();
      }
      el.querySelector(".rate").textContent =
        c.rate_time && probes[c.probe].online
          ? Number(c.rate).toFixed(2) + (tabular ? "" : " Мбит/с")
          : "—";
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
    const { ready, targets = [], jobs = {} } = state.updates || {};
    if (admin) $("jobs").innerHTML = jobSummary(state.updates || {});
    const busy = (job) => ["queued", "running"].includes(job?.phase);
    const eligible = (p) =>
      !p.revoked && targets.includes(jobs[p.id]?.target) && !busy(jobs[p.id]);
    const total = sites.filter(eligible).length;
    function deployment(p) {
      const job = jobs[p.id];
      const ip = job?.target.match(/^root@([0-9.]+) iptv-monitor-probe$/)?.[1];
      const missing = !targets.includes(job?.target);
      const status = p.revoked
        ? "Токен отозван"
        : missing
          ? "Нет привязки SSH"
          : job.message;
      const color =
        job?.phase === "error" ? "#ff8585" : busy(job) ? "var(--a)" : "inherit";
      return (
        '<span style="color:' +
        color +
        '">' +
        esc(status) +
        "</span>" +
        (job && job.phase !== "idle" && job.message !== "Установка"
          ? progressBar(
              job.phase === "running"
                ? "Выполняется"
                : job.phase === "queued"
                  ? "Ожидание"
                  : job.phase === "error"
                    ? "Ошибка"
                    : "Завершено",
              job.phase === "queued"
                ? 0
                : job.phase === "running"
                  ? job.message === "Проверка версии"
                    ? 1
                    : 2
                  : 3,
              3,
              job.phase === "error",
            )
          : "") +
        (job?.updated
          ? "<br><small>" +
            esc(new Date(job.updated * 1000).toLocaleString("ru-RU")) +
            "</small>"
          : "") +
        (job ? "<br><small>" + esc(job.target) + "</small>" : "") +
        (busy(job) ? "" : "<br>" + btn("bind-update", "Настроить SSH", p.id)) +
        (ready && eligible(p) ? btn("deploy", "Обновить", p.id) : "") +
        "<br>" +
        btn("update-log", "Журнал обновления", p.id) +
        (ip ? btn("install-log", "Журнал установки", ip) : "")
      );
    }
    $("actions").innerHTML =
      (admin
        ? btn("install-probe", "Установить пробник", "", "primary") +
          btn("probe", "+ Пробник вручную") +
          (!ready
            ? '<a href="#/probe-setup">Служба обновлений недоступна</a>'
            : total
              ? btn("deploy", "Обновить все (" + total + ")", "all")
              : "<small>Нет свободных пробников с привязкой SSH</small>")
        : "") +
      '<a class="link" href="#/probe-setup">Инструкция по запуску</a>';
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
        ...(admin ? ["Обновление"] : []),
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
          ...(admin ? [deployment(p)] : []),
          admin
            ? btn("playlist-url", "Загрузить по ссылке", p.id) +
              btn("playlist-clear", "Очистить плейлист", p.id) +
              btn("probe", "Правка", p.id) +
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
          btn("import", "Импорт XSPF / M3U / CSV") +
          btn("playlist-url", "Загрузить по ссылке") +
          ($("probe").value
            ? btn("playlist-clear", "Очистить плейлист", $("probe").value)
            : "")
        : "") + '<a class="link" href="/api/export">↓ CSV</a>';
    html = table(
      [
        "Канал",
        "Пробник",
        "Адрес",
        "Источник / интерфейс",
        "Service ID",
        "Опрос, с",
        "Статус",
        "Мбит/с",
        "",
      ],
      rows.map((c) => [
        '<a href="' + channelUrl(c) + '">' + esc(c.name) + "</a>",
        esc(probes[c.probe].name),
        c.protocol + "://" + c.ip + ":" + c.port,
        esc(c.source || "—") + " / " + esc(c.iface || "—"),
        c.service || "—",
        c.interval || settings.interval,
        badge(c.status),
        c.rate_time && probes[c.probe].online ? Number(c.rate).toFixed(2) : "—",
        admin
          ? (pollState(c)
              ? "<small>" + esc(pollState(c)) + "</small> "
              : btn("refresh", "Обновить", c.id)) +
            btn("channel", "Правка", c.id) +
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
  interval: "Интервал опроса, с",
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
  const handler = (f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      let result = await submit(Object.fromEntries(new FormData(f)));
      if (result?.keepOpen || f.onsubmit !== handler) return;
      $("dialog").close();
      if (result?.started) notify("Установка запущена");
      else if (result?.token) token(result.token);
      else if (result?.imported)
        notify("Добавлено каналов — " + result.imported);
      else notify("Сохранено");
    } catch (err) {
      if (f.onsubmit === handler) $("err").textContent = err.message;
    }
  });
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
  if (a === "copy-link") {
    await navigator.clipboard.writeText(location.href);
    return notify("Ссылка скопирована");
  }
  if (a === "refresh" && admin) {
    const mode = $("pollMode").value;
    if (
      i === "all" &&
      !confirm(
        "Запросить «" +
          pollLabel() +
          "» для всех включённых каналов на всех подключённых пробниках? Фильтры не учитываются.",
      )
    )
      return;
    e.target.disabled = true;
    try {
      const result = await api(
        "/api/channels/" + i + "/refresh?mode=" + mode,
        {},
      );
      if (i === "all") {
        const skipped = Object.entries(result.skipped).map(
          ([reason, n]) => reason + " — " + n,
        );
        notify(
          ["Добавлено в очередь — " + result.count, ...skipped].join(". "),
        );
      } else notify("Запрос отправлен");
    } catch (error) {
      notify(error.message);
    } finally {
      e.target.disabled = false;
    }
    return;
  }
  if (a === "list") {
    location.hash = "/channels";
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
  if (a === "install-log" || a === "update-log")
    return showJobLog(a === "install-log" ? "install" : "update", i);
  if (a === "install-probe" || a === "retry-install") {
    const retry = a === "retry-install";
    if ($("dialog").open) $("dialog").close();
    modal(
      retry ? "Повторить установку" : "Установить пробник",
      (retry
        ? '<p class="wide">Введите пароль root повторно. Для зарегистрированного пробника служба проверит токен и каталог данных перед перезапуском контейнера.</p>'
        : '<p class="wide">Новая машина с Debian 10 или новее. Первый ключ хоста SSH принимается автоматически. Проверьте IP перед запуском. На пробнике будет настроен вход по ключу центра.</p>') +
        field(
          "ip",
          "IPv4 пробника",
          retry ? i : "",
          "text",
          (retry ? "readonly " : "") +
            'required autocomplete="off" placeholder="192.168.1.10"',
        ) +
        field(
          "password",
          "Пароль root",
          "",
          "password",
          'required autocomplete="off" maxlength="512"',
        ),
      async (b) => {
        const button = $("edit").querySelector("button.primary");
        button.disabled = true;
        try {
          return await api("/api/install", { ...b, retry });
        } finally {
          button.disabled = false;
        }
      },
    );
    $("edit").querySelector("button.primary").textContent = retry
      ? "Повторить"
      : "Установить";
    $("dialog").addEventListener(
      "close",
      () => {
        const input = $("edit").querySelector("input[type=password]");
        if (input) input.value = "";
      },
      { once: true },
    );
    return;
  }
  if (a === "deploy") {
    const label =
      i === "all" ? "все доступные пробники с привязкой SSH" : p.name;
    if (
      !confirm(
        "Обновить " +
          label +
          " из GitHub main? При изменениях пробник перезапустится.",
      )
    )
      return;
    try {
      const result = await api("/api/updates/" + i, {});
      notify("Добавлено в очередь — " + result.count);
    } catch (error) {
      notify(error.message);
    }
    return;
  }
  if (a === "bind-update") {
    const { targets = [], jobs = {} } = state.updates || {};
    const available = targets.filter(
      (t) => !Object.entries(jobs).some(([k, j]) => k !== i && j.target === t),
    );
    return modal(
      "SSH · " + esc(p.name),
      '<p class="wide">Выберите адрес и контейнер из state/probes.ssh на центральном сервере. Требуется вход по ключу.</p>' +
        select(
          "target",
          "Площадка",
          [["", "Без привязки"], ...available.map((t) => [t, t])],
          jobs[i]?.target || "",
        ),
      (b) => api("/api/updates/" + i, b, "PUT"),
    );
  }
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
          "Интервал опроса, с",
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
  if (a === "playlist-clear") {
    const count = state.channels.filter((x) => x.probe === i).length;
    if (
      !confirm(
        `Очистить плейлист «${p.name} · ${p.site}»? Будут удалены все каналы (${count}), включая скрытые фильтрами и добавленные вручную. Пробник останется подключён.`,
      )
    )
      return;
    try {
      const result = await api(
        "/api/playlists/" + i + "?revision=" + p.revision,
        undefined,
        "DELETE",
      );
      notify("Удалено каналов — " + result.deleted);
    } catch (error) {
      notify(error.message);
    }
    return;
  }
  if (a === "playlist-url") {
    if (!choices.length) return notify("Сначала добавьте пробник");
    modal(
      "Загрузка плейлиста по ссылке",
      select(
        "probe",
        "Пробник",
        i ? [[i, p.name + " · " + p.site]] : choices,
        i || $("probe").value,
      ) +
        select(
          "mode",
          "Режим",
          [
            ["add", "Добавить каналы"],
            ["replace", "Заменить все каналы"],
          ],
          "add",
        ) +
        '<label class="wide">Прямая ссылка HTTP или HTTPS<input required type="url" autocomplete="off" name="url" placeholder="https://example.org/list.m3u"></label><small class="wide">Центральный сервер загрузит файл один раз. Поддерживаются XSPF, M3U и CSV с потоками UDP/RTP. Перед сохранением вы увидите состав плейлиста.</small>',
      async (b) => {
        const site = probes[b.probe],
          replace = b.mode === "replace";
        if (!site) throw new Error("Выберите пробник");
        const count = state.channels.filter((x) => x.probe === site.id).length;
        const path = "/api/playlists/" + site.id;
        button.disabled = true;
        button.textContent = "Загрузка…";
        try {
          const entries = await api(path + "/preview", { url: b.url.trim() });
          if (!button.isConnected || !$("dialog").open)
            return { keepOpen: true };
          const sample =
            entries
              .slice(0, 6)
              .map((x) => x.name)
              .join("\n") + (entries.length > 6 ? "\n…" : "");
          const question = replace
            ? `Удалить все текущие каналы (${count}), включая добавленные вручную, и заменить их новым списком?`
            : "Добавить каналы к текущему списку?";
          if (
            !confirm(
              `${site.name} · ${site.site}\nКаналов в файле — ${entries.length}\n${sample}\n\n${question}`,
            )
          )
            return { keepOpen: true };
          button.textContent = "Сохранение…";
          const ids = await api(path, {
            entries,
            replace_revision: replace ? site.revision : null,
          });
          return { imported: ids.length };
        } finally {
          button.disabled = false;
          button.textContent = "Проверить плейлист";
        }
      },
    );
    const button = $("edit").querySelector("button.primary");
    button.textContent = "Проверить плейлист";
    return;
  }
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
window.addEventListener("hashchange", () => {
  if ($("dialog").open) $("dialog").close();
  render();
});
if (!location.hash) history.replaceState(null, "", "#/wall");
init();
