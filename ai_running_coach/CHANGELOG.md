# Changelog

## 2.0.0rc6

- Show all saved synced activities with paginated history and full stored activity evidence.
- Review newly synced recorded activities during daily coaching and retain a visible saved review, including days when no plan change is warranted.
- Preserve the manual update boundary for release candidates rc1 through rc6.

## 2.0.0rc5

- Keep writer lease renewal responsive while verifying preserved archives; retain fencing and report redacted ownership-failure reasons.
- Exit a failed writer cleanly and expose unhealthy status to the Home Assistant watchdog so it can restart the app.
- Save desktop bridge peer settings while preserving the existing pairing, with explicit replacement, human authorization, revision checks and audit records.
- Keep pending training reviews visible in the compact training view.
- Preserve the manual update boundary for release candidates rc1 through rc5.

## 1.7.0

- Add an explicit one-activity Garmin detail import in Coach chat for an activity already saved from the same bound account. Import available original FIT sensor records, laps and recorded activity HR-zone evidence using the private Garmin connection, with bounded requests and no coaching call or daily-sync freshness change.
- Share paginated 30-second evidence with time, cumulative distance, elevation, HR, speed and known timer states through the desktop companion. Timer-running/paused evidence does not establish physical movement; missing fields and historical HR-zone labels remain unknown.
- Review planned and completed sessions together, save explicit athlete-confirmed links for completions, shorter sessions, substitutions and skips, and include optional effort, limiting factors, next-day recovery and fueling observations in coaching evidence. These reports do not edit the saved plan.
- Read 8–12 calendar weeks of recorded training totals with duration, distance, ascent, longest runs and missing-data coverage. Shared data continues to exclude raw GPS, private keys and tokens; desktop clients cannot trigger Garmin imports or arbitrary sync jobs.

## 1.6.0

- Compare planned and recorded training for the selected calendar week or across the saved plan, with distance in kilometres, recorded load, and timer minutes kept distinct. Missing evidence stays unknown and planned load is not invented.
- Keep the chart view, metric, sport, selected week and expanded state in this browser across refreshes, tab navigation and saved-dashboard updates. The private dashboard sandbox remains in place.
- Add a local **Refresh dashboard** action in Training to apply dashboard improvements to saved plans and activities. It makes no AI or Garmin request and leaves the profile, plan, activities and request allowance unchanged; a failed render retains the last good dashboard.

## 1.5.1

- Put the upcoming sessions and training calendar ahead of optional charts and planning detail, with full coach reviews and training trends available to expand.
- Simplify the app header, make reviewing the current plan the main action, and keep request allowance details, optional goal priorities, downloads and setup help in expandable sections.
- Improve phone navigation while retaining visible setup and run errors, direct first-time setup, and access to all saved coaching detail. This update changes presentation without spending an AI request or modifying the saved plan.

## 1.5.0

- Add on-demand full stored activity details to the desktop MCP companion: activity metrics, provenance, units and paginated splits, with optional paginated sensor streams.
- Report missing data explicitly, including unavailable streams and laps that are not stored. Detail reads make no Garmin refresh or AI request and preserve the saved plan and request allowance.
- Keep raw GPS coordinates, credentials and private tokens outside activity details, with the existing token authentication, source policy and bounded private LAN bridge.

## 1.4.0

- Add an opt-in Advanced planning mode with a larger bounded evidence and response allowance, dated planning focus, reasoning, adaptations and review points in the dashboard and exports. Economical remains the default; saving settings makes no AI request and daily request limits are unchanged.
- Add an optional desktop MCP companion connection for shared coaching context, athlete feedback and validated adjustment proposals. The private LAN port is unassigned and the connection is disabled by default; enable it and manage a dedicated revocable token through Home Assistant ingress.
- Require human review in the app before applying a chat proposal. Recheck the profile, plan revision, local training date and training rules, preserve committed plans if dashboard rendering fails, and keep external chat usage separate from the coach API allowance.
- Keep model credentials, raw GPS tracks and private connection tokens outside shared chat context. No public endpoint is provisioned automatically.

## 1.3.1

- Label the race elevation chart with distance in kilometres and elevation in metres, with readable axis ticks on desktop and mobile.
- Keep missing-height gaps and disconnected course sections visible without inventing elevations.
- Clarify that newly generated race strategies use the current course elevation data; importing or enriching a course does not automatically rerun the coach.
- Keep the shared coaching engine at version 1.3.0 and preserve existing private data, settings and request budgets.

## 1.3.0

- Show race courses on an interactive OpenStreetMap background, with local route and elevation previews retained when maps cannot load.
- Automatically look up missing GPX elevations using Open-Meteo terrain data during import, preserve supplied heights and the original upload, and offer retry when terrain coverage is incomplete.
- Explain location sharing before upload, retain terrain source/licence notices in course summaries and exports, and distinguish approximate surface heights from recorded elevations.
- Keep terrain work separate from AI requests and training-plan state; imported courses survive lookup failures and saved strategies are tied to the course evidence they used.

## 1.2.0

