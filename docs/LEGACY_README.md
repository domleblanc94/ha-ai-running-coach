# Historical pre-canonical project reference

These instructions and evidence describe previous releases. Use the current [project README](../README.md) for the canonical prerelease.

The following documents the pre-canonical app and its earlier evidence. Its setup instructions, automatic enrichment behavior and separate-state wording do not describe this candidate. Use the canonical guides above for this branch.


**Community release 1.7.0.** AI Multisport Coach plans and reviews running, cycling, swimming and triathlon training for one athlete. This Home Assistant app includes the coaching engine, setup screens, a private dashboard and a daily scheduler.

[Explore the synthetic live demo](https://domleblanc94.github.io/ai-running-coach/) to see the dashboard with a fictitious athlete and activities. The demo makes no AI or Garmin requests.

## Choose your installation

| Route | Best fit | Start here |
| --- | --- | --- |
| **Home Assistant app** | Home Assistant OS on amd64 or aarch64; setup and scheduling in the app | [Install this app](#install) and follow the [setup guide](ai_running_coach/DOCS.md) |
| **Standalone Python** | Windows, macOS or Linux with Python 3.11+; you manage the terminal setup and scheduler | [Standalone installation guide](https://github.com/domleblanc94/ai-running-coach/blob/main/docs/STANDALONE.md) in the [standalone repository](https://github.com/domleblanc94/ai-running-coach) |

Both routes use the same coaching engine and maintain their own private data. Home Assistant is optional for the standalone route.

## What the Home Assistant app includes

- Follow coach-authored training phases such as baseline building, build, peak and taper, with dated labels in the dashboard and PDF calendar. Existing plans stay unspecified until a successful review supplies phase labels. [Training phases](ai_running_coach/DOCS.md#training-phases)
- Choose concise, standard or detailed activity coaching, with complete instructions for new interval workouts.
- Upload a running/trail GPX in **Race planning**, view its OpenStreetMap background and elevation profile, and compare conservative and conditional ambitious strategies. Missing heights are looked up automatically through Open-Meteo; the upload screen explains location sharing and the free service is for personal, noncommercial use. Refine the separate race plan using the same AI request allowance.
- Download GPX/course FIT starters and, when supported by the evidence, a timed course reference. These are course files for your Garmin workflow, not native PacePro plans. [Race planning and export details](ai_running_coach/DOCS.md#race-planning)

- Install on Home Assistant OS on amd64 or aarch64. Supervisor pulls the prebuilt image for your architecture from GitHub Container Registry.
- Open setup and the training dashboard through Home Assistant ingress. The app stores its data privately and needs no exposed host port.
- Start from your athlete profile, or add activity evidence through the official Garmin Personal API. Review the generated plan before using it for training.
- View your saved athlete profile and export the training calendar as PDF, or download the athlete and training plan Markdown files.
- Set a daily coaching request allowance and confirm one extra request when needed; scheduled reviews stay within the normal allowance.
- The standalone installation remains available for people who run the scripts directly. The two installations maintain separate state.

This community project is independently maintained. Review AI-generated training before following it. FIT export remains experimental and requires manual watch transfer; physical Forerunner 965 transfer and execution are not yet verified. See the [watch export limitations](ai_running_coach/DOCS.md#download-workouts-for-your-watch).

Previously called AI Running Coach. The app slug and repository URLs are unchanged, so existing installations keep their data.

## Install

[Open the Add repository dialog in your Home Assistant](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fdomleblanc94%2Fha-ai-running-coach)

1. In Home Assistant, open **Settings → Apps → Install app**. Older interfaces use **Add-ons** and **Add-on Store**.
2. Open the store menu and select **Repositories**. Add `https://github.com/domleblanc94/ha-ai-running-coach`.
3. Install **AI Multisport Coach**, start it, then select **Open Web UI**. Installation downloads the versioned image from `ghcr.io`.
4. Use the in-app setup and review the profile and request budget before enabling scheduled reviews. Turn on **Start on boot** on the app page if Home Assistant should restart it after a reboot. Turn on **Show in sidebar** on the same page to add AI Multisport Coach to the main menu.

[Setup, privacy, backups and standalone migration](ai_running_coach/DOCS.md)

If an earlier installation failed while fetching a Debian package, refresh the app store and check that it offers **1.7.0**, then retry installation. The new installation downloads the prebuilt image. Home Assistant needs HTTPS access to GitHub and GitHub Container Registry.

## Development

Run `python scripts/vendor_core.py` to verify the vendored file list and digests. Build the app using `docker build -t ai-running-coach-ha ai_running_coach`. Run `python scripts/smoke_container.py ai-running-coach-ha` to exercise the built container on an isolated synthetic ingress network. The smoke test does not use athlete files or API credentials.

Maintainers publish a candidate image by pushing an `image-v<VERSION>` tag at the intended source commit. The image workflow smoke-tests amd64 and arm64 on their native runners before creating the versioned manifest. Verify anonymous pulls for both architectures before advertising that version in `config.yaml`. Use a new version for a replacement image.

The upstream commit, Git tree and release-manifest digest are in [core-pin.json](ai_running_coach/core-pin.json). To propose an update, fetch the public standalone repository and stage a released commit into a new directory:

```sh
python scripts/vendor_core.py --upstream-checkout /path/to/ai-running-coach --commit FULL_COMMIT_SHA --stage /path/to/new-staging-directory
```

Review the staged pin and upstream changes. Replace the vendored directory and pin as a pair, run the wrapper and container checks, and bump the app version. Submit coaching-engine changes to the standalone project first.

The repository uses the MIT license. Bundled dashboard components retain their upstream notices. [Third-party notices](ai_running_coach/core/docs/THIRD_PARTY.md)
