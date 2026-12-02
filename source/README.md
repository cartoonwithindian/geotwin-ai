# Standalone media utilities

`source/` contains optional, manually run download helpers. They are **not**
imported by the API, agents or tests, and they are not part of the research
pipeline.

| Script | Tool | Purpose |
|---|---|---|
| `dailymotion_downloader.py` | `yt-dlp` (+ FFmpeg) | Download Dailymotion videos or audio |
| `instagram_downloader.py` | `Instaloader` | Download Instagram posts, reels, profiles and stories |

## Policy

These utilities do not expand the permitted-source policy in
[`docs/DATA_SOURCES.md`](../docs/DATA_SOURCES.md). In particular:

- Use them only for content you own or are authorized to download.
- Do not use them to bypass paywalls, private-account controls, login
  requirements, rate limits, CAPTCHAs or other access controls.
- Do not use saved sessions or cookies to access content you are not entitled
  to access.
- Respect copyright, licensing, attribution and the target platform's terms.
- Do not wire them into `agents/` or expose them through the API without an
  explicit policy review, documentation update and tests.

They may install `yt-dlp`, `Instaloader` or a portable FFmpeg at runtime when
executed. Review the scripts and pin dependencies before using them in any
managed environment. They are not installed in the production image's Python
package set.
