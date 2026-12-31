# Marketing site analytics

The public marketing pages (homepage and its translations, FAQ, app, TestFlight and guides) use PostHog. Device dashboards and credentials are outside this integration. Mixpanel has been removed; historical Mixpanel data is not migrated.

## Activate

Edit `js/analytics-config.js` with the **public project token** (`phc_…`) from PostHog project settings. Never use a personal API key. The configured production project is **Default project (334814), US Cloud**, verified in PostHog project settings. Setting the token to an empty string disables all analytics requests.

US Cloud uses `https://us.i.posthog.com` and asset host `https://us-assets.i.posthog.com`. EU Cloud uses `https://eu.i.posthog.com` and `https://eu-assets.i.posthog.com`. For self-hosting, configure both ingestion and SDK asset hosts. Production hosts are explicitly allowed; add a preview hostname locally only when testing with a separate test project.

Configuration follows [PostHog's JavaScript SDK documentation](https://posthog.com/docs/libraries/js/config). We disable autocapture, replay, profiles, surveys, exception capture, heatmaps, and performance capture. Anonymous IDs persist in localStorage. Campaign/referrer persistence is disabled. No input values, FAQ text, device identifiers, glucose readings, credentials, or Fleet data are collected.

Before sending, `analytics.js` sanitizes `properties`, `$set`, and `$set_once` (including nested person maps):

- URL properties lose their query string and fragment.
- Referrer URLs from other sites are removed entirely.
- Raw referring domains, search keywords, `utm_*` tags and ad click IDs are removed. Only fixed source labels and normalized domains are sent.

The SDK still stores the full referrer, landing URL and search keyword in browser storage despite those settings, so the script removes them after SDK load and after each capture (`unregister` / `unregister_for_session`). This depends on SDK internal key names; recheck it if attribution values reappear in storage.

## Event contract (schema_version = 2)

Every event includes `page`, `entry_source`, `web_serial_supported`, and `secure_context`, plus PostHog's standard browser/session metadata. The bounded `page` labels distinguish guide visits from homepage traffic:

| Path | `page` |
| --- | --- |
| `/` or `/index.html` | `home` |
| `/<locale>/` or `/<locale>/index.html` (`de`, `es`, `fr`, `ar`, `pt`, `ru`, `zh`) | `home_<locale>` |
| `/faq.html` | `faq` |
| `/app.html` | `app` |
| `/ios-beta.html` | `ios_beta` |
| `/guides.html` | `guides` |
| `/sugarpixel-alternative.html` | `compare` |
| `/dexcom-blood-sugar-clock.html` | `guide_dexcom` |
| `/freestyle-libre-display.html` | `guide_libre` |
| `/nightscout-clock.html` | `guide_nightscout` |
| Any other path | `other` |

| Event | Meaning / additional properties |
| --- | --- |
| `$pageview` | Once per page load; replaces Mixpanel `page_viewed`. Optional `handoff_source=setup_share` (below) |
| `section_viewed` | First intersection of 15% of features/why/process/install per page load; `section` (plus bounded `install_route` on `install`) |
| `install_cta_clicked` | Setup link by `location`. Filter by page to exclude iOS beta links. The homepage hero opens the instructions |
| `firmware_install_clicked` | Browser install button click; `method=web` |
| `app_download_clicked` | Outbound Google Play click with `platform=android` and `location` of `home_features`, `app_hero`, `app_bottom`, `guide_intro` or `comparison`. Use `page` to distinguish guides and locales. |
| `setup_link_copied` | Legacy click count with `location`. The mobile sharing update retires this event. Use `setup_handoff` for copy outcomes. |
| `setup_handoff` | Result of copying or sharing the setup link; `method`, `outcome`, `route` |
| `page_engaged` | Page was visible for `engaged_seconds` = 10, 30 or 60 in total; at most once each per page load |
| `purchase_link_clicked` | Hardware vendor link; `vendor` |
| `demo_video_requested` | Demo thumbnail click; `video_id`; replaces `youtube_video_played` |
| `guide_link_clicked` | Connection guide link; `location`, optional `target` |
| `compare_link_clicked` | Comparison guide link; `location` |
| `language_selected` | Explicit language picker option click; bounded 2-letter `locale` or `auto` |
| `github_viewed` | Repository link; `location` |
| `faq_link_clicked` | FAQ link; `location` |
| `faq_answer_opened` | Each closed-to-open action; stable `question_id` |
| `support_link_clicked` | Issue tracker link; `location` |

A browser installer click is **not a flash start or success**. The former `firmware_flash_started` event overstated intent. ESP Web Tools v10 does not expose a documented install lifecycle on its install button; this integration does not inspect its private dialog internals. Download and video events similarly measure requests, not completion. Navigation is never delayed; events during SDK loading are buffered (up to 100), but very early exits, blockers, or network failures may lose events. Deferred loading also means a click before the analytics script executes is not captured; the queue only covers interactions after the listener attaches. This is an accepted tradeoff for nonblocking page parsing.

`setup_handoff` reports the browser's response. A `success` means the clipboard write or share request resolved. It cannot confirm receipt or installation. A `fallback` means a manual option appeared. A `cancelled` or `error` outcome means the operation did not complete.

### Entry source

`entry_source` is one of `google`, `bing`, `duckduckgo`, `yahoo`, `ecosia`, `brave`, `baidu`, `yandex`, `reddit`, `facebook`, `instagram`, `x`, `youtube`, `linkedin`, `tiktok`, `hacker_news`, `github`, `other`, `direct`, or `unknown`. It comes from the referrer's hostname and only this label is kept (in `sessionStorage`), so internal navigation in the same tab inherits it. A new external or empty referrer replaces it.

Limits:

- `direct` means no referrer: typed URLs, bookmarks, and also many apps, email clients, and sites that suppress referrers.
- `unknown` is an unreadable referrer, or internal navigation with no stored label (for example a `noopener` new tab or blocked storage).
- Only the listed hosts are recognised; everything else is `other`. A host label does not distinguish ads from organic results.
- For PostHog’s domain reports, `$referring_domain` and `$session_entry_referring_domain` receive normalized names for recognized sources (e.g. google.com for regional Google hosts) or `$direct` for no referrer. Other and unknown sources omit those fields. Use `entry_source` for the complete breakdown. No UTM values are collected.
- To find the landing page, use the earliest `$pageview` in each session. Clearing SDK attribution can remove or reset `$session_entry_url` on later pages.

### Shared setup link

A computer pageview of a homepage at `?from=setup-share#install` gets `handoff_source=setup_share`. No other query parameter is read. It undercounts: the recipient may strip the parameter, and it cannot be tied to the phone visit that shared it.

The installer section reports handoff results with a DOM event. `analytics.js` records it only when all three values are on the list, and ignores any other detail:

```js
document.dispatchEvent(new CustomEvent("sugarclock:handoff", {
  detail: { method: "copy", outcome: "success", route: "mobile" },
}));
// method: copy | share
// outcome: success | fallback | cancelled | error
// route: mobile | web_serial | unsupported_desktop
```

### Engagement and visit length

`capture_pageleave` stays off, so before `page_engaged` a one-page visit with no clicks had no measured duration. PostHog derives session duration from event timestamps and by default counts a one-pageview session under 10 seconds as a bounce. Visible time of 10 seconds or more now registers, so **bounce rate and visit duration change at release even if visitor behaviour does not**. Do not compare across that date.

Time is counted in one-second ticks only while the tab is visible. It does not show that someone was reading, and background throttling or an early exit can lose it. Durations stop at the last event, so they are lower bounds.

Events buffered before the SDK loads keep their original time.

### Click tracking

Add `data-track-event` to clickable markup and optional `data-track-location`, `data-track-vendor`, `data-track-method` and `data-track-target`. The demo event reads the same `data-video-id` used for playback. Only the app download event reads `data-track-platform`. Other attributes and DOM text are not collected. Keep names and properties static. FAQ IDs should remain stable when question wording changes.

Use `app_download_clicked` only on direct store links. Open them with `target="_blank" rel="noopener"` so the original page can finish sending queued clicks while the SDK loads. Links to the app guide and the iOS review notice do not count. Both `data-track-platform` and `data-track-location` must match the values above or the click is ignored. The event omits the destination URL, link text and other tracking attributes. It measures store visits requested, with no confirmation of a download or install.

## Suggested PostHog insights

- Funnel: `$pageview` → `section_viewed` filtered to install → `firmware_install_clicked`; break down by Web Serial support.
- CTA clicks by location; purchase clicks by vendor; popular FAQ answers by question_id.
- Browser install intent / unique homepage visitors. Do not label this an installation success rate.
- Short visits: unique sessions with `page_engaged` (10s) / sessions with `$pageview`, broken down by `entry_source`, `page` and device type.
- Mobile handoff: `setup_handoff` by `outcome` and `method`; compare with `$pageview` where `handoff_source=setup_share` as a trend, not a per-person funnel.

## Evaluate the change

1. Note the release date. Events without `entry_source` are from before it.
2. Wait at least two full weeks and check there are enough sessions per source to compare.
3. Compare the 10s engagement share by `entry_source`, `page` and device type. A low share for one source suggests a mismatched audience; low everywhere on one page or device suggests a page or load problem.
4. Check `section_viewed` for install and `install_cta_clicked` among engaged sessions.

## Validate before merging

Run `node --test tests/test_site_analytics.cjs` from the repository root; the dedicated `site` CI job also runs this suite with Node 22. Both analytics scripts are deferred in document order, keeping configuration in one shared file without blocking parsing. Configure a test project and allow a local hostname, serve `docs` with `python3 -m http.server --directory docs 8000`, then check PostHog live events while opening the homepage, FAQ, guide hub and each guide, clicking each CTA, opening/closing FAQs, and scrolling through sections. Expect one pageview per load with the matching `page` label, one section event per observed section per load, and `page_engaged` at 10, 30 and 60 visible seconds (none while the tab is hidden). After the SDK loads, `localStorage` and `sessionStorage` should not contain the referrer, search keyword or landing query. Verify nested icon clicks and keyboard activation. Block the SDK request and confirm navigation, video, FAQs, and the installer remain usable. Restore production config before committing.

The project token and US region have been configured. Live browser ingestion still needs verification before merging. Existing anonymous Mixpanel IDs are not transferred, so visitor counts restart at migration.

### URL payload verification

SDK source review confirms that `capture` can attach top-level `$set_once` before `before_send`. In the reviewed SDK, automatic initial/session person properties are skipped when person processing is disabled; sanitization nevertheless covers these maps defensively. Regression tests include `$session_entry_url`, `$initial_current_url`, and session referrers in all supported maps. This source review and synthetic payload coverage do not replace a live ingestion check.

Before merging, use a synthetic landing URL such as `?privacy_probe=test-only&utm_source=probe-only#test-only` in the browser test above. Inspect the actual event in PostHog's event debugger, including `$set_once` and initial/session URL fields, and confirm that no query or fragment sentinel reaches any URL property. Also confirm that no property map contains a `utm` key, `ph_keyword`, or an unapproved referring domain. Do not put real sensitive data in the test URL.
