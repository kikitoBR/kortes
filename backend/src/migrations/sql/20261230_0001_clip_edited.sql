-- True once the person changed the clip (trim, split, merge, captions, "Ajustar com IA"):
-- "Retomar" never throws such a clip away, even when its moment no longer matches.
ALTER TABLE generated_clips ADD COLUMN IF NOT EXISTS edited BOOLEAN NOT NULL DEFAULT FALSE;
