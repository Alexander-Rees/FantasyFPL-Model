package com.example.demo.dto;

import java.util.List;

/**
 * Imported lineup resolved to internal player IDs. Not persisted yet: team_players has no
 * order or captaincy columns. Returned alongside the saved Team for future persistence and UI use.
 *
 * @param gameweek            FPL gameweek the picks belong to
 * @param bankTenths          money in the bank in tenths of a million, as FPL reports it
 * @param bank                the same value in millions
 * @param squadValueTenths    FPL squad value in tenths of a million, or null
 * @param activeChip          FPL active chip, or null
 * @param startingXi          squad positions 1..11 in order
 * @param bench               squad positions 12..15 in substitution order
 * @param captainPlayerId     internal player ID of the captain
 * @param viceCaptainPlayerId internal player ID of the vice-captain
 */
public record ImportedLineupDTO(
        int gameweek,
        int bankTenths,
        double bank,
        Integer squadValueTenths,
        String activeChip,
        List<Slot> startingXi,
        List<Slot> bench,
        long captainPlayerId,
        long viceCaptainPlayerId) {

    public ImportedLineupDTO {
        startingXi = List.copyOf(startingXi);
        bench = List.copyOf(bench);
    }

    /**
     * @param playerId      internal player ID
     * @param fplId         FPL element ID
     * @param position      player position from the player table (GK, DEF, MID, FWD)
     * @param squadPosition FPL squad slot 1..15
     * @param multiplier    FPL points multiplier
     */
    public record Slot(long playerId, long fplId, String position, int squadPosition, int multiplier) {
    }
}
