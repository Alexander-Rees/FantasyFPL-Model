package com.example.demo.dto;

import java.util.List;

/**
 * Validated FPL picks for one entry and gameweek, before player IDs are resolved.
 *
 * @param gameweek         entry_history.event, equal to the requested gameweek
 * @param bankTenths       entry_history.bank in tenths of a million (15 = £1.5m)
 * @param squadValueTenths entry_history.value in tenths of a million, or null when absent
 * @param activeChip       active_chip, or null
 * @param picks            exactly 15 picks ordered by squad position 1..15
 */
public record FplSquadSnapshot(
        int gameweek,
        int bankTenths,
        Integer squadValueTenths,
        String activeChip,
        List<Pick> picks) {

    public FplSquadSnapshot {
        picks = List.copyOf(picks);
    }

    /** Bank in millions, for Team.budget. */
    public double bankMillions() {
        return bankTenths / 10.0;
    }

    /**
     * One FPL pick. Positions 1..11 are the starting XI, 12..15 the bench in substitution order.
     *
     * @param element       FPL element (player) ID
     * @param position      squad position 1..15
     * @param multiplier    points multiplier (0 bench, 1 starter, 2 or 3 captain)
     * @param captain       is_captain
     * @param viceCaptain   is_vice_captain
     */
    public record Pick(long element, int position, int multiplier, boolean captain, boolean viceCaptain) {
        public boolean starter() {
            return position <= 11;
        }
    }
}
