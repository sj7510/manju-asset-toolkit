const SITE = /^https?:\/\/photo\.colo14\.top\//i;

const $ = (id) => document.getElementById(id);

const hidden = [];

/* 日志：带时间戳、持久化到 chrome.storage.local（保留最近 MAX_STORE 条），
   面板只展示最近 MAX_SHOW 条；点右上角图标可复制全部历史。 */
const MAX_SHOW = 10;
const MAX_STORE = 200;
let history = [];

function stamp() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
}

function saveHistory() {
  try { chrome.storage.local.set({ logHist: history.slice(-MAX_STORE) }); } catch (e) {}
}

function renderLog() {
  const box = $('log');
  if (!box) return;
  const view = history.slice(-MAX_SHOW);
  box.textContent = '';
  for (const e of view) {
    const line = document.createElement('div');
    line.className = 'line' + (e.k ? ' ' + e.k : '');
    line.textContent = String(e.t || '').slice(6) + ' ' + e.m;
    box.appendChild(line);
  }
  box.scrollTop = box.scrollHeight;
  const stat = $('logstat');
  if (stat) {
    stat.textContent = history.length
      ? '仅显示最近 ' + view.length + ' 条 / 共 ' + history.length + ' 条'
      : '';
  }
}

function log(message, kind) {
  history.push({ t: stamp(), k: kind || 'info', m: message });
  if (history.length > MAX_STORE) history = history.slice(-MAX_STORE);
  saveHistory();
  renderLog();
}

async function loadHistory() {
  try {
    const r = await chrome.storage.local.get('logHist');
    if (r && Array.isArray(r.logHist)) history = r.logHist.slice(-MAX_STORE);
  } catch (e) {}
  renderLog();
}

if ($('clear')) {
  $('clear').onclick = () => {
    history = [];
    saveHistory();
    renderLog();
  };
}

async function diagText() {
  const m = chrome.runtime.getManifest();
  let url = '(未取到)';
  try { const t = await currentTab(); if (t && t.url) url = t.url; } catch (e) {}
  const head = [
    '工具：漫剧提示词批量工具 v' + m.version,
    '时间：' + new Date().toISOString(),
    '页面：' + url,
    'UA：' + navigator.userAgent
  ];
  const lines = history.map((e) => e.t + ' [' + (e.k || 'info') + '] ' + e.m);
  return head.concat(lines.length ? lines : ['(暂无日志)'], hidden).join('\n');
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (err) {}
    document.body.removeChild(ta);
    return ok;
  }
}

$('diag').onclick = async () => {
  const ok = await copyText(await diagText());
  if (ok) log('已复制排查日志（含界面所有记录、页面地址、版本号）', 'ok');
  else log('复制失败：请手动选中下方日志复制', 'err');
};

async function currentTab() {
  const list = await chrome.tabs.query({ active: true, currentWindow: true });
  return list && list[0];
}

async function runInPage(func, args) {
  const tab = await currentTab();
  if (!tab || !tab.id) throw new Error('没有可用的标签页');
  if (!SITE.test(tab.url || '')) throw new Error('请先切到项目页面（photo.colo14.top）再点这里');
  hidden.push('tab=' + tab.url);
  let results = null;
  try {
    results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: func,
      args: args || []
    });
  } catch (e) {
    const msg = (e && e.message) ? e.message : String(e);
    throw new Error('页面脚本执行失败：' + msg);
  }
  const first = results && results[0];
  if (!first) throw new Error('页面脚本没有返回结果（可能被页面安全策略拦截）');
  if (first.error) throw new Error(typeof first.error === 'string' ? first.error : (first.error.message || '页面脚本执行失败'));
  if (typeof first.result === 'undefined') throw new Error('页面脚本返回为空（可能页面脚本运行异常）');
  return first.result;
}

