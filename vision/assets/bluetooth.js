const el = id => document.getElementById(id);

const state = { status: null };

async function api(path, method = 'GET', body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
  if (!res.ok) throw new Error(data.error || data.detail || `HTTP ${res.status}`);
  return data;
}

function setDiagResult(text, ok = true) {
  const out = el('bt-diag-result');
  out.textContent = text;
  out.dataset.ok = String(ok);
}

function renderDevices(devices) {
  const container = el('bt-devices');
  container.innerHTML = '';
  if (!devices.length) {
    container.innerHTML = '<li>No Bluetooth devices discovered yet. Click Scan.</li>';
    return;
  }
  for (const dev of devices) {
    const li = document.createElement('li');
    const bat = dev.battery != null ? ` · Battery ${dev.battery}%` : '';
    const pref = dev.is_preferred ? ' ★ Preferred' : '';
    const badges = [
      dev.connected ? 'Connected' : (dev.paired ? 'Paired' : 'Available'),
      dev.trusted ? 'Trusted' : null,
      dev.profile !== 'Disconnected' ? dev.profile : null,
    ].filter(Boolean).join(' · ');

    const info = document.createElement('div');
    info.innerHTML = `<strong>${dev.name}</strong> <code>${dev.address}</code>${pref}${bat}<br><small>${badges}</small>`;
    li.appendChild(info);

    const actions = document.createElement('div');
    actions.className = 'audio-controls';

    if (!dev.paired) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = 'Pair & Connect';
      btn.onclick = () => runAction('/api/bluetooth/pair', { address: dev.address, connect: true }, `Paired ${dev.name}`);
      actions.appendChild(btn);
    } else {
      const connBtn = document.createElement('button');
      connBtn.type = 'button';
      connBtn.textContent = dev.connected ? 'Disconnect' : 'Connect';
      connBtn.onclick = () => runAction(
        dev.connected ? '/api/bluetooth/disconnect' : '/api/bluetooth/connect',
        { address: dev.address },
        `${dev.connected ? 'Disconnected' : 'Connected'} ${dev.name}`
      );
      actions.appendChild(connBtn);

      if (!dev.is_preferred) {
        const prefBtn = document.createElement('button');
        prefBtn.type = 'button';
        prefBtn.textContent = 'Set Preferred';
        prefBtn.onclick = () => runAction('/api/bluetooth/config', { preferred_address: dev.address }, `Preferred set to ${dev.name}`);
        actions.appendChild(prefBtn);
      }

      const forgetBtn = document.createElement('button');
      forgetBtn.type = 'button';
      forgetBtn.textContent = 'Forget';
      forgetBtn.onclick = () => runAction('/api/bluetooth/forget', { address: dev.address }, `Forgot ${dev.name}`);
      actions.appendChild(forgetBtn);
    }

    li.appendChild(actions);
    container.appendChild(li);
  }
}

async function runAction(path, body, okMsg) {
  try {
    el('bt-status-msg').textContent = 'Working…';
    await api(path, 'POST', body);
    el('bt-status-msg').textContent = okMsg;
    await refreshStatus();
  } catch (err) {
    el('bt-status-msg').textContent = `Error: ${err.message}`;
  }
}

export async function refreshStatus() {
  try {
    const data = await api('/api/bluetooth/status');
    state.status = data;
    const adp = data.adapter || {};
    const cfg = data.config || {};
    const svc = data.services || {};
    const routing = data.routing || {};

    el('bt-power').checked = Boolean(adp.powered);
    el('bt-auto-reconnect').checked = Boolean(cfg.auto_reconnect);
    el('bt-output-mode').value = cfg.output_mode || 'phone';
    el('quick-output-mode').value = cfg.output_mode || 'phone';
    el('bt-phone-vol').value = cfg.phone_volume ?? 85;
    el('bt-vol').value = cfg.bt_volume ?? 80;
    el('bt-fallback').value = cfg.fallback_mode || 'phone';
    el('bt-private-fallback').checked = Boolean(cfg.private_fallback);
    el('bt-safety-fallback').checked = cfg.safety_fallback !== false;

    const connectedDev = (data.devices || []).find(d => d.connected);
    el('bt-conn-summary').textContent = connectedDev
      ? `${connectedDev.name}${connectedDev.battery != null ? ` (${connectedDev.battery}%)` : ''} · ${connectedDev.profile}`
      : (adp.powered ? 'No TWS connected' : 'Bluetooth disabled');

    const actual = (routing.actual_destinations || []).join(' + ') || 'none';
    el('routing-status').textContent = `Requested: ${cfg.output_mode || 'phone'} · Active: ${actual}${routing.last_notice ? ' · ' + routing.last_notice : ''}`;

    el('diag-adapter').textContent = adp.available ? `${adp.name} (${adp.address}) · ${adp.powered ? 'Powered' : 'Off'}` : 'Unavailable';
    el('diag-bluez').textContent = svc.bluez || 'unknown';
    el('diag-audio-srv').textContent = svc.pipewire || 'unknown';
    el('diag-sinks').textContent = (data.sinks || []).map(s => s.name).join(', ') || 'None';
    el('diag-profile').textContent = connectedDev ? connectedDev.profile : 'None';
    el('diag-bt-lat').textContent = routing.last_bt_latency_ms != null ? `${routing.last_bt_latency_ms} ms` : '—';
    el('diag-bt-err').textContent = routing.last_error || 'None';

    renderDevices(data.devices || []);

    const evList = el('bt-events');
    evList.innerHTML = '';
    for (const ev of (data.events || []).slice(0, 10)) {
      const li = document.createElement('li');
      li.textContent = `${ev.time} · ${ev.type}: ${ev.detail}`;
      evList.appendChild(li);
    }
  } catch (err) {
    el('bt-status-msg').textContent = `Bluetooth status unavailable: ${err.message}`;
  }
}

