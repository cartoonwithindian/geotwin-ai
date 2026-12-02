#!/usr/bin/env python3
import argparse
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com", "instagr.am"}
RESERVED_PATHS = {
    "about",
    "accounts",
    "api",
    "challenge",
    "developer",
    "direct",
    "emails",
    "explore",
    "graphql",
    "legal",
    "locations",
    "oauth",
    "p",
    "privacy",
    "reel",
    "reels",
    "session",
    "share",
    "stories",
    "terms",
    "topics",
    "tv",
    "web",
}


def install_package(*packages):
    command = [sys.executable, "-m", "pip", "install"]
    if sys.prefix == sys.base_prefix:
        command.append("--user")
    command.extend(packages)
    subprocess.check_call(command)


def load_instaloader():
    try:
        import instaloader
    except ImportError:
        print("instaloader is not installed. Installing it now...")
        install_package("instaloader")
        import instaloader
    return instaloader


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def normalize_url(url):
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    return url


def classify_url(url):
    parsed = urlparse(normalize_url(url))
    host = parsed.netloc.lower().split(":")[0]
    if host not in INSTAGRAM_HOSTS:
        return None

    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return None

    if parts[0] in {"p", "reel", "reels", "tv"} and len(parts) >= 2:
        return ("post", parts[1])

    if parts[0] == "stories":
        if len(parts) >= 2 and parts[1] == "highlights":
            return ("highlight", None)
        if len(parts) >= 2:
            story_id = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else None
            return ("stories", parts[1], story_id)

    if parts[0] in RESERVED_PATHS:
        return ("unsupported", None)

    return ("profile", parts[0])


def authenticate(loader, username):
    if not username:
        return

    try:
        loader.load_session_from_file(username)
        print(f"Loaded saved session for @{username}.")
        return
    except FileNotFoundError:
        pass

    print(f"Logging in as @{username}...")
    loader.interactive_login(username)
    loader.save_session_to_file()
    print(f"Saved session for @{username}.")


def download_post(instaloader, loader, shortcode):
    post = instaloader.Post.from_shortcode(loader.context, shortcode)
    loader.download_post(post, target=post.owner_username)


def download_profile(instaloader, loader, username, args):
    profile = instaloader.Profile.from_username(loader.context, username)
    print(f"Downloading posts from @{profile.username}...")

    count = 0
    for post in profile.get_posts():
        if args.max_posts is not None and count >= args.max_posts:
            break
        loader.download_post(post, target=profile.username)
        count += 1

    if count == 0:
        print(f"No posts found for @{profile.username}.")

    if args.stories:
        print(f"Downloading current stories from @{profile.username}...")
        loader.download_stories(
            userids=[profile.userid],
            filename_target=profile.username,
        )

    if args.highlights:
        print(f"Downloading highlights from @{profile.username}...")
        loader.download_highlights(profile)


def download_stories(instaloader, loader, username, story_id):
    profile = instaloader.Profile.from_username(loader.context, username)
    story_filter = None
    if story_id is not None:
        story_filter = lambda item: item.mediaid == story_id

    print(f"Downloading stories from @{profile.username}...")
    loader.download_stories(
        userids=[profile.userid],
        filename_target=profile.username,
        storyitem_filter=story_filter,
    )


def parse_args():
    parser = argparse.ArgumentParser(
        prog="Instagram Downloader Script",
        description="Download Instagram posts, reels, profiles, and stories.",
    )
    parser.add_argument("urls", nargs="+", help="Instagram URL(s)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path.cwd(),
        help="Output directory (default: current directory)",
    )
    parser.add_argument(
        "-u",
        "--username",
        help="Instagram username; prompts for password and reuses a saved session",
    )
    parser.add_argument(
        "--max-posts",
        type=positive_int,
        help="Maximum number of posts to download per profile",
    )
    parser.add_argument(
        "--stories",
        action="store_true",
        help="Also download current stories for profile URLs (requires login)",
    )
    parser.add_argument(
        "--highlights",
        action="store_true",
        help="Also download highlights for profile URLs (requires login)",
    )
    parser.add_argument(
        "--captions",
        action="store_true",
        help="Save post captions as text files",
    )
    parser.add_argument(
        "--metadata",
        action="store_true",
        help="Save post metadata as JSON files",
    )
    parser.add_argument(
        "--no-pictures",
        action="store_true",
        help="Do not download images",
    )
    parser.add_argument(
        "--no-videos",
        action="store_true",
        help="Do not download videos",
    )
    parser.add_argument(
        "-Q",
        "--quiet",
        action="store_true",
        help="Suppress progress and informational output",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    items = []
    for url in args.urls:
        item = classify_url(url)
        if item is None:
            print(f"Skipping non-Instagram URL: {url}", file=sys.stderr)
        elif item[0] == "unsupported":
            print(f"Unsupported Instagram URL: {url}", file=sys.stderr)
        elif item[0] == "highlight":
            print(
                f"Specific highlight URLs are not supported: {url}\n"
                "Use the profile URL with --highlights instead.",
                file=sys.stderr,
            )
        else:
            items.append(item)

    if not items:
        print("Error: no supported Instagram URLs were provided.", file=sys.stderr)
        return 2

    has_profile = any(item[0] == "profile" for item in items)
    needs_login = (
        any(item[0] == "stories" for item in items)
        or (has_profile and (args.stories or args.highlights))
    )
    if needs_login and not args.username:
        print(
            "Error: stories and highlights require login. "
            "Use --username YOUR_USERNAME.",
            file=sys.stderr,
        )
        return 2

    if args.no_pictures and args.no_videos:
        print("Error: both pictures and videos are disabled.", file=sys.stderr)
        return 2

    instaloader = load_instaloader()
    args.output.mkdir(parents=True, exist_ok=True)

    loader = instaloader.Instaloader(
        dirname_pattern=str(args.output / "{target}"),
        filename_pattern="{date_utc}_UTC_{shortcode}",
        download_pictures=not args.no_pictures,
        download_videos=not args.no_videos,
        download_video_thumbnails=False,
        download_comments=False,
        download_geotags=False,
        save_metadata=args.metadata,
        post_metadata_txt_pattern="{caption}" if args.captions else "",
        storyitem_metadata_txt_pattern="",
        quiet=args.quiet,
    )

    try:
        authenticate(loader, args.username)
    except instaloader.exceptions.InstaloaderException as error:
        print(f"Login failed: {error}", file=sys.stderr)
        return 1

    failed = 0
    for item in items:
        try:
            if item[0] == "post":
                download_post(instaloader, loader, item[1])
            elif item[0] == "profile":
                download_profile(instaloader, loader, item[1], args)
            elif item[0] == "stories":
                download_stories(instaloader, loader, item[1], item[2])
        except instaloader.exceptions.LoginRequiredException:
            print(
                f"Login required for {item[1]}. Use --username YOUR_USERNAME.",
                file=sys.stderr,
            )
            failed += 1
        except instaloader.exceptions.InstaloaderException as error:
            print(f"Failed to download {item[1]}: {error}", file=sys.stderr)
            failed += 1
        except OSError as error:
            print(f"File error for {item[1]}: {error}", file=sys.stderr)
            failed += 1
        except KeyboardInterrupt:
            print("\nCancelled.", file=sys.stderr)
            return 130

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
