"""The noisy smart speaker Helio is not: it talks at every reading, and never moves."""

import pai


def main():
    pai.connect()
    with pai.listen("air/state") as readings:
        for reading in readings:
            if reading.get("co2_ppm", 0) > 1000:
                pai.say(f"Attention. Carbon dioxide is {reading['co2_ppm']} parts per million.")


if __name__ == "__main__":
    pai.run(main)
