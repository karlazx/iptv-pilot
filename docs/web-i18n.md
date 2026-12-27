# Web UI Internationalization (`zh-CN` / `en`) & Reusable API

IPTVPilot's single-page management console supports **Simplified Chinese (`zh-CN`)** and **English (`en`)** with zero build step.

## Behavior & Guarantees / 行为与保障

- **First-visit detection / 首访自动识别**: Reads `navigator.languages` (then `navigator.language`), mapping `zh*` → `zh-CN`, `en*` → `en`, unrecognized non-empty values → `en`, empty/missing → `zh-CN`.
- **Manual switcher & persistence / 手动切换与本地记忆**: Use the **中文 / EN** control in the topbar (desktop and narrow mobile viewports). Saved under `localStorage["iptv_pilot_locale"]` and takes precedence on future visits.
- **State-preserving live switch / 原位切换零状态丢失**:
  - Current route hash (`#/epg`, `#/summaries`, etc.) stays unchanged.
  - Search/filter inputs and open modals remain open.
  - Unsaved form drafts and `rule_timezone` values are never reset.
  - Active `<video>` / `hls.js` elements are not recreated; `currentTime` and playback state continue uninterrupted.
- **Original content preserved / 原文保真**: Channel names, program titles, historical summaries, transcript text, and verbatim `evidence.quote` citations are never translated or mutated. Canonical DB category keys (`央视频道`, `卫视频道`, `国际频道`, `地方与其他`) are localized only at display time.

## Files / 文件结构

- `iptv_pilot/web/static/locales/zh-CN.js` — Simplified Chinese catalog
- `iptv_pilot/web/static/locales/en.js` — English catalog
- `iptv_pilot/web/static/i18n.js` — Runtime (`window.IPTVI18n` / CommonJS export)
- `tests/frontend/i18n.cjs` — Catalog validation, key coverage scan, fallback, extension API, and state-preservation suite

Load order in `iptv_pilot/web/static/index.html`:
`locales/zh-CN.js` → `locales/en.js` → `i18n.js` → `hls.min.js` → `pages/*.js` → `app.js`.

## Reusable Extension API (`window.IPTVI18n`)

Extensions loaded via `IPTV_PILOT_EXTENSIONS` can reuse the same runtime without duplicating i18n logic:

| Member | Purpose |
| --- | --- |
| `SUPPORTED_LOCALES` | `["zh-CN", "en"]` |
| `DEFAULT_LOCALE` / `FALLBACK_LOCALE` | `"zh-CN"` |
| `STORAGE_KEY` | `"iptv_pilot_locale"` |
| `LOCALE_EVENT` | `"iptv:locale-change"` |
| `normalizeLocale(raw)` | Normalizes locale tags (`en-GB` → `en`, `zh_Hans` → `zh-CN`, unknown → `null`). |
| `detectBrowserLocale(nav?)` | Computes initial locale from a `navigator`-like object. |
| `initLocale(options?)` | Initializes locale from storage or browser language and updates `<html lang>`. |
| `getLocale()` / `getLocaleSource()` | Returns active locale and source (`"storage"`, `"browser"`, `"manual"`, `"runtime"`). |
| `setLocale(locale, options?)` | Switches locale, persists when `persist !== false`, updates `<html lang>`, notifies subscribers & dispatches `LOCALE_EVENT`. |
| `toggleLocale()` | Toggles between `zh-CN` and `en`. |
| `hasKey(key, locale?)` | Checks whether a key exists in the specified locale catalog. |
| `t(key, params?, options?)` | Looks up key (`active → zh-CN → en → defaultValue ?? key`), records missing keys, and interpolates `{param}` tokens safely. |
| `getMissingKeys()` / `clearMissingKeys()` / `setMissingKeyHandler(fn)` | Inspects or handles missing translation lookups at runtime. |
| `registerMessages(locale, messages, { overwrite?, retranslate? })` | Registers additional extension keys at runtime and re-translates active DOM in place. |
| `validateCatalogs(catalogs?)` | Checks all locales for missing keys, extra keys, empty values, and mismatched `{placeholder}` sets. |
| `translateTree(root?)` | In-place DOM translation for `data-i18n`, `data-i18n-html`, `data-i18n-placeholder`, `data-i18n-title`, `data-i18n-aria-label`, `data-i18n-dt`, `data-i18n-date`, `data-i18n-time` (honoring `data-i18n-tz`), and `[data-i18n-dynamic]` updaters. |
| `i18nAttrs(key, params?)` / `i18nSpan(key, params?, tag?, className?)` | Template helpers for live-translatable HTML fragments. |
| `formatDateTime` / `formatDate` / `formatTime` / `formatNumber` | `Intl` locale-aware formatters respecting explicit options (such as `timeZone`). |
| `translateCategory(canonical)` | Maps canonical channel category strings to localized labels. |
| `translateApiError(detail)` | Maps known backend Chinese error strings (exact + parameterized patterns) when `en` is active. |
| `onChange(listener)` | Subscribes to locale changes (`{ locale, previousLocale, source }`); returns an unsubscribe function. |
| `getCatalog(locale)` | Returns a shallow copy of a loaded locale catalog. |

### `iptv:locale-change` CustomEvent

```js
window.addEventListener("iptv:locale-change", (event) => {
  const { locale, previousLocale, source } = event.detail;
  console.log(`Locale changed: ${previousLocale} -> ${locale} (${source})`);
});
```

### Extension Navigation Metadata (`ExtensionHost.add_page`)

`ExtensionHost.add_page(...)` accepts optional backward-compatible localization arguments:

```python
host.add_page(
    module,
    page_id="my-ext",
    title="My Extension",
    route="my-ext",
    static_dir=Path(__file__).with_name("static"),
    title_key="myext.title",          # optional key registered via IPTVI18n.registerMessages
    eyebrow_key="myext.eyebrow",      # optional
    titles={"zh-CN": "我的扩展", "en": "My Extension"},    # optional map
    eyebrows={"zh-CN": "扩展", "en": "Extension"},         # optional map
)
```

## Contributing New Strings or Locales / 新增词条与校验

1. Add matching keys to **both** `locales/zh-CN.js` and `locales/en.js` using identical `{placeholder}` names.
2. Reference keys via `data-i18n*` attributes in HTML or `t(key, params)` / `setI18n(...)` in JS.
3. Bump asset `?v=` query parameters in `iptv_pilot/web/static/index.html` and `PAGE_VERSION` in `app.js`.
4. Run `node tests/frontend/i18n.cjs` (plus `watch.cjs`, `epg.cjs`, and `library.cjs`) to verify 100% key parity and zero placeholder mismatches.
