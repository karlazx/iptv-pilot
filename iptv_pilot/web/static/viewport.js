/* Native mobile "Request Desktop Site" viewport adaptation (runs synchronously in <head>). */
(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.IPTVViewport = api;
  if (root.document) {
    api.applyDesktopModeViewport(root);
  }
})(typeof globalThis !== "undefined" ? globalThis : window, function () {
  "use strict";

  const DEFAULT_VIEWPORT_CONTENT = "width=device-width, initial-scale=1, viewport-fit=cover";
  const DESKTOP_MODE_VIEWPORT_CONTENT = "width=1280, viewport-fit=cover";
  const MOBILE_UA_RE = /Android|iPhone|iPod|Mobile|Windows Phone|HarmonyOS|OpenHarmony/i;
  const PHONE_SCREEN_MAX_SHORT_SIDE = 600;

  function matchesMedia(matchMediaFn, query) {
    if (typeof matchMediaFn !== "function") return false;
    try {
      return Boolean(matchMediaFn(query)?.matches);
    } catch {
      return false;
    }
  }

  function shouldUseDesktopModeViewport(env = {}) {
    const nav = env.navigator || {};
    const ua = String(nav.userAgent || "");
    if (!ua) return false;
    if (MOBILE_UA_RE.test(ua)) return false;
    if (nav.userAgentData && nav.userAgentData.mobile === true) return false;

    const scr = env.screen || {};
    const width = Number(scr.width);
    const height = Number(scr.height);
    if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
      return false;
    }
    if (Math.min(width, height) > PHONE_SCREEN_MAX_SHORT_SIDE) return false;

    const mm = typeof env.matchMedia === "function" ? env.matchMedia : null;
    const coarseNoHover = matchesMedia(mm, "(pointer: coarse) and (hover: none)");
    const maxTouch = Number(nav.maxTouchPoints || 0);
    const touchCoarse = maxTouch > 0 && matchesMedia(mm, "(pointer: coarse)");
    return coarseNoHover || touchCoarse;
  }

  function resolveViewportContent(env = {}) {
    return shouldUseDesktopModeViewport(env) ? DESKTOP_MODE_VIEWPORT_CONTENT : DEFAULT_VIEWPORT_CONTENT;
  }

  function applyDesktopModeViewport(win) {
    const targetWin = win || (typeof window !== "undefined" ? window : null);
    const env = targetWin
      ? {
          navigator: targetWin.navigator,
          screen: targetWin.screen,
          matchMedia: typeof targetWin.matchMedia === "function" ? targetWin.matchMedia.bind(targetWin) : null,
        }
      : {};
    const content = resolveViewportContent(env);
    const doc = targetWin?.document;
    const meta = doc && typeof doc.querySelector === "function" ? doc.querySelector('meta[name="viewport"]') : null;
    if (meta && content === DESKTOP_MODE_VIEWPORT_CONTENT) {
      meta.setAttribute("content", content);
    }
    return content;
  }

  return {
    DEFAULT_VIEWPORT_CONTENT,
    DESKTOP_MODE_VIEWPORT_CONTENT,
    MOBILE_UA_RE,
    PHONE_SCREEN_MAX_SHORT_SIDE,
    shouldUseDesktopModeViewport,
    resolveViewportContent,
    applyDesktopModeViewport,
  };
});
