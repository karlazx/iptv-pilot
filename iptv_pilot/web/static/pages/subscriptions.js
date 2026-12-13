"use strict";

function subscriptionSummary(subscription) {
  const policyTag = subscription.capture_policy === "live_only" ? " · 仅实时直播" : " · 优先回放";
  if (subscription.match_type === "keyword") {
    return `${subscription.keyword}${subscription.channel_id ? ` · ${subscription.channel_id}` : " · 全部频道"}${policyTag}`;
  }
  const rule = subscription.time_rule || {};
  const configuredWeekdays = rule.weekdays || (rule.weekday === undefined || rule.weekday === null ? [] : [rule.weekday]);
  const weekdays = configuredWeekdays.map(day => "一二三四五六日"[day]).join("、") || "每天";
  return `${subscription.channel_id} · 周${weekdays} ${rule.time || "任意时间"} · ${rule.timezone || "Asia/Shanghai"}${subscription.match_type === "channel_schedule" ? ` · ${Math.round(rule.duration_sec / 60)} 分钟` : " · 依赖 EPG"}${policyTag}`;
}

async function renderSubscriptions() {
  const viewToken = appState.renderToken;
  const [page, channels] = await Promise.all([loadLibrary("subscriptions"), loadChannels()]);
  if (viewToken !== appState.renderToken) return;
  const subscriptions = page.items;
  const view = await mountPage("subscriptions");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("subscriptions", page);
  fillText(view, "count", `${subscriptions.length} 条`);
  const body = $("[data-field='rows']", view);
  if (!subscriptions.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
    showEmpty(cell, "还没有订阅", "从节目单一键创建，或手动新建关键词/频道时间规则。");
  }
  const typeLabel = { keyword: "关键词", channel_schedule: "独立时段（无需 EPG）" };
  for (const row of subscriptions) {
    const node = cloneTemplate(view, "subscription-row");
    setCol(node, "name", row.name);
    setCol(node, "type", typeLabel[row.match_type] || "EPG 时刻匹配");
    setCol(node, "rule", subscriptionSummary(row));
    for (const [name, enabled] of [["asr", row.asr_enabled], ["llm", row.llm_enabled], ["push", row.push_enabled]]) {
      const badge = $(`[data-col="${name}"]`, node);
      if (badge) badge.classList.toggle("success", Boolean(enabled));
    }
    const state = setCol(node, "enabled", row.enabled ? "启用" : "已停用");
    state.classList.toggle("success", Boolean(row.enabled));
    const watch = $("[data-watch-channel]", node);
    if (row.channel_id) {
      watch.hidden = false;
      watch.dataset.watchChannel = row.channel_id;
    }
    $("[data-edit-sub]", node).dataset.editSub = row._id;
    const toggle = $("[data-toggle-sub]", node);
    toggle.dataset.toggleSub = row._id;
    toggle.textContent = row.enabled ? "停用" : "启用";
    toggle.classList.toggle("danger", Boolean(row.enabled));
    body.append(node);
  }
  $("#new-subscription").addEventListener("click", () => openSubscriptionForm());
  $("#view").addEventListener("click", async event => {
    const watch = event.target.closest("[data-watch-channel]");
    const edit = event.target.closest("[data-edit-sub]");
    const toggle = event.target.closest("[data-toggle-sub]");
    if (watch) return openLivePlayer(watch.dataset.watchChannel, channelName(watch.dataset.watchChannel));
    if (edit) return openSubscriptionForm(subscriptions.find(item => item._id === edit.dataset.editSub));
    if (!toggle) return;
    const row = subscriptions.find(item => item._id === toggle.dataset.toggleSub);
    try {
      if (row.enabled) await api(`/api/subscriptions/${row._id}`, { method: "DELETE" });
      else await api(`/api/subscriptions/${row._id}`, { method: "PATCH", body: { enabled: true } });
      toast(row.enabled ? "订阅已停用" : "订阅已启用");
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  bindLibrary("subscriptions", page);
  void channels;
}