async function saveConfig(patch) {
  await runAction('/api/bluetooth/config', patch, 'Audio & Bluetooth settings saved.');
}

el('bt-power')?.addEventListener('change', e =>
  runAction('/api/bluetooth/power', { enabled: e.target.checked }, `Bluetooth ${e.target.checked ? 'enabled' : 'disabled'}`));

el('bt-scan')?.addEventListener('click', async () => {
  await runAction('/api/bluetooth/scan', { seconds: 8 }, 'Scanning nearby Bluetooth devices for 8s…');
  setTimeout(refreshStatus, 4000);
  setTimeout(refreshStatus, 8500);
});

el('bt-auto-reconnect')?.addEventListener('change', e => saveConfig({ auto_reconnect: e.target.checked }));
el('bt-output-mode')?.addEventListener('change', e => saveConfig({ output_mode: e.target.value }));
el('quick-output-mode')?.addEventListener('change', e => saveConfig({ output_mode: e.target.value }));
el('bt-phone-vol')?.addEventListener('change', e => saveConfig({ phone_volume: Number(e.target.value) }));
el('bt-vol')?.addEventListener('change', e => saveConfig({ bt_volume: Number(e.target.value) }));
el('bt-fallback')?.addEventListener('change', e => saveConfig({ fallback_mode: e.target.value }));
el('bt-private-fallback')?.addEventListener('change', e => saveConfig({ private_fallback: e.target.checked }));
el('bt-safety-fallback')?.addEventListener('change', e => saveConfig({ safety_fallback: e.target.checked }));

el('bt-test-sound')?.addEventListener('click', () => {
  el('speech-text').value = '141 Bluetooth audio test.';
  el('speech-form').dispatchEvent(new Event('submit', { cancelable: true }));
});

el('test-phone')?.addEventListener('click', () => {
  el('speech-text').value = 'Phone speaker diagnostic test.';
  el('speech-form').dispatchEvent(new Event('submit', { cancelable: true }));
  setDiagResult('Phone playback triggered via WebSocket.', true);
});

el('test-bt')?.addEventListener('click', async () => {
  try {
    const r = await api('/api/audio/test', 'POST', { test: 'bluetooth' });
    setDiagResult(r.ok ? `Bluetooth playback OK (synth ${r.synth_ms}ms, pw-play ${r.ms}ms)` : `Bluetooth playback FAILED: ${r.error}`, r.ok);
  } catch (err) {
    setDiagResult(`Bluetooth playback FAILED: ${err.message}`, false);
  }
});

el('test-both')?.addEventListener('click', async () => {
  await saveConfig({ output_mode: 'both' });
  el('speech-text').value = 'Simultaneous phone and Bluetooth playback test.';
  el('speech-form').dispatchEvent(new Event('submit', { cancelable: true }));
  setDiagResult('Simultaneous playback triggered (Phone + Bluetooth).', true);
});

el('test-reconnect')?.addEventListener('click', async () => {
  try {
    const r = await api('/api/audio/test', 'POST', { test: 'reconnect' });
    setDiagResult(`Reconnect trigger: ${JSON.stringify(r)}`, r.ok);
    await refreshStatus();
  } catch (err) {
    setDiagResult(`Reconnect FAILED: ${err.message}`, false);
  }
});

el('test-fallback')?.addEventListener('click', async () => {
  try {
    const r = await api('/api/audio/test', 'POST', { test: 'fallback' });
    setDiagResult(`Fallback test -> Normal: [${r.normal_destinations.join(',')}] (${r.normal_notice}) | Private: [${r.private_destinations.join(',')}] (${r.private_notice})`, true);
  } catch (err) {
    setDiagResult(`Fallback test FAILED: ${err.message}`, false);
  }
});

refreshStatus();
setInterval(refreshStatus, 6000);
