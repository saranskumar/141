const element = id => document.getElementById(id);
const audioStatus = element('audio-status');
const micStatus = element('mic-status');
const microphone = element('microphone');
const transcript = element('transcript');
const auto = element('auto-announce');
const mute = element('mute');

let socket;
let connection;
let context;
let worklet;
let capture;
let speech;
let metadata;
let muted = false;

function send(message) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
}

function settings() {
  send({ type: 'settings', auto: auto.checked, muted,
    speed: element('speech-speed').valueAsNumber,
    volume: element('speech-volume').valueAsNumber,
    confidence: element('speech-confidence').valueAsNumber });
}

function releaseCapture(status = 'Microphone off') {
  if (capture) {
    clearTimeout(capture.timer);
    capture.source?.disconnect();
    capture.node?.disconnect();
    capture.stream?.getTracks().forEach(track => track.stop());
    capture = undefined;
  }
  microphone.textContent = 'Start microphone';
  microphone.disabled = false;
  micStatus.dataset.listening = 'false';
  micStatus.textContent = status;
}

function acknowledge(playback) {
  if (speech !== playback) return;
  speech = undefined;
  send({ type: 'played', sequence: playback.sequence });
  audioStatus.textContent = 'Audio connected';
}

function stopPlayback() {
  if (!speech) return;
  const playback = speech;
  playback.source?.stop();
  acknowledge(playback);
}

async function play(wav, details) {
  const playback = { sequence: details.sequence };
  speech = playback;
  if (muted) {
    acknowledge(playback);
    return;
  }
  try {
    const decoded = await context.decodeAudioData(wav);
    if (speech !== playback) return;
    if (context.state !== 'running') throw new Error('Click Speak or Start microphone to enable playback.');
    playback.source = context.createBufferSource();
    playback.source.buffer = decoded;
    playback.source.connect(context.destination);
    playback.source.onended = () => acknowledge(playback);
    playback.source.start();
    audioStatus.textContent = 'Playing audio from UNO Q';
  } catch (error) {
    if (speech === playback) {
      acknowledge(playback);
      audioStatus.textContent = `Playback failed. ${error.message}`;
    }
  }
}

function receive({ data }) {
  if (data instanceof ArrayBuffer) {
    if (metadata) void play(data, metadata);
    metadata = undefined;
    return;
  }
  const message = JSON.parse(data);
  switch (message.type) {
    case 'ready':
      audioStatus.textContent = 'Audio connected';
      break;
    case 'listening':
      if (!capture) {
        send({ type: 'cancel_listen' });
        break;
      }
      capture.source.connect(capture.node).connect(context.destination);
      capture.phase = 'listening';
      microphone.textContent = 'Stop microphone';
      microphone.disabled = false;
      micStatus.textContent = 'Listening';
      micStatus.dataset.listening = 'true';
      break;
    case 'partial':
      transcript.textContent = message.text || '—';
      break;
    case 'final':
      transcript.textContent = message.text || 'No speech recognized.';
      element('stt-ms').textContent = `${message.ms} ms`;
      releaseCapture();
      break;
    case 'speech':
      metadata = message;
      element('tts-ms').textContent = `${message.ms} ms`;
      element('response').textContent = message.text;
      break;
    case 'confirmation':
      element('draft').textContent = message.text;
      element('confirmation').hidden = !message.text;
      break;
    case 'vision_details':
      element('visual-json').textContent = JSON.stringify(message.result, null, 2);
      element('visual-details').hidden = false;
      break;
    case 'safety_alert':
      element('safety-alert').textContent = message.text;
      element('safety-alert').hidden = false;
      break;
    case 'response':
      element('response').textContent = message.text;
      break;
    case 'stop_audio':
      stopPlayback();
      break;
    case 'listen_error':
      releaseCapture(message.message);
      break;
    case 'error':
      audioStatus.textContent = message.message;
      break;
    case 'resources':
      element('cpu').textContent = `${message.cpu_percent}%`;
      element('ram').textContent = `${message.ram_used_mib} / ${message.ram_total_mib} MiB`;
      break;
  }
}

async function connect() {
  context ??= new AudioContext();
  await context.resume();
  if (socket?.readyState === WebSocket.OPEN) return;
  if (connection) return connection;
  audioStatus.textContent = 'Connecting to UNO Q…';
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const client = new WebSocket(`${protocol}//${location.host}/ws/audio`);
  socket = client;
  client.binaryType = 'arraybuffer';
  client.addEventListener('message', receive);
  connection = new Promise((resolve, reject) => {
    const timeout = setTimeout(() => client.close(), 6000);
    client.addEventListener('open', () => {
      clearTimeout(timeout);
      settings();
      resolve();
    }, { once: true });
    client.addEventListener('close', () => {
      clearTimeout(timeout);
      socket = undefined;
      stopPlayback();
      metadata = undefined;
      releaseCapture();
      audioStatus.textContent = 'Audio disconnected. Use an audio control to reconnect.';
      reject(new Error('Could not connect audio to UNO Q.'));
    }, { once: true });
  }).finally(() => { connection = undefined; });
  return connection;
}

