#!/usr/bin/env python3
import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

DAILYMOTION_URL = re.compile(
    r"^https?://(?:www\.)?(?:dailymotion\.com|dai\.ly)/", re.IGNORECASE
)


def install_package(*packages):
    command = [sys.executable, "-m", "pip", "install"]
    if sys.prefix == sys.base_prefix:
        command.append("--user")
    command.extend(packages)
    subprocess.check_call(command)


def load_yt_dlp():
    try:
        import yt_dlp
    except ImportError:
        print("yt-dlp is not installed. Installing it now...")
        install_package("yt-dlp")
        import yt_dlp
    return yt_dlp


def find_ffmpeg():
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg
    except ImportError:
        print("ffmpeg is not installed. Installing a portable copy...")
        install_package("imageio-ffmpeg")
        import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def build_format_selector(quality, audio_only, format_id):
    if format_id:
        return format_id
    if audio_only:
        return "bestaudio/best"
    if quality == "best":
        return "bestvideo+bestaudio/best"
    return (
        f"bestvideo[height<={quality}]+bestaudio/"
        f"best[height<={quality}]/"
        "bestvideo+bestaudio/best"
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Download videos or audio from Dailymotion."
    )
    parser.add_argument("urls", nargs="+", help="Dailymotion video or playlist URL(s)")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path.cwd(),
        help="Output directory (default: current directory)",
    )
    parser.add_argument(
        "-q",
        "--quality",
        choices=["best", "1080", "720", "480", "360", "240"],
        default="best",
        help="Maximum video quality (default: best)",
    )
    parser.add_argument(
        "-a",
        "--audio-only",
        action="store_true",
        help="Download audio only and convert it to MP3",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="format_id",
        help="Advanced yt-dlp format selector (overrides --quality)",
    )
    parser.add_argument(
        "-l",
        "--list-formats",
        action="store_true",
        help="List available formats without downloading",
    )
    parser.add_argument(
        "--no-playlist",
        action="store_true",
        help="Download only the video when a playlist URL is given",
    )
    parser.add_argument(
        "--restrict-filenames",
        action="store_true",
        help="Use only ASCII characters in output filenames",
    )
    parser.add_argument(
        "--cookies",
        type=Path,
        help="Path to a Netscape-format cookies file",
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

    urls = []
    for url in args.urls:
        if DAILYMOTION_URL.match(url):
            urls.append(url)
        else:
            print(f"Skipping non-Dailymotion URL: {url}", file=sys.stderr)

    if not urls:
        print("Error: no valid Dailymotion URLs were provided.", file=sys.stderr)
        return 2

    yt_dlp = load_yt_dlp()

    ffmpeg = None
    if not args.list_formats:
        ffmpeg = find_ffmpeg()

    args.output.mkdir(parents=True, exist_ok=True)

    options = {
        "format": build_format_selector(
            args.quality, args.audio_only, args.format_id
        ),
        "outtmpl": str(args.output / "%(title)s [%(id)s].%(ext)s"),
        "noplaylist": args.no_playlist,
        "restrictfilenames": args.restrict_filenames,
        "merge_output_format": "mp4",
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 4,
        "continuedl": True,
        "listformats": args.list_formats,
        "quiet": args.quiet,
        "noprogress": args.quiet,
        "no_warnings": args.quiet,
    }

    if ffmpeg:
        options["ffmpeg_location"] = ffmpeg

    if args.cookies:
        options["cookiefile"] = str(args.cookies)

    if args.audio_only and not args.list_formats:
        options["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]

    failed = 0
    with yt_dlp.YoutubeDL(options) as ydl:
        for url in urls:
            try:
                if args.list_formats:
                    ydl.extract_info(url, download=False)
                else:
                    ydl.download([url])
            except yt_dlp.utils.DownloadError as error:
                failed += 1
                print(f"Failed to download {url}: {error}", file=sys.stderr)
            except KeyboardInterrupt:
                print("\nCancelled.", file=sys.stderr)
                return 130

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
