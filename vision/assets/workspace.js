const byId = id => document.getElementById(id);
const pages = ['assistant', 'communication', 'awareness', 'diagnostics', 'settings'];
const audio = document.querySelector('.audio');
const controls = byId('stop-speech').parentElement;
byId('voice-dock').append(controls);
const history = byId('history');

function navigate() {
  const page = pages.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'assistant';
  document.body.dataset.page = page;
  byId('page-title').textContent = page[0].toUpperCase() + page.slice(1);
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === '#' + page) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  for (const [id, visible] of Object.entries({
    'camera-panel': ['assistant', 'awareness', 'diagnostics'].includes(page),
    'awareness-panel': page === 'awareness',
    'diagnostics-panel': page === 'diagnostics',
    'settings-panel': page === 'settings',
    'quick-messages': page === 'communication',
    'history': page === 'assistant',
    'clear-history': page === 'assistant',
    'camera': ['assistant', 'awareness', 'diagnostics'].includes(page),
  })) byId(id).hidden = !visible;
  audio.classList.toggle('utility-page', ['diagnostics', 'settings'].includes(page));
  if (pages.indexOf(page) < 3) {
    byId('app-mode').value = page;
    byId('app-mode').dispatchEvent(new Event('change'));
  }
  if (page === 'diagnostics') buildTests();
}
window.addEventListener('hashchange', navigate);
byId('collapse').onclick = event => {
  const compact = document.body.classList.toggle('compact');
  event.target.textContent = compact ? 'Expand navigation' : 'Collapse navigation';
  event.target.setAttribute('aria-expanded', String(!compact));
};
byId('expand-camera').onclick = async () => {
  const panel = byId('output').parentElement;
  if (document.fullscreenElement) await document.exitFullscreen();
  else if (panel.requestFullscreen) {
    try { await panel.requestFullscreen(); }
    catch { panel.classList.toggle('expanded-camera'); }
  } else panel.classList.toggle('expanded-camera');
};
for (const id of ['theme', 'text-size']) {
  const setting = byId(id);
  setting.value = localStorage.getItem(id) || setting.value;
  const apply = () => {
    if (id === 'theme') {
      if (setting.value === 'auto') delete document.documentElement.dataset.theme;
      else document.documentElement.dataset.theme = setting.value;
    } else document.documentElement.style.fontSize = setting.value + '%';
    localStorage.setItem(id, setting.value);
  };
  setting.onchange = apply;
  apply();
}
function ask(text) {
  byId('ask-text').value = text;
  byId('ask-form').requestSubmit();
}
for (const b of document.querySelectorAll('[data-query]')) b.onclick = () => ask(b.dataset.query);
byId('find-form').onsubmit = event => {
  event.preventDefault();
  ask('Where is the ' + byId('find-object').value + '?');
};
for (const message of ['I need help.', 'I need water.', 'Yes.', 'No.', 'Please wait.', 'I am uncomfortable.']) {
  const button = document.createElement('button');
  button.textContent = message;
  button.onclick = () => { byId('speech-text').value = message; byId('speech-form').requestSubmit(); };
  byId('quick-messages').append(button);
}
function historyEntry(label, text) {
  if (!text) return;
  const row = document.createElement('li');
  row.textContent = label + ': ' + text;
  history.append(row);
  if (history.children.length > 50) history.firstElementChild.remove();
  history.scrollTop = history.scrollHeight;
}
byId('ask-form').addEventListener('submit', () => historyEntry('You', byId('ask-text').value));
window.addEventListener('141-message', ({detail: message}) => {
  if (message.type === 'final') {
    historyEntry('You', message.text);
    if (document.body.dataset.page === 'communication') byId('ask-text').value = message.text;
  }
  if (['response', 'llm_done'].includes(message.type)) historyEntry('141', message.text);
});
byId('clear-history').onclick = () => history.replaceChildren();

const descriptors = [
  ['edge', 'Object detection', 'Edge Impulse YOLOX', 'image'],
  ['whisper', 'Speech recognition', 'Whisper Small.en Q5_1', 'audio'],
  ['qwen', 'Language model', 'Qwen 3.5 0.8B', 'text', 'What is 7 plus 5?'],
  ['lys', 'Communication reconstruction', 'LYS / Qwen', 'text', 'water please'],
  ['mirage', 'Visual understanding', 'Mirage', 'image'],
  ['ocr', 'Visible text', 'Mirage OCR', 'image'],
  ['needle', 'Tool calling', 'Needle', 'text', 'Where is the bottle?'],
  ['tts', 'Speech synthesis', 'UNO Q TTS', 'text', 'Hello, this is 141.'],
  ['tof', 'Distance sensor', 'Arduino Bridge ToF'],
  ['imu', 'Motion and fall', 'Arduino Bridge IMU'],
  ['bridge', 'Arduino Bridge', 'MCU sensor callbacks'],
  ['network', 'Network and media', 'HTTPS / WebSocket'],
  ['system', 'System overview', 'UNO Q telemetry'],
];
const results = {};
const runners = [];
let testBusy = false;

