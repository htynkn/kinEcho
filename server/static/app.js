/* KinEcho 手机网页：听留言 / 按住说话 / 查设备状态
 *
 * 只在浏览器里做三件事：
 *   1. 录音 -> 16 kHz 单声道 16 bit WAV（设备端只认这种，且自己不用转码）
 *   2. 列表轮询（5 秒一次），展示上行（孩子）和下行（父母）留言
 *   3. 播放（<audio> 靠同源 cookie 鉴权，URL 里不带任何凭据）并回报已听
 *
 * 鉴权：输入管理员密码 -> POST /api/v1/session -> 服务端下发 HttpOnly cookie。
 * 密码本身不进 localStorage，也不拼进任何 URL（那样会落到访问日志里）。
 */
(() => {
  'use strict';

  const MAX_RECORD_MS = 30_000;
  const MIN_RECORD_MS = 300;
  const TARGET_RATE = 16000;
  const POLL_MS = 5000;

  const $ = (id) => document.getElementById(id);
  const el = {
    dot: $('online-dot'),
    status: $('status-text'),
    list: $('messages'),
    empty: $('empty'),
    hint: $('hint'),
    recBtn: $('rec-btn'),
    recLabel: $('rec-label'),
    recTimer: $('rec-timer'),
    tip: $('composer-tip'),
    logout: $('logout-btn'),
    login: $('login'),
    loginForm: $('login-form'),
    passwordInput: $('password-input'),
    loginError: $('login-error'),
    pairBtn: $('pair-btn'),
    pair: $('pair'),
    pairCode: $('pair-code'),
    pairClose: $('pair-close'),
    pairError: $('pair-error'),
    deviceList: $('device-list'),
  };

  const state = {
    authed: false,
    messages: [],
    polling: null,
    recording: false,
    uploads: 0,
  };

  // ------------------------------------------------------------------ 网络

  async function api(path, opts = {}) {
    const res = await fetch(path, Object.assign({ credentials: 'same-origin' }, opts, {
      headers: opts.headers || {},
    }));
    if (res.status === 401) {
      setAuthed(false);
      throw new Error('unauthorized');
    }
    if (!res.ok) {
      let detail = `${res.status}`;
      try {
        const body = await res.json();
        detail = body.detail || body.error || detail;
      } catch (_) { /* 忽略 */ }
      throw new Error(detail);
    }
    return res.status === 204 ? null : res.json();
  }

  function setAuthed(authed) {
    state.authed = authed;
    el.logout.hidden = !authed;
    if (!authed) {
      el.login.hidden = false;
      setTimeout(() => el.passwordInput.focus(), 50);
    } else {
      el.login.hidden = true;
      el.loginError.textContent = '';
    }
  }

  el.loginForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const password = el.passwordInput.value;
    if (!password) return;
    el.loginError.textContent = '';
    try {
      await api('/api/v1/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      el.passwordInput.value = '';
      setAuthed(true);
      refresh();
    } catch (err) {
      el.loginError.textContent = err.message === 'unauthorized' ? '密码不对' : err.message;
    }
  });

  el.logout.addEventListener('click', async () => {
    try { await api('/api/v1/session', { method: 'DELETE' }); } catch (_) { /* 忽略 */ }
    state.messages = [];
    render();
    el.status.textContent = '';
    setAuthed(false);
  });

  // -------------------------------------------------------------- 设备管理

  async function openPairSheet() {
    el.pairError.textContent = '';
    el.pair.hidden = false;
    await refreshDevices();
  }

  async function refreshDevices() {
    try {
      const [pair, devices] = await Promise.all([
        api('/api/v1/devices/pair_code', { method: 'POST' }),
        api('/api/v1/devices'),
      ]);
      el.pairCode.textContent = pair.code;
      renderDevices(devices.devices || [], pair.expires_at);
    } catch (err) {
      el.pairError.textContent = `拿配对码失败：${err.message}`;
      el.pairCode.textContent = '····-····';
      renderDevices([], 0);
    }
  }

  function renderDevices(devices, expiresAt) {
    el.deviceList.innerHTML = '';
    if (!devices.length) {
      const li = document.createElement('li');
      li.innerHTML = '<span class="dev-meta">还没有设备配对过</span>';
      el.deviceList.appendChild(li);
      return;
    }
    for (const dev of devices) {
      const li = document.createElement('li');
      const seen = dev.last_seen ? fmtTime(dev.last_seen) : '从未上线';
      li.innerHTML = `
        <span>
          <b>${dev.device}</b>
          <span class="dev-meta">${dev.online ? '在线' : '离线'} · 最后一次 ${seen}</span>
        </span>
        <button class="revoke" type="button">移除</button>`;
      li.querySelector('.revoke').addEventListener('click', () => revokeDevice(dev.device));
      el.deviceList.appendChild(li);
    }
    if (expiresAt) {
      const li = document.createElement('li');
      li.innerHTML = '<span class="dev-meta">配对码过期后就作废，关闭窗口不会自动刷新</span>';
      el.deviceList.appendChild(li);
    }
  }

  async function revokeDevice(name) {
    if (!confirm(`移除设备「${name}」？它下次联网就会失效，需要重新配对。`)) return;
    try {
      await api(`/api/v1/devices/${encodeURIComponent(name)}`, { method: 'DELETE' });
      await refreshDevices();
    } catch (err) {
      el.pairError.textContent = `移除失败：${err.message}`;
    }
  }

  el.pairBtn.addEventListener('click', openPairSheet);
  el.pairClose.addEventListener('click', () => { el.pair.hidden = true; });
  el.pair.addEventListener('click', (ev) => {
    if (ev.target === el.pair) el.pair.hidden = true;
  });

  // ------------------------------------------------------------------ 列表

  function fmtTime(ms) {
    const d = new Date(ms);
    const now = new Date();
    const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
    if (d.toDateString() === now.toDateString()) return hm;
    const md = `${d.getMonth() + 1}月${d.getDate()}日`;
    return `${md} ${hm}`;
  }

  function fmtDur(ms) {
    const total = Math.max(1, Math.round(ms / 1000));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
  }

  function renderStatus(status) {
    const device = (status.devices || [])[0];
    if (!device) return;
    el.dot.classList.toggle('online', !!device.online);
    const parts = [device.online ? '设备在线' : '设备离线'];
    if (device.pending_to_device) parts.push(`${device.pending_to_device} 条待听`);
    el.status.textContent = parts.join(' · ');
  }

  function render() {
    el.empty.hidden = state.messages.length > 0;
    el.list.innerHTML = '';
    for (const msg of state.messages) {
      el.list.appendChild(renderOne(msg));
    }
    // 轮询会重建列表，正在播的那条要把"播放中"的样子补回来
    if (playingId != null) {
      const li = el.list.querySelector(`.msg[data-id="${playingId}"]`);
      if (li) {
        li.classList.add('playing');
        li.querySelector('.play').textContent = '⏸';
      }
    }
  }

  function renderOne(msg) {
    const up = msg.direction === 'up';
    const li = document.createElement('li');
    li.className = `msg ${msg.direction}` + (msg.played_at ? '' : ' unplayed');
    li.dataset.id = String(msg.id);
    li.innerHTML = `
      <div class="avatar">${up ? '🧒' : '👩'}</div>
      <div class="meta">
        <div class="who">${up ? '孩子' : '我'}</div>
        <div class="sub">
          <span>${fmtTime(msg.created_at)}</span>
          <span>${fmtDur(msg.duration_ms)}</span>
          <span class="badge${msg.played_at ? '' : ' new'}">${msg.played_at ? (up ? '已听' : '已播') : (up ? '未听' : '待播')}</span>
        </div>
        <div class="bar"><i></i></div>
      </div>
      <div class="actions">
        <button class="play" aria-label="播放">▶</button>
        <button class="del" aria-label="删除">✕</button>
      </div>`;

    li.querySelector('.play').addEventListener('click', () => play(msg, li));
    li.querySelector('.del').addEventListener('click', () => remove(msg, li));
    return li;
  }

  async function refresh() {
    if (!state.authed) return;
    try {
      const [list, status] = await Promise.all([
        api('/api/v1/messages?limit=100'),
        api('/api/v1/status'),
      ]);
      // 服务端按 id 倒序返回；保持“最新的在最上面”
      state.messages = list.messages;
      renderStatus(status);
      render();
    } catch (err) {
      if (String(err.message) !== 'unauthorized') {
        el.status.textContent = `读取失败：${err.message}`;
      }
    }
  }

  function schedulePoll() {
    clearInterval(state.polling);
    state.polling = setInterval(refresh, POLL_MS);
  }

  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refresh();
  });

  // ------------------------------------------------------------------ 播放

  const player = new Audio();
  let playingId = null;

  function stopPlayback() {
    player.pause();
    playingId = null;
    document.querySelectorAll('.msg.playing').forEach((n) => {
      n.classList.remove('playing');
      n.querySelector('.play').textContent = '▶';
      n.querySelector('.bar > i').style.width = '0%';
    });
  }

  async function play(msg, li) {
    if (playingId === msg.id) { stopPlayback(); return; }
    stopPlayback();
    playingId = msg.id;
    li.classList.add('playing');
    li.querySelector('.play').textContent = '⏸';
    player.src = msg.audio_url;
    try {
      await player.play();
    } catch (err) {
      stopPlayback();
      el.tip.textContent = `播放失败：${err.message}`;
    }
  }

  player.addEventListener('timeupdate', () => {
    if (playingId == null) return;
    const li = el.list.querySelector(`.msg[data-id="${playingId}"]`);
    if (!li || !player.duration) return;
    li.querySelector('.bar > i').style.width = `${(player.currentTime / player.duration) * 100}%`;
  });

  player.addEventListener('ended', () => {
    const msg = state.messages.find((m) => m.id === playingId);
    stopPlayback();
    if (msg && !msg.played_at) markPlayed(msg);
  });

  player.addEventListener('error', () => {
    if (playingId != null) {
      el.tip.textContent = '这条语音播放不了，可能已被清理';
      stopPlayback();
    }
  });

  async function markPlayed(msg) {
    try {
      await api(`/api/v1/messages/${msg.id}/played`, { method: 'POST' });
      msg.played_at = Date.now();
      render();
    } catch (_) { /* 忽略 */ }
  }

  async function remove(msg, li) {
    if (!confirm('删除这条留言？删除后不可恢复。')) return;
    try {
      await api(`/api/v1/messages/${msg.id}`, { method: 'DELETE' });
      li.remove();
      state.messages = state.messages.filter((m) => m.id !== msg.id);
      el.empty.hidden = state.messages.length > 0;
    } catch (err) {
      el.tip.textContent = `删除失败：${err.message}`;
    }
  }

  // ------------------------------------------------------------------ 录音

  let rec = null; // {ctx, stream, node, chunks, startedAt, timer, autoStop}

  const canRecord = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

  if (!canRecord) {
    el.recBtn.disabled = true;
    el.recLabel.textContent = '需要 HTTPS';
    el.tip.innerHTML = '浏览器只允许在 HTTPS 或 localhost 下录音。' +
      '请用 <b>server/tools/gen_cert.sh</b> 生成证书后以 https 打开，' +
      '或<input type="file" id="wav-file" accept=".wav,audio/wav" style="width:130px">上传 WAV。';
    const file = $('wav-file');
    if (file) {
      file.addEventListener('change', async () => {
        const f = file.files && file.files[0];
        if (f) await upload(f, f.name);
        file.value = '';
      });
    }
  }

  function startRecord() {
    if (state.recording) return;
    stopPlayback();
    navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    }).then((stream) => {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      const ctx = new Ctx();
      const source = ctx.createMediaStreamSource(stream);
      // ScriptProcessor 已经废弃，但兼容性最好（iOS 14+ / Android Chrome 都能用）
      const node = ctx.createScriptProcessor(4096, 1, 1);
      const chunks = [];
      node.onaudioprocess = (ev) => {
        if (!state.recording) return;
        chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
      };
      source.connect(node);
      node.connect(ctx.destination); // 不写输出，接出去只是为了让处理回调跑起来
      rec = { ctx, stream, node, source, chunks, startedAt: performance.now(), timer: null, autoStop: null };
      state.recording = true;
      el.recBtn.classList.add('recording');
      el.tip.textContent = '正在录音…松手发送';
      if (navigator.vibrate) navigator.vibrate(15);
      tick();
      rec.timer = setInterval(tick, 100);
      rec.autoStop = setTimeout(() => finishRecord(true), MAX_RECORD_MS);
    }).catch((err) => {
      el.tip.textContent = `麦克风打不开：${err.message || err.name}`;
    });
  }

  function tick() {
    if (!rec) return;
    const secs = (performance.now() - rec.startedAt) / 1000;
    el.recTimer.textContent = `${secs.toFixed(1)}s`;
    if (secs * 1000 >= MAX_RECORD_MS - 40) el.recTimer.textContent = '到 30 秒了';
  }

  async function finishRecord(auto) {
    if (!state.recording || !rec) return;
    state.recording = false;
    clearInterval(rec.timer);
    clearTimeout(rec.autoStop);
    const current = rec;
    rec = null;
    el.recBtn.classList.remove('recording');
    el.recTimer.textContent = '0.0s';

    const durationMs = performance.now() - current.startedAt;
    const rate = current.ctx.sampleRate || 48000;
    try { current.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    try { current.node.disconnect(); current.source.disconnect(); current.ctx.close(); } catch (_) {}

    if (durationMs < MIN_RECORD_MS) {
      el.tip.textContent = '说太短了，再按住久一点';
      if (auto) el.tip.textContent = '';
      return;
    }

    const pcm = concat(current.chunks);
    const wav = encodeWav(normalize(downsample(pcm, rate, TARGET_RATE)), TARGET_RATE);
    if (navigator.vibrate) navigator.vibrate([10, 40, 10]);
    await upload(wav, `kinecho-${Date.now()}.wav`);
  }

  function concat(chunks) {
    let len = 0;
    chunks.forEach((c) => { len += c.length; });
    const out = new Float32Array(len);
    let off = 0;
    chunks.forEach((c) => { out.set(c, off); off += c.length; });
    return out;
  }

  /** 盒式滤波降采样，顺便当低通，避免混叠。 */
  function downsample(data, inRate, outRate) {
    if (!inRate || outRate >= inRate) return data;
    const ratio = inRate / outRate;
    const outLen = Math.floor(data.length / ratio);
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(Math.floor((i + 1) * ratio), data.length);
      let sum = 0;
      for (let j = start; j < end; j++) sum += data[j];
      out[i] = sum / Math.max(1, end - start);
    }
    return out;
  }

  /** 去直流 + 小音量补偿，避免手机上说话太轻听不见。 */
  function normalize(data) {
    if (!data.length) return data;
    let sum = 0;
    for (let i = 0; i < data.length; i++) sum += data[i];
    const mean = sum / data.length;
    let peak = 0;
    for (let i = 0; i < data.length; i++) {
      const v = data[i] - mean;
      data[i] = v;
      const a = Math.abs(v);
      if (a > peak) peak = a;
    }
    if (peak > 0.001 && peak < 0.35) {
      const gain = Math.min(0.6 / peak, 8);
      for (let i = 0; i < data.length; i++) {
        let v = data[i] * gain;
        if (v > 0.99) v = 0.99;
        if (v < -0.99) v = -0.99;
        data[i] = v;
      }
    }
    return data;
  }

  function encodeWav(samples, rate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const writeStr = (off, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
    };
    writeStr(0, 'RIFF');
    view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, 'WAVE');
    writeStr(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, 'data');
    view.setUint32(40, samples.length * 2, true);
    let off = 44;
    for (let i = 0; i < samples.length; i++, off += 2) {
      view.setInt16(off, Math.max(-1, Math.min(1, samples[i])) * 0x7fff, true);
    }
    return new Blob([buffer], { type: 'audio/wav' });
  }

  async function upload(blob, name) {
    state.uploads += 1;
    el.recBtn.classList.add('uploading');
    el.recLabel.textContent = '发送中…';
    el.tip.textContent = `正在发送 ${(blob.size / 1024).toFixed(0)} KB…`;
    try {
      await api('/api/v1/messages?direction=down', {
        method: 'POST',
        headers: { 'Content-Type': 'audio/wav', 'X-Filename': encodeURIComponent(name) },
        body: blob,
      });
      el.tip.textContent = '发送成功，设备会亮绿灯并自己取走';
      await refresh();
    } catch (err) {
      el.tip.textContent = `发送失败：${err.message}`;
    } finally {
      state.uploads -= 1;
      if (state.uploads <= 0) {
        el.recBtn.classList.remove('uploading');
        el.recLabel.textContent = '按住说话';
      }
    }
  }

  // --------------------------------------------------------------- 按键绑定

  const btn = el.recBtn;
  btn.addEventListener('pointerdown', (ev) => {
    if (!canRecord) return;
    ev.preventDefault();
    btn.setPointerCapture?.(ev.pointerId);
    startRecord();
  });
  const end = (ev) => {
    if (!state.recording) return;
    ev.preventDefault();
    finishRecord(false);
  };
  btn.addEventListener('pointerup', end);
  btn.addEventListener('pointercancel', end);
  btn.addEventListener('contextmenu', (ev) => ev.preventDefault());
  // 键盘无障碍：空格按住即录
  btn.addEventListener('keydown', (ev) => {
    if (ev.code === 'Space' && !ev.repeat) { ev.preventDefault(); startRecord(); }
  });
  btn.addEventListener('keyup', (ev) => {
    if (ev.code === 'Space') { ev.preventDefault(); finishRecord(false); }
  });

  // ------------------------------------------------------------------ 启动

  (async function boot() {
    try {
      const info = await api('/api/v1/session');
      setAuthed(!!info.authenticated);
    } catch (_) {
      setAuthed(false);
    }
    if (state.authed) refresh();
    schedulePoll();
  })();
})();
