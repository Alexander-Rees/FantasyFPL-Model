package com.example.demo.service;

import org.springframework.context.annotation.Profile;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@EnableScheduling
@ConditionalOnProperty(name = "optimize.worker.enabled", havingValue = "true", matchIfMissing = true)
@Profile("!hosted")
public class OptimizationWorker {
    private static final Logger log = LoggerFactory.getLogger(OptimizationWorker.class);
    private final JobService jobs;
    private final TeamOptimizationService optimizer;

    public OptimizationWorker(JobService jobs, TeamOptimizationService optimizer) {
        this.jobs = jobs;
        this.optimizer = optimizer;
    }

    @Scheduled(fixedDelayString = "${optimize.worker.delay-ms:500}")
    public void poll() {
        jobs.claim().ifPresent(work -> {
            try {
                jobs.succeed(work.jobId(), optimizer.optimizeTeam(work.owner(), work.request()));
            } catch (RuntimeException failure) {
                log.warn("Optimization {} failed ({})", work.jobId(), failure.getClass().getSimpleName());
                jobs.fail(work.jobId());
            }
        });
    }
}
