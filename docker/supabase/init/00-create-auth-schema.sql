-- Create auth schema for GoTrue migrations
-- GoTrue manages all tables, we just need the schema to exist
CREATE SCHEMA IF NOT EXISTS auth;

-- Set default search_path for supabase user to include auth schema
-- This ensures GoTrue can find its tables without schema qualification
ALTER ROLE supabase SET search_path TO auth, public;
