# Mixtape Bug Hunt Submission

## AI Usage (written after bug work)
1. I used AI to speed up codebase navigation by asking for route-to-service call chains after reading the route files. Example prompt: "Trace POST /songs/<song_id>/rate through the code and list the exact service function called." This helped me quickly confirm where business logic lived so I could investigate the right layer first.
2. I used AI to sanity-check date/time edge cases after I suspected boundary logic in streaks and feed filtering. Example prompt: "What is the behavior difference between a rolling 24-hour window and a calendar-day cutoff in UTC for a morning request?" That helped me articulate why "yesterday late night" could incorrectly appear in "listening now".
3. I verified AI outputs by reading and testing code directly. One important example: AI suggested search duplication could be from joins, but I still confirmed the behavior through the service query and tests before changing it. I did not trust suggestions without reproducing behavior and validating test outcomes.

## Codebase Map (written before bug work)
Mixtape follows a clear route -> service -> model pattern.

- `app.py`: Flask app factory, SQLAlchemy initialization, and blueprint registration.
- `models.py`: Core entities and join tables.
  - `User`, `Song`, `Playlist`, `Notification`, `Rating`, `ListeningEvent`.
  - `friendships` supports user-user graph connections.
  - `song_tags` supports many-to-many song metadata.
  - `playlist_entries` stores playlist-song relationships with ordering (`position`) and audit fields (`added_by`, `added_at`).
- `routes/`: HTTP boundary layer.
  - `routes/songs.py`: song search, song detail, rating, and listen endpoints.
  - `routes/playlists.py`: playlist create/read and playlist song add/list endpoints.
  - `routes/users.py`: user profile, streak, and notification retrieval/mark-read endpoints.
  - `routes/feed.py`: friends listening-now feed and general activity feed endpoints.
- `services/`: business logic layer used by routes.
  - `streak_service.py`: records listens and updates streak counters.
  - `feed_service.py`: computes friends listening-now and activity feed payloads.
  - `search_service.py`: executes song search query logic.
  - `notification_service.py`: creates and retrieves notifications; handles rating and playlist interactions.
  - `playlist_service.py`: playlist creation and ordered playlist-song retrieval.
- `tests/`: unit/regression checks for service behavior.
- `seed_data.py`: creates reproducible users/songs/playlists/events/notifications state for manual reproduction.

### Data Flow Example: Song Rating -> Notification
1. Client calls `POST /songs/<song_id>/rate`.
2. `routes/songs.py` parses `user_id` and `score`, then calls `notification_service.rate_song(user_id, song_id, score)`.
3. `rate_song` validates score and entities, then creates or updates a `Rating` row.
4. If the rater is not the song owner, the service creates a `Notification` for the song's `shared_by` user.
5. Owner sees the result via `GET /users/<user_id>/notifications` in `routes/users.py` -> `notification_service.get_notifications`.

### Data Flow Example: Listening Event -> Streak + Feed
1. Client calls `POST /songs/<song_id>/listen`.
2. `routes/songs.py` calls `streak_service.record_listening_event`.
3. Service inserts a `ListeningEvent`, then updates streak using `update_listening_streak`.
4. Friends later request `GET /feed/<friend_id>/listening-now`; `feed_service.get_friends_listening_now` queries friend events, filters to "today," and returns most recent event per friend.

---

## Root Cause Analysis Entries

## Issue #1 — My listening streak keeps resetting
### 1) How I reproduced it
- I used the streak service test scenario with a Saturday listen followed by a Sunday listen.
- Expected behavior: streak increments from 1 to 2.
- Actual behavior before fix: streak reset to 1 on Sunday.

### 2) How I found the root cause (navigation strategy)
- Navigation path: `routes/songs.py` (`/listen`) -> `services/streak_service.py` (`record_listening_event`) -> `update_listening_streak`.
- I focused on conditional logic around day boundaries and found an explicit Sunday-related condition.
- Confidence moment: seeing that consecutive-day logic had an extra Sunday exclusion (`today.weekday() != 6`), which directly matched the report "resets on Sunday."

### 3) The root cause
- In `update_listening_streak`, consecutive-day increments required both:
  - `days_since_last == 1`, and
  - `today.weekday() != 6`.
- In Python, Sunday is `weekday() == 6`, so valid Saturday -> Sunday consecutive listens were blocked from incrementing and fell into reset logic.

### 4) Fix + side-effect check
- Fix: removed the Sunday exclusion so any `days_since_last == 1` increments streak.
- Side-effect checks:
  - Same-day duplicate listen still does not double-count.
  - Skipped-day behavior still resets to 1.
  - Existing streak tests passed including the Sunday regression case.

---

## Issue #2 — Friends Listening Now shows people from yesterday
### 1) How I reproduced it
- I created a friend listening event at yesterday 23:59 UTC and requested listening-now in current day.
- Expected behavior: friend should not appear because event was not today.
- Actual behavior before fix: friend could appear if event was within last 24 hours.

