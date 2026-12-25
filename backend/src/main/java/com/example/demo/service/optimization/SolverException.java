package com.example.demo.service.optimization;

/** A safe code for the job record. Never carries solver output. */
public class SolverException extends Exception {
    private final String code;
    private final boolean retryable;

    public SolverException(String code, boolean retryable) {
        super(code);
        this.code = code;
        this.retryable = retryable;
    }

    public String code() {
        return code;
    }

    public boolean retryable() {
        return retryable;
    }
}
