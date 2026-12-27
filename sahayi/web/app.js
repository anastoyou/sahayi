'use strict';

const $ = id => document.getElementById(id);
const token = location.hash.slice(1) || sessionStorage.getItem('token') || '';
sessionStorage.setItem('token', token);
history.replaceState(null, '', '/');

let state = null;
let conversation = null;
let busy = false;
let recording = 'off';
let audio = null;
let speechNumber = 0;

const EXAMPLES = [
  'Open Notepad and type a short greeting',
  'എന്റെ കമ്പ്യൂട്ടറിൽ എത്ര സ്ഥലം ബാക്കിയുണ്ട്?',
  'Volume 30% ആക്കൂ',
];

async function api(method, path, body) {
  const response = await fetch('/api/' + path, {
    method,
    headers: {'X-Sahayi-Token': token, 'Content-Type': 'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Check the values and try again.');
  }
  return response;
}
const getJson = async (method, path, body) => (await api(method, path, body)).json();

let noticeTimer;
function notice(text) {
  $('notice').textContent = text;
  $('flyout-text').textContent = text;
  $('notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 8000);
}
const attempt = action => async event => {
  try { await action(event); } catch (error) { notice(error.message); }
};

// Messages

function append(element) {
  const box = $('messages');
  box.querySelector('.welcome')?.remove();
  const nearEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 150;
  box.append(element);
  if (nearEnd) box.scrollTop = box.scrollHeight;
}

function addStep(item) {
  const step = make('details', 'step running');
  step.dataset.call = item.id;
  step.append(make('summary', '', toolLabel(item.tool)));
  if (Object.keys(item.arguments).length)
    step.append(make('pre', '', JSON.stringify(item.arguments, null, 2)));
  append(step);
  return step;
}

function finishStep(step, item) {
  step.className = 'step ' + (item.ok ? 'done' : 'failed');
  step.firstChild.textContent = toolLabel(item.tool) + (item.ok ? ' ✓' : ' – did not work');
  step.append(make('pre', '', item.summary));
}

function show(item) {
  if (item.type === 'tool') {
    finishStep(addStep(item), item);
    return;
  }
  const message = make('div', 'message ' + item.type);
  if (item.type === 'user') message.append(make('span', '', item.text));
  else addFormatted(message, item.text);
  if (item.type === 'reply') {
    const read = make('button', 'read quiet', 'Read aloud');
    read.onclick = attempt(() => speak(item.text));
    message.append(read);
  }
  append(message);
}

function showWelcome() {
  const box = make('div', 'welcome');
  const ready = state.providers[state.settings.provider];
  box.append(make('h1', '', 'നമസ്കാരം! How can I help?'));
  if (ready.needs_key && !ready.has_key) {
    box.append(make('p', '', `Add your ${ready.label} API key to get started.`));
    const button = make('button', 'primary', 'Open settings');
    button.onclick = attempt(openSettings);
    box.append(button);
  } else {
    box.append(make('p', '', 'Type or speak in English, Malayalam, or both.'));
    const examples = make('div', 'examples');
    for (const text of EXAMPLES) {
      const button = make('button', '', text);
      button.onclick = () => { $('input').value = text; resizeInput(); $('input').focus(); };
      examples.append(button);
    }
    box.append(examples);
  }
  if (state.phone) {
    const card = make('div', 'phone-card');
    box.append(card);
    attempt(() => renderPhone(card))();
  }
  $('messages').replaceChildren(box);
}

// Chats

function renderChats() {
  $('chats').replaceChildren(...state.conversations.map(chat => {
    const row = make('div', 'chat' + (chat.id === conversation ? ' active' : ''));
    const open = make('button', '', chat.title);
    open.title = chat.title;
    open.onclick = attempt(() => openChat(chat.id));
    const remove = make('button', '', '×');
    remove.setAttribute('aria-label', 'Delete chat: ' + chat.title);
    remove.onclick = attempt(async () => {
      if (!confirm('Delete this chat permanently?')) return;
      await api('DELETE', 'conversations/' + chat.id);
      if (chat.id === conversation) newChat();
      await refresh();
    });
    row.append(open, remove);
    return row;
  }));
}

async function refresh() {
  state = await getJson('GET', 'state');
  renderChats();
}

function newChat() {
  conversation = null;
  stopSpeaking();
  showWelcome();
  renderChats();
  document.body.classList.remove('show-chats');
  $('input').focus();
}

async function openChat(id) {
  const items = await getJson('GET', 'conversations/' + id);
  conversation = id;
  stopSpeaking();
  $('messages').replaceChildren();
  items.forEach(show);
  $('messages').scrollTop = $('messages').scrollHeight;
  renderChats();
  document.body.classList.remove('show-chats');
}

// Voice

function stopSpeaking() {
  speechNumber += 1;
  if (audio) {
    audio.pause();
    URL.revokeObjectURL(audio.src);
    audio = null;
  }
}

// The first sentence is spoken at once, while the next part is being prepared.
function speechParts(text) {
  const parts = [];
  for (const sentence of text.replace(/```[^]*?(```|$)/g, ' ').split(/(?<=[.!?])\s+|\n+/)) {
    if (!sentence.trim()) continue;
    if (parts.length > 1 && parts.at(-1).length + sentence.length < 250) parts[parts.length - 1] += ' ' + sentence;
    else parts.push(sentence);
  }
  return parts;
}

async function speak(text, voice) {
  stopSpeaking();
  const number = speechNumber;
  const parts = speechParts(text);
  const load = part => {
    const loading = part && api('POST', 'speak', {text: part, voice}).then(response => response.blob());
    loading?.catch(() => {});  // Reported when its turn comes
    return loading;
  };
  let next = load(parts[0]);
  for (let index = 0; index < parts.length; index++) {
    const blob = await next;
    if (number !== speechNumber) return false;
    next = load(parts[index + 1]);
    if (!blob.size) continue;
    if (audio) URL.revokeObjectURL(audio.src);
    audio = new Audio(URL.createObjectURL(blob));
    updateStatus();
    const player = audio;
    await new Promise((resolve, reject) => {
      player.onended = resolve;
      player.onpause = resolve;
      player.onerror = () => reject(new Error('The reply could not be played.'));
      player.play().catch(reject);
    });
    if (number !== speechNumber) return false;
  }
  stopSpeaking();
  updateStatus();
  return true;
}

async function speakThenListen(text) {
  const finished = !state.settings.speak_replies || await speak(text);
  const interrupted = !finished;
  if ($('hands-free').checked && !busy && !interrupted) await listen('start');
}

const listen = action => {
  if (action === 'start') stopSpeaking();
  return api('POST', 'record', {action, conversation});
};

// Phone

function drawCode(rows) {
  const canvas = make('canvas', 'qr');
  const dot = 6;
  const margin = 4;  // Scanners need a quiet white border
  canvas.width = canvas.height = (rows.length + 2 * margin) * dot;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', 'QR code to connect a phone');
  const pen = canvas.getContext('2d');
  pen.fillStyle = '#fff';
  pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.fillStyle = '#000';
  rows.forEach((row, y) => [...row].forEach((on, x) => {
    if (on === '1') pen.fillRect((x + margin) * dot, (y + margin) * dot, dot, dot);
  }));
  return canvas;
}

async function renderPhone(box) {
  const phone = await getJson('GET', 'phone');
  const words = make('div');
  words.append(make('strong', '', phone.connected ? 'Phone connected' : 'Control this PC from your phone'));
  words.append(make('p', '', !phone.on ? 'Phone access is off. Turn it on in Settings.'
    : phone.problem || (phone.qr.length
      ? 'Scan this with the Sahayi app or the phone’s camera. Each code connects one phone, and you do not need the same Wi-Fi.'
      : 'Preparing a private address…')));
  if (phone.paired) {
    const button = make('button', '', 'Disconnect all phones');
    button.type = 'button';
    button.onclick = attempt(() => api('POST', 'phone/disconnect'));
    words.append(button);
  }
  box.replaceChildren(...(phone.qr.length ? [drawCode(phone.qr)] : []), words);
}

async function openPhone() {
  if ($('phone').open) return;
  await renderPhone($('phone-details'));
  $('phone').showModal();
}
$('open-phone').onclick = attempt(openPhone);
$('close-phone').onclick = () => $('phone').close();

// Keep the window above other apps

function showPin() {
  const on = state.settings.keep_on_top;
  $('pin').setAttribute('aria-pressed', on);
  $('pin').title = on ? 'Stop keeping on top' : 'Keep on top of other windows';
}
$('pin').onclick = attempt(async () => {
  state = await getJson('PUT', 'settings', {...state.settings, keep_on_top: !state.settings.keep_on_top});
  showPin();
});

// Flyout: a small window above every other app

let flyout = false;
async function setFlyout(on) {
  if (on === flyout || !state.can_float) return;
  if (on) $('settings').close();
  await api('POST', 'flyout', {on});
  flyout = on;
  document.body.classList.toggle('mini', on);
  $('flyout').hidden = !on;
  if (!on) $('messages').scrollTop = $('messages').scrollHeight;
}

let dragFrom = null;
$('flyout').onpointerdown = event => {
  if (event.button === 0 && !event.target.closest('button')) dragFrom = [event.screenX, event.screenY];
};
$('flyout').onpointerup = () => { dragFrom = null; };
$('flyout').onpointermove = attempt(async event => {
  if (!dragFrom || Math.hypot(event.screenX - dragFrom[0], event.screenY - dragFrom[1]) < 5) return;
  dragFrom = null;
  await api('POST', 'flyout/drag');
});
$('flyout').ondblclick = attempt(async event => {
  if (!event.target.closest('button')) await setFlyout(false);
});
$('to-flyout').onclick = attempt(() => setFlyout(true));
$('flyout-stop').onclick = attempt(async () => {
  if (busy) await api('POST', 'stop');
  else { stopSpeaking(); updateStatus(); }
});
// In the flyout a pause ends each sentence, so the button only pauses listening.
$('flyout-mic').onclick = attempt(() => listen(recording === 'listening' ? 'cancel' : 'start'));

// New versions

let putOff = [];
function showUpdate() {
  const {version, installing, problem} = state.update;
  $('update').hidden = !installing && (!(problem || version) || putOff.includes(problem || version));
  $('update-text').textContent = installing ? 'Installing the update. Sahayi closes and opens again by itself.'
    : problem || `Sahayi ${version} is available.`;
  $('update-now').hidden = !version || installing;
  $('update-now').textContent = problem ? 'Try again' : 'Update now';
  $('update-later').hidden = installing;
}
$('update-now').onclick = attempt(() => api('POST', 'update'));
$('update-later').onclick = () => {
  putOff = [state.update.version, state.update.problem];
  showUpdate();
};

// Live events

function updateStatus(text) {
  const approvals = $('approvals').childElementCount;
  const speaking = audio !== null;
  $('status').textContent = approvals ? 'Waiting for your permission'
    : recording === 'listening' ? 'Listening…'
    : recording === 'transcribing' ? 'Understanding your speech…'
    : text || (busy ? 'Working…' : speaking ? 'Speaking…' : 'Ready');
  $('flyout-status').textContent = $('status').textContent;
  $('orb').className = recording === 'listening' ? 'listening'
    : busy || recording === 'transcribing' ? 'working' : speaking ? 'speaking' : '';
  $('flyout-stop').hidden = !busy && !speaking;
  $('flyout-mic').hidden = busy || speaking;
  $('flyout-mic').classList.toggle('listening', recording === 'listening');
  $('flyout-mic').title = recording === 'listening' ? 'Pause listening' : 'Speak';
  $('stop').hidden = !busy;
  $('send').hidden = busy;
  $('mic').disabled = busy || recording === 'transcribing';
  $('mic').classList.toggle('listening', recording === 'listening');
  $('mic').setAttribute('aria-label', recording === 'listening' ? 'Finish speaking' : 'Speak');
}

function showApproval(event) {
  if (document.querySelector(`[data-approval="${event.id}"]`)) return;
  const card = make('div', 'approval');
  card.dataset.approval = event.id;
  card.append(make('strong', '', 'Allow this? / ഇത് അനുവദിക്കണോ?'));
  card.append(make('p', '', `${toolLabel(event.tool)}: ${event.description}`));
  if (Object.keys(event.arguments).length)
    card.append(make('pre', '', JSON.stringify(event.arguments, null, 2)));
  const actions = make('div', 'actions');
  for (const [label, approved] of [['Don’t allow', false], ['Allow once', true]]) {
    const button = make('button', approved ? 'primary' : '', label);
    button.type = 'button';
    button.onclick = attempt(() => api('POST', 'approval', {id: event.id, approved}));
    actions.append(button);
  }
  card.append(actions);
  $('approvals').append(card);
}

let returnToFlyout = false;
const handlers = {
  phone() {
    if (!state?.phone) return;
    const boxes = document.querySelectorAll('.phone-card');
    boxes.forEach(box => { if (box.isConnected) attempt(() => renderPhone(box))(); });
  },
  show_phone() { attempt(openPhone)(); },
  // The window went to the hidden icons, so the microphone must not stay on.
  hidden() {
    stopSpeaking();
    $('hands-free').checked = false;
    if (recording === 'listening') attempt(() => listen('cancel'))();
    attempt(() => setFlyout(false))();
  },
  status(event) {
    busy = event.busy;
    recording = event.recording;
    $('approvals').replaceChildren();
    event.approvals.forEach(showApproval);
  },
  recording(event) {
    recording = event.state;
    if (event.nothing_said && $('hands-free').checked && !busy) attempt(() => listen('start'))();
  },
  notice(event) { notice(event.text); },
  update(event) {
    if (!state) return;
    state.update = event;
    showUpdate();
  },
  approval(event) {
    showApproval(event);
    if (!flyout) return;
    returnToFlyout = true;  // The question needs the full window
    attempt(() => setFlyout(false))();
  },
  approval_done(event) {
    document.querySelector(`[data-approval="${event.id}"]`)?.remove();
    if (!returnToFlyout || $('approvals').childElementCount) return;
    returnToFlyout = false;
    attempt(() => setFlyout(true))();
  },
  user(event) {
    busy = true;
    stopSpeaking();
    if (conversation === null) {
      conversation = event.conversation;
      $('messages').replaceChildren();
    }
    refresh().catch(error => notice(error.message));
  },
  idle() { busy = false; },
};

// The answer while it is still being written.
function showPartial(text) {
  let message = document.querySelector('.message.partial');
  if (!text) { message?.remove(); return; }
  const box = $('messages');
  const nearEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 150;
  if (!message) {
    message = make('div', 'message partial');
    append(message);
  }
  message.replaceChildren();
  addFormatted(message, text);
  if (nearEnd) box.scrollTop = box.scrollHeight;
}

// What the task has used, under its last message.
function showUsage(event) {
  const about = event.estimated ? 'about ' : '';
  const requests = event.requests === 1 ? '1 AI request' : `${event.requests} AI requests`;
  append(make('div', 'usage', `${requests} · ${about}${(event.input + event.output).toLocaleString()} tokens`));
}

let lastUsage = null;
let lastReply = '';
function receive(event) {
  handlers[event.type]?.(event);
  if (event.conversation !== undefined && event.conversation === conversation) {
    showPartial(event.type === 'partial' ? event.text : '');
    if (['user', 'progress', 'reply', 'error'].includes(event.type)) show(event);
    if (event.type === 'tool_start') addStep(event);
    if (event.type === 'tool_end') {
      const steps = [...document.querySelectorAll('.step.running')];
      const step = steps.find(item => item.dataset.call === event.id);
      if (step) finishStep(step, event);
    }
    if (event.text) $('flyout-text').textContent = event.text.replace(/[*`#]/g, '');
    if (event.type === 'usage') lastUsage = event;
    if (event.type === 'idle' && lastUsage) {
      showUsage(lastUsage);
      lastUsage = null;
    }
    if (event.type === 'reply' && !event.from_phone) lastReply = event.text;
    if (event.type === 'idle' && lastReply) {
      const text = lastReply;
      lastReply = '';
      attempt(() => speakThenListen(text))();
    }
  }
  updateStatus(event.type === 'thinking' ? 'Thinking…' : '');
}

let connectedBefore = false;
function connect() {
  const socket = new WebSocket(`ws://${location.host}/ws?token=${encodeURIComponent(token)}`);
  socket.onopen = attempt(async () => {
    if (connectedBefore && conversation !== null) await openChat(conversation);
    connectedBefore = true;
  });
  socket.onmessage = message => receive(JSON.parse(message.data));
  socket.onclose = () => {
    $('status').textContent = 'Reconnecting…';
    setTimeout(connect, 1500);
  };
}

// Settings

const form = $('settings-form');

function renderProviderFields() {
  const provider = form.provider.value;
  $('base-url-row').hidden = !['gateway', 'ollama', 'custom'].includes(provider);
  form.model.placeholder = state.providers[provider].default_model || 'Enter a model name';
  $('keys').replaceChildren(...[provider].map(name => {
    const details = state.providers[name];
    const row = make('div', 'key');
    const label = make('label', '', `${details.label} API key`);
    const input = make('input');
    input.type = 'password';
    input.autocomplete = 'off';
    input.dataset.provider = name;
    input.placeholder = details.has_key ? 'Saved. Enter a new key to replace it.' : 'Paste your key';
    label.append(input);
    row.append(label);
    if (details.has_key) {
      const remove = make('button', 'danger', 'Remove');
      remove.type = 'button';
      remove.onclick = settingsAttempt(async () => {
        await api('DELETE', 'keys/' + name);
        await refresh();
        renderProviderFields();
      });
      row.append(remove);
    }
    return row;
  }));
}

const settingsAttempt = action => async () => {
  try { await action(); } catch (error) { $('test-result').textContent = error.message; }
};

async function renderSaved(kind, action, describe) {
  const items = await getJson('GET', kind);
  $(kind).replaceChildren(...items.map(item => {
    const row = make('li');
    const remove = make('button', '', action);
    remove.type = 'button';
    remove.onclick = settingsAttempt(async () => {
      await api('DELETE', `${kind}/${item.id}`);
      await renderSaved(kind, action, describe);
    });
    row.append(make('span', '', describe(item)), remove);
    return row;
  }));
  if (!items.length) $(kind).append(make('li', '', 'Nothing yet.'));
}

async function openSettings() {
  await refresh();
  form.voice.replaceChildren(...Object.entries(state.voices).map(
    ([name, label]) => new Option(label, name)));
  form.provider.replaceChildren(...Object.entries(state.providers).map(
    ([name, details]) => new Option(details.label, name)));
  for (const [name, value] of Object.entries(state.settings)) {
    const field = form.elements[name];
    if (!field) continue;
    if (field.type === 'checkbox') {
      field.checked = value;
      continue;
    }
    if (field.localName === 'select' && ![...field.options].some(o => o.value === value))
      field.add(new Option(value, value));
    field.value = value;
  }
  $('about').textContent = `Sahayi ${state.version}, with ${state.tools} tools. Ctrl+Alt+Q stops a task from anywhere.`;
  $('test-result').textContent = $('check-result').textContent = '';
  $('plugin-errors').textContent = Object.entries(state.plugin_errors)
    .map(([file, error]) => `Plugin ${file} did not load: ${error}`).join('\n');
  renderProviderFields();
  await renderSaved('memories', 'Forget', memory => memory.text);
  await renderSaved('schedules', 'Cancel', item =>
    `${new Date(item.due).toLocaleString()} (${item.repeat}): ${item.task}`);
  $('settings').showModal();
}

async function saveSettings() {
  if (!form.reportValidity()) return false;
  const settings = {...state.settings};
  for (const name of Object.keys(settings)) {
    const field = form.elements[name];
    if (!field) continue;
    settings[name] = field.type === 'checkbox' ? field.checked
      : field.type === 'number' ? Number(field.value) : field.value.trim();
  }
  if ($('base-url-row').hidden) settings.base_url = '';
  for (const input of $('keys').querySelectorAll('input'))
    if (input.value.trim())
      await api('PUT', 'keys/' + input.dataset.provider, {key: input.value.trim()});
  state = await getJson('PUT', 'settings', settings);
  renderChats();
  renderProviderFields();
  if (conversation === null) showWelcome();
  return true;
}

form.provider.onchange = () => {
  form.model.value = '';
  form.base_url.value = '';
  $('models').replaceChildren();
  renderProviderFields();
};
form.onsubmit = event => {
  event.preventDefault();
  settingsAttempt(async () => { if (await saveSettings()) $('settings').close(); })();
};
$('close-settings').onclick = () => $('settings').close();
$('settings').onclose = stopSpeaking;
$('try-voice').onclick = settingsAttempt(() => speak(
  form.voice.value.startsWith('ml-') ? 'നമസ്കാരം! ഞാൻ സഹായി. എന്താ ചെയ്യേണ്ടത്?'
    : 'നമസ്കാരം! ഞാൻ സഹായി. Download കഴിഞ്ഞു, ഇനി install ചെയ്യട്ടെ? Just tell me what you need.',
  form.voice.value));
$('test-connection').onclick = settingsAttempt(async () => {
  if (!await saveSettings()) return;
  $('test-result').textContent = 'Connecting…';
  const models = await getJson('GET', 'models');
  $('models').replaceChildren(...models.map(name => new Option(name, name)));
  $('test-result').textContent = models.length === 1
    ? 'Connected. 1 model is available.'
    : `Connected. ${models.length} models are available.`;
});

$('check-update').onclick = async () => {
  $('check-result').textContent = 'Looking…';
  try {
    const {version} = await getJson('POST', 'update/check');
    putOff = [];
    showUpdate();
    $('check-result').textContent = version ? `Sahayi ${version} is available.` : 'This is the newest version.';
  } catch (error) {
    $('check-result').textContent = error.message;
  }
};

// Composer

function resizeInput() {
  const input = $('input');
  input.style.height = 'auto';
  input.style.height = input.scrollHeight + 2 + 'px';
}

$('composer').onsubmit = event => {
  event.preventDefault();
  attempt(async () => {
    const text = $('input').value.trim();
    if (!text || busy) return;
    await api('POST', 'chat', {text, conversation});
    $('input').value = '';
    resizeInput();
  })();
};
$('input').oninput = resizeInput;
$('input').onkeydown = event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $('composer').requestSubmit();
  }
};
$('mic').onclick = attempt(() => listen(recording === 'listening' ? 'stop' : 'start'));
$('stop').onclick = attempt(() => api('POST', 'stop'));
$('hands-free').onchange = attempt(async event => {
  if (!event.target.checked) {
    if (recording === 'listening') await listen('cancel');
    return;
  }
  await setFlyout(true);
  if (!busy && recording === 'off') await listen('start');
});
$('new-chat').onclick = newChat;
$('open-settings').onclick = attempt(openSettings);
$('menu').onclick = () => document.body.classList.toggle('show-chats');

attempt(async () => {
  await refresh();
  $('to-flyout').hidden = !state.can_float;
  $('pin').hidden = !state.can_pin;
  showPin();
  showUpdate();
  $('open-phone').hidden = !state.phone;
  newChat();
  connect();
})();
