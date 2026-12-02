'use strict';
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let cfg = {};
let currentJob = null;
let logOffset = 0;
let pollTimer = null;
let images = []; // {name, path}

const TPL = `integrated_multimodal_description: [Shot 1] 描述画面主体、动作、镜头、光线。
overall_soundscape: 描述环境音、动作音、人声。
non_diegetic_music: None.`;

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  let d;
  try { d = await r.json(); } catch (e) { throw new Error('HTTP ' + r.status); }
  if (!r.ok || d.error) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}
const post = (path, body) => api(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body || {}),
});

function err(msg) {
  const box = $('#errBox');
  if (!msg) { box.hidden = true; return; }
  box.textContent = msg; box.hidden = false;
}
function toast(msg) {
  const b = $('#statusBadge');
  b.textContent = msg;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => setBadge(currentJob ? currentJob.status : '空闲'), 1800);
}
function setBadge(st) {
  const b = $('#statusBadge');
  b.className = 'badge ' + (st || '');
  b.textContent = ({ running: '运行中', done: '完成', error: '出错', idle: '空闲' })[st] || st;
}
function fmtSize(n) {
  return n > 1073741824 ? (n / 1073741824).toFixed(2) + ' GB'
    : n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1024).toFixed(0) + ' KB';
}

// ---------- 初始化 ----------
async function init() {
  try {
    cfg = await api('/api/config');
    $('#cfgExe').value = cfg.exe || '';
    $('#cfgModels').value = cfg.models || '';
    $('#cfgOutput').value = cfg.output || '';
    $('#cfgTmp').value = cfg.weight_tmpdir || '';
    $('#cfgPort').value = cfg.port || 18751;
    $('#gpuHint').textContent = cfg.exe ? (cfg.exe.includes('h3-ncnn-vulkan') ? '后端已配置' : '检查路径') : '未配置 exe';
  } catch (e) { err(e.message); }
  bind();
  refreshJobs();
  refreshGallery();
  setInterval(refreshGallery, 15000);
}
init();

function bind() {
  $$('#modeTabs button').forEach(b => b.onclick = () => {
    $$('#modeTabs button').forEach(x => x.classList.remove('active'));
    b.classList.add('active');
    $('#imgField').hidden = b.dataset.mode === 't2va';
  });

  $('#prompt').oninput = () => $('#promptCount').textContent = $('#prompt').value.length + ' 字';
  $('#btnTpl').onclick = () => {
    const t = $('#prompt');
    t.value = (t.value.trim() ? t.value.trim() + '\n\n' : '') + TPL;
    t.oninput(); t.focus();
  };
  $('#btnDice').onclick = () => $('#seed').value = Math.floor(Math.random() * 999999);

  $('#sizePreset').onchange = () => {
    const v = $('#sizePreset').value;
    if (v === 'custom') return;
    const [w, h] = v.split(',');
    $('#width').value = w; $('#height').value = h;
  };

  $('#btnAddImg').onclick = () => $('#imgInput').click();
  $('#imgInput').onchange = async (e) => {
    for (const f of e.target.files) {
      const data = await new Promise(res => {
        const r = new FileReader(); r.onload = () => res(r.result); r.readAsDataURL(f);
      });
      try {
        const out = await post('/api/upload', { name: f.name, data });
        images.push({ name: f.name, path: out.path });
        renderImages();
      } catch (ex) { err('上传失败: ' + ex.message); }
    }
    e.target.value = '';
  };

  $('#btnGen').onclick = generate;
  $('#btnEstimate').onclick = estimate;
  $('#btnStop').onclick = stop;
  $('#btnRefresh').onclick = refreshGallery;
  $('#btnSettings').onclick = () => $('#settingsMask').hidden = false;
  $('#btnCloseSettings').onclick = () => $('#settingsMask').hidden = true;
  $('#settingsMask').onclick = (e) => { if (e.target.id === 'settingsMask') $('#settingsMask').hidden = true; };
  $('#btnSaveCfg').onclick = saveCfg;
}

function renderImages() {
  $('#imgList').innerHTML = images.map((im, i) =>
    `<div class="thumb"><img src="/api/upload?name=${encodeURIComponent(im.name)}" alt="${i + 1}"><span>${i + 1}</span><b data-i="${i}">×</b></div>`
  ).join('');
  $$('#imgList b').forEach(b => b.onclick = () => {
    images.splice(+b.dataset.i, 1); renderImages();
  });
}

