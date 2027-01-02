-- Rollback for 005_voice_whisper.sql
-- Drops voice tables created for Whisper transcription. Feedback rows created from transcripts are left in place.

drop table if exists public.voice_transcripts cascade;
drop table if exists public.voice_recordings cascade;
