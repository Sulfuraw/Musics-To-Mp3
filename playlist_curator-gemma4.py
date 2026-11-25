# Gemma4
import os
import json
from collections import defaultdict
import spotipy
import requests
from dotenv import load_dotenv
from spotipy.oauth2 import SpotifyOAuth
from spotipy.exceptions import SpotifyException

load_dotenv()

GENRE_CACHE = "track_genres.json"
LASTFM_API_KEY = os.getenv("LASTFM_API_KEY")

GENRE_GROUPS = {
    "Hip-Hop & R&B": (
        "hip hop", "hip-hop", "rap", "r&b", "soul", "funk",
        "trap", "drill", "grime", "boom bap", "neo soul",
        "motown", "g-funk",
    ),
    "Rock & Metal": (
        "rock", "metal", "punk", "alternative", "shoegaze",
        "grunge", "emo", "hardcore", "new wave", "djent",
        "metalcore", "post-punk",
    ),
    "Electronic & Dance": (
        "electronic", "electro", "dance", "club", "bass",
        "beat", "house", "techno", "trance", "dubstep",
        "drum and bass", "dnb", "edm", "ambient", "idm",
        "synthwave", "vaporwave", "lo-fi", "downtempo",
        "hardstyle", "garage",
    ),
    "Jazz, Blues & Classical": (
        "jazz", "blues", "classical", "piano", "instrumental",
        "orchestra", "symphony", "baroque", "opera",
        "soundtrack", "score", "bebop", "swing", "bossa nova",
    ),
    "Folk, Country & World": (
        "country", "folk", "latin", "world", "african", "asian",
        "acoustic", "reggae", "reggaeton", "salsa", "afrobeats",
        "afropop", "k-pop", "j-pop", "chanson", "bluegrass",
        "americana", "celtic", "flamenco",
    ),
    "Pop & Indie": (
        "pop", "indie", "singer-songwriter", "boy band",
        "girl group", "europop", "bedroom pop",
    ),
}


def classify_genre(genre):
    genre = genre.casefold().strip()
    return next(
        (
            category
            for category, keywords in GENRE_GROUPS.items()
            if any(keyword in genre for keyword in keywords)
        ),
        "Unknown",
    )


