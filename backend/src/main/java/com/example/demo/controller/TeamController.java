package com.example.demo.controller;

import org.springframework.context.annotation.Profile;
import com.example.demo.dto.CreateTeamDTO;
import com.example.demo.dto.FplImportRequestDTO;
import com.example.demo.dto.OptimizeRequestDTO;
import org.springframework.security.core.Authentication;
import org.springframework.security.access.AccessDeniedException;
import com.example.demo.dto.PlayerDTO;

import com.example.demo.model.Team;
import com.example.demo.service.FplImportService;
import com.example.demo.service.JobService;
import com.example.demo.service.TeamService;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.HashMap;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/v1/team")
@Profile("!hosted")
public class TeamController {

    @Autowired
    private TeamService teamService;
    
    @Autowired
    private FplImportService fplImportService;
    
    @Autowired
    private JobService jobs;

    // Check legacy userId query parameters before dispatch, including on future team routes.
    @ModelAttribute
    void requireOwner(Authentication auth, @RequestParam(required = false) Long userId) {
        if (auth == null || !(auth.getDetails() instanceof Long owner)
                || (userId != null && !owner.equals(userId))) {
            throw new AccessDeniedException("Team owner mismatch");
        }
    }

    @ExceptionHandler(AccessDeniedException.class)
    ResponseEntity<Void> forbidden() {
        return ResponseEntity.status(HttpStatus.FORBIDDEN).build();
    }

    @GetMapping
    public Team getTeam(@RequestParam Long userId) {
        return teamService.getTeamByUserId(userId);
    }

    // Update to only accept playerId instead of full Player object
    @PostMapping
    public ResponseEntity<Team> addPlayerToTeam(@RequestParam Long userId, @RequestParam Long playerId) {
        try {
            System.out.println("Adding player with ID: " + playerId + " to user with ID: " + userId);
            Team updatedTeam = teamService.addPlayerToTeam(userId, playerId);
            System.out.println("Player added successfully. Updated team: " + updatedTeam);
            return ResponseEntity.ok(updatedTeam);
        } catch (Exception e) {
            System.err.println("Error occurred: " + e.getMessage());
            return ResponseEntity.status(HttpStatus.BAD_REQUEST).body(null);
        }
    }

    @DeleteMapping("/{playerId}")
    public Team removePlayerFromTeam(@RequestParam Long userId, @PathVariable Long playerId) {
        return teamService.removePlayerFromTeam(userId, playerId);
    }

    @PostMapping("/create")
    public Team createTeam(@RequestBody CreateTeamDTO createTeamDTO, Authentication auth) {
        requireOwner(auth, createTeamDTO.getUserId());
        createTeamDTO.setUserId((Long) auth.getDetails());
        return teamService.createTeam(createTeamDTO);
    }

    @GetMapping("/optimal_team")
    public String getOptimalTeam() {
        return teamService.getOptimalTeam();
    }

    @GetMapping("/top_players")
    public String getTopPlayers() {
        return teamService.getTopPlayers();
    }
    
    // FPL Import endpoints
    @PostMapping("/import/fpl-entry")
    public ResponseEntity<?> importFromFpl(@RequestParam Long userId, @RequestBody FplImportRequestDTO request) {
        try {
            Team team = fplImportService.importTeamFromFpl(userId, request.getEntryId());
            return ResponseEntity.ok(team);
        } catch (Exception e) {
            System.err.println("Error importing team: " + e.getMessage());
            e.printStackTrace();
            Map<String, String> error = new HashMap<>();
            error.put("message", e.getMessage() != null ? e.getMessage() : "Failed to import team from FPL");
            return ResponseEntity.status(HttpStatus.BAD_REQUEST).body(error);
        }
    }
    
    @GetMapping("/players")
    public ResponseEntity<List<PlayerDTO>> getTeamPlayers(@RequestParam Long userId) {
        try {
            List<PlayerDTO> players = fplImportService.getTeamPlayers(userId);
            return ResponseEntity.ok(players);
        } catch (Exception e) {
            return ResponseEntity.status(HttpStatus.BAD_REQUEST).body(null);
        }
    }
    
    @PostMapping("/optimize")
    public ResponseEntity<?> optimizeTeam(@RequestParam Long userId,
                                          @RequestBody OptimizeRequestDTO request,
                                          Authentication auth) {
        requireOwner(auth, request.getUserId());
        if (request.getBudget() != null && (!Double.isFinite(request.getBudget()) || request.getBudget() < 0)) {
            return ResponseEntity.badRequest().body(Map.of("message", "Invalid budget"));
        }
        try {
            return ResponseEntity.accepted().body(Map.of("jobId", jobs.enqueue(userId, request), "status", "queued"));
        } catch (DataAccessException unavailable) {
            return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                    .body(Map.of("message", "Optimization queue unavailable. Please try again."));
        }
    }

    // Simple test endpoint
    @GetMapping("/test")
    public ResponseEntity<String> test() {
        return ResponseEntity.ok("Test endpoint working");
    }
}
