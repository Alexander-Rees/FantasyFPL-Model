package com.example.demo.service.fpl;

import com.example.demo.dto.FplSquadSnapshot;
import com.fasterxml.jackson.databind.JsonNode;
import java.util.*;

// Public FPL IDs only. Never treat these as database player IDs.
public record FplPreview(int gameweek, double bank, String chip, List<Player> players) {
    public record Player(long id, String name, String position, String team, int slot,
                         boolean captain, boolean viceCaptain) {}

    static FplPreview from(JsonNode data, FplSquadSnapshot snapshot) {
        var clubs = index(data.path("teams"));
        var roster = index(data.path("elements"));
        var roles = index(data.path("element_types"));
        List<Player> players = new ArrayList<>();
        for (var pick : snapshot.picks()) {
            JsonNode row = roster.get(pick.element());
            if (row == null) throw invalid();
            JsonNode club = clubs.get(id(row.path("team")));
            JsonNode role = roles.get(id(row.path("element_type")));
            String position = label(role, "singular_name_short");
            players.add(new Player(pick.element(), label(row, "web_name"),
                    position.equals("GKP") ? "GK" : position, label(club, "name"),
                    pick.position(), pick.captain(), pick.viceCaptain()));
        }
        Formation.validate(snapshot.picks(), players.stream().map(Player::position).toList());
        return new FplPreview(snapshot.gameweek(), snapshot.bankMillions(), snapshot.activeChip(), List.copyOf(players));
    }

    private static long id(JsonNode value) {
        if (!value.isIntegralNumber() || !value.canConvertToInt() || value.intValue() <= 0) throw invalid();
        return value.longValue();
    }

    private static Map<Long, JsonNode> index(JsonNode rows) {
        if (!rows.isArray()) throw invalid();
        Map<Long, JsonNode> result = new HashMap<>();
        for (var row : rows) if (result.put(id(row.path("id")), row) != null) throw invalid();
        return result;
    }

    private static String label(JsonNode row, String field) {
        if (row == null || !row.path(field).isTextual() || row.path(field).textValue().isBlank()) throw invalid();
        return row.path(field).textValue();
    }

    private static FplImportException invalid() {
        return new FplImportException(FplImportException.Reason.MALFORMED_RESPONSE,
                "FPL returned an incomplete or ambiguous roster.");
    }
}
