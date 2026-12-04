"use strict";
(() => {
  const base = "/api/workspace-backup";
  const panel = $("workspace-backup");
  const select = $("workspace-backup-archives");
  const message = $("workspace-backup-message");
  const inspect = $("workspace-backup-preview");
  const confirm = $("workspace-backup-confirm");
  const exportButton = $("workspace-backup-export");
  let token;

  function reset() {
    token = undefined;
    confirm.hidden = true;
  }

  async function load() {
    panel.hidden = location.hash !== "#system";
    if (panel.hidden) return;
    const previous = select.value;
    const state = await api(base);
    select.replaceChildren(...state.archives.map(name => new Option(name, name)));
    if (state.archives.includes(previous)) select.value = previous;
    inspect.disabled = !select.value || state.restore.status === "QUEUED";
    const status = {
      QUEUED: "恢复已排队。请安全退出并重新打开工作台。",
      RESTORED: "恢复完成。恢复前备份 " + (state.restore.before || ""),
      FAILED: state.restore.notice || "上次恢复待核对",
    }[state.restore.status];
    message.textContent = [status, state.unmanaged.length
      ? "项目之外的自定义文件需单独备份。" : ""].filter(Boolean).join(" ");
  }

  function refresh() {
    reset();
    load().catch(error => {
      inspect.disabled = true;
      message.textContent = error.message;
    });
  }

  select.onchange = reset;
  exportButton.onclick = () => action(exportButton, async () => {
    reset();
    const result = await api(base + "/export", {}, "workspace-backup");
    await load();
    select.value = result.archive;
    message.textContent = "已导出 " + result.archive + " · " + result.files + " 个文件";
  }, message.id);
  inspect.onclick = () => action(inspect, async () => {
    reset();
    const result = await api(base + "/preview", {archive:select.value}, "workspace-backup");
    if (result.archive !== select.value) return;
    token = result.token;
    message.textContent = "将恢复 " + result.files.length + " 个文件\n" + result.files.join("、");
    confirm.hidden = false;
  }, message.id);
  confirm.onclick = () => action(confirm, async () => {
    await api(base + "/confirm", {token}, "workspace-backup");
    reset();
    await load();
  }, message.id);
  window.addEventListener("hashchange", refresh);
  refresh();
})();
