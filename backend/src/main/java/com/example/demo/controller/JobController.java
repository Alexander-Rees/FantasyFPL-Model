package com.example.demo.controller;

import org.springframework.context.annotation.Profile;
import com.example.demo.service.JobService;
import org.springframework.dao.DataAccessException;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

import java.util.UUID;

@RestController
@Profile("!hosted")
public class JobController {
    private final JobService jobs;

    public JobController(JobService jobs) {
        this.jobs = jobs;
    }

    @GetMapping("/api/v1/jobs/{jobId}")
    public ResponseEntity<JobService.Status> status(@PathVariable String jobId, Authentication auth) {
        if (!(auth.getDetails() instanceof Long owner)) return ResponseEntity.status(403).build();
        UUID id;
        try {
            id = UUID.fromString(jobId);
        } catch (IllegalArgumentException invalidId) {
            return ResponseEntity.badRequest().build();
        }
        try {
            return jobs.find(id, owner)
                    .map(job -> ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(job))
                    .orElseGet(() -> ResponseEntity.notFound().build());
        } catch (DataAccessException unavailable) {
            return ResponseEntity.status(503).build();
        }
    }
}
