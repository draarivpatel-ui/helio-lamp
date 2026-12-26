"""Helio Studio: your program. It answers one cue. Mira has eleven more for you.

Run `pai env test` in this folder, then read runs/last.json to see what was met.
Every number you may need is in PROBLEM.md. pai.move wants clips that begin and end at zeros.
"""

import pai

HOME = [0, 0, 0, 0, 0]
GLANCE = [HOME, [3, 0, -9, -2, 3], [6, 0, -18, -3, 5], [6, 0, -18, -3, 5], [3, 0, -9, -2, 3], HOME]


def main():
    pai.connect()
    told = False
    with pai.listen("air/state") as readings:
        for reading in readings:
            co2 = reading.get("co2_ppm", 0)
            if co2 > 1100 and not told:
                told = True
                # Body first, light second, voice last.
                pai.move(GLANCE, step_ms=600, name="window_glance", wait=False)
                pai.light("cyan", 2, seconds=6, wait=False)
                pai.sleep(3.5)
                pai.say("The air is heavy. Open the window?")
            elif co2 < 850:
                told = False


if __name__ == "__main__":
    pai.run(main)
