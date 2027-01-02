-- Allow Groq as a voice transcript engine. Idempotent.

alter table public.voice_transcripts
  drop constraint if exists voice_transcripts_engine_chk;

alter table public.voice_transcripts
  add constraint voice_transcripts_engine_chk
  check (engine in ('vosk', 'gpt', 'imported', 'gemini', 'openai', 'groq'));
