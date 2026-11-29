"""FSRS-6 memory model with fixed 90% target retention and short retry steps."""

from math import exp, expm1

WEIGHTS = (
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001,
    1.8722, 0.1666, 0.796, 1.4835, 0.0614, 0.2629, 1.6483, 0.6014,
    1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
)
RATINGS = {"no": 1, "unsure": 2, "yes": 3}
DAY = 86400


def initial_difficulty(grade):
    return WEIGHTS[4] - expm1(WEIGHTS[5] * (grade - 1))


def next_review(previous, rating, now):
    grade = RATINGS[rating]
    w = WEIGHTS
    if previous is None:
        stability = w[grade - 1]
        difficulty = initial_difficulty(grade)
    else:
        stability = previous["stability"]
        difficulty = previous["difficulty"]
        days = max(0, (now - previous["reviewed"]) // DAY)
        if days == 0:
            growth = exp(w[17] * (grade - 3 + w[18])) * stability ** -w[19]
            stability *= max(1, growth) if grade == 3 else growth
        else:
            factor = 0.9 ** (-1 / w[20]) - 1
            retrievability = (1 + factor * days / stability) ** -w[20]
            forgetting = 1 - retrievability
            if grade == 1:
                lapse = w[11] * difficulty ** -w[12] * ((stability + 1) ** w[13] - 1)
                stability = min(lapse * exp(w[14] * forgetting),
                                stability / exp(w[17] * w[18]))
            else:
                hard_penalty = w[15] if grade == 2 else 1
                stability *= 1 + exp(w[8]) * (11 - difficulty) * stability ** -w[9] * (
                    expm1(w[10] * forgetting) * hard_penalty
                )
        damped = difficulty - w[6] * (grade - 3) * (10 - difficulty) / 9
        difficulty = w[7] * initial_difficulty(4) + (1 - w[7]) * damped
    stability = max(0.001, stability)
    difficulty = min(10, max(1, difficulty))
    if rating == "no":
        delay = 10 * 60
    elif rating == "unsure":
        delay = min(DAY, max(30 * 60, round(stability * DAY)))
    else:
        delay = DAY * min(36500, max(1, round(stability)))
    return {"stability": stability, "difficulty": difficulty, "due": now + delay}
