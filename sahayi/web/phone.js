'use strict';

const $ = id => document.getElementById(id);
let token = localStorage.getItem('token') || '';
let conversation = null;
let busy = false;
let connected = false;
let speakReplies = localStorage.getItem('speak') === 'yes';

// Connection

function askToPair(text) {
  token = '';
  localStorage.removeItem('token');
  $('pairing-text').textContent = text || 'Open Sahayi on the PC and scan its QR code.';
  $('scan').hidden = !navigator.userAgent.includes('SahayiPhone');
  $('pairing').hidden = false;
}

async function api(method, path, body) {
  const isData = body instanceof Blob;
  const response = await fetch('/api/' + path, {
    method,
    headers: {'X-Sahayi-Token': token, 'Content-Type': isData ? 'audio/wav' : 'application/json'},
    body: body === undefined || isData ? body : JSON.stringify(body),
  }).catch(() => { throw new Error('The PC did not answer.'); });
  if (response.ok) return response;
  const data = await response.json().catch(() => ({}));
  const text = typeof data.detail === 'string' ? data.detail : 'The PC did not answer. Try again.';
  if (response.status === 401) askToPair(text);
  throw new Error(text);
}
const getJson = async (method, path, body) => (await api(method, path, body)).json();

let noticeTimer;
function notice(text) {
  $('notice').textContent = text;
  $('notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { $('notice').hidden = true; }, 6000);
}
const attempt = action => async event => {
  try { await action(event); } catch (error) { notice(error.message); }
};

let socket = null;
function connect() {
  if (!token || (socket && socket.readyState < 2)) return;
  const current = socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  current.onopen = () => current.send(token);
  current.onmessage = message => receive(JSON.parse(message.data));
  current.onclose = event => {
    if (current !== socket) return;
    connected = false;
    updateStatus();
    if (event.code === 4001) askToPair('This phone was disconnected. Scan the QR code on the PC again.');
    else setTimeout(connect, 2000);
  };
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  connect();
  watchScreen();
});

// Chat

function append(element) {
  const box = $('messages');
  box.querySelector('.welcome')?.remove();
  const nearEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 150;
  box.append(element);
  if (nearEnd) box.scrollTop = box.scrollHeight;
}

function addStep(item) {
  const step = make('div', 'step running', toolLabel(item.tool));
  step.dataset.call = item.id;
  append(step);
  return step;
}
function finishStep(step, item) {
  step.className = 'step ' + (item.ok ? 'done' : 'failed');
  step.textContent = toolLabel(item.tool) + (item.ok ? ' ✓' : ' – did not work');
}

function show(item) {
  if (item.type === 'tool') { finishStep(addStep(item), item); return; }
  const message = make('div', 'message ' + item.type);
  if (item.type === 'user') message.append(make('span', '', item.text));
  else addFormatted(message, item.text);
  append(message);
}

function showPartial(text) {
  let message = document.querySelector('.message.partial');
  if (!text) { message?.remove(); return; }
  if (!message) {
    message = make('div', 'message partial');
    append(message);
  }
  message.replaceChildren();
  addFormatted(message, text);
  $('messages').scrollTop = $('messages').scrollHeight;
}

function newChat() {
  conversation = null;
  $('messages').replaceChildren(make('p', 'welcome', 'നമസ്കാരം! Your PC is ready. Type or speak in Malayalam or English.'));
}

async function refreshChats() {
  const {conversations} = await getJson('GET', 'state');
  $('chats').replaceChildren(new Option('New chat', ''), ...conversations.map(chat => new Option(chat.title, chat.id)));
  $('chats').value = conversation ?? '';
}

async function openChat(id) {
  const items = await getJson('GET', 'conversations/' + id);
  conversation = id;
  $('messages').replaceChildren();
  items.forEach(show);
  $('messages').scrollTop = $('messages').scrollHeight;
}

function showApproval(event) {
  if (document.querySelector(`[data-approval="${event.id}"]`)) return;
  const card = make('div', 'approval');
  card.dataset.approval = event.id;
  card.append(make('strong', '', 'Allow this? / ഇത് അനുവദിക്കണോ?'));
  card.append(make('p', '', `${toolLabel(event.tool)}: ${event.description}`));
  if (Object.keys(event.arguments).length) card.append(make('pre', '', JSON.stringify(event.arguments, null, 2)));
  const actions = make('div', 'actions');
  for (const [label, approved] of [['Don’t allow', false], ['Allow once', true]]) {
    const button = make('button', approved ? 'primary' : '', label);
    button.onclick = attempt(() => api('POST', 'approval', {id: event.id, approved}));
    actions.append(button);
  }
  card.append(actions);
  $('approvals').append(card);
}

