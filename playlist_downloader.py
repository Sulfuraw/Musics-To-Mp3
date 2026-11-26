import os
import sys

import spotipy
from dotenv import load_dotenv
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

from mp3_song_downloader import download_song_as_mp3

# Load environment variables from .env file
load_dotenv()

client_id = os.getenv("SPOTIFY_CLIENT_ID")
client_secret = os.getenv("SPOTIFY_CLIENT_SECRET")

if not client_id or not client_secret:
    print("Error: SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET not found in .env file.")
    sys.exit(1)

# Initialize Spotify Client
auth_manager = SpotifyOAuth(
    client_id=client_id,
    client_secret=client_secret,
    redirect_uri=os.getenv("SPOTIPY_REDIRECT_URI"),
    scope="playlist-read-private playlist-read-collaborative",
    open_browser=True,
    cache_path=".spotify_cache",
)
sp = spotipy.Spotify(auth_manager=auth_manager)


def _extract_playlist_id(playlist_url):
    """Validate input and extract the playlist ID. Raises ValueError on bad input."""
    if not playlist_url or not playlist_url.strip():
        raise ValueError("No playlist URL or ID provided.")
    playlist_id = playlist_url.strip().split("/")[-1].split("?")[0].split("#")[0]
    if not playlist_id:
        raise ValueError(f"Could not extract a playlist ID from: {playlist_url!r}")
    return playlist_id


def download_spotify_playlist(playlist_url):
    """Download a Spotify playlist to a local directory."""
    try:
        playlist_id = _extract_playlist_id(playlist_url)
    except ValueError as e:
        print(f"Invalid input: {e}")
        return {"fetched": 0, "downloaded": 0, "failed": 0, "error": str(e)}

    # Gather the playlist's tracks via Spotify API
    try:
        results = sp.playlist_items(playlist_id)
        tracks = results["items"]

        while results["next"]:
            results = sp.next(results)
            tracks.extend(results["items"])
    except SpotifyException as e:
        print(f"Spotify error fetching playlist: {e}")
        return {"fetched": 0, "downloaded": 0, "failed": 0, "error": str(e)}

    print(f"Found {len(tracks)} tracks. Starting downloads...")

    # Download each track listed in the playlist
    downloaded = failed = 0
    for item in tracks:
        track = item.get("item")
        if not track or not (track_name := track.get("name")):
            failed += 1
            continue
        artists = track.get("artists") or [{}]
        artist_name = artists[0].get("name", "Unknown")
        query = f"{track_name} - {artist_name}"

        if download_song_as_mp3(query):
            downloaded += 1
        else:
            failed += 1

    print(f"Done. Downloaded: {downloaded}, Failed: {failed}")
    return {"fetched": len(tracks), "downloaded": downloaded, "failed": failed}


if __name__ == "__main__":
    if len(sys.argv) > 1:
        query = sys.argv[1]
    else:
        query = input("Enter Spotify Playlist URL or ID: ")
    if query.strip():
        download_spotify_playlist(query)
    else:
        print("No URL provided.")
