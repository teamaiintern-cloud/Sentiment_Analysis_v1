-- Additive: allow Gemini/OpenAI transcript engines and store English + provider metadata.
-- Does not drop existing transcript rows.

alter table public.voice_transcripts
  drop constraint if exists voice_transcripts_engine_chk;

alter table public.voice_transcripts
  add constraint voice_transcripts_engine_chk
  check (engine in ('vosk', 'gpt', 'imported', 'gemini', 'openai'));

alter table public.voice_transcripts
  add column if not exists english_text text;

alter table public.voice_transcripts
  add column if not exists provider text;

alter table public.voice_transcripts
  add column if not exists model text;

alter table public.voice_transcripts
  add column if not exists source_lang text;

comment on column public.voice_transcripts.engine is
  'Plan listed vosk/gpt. imported labels pre-existing transcripts. gemini and openai are provider engines.';
comment on column public.voice_transcripts.english_text is
  'PII-verified English translation of the redacted transcript. Raw transcript text is never stored.';
