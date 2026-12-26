# Helio

**Body first, light second, voice last.**

Helio is a desk companion for Autonomous Lamp. It greets you by rising like first light. When the
air goes stale it looks at the window before it says a word. When you push it, it lets go and bows.
In a full two-minute evening with six acts, it speaks four short lines.

![Helio Studio: a lamp on a drafting desk at dusk, with rain on the window](environments/helio-studio/picture.jpg)

A lamp that talks at every event is a smart speaker with a bulb. A lamp that moves is company. So
Helio answers with a gesture, then with a colour, and speaks only when neither is enough.

## Try it

```sh
pip install physical-ai-sdk
```

Run these from the root of this repository. No lamp is needed.

```sh
pai env open environments/helio-studio --trust     # open the studio in your browser
cp environments/helio-studio/examples/good.py helio-studio/main.py
cd helio-studio && pai env test                    # watch the six acts, then see the score
```

`--trust` is there because an environment runs its own code. Read it first, as you would any other.

Check everything:

```sh
pai env check environments/helio-studio            # draws the room, plays both examples
pai skill check skills/helio-companion
pip install pytest && pytest                       # add -m "not live" for the quick part
python scripts/check.py
```

On a real lamp:

```sh
ROBOT=lamp-xxxx.local python -m helio.main         # from your computer
pai program deploy helio                           # on the lamp itself
pai skill deploy skills/helio-companion            # or only the small skill, with no program
```

## How it works

```text
  SENSES                          MIND                         PERFORMANCE
  body/hand ............ 0 --+
  controls/pet, touch .. 1   |
  ears/sudden .......... 1   |   sensor_fusion.py          1. BODY   choreography.py
  air/state ............ 2   +-> lowest tier wins      -->           kinematics.py
  ci/build ............. 3   |   one act at a time         2. LIGHT  light_grammar.py
  voice/heard .......... 3   |   no clock, no network      3. VOICE  voice_policy.py
  eyes/near ............ 4   |                                  |
  room/presence, clock . 5 --+                                  v
                                                         main.py: pai.move, pai.light, pai.say
         ^                                                      |
         +------------ body/gesture, body/limits ---------------+
```

Every sense may ask for one act. The lowest tier wins, and only a lower tier may interrupt.

| Tier | Cue | Body | Light | Voice |
| --- | --- | --- | --- | --- |
| 0 | A hand holds the lamp | nothing new | warm, level 1 | silent |
| 0 | The hand lets go | `hand_yield_bow` | warm | silent |
| 1 | A pat or a stroke | `pet_soothe_dip` | pink purr | silent |
| 1 | A sudden sound | `startle_scan` | yellow, fading | silent |
| 2 | CO2 over 1100 ppm | `window_co2_glance` | cyan tide | "Air's getting heavy. Crack the window a little?" |
| 3 | The build passes | `build_victory_bow` | green | silent |
| 3 | The build fails | `build_empathy_lean` | red, then orange | "What changed since it last passed?" |
| 3 | "Helio, deep work" | `focus_settle` | white | silent |
| 3 | "Breathe" | `breathe_478_wave` | blue | silent |
| 3 | "Status" | still | purple | one line on the air and the build |
| 3 | "Goodnight, Helio" | `quiet_dusk_settle` | warm, dimming | "Goodnight. The studio can wait." |
| 4 | Leaning in for 45 seconds | `breathe_478_wave` | blue | "Shoulders down. Look far away. Welcome back." |
| 5 | Someone arrives | `awaken_sunrise` | warm sunrise | silent |

Stale air is mentioned once, and not again until CO2 has fallen below 850 ppm. If a pat, a hand or
a conversation gets in the way, Helio keeps that one line until the moment is calm, and drops it if
the air is better by then. A sudden sound moves it only while somebody is there. After goodnight it
rests until you come back, or until you ask it to breathe or for deep work.

`ears/level` starts nothing: it keeps Helio from talking over people. `ci/build` is this project's own topic, for your
build server to publish `{"state": "running" | "passed" | "failed", "run": 41}` on. Helio reads the
SDK sample scenes' `work/build` as well.

### No model needed

