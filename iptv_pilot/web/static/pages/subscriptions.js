"use strict";

function subscriptionSummary(subscription) {
  const policyTag = t(subscription.capture_policy === "live_only" ? "subscriptions.policyLiveOnly" : "subscriptions.policyPreferCatchup");
  if (subscription.match_type === "keyword") {
    const scope = subscription.channel_id ? ` · ${subscription.channel_id}` : ` · ${t("common.allChannels")}`;
    return `${subscription.keyword}${scope}${policyTag}`;
  }
  const rule = subscription.time_rule || {};
  const configuredWeekdays = rule.weekdays || (rule.weekday === undefined || rule.weekday === null ? [] : [rule.weekday]);
  const sep = t("common.weekdaySep");
  const weekdays = configuredWeekdays.length
    ? t("common.weekdayList", { days: configuredWeekdays.map(day => t(`common.weekday.${day}`)).join(sep) })
    : t("common.everyDay");
  const tail = subscription.match_type === "channel_schedule"
    ? ` · ${t("common.minutes", { n: Math.round(rule.duration_sec / 60) })}`
    : t("subscriptions.ruleDepEpg");
  return `${subscription.channel_id} · ${weekdays} ${rule.time || t("subscriptions.ruleAnyTime")} · ${rule.timezone || "Asia/Shanghai"}${tail}${policyTag}`;
}

async function renderSubscriptions() {
  const viewToken = appState.renderToken;
  const [page, channels] = await Promise.all([loadLibrary("subscriptions"), loadChannels()]);
  if (viewToken !== appState.renderToken) return;
  const subscriptions = page.items;
  const view = await mountPage("subscriptions");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("subscriptions", page);
  setI18n($("[data-field='count']", view), "common.countItems", { count: subscriptions.length });
  const body = $("[data-field='rows']", view);
  if (!subscriptions.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
    showEmpty(cell, "subscriptions.emptyTitle", "subscriptions.emptyDetail", true);
  }
  const typeLabelKeys = { keyword: "subscriptions.typeKeyword", channel_schedule: "subscriptions.typeSchedule" };
  for (const row of subscriptions) {
    const node = cloneTemplate(view, "subscription-row");
    setCol(node, "name", row.name);
    setI18n($("[data-col='type']", node), typeLabelKeys[row.match_type] || "subscriptions.typeEpgTime");
    const ruleEl = $("[data-col='rule']", node);
    setI18nUpdater(ruleEl, () => { ruleEl.textContent = subscriptionSummary(row); });
    for (const [name, enabled] of [["asr", row.asr_enabled], ["llm", row.llm_enabled], ["push", row.push_enabled]]) {
      const badge = $(`[data-col="${name}"]`, node);
      if (badge) badge.classList.toggle("success", Boolean(enabled));
    }
    const state = $("[data-col='enabled']", node);
    setI18n(state, row.enabled ? "common.enabled" : "common.paused");
    state.classList.toggle("success", Boolean(row.enabled));
    const watch = $("[data-watch-channel]", node);
    if (row.channel_id) {
      watch.hidden = false;
      watch.dataset.watchChannel = row.channel_id;
    }
    $("[data-edit-sub]", node).dataset.editSub = row._id;
    const toggle = $("[data-toggle-sub]", node);
    toggle.dataset.toggleSub = row._id;
    setI18n(toggle, row.enabled ? "common.disabled" : "common.enable");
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
      toast(t(row.enabled ? "subscriptions.toggleOffToast" : "subscriptions.toggleOnToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  bindLibrary("subscriptions", page);
  void channels;
}
