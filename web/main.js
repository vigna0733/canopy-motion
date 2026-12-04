// Parameter panel (architecture B). This page never renders final pixels:
// it POSTs parameters to the local Python server (/render), which runs the
// quality engine and returns a PNG/MP4. Quality therefore matches the approved
// Python previews; the browser is only the control surface.

const P = {
  hue: 110, hue_spread: 12, sat: 0.62, density: 1.0,
  defocus: 1.5, gap_scale: 1.55,
  exposure: 1.65, contrast: 0.56, bloom: 0.72, vignette: 0.30, grain: 0.05,
  yaw_rate: 19.52, shutter: 0.11, roll: 2.0, rs: 0.25, pitch: 21,
  frag_density: 1.0, frag_size: 1.0, frag_feather: 0.22, frag_defocus: 1.0,
  frag_reshuffle: 0,
};

const PRESETS = {
  '一': {
    hue: 110, hue_spread: 12, sat: 0.62, density: 1.0, defocus: 1.5, gap_scale: 1.55,
    exposure: 1.65, contrast: 0.56, bloom: 0.72, vignette: 0.30, grain: 0.05,
  },
  '二': {
    hue: 114, hue_spread: 10, sat: 0.66, density: 0.95, defocus: 1.6, gap_scale: 1.4,
    exposure: 1.45, contrast: 0.62, bloom: 0.48, vignette: 0.36, grain: 0.055,
  },
  '三': {
    hue: 108, hue_spread: 14, sat: 0.60, density: 1.5, defocus: 0.4, gap_scale: 1.3,
    exposure: 1.62, contrast: 0.52, bloom: 0.35, vignette: 0.28, grain: 0.05,
  },
  '四': {
    hue: 128, hue_spread: 14, sat: 0.58, density: 1.0, defocus: 1.0, gap_scale: 1.5,
    exposure: 1.55, contrast: 0.54, bloom: 0.50, vignette: 0.34, grain: 0.05,
  },
  '五': {
    hue: 96, hue_spread: 14, sat: 0.66, density: 1.0, defocus: 1.0, gap_scale: 1.5,
    exposure: 1.66, contrast: 0.50, bloom: 0.55, vignette: 0.26, grain: 0.045,
  },
};

const CONTROLS = [
  { key: 'hue', label: '绿色色相', min: 70, max: 160, step: 1, unit: '°' },
  { key: 'hue_spread', label: '色相分布', min: 0, max: 30, step: 1 },
  { key: 'sat', label: '饱和度', min: 0.2, max: 1, step: 0.01 },
  { key: 'density', label: '叶片密度', min: 0.5, max: 2.0, step: 0.05 },
  { key: 'defocus', label: '柔焦强度', min: 0.3, max: 2.5, step: 0.05 },
  { key: 'gap_scale', label: '天空占比', min: 0.8, max: 2.2, step: 0.05 },
  { key: 'yaw_rate', label: '旋转速度', min: 4, max: 45, step: 0.1, unit: '°/s' },
  { key: 'shutter', label: '快门时长', min: 0.02, max: 0.2, step: 0.005, unit: 's' },
  { key: 'roll', label: '静态倾角', min: -4, max: 4, step: 0.1, unit: '°' },
  { key: 'pitch', label: '仰角 pitch', min: -5, max: 35, step: 0.5, unit: '°' },
  { key: 'rs', label: '滚动快门', min: 0, max: 0.5, step: 0.01 },
  { key: 'exposure', label: '曝光', min: 0.9, max: 2.4, step: 0.01 },
  { key: 'contrast', label: '对比度', min: 0.2, max: 0.8, step: 0.01 },
  { key: 'bloom', label: '高光柔光', min: 0.15, max: 1.0, step: 0.01 },
  { key: 'vignette', label: '暗角', min: 0, max: 0.6, step: 0.01 },
  { key: 'grain', label: '颗粒', min: 0, max: 0.12, step: 0.005 },
];

const FRAG_CONTROLS = [
  { key: 'frag_density', label: '碎块密度', min: 0.4, max: 2.0, step: 0.05 },
  { key: 'frag_size', label: '碎块大小', min: 0.6, max: 2.0, step: 0.05 },
  { key: 'frag_feather', label: '羽化', min: 0.08, max: 0.4, step: 0.01 },
  { key: 'frag_defocus', label: '景深分层', min: 0, max: 2.0, step: 0.05 },
  { key: 'frag_reshuffle', label: '重洗周期', min: 0, max: 24, step: 1, unit: '帧' },
];

