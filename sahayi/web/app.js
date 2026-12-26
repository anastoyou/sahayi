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

function make(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

let noticeTimer;
function notice(text) {
  $('notice').textContent = text;
  $('notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 8000);
}
const attempt = action => async event => {
  try { await action(event); } catch (error) { notice(error.message); }
};

// Messages. Model text is only ever inserted as text, never as HTML.

function addInline(parent, text) {
  const pattern = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let last = 0;
  for (const match of text.matchAll(pattern)) {
    parent.append(text.slice(last, match.index));
    parent.append(match[1] ? make('code', '', match[1]) : make('strong', '', match[2]));
    last = match.index + match[0].length;
  }
  parent.append(text.slice(last));
}

function addFormatted(parent, text) {
  text.split(/```[^\n]*\n?/).forEach((part, index) => {
    if (index % 2) {
      parent.append(make('pre', '', part.trimEnd()));
      return;
    }
    let list = null;
    for (const line of part.split('\n')) {
      const item = line.match(/^\s*(?:[-*]|(\d+)\.)\s+(.*)/);
      if (item) {
        const tag = item[1] ? 'ol' : 'ul';
        if (!list || list.localName !== tag) {
          list = make(tag);
          parent.append(list);
        }
        const row = make('li');
        addInline(row, item[2]);
        list.append(row);
      } else {
        list = null;
        if (!line.trim()) continue;
        const heading = line.match(/^#+\s+(.*)/);
        const paragraph = make('p');
        addInline(heading ? paragraph.appendChild(make('strong')) : paragraph, heading ? heading[1] : line);
        parent.append(paragraph);
      }
    }
  });
}

function append(element) {
  const box = $('messages');
  box.querySelector('.welcome')?.remove();
  const nearEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 150;
  box.append(element);
  if (nearEnd) box.scrollTop = box.scrollHeight;
}

const toolLabel = name => {
  const words = name.replaceAll('_', ' ');
  return words[0].toUpperCase() + words.slice(1);
};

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

async function speak(text) {
  stopSpeaking();
  const number = speechNumber;
  const parts = speechParts(text);
  const load = part => {
    const loading = part && api('POST', 'speak', {text: part}).then(response => response.blob());
    loading?.catch(() => {});  // Reported when its turn comes
    return loading;
  };
  let next = load(parts[0]);
  for (let index = 0; index < parts.length; index++) {
    const blob = await next;
    if (number !== speechNumber) return;
    next = load(parts[index + 1]);
    if (!blob.size) continue;
    if (audio) URL.revokeObjectURL(audio.src);
    audio = new Audio(URL.createObjectURL(blob));
    const player = audio;
    await new Promise((resolve, reject) => {
      player.onended = resolve;
      player.onpause = resolve;
      player.onerror = () => reject(new Error('The reply could not be played.'));
      player.play().catch(reject);
    });
    if (number !== speechNumber) return;
  }
}

async function speakThenListen(text) {
  const number = speechNumber + 1;
  if (state.settings.speak_replies) await speak(text);
  const interrupted = state.settings.speak_replies && number !== speechNumber;
  if ($('hands-free').checked && !busy && !interrupted) await listen('start');
}

const listen = action => {
  if (action === 'start') stopSpeaking();
  return api('POST', 'record', {action, conversation});
};

// Live events

function updateStatus(text) {
  const approvals = $('approvals').childElementCount;
  $('status').textContent = approvals ? 'Waiting for your permission'
    : recording === 'listening' ? 'Listening…'
    : recording === 'transcribing' ? 'Understanding your speech…'
    : text || (busy ? 'Working…' : 'Ready');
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

const handlers = {
  status(event) {
    busy = event.busy;
    recording = event.recording;
    $('approvals').replaceChildren();
    event.approvals.forEach(showApproval);
  },
  recording(event) { recording = event.state; },
  notice(event) { notice(event.text); },
  approval: showApproval,
  approval_done(event) { document.querySelector(`[data-approval="${event.id}"]`)?.remove(); },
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
    if (event.type === 'reply') lastReply = event.text;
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

async function renderMemories() {
  const memories = await getJson('GET', 'memories');
  $('memories').replaceChildren(...memories.map(memory => {
    const row = make('li');
    const remove = make('button', '', 'Forget');
    remove.type = 'button';
    remove.onclick = settingsAttempt(async () => {
      await api('DELETE', 'memories/' + memory.id);
      await renderMemories();
    });
    row.append(make('span', '', memory.text), remove);
    return row;
  }));
  if (!memories.length) $('memories').append(make('li', '', 'Nothing yet.'));
}

async function openSettings() {
  await refresh();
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
  $('test-result').textContent = '';
  $('plugin-errors').textContent = Object.entries(state.plugin_errors)
    .map(([file, error]) => `Plugin ${file} did not load: ${error}`).join('\n');
  renderProviderFields();
  await renderMemories();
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
$('test-connection').onclick = settingsAttempt(async () => {
  if (!await saveSettings()) return;
  $('test-result').textContent = 'Connecting…';
  const models = await getJson('GET', 'models');
  $('models').replaceChildren(...models.map(name => new Option(name, name)));
  $('test-result').textContent = models.length === 1
    ? 'Connected. 1 model is available.'
    : `Connected. ${models.length} models are available.`;
});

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
  if (!event.target.checked && recording === 'listening') await listen('cancel');
});
$('new-chat').onclick = newChat;
$('open-settings').onclick = attempt(openSettings);
$('menu').onclick = () => document.body.classList.toggle('show-chats');

attempt(async () => {
  await refresh();
  newChat();
  connect();
})();