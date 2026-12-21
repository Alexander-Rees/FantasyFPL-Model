"""Squad advice that does not require retrieval or text generation."""
import math
import re


def captain_request(query):
    return bool(re.search(r"\b(?:captain|captaincy|skipper)\b", query, re.I)
                and re.search(r"\b(?:who|whom|best|pick|choose|recommend|my|our|suggest)\b", query, re.I)
                and not re.search(r"\b(?:triple|rules?|meaning|explain|history)\b", query, re.I))


def captain_advice(players):
    if not players:
        return "Import your team first so I can compare your players."
    ranked = []
    for player in players:
        if not isinstance(player, dict) or not player.get("name"):
            continue
        score = player.get("predictedPoints", player.get("predicted_points"))
        if type(score) in (float, int) and 0 < score < math.inf:
            ranked.append((score, str(player["name"])))
    if not ranked:
        return "I need current predicted points for your squad before I can suggest a captain."
    ranked.sort(reverse=True)
    score, name = ranked[0]
    answer = f"Captain pick: {name} ({score:.2f} predicted points)."
    if len(ranked) > 1:
        second, vice = ranked[1]
        answer += f" Vice-captain: {vice} ({second:.2f})."
    return (answer + f" Ranked by model predictions across {len(ranked)} squad players with positive scores. "
            "Check both are starting and available before the deadline.")


def similarity(distance):
    # Chroma defaults to squared L2. This is a ranking score, not a probability.
    return 1 / (1 + max(0, distance))
