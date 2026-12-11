
import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

API_KEY = os.environ["YOUTUBE_API_KEY"]
FCM_TOKEN = os.environ.get("FCM_ACCESS_TOKEN")
PROJECT_ID = "gkm-church-app"

CHANNEL_ID = "UC22QeXqlLbObRMgGRxE_QBw"
UPLOADS_ID = "UU22QeXqlLbObRMgGRxE_QBw"

FILE = Path("videos.json")
STATE = Path("notification_state.json")


def api(resource, **params):
    params["key"] = API_KEY
    url = (
        "https://www.googleapis.com/youtube/v3/"
        + resource + "?"
        + urllib.parse.urlencode(params)
    )

    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except Exception:
        raise RuntimeError("YouTube API request failed") from None


def notify(topic, title, body, video):
    if not FCM_TOKEN:
        raise RuntimeError("Missing Firebase access token")

    payload = {
        "message": {
            "topic": topic,
            "notification": {
                "title": title,
                "body": body
            },
            "data": {
                "videoId": video["id"],
                "url": video["url"],
                "category": topic
            },
            "apns": {
                "payload": {
                    "aps": {
                        "sound": "default"
                    }
                }
            }
        }
    }

    request = urllib.request.Request(
        f"https://fcm.googleapis.com/v1/projects/{PROJECT_ID}/messages:send",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {FCM_TOKEN}",
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=30):
            print("Notification accepted:", topic)
    except Exception:
        raise RuntimeError("Firebase notification failed") from None


# Retrieve uploaded videos
videos = {}
token = None

while True:
    params = {
        "part": "snippet",
        "playlistId": UPLOADS_ID,
        "maxResults": 50
    }

    if token:
        params["pageToken"] = token

    result = api("playlistItems", **params)

    for item in result.get("items", []):
        s = item["snippet"]
        vid = s["resourceId"]["videoId"]

        if s["title"] in ("Private video", "Deleted video"):
            continue

        videos[vid] = {
            "id": vid,
            "title": s["title"],
            "url": f"https://www.youtube.com/watch?v={vid}",
            "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "publishedAt": s["publishedAt"]
        }

    token = result.get("nextPageToken")

    if not token:
        break


# Detect active livestreams
result = api(
    "search",
    part="snippet",
    channelId=CHANNEL_ID,
    eventType="live",
    type="video",
    maxResults=5
)

live = None

for item in result.get("items", []):
    vid = item["id"]["videoId"]

    live = {
        "id": vid,
        "title": item["snippet"]["title"],
        "url": f"https://www.youtube.com/watch?v={vid}",
        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    }
    break


# Save updated video library
output = {
    "channelId": CHANNEL_ID,
    "updatedAt": datetime.now(timezone.utc).isoformat(),
    "isLive": live is not None,
    "live": live,
    "videos": sorted(
        videos.values(),
        key=lambda v: v["publishedAt"],
        reverse=True
    )
}

FILE.write_text(json.dumps(output, indent=2))


# Initialize notification history
# First run does not send old notifications
if not STATE.exists():
    state = {
        "notifiedVideos": list(videos.keys()),
        "notifiedLives": [live["id"]] if live else []
    }

    STATE.write_text(json.dumps(state, indent=2))
    print("Notification history initialized")

else:
    state = json.loads(STATE.read_text())

    notified_videos = set(state.get("notifiedVideos", []))
    notified_lives = set(state.get("notifiedLives", []))

    # Send livestream notification
    if live and live["id"] not in notified_lives:
        notify(
            "gkm_live",
            "GKM is Live!",
            live["title"],
            live
        )

        notified_lives.add(live["id"])
        state["notifiedLives"] = sorted(notified_lives)
        STATE.write_text(json.dumps(state, indent=2))

    # Send notifications for new videos
    for video in output["videos"]:
        vid = video["id"]

        if vid in notified_videos:
            continue

        if live and vid == live["id"]:
            continue

        if vid not in notified_lives:
            notify(
                "gkm_sermons",
                "New GKM Sermon",
                video["title"],
                video
            )

        notified_videos.add(vid)
        state["notifiedVideos"] = sorted(notified_videos)
        STATE.write_text(json.dumps(state, indent=2))

print("Videos synced:", len(videos))
print("Live now:", live is not None)

# Church announcements and events

def church_documents(collection):
    documents = []
    token = None

    while True:
        url = (
            f"https://firestore.googleapis.com/v1/projects/"
            f"{PROJECT_ID}/databases/(default)/documents/"
            f"{collection}?pageSize=100"
        )

        if token:
            url += "&pageToken=" + urllib.parse.quote(token, safe="")

        with urllib.request.urlopen(url, timeout=30) as response:
            result = json.load(response)

        documents.extend(result.get("documents", []))
        token = result.get("nextPageToken")

        if not token:
            return documents


for collection, topic, heading in [
    ("Announcements", "gkm_announcements", "New Announcement"),
    ("events", "gkm_events", "New Church Event")
]:
    documents = church_documents(collection)
    state = json.loads(STATE.read_text())
    state_key = "notified_" + collection

    items = []

    for document in documents:
        fields = document.get("fields", {})
        published = fields.get("published", {}).get("booleanValue")

        if collection == "Announcements" and published is not True:
            continue

        if published is False:
            continue

        items.append(document)

    if state_key not in state:
        state[state_key] = [
            item["name"] for item in items
        ]
    else:
        seen = set(state[state_key])

        for item in items:
            if item["name"] in seen:
                continue

            fields = item.get("fields", {})
            title = fields.get("title", {}).get(
                "stringValue", heading
            )

            payload = {
                "message": {
                    "topic": topic,
                    "notification": {
                        "title": heading,
                        "body": title
                    },
                    "data": {
                        "category": topic
                    },
                    "apns": {
                        "payload": {
                            "aps": {"sound": "default"}
                        }
                    }
                }
            }

            request = urllib.request.Request(
                f"https://fcm.googleapis.com/v1/projects/{PROJECT_ID}/messages:send",
                data=json.dumps(payload).encode(),
                headers={
                    "Authorization": f"Bearer {FCM_TOKEN}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )

            with urllib.request.urlopen(request, timeout=30):
                print("Notification accepted:", topic)

            seen.add(item["name"])
            state[state_key] = sorted(seen)
            STATE.write_text(json.dumps(state, indent=2))

    STATE.write_text(json.dumps(state, indent=2))

print("Church content checked")