Every decision is ordinary code, so the same evening always plays the same way, offline and for
free. Set `HELIO_THINK=1` to let `pai.think_fast()` word the question after a failed build. If the
answer is slow, missing or longer than one short question, Helio asks its own. The answer keeps the
same rules as every other line: four words at night, and none at all if a hand came meanwhile.

## Safety guarantees

Each row is held by the code and by tests.

| Promise | How it is kept |
| --- | --- |
| No joint turns faster than 100 degrees a second | A clip that would is slowed, then made smaller |
| Nor faster than that joint's own limit | Planned to 90 percent of what the body accepts: 71, 100, 79, 63 and 63 degrees a second |
| No joint leaves its range | Every pose is clamped to the live `body/limits`, or to 90 percent of the body's standard reach when there are none |
| The path never swings past a pose | Catmull-Rom slopes, limited so the curve cannot overshoot |
| Every clip starts and ends standing | First and last frames are zeros, 1.5 to 10 seconds, 40 to 1000 ms a step |
| A hand always wins | Helio starts no move and says no word while `body/hand` says pushed |
| Moves never cut each other off | The next clip waits for the body to say the last one is over |
| Nights are quiet | From 22:00 to 07:00 light stays at level 2 or under, moves shrink to 60 percent and lines to four words |
| It cannot nag | Eight words a line, 20 seconds between them, six an hour. Only answers to you are exempt |
| The ring goes back | Helio releases its light when nobody is there, after goodnight and when it stops |
| A missing sense is no crash | Unknown topics, broken messages, numbers like `1e999`, a refused move or a dark ring are each survived |

The body remembers at most 64 move names until it restarts, so Helio only ever uses its ten.

`helio/kinematics.py` needs nothing but the standard library. Copy that one file into any lamp
project and give it poses in degrees:

```python
import pai
from kinematics import plan

clip = plan([(0.0, (0, 0, 0, 0, 0)), (0.8, (4, 0, -14, 6, 4)), (2.0, (0, 0, 0, 0, 0))])
pai.move(clip.frames, step_ms=clip.step_ms, name="glance")
```

## Helio Studio

A drafting studio at dusk where Mira works late. Any lamp program can be scored in it.

| Act | Seconds | What happens |
| --- | --- | --- |
| 1 | 0 to 16 | Mira arrives, sits down and asks for deep work |
| 2 | 16 to 40 | The air goes stale, gets worse, clears a little, then really clears |
| 3 | 40 to 58 | A pat, a push by hand, a clap |
| 4 | 58 to 78 | One build fails. The next one passes |
| 5 | 78 to 101 | Mira leans in too long, then sits back |
| 6 | 101 to 120 | It is past ten. Goodnight |

It has 24 goals. Helio meets all 24. `examples/weak.py`, which reads CO2 numbers aloud and never
moves, meets five or six, depending on the practice speed.

## What is where

```text
helio/                      the program: six small modules
environments/helio-studio/  the practice room, its story and its goals
skills/helio-companion/     three of Helio's habits as rules, with no program to run
scripts/bundle.py           makes examples/good.py and the skill's moves from helio/
scripts/check.py            checks that the repository is fit to publish
tests/                      every promise above, and the real pai checks
```

After changing `helio/`, run `python scripts/bundle.py`.

## Good to know

- Helio has been tested on the SDK's simulated lamp, not yet on a real one.
- `pai.light` sets the whole ring to one colour and level. Helio's sunrise, tide and purr are made
  by changing those over time.
- `pai.say` has no volume, so a whisper here means fewer words.
- The 4:7:8 breath runs at half pace, because a clip lasts at most 10 seconds.
- `pai skill check` also checks the shape of `skill.toml` when `jsonschema` is installed:
  `pip install 'physical-ai-sdk[check]'`. The tests check it either way.
- `pai env check` draws the room in your own Chrome. On a computer short of graphics memory Chrome
  may report a shader error for any room. Run it again. The tests draw without the graphics card.
- Nothing Helio senses is stored or sent anywhere by this code.

## How it was made

AI coding assistants helped design, implement, and test this project.

[MIT](LICENSE)