- Add coach-authored training phases with dates and a brief purpose, including flexible stages such as baseline building, build, peak, taper, race and recovery.
- Show the current phase and exact selected-week transitions in the dashboard, plus saved phase ranges and purposes in Markdown and PDF exports.
- Keep uncovered dates explicitly unspecified, preserve historical labels and partial-review metadata, and clear superseded future labels when generating a new plan.
- Apply phase changes atomically with the training plan under the existing AI allowance. Updating the app does not call the coach or rewrite an existing personal plan.

## 1.1.0

- Add a private Race planning tab: upload a running/trail GPX, inspect distance and elevation coverage, and ask the coach for conservative and conditional ambitious strategies based on current recorded evidence.
- Keep race requests within the shared daily AI allowance, preserve the training plan, and retain the previous race strategy when a response fails validation.
- Download GPX or FIT course files as a starting point for Garmin Connect PacePro; these files are not native PacePro strategies.
- Add concise, standard and detailed coaching preferences, with richer activity comments and bounded multi-paragraph summaries.
- Require complete new interval/strides instructions, show saved structured steps directly, and explain when missing steps prevent a reliable workout download.

## 1.0.0

- Publish the first numbered release as **AI Multisport Coach**, with clear Home Assistant and standalone installation routes and links between the projects.
- Add a public fictional example dashboard hosted on GitHub Pages, generated without private athlete data or live service calls.
- Preserve the existing installation identifiers, private data, schedules and request limits when upgrading. Provider and physical watch validation limits remain documented.

## 0.2.0-beta.3

- Rename the visible app, setup, dashboard and PDF branding to **AI Multisport Coach** to reflect running, cycling, swimming and triathlon support.
- Update the title shown for an existing saved dashboard when serving it, without rewriting the saved file or generating a new plan.
- Keep the existing repository, installation slug, image, private storage and settings identifiers, so this remains an update to the same app.

## 0.2.0-beta.1

- Add running, cycling, swimming and triathlon modes, per-sport goals and availability, optional FTP/CSS/pool settings and independent sport HR ranges. Existing profiles retain running defaults.
- Review combined training in one AI request, with separate sport evidence and unchanged spending limits.
- Label and filter dashboard sessions by sport, show separate distances and combined recorded duration, and include sport labels and ordered brick legs in PDF exports.
- Download cycling and pool-swimming FIT workouts alongside running, with explicit power/cadence/stroke targets and m/yd pool units. Brick legs use separate files; open water and combined multisport events remain plan-only.
- Verify FIT encoding using a pinned official Garmin decoder in CI; physical watch transfer/execution remains untested.

## 0.1.0-beta.9

- Clarify replacement-plan instructions with fresh session identifiers and explicit weekday availability.
- Handle redundant deletion of known future sessions during a valid replacement, while retaining historical, identifier and training-day checks.
- Show specific reasons for unsupported replacement instructions and reused session identifiers, including matching saved failures from before the update.

## 0.1.0-beta.8

- Align partial weeks with the correct weekday columns in the training calendar.
- Correct the display of saved dashboards without generating a new plan or spending an AI request.
- Add optional preferred long-run days in the athlete setup, treated as alternative days for the coach to choose from.
- Reject new plans with multiple running sessions on one date and identify conflicts in an existing plan. A run and a strength session can still share a date.

## 0.1.0-beta.7

- Make the normal daily coaching allowance editable in Setup & settings, from 1 to 20 requests, with a default of 2.
- Add a confirmed **Run once anyway** action for one extra request per UTC day after the normal allowance is spent.
- Show request usage and the UTC reset time without making a provider request. Scheduled reviews keep their normal allowance.

## 0.1.0-beta.6

- Add an Athlete profile page and open the training dashboard after initial setup.
- Remove the training dashboard's Table view.
- Download the training calendar as PDF and export the saved athlete and training plan Markdown files.
- Apply explicit training-day availability when validating new coaching plans.

## 0.1.0-beta.5

- Show the failed stage, reason and time in Coach Status and write a short, redacted diagnostic to the Home Assistant app log.
- Check saved records for a more specific reason when an earlier beta recorded only a generic failure.
- Explain how to create the first plan or baseline plan before **Run now** becomes available.

## 0.1.0-beta.4

- Add editable A, B and C goals and optional outcomes within each race. Untargeted races default to **Just finish**, and existing targets carry over.
- Add a baseline learning mode and activity-linked heart-rate check-ins.
- Show how to add the app to the Home Assistant sidebar.

## 0.1.0-beta.3

- Install from prebuilt amd64 and arm64 images in GitHub Container Registry.
- Fetch Debian packages over HTTPS when building the image from source.
- Pin the upstream coaching engine with a compact first-plan request to reduce truncated replies during initial setup.

## 0.1.0-beta.1

- Initial Home Assistant app beta, packaged separately from the standalone project.
- Ship a pinned copy of the standalone coaching engine and dashboard assets.
- Serve the setup and coaching dashboard through Home Assistant ingress.
- Persist athlete data and coaching state in the app's private data directory.
