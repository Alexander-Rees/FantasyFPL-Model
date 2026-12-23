package com.example.demo.service.fpl;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class FplPreviewTest {
    @Test
    void matchesRosterByIdAndUsesPickOrder() {
        var mapper = new ObjectMapper();
        var data = mapper.createObjectNode();
        data.putArray("teams").addObject().put("id",1).put("name","Test FC");
        var roles = data.putArray("element_types");
        for (String role : new String[]{"GKP","DEF","MID","FWD"}) {
            int id = roles.size()+1;
            roles.addObject().put("id",id).put("singular_name_short",role);
        }
        var roster = data.putArray("elements");
        var body = mapper.createObjectNode();
        body.putObject("entry_history").put("event",7).put("bank",15);
        var picks = body.putArray("picks");
        int[] positions = {1,2,2,2,3,3,3,3,4,4,4,1,2,2,3};
        for (int i=15; i>=1; i--) {
            roster.addObject().put("id",i).put("team",1).put("web_name","Player "+i)
                    .put("element_type",positions[i-1]);
            picks.addObject().put("element",i).put("position",i).put("is_captain",i==2)
                    .put("is_vice_captain",i==3).put("multiplier",i<=11 ? 1 : 0);
        }
        var snapshot = FplResponseParser.picks(body,7);
        var preview = FplPreview.from(data,snapshot);
        assertEquals("GK",preview.players().get(0).position());
        assertEquals("Player 12",preview.players().get(11).name());
        assertEquals(1.5,preview.bank());
        roster.remove(0);
        assertThrows(FplImportException.class, () -> FplPreview.from(data,snapshot));
    }
}
