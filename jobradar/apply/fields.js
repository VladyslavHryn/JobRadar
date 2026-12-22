() => {
  // Собирает поля формы: метка, тип, обязательность, варианты. Каждому элементу ставит data-jr.
  const txt = s => (s || '').replace(/\s+/g, ' ').trim();
  const vis = el => {
    if (el.type === 'file') return true;  // file-инпуты часто скрыты за кнопкой
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') {
      // радио/чекбоксы бывают спрятаны, но их label видим
      if ((el.type === 'radio' || el.type === 'checkbox') && el.id) {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (l) { const lr = l.getBoundingClientRect(); return lr.width > 0 && lr.height > 0; }
      }
      const l = el.closest('label');
      if (l) { const lr = l.getBoundingClientRect(); return lr.width > 0 && lr.height > 0; }
      return false;
    }
    if (r.width > 0 && r.height > 0) return true;
    // скрытый нативный radio/checkbox (opacity:0, 0x0): считаем видимым, только если виден его контейнер
    if (el.type === 'radio' || el.type === 'checkbox') {
      const p = el.parentElement;
      return !p || (p.checkVisibility ? p.checkVisibility() : p.getClientRects().length > 0);
    }
    return false;
  };
  const ownLabel = el => {
    let t = '';
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) t = txt(l.innerText);
    }
    if (!t && el.getAttribute('aria-labelledby')) {
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(id => {
        const n = document.getElementById(id); return n ? txt(n.innerText) : '';
      }).join(' ');
    }
    if (!t && el.getAttribute('aria-label')) t = txt(el.getAttribute('aria-label'));
    if (!t) { const l = el.closest('label'); if (l) t = txt(l.innerText); }
    return t;
  };
  const ariaGroupLabel = el => {
    let p = el.parentElement;
    for (let i = 0; i < 2 && p; i++, p = p.parentElement) {
      const lb = p.getAttribute('aria-labelledby');
      if (lb) { const t = lb.split(/\s+/).map(id => txt(document.getElementById(id)?.innerText)).join(' ').trim(); if (t) return t; }
      if (p.getAttribute('aria-label')) return txt(p.getAttribute('aria-label'));
    }
    return '';
  };
  const groupLabel = el => {
    const ag = ariaGroupLabel(el);
    if (ag) return ag;
    const fs = el.closest('fieldset');
    // legend общего раздела («3. Questions») не вопрос: берём её, только если в разделе нет других полей
    if (fs && [...fs.querySelectorAll('input:not([type=hidden]), select, textarea')].every(c => c === el || (el.name && c.name === el.name) || c.type === el.type && !el.name)) { const lg = fs.querySelector('legend'); if (lg && txt(lg.innerText)) return txt(lg.innerText); }
    const rg = el.closest('[role="radiogroup"],[role="group"]');
    if (rg) {
      const lb = rg.getAttribute('aria-labelledby');
      if (lb) { const n = document.getElementById(lb.split(/\s+/)[0]); if (n) return txt(n.innerText); }
      if (rg.getAttribute('aria-label')) return txt(rg.getAttribute('aria-label'));
    }
    return containerLabel(el, true);
  };
  const containerLabel = (el, skipOwn) => {
    // блок одного вопроса (Ashby и похожие): подпись внутри него точно относится к этому полю
    const entry = el.closest('[data-field-path], [class*="fieldEntry"], [class*="field-entry"], .application-question');
    if (entry) {
      const l = entry.querySelector('label, legend, [class*="question-title"], .application-label');
      if (l && !l.contains(el) && txt(l.innerText)) return txt(l.innerText).slice(0, 599);
    }
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      // В контейнере есть чужие поля: метка в нём может принадлежать соседу (так «Full name» доставался select'у). Выше не идём.
      const others = [...p.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')]
        .filter(c => c !== el && c.tabIndex !== -1 && !el.contains(c) && !c.contains(el) && !(el.name && c.name === el.name)
                     && !c.closest('[class*="select__"], [class*="Select-"], [role="listbox"]'));
      if (others.length) return '';
      const cands = p.querySelectorAll('label, legend, [class*="label"], [class*="Label"], [class*="question"], [class*="title"], .application-label, h3, h4, p');
      for (const l of cands) {
        if (l.contains(el)) continue;
        if (skipOwn && l.tagName === 'LABEL' && l.htmlFor && document.getElementById(l.htmlFor)?.type?.match(/radio|checkbox/)) continue;
        if (skipOwn && l.querySelector('input[type=radio],input[type=checkbox]')) continue;
        const t = txt(l.innerText);
        if (t && t.length < 600) return t;
      }
    }
    return '';
  };
  const isReq = (el, label) => {
    if (el.required || el.getAttribute('aria-required') === 'true') return true;
    if (/\*\s*$|\*\s*\(|^\*|\(required\)|required/i.test(label || '')) return true;
    let p = el.parentElement;
    for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
      if (p.querySelector('.asterisk, .required, [class*="required"], [aria-label="required"]')) {
        const a = p.querySelector('.asterisk, .required, [class*="required"]');
        if (a && !a.contains(el)) return true;
      }
    }
    return false;
  };

  const out = [];
  const groups = {};
  let n = 0;
  const els = document.querySelectorAll('input, textarea, select, [role="combobox"]:not(input), [contenteditable="true"], ' +
    '[role="checkbox"]:not(input), [role="radio"]:not(input), [role="switch"]:not(input), button[aria-pressed]');
  for (const el of els) {
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role');
    const custom = tag !== 'input' && (role === 'checkbox' || role === 'radio' || role === 'switch' || (tag === 'button' && el.hasAttribute('aria-pressed')));
    let type = custom ? ((role === 'radio' || tag === 'button') ? 'radio' : 'checkbox') : (tag === 'input' ? (el.type || 'text').toLowerCase() : tag);
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    if (el.matches(':disabled') || el.readOnly && type !== 'file' && el.getAttribute('role') !== 'combobox') continue;
    if (!vis(el)) continue;
    if (el.closest('[aria-hidden="true"]') && type !== 'file') continue;
    // скрытый дублёр кнопок «Да/Нет»: значение ставят кнопки
    if (tag === 'input' && type === 'checkbox' && el.tabIndex === -1 && el.parentElement?.querySelector('button[aria-pressed]')) continue;
    if (!el.dataset.jr) el.dataset.jr = 'f' + (++n) + '_' + Math.random().toString(36).slice(2, 6);
    const id = el.dataset.jr;
    if (type === 'radio' || type === 'checkbox') {
      let name = el.name || ('__' + id);
      if (custom && tag === 'button' && el.parentElement) {  // Yes/No-кнопки: группа = родитель
        if (!el.parentElement.dataset.jrg) el.parentElement.dataset.jrg = 'g' + (++n);
        name = '__btn_' + el.parentElement.dataset.jrg;
      }
      const rg = custom && role === 'radio' && el.closest('[role="radiogroup"]');
      if (rg) {  // варианты одного вопроса (Workable): группа = radiogroup
        if (!rg.dataset.jrg) rg.dataset.jrg = 'g' + (++n);
        name = '__rg_' + rg.dataset.jrg;
      }
      let opt = ownLabel(el) || (custom ? txt(el.innerText) : '') || txt(el.value);
      if (rg) {  // подпись варианта часто склеена с вопросом: «Есть виза? YES»
        const q = groupLabel(el);
        if (q && opt.startsWith(q) && opt.length > q.length) opt = txt(opt.slice(q.length));
      }
      if (/^(on|true|1)?$/.test(opt)) {  // подписи нет: берём текст ближайшего блока, где это поле единственное
        for (let p = el.parentElement, i = 0; p && i < 4; i++, p = p.parentElement) {
          if (p.querySelectorAll('input:not([type=hidden]), select, textarea').length > 1) break;
          const t = txt(p.innerText);
          if (t) { opt = t.slice(0, 400); break; }
        }
      }
      if (!groups[name]) {
        groups[name] = { id, ids: [], type, name, label: groupLabel(el), options: [], required: false };
        out.push(groups[name]);
      }
      const g = groups[name];
      g.ids.push(id);
      g.options.push(opt);
      g.required = g.required || isReq(el, g.label);
      continue;
    }
    const combo = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list' ||
                  !!el.closest('[class*="select__control"], [class*="Select-control"], [class*="select-shell"]');
    let label = ownLabel(el) || containerLabel(el, false) || txt(el.placeholder || el.name || '');
    const f = {
      id, type: combo && tag !== 'select' ? 'combobox' : type, tag, name: el.name || '', label: label.slice(0, 500),
      required: isReq(el, label), maxlength: el.maxLength > 0 ? el.maxLength : null,
      placeholder: el.placeholder || '', value: type === 'file' ? (el.files && el.files.length ? 'set' : '') : (el.value || ''),
      accept: el.accept || '', options: [], controls: el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || '',
    };
    if (tag === 'select') f.options = [...el.options].map(o => txt(o.text)).filter(Boolean);
    out.push(f);
  }
  for (const g of out) {  // одиночный чекбокс/radio: метка внутри собственного <label> -> берём её как вопрос
    if ((g.type === 'checkbox' || g.type === 'radio') && !g.label && g.options && g.options.length === 1) g.label = g.options[0];
  }
  return out;
}
