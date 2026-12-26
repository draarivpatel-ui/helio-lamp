---
name: helio-companion
description: A quiet desk companion. It rises when someone arrives, glances at the window when the air goes stale, and leads one slow breath after a long lean. It moves first, lights second and speaks last.
---

# Helio Companion

Three small kindnesses from Helio, as rules the lamp can run with no program and no computer.

| When | Body | Light | Voice |
| --- | --- | --- | --- |
| Someone arrives | `awaken_sunrise` | warm | nothing |
| CO2 stays over 1100 ppm for 10 seconds | `window_co2_glance` | cyan, breathing | "Air's getting heavy. Crack the window a little?" |
| A face stays close for 45 seconds | `breathe_478_wave` | blue | "Shoulders down. Look far away. Welcome back." |

## Manners

- Stale air is mentioned once. It is not mentioned again until CO2 has fallen below 850 ppm.
- The long lean rests for 15 minutes after each breath, and the greeting for 30.
- Nothing starts by itself from 22:00 to 07:00.
- Nothing starts when nobody is there.

## What it may use, and why

- **Body, light, speak:** the answers above.
- **Look:** whether someone is here and how near their face is. It never asks for the camera.
- **Topics:** `air/state`, `eyes/near` and `room/presence`. Nothing is stored or sent anywhere.

## When to use the whole program instead

The Helio program adds build results, spoken requests, pats, sudden sounds and yielding to a hand
on the lamp. Run the program or this skill, not both: each would answer the same stale air.

The three moves are generated from the program's own choreography by `scripts/bundle.py`, inside
the tightest joint limits known for this lamp. They are data, not code.