function updateStatus(text) {
  $('status').textContent = !connected ? 'Connecting…'
    : $('approvals').childElementCount ? 'Waiting for you'
    : recorder ? 'Listening…' : text || (busy ? 'Working…' : 'Connected');
  $('stop').hidden = !busy;
  $('send').hidden = busy;
  $('mic').disabled = busy || !connected;
  $('mic').classList.toggle('listening', recorder !== null);
}

let mine = false;  // Whether this phone asked for the running task
const handlers = {
  async status(event) {
    connected = true;
    busy = event.busy;
    $('approvals').replaceChildren();
    event.approvals.forEach(showApproval);
    await refreshChats();
    if (conversation !== null) await openChat(conversation);
  },
  approval: showApproval,
  approval_done(event) { document.querySelector(`[data-approval="${event.id}"]`)?.remove(); },
  async user(event) {
    busy = true;
    mine = Boolean(event.from_phone);
    if (conversation === null) {
      conversation = event.conversation;
      $('messages').replaceChildren();
    }
    await refreshChats();
  },
  idle() { busy = false; },
};

function receive(event) {
  const work = handlers[event.type]?.(event);
  work?.catch?.(error => notice(error.message));
  if (event.conversation !== undefined && event.conversation === conversation) {
    showPartial(event.type === 'partial' ? event.text : '');
    if (['user', 'progress', 'reply', 'error'].includes(event.type)) show(event);
    if (event.type === 'tool_start') addStep(event);
    if (event.type === 'tool_end') {
      const step = [...document.querySelectorAll('.step.running')].find(item => item.dataset.call === event.id);
      if (step) finishStep(step, event);
    }
    if (event.type === 'reply' && mine && speakReplies) attempt(() => speak(event.text))();
  }
  updateStatus(event.type === 'thinking' ? 'Thinking…' : '');
}

$('chats').onchange = attempt(async () => {
  if ($('chats').value) await openChat(Number($('chats').value));
  else newChat();
});
$('composer').onsubmit = event => {
  event.preventDefault();
  attempt(async () => {
    const text = $('input').value.trim();
    if (!text || busy) return;
    stopSpeaking();
    await api('POST', 'chat', {text, conversation});
    $('input').value = '';
    $('input').style.height = '';
  })();
};
$('input').oninput = () => {
  $('input').style.height = 'auto';
  $('input').style.height = $('input').scrollHeight + 2 + 'px';
};
$('stop').onclick = attempt(() => api('POST', 'stop'));

// Voice

const player = new Audio();
function stopSpeaking() {
  player.pause();
  if (player.src) URL.revokeObjectURL(player.src);
  player.removeAttribute('src');
}
async function speak(text) {
  const sound = await (await api('POST', 'speak', {text})).blob();
  stopSpeaking();
  if (!sound.size) return;
  player.src = URL.createObjectURL(sound);
  await player.play();
}
function showSpeakReplies() { $('speak-replies').setAttribute('aria-pressed', speakReplies); }
$('speak-replies').onclick = () => {
  speakReplies = !speakReplies;
  localStorage.setItem('speak', speakReplies ? 'yes' : 'no');
  if (!speakReplies) stopSpeaking();
  showSpeakReplies();
};

const RATE = 16000;
const LOUD = 0.015;
const PAUSE_SECONDS = 1.2;
const MAX_SECONDS = 60;
let recorder = null;

function wavFile(chunks) {
  const length = chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const view = new DataView(new ArrayBuffer(44 + length * 2));
  const word = (at, text) => [...text].forEach((letter, i) => view.setUint8(at + i, letter.charCodeAt(0)));
  word(0, 'RIFF'); view.setUint32(4, 36 + length * 2, true); word(8, 'WAVEfmt ');
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true); view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  word(36, 'data'); view.setUint32(40, length * 2, true);
  let at = 44;
  for (const chunk of chunks)
    for (const value of chunk) {
      view.setInt16(at, Math.max(-1, Math.min(1, value)) * 32767, true);
      at += 2;
    }
  return new Blob([view], {type: 'audio/wav'});
}

async function startRecording() {
  stopSpeaking();
  if (!navigator.mediaDevices) throw new Error('This phone does not allow the microphone here.');
  const stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}})
    .catch(() => { throw new Error('Allow the microphone for Sahayi in the phone’s settings.'); });
  const context = new AudioContext({sampleRate: RATE});
  const source = context.createMediaStreamSource(stream);
  const node = context.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  let lastLoud = 0;
  recorder = {chunks, close() { stream.getTracks().forEach(track => track.stop()); context.close(); }};
  node.onaudioprocess = event => {
    if (!recorder) return;
    const data = event.inputBuffer.getChannelData(0).slice();
    chunks.push(data);
    const now = chunks.length * 4096 / RATE;
    if (Math.sqrt(data.reduce((sum, value) => sum + value * value, 0) / data.length) > LOUD) lastLoud = now;
    if ((lastLoud && now - lastLoud > PAUSE_SECONDS) || now > MAX_SECONDS) attempt(finishRecording)();
  };
  source.connect(node);
  node.connect(context.destination);
  updateStatus();
}