### 2) How I found the root cause (navigation strategy)
- Navigation path: `routes/feed.py` (`/listening-now`) -> `services/feed_service.py` (`get_friends_listening_now`).
- I inspected feed cutoff logic and compared semantics to issue text "played today" vs "right now."
- Confidence moment: finding a rolling 24-hour threshold (`now - timedelta(hours=24)`) instead of a calendar-day boundary.

### 3) The root cause
- The service filtered events by "last 24 hours," not "today." Late-night listens from yesterday remained visible until the same time next day, which matched the user report exactly.

### 4) Fix + side-effect check
- Fix: changed cutoff to UTC start-of-day (`datetime.combine(now.date(), time.min, tzinfo=timezone.utc)`).
- Side-effect checks:
  - Added regression test for yesterday-late event exclusion.
  - Verified dedupe behavior (latest song per friend) still works.
  - Verified empty-friends case remains unchanged (returns empty list).

---

## Issue #3 — The same song keeps showing up twice in search
### 1) How I reproduced it
- I searched for songs where join expansion could produce repeated rows (songs linked to multiple tags).
- Expected behavior: each matching song appears once.
- Actual behavior before fix under duplicate-producing query conditions: repeated rows could be returned for the same song.

### 2) How I found the root cause (navigation strategy)
- Navigation path: `routes/songs.py` (`/search`) -> `services/search_service.py` (`search_songs`) -> `models.song_tags` join table.
- I followed the SQL construction and looked for join multiplicity conditions.
- Confidence moment: seeing `outerjoin(song_tags, ...)` without a distinct operation, which can emit multiple rows per song when one song has multiple tag rows.

### 3) The root cause
- Search joined songs to tag associations but did not deduplicate song entities at the SQL result level. Multi-tag songs could produce duplicate result rows for a single song match.

### 4) Fix + side-effect check
- Fix: added `.distinct()` to the search query.
- Side-effect checks:
  - No-match search still returns an empty list.
  - Single-tag and zero-tag songs remain discoverable.
  - Entire search test suite remained green after change.

---

## Issue #4 — No notification when a friend rated my song
### 1) How I reproduced it
- I rated a song as a non-owner user and then fetched notifications for the song owner.
- Expected behavior: owner receives a rating notification.
- Actual behavior before fix: rating persisted, but no notification record existed.

### 2) How I found the root cause (navigation strategy)
- Navigation path: `routes/songs.py` (`/rate`) -> `services/notification_service.py` (`rate_song`).
- I compared working notification flow (playlist-add path) to rating path in the same service.
- Confidence moment: `rate_song` committed rating changes and returned immediately with no notification creation branch.

### 3) The root cause
- Architectural omission: rating flow lacked a call to `create_notification` for song owners.
- This was not a typo or bad condition; the event path simply ended before notification side effects were triggered.

### 4) Fix + side-effect check
- Fix: after rating commit, if `song.shared_by != user_id`, create a `song_rated` notification with message containing username, song title, and score.
- Side-effect checks:
  - Added regression test asserting owner gets exactly one `song_rated` notification.
  - Added guard test asserting self-ratings do not create self-notifications.
  - Existing notification retrieval behavior remained unchanged.

---

## Issue #5 — The last song in a playlist never shows up
### 1) How I reproduced it
- I fetched a playlist with 5 seeded songs and compared expected vs returned count/order.
- Expected behavior: all songs including newest should be present.
- Actual behavior before fix: exactly one song (the last) was always missing.

### 2) How I found the root cause (navigation strategy)
- Navigation path: `routes/playlists.py` (`/songs`) -> `services/playlist_service.py` (`get_playlist_songs`).
- I verified query ordering looked correct, then checked final return transformation.
- Confidence moment: finding the return slice `songs[:-1]`, which unconditionally drops the final element.

### 3) The root cause
- Off-by-one style logic error in response construction: the service intentionally (but incorrectly) sliced out the last song before serialization.

### 4) Fix + side-effect check
- Fix: removed slice and returned all ordered songs.
- Side-effect checks:
  - Count test now returns full set.
  - Order test still preserves insertion/position order.
  - Empty playlist behavior still returns `[]`.

---

## Regression Test Notes (Stretch)
I added explicit regression tests that would have failed against buggy code:
- `tests/test_feed.py::test_listening_now_excludes_yesterday_even_if_within_24h`
  - Verifies listening-now uses calendar-day semantics, not rolling 24-hour semantics.
- `tests/test_notifications.py::test_rate_song_creates_notification_for_song_sharer`
  - Verifies rating a shared song creates owner notification.

These tests protect against reintroducing Issue #2 and Issue #4.

## Git Log Evidence
I ran:

```bash
git log --oneline --decorate
```

Current branch history includes one `fix:` commit per bug:
- `f73599f` fix: create notifications when friends rate shared songs
- `8aa115a` fix: limit listening-now feed to events from today
- `6ddc8a2` fix: deduplicate song search results across joins
- `c172584` fix: return newest song in playlist songs response
- `e50bafc` fix: increment listening streak on Sunday consecutive listens

(Include your screenshot of this command output in your final submission upload.)