const img = document.getElementById('preview');
const video = document.getElementById('videopreview');
const placeholder = document.getElementById('placeholder');
const statusEl = document.getElementById('status');

let seconds = 8;
let busy = false;
let fragSeed = 20261203;
let renderMode = 'canopy';
let renderToken = 0;

function fmt(v, step) {
  if (step >= 1) return String(Math.round(v));
  const dec = step < 0.01 ? 3 : 2;
  return v.toFixed(dec);
}

function buildControls() {
  const root = document.getElementById('controls');
  root.innerHTML = '';
  for (const cfg of CONTROLS) {
    const wrap = document.createElement('div');
    wrap.className = 'ctrl';
    const lab = document.createElement('div');
    lab.className = 'lab';
    const name = document.createElement('span');
    name.textContent = cfg.label;
    const val = document.createElement('b');
    val.textContent = fmt(P[cfg.key], cfg.step) + (cfg.unit || '');
    lab.appendChild(name); lab.appendChild(val);
    const inp = document.createElement('input');
    inp.type = 'range';
    inp.min = cfg.min; inp.max = cfg.max; inp.step = cfg.step;
    inp.value = P[cfg.key];
    inp.dataset.key = cfg.key;
    inp.addEventListener('input', () => {
      P[cfg.key] = parseFloat(inp.value);
      val.textContent = fmt(P[cfg.key], cfg.step) + (cfg.unit || '');
    });
    wrap.appendChild(lab); wrap.appendChild(inp);
    root.appendChild(wrap);
  }
}

function buildFragControls() {
  const root = document.getElementById('frag-controls');
  if (!root) return;
  root.innerHTML = '';
  for (const cfg of FRAG_CONTROLS) {
    const wrap = document.createElement('div');
    wrap.className = 'ctrl';
    const lab = document.createElement('div');
    lab.className = 'lab';
    const name = document.createElement('span');
    name.textContent = cfg.label;
    const val = document.createElement('b');
    val.textContent = fmt(P[cfg.key], cfg.step) + (cfg.unit || '');
    lab.appendChild(name); lab.appendChild(val);
    const inp = document.createElement('input');
    inp.type = 'range';
    inp.min = cfg.min; inp.max = cfg.max; inp.step = cfg.step;
    inp.value = P[cfg.key];
    inp.dataset.fragkey = cfg.key;
    inp.addEventListener('input', () => {
      P[cfg.key] = parseFloat(inp.value);
      val.textContent = fmt(P[cfg.key], cfg.step) + (cfg.unit || '');
    });
    wrap.appendChild(lab); wrap.appendChild(inp);
    root.appendChild(wrap);
  }
}

function syncFragControls() {
  document.querySelectorAll('#frag-controls input[type="range"]').forEach(inp => {
    const key = inp.dataset.fragkey;
    const cfg = FRAG_CONTROLS.find(c => c.key === key);
    if (!cfg) return;
    inp.value = P[key];
    const val = inp.parentElement.querySelector('.lab b');
    if (val) val.textContent = fmt(P[key], cfg.step) + (cfg.unit || '');
  });
}

function syncControls() {
  document.querySelectorAll('#controls input[type="range"]').forEach(inp => {
    const key = inp.dataset.key;
    const cfg = CONTROLS.find(c => c.key === key);
    if (!cfg) return;
    inp.value = P[key];
    const val = inp.parentElement.querySelector('.lab b');
    if (val) val.textContent = fmt(P[key], cfg.step) + (cfg.unit || '');
  });
}

function syncSonify() {
  document.querySelectorAll('#sonify input[type="range"]').forEach(inp => {
    const key = inp.dataset.key;
    const cfg = SON_CONTROLS.find(c => c.key === key);
    if (!cfg) return;
    inp.value = SON[key];
    const val = inp.parentElement.querySelector('.lab b');
    if (val) val.textContent = fmt(SON[key], cfg.step) + (cfg.unit || '');
  });
}

function randVal(cfg) {
  const n = Math.round((cfg.max - cfg.min) / cfg.step);
  const i = Math.floor(Math.random() * (n + 1));
  return +(cfg.min + i * cfg.step).toFixed(6);
}