class MusicCurator:
    def __init__(self):
        auth = SpotifyOAuth(
            client_id=os.getenv("SPOTIFY_CLIENT_ID"),
            client_secret=os.getenv("SPOTIFY_CLIENT_SECRET"),
            redirect_uri=os.getenv("SPOTIPY_REDIRECT_URI"),
            scope="playlist-read-private playlist-read-collaborative playlist-modify-private",
            cache_path=".spotify_cache",
        )

        self.sp = spotipy.Spotify(auth_manager=auth)

        if os.path.exists(GENRE_CACHE):
            with open(GENRE_CACHE, "r", encoding="utf-8") as file:
                self.genre_cache = json.load(file)
        else:
            self.genre_cache = {}

    def get_user_playlist(self):
        """List owned and followed playlists and let the user select one."""
        playlists = []
        page = self.sp.current_user_playlists(limit=50)

        while page:
            playlists.extend(page["items"])
            page = self.sp.next(page) if page["next"] else None

        print("--- Your Spotify Playlists ---")

        for index, playlist in enumerate(playlists, 1):
            owner = playlist["owner"].get("display_name") or "Unknown"
            print(f"{index}. {playlist['name']} — {owner}")

        choice = int(input("\nSelect a playlist number: ")) - 1
        return playlists[choice]

    def fetch_all_tracks(self, playlist_id):
        """Fetch tracks, artist genres and categories."""
        tracks = []

        page = self.sp.playlist_items(playlist_id, limit=100)

        while page:
            for entry in page["items"]:
                raw = entry.get("item")

                # TODO: Check if all these are necessary
                if not raw or raw.get("type") != "track" or raw.get("is_local"):
                    continue

                artists = raw["artists"]
                main_artist = artists[0]

                tracks.append({
                    "id": raw["id"],
                    "uri": raw["uri"],
                    "name": raw["name"],
                    "artist": ", ".join(a["name"] for a in artists),
                    "main_artist": main_artist["name"],
                    "album": raw["album"]["name"],
                    "artist_id": main_artist["id"],
                })

            page = self.sp.next(page) if page["next"] else None

        artist_category_map = {}
        for key, genres in self.genre_cache.items():
            if "::" in key:
                artist_name, _ = key.split("::")
                category = next(
                    (
                        classify_genre(genre)
                        for genre in genres
                        if classify_genre(genre) != "Unknown"
                    ),
                    "Unknown",
                )
                if category != "Unknown":
                    artist_category_map[artist_name] = category

        for track in tracks:
            key = f"{track['main_artist'].casefold()}::{track['name'].casefold()}"

            if key not in self.genre_cache:
                self.genre_cache[key] = self.fetch_track_genres(
                    track["main_artist"],
                    track["name"],
                    track["album"],
                )

            genres = self.genre_cache[key]

            category = next(
                (
                    classify_genre(genre)
                    for genre in genres
                    if classify_genre(genre) != "Unknown"
                ),
                "Unknown",
            )

            # Enhancement 1: If unknown, try to use artist's known category
            if category == "Unknown" and track["main_artist"] in artist_category_map:
                category = artist_category_map[track["main_artist"]]

            track.update({
                "genres": genres,
                "category": category,
                "unknown_first_genre": category == "Unknown",
            })

        with open(GENRE_CACHE, "w", encoding="utf-8") as file:
            json.dump(self.genre_cache, file, indent=2)

        self.handle_unknown_genres(tracks)

        return tracks

    def handle_unknown_genres(self, tracks):
        """Display unmatched genre tags and allow user to provide manual tags."""
        unknown = defaultdict(set)
        missing = set()

        for track in tracks:
            if not track["genres"]:
                missing.add(track["artist"])

            if track["unknown_first_genre"]:
                genre = track["genres"][0] if track["genres"] else "Unknown"
                unknown[genre].add(track["artist"])

        if unknown:
            print("--- Unclassified Genres ---")
            for genre, artists in sorted(unknown.items()):
                print(f"{genre}: {', '.join(sorted(artists))}")

        if missing:
            print("--- Artists Without Spotify Genre Data ---")
            for artist in sorted(missing):
                print(artist)

        unknown_tracks = [t for t in tracks if t["unknown_first_genre"] or not t["genres"]]
        if unknown_tracks:
            print(f"\n--- Manual Tagging ({len(unknown_tracks)} tracks) ---")
            for i, track in enumerate(unknown_tracks, 1):
                print(f"{i}. {track['name']} - {track['artist']}")

            choice_str = input("Enter the numbers of the tracks you want to tag (e.g., '1,2,3'), or press Enter to skip: ")
            if choice_str.strip():
                try:
                    indices = [int(x.strip()) - 1 for x in choice_str.split(",") if x.strip().isdigit()]
                    tags_input = input("Enter tags separated by commas (e.g., 'pop, indie'): ")
                    tags = [t.strip() for t in tags_input.split(",") if t.strip()]

                    for idx in indices:
                        if 0 <= idx < len(unknown_tracks):
                            track = unknown_tracks[idx]
                            key = f"{track['main_artist'].casefold()}::{track['name'].casefold()}"

                            current_genres = self.genre_cache.get(key, [])
                            new_genres = list(dict.fromkeys(current_genres + tags))
                            self.genre_cache[key] = new_genres

                            category = next(
                                (
                                    classify_genre(genre)
                                    for genre in new_genres
                                    if classify_genre(genre) != "Unknown"
                                ),
                                "Unknown",
                            )

                            track.update({
                                "genres": new_genres,
                                "category": category,
                                "unknown_first_genre": category == "Unknown",
                            })
                            print(f"Updated: {track['name']} with tags {tags}")

                    with open(GENRE_CACHE, "w", encoding="utf-8") as file:
                        json.dump(self.genre_cache, file, indent=2)
                except ValueError:
                    print("Invalid input. Please enter numbers separated by commas.")

    @staticmethod
    def group_by_genre(tracks):
        """Group tracks using their previously calculated categories."""
        groups = defaultdict(list)

        for track in tracks:
            groups[track["category"]].append(track)

        return dict(groups)

    def create_spotify_playlist(self, name, tracks):
        """Create a private Spotify playlist and add its tracks."""
        playlist = self.sp.current_user_playlist_create(name=name[:100], public=False)

        uris = [track["uri"] for track in tracks]

        for index in range(0, len(uris), 100):
            self.sp.playlist_add_items(
                playlist["id"],
                uris[index:index + 100],
            )

        print(f"Created: {name} ({len(uris)} tracks)")

    # NEW FUNCTION FOR LASTFM:
    def fetch_track_genres(self, artist, title, album):
        lookups = [
            ("track.getTopTags", {"artist": artist, "track": title}),
            ("album.getTopTags", {"artist": artist, "album": album}),
            ("artist.getTopTags", {"artist": artist}),
        ]

        genres = []

        for method, params in lookups:
            try:
                response = requests.get(
                    "https://ws.audioscrobbler.com/2.0/",
                    params={
                        "method": method,
                        "api_key": LASTFM_API_KEY,
                        "format": "json",
                        "autocorrect": 1,
                        **params,
                    },
                    timeout=10,
                )

                response.raise_for_status()
                data = response.json()

                if data.get("error"):
                    continue

                tags = data.get("toptags", {}).get("tag", [])

                if isinstance(tags, dict):
                    tags = [tags]

                genres.extend(
                    tag["name"]
                    for tag in tags
                    if tag.get("name")
                )

            except requests.RequestException as error:
                print(f"Last.fm error ({method}): {error}")

        return list(dict.fromkeys(genres))


def print_groups(groups):
    print("--- Grouping Results ---")

    for name, tracks in groups.items():
        print(f"{name}: {len(tracks)} tracks")

        for track in tracks:
            print(f"  - {track['name']} - {track['artist']}")


if __name__ == "__main__":
    curator = MusicCurator()

    try:
        # TODO: Verify and correct the playlist selections (only one?)
        playlist = curator.get_user_playlist()

        print(f"Selected: {playlist['name']}")
        print("Fetching tracks...")

        tracks = curator.fetch_all_tracks(playlist["id"])

    except RuntimeError as error:
        print(f"Error: {error}")
        raise

    if not tracks:
        print("No supported tracks found.")
        raise

    print(f"Retrieved {len(tracks)} tracks.")

    # Future work:
    # - Add licensed lyric/review context to improve mood classification.
    # - Analyze user-owned or licensed audio for sentiment and tempo.
    # - Add mood-based grouping using independently sourced data.

    groups = curator.group_by_genre(tracks)

    print_groups(groups)

    create_now = input(
        "\nCreate these playlists on Spotify? (y/n): "
    ).strip().casefold()

    if create_now in ("y", "yes"):
        print("\nCreating playlists...")
        for name, tracks in groups.items():
            if tracks:
                curator.create_spotify_playlist(name, tracks)
    else:
        print("No playlists created.")