async function runLiveTest() {
  const button = byId('run-live');
  const status = byId('live-status');
  const output = byId('live-output');
  const started = performance.now();
  button.disabled = true;
  status.textContent = 'Running live check…';
  output.textContent = '';
  const result = { source: 'live hardware and browser state', timestamp: new Date().toISOString() };
  try {
    result.browser = {
      secure_context: isSecureContext,
      camera_permission: await navigator.permissions?.query({ name: 'camera' }).then(value => value.state).catch(() => 'unknown'),
      microphone_permission: await navigator.permissions?.query({ name: 'microphone' }).then(value => value.state).catch(() => 'unknown'),
      audio_context: window.AudioContext ? (window.audioContext?.state || 'available') : 'unsupported',
    };
    result.camera = {
      active: Boolean(byId('preview').srcObject && byId('preview').videoWidth),
      width: byId('preview').videoWidth,
      height: byId('preview').videoHeight,
      detection_fps: byId('fps').textContent,
    };
    if (!result.camera.active) {
      result.outcome = 'Unavailable';
      result.detail = 'Start the camera first, then run the live test again.';
    } else {
      const frame = await jpeg();
      const response = await request('/api/detect', { method: 'POST', body: frame,
        headers: { 'Content-Type': 'image/jpeg' } });
      result.edge_impulse = await response.json();
      result.telemetry = await (await request('/api/diagnostics/status')).json();
      result.websocket = byId('audio-status').textContent;
      result.outcome = 'Pass';
    }
  } catch (error) {
    result.outcome = 'Fail';
    result.error = error.message;
  } finally {
    result.elapsed_ms = Math.round(performance.now() - started);
    results.live = result;
    status.textContent = `${result.outcome} · ${result.elapsed_ms} ms`;
    output.textContent = JSON.stringify(result, null, 2);
    button.disabled = false;
  }
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.detail || 'HTTP ' + response.status);
  }
  return response;
}
async function jpeg(file) {
  const image = file ? await createImageBitmap(file) : byId('preview');
  const width = file ? image.width : image.videoWidth;
  const height = file ? image.height : image.videoHeight;
  if (!width || !height) throw new Error('Start the camera or upload an image.');
  const scale = Math.min(1, 640 / Math.max(width, height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
  if (file) image.close();
  return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .8));
}
async function streamQwen(body, output) {
  const response = await request('/api/diagnostics/qwen', {method:'POST', body:JSON.stringify(body)});
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = '', last;
  for (;;) {
    const {done, value} = await reader.read();
    if (done) break;
    pending += value;
    const lines = pending.split('\n');
    pending = lines.pop();
    for (const line of lines) {
      const part = JSON.parse(line);
      if (part.error) throw new Error(part.error);
      if (part.chunk) output.textContent += part.chunk;
      else last = part;
    }
  }
  if (!last?.output?.trim()) throw new Error('The model returned no answer.');
  return last;
}
function buildTests() {
  if (runners.length) return;
  for (const [id, name, implementation, inputType, initial] of descriptors) {
    const article = document.createElement('article');
    article.innerHTML = '<h3></h3><p class="implementation"></p><p role="status">Not Tested</p><button type="button">Run Test</button><details><summary>Output and logs</summary><pre></pre></details>';
    article.querySelector('h3').textContent = name;
    article.querySelector('.implementation').textContent = implementation;
    const status = article.querySelector('[role=status]');
    const button = article.querySelector('button');
    const output = article.querySelector('pre');
    const input = inputType && document.createElement(inputType === 'text' ? 'textarea' : 'input');
    if (input) {
      input.setAttribute('aria-label', name + ' input');
      if (inputType === 'text') { input.value = initial; input.maxLength = 240; }
      else { input.type = 'file'; input.accept = inputType === 'image' ? 'image/*' : '.wav,audio/wav'; }
      button.before(input);
    }
    const preset = document.createElement('select');
    const context = document.createElement('textarea');
    if (id === 'qwen') {
      preset.setAttribute('aria-label', 'Qwen system prompt');
      for (const key of ['general', 'environment', 'speech']) preset.add(new Option(key, key));
      context.setAttribute('aria-label', 'Optional Qwen context');
      context.placeholder = 'Optional context';
      context.maxLength = 600;
      button.before(preset, context);
    }
    const run = async (batch = false) => {
      if (testBusy && !batch) return;
      const started = performance.now();
      status.textContent = 'Running';
      output.textContent = '';
      button.disabled = true;
      let outcome = 'Pass', data, source = 'live';
      try {
        if (id === 'qwen') {
          article.querySelector('details').open = true;
          data = await streamQwen({text:input.value, context:context.value, preset:preset.value}, output);
        } else if (['edge','mirage','ocr','whisper','needle','lys','tts'].includes(id)) {
          const file = input.files?.[0];
          source = file ? 'uploaded fixture' : inputType === 'image' ? 'live camera' : 'manual input';
          if (id === 'whisper' && !file) { outcome = 'Skipped'; data = 'Choose a mono 16 kHz PCM16 WAV.'; }
          else if (inputType === 'image' && !file && !byId('preview').videoWidth) {
            outcome = 'Skipped'; data = 'Start the camera or choose an image.';
          } else {
            const body = inputType === 'image' ? await jpeg(file) : file || input.value;
            const endpoint = id === 'edge' ? '/api/detect' : '/api/diagnostics/' + id;
            const response = await request(endpoint, {method:'POST', body,
              headers: id === 'edge' ? {'Content-Type':'image/jpeg'} : {}});
            if (id === 'tts') {
              const player = article.querySelector('audio') || document.createElement('audio');
              if (player.src) URL.revokeObjectURL(player.src);
              player.src = URL.createObjectURL(await response.blob());
              player.controls = true;
              article.append(player);
              data = {synthesis_ms:Number(response.headers.get('X-Synthesis-Ms'))};
            } else data = await response.json();
          }
        } else {
          data = await (await request('/api/diagnostics/status')).json();
          if (id === 'tof' && data.distance_mm == null || id === 'imu' && data.motion_and_fall == null) outcome = 'Unavailable';
          if (id === 'bridge') {
            outcome = 'Unavailable';
            data = {detail:'No verified MCU ping endpoint. Sensor callback data shown when available.', distance_mm:data.distance_mm, motion:data.motion_and_fall};
          }
          if (id === 'network') data = {...data, https:location.protocol === 'https:', secure_context:isSecureContext,
            browser_host:location.host, camera_fps:byId('fps').textContent, audio:byId('audio-status').textContent};
        }
      } catch (error) {
        outcome = 'Fail';
        data = {error:error.message};
      } finally { button.disabled = false; }
      results[id] = {outcome, source, timestamp:new Date().toISOString(), elapsed_ms:Math.round(performance.now()-started), data};
      status.textContent = outcome + ' · ' + results[id].elapsed_ms + ' ms · ' + new Date().toLocaleTimeString();
      output.textContent = JSON.stringify(results[id], null, 2);
    };
    button.onclick = () => void run();
    runners.push(run);
    byId('tests').append(article);
  }
}
byId('run-live').onclick = () => void runLiveTest();
byId('live-camera').onclick = () => byId('camera').click();
byId('live-mic').onclick = () => byId('microphone').click();
byId('run-all').onclick = async event => {
  if (testBusy) return;
  testBusy = true;
  event.target.disabled = true;
  try {
    for (const run of runners) await run(true);
    byId('test-summary').textContent = ['Pass','Fail','Skipped','Unavailable'].map(outcome =>
      outcome + ' ' + Object.values(results).filter(result => result.outcome === outcome).length).join(' · ');
  } finally { testBusy = false; event.target.disabled = false; }
};
byId('export-report').onclick = () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(results,null,2)], {type:'application/json'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = '141-diagnostics.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
async function refreshSensors() {
  if (document.hidden || document.body.dataset.page !== 'awareness') return;
  try {
    const value = await (await request('/api/diagnostics/status')).json();
    byId('sensor-summary').textContent = [
      value.distance_mm == null ? 'ToF unavailable or stale' : `ToF ${value.distance_mm} mm · ${value.distance_mm / 10} cm`,
      value.motion_and_fall == null ? 'IMU unavailable or stale' :
        (value.motion_and_fall[0] ? 'Motion detected' : 'No motion reported') + (value.motion_and_fall[1] ? ' · Possible fall' : ' · No fall reported'),
      ...value.alerts,
    ].join(' · ');
  } catch { byId('sensor-summary').textContent = 'UNO Q telemetry unavailable.'; }
}
setInterval(refreshSensors, 3000);
navigate();
