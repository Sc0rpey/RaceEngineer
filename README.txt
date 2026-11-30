RACE ENGINEER for RaceRoom  -  offline, learns from your driving
=====================================================================

START (that's all)
Download: https://github.com/Sc0rpey/RaceEngineer/archive/refs/heads/main.zip
1. Unzip this folder anywhere (e.g. Documents\Race Engineer).
2. Double-click "Race Engineer.exe" (the one with the gold wheel logo).
   The very first start sets itself up (about a minute, needs internet):
   it puts its own copy of Python inside this folder - you don't install
   anything, no admin rights, nothing else on your PC changes. After that
   it starts straight away, and the voices download once on first use.
   It also puts a "Race Engineer" shortcut on your desktop - use that from
   now on. Everything else lives in the "app" folder (no need to open it).
   Windows may show "Windows protected your PC" the first time, because
   the starter isn't signed by a big company: click "More info" > "Run anyway".
3. Fullscreen RaceRoom: in the app, Settings > Streaming > copy the Steam launch option, then
   in Steam: right-click RaceRoom > Properties > Launch options > paste.
   Start the Race Engineer first, then RaceRoom. Done.

The app opens on your second screen, the radio talks in your headset.
If something doesn't start, the details are in app\data\log.txt.

VOLUME
In the app (Settings): separate sliders for the engineer and the spotter,
0-150%. While driving: numpad + and - change the engineer's volume.

UPDATES
Every time you open Race Engineer it checks for a newer version and installs
it automatically (a few seconds). The app also checks by itself and shows the
result at the bottom left ("Check for updates" - click it to check again). Your laps, sessions, settings, recorded
voice and downloaded voices are kept. No internet? It just starts as usual.
Version number: bottom left in the app. Switch off: "auto_update": false in
app\update.json.

VOICES (built into the app - nothing to set up in Windows)
6 engineers, switch any time with F5 or the Voice button:
  Max      - male (British)
  Jack     - male (American), team-radio sound
  Sophie   - female (British)
  Mia      - female (American), team-radio sound
  ARIA     - AI voice
  My Voice - tuned to YOUR voice: click Settings > "Record my voice" in the app and
             read the text it shows (30 seconds). It matches your pitch
             and tone and how fast you talk - it's not a perfect clone of
             your voice.
Speaking style: all voices use the pace, pauses and lively tone measured
from your two example recordings (app\style.json). Spotter calls stay short
and sharp. To switch it off set "speaking_style": false in app\config.json.
The first time you use a voice, the app downloads it once (engine ~20 MB,
each voice ~60 MB) into its "voices" folder. After that it works offline.
While a voice downloads, Windows' own voice fills in for a minute.
Listen to all of them with app\"Try the voices.bat".

HOTKEYS (work while you're in the game)
  F9  = status (position, gaps, fuel, tyres, where to find time)
  F10 = setup advice
  F8  = corner coaching on / off
  F7  = session summary
  F6  = repeat your last race rating
  F5  = change engineer voice
  F2  = radio level: Full / Normal / Essentials
  Numpad + / -  = engineer volume up / down (10% steps)
  Home = overlay back to live telemetry + back on screen
  End  = switch overlay view: live telemetry > setup > race rating
  PgUp = show / hide the in-game overlay (fullscreen launch option)
  Insert = TALK TO YOUR ENGINEER (push, then ask your question)

ASK YOUR ENGINEER (voice questions)
  Push Insert (or your own wheel button: app > Settings > On the radio >
  "Use a wheel button", then press the button), wait for the beep, and ask:
    "How's my pace?"   "How can I catch the car in front?"
    "How's the car behind?"   "What's the gap?"   "Weather forecast?"
    "How much fuel?"   "How are my tyres?"   "How many laps to go?"
    "Where am I losing time?"   "Last lap?"   "Should I box?"
    "Any setup ideas?"   "What can I ask?"
  For the car ahead it tells you the gap, whether you're catching him and
  in how many laps, which sector he's quicker / slower in, which corner to
  work on, and where to pass.
  The first time downloads offline speech recognition (about 55 MB, from
  the Vosk project). Everything runs on your PC - English questions only.
  You can also type a question in the "Ask your engineer" box at the top of the app.
  HANDS-FREE: just say "Hey" + your engineer's name, e.g. "Hey Mia, how's
  my pace?" (in one go), or "Hey Mia" - beep - then your question. It always
  uses the voice you picked (Hey Max / Hey Jack / Hey Sophie / Hey Mia /
  Hey ARIA), and "Hey engineer" always works too (use that with My Voice).
  "Hi" or "Okay" instead of "Hey" works as well. It ignores the microphone
  while the engineer is talking. Switch it off in Settings > On the radio
  > Say "Hey ...". The microphone is only listened to on your PC - nothing
  is recorded or sent anywhere. Tip: use a headset, so the game and the
  engineer don't come through your speakers into the microphone.
  F3  = spotter on / off
  F4  = practice mode: next corner (Off > Turn 1 > Turn 2 ... > Off)
  F11 = mute / unmute
Wheel buttons: run app\"Find wheel buttons.bat", press a button, then put the
numbers in app\config.json, e.g.  "status": [0, 5]

RADIO LEVEL (F2 or Settings > On the radio in the app)
  Full       - everything: tips, lap times, gaps, fuel info, praise
  Normal     - no small talk, and no driving tips while you're within a
               second of another car (default)
  Essentials - only pit calls, flags, penalties, damage, fuel and tyres
The spotter always stays on, whatever the level.

SPOTTER
"Car left", "Car right", "Three wide, you're in the middle", "Clear" -
called the moment a car is alongside you. Works out left and right by
itself on the first corner. Turn it on/off with the Spotter button in the
app (or F3).

PLAYING IN FULLSCREEN / STREAMING
The floating overlay window only shows over the game in Borderless or
Windowed mode. For fullscreen, the app also serves the overlay as a web
page on your own PC:  http://localhost:8070/?clear=1
(the app shows it, with a "Copy overlay link" button)

  ON STREAM (OBS): Sources > + > Browser. Paste the link as URL,
  width 680, height 300. Place it where you like. Works whatever mode
  the game is in, and your viewers see your inputs, map and engineer.

  IN THE GAME, FULLSCREEN (optional): RaceRoom can show a web page inside
  the game. In Steam: right-click RaceRoom > Properties > Launch options:
     -webdev -webHudUrl=http://localhost:8070/?clear=1&ingame=1
  Start the Race Engineer first, then the game. The overlay appears
  bottom-left INSIDE the game - it can't be dragged or closed like a window.
  Control it in the app under Settings > Overlay: "In-game overlay" on/off (or PgUp),
  position (6 spots) and size. If you use this, switch the floating overlay
  off in Settings so you don't see it twice. Note: as far as I can tell this replaces RaceRoom's own
  HUD while it's set - remove the launch option to get the normal HUD back.

The radio (voice + spotter) works in every mode anyway.

THE APP (second screen)
Opens in its own window (it uses Microsoft Edge, which is on every Windows
PC, or Chrome - no browser tabs, no internet needed). Closing that window
closes Race Engineer. Prefer the old window? Set "app_style": "classic" in
app\config.json.
- Left: the pages, and your live status (track, car, lap, fuel, tyres).
- Top: the session you're looking at (click it to pick another one) and
  "Ask your engineer" - type a question, he answers on the radio.
- DASHBOARD: live strip while you drive (lap, last lap, delta, fuel,
  tyres, last radio call), a yellow dot that drives round the track map
  with you (and the corner you're in), best / average lap, consistency,
  lap-by-lap graph (hover a dot for details; purple = best, hollow =
  didn't count), your progress on this track + car, time lost per corner,
  a track map coloured by where you lose time (outside races), race rating,
  tips and setup ideas, and "Every lap": each lap with its gap to your
  best, the corner where it lost most, and why a lap didn't count.
  Updates live while you drive.
- RADIO (top): everything the engineer said, newest first - for when you
  missed a call. The number shows how many you haven't read.
- MY RECORDS: your personal best on every track + car you've driven, with
  the car picture. Click one to open that session.
- KEYBOARD: keys 1-8 jump between the pages (hover a page name to see its
  number); Tab + Enter works everywhere.
- SETTINGS: voice, record your voice, volume, radio level, coaching,
  spotter, your radio button, overlay, in-game overlay position / size,
  OBS link + Steam launch option (copy buttons), leaderboard, shortcuts.
- COMPARE LAPS: pick any two laps (or your all-time best) and see the
  time gap along the whole lap, speed, throttle and brake on top of each
  other, with the corners marked - and where you gain or lose time. The
  small track map on the right shows where on the track your mouse is.
- CAR PICTURES: the dashboard and the leaderboard show the car each lap was
  driven in, with its livery - RaceRoom's own pictures, loaded from the
  RaceRoom store (needs internet; otherwise you see a plain car outline).
  Laps uploaded before version 2.3 show the outline until that driver sets
  a new best.
- LEADERBOARD: everyone's best lap per track, layout and car.
  "Join with my RaceRoom name" puts you on it (off by default; it asks
  first). Add friends by their RaceRoom name and switch to "friends only"
  to see just you and them (you = arrow, friends = star). Your best laps upload automatically, including
  each new personal best. "Compare" or "Replay" next to a driver puts
  their lap against your best. Switching it off removes your laps again.
  "Your next target" (right) = the driver one place above you, the gap,
  and "Where is he faster?" to compare straight away.
  Your name is protected: only your PC can post laps under it.
- GHOST REPLAY: Leaderboard > "Replay" next to a driver (or the Ghost
  replay page for any two laps). Like a replay in the game, seen from above:
  both cars drive their real racing lines (green = you / lap A, yellow =
  them / lap B), circles = where each one starts braking, brake lights,
  throttle/brake bars, live gap and a mini map. Camera: TV (turns with the
  car), Helicopter (north up) or Track map; "Follow" switches car;
  +/- or mouse wheel to zoom. Play, pause, 0.5x-4x, or drag the slider.
  (The road width is drawn approximately - the game doesn't share the real
  track edges.) In Track map view: red = where you lose time, green =
  where you're quicker. The list on the right says
  per corner WHY ("Max brakes 12 m later and carries 6 km/h more at the
  apex") and what to try. Click a corner to jump the replay there.
  "Engineer debrief" = the engineer talks you through it on the radio.
- RACE A GHOST WHILE DRIVING: Compare laps > "Race lap B" - a purple dot
  on the overlay map is their car, "VS name +0.42" is your gap to them,
  and after every lap the engineer tells you where you lost time to them
  and what to do. Click the button again to stop.
- CORNERS: every corner the engineer found, braking AND flat-out ones
  (green), in driving order. Type the real corner number (e.g. 5) or a
  name (e.g. Bus Stop) once per track - the radio, overlay and graphs then
  use your names. "Practice" = the engineer only coaches that corner.
  The track map next to the list shows each corner's number - hover a row
  to light it up, click a number on the map to jump to its name box.
- COMPARE WITH A FRIEND: Compare laps > share button (arrow up) saves a
  small .relap file - send it to your friend (Discord etc.). They use the
  import button (arrow down) and can put your lap against theirs.
- SETUP: "Your engineer suggests" shows ONE concrete setup change
  to try (e.g. "Add one click of rear wing - why: exit oversteer"). Make it
  in the garage, click "I made this change", drive 3 clean laps and the
  engineer says if it worked. If not, it suggests the next idea. You also
  hear the idea on the radio when you go to the garage, and with F10.
  You can still write your own change and press Save.
  Car doesn't have that setting (e.g. no diff on a cup car)? Click "My car
  doesn't have this setting" (or say "my car doesn't have that" on the
  radio). The engineer never suggests that part of the setup again for
  this car, on any track. Click the "Not adjustable" line to undo.
  After 3 clean laps the engineer tells you over the radio if it made you
  faster or slower and if the car's balance changed. All notes are kept
  per track + car with the verdict, so you build your own setup history.
  Each change gets a badge: Helped / Slower (with the lap-time difference),
  No difference, Testing 1/3 (bars fill as you drive) or Not tested (you
  made another change, or closed the app, before the 3 laps).

PRACTICE MODE
Click "Practice" next to a corner on the app's Corners page (or F4). The engineer then only talks about that
corner: your time through it every lap, your best, minimum speed and one tip.

TYRE CALL (races)
At the race start and after a pit stop the engineer tells you the tyres
are cold, then calls "you're good to push" once they're up to temperature.

LAP COMPARISON (in races)
After each lap you hear your time, then the last lap of the car ahead and
the car behind and who was quicker. It waits until the car behind has
crossed the line too. The times are also shown on the overlay's bottom line.

RACE RATING (after every race)
At the chequered flag the engineer rates your race out of 100,
made of five categories worth 20 points each:
  Pace, Consistency, Racecraft (overtakes, defending, attacking),
  Clean racing (contacts, off-tracks, track limits, penalties) and
  Race management (start, positions gained, fuel/tyres) - plus tips on
  what to improve. Click "Rating" on the overlay to see it, it's also
  saved in app\data\sessions\ and compared with your recent races.
  (Battles are measured from gaps: under 1 second ahead = attacking,
  under 1 second behind = defending.)

THE OVERLAY
- Green line = throttle, red line = brake (last 8 seconds, live).
- Dashed dim lines = what you did at the same spot on your best lap.
  Red line starting left of the dashed one = you braked earlier than your best.
- Thin white line = speed.
- Bars on the right = current throttle / brake, yellow bar = steering.
- Map: your lap coloured by inputs (red brake, green full throttle,
  yellow part throttle, grey coasting) over your best lap.
- Top right: delta to your best lap, and the corner you're in (T4 ...)
  with your best minimum speed there.
- Drag it by the title bar. Buttons: Status, Setup, Rating, Voice, Coach, Mute, X.

HOW IT LEARNS
- Per track + layout + car it keeps your best lap, finds the corners
  automatically (Turn 1, 2, 3... in driving order; the overlay shows the
  number while you're in the corner) and tracks every pass through every
  corner: braking point, minimum speed, throttle pick-up, coasting,
  lock-ups, wheelspin, consistency.
- It learns how much grip and braking the car really has from your own
  best moments, and tells you where you leave grip unused
  ("carry more minimum speed").
- It remembers which advice actually made you faster in which corner and
  gives more of that kind, less of the kind that didn't work.
- The first 1-2 laps on a new track it just learns. Gets better every lap.
- Invalid laps still count for learning: every corner except the one
  where you lost the lap is learned, and setup data keeps coming in.
  When RaceRoom takes a lap away the engineer tells you where and why
  ("Lap's gone, Turn 5, ran wide on the exit") and what to do next
  time. The app shows it under "Why laps didn't count".
- Everything is saved in the "data" folder. Session reports with all
  laps, corner losses and setup ideas: app\data\sessions\

SETTINGS (app\config.json, created on first start)
  voice_preset      Max, Jack, Sophie, Mia or ARIA
  voice_rate        extra speed, -10 slow ... 10 fast
  coach_min_loss    seconds lost in a corner before it comments (0.08)
  coach_gap_s       min seconds between corner tips (7)
  tyre_wear_pit_level  tyre wear where it calls you in (0.40 = 40%)
  overlay_opacity   0.3 ... 1.0

NOTES
- Turn numbers are the engineer's own, not the official corner names.
- Setup advice is a guide from telemetry patterns; change one thing at a
  time and drive a few laps. It resets after you visit the garage.
- Optional: put r3e-data.json (from github.com/sector3studios/
  r3e-spectator-overlay) in this folder to get real car names.