function randomizeAll() {
  for (const cfg of CONTROLS) P[cfg.key] = randVal(cfg);
  syncControls();
  for (const cfg of FRAG_CONTROLS) P[cfg.key] = randVal(cfg);
  syncFragControls();
  fragSeed = Math.floor(Math.random() * 1e9);
  for (const cfg of SON_CONTROLS) SON[cfg.key] = randVal(cfg);
  syncSonify();
  if (SON.running) { stopSonify(); startSonify(); }
  render('frame', 720);
}

function setBusy(on, msg) {
  busy = on;
  ['btn-preview', 'btn-full', 'btn-video', 'btn-random', 'btn-shuffle'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = on;
  });
  if (msg) statusEl.textContent = msg;
}

async function render(mode, width) {
  if (busy) return;
  const token = ++renderToken;
  setBusy(true, mode === 'video' ? '渲染视频中…（约 30–120s）' : '渲染中…（首次构建场景约 3–10s）');
  const body = Object.assign({}, P, {
    kind: mode,
    engine: renderMode,
    width: width || 960,
    seconds,
    seed: fragSeed,
    image: (document.getElementById('rimage') || {}).value || '',
  });
  try {
    const res = await fetch('/render', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (token !== renderToken) return;
    if (!res.ok || data.error) throw new Error(data.error || res.statusText);
    const url = data.url + '?t=' + Date.now();
    if (mode === 'video') {
      img.classList.remove('show');
      video.src = url;
      video.classList.add('show');
      video.play().catch(() => {});
    } else {
      video.classList.remove('show');
      video.pause();
      img.src = url;
      img.classList.add('show');
    }
    placeholder.classList.add('hide');
    statusEl.textContent = '完成 · ' + data.name;
  } catch (e) {
    statusEl.textContent = '渲染失败：' + e.message;
  } finally {
    setBusy(false);
  }
}

function applyPreset(name) {
  const p = PRESETS[name];
  if (!p) return;
  Object.assign(P, p);
  syncControls();
}

function init() {
  const sel = document.getElementById('preset');
  for (const name of Object.keys(PRESETS)) {
    const o = document.createElement('option');
    o.value = name; o.textContent = name;
    sel.appendChild(o);
  }
  sel.addEventListener('change', () => applyPreset(sel.value));

  document.getElementById('btn-random').addEventListener('click', randomizeAll);

  const rmode = document.getElementById('rmode');
  const fragGroup = document.getElementById('frag-group');
  const updateMode = () => {
    renderMode = rmode.value;
    fragGroup.style.display = renderMode === 'fragment' ? '' : 'none';
  };
  rmode.value = renderMode;
  rmode.addEventListener('change', updateMode);
  updateMode();

  document.getElementById('btn-shuffle').addEventListener('click', () => {
    fragSeed = Math.floor(Math.random() * 1e9);
    render('frame', 720);
  });

  buildFragControls();

  const sec = document.getElementById('seconds');
  const secval = document.getElementById('secval');
  sec.addEventListener('input', () => {
    seconds = parseFloat(sec.value);
    secval.textContent = seconds.toFixed(1) + 's';
  });

  document.getElementById('btn-preview').addEventListener('click', () => render('frame', 720));
  document.getElementById('btn-full').addEventListener('click', () => render('frame', 1280));
  document.getElementById('btn-video').addEventListener('click', () => render('video', 1280));

  buildControls();
}

init();

// ---------------------------------------------------------------- sonifier
// Real-time scanline sonification of the displayed frame. A vertical line reads
// one column of the image; each row becomes a frequency band (top = high,
// bottom = low) and the R/G/B values drive three detuned oscillators per band.
// This is the vOICe / "scanline spectral" mapping applied to the canopy plate.

const SON = {
  running: false,
  mode: 'static',        // 'static' | 'sweep'
  lineX: 0.45,
  bands: 32,
  sweepHz: 1.0,
  baseHz: 110,
  topHz: 3520,
  detune: 9,
  gain: 0.7,
  cutoff: 3200,
  tilt: 0.85,
  attackMs: 6,
  releaseMs: 140,
  pan: 0.5,
  ctx: null,
  master: null,
  lowpass: null,
  analyser: null,
  dest: null,
  buses: [],
  panners: [],
  tiltTable: [],
  cur: [],
  oscs: [],
  gains: [],
  rec: null,
  chunks: [],
};

const sampleCanvas = document.createElement('canvas');
const sampleCtx = sampleCanvas.getContext('2d', { willReadFrequently: true });
const scanlineEl = document.getElementById('scanline');
const previewWrap = document.getElementById('preview-wrap');

const SON_CONTROLS = [
  { key: 'bands', label: '频带数', min: 12, max: 64, step: 4 },
  { key: 'sweepHz', label: '扫描速度', min: 0.1, max: 12, step: 0.1, unit: 'Hz' },
  { key: 'baseHz', label: '最低音', min: 55, max: 220, step: 1, unit: 'Hz' },
  { key: 'detune', label: 'RGB 失谐', min: 0, max: 40, step: 1, unit: 'cent' },
  { key: 'cutoff', label: '滤波截止', min: 500, max: 8000, step: 50, unit: 'Hz' },
  { key: 'tilt', label: '高频衰减', min: 0, max: 1, step: 0.05 },
  { key: 'attackMs', label: '起音', min: 1, max: 60, step: 1, unit: 'ms' },
  { key: 'releaseMs', label: '释音', min: 20, max: 400, step: 5, unit: 'ms' },
  { key: 'pan', label: '声像宽度', min: 0, max: 1, step: 0.05 },
  { key: 'gain', label: '音量', min: 0, max: 1, step: 0.01 },
];

function sourceEl() {
  const video = document.getElementById('videopreview');
  const img = document.getElementById('preview');
  if (video.classList.contains('show') && video.readyState >= 2 && video.videoWidth) return video;
  if (img.classList.contains('show') && img.complete && img.naturalWidth) return img;
  return null;
}

function imageRect(src) {
  const r = previewWrap.getBoundingClientRect();
  const iw = src.videoWidth || src.naturalWidth || 16;
  const ih = src.videoHeight || src.naturalHeight || 9;
  const scale = Math.min(r.width / iw, r.height / ih);
  const dw = iw * scale;
  const dh = ih * scale;
  return { r, dx: (r.width - dw) / 2, dy: (r.height - dh) / 2, dw, dh };
}

function placeScanline(src, xf) {
  const ir = imageRect(src);
  scanlineEl.style.left = (ir.dx + xf * ir.dw) + 'px';
  scanlineEl.style.top = ir.dy + 'px';
  scanlineEl.style.height = ir.dh + 'px';
  scanlineEl.style.bottom = 'auto';
}

function buildAudio() {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  const master = ctx.createGain();
  master.gain.value = 0;
  const lowpass = ctx.createBiquadFilter();
  lowpass.type = 'lowpass';
  lowpass.frequency.value = SON.cutoff;
  lowpass.Q.value = 0.8;
  const highpass = ctx.createBiquadFilter();
  highpass.type = 'highpass';
  highpass.frequency.value = 30;
  const comp = ctx.createDynamicsCompressor();
  master.connect(lowpass);
  lowpass.connect(highpass);
  highpass.connect(comp);
  comp.connect(ctx.destination);
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  comp.connect(analyser);
  const dest = ctx.createMediaStreamDestination();
  comp.connect(dest);

  // colour buses -> stereo panners (R left, G centre, B right)
  const panners = [];
  const buses = [];
  const panVals = [-SON.pan, 0, SON.pan];
  for (let c = 0; c < 3; c++) {
    const bus = ctx.createGain();
    const pan = ctx.createStereoPanner();
    pan.pan.value = panVals[c];
    bus.connect(pan);
    pan.connect(master);
    buses.push(bus);
    panners.push(pan);
  }

  const N = SON.bands;
  const oscs = [];
  const gains = [];
  SON.tiltTable = [];
  SON.cur = new Array(N * 3).fill(0);
  for (let i = 0; i < N; i++) {
    // row 0 = top = highest pitch
    const f = SON.topHz * Math.pow(SON.baseHz / SON.topHz, i / (N - 1));
    // spectral tilt: soften the top so it is not harsh
    const tilt = 1 / (1 + Math.pow(f / 1100, 1.6) * (SON.tilt * 0.75));
    SON.tiltTable.push(tilt);
    for (let c = 0; c < 3; c++) {
      const osc = ctx.createOscillator();
      osc.type = 'sine';
      const cents = c === 0 ? -SON.detune : (c === 1 ? 0 : SON.detune);
      osc.frequency.value = f * Math.pow(2, cents / 1200);
      const g = ctx.createGain();
      g.gain.value = 0;
      osc.connect(g);
      g.connect(buses[c]);
      osc.start();
      oscs.push(osc);
      gains.push(g);
    }
  }
  SON.ctx = ctx;
  SON.master = master;
  SON.lowpass = lowpass;
  SON.analyser = analyser;
  SON.dest = dest;
  SON.buses = buses;
  SON.panners = panners;
  SON.oscs = oscs;
  SON.gains = gains;
}

function rebuildIfRunning() {
  if (!SON.running) return;
  stopSonify();
  startSonify();
}

function sonifyTick(ts) {
  if (!SON.running) return;
  const src = sourceEl();
  if (!src) {
    requestAnimationFrame(sonifyTick);
    return;
  }
  const N = SON.bands;
  sampleCanvas.width = 256;
  sampleCanvas.height = N;
  sampleCtx.drawImage(src, 0, 0, 256, N);

  let xf;
  if (SON.mode === 'sweep') {
    xf = 0.5 + 0.5 * Math.sin((ts / 1000) * Math.PI * 2 * SON.sweepHz - Math.PI / 2);
  } else {
    xf = SON.lineX;
  }
  placeScanline(src, xf);

  const x = Math.max(0, Math.min(255, Math.round(xf * 255)));
  const data = sampleCtx.getImageData(x, 0, 1, N).data;
  const now = SON.ctx.currentTime;
  const scale = 0.45 / Math.sqrt(N);
  let idx = 0;
  for (let i = 0; i < N; i++) {
    const r = data[i * 4] / 255;
    const g = data[i * 4 + 1] / 255;
    const b = data[i * 4 + 2] / 255;
    const tilt = SON.tiltTable[i] || 1;
    for (let c = 0; c < 3; c++) {
      const ch = c === 0 ? r : (c === 1 ? g : b);
      const amp = Math.pow(ch, 1.4) * scale * SON.gain * tilt;
      // asymmetric envelope: fast attack when a bright patch arrives, slower
      // release as it passes -> reads as plucks / grains, not a hard drone
      const cur = SON.cur[idx] || 0;
      const tc = (amp > cur ? SON.attackMs : SON.releaseMs) / 1000;
      SON.gains[idx].gain.setTargetAtTime(amp, now, tc);
      SON.cur[idx] = amp;
      idx++;
    }
  }
  requestAnimationFrame(sonifyTick);
}

function updateSonFrequencies() {
  const N = SON.bands;
  let idx = 0;
  for (let i = 0; i < N; i++) {
    const f = SON.topHz * Math.pow(SON.baseHz / SON.topHz, i / (N - 1));
    SON.tiltTable[i] = 1 / (1 + Math.pow(f / 1100, 1.6) * (SON.tilt * 0.75));
    for (let c = 0; c < 3; c++) {
      const cents = c === 0 ? -SON.detune : (c === 1 ? 0 : SON.detune);
      SON.oscs[idx].frequency.setTargetAtTime(f * Math.pow(2, cents / 1200), SON.ctx.currentTime, 0.02);
      idx++;
    }
  }
}

function startSonify() {
  if (SON.running) return;
  if (!sourceEl()) {
    document.getElementById('status').textContent = '先渲染一帧或视频，再开始声化';
    return;
  }
  if (!SON.ctx) buildAudio();
  SON.ctx.resume();
  SON.master.gain.setTargetAtTime(SON.gain, SON.ctx.currentTime, 0.05);
  SON.running = true;
  const btn = document.getElementById('son-toggle');
  btn.textContent = '停止声化';
  btn.classList.add('on');
  scanlineEl.classList.remove('hidden');
  previewWrap.classList.add('listening');
  requestAnimationFrame(sonifyTick);
}

function stopSonify() {
  if (!SON.running) return;
  SON.running = false;
  if (SON.master) SON.master.gain.setTargetAtTime(0, SON.ctx.currentTime, 0.05);
  const btn = document.getElementById('son-toggle');
  btn.textContent = '开始声化';
  btn.classList.remove('on');
  scanlineEl.classList.add('hidden');
  previewWrap.classList.remove('listening');
  if (SON.rec && SON.rec.state === 'recording') SON.rec.stop();
}

function toggleRecord() {
  const btn = document.getElementById('son-record');
  if (!SON.running) {
    document.getElementById('status').textContent = '先开始声化，再录制';
    return;
  }
  if (SON.rec && SON.rec.state === 'recording') {
    SON.rec.stop();
    return;
  }
  SON.chunks = [];
  SON.rec = new MediaRecorder(SON.dest.stream, { mimeType: 'audio/webm' });
  SON.rec.ondataavailable = (e) => { if (e.data.size) SON.chunks.push(e.data); };
  SON.rec.onstop = () => {
    const blob = new Blob(SON.chunks, { type: 'audio/webm' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `sonify_${Date.now()}.webm`;
    a.click();
    btn.textContent = '录制声音';
    btn.classList.remove('on');
    document.getElementById('status').textContent = `声音已录制 · ${(blob.size / 1024).toFixed(0)} KB`;
  };
  SON.rec.start();
  btn.textContent = '停止录制';
  btn.classList.add('on');
}

function buildSonify() {
  const root = document.getElementById('sonify');
  if (!root) return;
  root.innerHTML = '';
  const head = document.createElement('div');
  head.className = 'subhead';
  head.textContent = '声音 · 实时扫描线声化';
  root.appendChild(head);

  const row = document.createElement('div');
  row.className = 'sonrow';
  const toggle = document.createElement('button');
  toggle.id = 'son-toggle';
  toggle.textContent = '开始声化';
  toggle.addEventListener('click', () => (SON.running ? stopSonify() : startSonify()));
  const rec = document.createElement('button');
  rec.id = 'son-record';
  rec.textContent = '录制声音';
  rec.addEventListener('click', toggleRecord);
  row.appendChild(toggle);
  row.appendChild(rec);
  root.appendChild(row);

  const modeWrap = document.createElement('div');
  modeWrap.className = 'ctrl';
  const mlab = document.createElement('div');
  mlab.className = 'lab';
  mlab.innerHTML = '<span>扫描模式</span>';
  const msel = document.createElement('select');
  msel.id = 'son-mode';
  msel.innerHTML = '<option value="static">固定线（拖动画面选线）</option><option value="sweep">自动扫描</option>';
  msel.addEventListener('change', () => { SON.mode = msel.value; });
  modeWrap.appendChild(mlab);
  modeWrap.appendChild(msel);
  root.appendChild(modeWrap);

  for (const cfg of SON_CONTROLS) {
    const wrap = document.createElement('div');
    wrap.className = 'ctrl';
    const lab = document.createElement('div');
    lab.className = 'lab';
    const name = document.createElement('span');
    name.textContent = cfg.label;
    const val = document.createElement('b');
    val.textContent = fmt(SON[cfg.key], cfg.step) + (cfg.unit || '');
    lab.appendChild(name); lab.appendChild(val);
    const inp = document.createElement('input');
    inp.type = 'range';
    inp.min = cfg.min; inp.max = cfg.max; inp.step = cfg.step;
    inp.value = SON[cfg.key];
    inp.dataset.key = cfg.key;
    inp.addEventListener('input', () => {
      SON[cfg.key] = parseFloat(inp.value);
      val.textContent = fmt(SON[cfg.key], cfg.step) + (cfg.unit || '');
      if (cfg.key === 'bands') { rebuildIfRunning(); return; }
      if (!SON.running) return;
      if (cfg.key === 'baseHz' || cfg.key === 'detune' || cfg.key === 'tilt') {
        updateSonFrequencies();
      } else if (cfg.key === 'cutoff') {
        SON.lowpass.frequency.setTargetAtTime(SON.cutoff, SON.ctx.currentTime, 0.05);
      } else if (cfg.key === 'pan') {
        const pv = [-SON.pan, 0, SON.pan];
        for (let c = 0; c < 3; c++) SON.panners[c].pan.setTargetAtTime(pv[c], SON.ctx.currentTime, 0.05);
      } else if (cfg.key === 'gain') {
        SON.master.gain.setTargetAtTime(SON.gain, SON.ctx.currentTime, 0.05);
      }
    });
    wrap.appendChild(lab);
    wrap.appendChild(inp);
    root.appendChild(wrap);
  }

  // drag the line when in static mode
  const setLineFromEvent = (e) => {
    const src = sourceEl();
    if (!src) return;
    const ir = imageRect(src);
    SON.lineX = Math.max(0, Math.min(1, (e.clientX - ir.r.left - ir.dx) / ir.dw));
    if (SON.mode === 'static') placeScanline(src, SON.lineX);
  };
  previewWrap.addEventListener('pointerdown', (e) => {
    if (!SON.running) return;
    if (SON.mode !== 'static') return;
    setLineFromEvent(e);
    const move = (ev) => setLineFromEvent(ev);
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  });

  // expose for diagnostics
  window.__SON = SON;
}

buildSonify();
