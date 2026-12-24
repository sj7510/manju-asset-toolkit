/**
 * 这两个函数会被 chrome.scripting.executeScript 注入到项目页面里执行。
 * 必须自包含：不能引用本文件以外的任何变量。
 */

/* ------------------------------------------------------------------ */
/* 导出：读取项目全部资产的提示词                                      */
/* ------------------------------------------------------------------ */
async function collectPayload() {
  const note = [];
  // 取剧名：优先项目状态里的名称字段，其次 signature 里的短标题字符串，取不到返回空。
  // 注意：必须定义在函数内部，executeScript 只序列化本函数体，外部函数在页面里不存在。
  const detectTitle = (state, pid) => {
    const direct = state && (state.title || state.name || state.projectName || (state.meta && (state.meta.title || state.meta.name)));
    if (typeof direct === 'string' && direct.trim()) return direct.trim();
    try {
      const sig = JSON.parse(String((state && state.signature) || ''));
      if (Array.isArray(sig)) {
        for (const v of sig) {
          if (typeof v === 'string' && v.trim() && v !== pid && v.length <= 40 && !/[\r\n]/.test(v)) return v.trim();
        }
      }
    } catch (e) {}
    return '';
  };

  // 白名单守卫：本工具只允许“读项目状态”，绝不提交任何生图/视频任务。
  const guard = (url, init) => {
    const method = String((init && init.method) || 'GET').toUpperCase();
    const readable =
      /^\/gateway\/pipeline\/runs\/[A-Za-z0-9_-]+$/.test(url) ||
      /^\/gateway\/storage\/projects(\?|$)/.test(url) ||
      /^\/gateway\/storage\/projects\/[A-Za-z0-9_-]+\?/.test(url);
    if (method !== 'GET' || !readable) {
      throw new Error('已阻止非只读请求：' + method + ' ' + url);
    }
  };

  const grab = async (url, init) => {
    guard(url, init);
    const r = await fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, init || {}));
    const text = await r.text();
    let json = null;
    try { json = JSON.parse(text); } catch (e) {}
    return { status: r.status, json: json, text: text };
  };

  try {
  const urls = performance.getEntriesByType('resource').map((e) => e.name);
  const candidates = [];
  for (const u of urls) {
    let m = /\/gateway\/pipeline\/runs\/([A-Za-z0-9_-]{8,})/.exec(u);
    if (m) candidates.push(m[1]);
    m = /\/gateway\/storage\/projects\/([A-Za-z0-9_-]{8,})/.exec(u);
    if (m) candidates.push(m[1]);
  }
  const uniq = Array.from(new Set(candidates)).filter((id) => id && id !== 'undefined');
  note.push('page=' + location.pathname + ' resources=' + urls.length + ' candidates=' + uniq.length);

  const readA = async (id) => {
    const a = await grab('/gateway/pipeline/runs/' + encodeURIComponent(id));
    const st = a.json && (a.json.state || (a.json.run && a.json.run.state) || (a.json.data && a.json.data.state));
    note.push('A /runs ' + id + ' -> ' + a.status + ' state=' + !!st);
    if (st && st.result && st.result.assets) {
      return { state: st, updatedAt: String(a.json.updatedAt || st.updatedAt || '') };
    }
    return null;
  };
  const readB = async (id) => {
    const b = await grab('/gateway/storage/projects/' + encodeURIComponent(id) + '?view=project&target=' + encodeURIComponent(id));
    const entries = b.json && b.json.entries;
    note.push('B /storage ' + id + ' -> ' + b.status + ' entries=' + !!entries);
    if (!entries) return null;
    let best = null;
    for (const k of Object.keys(entries)) {
      if (k.indexOf('manju.pipeline.v2.') !== 0) continue;
      try {
        const v = JSON.parse(entries[k]);
        if (v && v.result && v.result.assets && (!best || String(v.updatedAt || '') > String(best.updatedAt || ''))) best = v;
      } catch (e) {}
    }
    return best ? { state: best, updatedAt: String(best.updatedAt || '') } : null;
  };

  let got = null;
  let pid = '';
  for (const id of uniq) {
    got = await readA(id);
    if (!got) got = await readB(id);
    if (got) { pid = id; break; }
  }

  if (!got) {
    const c = await grab('/gateway/storage/projects?view=catalog');
    const list = c.json && (c.json.projects || c.json.rows || c.json.items || c.json);
    const arr = Array.isArray(list) ? list : [];
    note.push('catalog -> ' + c.status + ' n=' + arr.length);
    for (const it of arr.slice(0, 8)) {
      const id = it && (it.id || it.projectId);
      if (!id) continue;
      got = await readA(id);
      if (!got) got = await readB(id);
      if (got) { pid = id; break; }
    }
  }

  if (!got) return { ok: false, note: note };

  const state = got.state;
  // 有些提示词是粘进来的，把换行写成了字面量 "\n" 两个字符，导出时统一还原成真换行
  const tidy = (s) => String(s == null ? '' : s)
    .replace(/\\r\\n/g, '\n')
    .replace(/\\r/g, '\n')
    .replace(/\\n/g, '\n')
    .replace(/\\t/g, ' ')
    .split('\n')
    .map((line) => line.replace(/[ \t]+$/, ''))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n');
  const rows = [];
  for (const kind of ['characters', 'scenes', 'props']) {
    const list = (state.result.assets[kind] || []);
    for (const a of list) {
      const field = kind === 'characters' ? 'appearancePrompt' : 'assetPrompt';
      rows.push({
        kind: kind,
        id: String(a.id || a.name || ''),
        name: String(a.name || ''),
        field: field,
        prompt: tidy(typeof a[field] === 'string' ? a[field] : '')
      });
    }
  }

  return {
    ok: true,
    projectId: pid,
    title: detectTitle(state, pid),
    updatedAt: got.updatedAt,
    status: String(state.status || ''),
    rows: rows,
    note: note
  };
  } catch (e) {
    note.push('异常：' + String(e && e.message ? e.message : e));
    return { ok: false, error: String(e && e.message ? e.message : e), note: note };
  }
}