function collect() {
  const mode = $('#modeTabs button.active').dataset.mode;
  return {
    mode,
    prompt: $('#prompt').value,
    width: +$('#width').value,
    height: +$('#height').value,
    frames: $('#frames').value.trim(),
    steps: +$('#steps').value,
    seed: +$('#seed').value,
    gpu: $('#gpu').value,
    rough_mode: +$('#rough').value,
    ram_budget: +$('#ram').value,
    vram_budget: +$('#vram').value,
    output_name: $('#outName').value.trim(),
    lossless: $('#lossless').checked,
    images: images.map(i => i.path),
  };
}

async function generate() {
  err('');
  const p = collect();
  if (!p.prompt.trim()) { err('提示词不能为空'); return; }
  const btn = $('#btnGen'); btn.disabled = true; btn.textContent = '提交中…';
  try {
    const r = await post('/api/generate', p);
    currentJob = { id: r.id, status: 'running' };
    logOffset = 0;
    $('#log').textContent = '命令:\n' + r.cmd.join(' ') + '\n\n';
    setBadge('running');
    startPolling();
    refreshJobs();
  } catch (e) { err(e.message); }
  finally { btn.disabled = false; btn.textContent = '▶ 生成'; }
}

async function estimate() {
  err('');
  try {
    const d = await post('/api/estimate', collect());
    $('#log').textContent = '=== 显存估算 ===\n' + d.out + '\n(退出码 ' + d.code + ')';
  } catch (e) { err(e.message); }
}

async function stop() {
  if (!currentJob) return;
  try { await post('/api/stop', { id: currentJob.id }); toast('已停止'); }
  catch (e) { err(e.message); }
}

function startPolling() {
  clearInterval(pollTimer);
  pollTimer = setInterval(pollLog, 800);
  pollLog();
}
async function pollLog() {
  if (!currentJob) { clearInterval(pollTimer); return; }
  try {
    const d = await api('/api/log?id=' + currentJob.id + '&offset=' + logOffset);
    if (d.lines.length) {
      const log = $('#log');
      const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
      log.textContent += d.lines.join('\n') + '\n';
      logOffset = d.offset;
      if (atBottom) log.scrollTop = log.scrollHeight;
    }
    currentJob.status = d.status;
    setBadge(d.status);
    if (d.status !== 'running') {
      clearInterval(pollTimer);
      refreshJobs(); refreshGallery();
      if (d.status === 'done') toast('生成完成');
      else err('任务失败，见日志');
    }
  } catch (e) { /* 服务重启时忽略 */ }
}

async function refreshJobs() {
  try {
    const list = await api('/api/jobs');
    $('#jobs').innerHTML = list.length ? list.map(j =>
      `<div class="job"><span class="jid">${j.id}</span><span class="muted">${j.status}</span>
       <span class="st badge ${j.status}">${j.lines} 行日志</span></div>`
    ).join('') : '<div class="muted">暂无任务</div>';
    if (!currentJob && list.length && list[0].status === 'running') {
      currentJob = list[0]; logOffset = 0; startPolling();
    }
  } catch (e) {}
}

async function refreshGallery() {
  try {
    const list = await api('/api/outputs');
    $('#gallery').innerHTML = list.length ? list.map(f =>
      `<div class="vitem"><video controls preload="metadata" src="/api/media?name=${encodeURIComponent(f.name)}"></video>
       <div class="vinfo"><span class="nm" title="${f.name}">${f.name}</span><span>${fmtSize(f.size)}</span>
       <a href="/api/download?name=${encodeURIComponent(f.name)}" download>下载</a></div></div>`
    ).join('') : '<div class="muted">还没有输出视频</div>';
  } catch (e) {}
}

async function saveCfg() {
  try {
    cfg = await post('/api/config', {
      exe: $('#cfgExe').value.trim(),
      models: $('#cfgModels').value.trim(),
      output: $('#cfgOutput').value.trim(),
      weight_tmpdir: $('#cfgTmp').value.trim(),
      port: +$('#cfgPort').value,
    });
    $('#settingsMask').hidden = true;
    toast('设置已保存');
  } catch (e) { err(e.message); }
}
