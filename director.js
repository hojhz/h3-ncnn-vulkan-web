'use strict';
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

let store = { projects: [], active: '' };
let curProj = null;
let curShot = null;
let outCache = [];
let pollTimer = null;

const DEFAULT_PARAMS = {
  mode: 't2va',
  width: 640, height: 352, frames: '56', steps: 17, seed: 42,
  gpu: 'auto', rough_mode: 0, ram_budget: 8192, vram_budget: 6144,
  lossless: false,
  inherit_last: true,
};

const TPL = `integrated_multimodal_description: [Shot] 描述主体、动作、镜头、光线。
overall_soundscape: 环境音、动作音。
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

function esc(s) {
  return String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function fmtSize(n) {
  return n > 1073741824 ? (n / 1073741824).toFixed(2) + ' GB'
    : n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1024).toFixed(0) + ' KB';
}
function toast(msg) {
  const b = $('#queueBadge');
  b.textContent = msg;
  clearTimeout(toast._t);
  toast._t = setTimeout(refreshQueue, 1600);
}

// ---------- 初始化 ----------
async function init() {
  await loadProjects();
  bind();
  refreshQueue();
  refreshOutputs();
  setInterval(refreshQueue, 1200);
  setInterval(refreshOutputs, 10000);
}
init();

async function loadProjects() {
  store = await api('/api/projects');
  curProj = store.projects.find(p => p.id === store.active) || store.projects[0] || null;
  if (curShot && curProj && !curProj.shots.find(s => s.id === curShot.id)) curShot = null;
  renderProjects();
  renderShots();
  if (curShot) renderEditor();
}

function bind() {
  $('#btnNewProj').onclick = newProject;
  $('#projectSelect').onchange = async (e) => {
    await post('/api/project/activate', { pid: e.target.value });
    curShot = null;
    await loadProjects();
  };
  $('#btnRenameProj').onclick = async () => {
    if (!curProj) return;
    const name = prompt('项目新名称', curProj.name);
    if (name && name.trim()) {
      await post('/api/project/rename', { pid: curProj.id, name: name.trim() });
      await loadProjects();
    }
  };
  $('#btnDeleteProj').onclick = async () => {
    if (!curProj) return;
    if (!confirm('删除项目「' + curProj.name + '」及其所有分镜？')) return;
    await post('/api/project/delete', { pid: curProj.id });
    curShot = null;
    await loadProjects();
  };
  $('#btnAddShot').onclick = addShot;
  $('#btnRenderAll').onclick = renderAll;
  $('#btnStopAll').onclick = stopAll;
  $('#btnRefreshOut').onclick = refreshOutputs;
}

// ---------- 项目 ----------
async function newProject() {
  const name = prompt('新项目名称', '未命名项目');
  if (!name || !name.trim()) return;
  await post('/api/project/create', { name: name.trim() });
  curShot = null;
  await loadProjects();
}

function renderProjects() {
  $('#projCount').textContent = store.projects.length;
  $('#projectSelect').innerHTML = store.projects.length
    ? store.projects.map(p => `<option value="${p.id}" ${p.id === (curProj && curProj.id) ? 'selected' : ''}>${esc(p.name)}（${p.shots.length} 镜）</option>`).join('')
    : '<option value="">（暂无项目）</option>';
}

// ---------- 分镜 ----------
async function addShot() {
  if (!curProj) { toast('请先新建项目'); return; }
  const s = await post('/api/shot/add', {
    pid: curProj.id,
    name: '分镜 ' + (curProj.shots.length + 1),
    prompt: TPL,
    params: { ...DEFAULT_PARAMS },
  });
  curShot = s;
  await loadProjects();
  renderEditor();
}

function renderShots() {
  const box = $('#shotList');
  if (!curProj || !curProj.shots.length) {
    box.innerHTML = '<div class="muted">' + (curProj ? '还没有分镜，点「＋ 分镜」添加' : '先建一个项目，再加分镜') + '</div>';
    return;
  }
  box.innerHTML = curProj.shots.map((s, i) => {
    const first = (s.prompt || '').split('\n')[0].replace(/^integrated_multimodal_description:\s*/i, '');
    const st = s.status || 'pending';
    const label = { pending: '待渲染', queued: '排队中', running: '渲染中', done: '完成', error: '出错' }[st] || st;
    // 渲染中：由 refreshQueue 实时填进度（只改 textContent，不重绘整表，避免 1.2s 一次把进度条抹掉）
    const prog = st === 'running'
      ? `<div class="prog" data-prog="${s.id}">${renderProgress(shotProgress[s.id])}</div>`
      : (st === 'error' && s.error ? `<div class="si-err" title="${esc(s.error)}">${esc(String(s.error).split('\\n')[0].slice(0, 90))}</div>` : '');
    return `<div class="shot-item ${curShot && curShot.id === s.id ? 'active' : ''}" data-id="${s.id}">
      <div class="si-top"><span class="si-no">${i + 1}</span><span class="si-name">${esc(s.name)}</span><span class="si-status ${st}">${label}</span></div>
      <div class="si-desc">${esc(first || '（无提示词）')}</div>
      ${prog}
      <div class="si-ops">
        <button class="btn mini ghost" data-op="up" title="上移">↑</button>
        <button class="btn mini ghost" data-op="down" title="下移">↓</button>
        <button class="btn mini ghost" data-op="dup" title="复制">复制</button>
        <button class="btn mini ghost" data-op="del" title="删除">删</button>
      </div>
    </div>`;
  }).join('');
  $$('.shot-item').forEach(el => {
    el.onclick = (e) => {
      if (e.target.closest('[data-op]')) return;
      curShot = curProj.shots.find(s => s.id === el.dataset.id);
      renderShots(); renderEditor();
    };
    el.querySelectorAll('[data-op]').forEach(b => b.onclick = async (e) => {
      e.stopPropagation();
      const op = b.dataset.op, sid = el.dataset.id;
      if (op === 'up' || op === 'down') {
        await post('/api/shot/move', { pid: curProj.id, sid, delta: op === 'up' ? -1 : 1 });
      } else if (op === 'dup') {
        const src = curProj.shots.find(s => s.id === sid);
        await post('/api/shot/add', {
          pid: curProj.id, name: src.name + ' 副本', prompt: src.prompt,
          params: { ...src.params },
        });
      } else if (op === 'del') {
        if (!confirm('删除这个分镜？')) return;
        await post('/api/shot/delete', { pid: curProj.id, sid });
        if (curShot && curShot.id === sid) curShot = null;
      }
      await loadProjects();
    });
  });
}

// ---------- 编辑器 ----------
function renderEditor() {
  const box = $('#editor');
  if (!curShot) {
    box.innerHTML = '<div class="empty-state muted">从左侧时间线选一个分镜，编辑它的画面与镜头参数。</div>';
    $('#shotTitle').textContent = '未选中';
    return;
  }
  const s = curShot, p = { ...DEFAULT_PARAMS, ...(s.params || {}) };
  $('#shotTitle').textContent = s.name;
  box.innerHTML = `
    <div class="field"><label>分镜名称</label><input id="edName" type="text" value="${esc(s.name)}"></div>
    <div class="field">
      <label>提示词 <span class="tip">画面 + 声音一起写</span></label>
      <textarea id="edPrompt" rows="7">${esc(s.prompt)}</textarea>
      <div class="row" style="margin-top:6px"><button class="btn mini" id="edTpl">插入模板</button><span class="muted small" style="margin-left:auto">${s.prompt.length} 字</span></div>
    </div>
    <div class="field" id="edImgField" ${p.mode === 't2va' ? 'hidden' : ''}>
      <label>参考图 <span class="tip">${p.mode === 'fl2va' ? '首尾帧：第1张=首帧，第2张=尾帧（可选）' : '多模态参考：按顺序传入'}</span></label>
      <div class="thumbs" id="edImgList"></div>
      <input id="edImgInput" type="file" accept="image/*" multiple hidden>
      <button class="btn mini ghost" id="edImgAdd">＋ 上传图片</button>
      <label class="chk" id="edInheritWrap" ${p.mode === 'fl2va' ? '' : 'hidden'}>
        <input type="checkbox" id="edInherit" ${p.inherit_last !== false ? 'checked' : ''}>
        继承上一镜尾帧作首帧 <span class="tip">上一镜渲染完后自动抽尾帧；本镜自己传了图则优先用自己的</span>
      </label>
      <div class="thumbs" id="edLastFrame"></div>
    </div>
    <div class="editor-grid">
      <div class="field"><label>模式</label><select id="edMode">
        <option value="t2va" ${p.mode === 't2va' ? 'selected' : ''}>文生视频</option>
        <option value="fl2va" ${p.mode === 'fl2va' ? 'selected' : ''}>首尾帧</option>
        <option value="ref2va" ${p.mode === 'ref2va' ? 'selected' : ''}>多模态参考</option>
      </select></div>
      <div class="field"><label>帧数 <span class="tip">17n+5</span></label><input id="edFrames" type="text" value="${esc(p.frames)}"></div>
      <div class="field"><label>宽</label><input id="edWidth" type="number" min="32" max="4096" step="32" value="${p.width}"></div>
      <div class="field"><label>高</label><input id="edHeight" type="number" min="32" max="4096" step="32" value="${p.height}"></div>
      <div class="field"><label>调度点数 -l</label><input id="edSteps" type="number" min="2" max="100" value="${p.steps}"></div>
      <div class="field"><label>随机种子 -r</label><input id="edSeed" type="number" value="${p.seed}"></div>
      <div class="field"><label>显存预算 MiB</label><input id="edVram" type="number" min="0" step="512" value="${p.vram_budget}"></div>
      <div class="field"><label>内存预算 MiB</label><input id="edRam" type="number" min="0" step="512" value="${p.ram_budget}"></div>
    </div>
    <div class="editor-actions">
      <button class="btn primary" id="edSave">保存分镜</button>
      <button class="btn" id="edRenderOne">▶ 只渲染这一镜</button>
    </div>
    <p class="muted small">渲染状态：<span class="badge-sm">${s.status || 'pending'}</span>${s.output ? ' · ' + esc(s.output) : ''}</p>
  `;
  $('#edTpl').onclick = () => {
    const t = $('#edPrompt');
    t.value = (t.value.trim() ? t.value.trim() + '\n\n' : '') + TPL;
    t.focus();
  };
  $('#edSave').onclick = saveShot;
  $('#edRenderOne').onclick = () => renderOne(s.id);
  $('#edMode').onchange = () => {
    const m = $('#edMode').value;
    $('#edImgField').hidden = m === 't2va';
    $('#edImgField').querySelector('.tip').textContent =
      m === 'fl2va' ? '首尾帧：第1张=首帧，第2张=尾帧（可选）' : '多模态参考：按顺序传入';
    $('#edInheritWrap').hidden = m !== 'fl2va';
  };
  $('#edImgAdd').onclick = () => $('#edImgInput').click();
  $('#edImgInput').onchange = async (e) => {
    for (const f of e.target.files) {
      const data = await new Promise(res => { const r = new FileReader(); r.onload = () => res(r.result); r.readAsDataURL(f); });
      try {
        const out = await post('/api/upload', { name: f.name, data });
        edImages.push({ name: f.name, path: out.path });
        renderEdImages();
      } catch (ex) { toast('上传失败: ' + ex.message); }
    }
    e.target.value = '';
  };
  edImages = ((s.params && s.params.images) || []).map(pth => ({ name: pth.split(/[\\/]/).pop(), path: pth }));
  renderEdImages();
  renderLastFrame(s);
}

function renderLastFrame(s) {
  const box = $('#edLastFrame');
  const idx = curProj ? curProj.shots.findIndex(x => x.id === s.id) : -1;
  const prev = idx > 0 ? curProj.shots[idx - 1] : null;
  const lf = prev && prev.last_frame;
  box.innerHTML = lf
    ? `<div class="thumb" title="上一镜「${esc(prev.name)}」的尾帧，渲染时自动作本镜首帧"><img src="/api/upload?name=${encodeURIComponent(lf.split(/[\\/]/).pop())}" alt="prev last"><span>上镜尾帧</span></div>`
    : `<div class="muted small">${idx > 0 ? '上一镜尚未渲染，暂无尾帧可继承' : '这是第一镜，没有上一镜'}</div>`;
}

let edImages = [];
function renderEdImages() {
  $('#edImgList').innerHTML = edImages.map((im, i) =>
    `<div class="thumb"><img src="/api/upload?name=${encodeURIComponent(im.name)}" alt="${i + 1}"><span>${i + 1}</span><b data-i="${i}">×</b></div>`
  ).join('');
  $$('#edImgList b').forEach(b => b.onclick = () => { edImages.splice(+b.dataset.i, 1); renderEdImages(); });
}

function readEditor() {
  const p = { ...(curShot.params || {}) };
  p.mode = $('#edMode').value;
  p.frames = $('#edFrames').value.trim();
  p.width = +$('#edWidth').value;
  p.height = +$('#edHeight').value;
  p.steps = +$('#edSteps').value;
  p.seed = +$('#edSeed').value;
  p.vram_budget = +$('#edVram').value;
  p.ram_budget = +$('#edRam').value;
  if (p.mode === 't2va') delete p.images;
  else p.images = edImages.map(i => i.path);
  p.inherit_last = $('#edInherit').checked;
  return { name: $('#edName').value.trim(), prompt: $('#edPrompt').value, params: p };
}

async function saveShot() {
  const d = readEditor();
  await post('/api/shot/update', { pid: curProj.id, sid: curShot.id, ...d });
  toast('分镜已保存');
  await loadProjects();
}

// ---------- 渲染 ----------
async function renderOne(sid) {
  await saveShot();
  const r = await post('/api/batch/render', { pid: curProj.id, shot_ids: [sid] });
  toast('已入队 ' + r.queued + ' 镜');
  await loadProjects(); refreshQueue();
}

async function renderAll() {
  if (!curProj || !curProj.shots.length) { toast('没有分镜'); return; }
  const r = await post('/api/batch/render', { pid: curProj.id });
  toast('已入队 ' + r.queued + ' 镜');
  await loadProjects(); refreshQueue();
}

async function stopAll() {
  await post('/api/batch/stop', {});
  toast('队列已停止');
  await loadProjects(); refreshQueue();
}

// ---------- 进度条 ----------
// shotProgress[sid] = {stage, cur, total}，来自 /api/queue.running.progress（后端解析 h3 的 `DiT n/m xx s` 等行）
const shotProgress = {};

function progressPct(p) {
  if (!p) return 0;
  if (p.total) return Math.round(p.cur / p.total * 100);
  // 没进 DiT 前只有阶段名：按阶段给个粗略百分比，让条会动而不是死在 0
  const st = p.stage || '';
  if (st.startsWith('加载')) return 24;
  const est = { '初始化': 2, '文本编码': 12, '调制库': 22, '准备采样': 28 };
  const k = Object.keys(est).find(k => st.startsWith(k));
  return est[k] || 3;
}

function renderProgress(p) {
  const pct = progressPct(p);
  const txt = p && p.total
    ? `${esc(p.stage)} ${p.cur}/${p.total}`
    : esc((p && p.stage) || '启动中');
  return `<div class="prog-bar"><i style="width:${pct}%"></i></div>
          <div class="prog-txt"><span>${txt}</span><b>${pct}%</b></div>`;
}

// 当前渲染的 job 对应哪个分镜：优先按 status==='running'，其次按输出文件名匹配
function runningShotId(rj) {
  if (!curProj || !rj) return null;
  const s1 = curProj.shots.find(x => x.status === 'running');
  if (s1) return s1.id;
  if (!rj.output) return null;
  const nm = rj.output.split(/[\\/]/).pop().replace(/\.(webm|mkv)$/i, '');
  const s = curProj.shots.find(x => (x.params && x.params.output_name === nm) || x.name === nm);
  return s ? s.id : null;
}

async function refreshQueue() {
  try {
    const q = await api('/api/queue');
    // 实时把进度写进正在渲染的卡片（只改 DOM，不重绘列表）
    if (q.running && q.running.progress) {
      const p = q.running.progress;
      const sid = runningShotId(q.running);
      if (sid) {
        shotProgress[sid] = p;
        const box = document.querySelector(`[data-prog="${sid}"]`);
        if (box) box.innerHTML = renderProgress(p);
      }
    }
    const b = $('#queueBadge');
    if (q.running) {
      const pr = q.running.progress;
      b.textContent = `渲染中 ${progressPct(pr)}%` + (pr && pr.total ? ` · DiT ${pr.cur}/${pr.total}` : '') + ` · 剩 ${q.queued.length + 1} 镜`;
    } else if (q.queued.length) {
      b.textContent = '排队 ' + q.queued.length + ' 镜';
    } else {
      b.textContent = '队列空闲';
    }
    const box = $('#queueList');
    const items = [];
    if (q.running) {
      const rp = q.running.progress;
      items.push(`<div class="q-item"><span class="q-no">▶</span><span class="q-name">${esc((q.running.output || '').split(/[\\/]/).pop())}</span>
        <span class="q-prog">${rp && rp.total ? `DiT ${rp.cur}/${rp.total}` : esc((rp && rp.stage) || '启动中')}</span></div>
        <div class="q-bar"><i style="width:${progressPct(rp)}%"></i></div>`);
    }
    q.queued.forEach((it, i) => items.push(`<div class="q-item"><span class="q-no">${i + 1}</span><span class="q-name">${esc(it.name)}</span><span class="badge-sm">待渲染</span></div>`));
    box.innerHTML = items.length ? items.join('') : '<div class="muted">队列空闲</div>';

    // 只在队列成员/运行阶段变化时重绘分镜列表，避免每 1.2s 把进度条抹掉
    const sig = JSON.stringify(q.queued.map(x => x.shot_id)) + '|' + (q.running ? q.running.id + ':' + ((q.running.progress || {}).stage || '') : '');
    if (sig !== refreshQueue._sig) {
      refreshQueue._sig = sig;
      if (curProj) await loadProjects();
    }
  } catch (e) {}
}

async function refreshOutputs() {
  try {
    outCache = await api('/api/outputs');
    const box = $('#outList');
    box.innerHTML = outCache.length ? outCache.map(f =>
      `<div class="out-item"><video controls preload="metadata" src="/api/media?name=${encodeURIComponent(f.name)}"></video>
       <div class="o-info"><span class="nm" title="${esc(f.name)}">${esc(f.name)}</span><span>${fmtSize(f.size)}</span>
       <a href="/api/download?name=${encodeURIComponent(f.name)}" download>下载</a></div></div>`
    ).join('') : '<div class="muted">还没有成片</div>';
  } catch (e) {}
}
