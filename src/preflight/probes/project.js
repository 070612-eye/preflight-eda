// preflight 探针：读取当前工程的结构（只做一件事，不等待）
// ---------------------------------------------------------------------------
// 为什么不在这个探针里"等工程加载完"？
// 实测发现：在**单次 invoke 内部循环等待**时，`getCurrentProjectInfo()` 会一直
// 返回空的 data；而**分成多次 invoke** 调用，第 2~3 次就能拿到完整数据。
// 所以等待必须放在 Python 侧（跨 invoke 轮询），探针本身只取一次快照。
//
// 返回：
//   { ok, uuid, name, boards: [ {name, pcbUuid, pcbName, pageUuid} ] } | { ok:false, err }
// ---------------------------------------------------------------------------

const out = { ok: false, boards: [] };

try {
  await eda.dmt_Project.waitForReady();
} catch (e) {
  // 就绪接口失败不致命，继续尝试取一次快照
}

let info = null;
try {
  info = await eda.dmt_Project.getCurrentProjectInfo();
} catch (e) {
  out.err = String(e && e.message ? e.message : e);
  return out;
}

if (!info) {
  out.err = 'getCurrentProjectInfo 返回空';
  return out;
}

out.ok = true;
out.uuid = String(info.uuid || '');
out.name = String(info.friendlyName || '');

const data = Array.isArray(info.data) ? info.data : [];
out.boards = data.map(function (b) {
  const pcb = b && b.pcb;
  const sch = b && b.schematic;
  const page = sch && Array.isArray(sch.page) ? sch.page[0] : null;
  return {
    name: String((b && b.name) || ''),
    pcbUuid: String((pcb && pcb.uuid) || ''),
    pcbName: String((pcb && pcb.name) || ''),
    pageUuid: String((page && page.uuid) || ''),
  };
});

return out;
