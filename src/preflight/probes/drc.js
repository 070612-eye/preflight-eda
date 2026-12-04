// preflight 探针：对一块 PCB 跑 DRC（单次、只做一件事）
// ---------------------------------------------------------------------------
// 入参（通过 --args 传入，探针内用 __CLI__.args 读取）：
//   { pcbUuid: string, pcbName?: string, pageUuid?: string }
//
// 实测校准记录 · 2026-12-04 · 客户端 4.1.123：
//   1. DRC 必须**先把对应文档打开**，否则报
//      「指定的主题消息在对应的画布内没有相关订阅」。
//   2. 等待工程就绪不能放在单次 invoke 里（见 probes/project.js 的说明），
//      所以这里只做短暂的文档就绪等待。
//   3. `sch_Drc` 只有 `check(bool)`，没有明细；`pcb_Drc` 才有
//      `checkDetailed()` / `getDrcResult()`，返回 IPCB_DrcResult。
//   4. violation 里**没有 severity 字段**，只有 ruleName / errorType，
//      所以严重度由 Python 侧 judge.py 按 ruleName 映射。
//
// 返回：
//   { ok, pcb, state, totalCount, failedItems, checkedAt, groups, violations,
//     sch: {ok, passed} | null, notes }
// ---------------------------------------------------------------------------

const A = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const pcbUuid = String(A.pcbUuid || '');
const pcbName = String(A.pcbName || '');
const pageUuid = String(A.pageUuid || '');

const out = {
  ok: false,
  probe: 'drc',
  pcb: pcbName || pcbUuid,
  pcbUuid: pcbUuid,
  state: '',
  totalCount: 0,
  failedItems: 0,
  checkedAt: null,
  groups: [],
  violations: [],
  sch: null,
  notes: [],
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function errText(e) {
  if (!e) return 'unknown';
  if (typeof e === 'string') return e;
  return String(e.message || e);
}

function normalizeViolations(list) {
  const arr = Array.isArray(list) ? list : [];
  return arr.map(function (v, i) {
    if (typeof v === 'string') {
      return {
        ruleName: '', errorType: '', explanation: v, position: null,
        obj1: '', obj1Type: '', obj2: '', obj2Type: '',
        layerIds: [], minDistance: null, clearance: null,
        globalIndex: 'idx-' + i,
      };
    }
    const o = v || {};
    return {
      ruleName: String(o.ruleName || o.rule || ''),
      errorType: String(o.errorType || o.type || ''),
      explanation: String(o.explanation || o.description || o.message || ''),
      position: o.position || null,
      obj1: String(o.obj1 || ''),
      obj1Type: String(o.obj1Type || ''),
      obj2: String(o.obj2 || ''),
      obj2Type: String(o.obj2Type || ''),
      layerIds: Array.isArray(o.layerIds) ? o.layerIds : [],
      minDistance: typeof o.minDistance === 'number' ? o.minDistance : null,
      clearance: typeof o.clearance === 'number' ? o.clearance : null,
      globalIndex: String(o.globalIndex || ('idx-' + i)),
    };
  });
}

if (!pcbUuid) {
  out.notes.push('没有传入 pcbUuid');
  return out;
}

// ---- PCB DRC ----
try {
  const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
  try {
    await eda.dmt_EditorControl.waitForDocumentReady(tabId);
  } catch (e) {
    out.notes.push('waitForDocumentReady 失败（继续）：' + errText(e));
  }
  await sleep(1500);

  let result = null;
  try {
    result = await eda.pcb_Drc.checkDetailed({ includeGroups: true });
  } catch (e) {
    out.notes.push('checkDetailed 失败，退回 getDrcResult：' + errText(e));
    result = await eda.pcb_Drc.getDrcResult();
  }

  if (result) {
    out.ok = true;
    out.state = String(result.state || '');
    out.totalCount = Number(result.totalCount || 0);
    out.failedItems = Number(result.failedItems || 0);
    out.checkedAt = result.checkedAt || null;
    out.groups = Array.isArray(result.groups) ? result.groups : [];
    out.violations = normalizeViolations(result.violations);
  } else {
    out.notes.push('DRC 返回空结果');
  }
} catch (e) {
  out.notes.push('PCB DRC 异常：' + errText(e));
}

// ---- 原理图 DRC（只有布尔结果）----
if (pageUuid) {
  try {
    const schTab = await eda.dmt_EditorControl.openDocument(pageUuid);
    try {
      await eda.dmt_EditorControl.waitForDocumentReady(schTab);
    } catch (e) { /* 忽略 */ }
    await sleep(1200);
    const passed = await eda.sch_Drc.check(true, false, false);
    out.sch = { ok: true, passed: passed === true, pageUuid: pageUuid };
  } catch (e) {
    out.sch = { ok: false, error: errText(e), pageUuid: pageUuid };
  }
}

return out;