async function finishRecording() {
  const {chunks, close} = recorder;
  recorder = null;
  close();
  updateStatus('Understanding your speech…');
  try {
    await api('POST', 'voice' + (conversation === null ? '' : '?conversation=' + conversation), wavFile(chunks));
  } finally {
    updateStatus();
  }
}
$('mic').onclick = attempt(() => recorder ? finishRecording() : startRecording());

// Screen

let monitor = 1;
let known = '';
let watching = false;

async function watchScreen() {
  if (watching) return;
  watching = true;
  try {
    while (!$('screen').hidden && !document.hidden && token) {
      try {
        const response = await api('GET', `screen?monitor=${monitor}&known=${known}`);
        known = response.headers.get('X-Screen');
        document.querySelector('[data-monitor]').hidden = Number(response.headers.get('X-Monitors')) < 2;
        if (response.status === 200) {
          const old = $('picture').src;
          $('picture').src = URL.createObjectURL(await response.blob());
          if (old) URL.revokeObjectURL(old);
        }
        await new Promise(resolve => setTimeout(resolve, 350));
      } catch (error) {
        notice(error.message);
        await new Promise(resolve => setTimeout(resolve, 3000));
      }
    }
  } finally {
    watching = false;
  }
}

const send = body => api('POST', 'input', {monitor, ...body});
const place = event => {
  const box = $('picture').getBoundingClientRect();
  const within = value => Math.max(0, Math.min(1, value));
  return {x: within((event.clientX - box.left) / box.width), y: within((event.clientY - box.top) / box.height)};
};
let hold = null;
let held = false;
let tap = null;
let lastPlace = {x: 0.5, y: 0.5};
$('picture').onpointerdown = event => {
  held = false;
  const point = place(event);
  hold = setTimeout(attempt(async () => {
    held = true;
    navigator.vibrate?.(30);
    await send({kind: 'right', ...point});
  }), 550);
};
$('picture').onpointerup = $('picture').onpointercancel = () => clearTimeout(hold);
$('picture').oncontextmenu = event => event.preventDefault();
$('picture').onclick = event => {
  if (held) return;
  lastPlace = place(event);
  if (tap) {
    clearTimeout(tap);
    tap = null;
    attempt(() => send({kind: 'double', ...lastPlace}))();
    return;
  }
  const point = lastPlace;
  tap = setTimeout(attempt(async () => {
    tap = null;
    await send({kind: 'click', ...point});
  }), 260);
};
document.querySelector('.keys').onclick = attempt(async event => {
  const {keys, scroll, zoom, monitor: next} = event.target.dataset;
  if (keys) await send({kind: 'keys', text: keys});
  if (scroll) await send({kind: 'scroll', notches: Number(scroll), ...lastPlace});
  if (zoom !== undefined) $('view').classList.toggle('zoomed');
  if (next !== undefined) {
    const response = await api('GET', 'screen?monitor=' + monitor + '&known=' + known);
    monitor = monitor % Number(response.headers.get('X-Monitors')) + 1;
    known = '';
  }
});
$('typing').onsubmit = event => {
  event.preventDefault();
  attempt(async () => {
    if (!$('type-text').value) return;
    await send({kind: 'text', text: $('type-text').value});
    $('type-text').value = '';
  })();
};

function showPart(screen) {
  $('screen').hidden = !screen;
  $('chat').hidden = screen;
  $('show-screen').setAttribute('aria-pressed', screen);
  $('show-chat').setAttribute('aria-pressed', !screen);
  if (screen) watchScreen();
}
$('show-chat').onclick = () => showPart(false);
$('show-screen').onclick = () => showPart(true);

attempt(async () => {
  const code = location.hash.slice(1);
  history.replaceState(null, '', '/');
  showSpeakReplies();
  newChat();
  updateStatus();
  if (code) {
    const response = await fetch('/api/pair', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({code}),
    });
    const data = await response.json().catch(() => ({}));
    if (response.ok) {
      token = data.token;
      localStorage.setItem('token', token);
    } else if (!token) {
      askToPair(data.detail);
    }
  } else if (!token) {
    askToPair();
  }
  connect();
})();
