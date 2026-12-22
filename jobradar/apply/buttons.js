(kind) => {
  // Находит кнопку по назначению: submit (отправить заявку), next (следующий шаг), apply (открыть форму). Помечает её data-jr-btn.
  const RX = {
    submit: /^(submit|send)( (my|your|the))?( job)?( application| resume| now| form)?$|^(submit|send) (application|your application)|^apply( now| for this (job|position|role))?$|^complete application$|^(відправити|надіслати|подати)|^(отправить|откликнуться)|^(bewerbung|jetzt) (ab|be)|^absenden$|^bewerbung (abschicken|absenden|senden)|^(wyślij|aplikuj)|^(envoyer|postuler)|^(enviar|solicitar)|^(verzend|verstuur|solliciteer)|^skicka|^αποστολή|^invia/i,
    next: /^(next|continue|next step|save (and|&) continue|далее|продовжити|weiter)$/i,
    apply: /^(apply|apply (now|here|online|today|for (this|the) (job|role|position|vacancy)|to (this )?(job|position))|i.?m interested|start application|відгукнутися|податися|jetzt bewerben|solliciteer( nu)?|bewerben)$/i,
  }[kind];
  // вход, поиск, подписка, загрузка файла, соцсети: никогда не «отправить»
  const BAD = /log ?in|sign ?(in|up)|search|subscribe|filter|cookie|accept|upload|attach|linkedin|google|indeed|facebook|with |share|save job|back|cancel|войти|увійти|anmelden|connect/i;
  const BADFORM = /search|login|auto_join|connect|subscribe|newsletter|sign_?in|session/i;
  document.querySelectorAll('[data-jr-btn]').forEach(e => e.removeAttribute('data-jr-btn'));
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const text = e => ((e.innerText || e.value || e.getAttribute('aria-label') || '') + '').replace(/\s+/g, ' ').trim();
  const best = [];
  for (const e of document.querySelectorAll('button, input[type=submit], input[type=button], a, [role=button]')) {
    if (!vis(e) || e.closest('nav, header, footer, [role=navigation], [id*=cookie i], [class*=cookie i]')) continue;
    const t = text(e), form = e.closest('form');
    if (!t || t.length > 60 || BAD.test(t)) continue;
    const named = RX.test(t);
    const isSubmit = kind === 'submit' && e.type === 'submit' && e.tagName !== 'A' && form;
    if (!named && !isSubmit) continue;
    if (kind === 'submit') {
      if (form && BADFORM.test((form.getAttribute('action') || '') + ' ' + form.id + ' ' + form.className)) continue;
      if (e.tagName === 'A' && !(form && (!e.getAttribute('href') || e.getAttribute('href').startsWith('#')))) continue;  // ссылка «Apply» уводит со страницы
    }
    const fields = form ? form.querySelectorAll('input:not([type=hidden]):not([type=submit]), textarea, select').length : 0;
    const contact = form && form.querySelector('input[type=file], input[type=email], input[type=tel], textarea') ? 1 : 0;
    if (kind === 'submit' && form && !contact && fields < 2) continue;
    best.push([(named ? 4 : 0) + contact * 3 + (e.type === 'submit' ? 1 : 0), best.length, e, t]);
  }
  if (!best.length) return null;
  best.sort((a, b) => b[0] - a[0] || (kind === 'apply' ? a[1] - b[1] : b[1] - a[1]));
  best[0][2].setAttribute('data-jr-btn', kind);
  return best[0][3];
}
