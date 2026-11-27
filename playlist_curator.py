import json
import os
from collections import defaultdict

import requests
import spotipy
from dotenv import load_dotenv
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth

load_dotenv()

ARTISTS_TAGS_CACHE = "artists_tags.json"
LASTFM_API_KEY = os.getenv("LASTFM_API_KEY")

# fmt: off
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
# fmt: on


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


def categorize_music(tags):
    """Return the category of the first tag that matches a group."""
    return next(
        (cat for genre in tags if (cat := classify_genre(genre)) != "Unknown"), "Unknown"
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
        self.session = requests.Session()  # For lastfm api request

        if os.path.exists(ARTISTS_TAGS_CACHE):
            with open(ARTISTS_TAGS_CACHE, "r", encoding="utf-8") as file:
                self.artists_tags = json.load(file)
        else:
            self.artists_tags = {}

        self.user_known_playlists = []

    def save_cache(self):
        with open(ARTISTS_TAGS_CACHE, "w", encoding="utf-8") as file:
            json.dump(self.artists_tags, file, indent=2)

    def get_user_playlist(self):
        """List owned and followed playlists and let the user select one."""
        # Reset (multiple call case) and populate the user known playlists variable
        self.user_known_playlists = []
        page = self.sp.current_user_playlists(limit=50)
        while page:
            self.user_known_playlists.extend(page["items"])
            page = self.sp.next(page) if page["next"] else None
        if not self.user_known_playlists:
            raise RuntimeError("No playlists found.")

        print("--- Your Spotify Playlists ---")

        for index, playlist in enumerate(self.user_known_playlists, 1):
            owner = playlist["owner"].get("display_name") or "Unknown"
            print(f"{index}. {playlist['name']} — {owner}")

        choice = int(input("\nSelect a playlist number: ")) - 1
        return self.user_known_playlists[choice]

    def get_playlist_track_uris(self, playlist_id):
        """Return the set of track URIs currently in the playlist."""
        uris = set()
        page = self.sp.playlist_items(playlist_id, limit=100)

        while page:
            for entry in page["items"]:
                raw = entry.get("item")
                if raw and raw.get("type") == "track" and raw.get("uri"):
                    uris.add(raw["uri"])
            page = self.sp.next(page) if page["next"] else None

        return uris

    def fetch_all_tracks(self, playlist_id):
        """Fetch the playlist tracks and categorize each one from its artists' tags."""
        tracks = []

        page = self.sp.playlist_items(playlist_id, limit=100)

        while page:
            for entry in page["items"]:
                raw = entry.get("item")

                # TODO: Check if all these are necessary
                if not raw or raw.get("type") != "track" or raw.get("is_local"):
                    continue

                tracks.append(
                    {
                        "uri": raw["uri"],
                        "name": raw["name"],
                        "artists": [art["name"] for art in raw["artists"]],
                        "album": raw["album"]["name"],
                    }
                )

            page = self.sp.next(page) if page["next"] else None

        try:
            for track in tracks:
                track["category"] = self.categorize_track(track)
        finally:
            self.save_cache()

        return tracks

    def get_artist_tags(self, artist):
        """Tags from the cache, or from Last.fm (then cached)."""
        key = artist.casefold()

        if key not in self.artists_tags:
            tags = self.fetch_artist_tags(artist)
            if tags is None:  # Retry next run
                return []

            self.artists_tags[key] = tags

        return self.artists_tags[key]

    def categorize_track(self, track):
        """Category of the first artist (in credit order) whose tags match a group."""
        return next(
            (
                category
                for artist in track["artists"]
                if (category := categorize_music(self.get_artist_tags(artist)))
                != "Unknown"
            ),
            "Unknown",
        )

    def complete_missing_tags(self, tracks):
        """Offer to tag the still-unclassified artists and cache the answers."""
        unknown = set()
        for track in tracks:
            if track["category"] == "Unknown":
                unknown.add(track["artists"][0])

        if not unknown:
            return

        answer = (
            input(
                f"\n{len(unknown)} artists are still unclassified. Add tags for them now? (y/n): "
            )
            .strip()
            .casefold()
        )

        if answer not in ("y", "yes"):
            return

        print("--- Classify Unknown Artists (Enter = skip, q = stop) ---")

        try:
            for artist in unknown:
                print(f"\n{artist}?:")

                answer = input("Enter tags (comma-separated): ").strip()

                tags = [tag.strip() for tag in answer.split(",") if tag.strip()]

                if tags:
                    key = artist.casefold()
                    # New tags first so they take priority over existing ones
                    self.artists_tags[key] = list(
                        dict.fromkeys(tags + self.artists_tags.get(key, []))
                    )
        finally:
            self.save_cache()

        for track in tracks:
            track["category"] = self.categorize_track(track)

    @staticmethod
    def group_by_genre(tracks):
        """Group tracks using their previously calculated categories."""
        groups = defaultdict(list)

        for track in tracks:
            groups[track["category"]].append(track)

        return dict(groups)

    def sync_playlist(self, name, tracks):
        """Add missing tracks to the existing playlist, or create it if absent."""
        try:
            new_track_uris = [track["uri"] for track in tracks]
            # During creation of new playlists, they are not added to the list used here
            # Cause we don't add two times the same.
            existing_playlist = next(
                (
                    p
                    for p in self.user_known_playlists
                    if p["name"].casefold() == name.casefold()
                ),
                None,
            )

            if existing_playlist:
                existing_uris = self.get_playlist_track_uris(existing_playlist["id"])
                missing = [uri for uri in new_track_uris if uri not in existing_uris]

                if not missing:
                    print(f"Up to date: {name} ({len(new_track_uris)} tracks)")
                    return

                for index in range(0, len(missing), 100):
                    self.sp.playlist_add_items(
                        existing_playlist["id"], missing[index : index + 100]
                    )

                print(f"Updated: {name} (+{len(missing)} tracks)")
                return

            playlist = self.sp.current_user_playlist_create(name=name[:100], public=False)

            for index in range(0, len(new_track_uris), 100):
                self.sp.playlist_add_items(
                    playlist["id"], new_track_uris[index : index + 100]
                )

            print(f"Created: {name} ({len(tracks)} tracks)")
        except SpotifyException as e:
            print(f"Error syncing playlist: HTTP {e.http_status} - {e.msg}")
        except KeyError as e:
            print(f"Missing key {e} in track dict")

    def fetch_artist_tags(self, artist):
        """LastFM API lookup for artist tags"""
        lookups = [
            ## Rarely return anything sadly so instead of per-track tags,
            ## We save artist tags only
            # ("track.getTopTags", {"artist": artist, "track": title}),
            # ("album.getTopTags", {"artist": artist, "album": album}),
            ("artist.getTopTags", {"artist": artist})
        ]

        for method, params in lookups:
            try:
                response = self.session.get(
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
            except (requests.RequestException, ValueError) as error:
                print(f"Last.fm error ({artist}): {error}")
                continue

            if data.get("error"):
                continue

            tags = data.get("toptags", {}).get("tag", [])

            if isinstance(tags, dict):
                tags = [tags]

            return [tag["name"] for tag in tags if tag.get("name")]

        return None


def print_groups(groups):
    print("--- Grouping Results ---")

    for name, tracks in groups.items():
        print(f"{name}: {len(tracks)} tracks")

        for track in tracks:
            print(f"  - {track['name']} - {', '.join(track['artists'])}")


if __name__ == "__main__":
    curator = MusicCurator()

    try:
        # TODO: Verify and correct the playlist selections (only one?)
        playlist = curator.get_user_playlist()

        print(f"Selected: {playlist['name']}")
        print("Fetching tracks...")

        tracks = curator.fetch_all_tracks(playlist["id"])

    except (RuntimeError, SpotifyException) as error:
        raise SystemExit(f"Error: {error}")

    if not tracks:
        raise SystemExit("No supported tracks found.")

    print(f"Retrieved {len(tracks)} tracks.")

    # Future work:
    # - Add licensed lyric/review context to improve mood classification.
    # - Analyze user-owned or licensed audio for sentiment and tempo.
    # - Add mood-based grouping using independently sourced data.

    curator.complete_missing_tags(tracks)

    groups = curator.group_by_genre(tracks)
    print_groups(groups)

    create_now = (
        input("\nCreate/Update these playlists on Spotify? (y/n): ").strip().casefold()
    )

    if create_now in ("y", "yes"):
        print("\nSyncing playlists...")
        for name, group in groups.items():
            if name == "Unknown":
                continue
            curator.sync_playlist(name, group)
    else:
        print("No playlists created.")
