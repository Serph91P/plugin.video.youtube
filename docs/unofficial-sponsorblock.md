# YouTube Unofficial + SponsorBlock candidate (#5)

## Upstream variant and fork version

Fork base: `02acf68804c6c905dcd43cdeb47be525b95a3427` (7.4.4.2). Upstream stable `922cc0d2b3f2ffbee249d42e69ceaf4d0f34f5c7` was already an ancestor; no moving branch was merged. The input files are the [original v7.4.4 release assets](https://github.com/anxdpanic/plugin.video.youtube/releases/tag/v7.4.4), whose SHA-256 values match GitHub's asset metadata:

| Asset | SHA-256 |
| --- | --- |
| `plugin.video.youtube-7.4.4.zip` | `2baa7f389816e961f2a509f639c5788ea1a8f9ce95bcd551916bb34df82e2da3` |
| `plugin.video.youtube-7.4.4+unofficial.1.zip` | `ca05a20e48c8da44310ec42ff8601a526a77d6ddaaa4cc505be67ced17d1d840` |

Comparing ZIP file contents (not timestamps) gives 14 modified files, one new `view_manager.py`, and no removals. The delta covers content types, sort constants and parameters, restoration of view/sort on refresh, the view override settings and wizard, and the Unofficial startup markers in plugin/script/service logs. The 14 non-manifest paths applied without content conflicts, including the hunks in the fork-edited `abstract_context.py`, `script_actions.py`, and `settings.xml`; their fork changes remain. The only manifest delta was the upstream version. The package instead keeps the same add-on ID and uses fork version `7.4.4.4`: the fork uses a fourth numeric component, `7.4.4.2` is the base, and the separate open PR #9 already uses `7.4.4.3`. This also sorts after `7.4.4+unofficial.1` with [Kodi's version comparator](https://github.com/xbmc/xbmc/blob/Omega/xbmc/addons/AddonVersion.cpp). No changes to PR #4 or PR #9 are included.

The fork retains TubeCast phone/profile selection, profile-bound authentication and history, the Android VR adaptive-stream exclusion, and the preferred DASH video in list mode. Search routes and playback selection are unchanged. The changelog separates the upstream variant from the fork's SponsorBlock addition.

## SponsorBlock

Under **YouTube → Settings → Advanced → SponsorBlock**, skipping is off by default. When enabled for ordinary, in-addon on-demand playback, SponsorBlock receives one HTTPS GET with the first five hex characters of the SHA-256 of the video ID and sees the connection IP address. The exact ID is matched locally; no account, cookies, votes, submissions or skip reports are sent. There is no lookup for live/upcoming playback, incognito playback, audio-only playback, or clips. The background lookup fails open; segments are in-memory for that playback only. The existing monitor checks about once per second, so it may miss very short segments or segments already past when a response arrives. Rewinding an already skipped interval does not skip it again during the same playback.

Uses [SponsorBlock](https://sponsor.ajay.app/) data licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). See the [API documentation](https://wiki.sponsor.ajay.app/w/API_Docs#GET_/api/skipSegments/:sha256HashPrefix) and [database/API license](https://github.com/ajayyy/SponsorBlock/wiki/Database-and-API-License). No segment data is bundled with the add-on.

## Native Kodi acceptance on max-pc (owner)

1. Record Kodi version, skin, currently installed add-on version, candidate PR head, and ZIP SHA-256. Back up the existing YouTube add-on data, keep the same profile, wait for an idle player, and install `plugin.video.youtube-7.4.4.4.zip` using **Install from zip file**. Verify the installed ID and version. Do not restart Kodi without separate approval.
2. With SponsorBlock **off**, search from the standard YouTube add-on UI and start a public VOD. For the A/B case, select a VOD with a confirmed `sponsor`/`skip` interval (not self-promotion); note the video and expected interval from SponsorBlock at test time. Confirm playback crosses the interval without a jump with the toggle off.
3. Enable SponsorBlock, read the disclosure, and restart playback of the same VOD. Confirm a jump to the end of the sponsor interval and continuing playback. Rewind into that interval and confirm no repeated seek, then stop or switch videos and confirm there is no delayed jump on the new item. On another playback of the sponsor VOD, save SponsorBlock **off** before reaching the interval, without restarting playback, and verify no jump occurs. Re-enable it for the negative controls: play a no-sponsor VOD (for example `dQw4w9WgXcQ`, if still a negative control) and a live stream; neither should jump. Restore the original setting.
4. Open an add-on video list and check the Unofficial UI: enable **Override view** in the add-on settings, choose the list/episode view for the active skin, then verify the applied view and that the sort method and direction are retained when refreshing the same listing. Restore test-only settings.
5. Where authorized, cast from an already paired phone to its signed-in YouTube profile; verify local/remote history lands in that profile while ordinary playback still uses the selected local profile. Check the preferred stream in list-only DASH with a suitable VOD, and distinguish unexercised Android VR coverage from the automated regression test. Record expected vs. observed results; local Python/ZIP checks are not native playback evidence.
