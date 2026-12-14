// Runs only in the visible Discord child. Each call acts on its current, user-facing controls.
function discordAccountUi(action, commit = false) {
  if (location.origin !== 'https://discord.com') return { kind: 'loading' };
  if (/^\/(?:login|register|verify|authorize|oauth2|mfa)(?:\/|$)/.test(location.pathname)) return { kind: 'login' };
  if (!location.pathname.startsWith('/channels/')) return { kind: 'loading' };
  if (document.querySelector('input[type="password"]')) return { kind: 'login' };
  if (document.hidden) return action.op === 'openSearch' ? { kind: 'loading' }
    : { kind: 'error', message: 'Discord 보조 창을 표시해 주세요.' };

  const visible = el => {
    if (!el || el.closest('[inert],[aria-hidden="true"]') || getComputedStyle(el).visibility === 'hidden') return false;
    const bounds = el.getBoundingClientRect();
    return bounds.width > 0 && bounds.height > 0;
  };
  const all = (root, selector) => Array.from(root.querySelectorAll(selector)).filter(visible);
  const clean = value => (value || '').replace(/[\u200b-\u200f\ufeff]/g, '').trim();
  const key = value => clean(value).normalize('NFKC').replace(/^@/, '').replace(/\s+/g, ' ').toLowerCase();
  const label = el => clean(el?.getAttribute('aria-label') || el?.innerText);
  const fail = message => ({ kind: 'error', message });
  const wait = { kind: 'waiting' };
  const dialog = all(document, '[role="dialog"],dialog[open]').at(-1);
  const quickLabel = /quick.?switch|빠른 전환|이동할 위치|어디로 이동|where would you like to go/i;
  const input = all(dialog || document, 'input:not([type=password])').find(el =>
    quickLabel.test([el.getAttribute('aria-controls'), el.getAttribute('aria-label'), el.placeholder,
      dialog?.getAttribute('aria-label'), dialog?.querySelector('h1,h2')?.textContent].join(' ')));
  const typeInput = (el, text) => {
    el.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, text);
    el.dispatchEvent(new Event('input', { bubbles: true }));
  };
  function keyboard(el, value, code, keyCode, ctrlKey = false) {
    for (const type of ['keydown', 'keyup']) {
      el.dispatchEvent(new KeyboardEvent(type, { key: value, code, keyCode, which: keyCode,
        ctrlKey, bubbles: true, cancelable: true, composed: true }));
    }
  }
  const options = () => {
    if (!input || input.value !== '@' + action.query) return [];
    const list = document.getElementById(input.getAttribute('aria-controls') || '') || dialog;
    if (!list) return [];
    return all(list, '[role="option"]').filter(el => el.getAttribute('aria-disabled') !== 'true').map(el => {
      const lines = clean(el.innerText).split(/[\n\t]+/).map(clean).filter(Boolean);
      const accessible = clean(el.getAttribute('aria-label'));
      const parts = all(el, 'span,div').filter(part => part.childElementCount === 0)
        .map(part => clean(part.innerText)).filter(Boolean);
      const names = [...new Set([...lines, ...parts, accessible, ...lines.flatMap(s => s.match(/@[\p{L}\p{N}._-]+/gu) || [])])]
        .filter(s => s && s.length <= 100);
      const text = lines.join(' · ') || accessible;
      return { el, names, label: text.slice(0, 170), key: JSON.stringify([el.id, text]).slice(0, 550) };
    }).filter(row => row.names.some(s => key(s).includes(key(action.query))) && !row.label.startsWith('#'));
  };
  const conversation = () => {
    const channelId = /^\/channels\/@me\/([1-9]\d{0,19})\/?$/.exec(location.pathname)?.[1];
    if (!channelId || dialog || input) return null;
    const editors = all(document, 'form [contenteditable="true"][role="textbox"], main [data-slate-editor="true"][role="textbox"], [role="main"] [data-slate-editor="true"][role="textbox"]');
    if (editors.length !== 1) return null;
    const editor = editors[0];
    const form = editor.closest('form') || editor.parentElement;
    const hints = Array.from(form.querySelectorAll('[data-slate-placeholder],[data-placeholder]'));
    const descriptions = [editor.getAttribute('aria-label'), editor.getAttribute('aria-placeholder'),
      ...hints.flatMap(el => [el.getAttribute('data-placeholder'), el.textContent])];
    const name = descriptions.map(value => {
      const description = clean(value);
      return clean(description.match(/^(?:message|send (?:a )?message to)\s+@(.+)$/i)?.[1]
        || description.match(/^@(.+?)(?:\s*님)?\s*(?:에게|한테|에)\s*(?:메[시세]지|DM)/iu)?.[1]
        || description.match(/^(?:메[시세]지(?:\s*보내기)?|대화)\s+@(.+)$/u)?.[1]);
    }).find(Boolean);
    // An individual DM has an @recipient composer. A server, group, or unidentified editor is never a target.
    if (!name || name.includes(',') || name.length > 100 || all(document, 'main header [aria-label], [role="main"] header [aria-label]')
      .some(el => /group DM|edit group name|그룹 DM|그룹 이름 변경/i.test(el.getAttribute('aria-label')))) return null;
    return { channelId, name, editor };
  };
  const editorText = el => {
    const content = el.cloneNode(true);
    for (const hint of content.querySelectorAll('[data-slate-placeholder]')) hint.remove();
    // During an edit Slate can leave the newly typed characters inside its former empty leaf.
    for (const leaf of content.querySelectorAll('[data-slate-zero-width]')) {
      leaf.textContent = leaf.textContent.replace(/[\uFEFF\u200B]/g, '');
    }
    const rows = Array.from(content.querySelectorAll('[data-slate-node="element"]')).filter(r => !r.querySelector('[data-slate-node="element"]'));
    const raw = content.textContent || '';
    const lines = rows.map(r => r.textContent || '');
    return (lines.length && lines.join('') === raw ? lines.join('\n') : raw).replace(/\r\n/g, '\n');
  };
  if (action.op === 'openSearch') {
    if (input) return { kind: 'opened' };
    if (dialog) return fail('Discord에 열린 대화상자를 먼저 닫아 주세요.');
    if (!document.querySelector('nav,[role="navigation"],[data-list-id],main form')) return { kind: 'loading' };
    const trigger = all(document, 'button,[role="button"]').find(el =>
      /^(?:find or start a conversation|대화(?:를)?\s*(?:찾기|찾거나|검색)\s*(?:또는\s*)?(?:시작(?:하기)?|시작하세요))/iu.test(label(el)));
    if (trigger) trigger.click();
    else keyboard(document.activeElement || document.body, 'k', 'KeyK', 75, true);
    return { kind: 'opened' };
  }
  if (action.op === 'type') {
    if (!input) return wait;
    typeInput(input, '@' + action.query);
    return { kind: 'typed' };
  }
  if (action.op === 'search') {
    if (!input || input.value !== '@' + action.query) return fail('Discord 검색창이 바뀌었어요. 다시 말씀해 주세요.');
    const rows = options();
    if (action.refresh && !rows.length) {
      // Refresh the same search once after Discord loads its contact list on a cold launch.
      typeInput(input, '@');
      queueMicrotask(() => {
        if (input.isConnected && input.value === '@' && document.activeElement === input) typeInput(input, '@' + action.query);
      });
    }
    return { kind: 'results', more: rows.length > 10, choices: rows.slice(0, 10).map(({ key: id, label: text, names }) => ({ key: id, label: text, names })) };
  }
  if (action.op === 'pick') {
    const matches = options().filter(row => row.key === action.choice);
    if (matches.length !== 1) return fail('Discord 검색 결과가 바뀌었어요. 이름을 다시 말씀해 주세요.');
    const oldChannel = /^\/channels\/@me\/(\d+)\/?$/.exec(location.pathname)?.[1] || '';
    const link = matches[0].el.closest('a[href]') || matches[0].el.querySelector('a[href]');
    const expectedChannel = /^\/channels\/@me\/(\d+)\/?$/.exec(link?.getAttribute('href') || '')?.[1] || '';
    matches[0].el.click();
    return { kind: 'picked', oldChannel, expectedChannel };
  }
  const dm = conversation();
  if (action.op === 'current') return dm ? { kind: 'ready', channelId: dm.channelId, name: dm.name } : wait;
  if (!dm || dm.channelId !== action.channelId || key(dm.name) !== key(action.name)) {
    return fail('보조 창의 DM 상대가 바뀌었어요. 받는 사람부터 다시 확인해 주세요.');
  }
  const form = dm.editor.closest('form') || dm.editor.parentElement;
  const history = () => all(document, '[data-list-id="chat-messages"],[role="log"],ol[aria-label]').find(el =>
    el.matches('[data-list-id="chat-messages"],[role="log"]') || /messages|메[시세]지/i.test(label(el)));
  const messageId = el => /^message-content-([1-9]\d{0,19})$/.exec(el.id)?.[1];
  const messageNodes = () => { const log = history(); return log ? Array.from(log.querySelectorAll('[id^="message-content-"]')) : []; };
  if (action.op === 'submit') {
    const expected = action.content.replace(/\r\n/g, '\n');
    const existing = editorText(dm.editor);
    if ((!commit && existing.trim() && existing !== expected) || Array.from(form.querySelectorAll('input[type=file]')).some(el => el.files?.length)
      || all(form, '[aria-label],[title]').some(el => /cancel reply|(?:remove|delete) attachment|cancel edit|답장 취소|첨부\s*파일 (?:제거|삭제)|수정 취소|편집 취소/i.test((el.getAttribute('aria-label') || '') + ' ' + (el.title || '')))
      || all(form, '[class*="uploadContainer"] [class*="filename"],[class*="attachmentArea"] [role="listitem"],[class*="replyBar"]').length) {
      return fail('이 DM에 작성 중인 내용이 있어요. 보조 창에서 먼저 확인해 주세요.');
    }
    if (!commit) {
      dm.editor.focus();
      if (document.activeElement !== dm.editor) return fail('Discord 메시지 입력칸을 선택하지 못했어요.');
      if (existing !== expected) {
        // Slate's normal paste handler updates its editor model, including multiline content.
        let handled = false;
        if (dm.editor.hasAttribute('data-slate-editor') && typeof DataTransfer === 'function') {
          const data = new DataTransfer();
          data.setData('text/plain', expected);
          handled = !dm.editor.dispatchEvent(new ClipboardEvent('paste', {
            clipboardData: data, bubbles: true, cancelable: true, composed: true,
          }));
        }
        if (!handled && !editorText(dm.editor).trim()) document.execCommand('insertText', false, expected);
      }
      return { kind: 'prepared' };
    }
    if (existing !== expected) return { kind: 'settling' };
    if (document.activeElement !== dm.editor) return fail('Discord 입력 위치가 바뀌었어요. 보조 창에서 문구를 확인해 주세요.');
    // Only inspect the IDs of existing rows. Confirmation may examine new rows after this point.
    let before = '0';
    for (const el of messageNodes()) { const id = messageId(el); if (id && BigInt(id) > BigInt(before)) before = id; }
    // A single explicit user confirmation activates a single visible send control.
    const send = all(form, 'button,[role="button"]').find(el =>
      /^(?:send message|send|메[시세]지 (?:보내기|전송)|전송|보내기)$/iu.test(label(el)) && !el.disabled);
    if (send) send.click();
    else if (action.content.startsWith('/') && all(document, '[role="listbox"],[role="menu"]').length) {
      return fail('Discord에서 명령어 선택창이 열렸어요. 입력된 문구를 보조 창에서 확인해 주세요.');
    } else keyboard(dm.editor, 'Enter', 'Enter', 13);
    return { kind: 'submitted', before };
  }
  if (action.op === 'check') {
    const draft = editorText(dm.editor);
    if (draft.trim()) return draft === action.content ? { kind: 'inEditor' } : wait;
    const recent = messageNodes().filter(el => {
      const id = messageId(el);
      if (!id || BigInt(id) <= BigInt(action.before) || !visible(el)) return false;
      const created = Number((BigInt(id) >> 22n) + 1420070400000n);
      const age = Date.now() - created;
      return age >= -60000 && age <= 60000;
    });
    const deliveryFailed = /your message could not be delivered|failed to send message|메[시세]지를 (?:보낼|전송할|전달할) 수 없|메[시세]지가 전달되지 않았|전송에 실패/i;
    if (recent.some(el => deliveryFailed.test(el.innerText || '') && el.innerText !== action.content))
      return fail('Discord에서 메시지를 전달할 수 없다고 표시했어요. 보조 창에서 안내를 확인해 주세요.');
    const match = recent.find(el => {
      const row = el.closest('li,[role="listitem"]') || el.parentElement;
      if (row?.matches('[aria-busy="true"],[class*="isFailed"],[class*="isSending"]')
        || row?.querySelector('[aria-busy="true"],[role="alert"],[class*="isFailed"],[class*="isSending"],[class*="sendFailed"]')
        || /failed to send|could not be delivered|전송하지 못|전송 실패/i.test(row?.innerText || '')) return false;
      if ((el.innerText || '').replace(/\r\n/g, '\n') !== action.content) return false;
      // In a 1:1 DM the other participant can send the same words. Check the row's author as well.
      const edit = row?.querySelector('[aria-label="Edit Message" i],[aria-label="메시지 수정"],[aria-label="메시지 편집"]');
      if (edit) return true;
      const item = el.closest('[aria-labelledby*="message-username-"]');
      const authorId = item?.getAttribute('aria-labelledby')?.split(/\s+/).find(id => id.startsWith('message-username-'));
      const author = row?.querySelector('[id^="message-username-"]') || (authorId && document.getElementById(authorId));
      const display = clean(author?.innerText);
      return !!display && key(display) !== key(dm.name);
    });
    return match ? { kind: 'shown', messageId: messageId(match) } : wait;
  }
  return fail('Discord 동작을 확인할 수 없어요.');
}
