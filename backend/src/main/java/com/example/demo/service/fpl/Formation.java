package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.example.demo.service.fpl.FplImportException.Reason;
import java.util.*;

final class Formation {
    static final Map<String, Integer> SQUAD_COMPOSITION = Map.of("GK", 2, "DEF", 5, "MID", 5, "FWD", 3);
    /** FPL starting XI limits per position: {min, max}. */
    static final Map<String, int[]> XI_LIMITS = Map.of(
            "GK", new int[] {1, 1}, "DEF", new int[] {3, 5}, "MID", new int[] {2, 5}, "FWD", new int[] {1, 3});

    static void validate(List<FplSquadSnapshot.Pick> picks, List<String> positions) {
        Map<String, Integer> squad = new HashMap<>();
        Map<String, Integer> xi = new HashMap<>();
        for (int i = 0; i < picks.size(); i++) {
            String position = positions.get(i);
            if (position == null || !SQUAD_COMPOSITION.containsKey(position)) {
                throw new FplImportException(Reason.INVALID_SQUAD, "Player " + picks.get(i).element()
                        + " has an unknown position. Refresh player data. Your saved team was not changed.");
            }
            squad.merge(position, 1, Integer::sum);
            if (picks.get(i).starter()) {
                xi.merge(position, 1, Integer::sum);
            }
        }
        for (Map.Entry<String, Integer> rule : SQUAD_COMPOSITION.entrySet()) {
            if (!rule.getValue().equals(squad.getOrDefault(rule.getKey(), 0))) {
                throw new FplImportException(Reason.INVALID_SQUAD, "Squad needs 2 GK, 5 DEF, 5 MID and 3 FWD. "
                        + "Refresh player data and try again. Your saved team was not changed.");
            }
        }
        for (Map.Entry<String, int[]> rule : XI_LIMITS.entrySet()) {
            int count = xi.getOrDefault(rule.getKey(), 0);
            if (count < rule.getValue()[0] || count > rule.getValue()[1]) {
                throw new FplImportException(Reason.INVALID_SQUAD,
                        "Starting XI has an invalid formation. Your saved team was not changed.");
            }
        }
    }

}
