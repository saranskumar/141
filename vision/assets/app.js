const cameraButton = document.querySelector('#camera');
const status = document.querySelector('#status');
const preview = document.querySelector('#preview');
const output = document.querySelector('#output');
const detections = document.querySelector('#detections');
const fps = document.querySelector('#fps');
const latency = document.querySelector('#latency');
const capture = document.createElement('canvas');
const captureContext = capture.getContext('2d');
const outputContext = output.getContext('2d');
const frameInterval = 500;
let session;

function message(text) {
  const row = document.createElement('li');
  row.textContent = text;
  detections.replaceChildren(row);
}

function resetResults() {
  outputContext.clearRect(0, 0, output.width, output.height);
  fps.textContent = '—';
  latency.textContent = '—';
}

function stopCamera(text = 'Camera off') {
  session?.abort();
  session = undefined;
  preview.srcObject?.getTracks().forEach(track => track.stop());
  preview.srcObject = null;
  resetResults();
  message('Start the camera to detect objects.');
  status.textContent = text;
  cameraButton.textContent = 'Start camera';
}

function showResult(result, timestamps) {
  const { width, height } = result;
  output.width = width;
  output.height = height;
  outputContext.drawImage(capture, 0, 0);
  outputContext.strokeStyle = '#b9edca';
  outputContext.lineWidth = 2;
  outputContext.font = 'bold 14px system-ui';

  const rows = result.detections.map(({ class_name, confidence, bounding_box_xyxy }) => {
    const [left, top, right, bottom] = bounding_box_xyxy;
    const score = `${Number(confidence).toFixed(1)}%`;
    const label = `${class_name} ${score}`;
    const labelWidth = Math.min(width, outputContext.measureText(label).width + 10);
    const labelX = Math.max(0, Math.min(left, width - labelWidth));
    const labelY = Math.max(0, top - 22);
    outputContext.strokeRect(left, top, right - left, bottom - top);
    outputContext.fillStyle = '#b9edca';
    outputContext.fillRect(labelX, labelY, labelWidth, 22);
    outputContext.fillStyle = '#122418';
    outputContext.fillText(label, labelX + 5, labelY + 16, labelWidth - 10);

    const row = document.createElement('li');
    const name = document.createElement('span');
    const value = document.createElement('span');
    name.textContent = class_name;
    value.textContent = score;
    row.append(name, value);
    return row;
  });
  if (rows.length) detections.replaceChildren(...rows);
  else message('No objects above 50% confidence.');

  timestamps.push(performance.now());
  if (timestamps.length > 5) timestamps.shift();
  if (timestamps.length > 1) {
    const elapsed = timestamps.at(-1) - timestamps[0];
    fps.textContent = ((1000 * (timestamps.length - 1)) / elapsed).toFixed(1);
  }
  latency.textContent = `${result.inference_ms} ms`;
}

async function detectFrames(signal) {
  const timestamps = [];
  while (!signal.aborted) {
    const started = performance.now();
    try {
      if (preview.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
        const scale = Math.min(1, 640 / Math.max(preview.videoWidth, preview.videoHeight));
        capture.width = Math.max(1, Math.round(preview.videoWidth * scale));
        capture.height = Math.max(1, Math.round(preview.videoHeight * scale));
        captureContext.drawImage(preview, 0, 0, capture.width, capture.height);
        const frame = await new Promise(resolve => capture.toBlob(resolve, 'image/jpeg', 0.72));
        if (!frame) throw new Error('The browser could not capture a JPEG frame.');
        const response = await fetch('/api/detect', {
          method: 'POST',
          headers: { 'Content-Type': 'image/jpeg' },
          body: frame,
          signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
        });
        if (!response.ok) {
          const error = await response.json().catch(() => ({}));
          throw new Error(error.detail ?? `UNO Q returned HTTP ${response.status}.`);
        }
        const result = await response.json();
        if (signal.aborted) return;
        showResult(result, timestamps);
        if (status.textContent !== 'Detecting on UNO Q') status.textContent = 'Detecting on UNO Q';
      }
    } catch (error) {
      if (signal.aborted) return;
      timestamps.length = 0;
      resetResults();
      message('Waiting for the next detection.');
      status.textContent = `${error.message} Retrying…`;
    }
    await new Promise(resolve => setTimeout(resolve, Math.max(0, frameInterval - (performance.now() - started))));
  }
}

cameraButton.addEventListener('click', async () => {
  if (session) {
    stopCamera();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    const httpsUrl = `https://${location.hostname}:8443${location.pathname}`;
    status.innerHTML = location.protocol === 'http:' && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1'
      ? `Camera requires HTTPS on network devices. Open <a href="${httpsUrl}">${httpsUrl}</a>`
      : 'Open this page on localhost or HTTPS (port 8443) to use your camera.';
    return;
  }

  const controller = new AbortController();
  session = controller;
  cameraButton.textContent = 'Stop camera';
  status.textContent = 'Waiting for camera permission…';
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 } },
      audio: false,
    });
    if (controller.signal.aborted) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    preview.srcObject = stream;
    stream.getVideoTracks()[0].addEventListener('ended', () => stopCamera('Camera disconnected.'));
    await preview.play();
  } catch (error) {
    if (!controller.signal.aborted) stopCamera(`Camera unavailable. ${error.message}`);
    return;
  }
  if (controller.signal.aborted) return;
  status.textContent = 'Sending frames to UNO Q…';
  void detectFrames(controller.signal);
});

window.addEventListener('pagehide', () => stopCamera());

if (location.protocol === 'http:' && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1') {
  const httpsUrl = `https://${location.hostname}:8443${location.pathname}`;
  status.innerHTML = `Network HTTP blocks camera/mic. Open <a href="${httpsUrl}">${httpsUrl}</a>`;
}
