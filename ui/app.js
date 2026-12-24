const TOKEN = document.querySelector('meta[name="jr-token"]').content;
const page = document.getElementById("page");
const note = document.getElementById("note");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const href = (u) => (/^https?:\/\//i.test(u || "") ? esc(u) : "#");
const out = (u, text) => `<a href="${href(u)}" target="_blank" rel="noopener noreferrer">${esc(text)}</a>`;
const day = (d) => (d ? new Date(d).toLocaleDateString(LOCALE, { day: "numeric", month: "short" }) : "");
const when = (d) => new Date(d).toLocaleString(LOCALE, { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" });
const OUTCOMES = { sent: "Отправлено", rejected: "Отказ", interview: "Собеседование", test: "Тестовое", offer: "Оффер" };
const picked = new Set();
const filter = { q: "", outcome: "" };
let data = null, shown = "", timer;
const cache = {}; // последнее, что видели на вкладке: показываем сразу, свежее подменяет следом

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-JR-Token": TOKEN }, body: JSON.stringify(body) };
  let res;
  try { res = await fetch(path, opt); } catch { throw new Error("Нет связи с программой. Запусти JobRadar с ярлыка и обнови страницу."); }
  const d = await res.json().catch(() => ({}));
  if (!res.ok || d.error) throw new Error(d.error || "Ошибка " + res.status);
  return d;
}

let noteTimer;
function say(text, undo, how = "unskip") {
  note.textContent = T(text);
  if (undo) {
    const b = document.createElement("button");
    b.textContent = T("Отменить"); b.dataset.job = undo; b.dataset.act = how;
    note.append(" ", b);
  }
  clearTimeout(noteTimer);
  noteTimer = setTimeout(() => (note.textContent = ""), undo ? 15000 : 7000);
}

/* ---------- Сегодня ---------- */
// этапы идут по кругу: сначала отклики по накопленному, потом по свежесобранному
const STEPS = [["Сбор", /^(Собираю|Проверяю|Дочитываю)/], ["Отбор ИИ", /^ИИ /], ["Анкеты", /^(Ищу|Убираю)/], ["Отклики", /^(Откликаюсь|Читаю)/]];
const MARKS = { "ai_fit pass": ["подходит", "good"], "ai_fit reject": ["нет", "dim"], "ai_fit stuck": ["сомневаюсь", "dim"], "submit pass": ["отправлено", "good"],
  "submit stuck": ["не подтверждено", "bad"], "fill stuck": ["ждёт тебя", "bad"], "fill reject": ["не вышло", "bad"], "reply pass": ["ответ в почте", "good"] };
function running(d) {
  const t = d.task, r = d.run, at = STEPS.findIndex(([, re]) => re.test(t.progress || "")), m = (t.progress || "").match(/(\d+) из (\d+)/);
  const sec = t.started ? Math.max(0, Math.floor(Date.now() / 1000 - t.started)) : null;
  const found = r?.found || [], other = (r?.feed || []).filter((e) => e.stage + e.outcome !== "ai_fitpass");
  return `
    ${r ? `<ol class="flow">${[["Найдено", r.new], ["Прошли правила", r.passed], ["Подходят по ИИ", r.yes], ["Отправлено", r.sent]].map(([k, n]) => `<li><b>${num(n)}</b><span>${k}</span></li>`).join("")}</ol>` : ""}
    <ol class="steps">${STEPS.map(([name], i) => `<li class="${i === at ? "now" : ""}">${name}</li>`).join("")}</ol>
    ${m && +m[2] ? `<progress max="${+m[2]}" value="${+m[1]}"></progress>` : `<progress></progress>`}
    ${sec === null ? "" : `<p class="dim">Идёт ${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}</p>`}
    ${found.length ? `<h2>Подходят, только что найдены</h2><ul class="finds">${found.slice(0, 10).map((f) => `<li data-key="f${f.id}"><div class="what">${out(f.url, f.title)}<div class="meta"><span>${esc(f.company === "?" ? "Компания не указана" : f.company)}</span><span>${esc(f.source)}</span></div></div>
      <small class="dim">${f.status === "submitted" ? "отправлено" : ago(f.at)}</small></li>`).join("")}</ul>${found.length > 10 ? `<p class="dim">И ещё: ${r.yes - 10}</p>` : ""}` : r ? `<p class="dim">Подходящие вакансии появятся здесь сразу, как их одобрит ИИ.</p>` : ""}
    ${other.length ? `<details class="log"><summary>Последние решения</summary><ul class="feed">${other.map((e) => { const [word, cls] = MARKS[e.stage + " " + e.outcome] || [e.outcome, "dim"];
      return `<li><span class="${cls}">${word}</span><div><b>${esc(e.title)}</b>, ${esc(e.company)}${cls === "good" || !e.status_reason ? "" : `<div class="dim">${esc(e.status_reason.replace(/^ИИ: /, ""))}</div>`}</div></li>`; }).join("")}</ul></details>` : ""}`;
}
function ago(iso) {
  const min = Math.max(0, Math.floor((Date.now() - new Date(iso)) / 60000));
  return min < 1 ? "только что" : min < 60 ? `${min} мин назад` : `${Math.floor(min / 60)} ч назад`;
}
/* ---------- Графики (без библиотек) ---------- */
const num = (n) => Number(n || 0).toLocaleString(LOCALE);
function radar(d, busy) {
  const found = d.run?.feed || [];
  // точки на радаре это последние решения по вакансиям
  const dots = found.map((e, i) => { const a = (i * 137.5 * Math.PI) / 180, r = 18 + ((i * 13) % 26), cls = (MARKS[e.stage + " " + e.outcome] || ["", "dim"])[1];
    return `<i class="dot ${cls}" style="left:${50 + r * Math.cos(a)}%;top:${50 + r * Math.sin(a)}%" title="${esc(e.company)}: ${esc(e.title)}"></i>`; }).join("");
  return `<div class="radar ${busy ? "on" : ""}" aria-hidden="true"><b></b>${dots}</div>`;
}
function columns(all, label, empty = "Пока нечего показывать: откликов нет.") {
  // пустые дни в начале (когда программой ещё не пользовались) не показываем
  const from = all.findIndex((x) => x.n), days = from < 0 ? [] : all.slice(from);
  if (!days.length) return `<p class="dim">${empty}</p>`;
  const max = Math.max(1, ...days.map((x) => x.n));
  return `<figure class="cols" role="img" aria-label="${esc(label)}: ${days.map((x) => `${day(x.d)} ${x.n}`).join(", ")}">
    ${days.map((x, i) => `<div title="${day(x.d)}: ${x.n}"><span>${x.n || ""}</span><i style="height:${(x.n / max) * 100}%"></i><small>${i % Math.ceil(days.length / 7) === (days.length - 1) % Math.ceil(days.length / 7) ? day(x.d) : ""}</small></div>`).join("")}</figure>`;
}
const NO_FINDS = "Пока нечего показывать: подходящих ещё не было.";
// главная цифра по источникам: столбики по дням в одной строке, чтобы провал было видно
function sourceDays(a) {
  const from = a.days.findIndex((x) => x.n);
  if (from < 0) return "";
  return `<div class="scroll"><table class="days"><thead><tr><th>Источник</th><th>По дням</th><th>Подошло</th><th>Убрал ты</th></tr></thead><tbody>${a.sources.map((s) => {
    const list = s.days.slice(from), max = Math.max(1, ...list.map((x) => x.n));
    return `<tr><td>${esc(s.label)}</td><td><div class="mini">${list.map((x) => `<i title="${day(x.d)}: ${x.n}" class="${x.n ? "" : "zero"}" style="height:${x.n ? Math.max(12, (x.n / max) * 100) : 6}%"></i>`).join("")}</div></td><td>${s.n}</td><td class="dim">${s.removed || ""}</td></tr>`; }).join("")}</tbody></table></div>`;
}
function bars(list, cls = "") {
  const max = Math.max(1, ...list.map((x) => x.n));
  return `<ul class="bars ${cls}">${list.map((x) => `<li><span>${esc(x.label)}</span><div><i style="width:${x.n ? Math.max(2, (x.n / max) * 100) : 0}%"></i></div><b>${num(x.n)}</b></li>`).join("")}</ul>`;
}
const PARTS = [["sent", "Ждём ответа"], ["test", "Тестовое"], ["interview", "Собеседование"], ["offer", "Оффер"], ["rejected", "Отказ"]];
function split(o) {
  const total = PARTS.reduce((s, [k]) => s + (o[k] || 0), 0);
  if (!total) return `<p class="dim">Пока нечего показывать: откликов нет.</p>`;
  return `<div class="split">${PARTS.filter(([k]) => o[k]).map(([k]) => `<i class="o-${k}" style="flex:${o[k]}"></i>`).join("")}</div>
    <ul class="legend">${PARTS.map(([k, l]) => `<li><i class="o-${k}"></i>${l} <b>${o[k] || 0}</b></li>`).join("")}</ul>`;
}
const tile = (label, value, hint, link) => `<${link ? `a href="${link}"` : "div"} class="tile"><span>${label}</span><b>${value}</b><small>${hint}</small></${link ? "a" : "div"}>`;

function today(d) {
  const t = d.task, busy = !!(t.running || t.queue.length), l = d.last, c = d.coverage, u = d.pulse || { days: [], outcomes: {}, total: 0, answered: 0, good: 0 };
  const state = busy ? esc(t.progress || "Начинаю…") : l ? `Прошлый запуск, ${when(l.at)}: ${esc(l.text)}.` : "Ещё не запускал.";
  return `
    ${d.links ? `<div class="status">${d.links.map((x) => `<a class="chip ${x.on ? "on" : ""}" href="#profile" title="${x.on ? "Подключён" : "Не подключён"}"><i></i>${esc(x.name)}${x.note ? `<small>${esc(x.note)}</small>` : ""}</a>`).join("")}</div>` : ""}
    <section class="hero card">
      <div>
        <h1>${busy ? (t.stopping ? "Останавливаюсь" : "Ищу и откликаюсь") : "Отправлено за неделю: " + d.sent_week}</h1>
        <p class="${busy ? "" : "dim"}" aria-live="polite">${state}</p>
        <div class="row go">
          ${busy ? `<button class="big" data-do="stop" ${t.stopping ? "disabled" : ""}>Стоп</button>` : `<button class="main big" data-do="go">Найти и откликнуться</button>`}
          ${busy ? `<span class="dim">Текущая форма дозаполнится, новых не будет.</span>` : d.ready ? `<span class="dim">Готовы к отправке: ${d.ready}</span>` : ""}
        </div>
        <label class="switch"><input type="checkbox" data-setting="show_browser" ${d.show_browser ? "checked" : ""}><i></i>Показывать браузер</label>
      </div>
      ${radar(d, busy)}
    </section>
    ${d.setup?.length ? `<p class="card bad">Сначала заполни <a href="#profile">Профиль</a>. Не хватает: ${d.setup.map(esc).join(", ")}.</p>` : ""}
    ${busy ? `<section class="card">${running(d)}</section>` : ""}
    ${d.windows.length ? `<ul class="list card">${d.windows.map((w) => `<li><div class="what"><b>${esc(w.title)}</b>, ${esc(w.company)}<div class="${w.mine ? "" : "dim"}">${esc(w.stage)}</div></div>
      <div class="act">${!w.visible ? "" : w.mine ? `<button class="main" data-job="${w.id}" data-act="front">Показать окно</button>` : `<button data-job="${w.id}" data-act="take">Взять управление</button>`}</div></li>`).join("")}</ul>` : ""}
    ${t.fast && !d.windows.length ? `<p>Открыто окно браузера: ${esc(t.fast.replace(/ #\d+$/, ""))}. Закончи в нём.</p>` : ""}
    ${!busy && l?.problems?.length ? `<p class="bad">${l.problems.map(esc).join("<br>")}</p>` : ""}
    ${d.pulse ? "" : `<p class="card">Чтобы заработали графики, перезапусти JobRadar.</p>`}
    ${d.filters_done === false ? `<section class="card accent"><h2>Какие вакансии искать</h2>${filtersForm(d.filters, d.blocked, d.max_age, d.per_company)}</section>` : ""}
    <div class="tiles">
      ${tile("Сегодня", d.sent_today, "откликов ушло", "#sent")}
      ${tile("Всего", num(u.total), "откликов", "#stats")}
      ${tile("Ответили", u.answered, `из них хорошие: ${u.good}`, "#stats")}
      ${tile("Ждут тебя", d.queue_count, d.queue_count ? "открыть очередь" : "всё сделано", "#queue")}
    </div>
    ${d.alerts.length ? `<section class="card accent"><h2>Тебе ответили</h2><ul class="list">${d.alerts.map((m) => `<li><div class="what"><b>${esc(m.company)}</b>, ${m.kind === "test" ? "тестовое" : m.kind === "question" ? "вопрос" : "приглашение"}
      <div class="dim">${esc(m.subject)}. ${m.deadline ? "Срок: " + esc(m.deadline) : "Срок в письме не указан"}</div></div>
      <div class="act"><button class="main" data-mail="reply" data-ref="${esc(m.message_id)}">Ответить</button> ${out("https://mail.google.com/mail/u/0/#all/" + m.message_id, "Открыть письмо")} <button data-reply="${esc(m.message_id)}">Сделано</button></div></li>`).join("")}</ul></section>` : ""}
    <div class="grid">
      ${d.approved ? `<section class="card"><h2>Подходящие вакансии по дням</h2>${columns(d.approved.days, "Подходящие вакансии по дням", NO_FINDS)}</section>` : ""}
      <section class="card"><h2>Отклики за две недели</h2>${columns(u.days, "Отклики по дням")}</section>
    </div>
    <section class="card"><h2>Нашёл вакансию сам</h2>
      <form class="row" data-form="add"><input name="url" type="url" required placeholder="Ссылка на вакансию" aria-label="Ссылка на вакансию"><button>Добавить</button></form></section>
    <p class="dim">Компаний под наблюдением: ${num(c.total)}, проверено за три дня: ${num(c.fresh)}.</p>`;
}

/* ---------- Фильтры ---------- */
const ROLES = [["dev", "Разработка"], ["qa", "Тестирование"], ["support", "Поддержка и админ"], ["data", "Данные"], ["seo", "SEO"]];
const OTHER = [["electronics", "Электроника и радио"], ["economics", "Экономика, финансы, бухгалтерия"], ["marketing", "Маркетинг и контент"], ["design", "Дизайн"], ["operations", "Операции, проекты, HR, логистика"]];
const LEVELS = [["junior", "Только где прямо написано junior, intern или без опыта"], ["mine", "Без опыта, а до года только в разработке и SEO"], ["open", "Ещё и где уровень не указан"], ["two", "Ещё и где просят до 2 лет опыта"]];
const RULES = [["senior", "Сеньорные должности"], ["manager", "Руководящие должности"], ["level_title", "Уровень выше джуна в названии (middle, II, consultant)"], ["level_desc", "Требования опыта в тексте"],
  ["remote", "Офис и гибрид (кроме своих городов)"], ["country", "Вакансии только для других стран"], ["residents", "Нужно гражданство или допуск другой страны"], ["english", "Английский C1 и выше"],
  ["language", "Другие языки (немецкий, польский и т. д.)"], ["non_it", "Не IT (кроме выбранных направлений)"], ["micro", "Разметка данных и микрозадачи"], ["student", "Студенческие программы одной страны"], ["paid", "Платное «обучение с трудоустройством»"]];
const ACTS = [["block", "Не брать"], ["require", "Брать только если есть"], ["always", "Брать всегда"]];
const FIELDS = [["title", "в названии"], ["text", "в тексте"], ["company", "в компании"], ["location", "в месте"]];
let preview = "";
// список направлений присылает программа (prefs.directions); старая версия не присылает, тогда списки выше
const roleList = (group) => (data?.directions ? data.directions.filter((x) => (x.group === "it") === (group === "it")).map((x) => [x.key, x.label]) : group === "it" ? ROLES : OTHER);
function ruleRow(r = {}) {
  const sel = (name, list, v) => `<select name="${name}" aria-label="${name}">${list.map(([k, t]) => `<option value="${k}" ${k === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  return `<div class="row rule">${sel("act", ACTS, r.act || "block")}${sel("field", FIELDS, r.field || "title")}<input name="words" value="${esc(r.words || "")}" placeholder="слова через запятую или /регулярное выражение/" aria-label="слова"></div>`;
}
// форма фильтров как объект настроек
function readFilters(f) {
  const fd = new FormData(f);
  const rules = [...f.querySelectorAll(".rule")].map((r) => ({ act: r.querySelector("[name=act]").value, field: r.querySelector("[name=field]").value, words: r.querySelector("[name=words]").value.trim() })).filter((r) => r.words);
  return { roles: fd.getAll("roles"), level: fd.get("level") || "open", custom: fd.get("custom"), exclude: fd.get("exclude"), cities: fd.get("cities"), office: false, c1: false,
    off: RULES.map(([k]) => k).filter((k) => !fd.has("rule_" + k)), rules, wishes: String(fd.get("wishes") || "").trim(), soft_ai: fd.has("soft_ai") };
}
function filtersForm(f = {}, blocked = [], maxAge = 30, perCompany) {
  const box = (type, name, value, on, text) => `<label class="check"><input type="${type}" name="${name}" value="${value}" ${on ? "checked" : ""}>${text}</label>`;
  const roles = (list) => list.map(([k, v]) => box("checkbox", "roles", k, f.roles?.includes(k), v)).join("");
  const text = (name, value, label, hint) => `<label class="block">${label}<input name="${name}" value="${esc(value)}" placeholder="${hint}"></label>`;
  return `<form class="filters" data-form="filters">
    <fieldset><legend>IT</legend>${roles(roleList("it"))}</fieldset>
    <fieldset><legend>Не IT</legend>${roles(roleList("other"))}</fieldset>
    ${text("custom", f.custom, "Свои названия должностей, через запятую (на английском и украинском)", "radio engineer, інженер зв'язку, economist")}
    <p class="dim">Ничего не отмечено и поле пустое: все IT-роли.</p>
    <fieldset class="col"><legend>Уровень</legend>${LEVELS.map(([k, v]) => box("radio", "level", k, (f.level || "open") === k, v)).join("")}</fieldset>
    ${text("cities", f.cities, "Города, где готов на офис или гибрид, через запятую (пусто: только удалённо; «Україна»: любой город)", "Київ, Львів")}
    <fieldset class="col"><legend>Что отсеивать (сними галочку, чтобы такие брать)</legend>${RULES.map(([k, v]) => box("checkbox", "rule_" + k, "1", !(f.off || []).includes(k) && !(k === "english" && f.c1), v)).join("")}</fieldset>
    <fieldset class="col"><legend>Свои правила</legend>${[...(f.rules || []), {}, {}, {}].map(ruleRow).join("")}</fieldset>
    <label class="block">Пожелания своими словами (их читает ИИ)<textarea name="wishes" rows="3" placeholder="Например: только продуктовые компании, без казино и крипты, интересен embedded">${esc(f.wishes || "")}</textarea></label>
    <fieldset class="col"><legend>ИИ</legend>${box("checkbox", "soft_ai", "1", f.soft_ai, "Отбирать мягче: если сомневается, откликаться")}</fieldset>
    ${text("exclude", f.exclude, "Слова, с которыми вакансию не брать, через запятую", "call center, night shift, casino")}
    ${text("blocked", (blocked || []).join(", "), "Компании, куда не отправлять, через запятую", "")}
    <label class="block">Откликов в одну компанию, не больше (0: без лимита)<input name="per_company" type="number" min="0" max="50" value="${esc(perCompany ?? 3)}"></label>
    <label class="block">Не старше, дней<input name="max_age" type="number" min="1" max="120" value="${esc(maxAge)}"></label>
    <p class="preview" role="status">${preview}</p>
    <div class="row"><button class="main">Сохранить фильтры</button><button type="button" data-do="preview">Посмотреть, что изменится</button></div></form>`;
}

async function showPreview(button) {
  const form = button.closest("form"), out = () => form.querySelector(".preview");
  button.disabled = true;
  out().textContent = T("Считаю по вакансиям за неделю…");
  try {
    const r = await api("/api/filters/preview", { filters: readFilters(form) });
    preview = `<b>${T(`Прошло бы правила за неделю: примерно ${num(r.new)}, сейчас ${num(r.now)}.`)}</b>${r.examples.length ? `<br>${T("Добавились бы, например:")}<br>${r.examples.map(esc).join("<br>")}` : ""}`;
    out().innerHTML = preview;
  } catch (e) { out().textContent = T(e.message); }
  button.disabled = false;
}

/* ---------- Статистика ---------- */
function stats(d) {
  const u = d.pulse, b = d.boards;
  const table = (list, head) => `<div class="scroll"><table><thead><tr><th>${head}</th><th>Откликов</th><th>Ответили</th><th>Хорошие</th></tr></thead><tbody>
    ${list.map((r) => `<tr><td>${esc(r.label)}</td><td>${r.n}</td><td>${r.answered}<span class="dim"> · ${Math.round((100 * r.answered) / r.n)}%</span></td><td class="${r.good ? "good" : "dim"}">${r.good}</td></tr>`).join("") || `<tr><td colspan="4" class="dim">Пока пусто.</td></tr>`}</tbody></table></div>`;
  return `<h1>Статистика</h1><p class="dim">Что из отправленного даёт ответы. На малых числах проценты ничего не значат: выводы делай от двадцати откликов в строке.</p>
    ${d.approved ? `<section class="card"><h2>Подходящие вакансии за две недели</h2><p class="dim">Прошли и правила, и ИИ. Каждая посчитана один раз, в день первого одобрения.</p>${columns(d.approved.days, "Подходящие вакансии по дням", NO_FINDS)}${sourceDays(d.approved)}</section>` : ""}
    <section class="card"><h2>Отклики за 30 дней</h2>${columns(u.days, "Отклики по дням")}</section>
    <section class="card"><h2>Чем закончились: ${num(u.total)}</h2>${split(u.outcomes)}</section>
    <div class="grid"><section class="card"><h2>По ролям</h2>${table(d.roles, "Роль")}</section>
      <section class="card"><h2>Сколько молчат</h2>${bars(d.silent)}</section></div>
    <section class="card"><h2>Откуда вакансии</h2>${table(d.sources, "Источник")}</section>
    <section class="card"><h2>Компании под наблюдением</h2>${bars([["hot", "Горячие: есть подходящие"], ["normal", "Обычные"], ["empty", "Без вакансий"], ["new", "Ещё не проверены"], ["dead", "Не отвечают"]].map(([k, l]) => ({ label: l, n: b[k] || 0 })))}</section>`;
}

/* ---------- Моя очередь ---------- */
const MAIN = { send: "Откликнуться", open: "Открыть в окне", mark_sent: "Да, ушло" };
// Цветной кружок с буквой: компании различаются с первого взгляда.
function avatar(name) {
  const n = (name || "?").trim(), hue = [...n].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
  return `<span class="ava" style="--h:${hue}" aria-hidden="true">${esc(n[0].toUpperCase())}</span>`;
}
const WHY = [["Локация", /^(?!ИИ).*(офис|гибрид|remote только|локац|стран|город)/i], ["Опыт", /^(?!ИИ).*(опыт|сеньор|senior|уровень)/i], ["ИИ", /^ИИ/]];
function reason(text) {
  if (!text) return "";
  const at = WHY.findIndex(([, re]) => re.test(text));
  return `<p class="why">${at < 0 ? "" : `<span class="tag t-${at}">${WHY[at][0]}</span>`}<span>${esc(text.replace(/^ИИ:\s*/, ""))}</span></p>`;
}
const meta = (...parts) => `<div class="meta">${parts.filter(Boolean).map((p) => `<span>${esc(p)}</span>`).join("")}</div>`;
function row(j, actions, extra = "", check = "", cls = "") {
  return `<li class="job ${cls}" data-key="j${j.id}">${check}${avatar(j.company)}<div class="what">${out(j.url, j.title)}${meta(j.company === "?" ? "Компания не указана" : j.company, j.location)}${extra}</div><div class="act">${actions}</div></li>`;
}
// вошёл на сайте вакансии: открыть её под своим аккаунтом в окне программы
function underAccount(j) {
  if (!j.account) return "";
  const open = `<button class="link" data-job="${j.id}" data-act="browse" title="Открыть под твоим аккаунтом в окне JobRadar">В окне ${esc(j.account.name)}</button>`;
  return j.account.fill ? `${open}<button class="link" data-job="${j.id}" data-act="open">Заполнить анкету</button>` : open;
}
// Что человек уже открыл: карточка ждёт «Подано». Живёт только в браузере, статус вакансии от открытия не меняется.
const opened = new Set((() => { try { return JSON.parse(localStorage.getItem("jr-opened")) || []; } catch { return []; } })());
function setOpened(id, on) {
  on ? opened.add(id) : opened.delete(id);
  try { localStorage.setItem("jr-opened", JSON.stringify([...opened].slice(-200))); } catch { /* приватное окно */ }
}
// подать руками: открыть сайт и скопировать готовое письмо одним нажатием, вставляет и отправляет человек
function byHand(j) {
  const write = j.letter ? "" : j.writing ? `<span class="dim">Письмо пишется…</span>` : data.ai ? `<button data-write="${j.id}">Написать письмо</button>` : "";
  if (opened.has(j.id)) return `<button class="main" data-job="${j.id}" data-act="mark_sent">Подано</button>${j.letter ? `<button data-copy="${j.id}">Скопировать письмо</button>` : write}`;
  return `<button class="main" data-open="${j.id}">${j.letter ? "Открыть и скопировать письмо" : "Открыть сайт"}</button>${write}<button data-job="${j.id}" data-act="mark_sent">Я уже подал</button>`;
}
// редкие действия: строкой под описанием, чтобы не теснить главную кнопку
function quiet(j) {
  const links = (j.letter ? `<button class="link" data-mail="copy" data-ref="${j.id}">Прочитать письмо</button>` : "") + underAccount(j);
  return links && `<div class="quiet">${links}</div>`;
}
const good = (j) => (j.good?.length ? `<p class="fit">${j.good.map((g) => `<span>${esc(g)}</span>`).join("")}</p>` : "");
function queueItem(i) {
  if (i.kind === "question") {
    const o = i.options || [];
    const field = o.length
      ? `<select name="value" required aria-label="Ответ"><option value="">Выбери ответ</option>${o.map((x) => `<option ${x === i.suggest ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>`
      : i.drafted || (i.suggest || "").length > 60 ? `<textarea name="value" required rows="5" aria-label="Ответ">${esc(i.suggest)}</textarea>`
      : `<input name="value" required placeholder="Твой ответ" aria-label="Ответ" value="${esc(i.suggest)}">`;
    return `<li class="job card" data-key="q${esc(i.id)}">${avatar(i.company)}<div class="what"><b>${esc(i.title)}</b>
      <div class="dim">${esc(i.company)}. ${i.legal ? "Юридический вопрос, нужен твой ответ. " : ""}${i.blocked > 1 ? `Ждут вакансий: ${i.blocked}.` : "Ответишь один раз, дальше сам."}</div>
      ${i.forms?.length ? `<div class="dim">Открыть форму: ${i.forms.map((f) => out(f.url, f.title)).join(" · ")}</div>` : ""}
      ${i.drafted ? `<div class="drafted">Черновик ИИ: проверь и подтверди</div>` : ""}
      <form class="row answer" data-form="answer" data-id="${esc(i.id)}">${field}<button class="main">${i.suggest ? "Подтвердить" : "Ответить"}</button></form></div>
      ${i.jobs?.length ? `<div class="act"><button data-drop="${i.jobs.join(",")}" title="Вопрос пропадёт вместе с вакансией">✕ Убрать</button></div>` : ""}</li>`;
  }
  const code = i.action === "code"
    ? `<form class="row answer" data-form="code" data-id="${i.id}"><input name="code" required autocomplete="one-time-code" placeholder="Код из письма" aria-label="Код из письма"><button class="main">Ввести</button></form>` : "";
  const main = i.action === "site" ? byHand(i) : MAIN[i.action] ? `<button class="main" data-job="${i.id}" data-act="${i.action}">${MAIN[i.action]}</button>` : "";
  const dj = i.action === "djinni" ? `<button class="main" data-djinni-job="${i.id}">Откликнуться на Djinni</button>` : "";
  const mine = i.action === "open" || i.action === "djinni" ? `<button data-job="${i.id}" data-act="mark_sent">Я уже подал</button>` : "";
  const mail = i.email ? `<button data-mail="apply" data-ref="${i.id}">Подать письмом</button>` : "";
  // одна главная кнопка на карточку: что нажать сейчас; остальное тише и ниже
  return row(i, `${dj || main}${mine}${mail}<button class="link" data-job="${i.id}" data-act="skip">Убрать</button>`, good(i) + reason(i.why) + code + quiet(i),
    `<input type="checkbox" data-pick="${i.id}" ${picked.has(i.id) ? "checked" : ""} aria-label="Выбрать: ${esc(i.title)}">`, "card" + (keysOn && i.id === current ? " cur" : ""));
}
function queue(d) {
  const jobs = d.items.filter((i) => i.kind === "job"), n = jobs.filter((i) => picked.has(i.id)).length;
  const can = jobs.filter((i) => CAN.includes(i.action)), canSend = can.filter((i) => picked.has(i.id)).length;
  const asked = [...new Set(d.items.flatMap((i) => (i.kind === "question" && i.jobs) || []))];
  return `<h1>Моя очередь</h1><p class="dim">${d.items.length ? "Здесь только то, что без тебя не сделать." : ""}</p>
    ${d.items.length ? "" : `<section class="card empty"><div class="radar" aria-hidden="true"><b></b></div><h2>Всё разобрано</h2><p class="dim">Пусто. Всё, что можно, программа делает сама.</p></section>`}
    ${can.length ? `<div class="row go"><button class="main big" data-do="apply_all">Откликнуться на всё: ${can.length}</button></div>` : ""}
    ${jobs.length ? `<div class="row bar"><label class="check"><input type="checkbox" data-pick="all" ${n && n === jobs.length ? "checked" : ""}>Выбрать всё</label>
      ${n ? `<span class="dim">Выбрано ${n}</span>${canSend ? `<button class="main" data-bulk="send">Откликнуться: ${canSend}</button>` : ""}<button data-bulk="skip">Убрать выбранные</button>` : ""}</div>` : ""}
    ${asked.length ? `<div class="row bar"><button data-drop="${asked.join(",")}">✕ Убрать все вопросы вместе с вакансиями: ${asked.length}</button></div>` : ""}
    ${d.items.filter((i) => i.drafted).length > 1 ? `<div class="row bar"><button class="main" data-do="confirm_all">Подтвердить все черновики: ${d.items.filter((i) => i.drafted).length}</button><span class="dim">Сначала прочитай их.</span></div>` : ""}
    ${jobs.length ? `<p class="dim keys"><kbd>J</kbd> <kbd>K</kbd> <span>выбрать вакансию</span> <kbd>O</kbd> <span>открыть</span> <kbd>S</kbd> <span>подано</span> <kbd>X</kbd> <span>убрать</span></p>` : ""}
    <ul class="jobs">${d.items.map(queueItem).join("")}</ul>
    ${d.followups?.length ? `<h2>Пора напомнить о себе: ${d.followups.length}</h2><p class="dim">Ответа пока нет. Программа пишет только текст, отправляешь ты.</p><ul class="jobs">${d.followups.map(followup).join("")}</ul>` : ""}
    ${d.no_form.length ? `<details class="card"><summary>Без формы: ${d.no_form.length}</summary><p class="dim">Подходят, но форму работодателя найти не удалось, есть только объявление на чужом сайте.</p>
      <ul class="jobs">${d.no_form.map((j) => row(j, `${byHand(j)}${j.email ? `<button data-mail="apply" data-ref="${j.id}">Подать письмом</button>` : ""}<button class="link" data-job="${j.id}" data-act="skip">Убрать</button>`, good(j) + quiet(j))).join("")}</ul></details>` : ""}
    ${d.sample.length ? `<details class="card"><summary>Проверь фильтр: ${d.sample.length} отсеянных за неделю</summary><p class="dim">Если что-то выброшено зря, верни. По этим отметкам правлю правила.</p>
      <ul class="jobs">${d.sample.map((j) => row(j, `<button data-job="${j.id}" data-act="misfilter">Вернуть</button>`, reason(j.why))).join("")}</ul>
      <button class="main" data-do="sample_done">Остальное верно</button></details>` : ""}`;
}

// Напоминание работодателю: тот же порядок, что у отклика: скопировал, отправил сам, отметил.
const copiedNote = new Set();
function followup(f) {
  const sent = `data-follow="${f.job_id}" data-state="sent"`;
  return `<li class="job card" data-key="n${f.job_id}">${avatar(f.company)}<div class="what"><b>${esc(f.title)}</b>${meta(f.company)}<p class="why"><span>${`Отклик ушёл ${esc(f.days)} дн. назад`}</span></p>
    ${f.draft ? `<details class="draft"><summary>Текст</summary><p>${esc(f.draft)}</p></details>` : ""}</div>
    <div class="act">${!f.draft ? `<button class="main" data-mail="followup" data-ref="${f.job_id}">Написать им</button><button ${sent}>Отправил</button>`
      : copiedNote.has(f.job_id) ? `<button class="main" ${sent}>Отправил</button><button data-note="${f.job_id}">Скопировать</button>` : `<button class="main" data-note="${f.job_id}">Скопировать</button><button ${sent}>Отправил</button>`}
      <button class="link" data-follow="${f.job_id}" data-state="no">Не нужно</button></div></li>`;
}

// Буфер обмена: сначала обычный способ, если браузер не дал, старый через выделение.
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* пробуем иначе */ }
  const t = document.createElement("textarea");
  t.value = text; t.style.cssText = "position:fixed;opacity:0";
  document.body.append(t); t.select();
  const ok = document.execCommand("copy");
  t.remove();
  return ok;
}
const jobById = (id) => [...(data?.items || []), ...(data?.no_form || [])].find((i) => i.id === +id);
const GAP = /\[[^\]\n]{2,80}\]/; // в письме осталось место, которое должен заполнить человек
async function openAndCopy(id) {
  const j = jobById(id);
  if (!j) return;
  const ok = j.letter && (await copyText(j.letter)); // до открытия вкладки: потом страница теряет фокус и буфер закрыт
  window.open(/^https?:/i.test(j.url) ? j.url : "about:blank", "_blank", "noopener");
  setOpened(j.id, true);
  current = j.id;
  draw("keep");
  say(!j.letter ? "Открыл сайт. Подашь, вернись и нажми «Подано»." : !ok ? "Сайт открыл, а скопировать не вышло: нажми «Скопировать письмо»."
    : GAP.test(j.letter) ? "Письмо скопировано, но в нём остались [скобки]: впиши туда своё." : "Письмо скопировано. Подашь, вернись и нажми «Подано».");
}
async function writeLetter(id) {
  const j = jobById(id);
  j.writing = true;
  draw("keep");
  await act(() => api("/api/letter", { job_id: +id }), "Письмо готово.");
}
// Пока панель на экране, программа заранее пишет письма для верха очереди (сколько, решает она).
function prepareLetters(d) {
  if (d.letters_missing && document.visibilityState === "visible") api("/api/letters", {}).then((r) => { if (r.started && where() === "queue") load(); }).catch(() => {});
}

// Клавиши очереди: J и K выбирают карточку, O открывает, S отмечает поданным (только открытую), X убирает.
let current = null, keysOn = false, at = 0;
function queueKeys(e) {
  if (where() !== "queue" || !data?.items || e.ctrlKey || e.metaKey || e.altKey || e.repeat || box.open || e.target.closest?.("input:not([type=checkbox]), textarea, select, [contenteditable]")) return;
  const key = { KeyJ: "J", KeyK: "K", KeyO: "O", KeyS: "S", KeyX: "X" }[e.code], jobs = data.items.filter((i) => i.kind === "job"); // e.code: работает и в русской раскладке
  if (!key || !jobs.length) return;
  e.preventDefault();
  const was = jobs.findIndex((i) => i.id === current), show = keysOn && was >= 0;
  at = was >= 0 ? was : Math.min(at, jobs.length - 1);
  if (show && key === "J") at = Math.min(jobs.length - 1, at + 1);
  if (show && key === "K") at = Math.max(0, at - 1);
  keysOn = true;
  current = jobs[at].id;
  draw("keep");
  const card = page.querySelector(`[data-key="j${current}"]`);
  card?.scrollIntoView({ block: "nearest" });
  if (!show && was < 0) return; // первое нажатие только показывает, какая карточка выбрана
  if (key === "O") (card.querySelector("[data-open]") || card.querySelector(".what > a")).click();
  else if (key === "S") opened.has(current) ? card.querySelector("[data-act=mark_sent]").click() : say("Сначала открой вакансию: O.");
  else if (key === "X") card.querySelector("[data-act=skip]").click();
}
document.addEventListener("keydown", queueKeys);

// «Откликнуться»: обычные формы программа отправляет сама, Djinni идёт по очереди: читаешь письмо и жмёшь «Отправить».
const CAN = ["send", "open", "djinni"];
let line = [], lineSize = 0;
const drafts = {};
const draft = (id) => (drafts[id] ??= api("/api/djinni/draft", { job_id: id }).catch((e) => { delete drafts[id]; throw e; }));
function applyMany(items) {
  const auto = items.filter((i) => i.action !== "djinni").map((i) => i.id);
  if (auto.length) act(() => api("/api/bulk", { ids: auto, action: "send" }), `Отправляю: ${auto.length}. Ход виден в разделе «Сегодня».`);
  line = items.filter((i) => i.action === "djinni").map((i) => i.id);
  lineSize = line.length;
  nextInLine();
}
async function nextInLine() {
  if (box.open) box.close();
  const id = line.shift();
  if (!id) { if (lineSize) say("Очередь Djinni пройдена."); lineSize = 0; return; }
  if (line[0]) draft(line[0]).catch(() => {}); // следующий черновик пишется, пока читаешь этот
  if (!(await openDjinni(id))) nextInLine();
}

/* ---------- Отклики ---------- */
const REPLY = { test: "Тестовое", interview: "Приглашение", rejection: "Отказ", confirmation: "Подтверждено письмом" };
function sentRows(d) {
  const q = filter.q.toLowerCase();
  const rows = d.items.filter((i) => (!filter.outcome || i.outcome === filter.outcome) && (!q || `${i.company} ${i.title}`.toLowerCase().includes(q)));
  return rows.map((i) => `<tr><td>${day(i.at)}</td><td>${out(i.url, i.title)}<div class="dim">${esc(i.company)}</div></td>
    <td><select data-outcome="${i.id}" aria-label="Статус: ${esc(i.company)}">${Object.entries(OUTCOMES).map(([k, v]) => `<option value="${k}" ${k === i.outcome ? "selected" : ""}>${v}</option>`).join("")}</select></td>
    <td>${i.reply ? `${out("https://mail.google.com/mail/u/0/#all/" + i.reply.message_id, REPLY[i.reply.kind])} <span class="dim">${day(i.reply.received_at)}${i.reply.deadline ? ", срок: " + esc(i.reply.deadline) : ""}</span>` : `<span class="dim">нет</span>`}</td>
    <td>${i.mode === "auto" ? "программа" : i.mode === "fill" ? "вместе" : "ты"}${i.cv ? `, <a href="/api/job/${i.job_id}/cv.pdf" target="_blank">резюме</a>` : ""}${i.asked ? `<div class="dim">просил ${esc(i.asked)}</div>` : ""}<div><button class="link" data-mail="followup" data-ref="${i.job_id}">Написать им</button></div></td></tr>`).join("") || `<tr><td colspan="5" class="dim">Ничего не нашлось.</td></tr>`;
}
// Ступени отличаются в тысячи раз, поэтому ширина по корню, а рядом точное число и доля от предыдущей ступени.
function funnel(steps) {
  const top = Math.max(1, steps[0][1]);
  return `<ol class="funnel">${steps.map(([k, v], i) => `<li><span>${k}</span><div><i style="width:${v ? Math.max(3, Math.sqrt(v / top) * 100) : 0}%"></i></div><b>${num(v)}</b><small>${i && steps[i - 1][1] ? `${v && (100 * v) / steps[i - 1][1] < 1 ? "<1" : Math.round((100 * v) / steps[i - 1][1])}%` : ""}</small></li>`).join("")}</ol>`;
}
function sent(d) {
  return `<h1>Отклики</h1><p class="dim">Воронка за семь дней</p>
    <section class="card">${funnel(d.funnel)}</section>
    <div class="row"><input id="q" type="search" placeholder="Компания или должность" aria-label="Поиск" value="${esc(filter.q)}">
      <select id="outcome" aria-label="Статус"><option value="">Все статусы</option>${Object.entries(OUTCOMES).map(([k, v]) => `<option value="${k}" ${filter.outcome === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
    <div class="scroll"><table><thead><tr><th>Дата</th><th>Вакансия</th><th>Статус</th><th>Ответ</th><th>Кто подал</th></tr></thead><tbody id="rows">${sentRows(d)}</tbody></table></div>
    <h2>Почему остальное не ушло</h2>
    <div class="grid"><section class="card"><p class="dim">Подходят, но не отправлены</p>${bars(d.not_sent)}</section><section class="card"><p class="dim">Отсеяны за семь дней</p>${bars(d.rejected, "muted")}</section></div>`;
}

/* ---------- Профиль ---------- */
const GROUPS = [
  ["Контакты и ссылки", [["first_name", "Имя латиницей"], ["last_name", "Фамилия латиницей"], ["email", "Почта"], ["phone", "Телефон"], ["city", "Город"], ["country", "Страна"], ["address_street", "Адрес"], ["postal_code", "Индекс"],
    ["telegram", "Telegram"], ["linkedin", "LinkedIn"], ["github", "GitHub"], ["portfolio", "Портфолио"]]],
  ["Образование и опыт", [["education.school", "Вуз (по-английски)"], ["education.degree", "Программа"], ["education.start", "Год поступления"], ["education.end", "Год выпуска"], ["education.status", "Курс (например 2nd year)"], ["current_job.company", "Где работаешь"], ["current_job.title", "Должность"], ["current_job.start", "Работаешь с (2026-09)"], ["years_experience", "Лет коммерческого опыта"], ["english", "Английский (A2, B1, B2, C1)"], ["citizenship", "Гражданство"], ["wants", "Какую работу ищешь (по-английски)", 1], ["stack", "Навыки через запятую", 1]]],
  ["Условия", [["salary.full_time_usd_month", "Минимум в месяц, USD"], ["salary.part_time_usd_month", "Минимум за неполный день, USD"], ["salary.hourly_usd", "Минимум в час, USD"],
    ["availability.start", "Когда можешь начать"], ["availability.notice_period", "Сколько отрабатывать"], ["work.work_authorization", "Право на работу", 1], ["work.military_status", "Воинский учёт", 1]]],
];
const AIS = [["codex", "ChatGPT (Codex CLI)", "Поставь Node.js, выполни npm install -g @openai/codex и codex login."],
  ["claude", "Claude", "Войди в Claude Code (команда /login) или впиши ANTHROPIC_API_KEY в файл .env рядом с программой."],
  ["gemini", "Gemini", "Получи ключ на aistudio.google.com и впиши GEMINI_API_KEY в файл .env рядом с программой."]];
const get = (o, k) => k.split(".").reduce((x, y) => x?.[y], o);
function profile(d) {
  const p = d.profile, g = d.gmail, tg = d.telegram, s = d.settings;
  s.show_browser = !s.headless;
  const sw = (k, text) => `<p><label class="check"><input type="checkbox" data-setting="${k}" ${s[k] ? "checked" : ""}>${text}</label></p>`;
  const open = d.answers.filter((a) => a.answer === null), have = d.answers.filter((a) => a.answer !== null);
  const ans = (a) => `<li><div class="what"><b>${esc(a.question)}</b><form class="row answer" data-form="bank" data-id="${esc(a.key)}"><input name="value" required value="${esc(Array.isArray(a.answer) ? a.answer.join(", ") : a.answer)}" placeholder="Ответа ещё нет" aria-label="Ответ">
      ${a.legal ? `<label class="check"><input type="checkbox" name="auto" ${a.auto_ok ? "checked" : ""}>отправлять без меня</label>` : ""}<button>Сохранить</button></form></div>
      <div class="act">${a.answer !== null ? `<button class="link" data-del="${esc(a.key)}">Удалить</button>` : ""}</div></li>`;
  return `<h1>Профиль</h1><p class="dim">Из этого заполняются анкеты.</p>
    <form data-form="profile">${GROUPS.map(([t, fs]) => `<h2>${t}</h2><div class="form">${fs.map(([k, l, wide]) => { const v = get(p, k); return `<label class="${wide ? "wide" : ""}">${l}<input name="${k}" value="${esc(Array.isArray(v) ? v.join(", ") : v)}"></label>`; }).join("")}</div>`).join("")}
      ${p.languages?.length ? `<h2>Языки</h2><p>${p.languages.map((l) => `${esc(l.language)}: ${esc(l.level)}`).join(", ")}</p>` : ""}
      <h2>Факты обо мне</h2><p class="dim">ИИ пишет ответы и подправляет резюме только из этого текста и резюме.</p><textarea name="facts" rows="10" aria-label="Факты обо мне">${esc(d.facts)}</textarea>
      <div class="save"><button class="main">Сохранить профиль</button></div></form>
    <h2>Резюме</h2><p class="dim">Обязателен dev.pdf. По названию вакансии берутся ещё backend, frontend, support, qa, seo, ai, data (.pdf), если они есть.</p>
    <ul class="list">${d.cv.map((f) => `<li><div class="what"><a href="/api/cv/${encodeURIComponent(f)}" target="_blank">${esc(f)}</a></div><div class="act"><button class="link" data-cvdel="${esc(f)}">Удалить</button></div></li>`).join("")}</ul>
    <p><label class="check"><input type="file" id="cv" accept="application/pdf" aria-label="Загрузить резюме в PDF"></label></p>
    ${sw("tailor_cv", "Переписывать резюме под каждую вакансию")}
    <h2>Готовые ответы</h2>
    ${open.length ? `<details open><summary>Без ответа: ${open.length}</summary><ul class="list">${open.map(ans).join("")}</ul></details>` : ""}
    <details><summary>С ответом: ${have.length}</summary><ul class="list">${have.map(ans).join("")}</ul></details>
    <h2>Фильтры</h2>${filtersForm(s.filters, s.blocked_companies, s.max_age_days, s.per_company_total)}
    <h2>ИИ</h2><p class="dim">Отбирает вакансии и пишет ответы. Выбери, что у тебя есть.</p>
    <div class="row"><select data-choice="ai_provider" aria-label="ИИ">${AIS.map(([k, name]) => `<option value="${k}" ${s.ai_provider === k ? "selected" : ""}>${name}</option>`).join("")}</select></div>
    ${d.ai?.[s.ai_provider] ? `<p class="good">Подключён.</p>` : `<p class="bad">Не подключён. ${(AIS.find(([k]) => k === s.ai_provider) || AIS[0])[2]}</p>`}
    <h2>Официальный доступ площадок</h2><p class="dim">Откроется страница площадки, ты разрешаешь доступ сам. Пароль программа не видит. С Himalayas берёт прямые ссылки на анкеты работодателей.</p>
    <ul class="list">${[["djinni", "Djinni"], ["himalayas", "Himalayas"]].map(([k, n]) => `<li><div class="what"><b>${n}</b><div class="${d.mcp_old?.[k] ? "bad" : "dim"}">${d.mcp_old?.[k] ? "Нужно новое право: отключи и подключи заново" : d.mcp?.[k] ? "Подключён" : "Не подключён"}</div></div>
      <div class="act">${d.mcp?.[k] ? `<button class="link" data-mcp="${k}" data-action="disconnect">Отключить</button>` : `<button class="main" data-mcp="${k}" data-action="connect">Подключить ${n}</button>`}</div></li>`).join("")}</ul>
    <h2>Сайты с аккаунтом</h2><p class="dim">Нажми «Войти», войди сам в открывшемся окне и закрой его. Пароль программа не видит и не хранит. Под аккаунтом она сама ничего не нажимает.</p>
    <ul class="list">${(d.accounts || []).map((a) => `<li><div class="what"><b>${esc(a.name)}</b><div class="dim">${a.at ? "Окно входа открывалось " + day(a.at) : "Не подключён"}</div></div>
      <div class="act"><button data-account="${a.key}" data-action="connect">${a.at ? "Войти заново" : "Войти"}</button>${a.at ? `<button class="link" data-account="${a.key}" data-action="logout">Выйти</button>` : ""}</div></li>`).join("")}</ul>
    <h2>Gmail</h2>
    ${g.connected ? (g.send ? `<p class="good">Подключён: читает почту, письма отправляет только по твоей кнопке.</p>` : `<p class="dim">Подключён на чтение. Чтобы отвечать из панели, дай ещё право на отправку.</p><button class="main" data-gmail="connect">Разрешить отправку</button>`) : g.client ? `<p class="dim">Осталось дать согласие в браузере, только на чтение.</p><button class="main" data-gmail="connect">Подключить Gmail</button>`
      : `<p class="dim">Нужен файл доступа. В ${out("https://console.cloud.google.com/apis/library/gmail.googleapis.com", "Google Cloud")} включи Gmail API, затем в ${out("https://console.cloud.google.com/apis/credentials", "Credentials")} создай OAuth client типа Desktop app и скачай JSON.</p><input type="file" id="gclient" accept="application/json" aria-label="Файл доступа Gmail">`}
    <h2>Telegram</h2>
    ${tg.configured ? sw("telegram_enabled", "Присылать итоги, вопросы и приглашения, принимать команды") : `<p class="dim">Создай бота у @BotFather, впиши токен в файл .env рядом с программой (TELEGRAM_BOT_TOKEN=…), напиши боту /start и запусти telegram-setup.bat.</p>`}
    <h2>Работа программы</h2>
    ${sw("autopilot", "Автопилот: без подтверждений, ИИ сам отвечает на вопросы и отправляет")}
    ${sw("show_browser", "Показывать окно браузера во время отклика")}
    ${sw("background_search", "Искать вакансии, пока программа открыта")}
    ${sw("autoapply_after_search", "Отправлять отклики и по расписанию, а не только по кнопке")}
    ${sw("windows_toast", "Уведомления Windows")}`;
}

/* ---------- Письмо ---------- */
const box = document.getElementById("mail");
let letter = null;
// Окно отклика на Djinni: то же окно письма, но без адреса и с вопросами работодателя
function djinniMode(on, extra = "") {
  box.querySelectorAll("[name=to], [name=subject], [name=cv]").forEach((e) => (e.closest("label").hidden = on));
  box.querySelector("[data-send]").textContent = T("Отправить");
  box.querySelector(".extra").innerHTML = extra;
  localize(box.querySelector(".extra"));
}
async function openDjinni(jobId, button = {}) {
  let shown = false;
  button.disabled = true;
  say("Пишу черновик, это до минуты…");
  try {
    letter = await draft(+jobId);
    delete drafts[+jobId];
    const cvs = letter.cvs.length ? `<label>Резюме на Djinni<select name="cv_id">${letter.cvs.map((c) => `<option value="${c.id}" ${c.default ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></label>` : "";
    const rule = letter.salary_rule.must_match ? `<label>${esc(`Зарплата, $ в месяц: от ${letter.salary_rule.accepted_min} до ${letter.salary_rule.accepted_max}`)}<input name="salary" type="number"></label>` : "";
    const field = (q) => q.type === "boolean" ? `<select data-q="${q.id}"><option value="">Выбери ответ</option>${[["1", "Да"], ["0", "Нет"]].map(([v, n]) => `<option value="${v}" ${q.value === v ? "selected" : ""}>${n}</option>`).join("")}</select>`
      : q.type === "numeric" ? `<input data-q="${q.id}" type="number" min="0" step="0.1" value="${esc(q.value)}">`
      : `<textarea data-q="${q.id}" rows="2">${esc(q.value)}</textarea>`;
    const qs = letter.questions.map((q) => `<label>${esc(q.text)}${field(q)}</label>`).join("");
    djinniMode(true, cvs + rule + qs);
    box.querySelector("[name=body]").value = letter.body;
    box.querySelector(".hint").textContent = T(letter.note);
    note.textContent = "";
    box.querySelector(".count").textContent = lineSize > 1 ? `${lineSize - line.length} / ${lineSize}` : "";
    box.querySelector("[data-skip]").hidden = !line.length;
    box.showModal();
    shown = true;
  } catch (e) { say(e.message); }
  button.disabled = false;
  return shown;
}
async function openMail(kind, ref, button) {
  button.disabled = true;
  say("Пишу черновик, это до минуты…");
  try {
    const copy = kind === "copy";
    letter = await api("/api/mail/draft", { kind: copy ? "apply" : kind, ref });
    if (copy) letter.kind = "copy";
    djinniMode(copy);
    if (copy) box.querySelector("[data-send]").textContent = T("Скопировать");
    line = []; lineSize = 0;
    box.querySelector(".count").textContent = "";
    box.querySelector("[data-skip]").hidden = true;
    box.querySelector("[name=to]").value = letter.to;
    box.querySelector("[name=subject]").value = letter.subject;
    box.querySelector("[name=body]").value = letter.body;
    box.querySelector("[name=cv]").checked = letter.attach_cv;
    box.querySelector(".hint").textContent = T(copy ? (letter.body && "Прочитай, скопируй и вставь в форму отклика сам.") || letter.note : letter.note || "Прочитай перед отправкой: письмо уйдёт с твоей почты и отозвать его нельзя.");
    note.textContent = "";
    box.showModal();
  } catch (e) { say(e.message); }
  button.disabled = false;
}
box.querySelector("[data-close]").addEventListener("click", () => { line = []; lineSize = 0; box.close(); });
box.addEventListener("cancel", () => { line = []; lineSize = 0; }); // Esc
box.querySelector("[data-skip]").addEventListener("click", nextInLine);
box.querySelector("[data-send]").addEventListener("click", async (e) => {
  const v = (n) => box.querySelector(`[name=${n}]`);
  e.target.disabled = true;
  if (letter.kind === "copy") {
    try {
      if (!(await copyText(v("body").value))) throw new Error();
      if (letter.job_id && v("body").value !== letter.body) api("/api/letter", { job_id: letter.job_id, body: v("body").value }).then(() => load("keep")).catch(() => {});
      box.close(); say("Письмо скопировано.");
    } catch { v("body").select(); box.querySelector(".hint").textContent = T("Не получилось скопировать: нажми Ctrl+C."); }
    e.target.disabled = false;
    return;
  }
  if (letter.kind === "djinni") {
    try {
      await api("/api/djinni/apply", { job_id: letter.job_id, body: v("body").value, cv_id: v("cv_id")?.value, salary: v("salary")?.value,
        question_count: letter.questions.length, answers: [...box.querySelectorAll("[data-q]")].map((t) => ({ id: t.dataset.q, value: t.value })) });
      box.close(); say("Отклик отправлен."); await load("keep");
      if (line.length) nextInLine(); else lineSize = 0;
    } catch (err) { box.querySelector(".hint").textContent = T(err.message); }
    e.target.disabled = false;
    return;
  }
  try {
    await api("/api/mail/send", { ...letter, to: v("to").value, subject: v("subject").value, body: v("body").value, attach_cv: v("cv").checked });
    box.close(); say("Письмо отправлено."); await load("keep");
  } catch (err) { box.querySelector(".hint").textContent = T(err.message); }
  e.target.disabled = false;
});

/* ---------- Каркас ---------- */
const VIEWS = { today, queue, sent, stats, profile };
const URLS = { today: "/api/today", queue: "/api/queue", sent: "/api/applications", stats: "/api/stats", profile: "/api/profile" };
const where = () => (VIEWS[location.hash.slice(1)] ? location.hash.slice(1) : "today");
// Не перерисовываем то, что человек сейчас заполняет.
const typing = () => { const a = document.activeElement; return page.contains(a) && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName) && a.type !== "checkbox"; };
const dirty = () => [...page.querySelectorAll("form input:not([type=checkbox]):not([type=radio]), form textarea")].some((e) => e.value !== e.defaultValue)
  || [...page.querySelectorAll("form.filters input[type=checkbox], form.filters input[type=radio]")].some((e) => e.checked !== e.defaultChecked)
  || [...page.querySelectorAll("form.filters select")].some((e) => !e.options[e.selectedIndex].defaultSelected && [...e.options].some((o) => o.defaultSelected));

// Меняем только то, что изменилось: иначе каждые 1,5 с страница строится заново и анимации дёргаются.
function morph(from, to) {
  // строки с data-key сначала ставим на их новые места: сверху добавилась вакансия, а кнопка под курсором осталась той же
  const keyed = [...from.children].filter((n) => n.dataset?.key);
  if (keyed.length) {
    const old = new Map(keyed.map((n) => [n.dataset.key, n])), want = [...to.children].map((n) => n.dataset.key), stay = new Set(want);
    keyed.forEach((n) => stay.has(n.dataset.key) || n.remove());
    want.forEach((k, i) => {
      const n = old.get(k) || document.createElement(to.children[i].nodeName), here = from.children[i];
      if (here !== n) from.insertBefore(n, here || null);
    });
  }
  const a = [...from.childNodes], b = [...to.childNodes];
  b.forEach((n, i) => {
    const o = a[i];
    if (!o) from.appendChild(n);
    else if (o.nodeName !== n.nodeName) from.replaceChild(n, o);
    else if (o.nodeType !== 1) { if (o.nodeValue !== n.nodeValue) o.nodeValue = n.nodeValue; }
    else {
      const typed = o.defaultValue !== undefined && o.type !== "checkbox" && o.type !== "radio" && o.value !== o.defaultValue && o.defaultValue === n.defaultValue; // недописанный ответ не стираем
      for (const { name } of [...o.attributes]) if (name !== "open" && !n.hasAttribute(name)) o.removeAttribute(name);
      for (const { name, value } of [...n.attributes]) if (o.getAttribute(name) !== value) o.setAttribute(name, value);
      morph(o, n);
      if (o.type === "checkbox" || o.type === "radio") o.checked = n.hasAttribute("checked");
      else if (/^(INPUT|SELECT|TEXTAREA)$/.test(o.nodeName) && o.type !== "file" && !typed && o.value !== n.value) o.value = n.value;
    }
  });
  a.slice(b.length).forEach((n) => n.remove());
}
function draw(force) {
  const html = VIEWS[where()](data);
  if (html === shown || (!force && (typing() || dirty()))) return;
  const open = [...page.querySelectorAll("details:not(.draft)")].map((x) => x.open);
  const next = document.createElement("template");
  next.innerHTML = shown = html;
  localize(next.content);
  morph(page, next.content);
  if (!force || force === "keep") page.querySelectorAll("details:not(.draft)").forEach((x, i) => { if (open[i] !== undefined) x.open = open[i]; });
}
async function load(force) {
  clearTimeout(timer);
  const v = where();
  document.querySelectorAll("nav a").forEach((a) => (a.hash === "#" + v ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  let soon = false;
  try {
    const d = await api(URLS[v]);
    if (v !== where()) return;
    data = cache[v] = d;
    draw(force);
    const n = v === "queue" ? d.items.length : v === "today" ? d.queue_count : null;
    if (n !== null) document.getElementById("qcount").textContent = n || "";
    soon = v === "today" ? !!(d.task.running || d.task.queue.length || d.task.fast || d.windows.length) : v === "queue" && [...d.items, ...d.no_form].some((i) => i.writing);
    prepareLetters(d);
  } catch (e) {
    if (!data) page.innerHTML = `<p class="bad">${esc(T(e.message))}</p>`;
    else say(e.message);
  }
  timer = setTimeout(load, soon ? 1500 : v === "profile" ? 60000 : 15000);
}
async function act(fn, ok) {
  try {
    const r = await fn();
    if (ok) say(typeof ok === "function" ? ok(r) : ok);
    await load("keep");
  } catch (e) { say(e.message); }
}
const requeued = (r) => (r.requeued ? `Сохранено. Уйдут в следующий запуск: ${r.requeued}.` : "Сохранено.");
const toBase64 = (f) => new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(",")[1]); r.onerror = no; r.readAsDataURL(f); });

document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.lang) {
    try { localStorage.setItem("jr-lang", d.lang); } catch { /* приватное окно */ }
    api("/api/settings", { lang: d.lang }).catch(() => {}).finally(() => location.reload());
  }
  else if (d.do === "go") act(() => api("/api/go", {}));
  else if (d.do === "preview") showPreview(b);
  else if (d.do === "stop") act(() => api("/api/stop", {}));
  else if (d.do === "sample_done") act(() => api("/api/sample_done", {}), "Спасибо, следующая проверка через неделю.");
  else if (d.drop) {
    const ids = d.drop.split(",").map(Number);
    if (!confirm(T(`Убрать из очереди: ${ids.length}?`))) return;
    act(() => api("/api/bulk", { ids, action: "skip" }), `Убрал: ${ids.length}.`);
  } else if (d.djinniJob) { line = []; lineSize = 0; openDjinni(d.djinniJob, b); }
  else if (d.do === "confirm_all") {
    // берём то, что сейчас в полях: правки человека тоже
    const list = data.items.filter((i) => i.drafted).map((i) => ({ fingerprint: i.id, value: page.querySelector(`form[data-id="${i.id}"] [name=value]`)?.value.trim() })).filter((x) => x.value && !/\[[^\]]{2,80}\]/.test(x.value));
    if (!list.length || !confirm(T(`Подтвердить все черновики: ${list.length}?`))) return;
    b.disabled = true;
    act(async () => { let ok = 0; for (const x of list) { try { await api("/api/question_answer", { ...x, auto_ok: true }); ok++; } catch { /* вопрос уже закрыт */ } } return ok; }, (ok) => `Сохранено ответов: ${ok}.`);
  }
  else if (d.do === "apply_all") applyMany(data.items.filter((i) => i.kind === "job" && CAN.includes(i.action)));
  else if (d.mcp) act(() => api("/api/mcp", { server: d.mcp, action: d.action }), d.action === "connect" ? "Открываю страницу площадки в браузере: разреши доступ." : "Отключил.");
  else if (d.account) act(() => api("/api/account", { site: d.account, action: d.action }), d.action === "connect" ? "Открываю окно. Войди сам и закрой его." : "Выхожу.");
  else if (d.mail) openMail(d.mail, d.ref, b);
  else if (d.reply) act(() => api("/api/reply_done", { message_id: d.reply }), "Убрал из напоминаний.");
  else if (d.open) openAndCopy(d.open);
  else if (d.copy) copyText(jobById(d.copy)?.letter || "").then((ok) => say(ok ? "Письмо скопировано." : "Не получилось скопировать: открой «Прочитать письмо»."));
  else if (d.write) writeLetter(d.write);
  else if (d.note) copyText(data.followups.find((f) => f.job_id === +d.note).draft).then((ok) => { if (ok) { copiedNote.add(+d.note); draw("keep"); } say(ok ? "Текст скопирован. Отправишь, нажми «Отправил»." : "Не получилось скопировать: открой «Текст» и скопируй сам."); });
  else if (d.follow) act(() => api("/api/followup", { job_id: +d.follow, state: d.state }), d.state === "sent" ? "Отметил, больше не напоминаю." : "Убрал из напоминаний.");
  else if (d.job) {
    b.disabled = true;
    picked.delete(+d.job);
    if (d.act === "mark_sent") return act(async () => { await api(`/api/job/${d.job}/mark_sent`, {}); setOpened(+d.job, false); say("Отметил поданным.", d.job, "unsend"); });
    if (d.act === "skip") return act(async () => { await api(`/api/job/${d.job}/skip`, {}); say("Убрал из очереди.", d.job); });
    act(() => api(`/api/job/${d.job}/${d.act}`, {}), { open: "Открываю окно и заполняю форму. Проверь и нажми отправку в нём.", send: "Отправляю. Итог будет в разделе «Сегодня».", misfilter: "Вернул в очередь.", browse: "Открываю в окне программы. Дальше ты; закончишь, закрой окно.", unskip: "Вернул.", unsend: "Отменил, вакансия снова в очереди.", take: "Окно твоё. Закончи анкету и нажми отправку, я увижу." }[d.act]);
  } else if (d.bulk) {
    const chosen = data.items.filter((i) => i.kind === "job" && picked.has(i.id) && (d.bulk === "skip" || CAN.includes(i.action)));
    if (d.bulk === "send") { picked.clear(); return applyMany(chosen); }
    const jobs = chosen.map((i) => i.id);
    if (d.bulk === "skip" && !confirm(T(`Убрать из очереди: ${jobs.length}?`))) return;
    jobs.forEach((i) => picked.delete(i));
    act(() => api("/api/bulk", { ids: jobs, action: "skip" }), `Убрал: ${jobs.length}.`);
  } else if (d.del) { if (confirm(T("Удалить ответ?"))) act(() => api("/api/answers", { key: d.del, delete: true }), "Удалил."); }
  else if (d.cvdel) { if (confirm(T(`Удалить ${d.cvdel}?`))) act(() => api("/api/cv", { name: d.cvdel, delete: true }), "Удалил."); }
  else if (d.gmail) act(() => api("/api/gmail", { action: d.gmail }), "Открываю браузер: дай согласие на чтение почты.");
});
document.addEventListener("change", async (e) => {
  const role = e.target.closest?.("form.filters [name=roles]");  // направление вне IT при пустом списке добавляем к IT, а не вместо него
  if (role?.checked && data?.directions?.some((x) => x.key === role.value && x.group !== "it")) {
    const all = [...role.form.querySelectorAll("[name=roles]")], it = all.find((x) => x.value === "it");
    if (it && !all.some((x) => x !== role && x.checked)) it.checked = true;
  }
  const t = e.target, d = t.dataset;
  if (d.pick) {
    const ids = data.items.filter((i) => i.kind === "job").map((i) => i.id);
    if (d.pick === "all") ids.forEach((i) => (t.checked ? picked.add(i) : picked.delete(i)));
    else t.checked ? picked.add(+d.pick) : picked.delete(+d.pick);
    draw("keep");
  } else if (d.choice) { t.blur(); act(() => api("/api/settings", { [d.choice]: t.value }), "Сохранено."); }
  else if (d.setting) act(() => api("/api/settings", { [d.setting]: t.checked }), "Сохранено.");
  else if (d.outcome) act(() => api("/api/application/" + d.outcome, { outcome: t.value }), "Сохранено.");
  else if (t.id === "outcome") { filter.outcome = t.value; document.getElementById("rows").innerHTML = sentRows(data); }
  else if (t.id === "cv" && t.files[0]) { const f = t.files[0]; act(async () => api("/api/cv", { name: f.name, data: await toBase64(f) }), "Резюме загружено."); }
  else if (t.id === "gclient" && t.files[0]) {
    const text = await t.files[0].text();
    act(async () => { let j; try { j = JSON.parse(text); } catch { throw new Error("Это не JSON-файл из Google Cloud."); } return api("/api/gmail", { action: "client", json: j }); }, "Файл принят, осталось подключить.");
  }
});
document.addEventListener("input", (e) => {
  if (e.target.id === "q") { filter.q = e.target.value; document.getElementById("rows").innerHTML = sentRows(data); }
});
document.addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, v = Object.fromEntries(new FormData(f));
  const send = f.querySelector("button");
  document.activeElement?.blur();
  if (send) send.disabled = true;
  const done = (fn, ok) => act(fn, ok).finally(() => { if (send) send.disabled = false; });
  if (f.dataset.form === "filters") {
    const fd = new FormData(f);
    preview = "";
    done(() => api("/api/settings", { filters: readFilters(f),
      per_company_total: Math.min(50, Math.max(0, Math.trunc(Number(fd.get("per_company") ?? 3)) || 0)),
      max_age_days: Math.min(120, Math.max(1, Number(fd.get("max_age")) || 30)),
      blocked_companies: String(fd.get("blocked") || "").split(",").map((x) => x.trim()).filter(Boolean), filters_done: true }), "Фильтры сохранены. Отсеянное за две недели перепроверяю.");
  } else if (f.dataset.form === "add") done(async () => { const r = await api("/api/add_url", v); f.reset(); return r; }, (r) => r.message || (r.duplicate ? "Эта вакансия уже есть." : `Добавил: ${r.title}, ${r.company}. Уйдёт в следующий запуск.`));
  else if (f.dataset.form === "answer") done(() => api("/api/question_answer", { fingerprint: f.dataset.id, value: v.value, auto_ok: true }), requeued);
  else if (f.dataset.form === "code") done(() => api(`/api/job/${f.dataset.id}/code`, { code: v.code }), "Ввожу код.");
  else if (f.dataset.form === "bank") {
    const auto = f.querySelector("[name=auto]");
    done(() => api("/api/answers", { key: f.dataset.id, question: f.closest("li").querySelector("b").textContent, answer: v.value, ...(auto ? { auto_ok: auto.checked } : {}) }), requeued);
  } else if (f.dataset.form === "profile") {
    const { facts, ...all } = v;
    const fields = Object.fromEntries(Object.entries(all).filter(([k]) => f.elements[k].value !== f.elements[k].defaultValue));
    done(() => api("/api/profile", { fields, ...(facts !== data.facts ? { facts } : {}) }), "Профиль сохранён.");
  }
});
window.addEventListener("hashchange", () => {
  data = cache[where()] ?? null; shown = ""; page.innerHTML = data ? "" : `<p class="dim">${T("Загружаю…")}</p>`; window.scrollTo(0, 0);
  if (data) draw(true);
  load(true);
});
load(true);
api(URLS.sent).then((d) => (cache.sent ??= d)).catch(() => {}); // «Отклики» готовы до первого клика

// переключатель языка и перевод того, что уже лежит в index.html
localize(document.body);
api("/api/settings", { lang: LANG }).catch(() => {}); // Telegram и ИИ говорят на том же языке
document.querySelectorAll("[data-lang]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lang === LANG)));