async function startListening() {
  if (speech) {
    micStatus.textContent = 'Wait for speech to finish or press Stop.';
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    micStatus.textContent = 'Open this app on localhost or HTTPS to use a microphone.';
    return;
  }
  microphone.disabled = true;
  micStatus.textContent = 'Opening microphone…';
  const current = { phase: 'starting' };
  capture = current;
  try {
    await connect();
    worklet ??= context.audioWorklet.addModule('/pcm-worklet.js').catch(error => {
      worklet = undefined;
      throw error;
    });
    await worklet;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true,
    }, video: false });
    if (capture !== current) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    current.stream = stream;
    current.source = context.createMediaStreamSource(stream);
    current.node = new AudioWorkletNode(context, 'pcm-capture', {
      channelCount: 1, channelCountMode: 'explicit', outputChannelCount: [1],
    });
    current.node.port.onmessage = ({ data }) => {
      if (capture !== current) return;
      if (data === 'flushed') {
        clearTimeout(current.timer);
        current.source.disconnect();
        current.node.disconnect();
        current.stream.getTracks().forEach(track => track.stop());
        send({ type: 'finish' });
      } else if (socket?.readyState === WebSocket.OPEN) {
        if (socket.bufferedAmount > 32000) {
          send({ type: 'cancel_listen' });
          releaseCapture('Audio connection is too slow. Try again.');
          return;
        }
        socket.send(data);
      }
    };
    stream.getAudioTracks()[0].addEventListener('ended', () => {
      if (capture !== current) return;
      send({ type: 'cancel_listen' });
      releaseCapture('Microphone disconnected.');
    });
    transcript.textContent = '—';
    micStatus.textContent = 'Starting Whistle on UNO Q…';
    send({ type: 'listen' });
  } catch (error) {
    if (capture === current) releaseCapture(`Microphone unavailable. ${error.message}`);
  }
}

microphone.addEventListener('click', () => {
  if (capture?.phase !== 'listening') {
    void startListening();
    return;
  }
  capture.phase = 'finishing';
  microphone.disabled = true;
  micStatus.textContent = 'Transcribing…';
  micStatus.dataset.listening = 'false';
  capture.node.port.postMessage('flush');
  capture.timer = setTimeout(() => {
    send({ type: 'finish' });
    releaseCapture('Microphone stopped. Waiting for transcription…');
  }, 1000);
});

async function sendAfterConnecting(message) {
  try {
    await connect();
    send(message);
  } catch (error) {
    audioStatus.textContent = error.message;
  }
}

element('speech-form').addEventListener('submit', event => {
  event.preventDefault();
  void sendAfterConnecting({ type: 'speak', text: element('speech-text').value });
});
element('ask-form').addEventListener('submit', event => {
  event.preventDefault();
  element('response').textContent = 'Working on UNO Q…';
  element('visual-details').hidden = true;
  void sendAfterConnecting({ type: 'ask', text: element('ask-text').value });
});
element('confirm-speech').addEventListener('click', () => void sendAfterConnecting({ type: 'confirm', approved: true }));
element('discard-speech').addEventListener('click', () => {
  send({ type: 'confirm', approved: false });
  element('response').textContent = 'Draft discarded.';
});
element('repeat').addEventListener('click', () => void sendAfterConnecting({ type: 'repeat' }));
element('stop-speech').addEventListener('click', () => {
  send({ type: 'stop' });
  stopPlayback();
});
mute.addEventListener('click', () => {
  muted = !muted;
  mute.setAttribute('aria-pressed', String(muted));
  mute.textContent = muted ? 'Unmute' : 'Mute';
  settings();
  if (muted) stopPlayback();
  else void sendAfterConnecting({ type: 'settings', auto: auto.checked, muted,
    speed: element('speech-speed').valueAsNumber, volume: element('speech-volume').valueAsNumber,
    confidence: element('speech-confidence').valueAsNumber });
});
auto.addEventListener('change', async () => {
  try {
    if (auto.checked) await connect();
    settings();
  } catch (error) {
    auto.checked = false;
    audioStatus.textContent = error.message;
  }
});
for (const id of ['speech-speed', 'speech-volume', 'speech-confidence']) {
  element(id).addEventListener('change', settings);
}
window.addEventListener('pagehide', () => {
  releaseCapture();
  stopPlayback();
  socket?.close();
});
