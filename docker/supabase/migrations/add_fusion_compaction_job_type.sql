-- Migration: Add fusion_compaction to job_type enum
-- Required for Fusion Tables Phase 3 automatic compaction scheduler job.

ALTER TYPE job_type ADD VALUE IF NOT EXISTS 'fusion_compaction';