/* 导入：把改好的提示词写回项目（只改提示词字段）                       */
/* ------------------------------------------------------------------ */
async function applyPrompts(payload) {
  // 白名单守卫：只允许“读项目状态”和“保存提示词”，任何生图/视频/修复/重试接口都会被拦截。
  const guard = (url, init) => {
    const method = String((init && init.method) || 'GET').toUpperCase();
    const readable =
      /^\/gateway\/pipeline\/runs\/[A-Za-z0-9_-]+$/.test(url) ||
      /^\/gateway\/storage\/projects(\?|$)/.test(url) ||
      /^\/gateway\/storage\/projects\/[A-Za-z0-9_-]+\?/.test(url);
    const writable = method === 'POST' && /^\/gateway\/pipeline\/runs\/[A-Za-z0-9_-]+\/update-result$/.test(url);
    if (!writable && (method !== 'GET' || !readable)) {
      throw new Error('已阻止非提示词请求：' + method + ' ' + url);
    }
  };

  const rows = (payload && payload.rows) || [];
  const wantId = (payload && payload.projectId) || '';

  const grab = async (url, init) => {
    guard(url, init);
    const r = await fetch(url, Object.assign({ credentials: 'same-origin', cache: 'no-store' }, init || {}));
    const text = await r.text();
    let json = null;
    try { json = JSON.parse(text); } catch (e) {}
    return { status: r.status, json: json, text: text };
  };

  const urls = performance.getEntriesByType('resource').map((e) => e.name);
  const candidates = [];
  for (const u of urls) {
    let m = /\/gateway\/pipeline\/runs\/([A-Za-z0-9_-]{8,})/.exec(u);
    if (m) candidates.push(m[1]);
    m = /\/gateway\/storage\/projects\/([A-Za-z0-9_-]{8,})/.exec(u);
    if (m) candidates.push(m[1]);
  }
  const pid = wantId || Array.from(new Set(candidates))[0] || '';
  if (!pid) return { ok: false, message: '无法确定项目 ID，请在项目页面打开本工具' };

  const readState = async () => {
    const a = await grab('/gateway/pipeline/runs/' + encodeURIComponent(pid));
    const st = a.json && (a.json.state || (a.json.run && a.json.run.state) || (a.json.data && a.json.data.state));
    if (st && st.result && st.result.assets) {
      return { state: st, updatedAt: String(a.json.updatedAt || st.updatedAt || '') };
    }
    const b = await grab('/gateway/storage/projects/' + encodeURIComponent(pid) + '?view=project&target=' + encodeURIComponent(pid));
    const entries = b.json && b.json.entries;
    if (!entries) return null;
    let best = null;
    for (const k of Object.keys(entries)) {
      if (k.indexOf('manju.pipeline.v2.') !== 0) continue;
      try {
        const v = JSON.parse(entries[k]);
        if (v && v.result && v.result.assets && (!best || String(v.updatedAt || '') > String(best.updatedAt || ''))) best = v;
      } catch (e) {}
    }
    return best ? { state: best, updatedAt: String(best.updatedAt || '') } : null;
  };

  const fieldOf = (kind) => (kind === 'characters' ? 'appearancePrompt' : 'assetPrompt');
  // 写回前同样还原字面量 "\n" / "\t"，避免把占位符写进项目
  const tidy = (s) => String(s == null ? '' : s)
    .replace(/\\r\\n/g, '\n')
    .replace(/\\r/g, '\n')
    .replace(/\\n/g, '\n')
    .replace(/\\t/g, ' ')
    .split('\n')
    .map((line) => line.replace(/[ \t]+$/, ''))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n');
  let lastConflict = null;

  for (let attempt = 0; attempt < 2; attempt++) {
    const got = await readState();
    if (!got) return { ok: false, message: '读不到项目状态（/runs 与项目存档都返回空）' };
    if (!got.updatedAt) return { ok: false, message: '项目状态缺少版本号，无法安全写回' };

    const assets = got.state.result.assets;
    const index = new Map();
    for (const kind of ['characters', 'scenes', 'props']) {
      for (const a of (assets[kind] || [])) {
        index.set(kind + ':' + String(a.id || a.name), a);
        if (a.name) index.set(kind + ':name:' + String(a.name), a);
      }
    }

    const changed = [];
    const unchanged = [];
    const missing = [];
    for (const r of rows) {
      const kind = r && r.kind;
      if (kind !== 'characters' && kind !== 'scenes' && kind !== 'props') continue;
      const target = index.get(kind + ':' + String(r.id || '')) || index.get(kind + ':name:' + String(r.name || ''));
      if (!target) { missing.push(String(r.name || r.id || '?')); continue; }
      const field = fieldOf(kind);
      const next = tidy(typeof r.prompt === 'string' ? r.prompt : '');
      if (target[field] !== next) {
        target[field] = next;
        changed.push(String(target.name || target.id || ''));
      } else {
        unchanged.push(String(target.name || target.id || ''));
      }
    }

    if (!changed.length) {
      return {
        ok: true,
        changed: 0,
        total: rows.length,
        unchanged: unchanged,
        missing: missing,
        updatedAt: got.updatedAt,
        message: '没有差异，无需写回'
      };
    }

    const res = await grab('/gateway/pipeline/runs/' + encodeURIComponent(pid) + '/update-result', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        result: got.state.result,
        expectedSignature: got.state.signature,
        baseUpdatedAt: got.updatedAt
      })
    });

    const code = res.json && res.json.code;
    const httpOk = res.status >= 200 && res.status < 300;
    const saved = !!(res.json && res.json.saved === true);
    if (!saved) {
      if (res.status === 409 || code === 'RESULT_CONFLICT' || code === 'RUN_BUSY') {
        lastConflict = { status: res.status, code: code, body: String(res.text || '').slice(0, 300) };
        continue;
      }
      return {
        ok: false,
        message: httpOk ? '服务器没有确认保存' : '写回失败 HTTP ' + res.status,
        detail: String(res.text || '').slice(0, 400)
      };
    }
    return {
      ok: true,
      changed: changed.length,
      total: rows.length,
      names: changed.slice(0, 12),
      unchanged: unchanged,
      missing: missing,
      updatedAt: String(res.json.updatedAt || '')
    };
  }

  return { ok: false, message: '写回冲突：项目正在拆解或被别处修改，已自动重试一次仍未成功', detail: lastConflict };
}
