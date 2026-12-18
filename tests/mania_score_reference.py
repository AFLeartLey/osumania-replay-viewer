"""Independent final-score comparison on a fixed stream of mania judgements.

Based on ppy/osu 5da0a8a3b12da3073768612993667fd3555748d8
ManiaScoreProcessor, ManiaScoreMultiplierCalculator and ScoreProcessor.
No client input simulation. Only legacy mods present in the V2 audit.
"""
import math


def weight(combo):
    return math.log(min(400, max(2, combo)), 4)


def compare_v2(events, mods):
    if not events:
        return {}
    values = {"300g": 305, "300": 300, "200": 200, "100": 100, "50": 50, "miss": 0}
    accuracy_sum = 0
    current = maximum = 0.0
    for number, event in enumerate(events, 1):
        points = values[event.judgement]
        accuracy_sum += points
        current += min(300, points) * weight(event.combo_at_judgement)
        maximum += 300 * weight(number)
    combo = current / maximum
    accuracy = accuracy_sum / (305 * len(events))
    portion = accuracy ** (2 + 2 * accuracy)
    easy = 0.5 if mods & 2 else 1.0
    # Legacy HalfTime is 0.75x. The current lazer rate calculator
    # truncates it to tenths before subtracting 1 and adding 0.6.
    lazer_mods = easy * (0.5 if mods & 1 else 1.0)
    if mods & 256:
        lazer_mods *= 0.6 + (0.7 - 1)
    stable_mods = easy * (0.5 if mods & 256 else 1.0)
    lazer = 150_000 * combo + 850_000 * portion
    adjusted = 200_000 * combo + 800_000 * portion
    return {
        "ppy": round(round(lazer) * lazer_mods),
        "ppy_v2_weights": round(round(adjusted) * lazer_mods),
        "ppy_v2_weights_and_mods": round(adjusted * stable_mods),
    }