async function download(name, text, mime) {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  try {
    await chrome.downloads.download({ url: url, filename: name, saveAs: false });
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
}

function fileSafe(name) {
  return String(name || '')
    .replace(/[\\/:*?"<>|\r\n\t]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^\.+|\.+$/g, '')
    .slice(0, 60);
}

function parseCsv(text) {
  const source = text.replace(/^\uFEFF/, '');
  const table = [];
  let row = [];
  let field = '';
  let quoted = false;
  for (let i = 0; i < source.length; i++) {
    const ch = source[i];
    if (quoted) {
      if (ch === '"') {
        if (source[i + 1] === '"') { field += '"'; i++; }
        else quoted = false;
      } else field += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ',') { row.push(field); field = ''; }
    else if (ch === '\n') { row.push(field); table.push(row); row = []; field = ''; }
    else if (ch === '\r') { /* 忽略 */ }
    else field += ch;
  }
  if (field.length || row.length) { row.push(field); table.push(row); }

  const head = (table.shift() || []).map((s) => s.trim());
  const at = (name, fallback) => {
    const i = head.indexOf(name);
    return i >= 0 ? i : fallback;
  };
  const iKind = at('分类', 0);
  const iId = at('资产ID', 1);
  const iName = at('名称', 2);
  const iPrompt = at('提示词', 3);

  const rows = [];
  for (const cells of table) {
    if (!cells || !cells.length) continue;
    if (cells.every((c) => !String(c || '').trim())) continue;
    rows.push({
      kind: String(cells[iKind] || '').trim(),
      id: String(cells[iId] || '').trim(),
      name: String(cells[iName] || '').trim(),
      prompt: String(cells[iPrompt] == null ? '' : cells[iPrompt])
    });
  }
  return rows;
}

function normalizeRows(rows) {
  const out = [];
  const seen = new Set();
  for (const r of rows) {
    const kind = String((r && r.kind) || '').trim();
    if (kind !== 'characters' && kind !== 'scenes' && kind !== 'props') continue;
    const id = String((r && r.id) || '').trim();
    const name = String((r && r.name) || '').trim();
    const prompt = typeof (r && r.prompt) === 'string' ? r.prompt : '';
    const key = kind + ':' + (id || name);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ kind: kind, id: id, name: name, prompt: prompt });
  }
  return out;
}

/* ------------------------------------------------------------------ */

$('export').onclick = async () => {
  $('export').disabled = true;
  try {
    log('正在读取项目资产…');
    log('只读操作：不提交任何生图/视频任务', 'dim');
    const pack = await runInPage(collectPayload, []);
    if (!pack || !pack.ok) {
      const why = (pack && (pack.error || (pack.note || []).join(' | '))) || '页面脚本没有返回有效数据';
      log('读取失败：' + why, 'err');
      log('排查信息已记录，点右上角日志图标复制后发给开发者', 'dim');
      return;
    }
    log('项目 ' + (pack.title || '(未识别剧名)') + '｜ID ' + pack.projectId + '｜状态 ' + (pack.status || '-') + '｜更新于 ' + pack.updatedAt, 'dim');
    log('共 ' + pack.rows.length + ' 条提示词', 'ok');

    const empty = pack.rows.filter((r) => !r.prompt.trim()).length;
    if (empty) log('其中有 ' + empty + ' 条是空提示词', 'dim');

    // 只导出提示词相关字段。signature（项目设定/剧本全文的指纹，几万字）不再写入：
    // 写回时用的是服务器实时 state.signature 做冲突校验，文件里的这份从来不会被读取。
    const payload = {
      tool: 'manju-prompt-tool',
      version: 2,
      projectId: pack.projectId,
      title: pack.title || '',
      exportedAt: new Date().toISOString(),
      rows: pack.rows
    };
    const title = fileSafe(pack.title);
    const base = title
      ? title + '-资产提示词-共' + pack.rows.length + '个'
      : '资产提示词-' + fileSafe(pack.projectId) + '-共' + pack.rows.length + '个';
    await download(base + '.json', JSON.stringify(payload, null, 2), 'application/json');
    log('已导出 ' + base + '.json（只含提示词，改完直接导入）', 'ok');
  } catch (e) {
    log('出错：' + (e && e.message ? e.message : String(e)), 'err');
  } finally {
    $('export').disabled = false;
  }
};

$('import').onclick = () => $('file').click();

$('file').onchange = async (ev) => {
  const file = ev.target.files && ev.target.files[0];
  ev.target.value = '';
  if (!file) return;
  try {
    const text = await file.text();
    let projectId = '';
    let rows = [];
    if (/^\s*[{[]/.test(text)) {
      const json = JSON.parse(text);
      projectId = String(json.projectId || '');
      rows = Array.isArray(json.rows) ? json.rows : [];
    } else {
      rows = parseCsv(text);
    }
    rows = normalizeRows(rows);
    if (!rows.length) {
      log('文件里没有可识别的提示词行（需要 分类/资产ID/名称/提示词 四列）', 'err');
      return;
    }
    log('已读取 ' + file.name + '：' + rows.length + ' 条', 'dim');
    const tooLong = rows.filter((r) => r.prompt.length > 20000).length;
    if (tooLong) log('注意：其中 ' + tooLong + ' 条超过 20000 字符，超出模型上限（GPT Image 2 为 20000，Banana 2.1 为 10000）', 'err');
    if (!confirm('将把 ' + rows.length + ' 条提示词写回项目' + (projectId ? ' ' + projectId : '') + '。\n只改提示词字段，不动分镜、图片历史，也不会自动出图。继续？')) {
      log('已取消');
      return;
    }

    $('import').disabled = true;
    log('正在写回服务器…');
    log('只保存提示词字段：不调用重新生成、不重试资产、不产生费用', 'dim');
    const res = await runInPage(applyPrompts, [{ projectId: projectId, rows: rows }]);
    if (!res || !res.ok) {
      log('写回失败：' + ((res && res.message) || '未知原因'), 'err');
      if (res && res.detail) log(typeof res.detail === 'string' ? res.detail : JSON.stringify(res.detail), 'err');
      return;
    }
    if (!res.changed) {
      log(res.message || '没有差异，无需写回', 'ok');
    } else {
      log('已写回 ' + res.changed + ' 条（共 ' + (res.total || rows.length) + ' 条），服务器版本 ' + res.updatedAt, 'ok');
      if (res.names && res.names.length) log('含：' + res.names.join('、') + (res.changed > res.names.length ? ' …' : ''), 'dim');
    }
    const brief = (arr) => (arr.length <= 6 ? arr.join('、') : arr.slice(0, 6).join('、') + ' 等 ' + arr.length + ' 条');
    if (res.unchanged && res.unchanged.length) {
      log('未写回 ' + res.unchanged.length + ' 条：内容与服务器一致（无差异）→ ' + brief(res.unchanged), 'dim');
    }
    if (res.missing && res.missing.length) {
      log('未写回 ' + res.missing.length + ' 条：资产 ID/名称在项目里找不到 → ' + brief(res.missing), 'err');
    }
    log('点“刷新页面”即可在卡片详情里看到新提示词；出图仍需手动点重新生成。', 'dim');
  } catch (e) {
    log('出错：' + (e && e.message ? e.message : String(e)), 'err');
  } finally {
    $('import').disabled = false;
  }
};

$('reload').onclick = async () => {
  const tab = await currentTab();
  if (!tab || !tab.id) return;
  await chrome.tabs.reload(tab.id);
  window.close();
};

loadHistory();
