import os
import sys

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


def _mp3_exists(mp3_path):
    return os.path.isfile(mp3_path) and os.path.getsize(mp3_path) > 0


def download_song_as_mp3(song_name, download_dir="downloads"):
    # Create a downloads directory if it doesn't exist
    os.makedirs(download_dir, exist_ok=True)

    # Check if the song already exists to avoid redundant downloads
    # We sanitize the song name to create a safe filename
    safe_filename = "".join(
        [c for c in song_name if c.isalnum() or c in (" ", "-", "_")]
    ).rstrip()

    file_path = os.path.join(download_dir, safe_filename)
    mp3_path = file_path + ".mp3"
    if _mp3_exists(mp3_path):
        print(f"Skipping: {song_name} (Already exists)")
        return True

    # Configuration for yt-dlp
    # Best audio and mp3 convertion via ffmpeg
    ydl_opts = {
        "format": "bestaudio/best",
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "320",
            }
        ],
        "outtmpl": file_path,
        "default_search": "ytsearch",  # Search YouTube automatically
        "noplaylist": True,  # Only download one result only
        "overwrites": False,
        "quiet": True,
        "no_warnings": True,
    }

    with YoutubeDL(ydl_opts) as ydl:
        try:
            ydl.download([f"ytsearch1:{song_name}"])
            if _mp3_exists(mp3_path):
                print(f"Download successfull: '{song_name}'")
                return True
            else:
                print(f"Download failed: '{song_name}'")
                return False
        except DownloadError as e:
            print(f"Download failed: '{song_name}': {e}")
            return False


if __name__ == "__main__":
    if len(sys.argv) > 1:
        query = sys.argv[1]
    else:
        query = input("Enter the song name (e.g., 'Artist - Song Title'): ")

    if query.strip():
        download_song_as_mp3(query)
    else:
        print("No song name provided.")
