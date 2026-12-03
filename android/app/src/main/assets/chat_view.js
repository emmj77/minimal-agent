/* chat_view.js — LE chat, dessiné une seule fois.
   Le poste et le téléphone exécutent ce fichier : même bulle, même raisonnement, mêmes icônes.
   Règles : le raisonnement d'abord (texte nu, sans titre ni cadre, quatre lignes qu'un clic déplie),
   la réponse ensuite, deux icônes dessous. Moi à droite, LA à gauche. */
(function () {
  'use strict';

  const ICON = {
    play: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M3.2 1.6l6.9 4.4-6.9 4.4z" fill="currentColor"/></svg>',
    stop: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><rect x="2.6" y="2.6" width="6.8" height="6.8" rx="1.3" fill="currentColor"/></svg>',
    copy: '<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><rect x="1.4" y="1.4" width="6.6" height="6.6" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.15"/><path d="M4.2 10.6h4.4a1.8 1.8 0 0 0 1.8-1.8V4.4" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linecap="round"/></svg>'
  };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  // mdLite: le texte tel quel, sauf un tableau markdown — la seule chose qu'un fil ne sait pas dire.
  function mdLite(text) {
    const raw = String(text == null ? '' : text);
    if (raw.indexOf('|') === -1) return null;
    const lines = raw.split('\n');
    const out = [];
    let plain = [];
    const flush = () => {
      if (plain.length) { out.push('<span class="plain">' + esc(plain.join('\n')) + '</span>'); plain = []; }
    };
    for (let i = 0; i < lines.length; i += 1) {
      const head = lines[i].trim();
      const bar = (lines[i + 1] || '').trim();
      if (head.indexOf('|') === -1 || !/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?$/.test(bar)) {
        plain.push(lines[i]);
        continue;
      }
      flush();
      const cells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
      const aligns = cells(bar).map((c) => (c.startsWith(':') && c.endsWith(':') ? 'center'
        : c.endsWith(':') ? 'right' : c.startsWith(':') ? 'left' : ''));
      const html = ['<table class="md-table"><thead><tr>'];
      cells(head).forEach((c, k) => html.push('<th' + (aligns[k] ? ' style="text-align:' + aligns[k] + '"' : '') + '>' + esc(c) + '</th>'));
      html.push('</tr></thead><tbody>');
      let j = i + 2;
      for (; j < lines.length; j += 1) {
        const row = lines[j].trim();
        if (!row || row.indexOf('|') === -1) break;
        html.push('<tr>');
        cells(row).forEach((c, k) => html.push('<td' + (aligns[k] ? ' style="text-align:' + aligns[k] + '"' : '') + '>' + esc(c) + '</td>'));
        html.push('</tr>');
      }
      html.push('</tbody></table>');
      out.push(html.join(''));
      i = j - 1;
    }
    flush();
    return out.join('');
  }

  // thinkWrap: le raisonnement, texte nu — aucun repli. Long, il défile dans sa propre fenêtre
  // et suit sa fin pendant le flux : c'est lui qui avance, pas la page.
  function thinkWrap(text, live) {
    const wrap = el('div', live ? 'think-wrap live' : 'think-wrap', '');
    const line = el('div', 'think-line', String(text == null ? '' : text));
    wrap.appendChild(line);
    return wrap;   // pas de fenetre interne : le raisonnement pousse le fil, qui suit sa fin

  }

  function thoughtsOf(raw) {
    const beads = Array.isArray(raw && raw.steps) ? raw.steps : [];
    return beads.filter((b) => b && b.kind === 'thinking' && b.text)
      .map((b) => String(b.text).trim()).filter(Boolean).join('\n\n');
  }

  /* msgNode(raw, hooks)
     raw   : {role, text, steps, audio, key}
     hooks : {take(raw) -> nom de prise, speak(raw, bouton, prise), copy(texte), toast(mot, nature)} */
  function msgNode(raw, hooks) {
    const h = hooks || {};
    const role = raw && raw.role === 'user' ? 'user' : 'bot';
    const text = String((raw && raw.text) == null ? '' : raw.text).replace(/\s+$/, '');
    const box = el('div', 'msg ' + role, '');

    const thoughts = thoughtsOf(raw);
    if (thoughts) box.appendChild(thinkWrap(thoughts, false));

    const body = el('div', role === 'user' ? 'bubble' : 'bubble-bot md', '');
    if (role === 'user') {
      body.textContent = text;
    } else {
      const table = mdLite(text);
      if (table) body.innerHTML = table;
      else body.textContent = text;
    }
    box.appendChild(body);

    if (role !== 'user') {
      const tools = el('div', 'msg-tools', '');
      const held = typeof h.take === 'function' ? String(h.take(raw) || '') : '';

      const again = el('button', 'icon-btn', '');
      again.type = 'button';
      again.title = 'écouter';
      again.innerHTML = ICON.play;          // el() pose du texte : l'icône s'écrit en html
      again.addEventListener('click', () => {
        if (typeof h.speak === 'function') h.speak(raw, again, held);
      });

      const copy = el('button', 'icon-btn', '');
      copy.type = 'button';
      copy.title = 'copier';
      copy.innerHTML = ICON.copy;
      copy.addEventListener('click', () => {
        const done = typeof h.copy === 'function' ? h.copy(text) : false;
        if (typeof h.toast === 'function') h.toast(done ? 'copié' : 'copie refusée', done ? 'ok' : 'ko');
      });

      tools.appendChild(again);
      tools.appendChild(copy);
      box.appendChild(tools);
    }
    return box;
  }

  window.ChatView = { ICON: ICON, el: el, esc: esc, mdLite: mdLite, thinkWrap: thinkWrap, msgNode: msgNode };
}());
